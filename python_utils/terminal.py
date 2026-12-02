"""
This module provides functions to get the terminal size across different
platforms.

Functions:
    get_terminal_size: Get the current size of the terminal.
    _get_terminal_size_windows: Get terminal size on Windows.
    _get_terminal_size_tput: Get terminal size using `tput`.
    _get_terminal_size_linux: Get terminal size on Linux.

Usage example:
    >>> width, height = get_terminal_size()
"""

from __future__ import annotations

import contextlib
import os
import sys
import typing

from . import converters

if typing.TYPE_CHECKING:
    import collections.abc
    import subprocess

#: A terminal size as ``(width, height)`` in character cells.
Dimensions = tuple[int, int]
#: A ``Dimensions`` tuple, or ``None`` if the size could not be determined.
OptionalDimensions = Dimensions | None
#: A raw terminal size as ``(width, height)`` strings, before ``int`` casting.
_StrDimensions = tuple[str, str]
#: A ``_StrDimensions`` tuple, or ``None`` if the size could not be read.
_OptionalStrDimensions = _StrDimensions | None


#: The size that is reported when nothing can be measured, before the last
#: column is taken off.
_DEFAULT: Dimensions = (80, 24)
#: The seconds that one ``tput`` call gets to answer, and to end once it is
#: killed. ``get_terminal_size`` is called while a progress bar starts.
_TPUT_TIMEOUT: float = 1.0
#: The most bytes of ``tput`` output that are kept. A terminal dimension
#: with its line end fits many times over, and longer output is no answer.
_TPUT_OUTPUT_LIMIT: int = 64
#: The bytes that are asked for at a time when a pipe is read.
_READ_SIZE: int = 4096
#: The number of random bytes that the parent writes into the pipe of
#: ``tput`` once ``tput`` has ended, to end the reading of its output.
_TOKEN_SIZE: int = 16


def _has_ioctl() -> bool:
    """Return whether this platform has the window size ioctl.

    Where it exists, it is the authority on whether a terminal is attached.
    Where it does not, such as a Windows Python in a Cygwin terminal, only
    ``tput`` can tell.

    Returns:
        ``True`` when ``fcntl.ioctl`` and ``termios.TIOCGWINSZ`` exist.
    """
    try:
        import fcntl
        import termios
    except ImportError:
        return False

    return hasattr(fcntl, 'ioctl') and hasattr(termios, 'TIOCGWINSZ')


def _may_have_terminal() -> bool:
    """Return whether this process can be running in a terminal.

    It is when standard input, output or error is a terminal. A Windows
    Python in a Cygwin or mintty terminal without a pseudo console has
    pipes for all three, and there the terminal shows in ``TERM``, which it
    sets. A detached process has neither.

    Returns:
        ``True`` when a standard stream is a terminal, or ``TERM`` is set
        and not empty.
    """
    return any(os.isatty(descriptor) for descriptor in (0, 1, 2)) or bool(
        os.environ.get('TERM')
    )


#: The extensions that Windows tries when ``PATHEXT`` gives none.
_DEFAULT_PATHEXT: str = '.COM;.EXE;.BAT;.CMD'


def _is_trusted_directory(entry: str, windows: bool) -> bool:
    r"""Return whether ``entry`` of ``PATH`` is an absolute directory.

    An empty entry, ``.`` and any other relative entry point at the
    working directory, which whoever controls that directory fills. On
    Windows an absolute path also needs a drive or a network share:
    ``\bin`` is on the drive of the working directory.

    Args:
        entry: One entry of ``PATH``.
        windows: Whether the entry is a Windows path.

    Returns:
        ``True`` when the entry does not depend on the working directory.
    """
    if windows:
        import ntpath

        return ntpath.isabs(entry) and bool(ntpath.splitdrive(entry)[0])

    import posixpath

    return posixpath.isabs(entry)


def _is_bare_extension(extension: str) -> bool:
    """Return whether ``extension`` of ``PATHEXT`` is only an extension.

    That is a ``.`` and at least one more character, without a path
    separator, a drive marker or ``..``. Anything else would turn the name
    of the program into a path, which can lead out of the directory of
    ``PATH`` that is searched (R9-SECURITY-01).

    Args:
        extension: One entry of ``PATHEXT``.

    Returns:
        ``True`` when the entry can be appended to a file name.
    """
    return (
        len(extension) > 1
        and extension[0] == '.'
        and '..' not in extension
        and not any(marker in extension for marker in '/\\:')
    )


def _executable_names(
    name: str, windows: bool, pathext: str | None
) -> list[str]:
    r"""Return the file names that a program called ``name`` can have.

    Args:
        name: The name of the program, without an extension.
        windows: Whether the extensions of ``PATHEXT`` apply.
        pathext: The value of ``PATHEXT``, ``None`` when it is not set.

    Returns:
        ``name`` itself, or on Windows ``name`` with every extension of
        ``PATHEXT`` in its order. An entry that is not a bare extension,
        such as ``\..\evil.exe`` or ``.EXE:stream``, is skipped.
    """
    if not windows:
        return [name]

    extensions: list[str] = (pathext or _DEFAULT_PATHEXT).split(';')
    return [
        name + extension
        for extension in extensions
        if _is_bare_extension(extension)
    ]


def _candidate(directory: str, name: str, windows: bool) -> str | None:
    """Return the path of ``name`` in ``directory``, if it stays in there.

    The parent of the joined path must be the parent that a plain file
    name gets in ``directory``, so a name with a separator, a drive or
    ``..`` in it gives ``None`` (R9-SECURITY-01).

    Args:
        directory: An absolute entry of ``PATH``.
        name: The file name of the program.
        windows: Whether the paths are Windows paths.

    Returns:
        The joined path, or ``None`` when it leaves ``directory``.
    """
    if windows:
        import ntpath as path
    else:
        import posixpath as path

    candidate: str = path.join(directory, name)
    expected: str = path.dirname(path.join(directory, 'tput'))
    if path.dirname(candidate) != expected:
        return None

    return candidate


def _find_tput() -> str | None:
    """Return the absolute path of the ``tput`` program.

    Only the absolute directories of ``PATH`` are searched, in their
    order, and never the working directory, which Windows searches first
    for a program that is started by its bare name. A candidate must lie
    directly in the directory that is searched.

    Returns:
        The path of the first file that may be executed, or ``None``.
    """
    windows: bool = os.name == 'nt'
    names: list[str] = _executable_names(
        'tput', windows, os.environ.get('PATHEXT')
    )
    for directory in os.get_exec_path():
        if not _is_trusted_directory(directory, windows):
            continue

        for name in names:
            candidate: str | None = _candidate(directory, name, windows)
            if (
                candidate is not None
                and os.path.isfile(candidate)
                and os.access(candidate, os.X_OK)
            ):
                return candidate

    return None


def _stop(process: subprocess.Popen[bytes]) -> None:
    """Kill ``process`` and reap it, waiting ``_TPUT_TIMEOUT`` at most.

    A process that does not end once it is killed is left behind.

    Args:
        process: The child process.
    """
    import subprocess

    process.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=_TPUT_TIMEOUT)


def _wait(process: subprocess.Popen[bytes]) -> int:
    """Wait ``_TPUT_TIMEOUT`` seconds for ``process`` to end.

    Args:
        process: The child process.

    Returns:
        The exit status of the process.

    Raises:
        subprocess.TimeoutExpired: When the process does not end in time.
            It is killed and reaped with the same limit first.
    """
    import subprocess

    try:
        return process.wait(timeout=_TPUT_TIMEOUT)
    except subprocess.TimeoutExpired:
        _stop(process)
        raise


class _PipeReader:
    """Read the output of a child process from a pipe, in a thread.

    The thread keeps the first ``limit`` bytes and reads every further
    byte only to drop it, so neither the child nor a descendant that
    inherited the pipe can block on it or make the parent hold more. When
    more than ``limit`` bytes arrive, the child is killed.

    The parent keeps the write end of the pipe open and ends the reading
    by writing a token of random bytes once the child has ended. No end
    of file is awaited, which a descendant that holds the write end could
    put off for as long as it runs. The token is new for every reader, so
    no output contains it by chance, and it is short enough to reach the
    pipe in one piece.

    The descriptor of the read end is closed by the parent once the
    thread has ended, or by the thread itself when the parent gave up on
    it, never while the thread may still read it: a descriptor that is
    closed under a read can be reused for another file.
    """

    def __init__(self, descriptor: int, limit: int) -> None:
        """Prepare to read ``descriptor``, keeping ``limit`` bytes at most.

        Args:
            descriptor: The read end of the pipe, owned by the reader now.
            limit: The most bytes of output that are valid.
        """
        import threading

        self.descriptor: int = descriptor
        self.limit: int = limit
        self.token: bytes = os.urandom(_TOKEN_SIZE)
        #: The bytes that may be the start of the token, not yet output.
        self.pending: bytes = b''
        self.data: bytearray = bytearray()
        self.total: int = 0
        self.failed: bool = False
        self.on_overflow: collections.abc.Callable[[], object] | None = None
        self.lock: threading.Lock = threading.Lock()
        self.done: bool = False
        self.abandoned: bool = False
        self.thread: threading.Thread = threading.Thread(
            target=self.run, name='python-utils-tput-reader', daemon=True
        )

    @property
    def overflow(self) -> bool:
        """Return whether more than ``limit`` bytes of output arrived."""
        return self.total > self.limit

    def start(self, on_overflow: collections.abc.Callable[[], object]) -> None:
        """Start the thread, which calls ``on_overflow`` once on overflow.

        Args:
            on_overflow: What stops the child, ``Popen.kill``.
        """
        self.on_overflow = on_overflow
        self.thread.start()

    def run(self) -> None:
        """Read up to the token or the end of the pipe, then hand back."""
        try:
            while not self.read():
                pass
        except OSError:
            self.failed = True
        finally:
            with self.lock:
                self.done = True
                if self.abandoned:
                    os.close(self.descriptor)

    def read(self) -> bool:
        """Read one chunk of the pipe.

        The last bytes of a chunk wait for the next one when they can be
        the start of the token.

        Returns:
            ``True`` once the token, or the end of the pipe, was read.
        """
        chunk: bytes = os.read(self.descriptor, _READ_SIZE)
        buffer: bytes = self.pending + chunk
        end: int = buffer.find(self.token)
        if end >= 0:
            self.keep(buffer[:end])
            return True

        if not chunk:
            self.keep(buffer)
            return True

        cut: int = max(len(buffer) - len(self.token) + 1, 0)
        self.keep(buffer[:cut])
        self.pending = buffer[cut:]
        return False

    def keep(self, output: bytes) -> None:
        """Keep what fits of ``output`` and stop the child on overflow.

        Args:
            output: Bytes of output, in order.
        """
        overflow: bool = self.overflow
        self.data += output[: max(self.limit - len(self.data), 0)]
        self.total += len(output)
        if self.overflow and not overflow and self.on_overflow is not None:
            # The child may have ended and been reaped already.
            with contextlib.suppress(OSError):
                self.on_overflow()

    def finish(self, writer: int) -> bool:
        """End the reading, and close the read end or hand it over.

        Args:
            writer: The write end of the pipe, which the parent keeps.

        Returns:
            Whether the thread read up to the token, or the end of the
            pipe, within ``_TPUT_TIMEOUT``.
        """
        try:
            if self.thread.is_alive():
                os.write(writer, self.token)
                self.thread.join(timeout=_TPUT_TIMEOUT)
        finally:
            handed_over: bool = self.release()

        return not handed_over and self.done and not self.failed

    def release(self) -> bool:
        """Close the read end, or hand it to a thread that may still read.

        Returns:
            Whether the thread got the read end, which it closes once its
            read returns.
        """
        with self.lock:
            if self.thread.is_alive() and not self.done:
                self.abandoned = True
                return True

        os.close(self.descriptor)
        return False


def _capture(command: list[str]) -> bytes:
    """Run ``command`` and return what it prints on standard output.

    The output goes through a pipe that a thread of ``_PipeReader`` reads,
    and standard input and error to ``os.devnull``. The process gets
    ``_TPUT_TIMEOUT`` seconds to end, and no more than
    ``_TPUT_OUTPUT_LIMIT`` bytes of its output are kept.

    Args:
        command: The absolute path of the program and its arguments.

    Returns:
        The output, when the process ended with status 0 and printed at
        most ``_TPUT_OUTPUT_LIMIT`` bytes.

    Raises:
        subprocess.TimeoutExpired: When the process does not end within
            ``_TPUT_TIMEOUT`` seconds, or its output cannot be read to its
            end within the same time after that. The process is killed
            and reaped with the same limit.
        subprocess.CalledProcessError: When the process ends with another
            status than 0.
        OSError: When the process cannot be started.
        ValueError: When the process prints more than
            ``_TPUT_OUTPUT_LIMIT`` bytes.
    """
    import subprocess

    reader_end, writer_end = os.pipe()
    try:
        try:
            reader: _PipeReader = _PipeReader(reader_end, _TPUT_OUTPUT_LIMIT)
        except BaseException:
            os.close(reader_end)
            raise

        # The reader owns the read end from here on.
        try:
            process: subprocess.Popen[bytes] = subprocess.Popen(
                command,
                executable=command[0],
                stdin=subprocess.DEVNULL,
                stdout=writer_end,
                stderr=subprocess.DEVNULL,
            )
            try:
                reader.start(process.kill)
            except BaseException:
                _stop(process)
                raise

            status: int = _wait(process)
        finally:
            ended: bool = reader.finish(writer_end)
    finally:
        os.close(writer_end)

    if not ended:
        raise subprocess.TimeoutExpired(command, _TPUT_TIMEOUT)
    if reader.overflow:
        raise ValueError(
            f'{command[0]} printed more than {reader.limit} bytes'
        )
    if status != 0:
        raise subprocess.CalledProcessError(status, command)

    return bytes(reader.data)


def _tput(executable: str, capability: str) -> int:
    """Return the number that ``tput`` prints for ``capability``.

    Args:
        executable: The absolute path of ``tput``.
        capability: The terminfo capability, ``cols`` or ``lines``.

    Returns:
        The value of the capability.

    Raises:
        subprocess.TimeoutExpired: When ``tput`` does not end in time.
        subprocess.CalledProcessError: When ``tput`` ends with another
            status than 0.
        OSError: When ``tput`` cannot be started.
        ValueError: When ``tput`` prints something else than a number, or
            more than ``_TPUT_OUTPUT_LIMIT`` bytes.
    """
    return int(_capture([executable, capability]))


def _is_usable(size: tuple[int | None, int | None]) -> bool:
    """Return whether ``size`` is a size that a terminal can have.

    A terminal without a window size reports zeros, and the environment can
    hold anything. A width or height of zero or less is of no use to a
    caller that divides by it or multiplies a bar with it.

    Args:
        size: A ``(width, height)`` or ``(height, width)`` candidate, where
            ``None`` stands for a number that is not known.

    Returns:
        ``True`` when both numbers are positive.
    """
    first, second = size
    return (
        first is not None and second is not None and first > 0 and second > 0
    )


def _without_last_column(width: int) -> int:
    """Take one column off ``width``, unless it is the only one.

    A progress bar that fills the last column makes some terminals wrap the
    line, so the reported width is one less than the real one. A width of
    one stays, because a width of zero is not usable.

    Args:
        width: The positive width of the terminal.

    Returns:
        The width to report, which is at least 1.
    """
    return width - 1 if width > 1 else width


def _from_environment(name: str) -> int:
    """Return what ``COLUMNS`` or ``LINES`` asks for.

    This is the rule of ``shutil.get_terminal_size``: the value counts when
    ``int()`` takes it and it is positive.

    Args:
        name: The name of the environment variable.

    Returns:
        The requested number of columns or lines, 0 when there is none.
    """
    try:
        value: int = int(os.environ[name])
    except (KeyError, ValueError):
        return 0

    return max(value, 0)


def _stdout_size() -> OptionalDimensions:
    """Ask the terminal on standard output for its size.

    ``shutil.get_terminal_size`` asks the same terminal, but it reports a
    ``COLUMNS`` or ``LINES`` value in place of what the terminal says.

    Returns:
        The ``(width, height)`` as the terminal reports it, which can hold
        a zero, or ``None`` when standard output is not a terminal.
    """
    stream: typing.TextIO | None = sys.__stdout__
    if stream is None:
        return None

    try:
        size: os.terminal_size = os.get_terminal_size(stream.fileno())
    except (ValueError, OSError):
        return None

    return size.columns, size.lines


def _measured(
    size: tuple[int | None, int | None] | None, requested: Dimensions
) -> OptionalDimensions:
    """Turn the size of a terminal into the size to report.

    ``COLUMNS`` and ``LINES`` win over the terminal, each on its own, as
    they do in ``shutil.get_terminal_size``. The last column is taken off.

    Args:
        size: The ``(width, height)`` of the terminal, or ``None`` when it
            could not be measured.
        requested: The ``(width, height)`` from the environment, with 0 for
            a dimension that it does not give.

    Returns:
        The ``(width, height)`` to report, or ``None`` when ``size`` is
        not usable.
    """
    if size is None or not _is_usable(size):
        return None

    width: int = requested[0] or size[0] or 0
    height: int = requested[1] or size[1] or 0
    return _without_last_column(width), height


def get_terminal_size() -> Dimensions:  # pragma: no cover
    """Get the current size of your terminal.

    Multiple returns are not always a good idea, but in this case it greatly
    simplifies the code so I believe it's justified. It's not the prettiest
    function but that's never really possible with cross-platform code.

    The terminal on standard output is asked first. When standard output is
    redirected, the terminal on standard input or standard error is
    measured instead, and after those the controlling terminal. A measured
    width is reported minus one column. Without any terminal the result is
    ``(79, 24)``, where ``COLUMNS`` and ``LINES`` replace the dimension
    they give. Only those two variables do: a terminal that reports one
    number and a zero for the other is not usable, and its one number is
    not carried over to the next terminal or to the default.

    On a platform without the window size ioctl, ``tput`` is asked last,
    and only when a standard stream is a terminal or the ``TERM``
    environment variable is set and not empty, as it is in a Cygwin or
    mintty terminal that hands the process pipes. A process with neither
    gets the default. A ``tput`` that does not answer within a second
    counts as no answer.

    A size counts only when its width and its height are both positive,
    whichever source it comes from. The column is taken off only when
    another one is left, so the width is never 0.

    Returns:
        width, height: Two integers containing width and height
    """
    w: int | None
    h: int | None
    size: OptionalDimensions
    # What `COLUMNS` and `LINES` ask for, 0 where they say nothing. This is
    # read from the environment itself: a number that a terminal reports is
    # never a request.
    requested: Dimensions = (
        _from_environment('COLUMNS'),
        _from_environment('LINES'),
    )

    with contextlib.suppress(Exception):
        # Default to 79 characters for IPython notebooks
        import IPython  # type: ignore[import-not-found]

        ipython = IPython.get_ipython()  # type: ignore[no-untyped-call]
        from ipykernel import zmqshell  # type: ignore[import-not-found]

        if isinstance(ipython, zmqshell.ZMQInteractiveShell):
            return 79, 24
    with contextlib.suppress(Exception):
        # This works for Python 3, but not Pypy3. Probably the best method if
        # it's supported so let's always try
        import shutil

        # `shutil` only asks standard output. With its default fallback a
        # redirected standard output looks like a terminal of 80 by 24, so
        # the fallback is 0, which no terminal reports.
        size = shutil.get_terminal_size(fallback=(0, 0))
        if bool(requested[0]) != bool(requested[1]):
            # `shutil` has put the one value from the environment in place
            # of what the terminal says, which hides a terminal that
            # reports only half a size. Such a terminal is not usable.
            size = _stdout_size()

        # The off by one is needed due to progressbars in some cases, for
        # safety we'll always subtract it.
        size = _measured(size, requested)
        if size is not None:
            return size
    with contextlib.suppress(Exception):
        # Fall back to the COLUMNS/LINES environment variables when set.
        w = converters.to_int(os.environ.get('COLUMNS'))
        h = converters.to_int(os.environ.get('LINES'))
        if _is_usable((w, h)):
            return w, h
    with contextlib.suppress(Exception):
        # Try the optional `blessings` library if it happens to be installed.
        import blessings  # type: ignore[import-untyped]

        terminal = blessings.Terminal()
        size = _measured((terminal.width, terminal.height), requested)
        if size is not None:
            return size
    with contextlib.suppress(Exception):
        # The method can return None so we don't unpack it
        size = _measured(_get_terminal_size_linux(), requested)
        if size is not None:
            return size

    with contextlib.suppress(Exception):
        # Windows detection doesn't always work, let's try anyhow
        size = _measured(_get_terminal_size_windows(), requested)
        if size is not None:
            return size

    if not _has_ioctl() and _may_have_terminal():
        # needed for window's python in cygwin's xterm! Where the ioctl
        # exists it has answered above: no terminal is attached, and `tput`
        # would only print the size from the terminfo entry. It prints that
        # for a process without a terminal on any platform, so it is only
        # asked when a standard stream is a terminal or `TERM` is set. In
        # that xterm the streams can be pipes, and `TERM` is all there is.
        with contextlib.suppress(Exception):
            size = _measured(_get_terminal_size_tput(), requested)
            if size is not None:
                return size

    return (
        _without_last_column(requested[0] or _DEFAULT[0]),
        requested[1] or _DEFAULT[1],
    )


#: The access to ``CONOUT$``: ``GENERIC_READ | GENERIC_WRITE``.
_CONSOLE_ACCESS: int = 0x80000000 | 0x40000000
#: The sharing of ``CONOUT$``: ``FILE_SHARE_READ | FILE_SHARE_WRITE``.
_CONSOLE_SHARING: int = 0x1 | 0x2
#: ``OPEN_EXISTING``, the console exists or the open fails.
_OPEN_EXISTING: int = 3
#: ``INVALID_HANDLE_VALUE`` as the ``int`` that ``ctypes`` returns for it.
_INVALID_HANDLE: int = -1


def _console_window(kernel32: typing.Any, handle: int) -> OptionalDimensions:
    """Return the size of the visible window of a console screen buffer.

    Args:
        kernel32: The ``kernel32`` library of ``ctypes.windll``.
        handle: A handle that may belong to a console screen buffer.

    Returns:
        The ``(width, height)`` in cells, or ``None`` when ``handle`` is
        not a console screen buffer.
    """
    import ctypes
    import struct

    csbi = ctypes.create_string_buffer(22)
    if not kernel32.GetConsoleScreenBufferInfo(handle, csbi):
        return None

    (_, _, _, _, _, left, top, right, bottom, _, _) = struct.unpack(
        'hhhhHhhhhhh', csbi.raw
    )
    # The window is given by its first and last cell, both inclusive.
    return right - left + 1, bottom - top + 1


def _attached_console_window(kernel32: typing.Any) -> OptionalDimensions:
    """Return the size of the console that the process is attached to.

    ``CONOUT$`` opens the active screen buffer of that console, whatever
    the standard handles of the process point to, so it measures a console
    of which standard output and standard error are both redirected. The
    handle is closed again in every case.

    Args:
        kernel32: The ``kernel32`` library of ``ctypes.windll``.

    Returns:
        The ``(width, height)`` in cells, or ``None`` when the process has
        no console.
    """
    handle: int = kernel32.CreateFileW(
        'CONOUT$',
        _CONSOLE_ACCESS,
        _CONSOLE_SHARING,
        None,
        _OPEN_EXISTING,
        0,
        None,
    )
    if handle == _INVALID_HANDLE:
        return None

    try:
        return _console_window(kernel32, handle)
    finally:
        kernel32.CloseHandle(handle)


def _get_terminal_size_windows() -> OptionalDimensions:  # pragma: no cover
    """Return the terminal size on Windows via the Win32 console API.

    The size is that of the visible window of the console on standard
    error, not of its scrollback buffer. When standard error is not a
    console, the console that the process is attached to is measured
    through ``CONOUT$``, which finds it when standard output and standard
    error are both redirected.

    Returns:
        The ``(width, height)`` in cells, or ``None`` if it cannot be read,
        which is any failure, also of the console calls themselves.
    """
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        # stdin handle is -10
        # stdout handle is -11
        # stderr handle is -12
        size: OptionalDimensions = _console_window(
            kernel32, kernel32.GetStdHandle(-12)
        )
        if size is None:
            size = _attached_console_window(kernel32)
    except Exception:
        return None

    return size


def _get_terminal_size_tput() -> OptionalDimensions:  # pragma: no cover
    """Return the terminal size by shelling out to ``tput``.

    This is mainly needed for Windows Python running under Cygwin's xterm.
    ``tput`` is started by the absolute path that ``_find_tput`` finds,
    and not at all when it finds none. Each ``tput`` call is given
    ``_TPUT_TIMEOUT`` seconds, and a call that takes longer counts as no
    answer.

    Returns:
        The ``(width, height)`` in cells, or ``None`` on any failure.
    """
    executable: str | None = _find_tput()
    if executable is None:
        return None

    # get terminal width src: http://stackoverflow.com/questions/263890/
    try:
        w = _tput(executable, 'cols')
        h = _tput(executable, 'lines')
    except Exception:
        return None
    else:
        return w, h


def _get_terminal_size_linux() -> OptionalDimensions:  # pragma: no cover
    """Return the terminal size on Unix-likes via ``ioctl`` or the environment.

    Tries ``TIOCGWINSZ`` on the standard file descriptors, then the controlling
    terminal, then the ``LINES``/``COLUMNS`` environment variables. Every
    answer is checked on its own: a descriptor whose terminal reports no
    usable size, such as the zeros of a terminal without a window size, does
    not stop the search.

    Returns:
        The ``(width, height)`` in cells, or ``None`` if every method fails.
    """

    def ioctl_gwinsz(fd: int) -> OptionalDimensions:
        """Query ``fd`` for its window size via the ``TIOCGWINSZ`` ioctl.

        Returns:
            The usable ``(rows, cols)`` window size, or ``None`` if the
            ioctl fails or reports a size that is not positive.
        """
        try:
            import fcntl
            import struct
            import termios

            # The kernel writes a `winsize` of four unsigned shorts: rows,
            # columns and the size in pixels. A shorter buffer is an
            # overflow, which Python 3.14 reports as a SystemError.
            rows, cols, _, _ = struct.unpack(
                'HHHH', fcntl.ioctl(fd, termios.TIOCGWINSZ, bytes(8))
            )
        except Exception:
            return None

        return (rows, cols) if _is_usable((rows, cols)) else None

    size: OptionalDimensions = None
    for standard_fd in (0, 1, 2):
        size = ioctl_gwinsz(standard_fd)
        if size is not None:
            break

    if size is None:
        with contextlib.suppress(Exception):
            fd = os.open(os.ctermid(), os.O_RDONLY)
            size = ioctl_gwinsz(fd)
            os.close(fd)
    if size is None:
        try:
            size = int(os.environ['LINES']), int(os.environ['COLUMNS'])
        except Exception:
            return None

        if not _is_usable(size):
            return None

    return size[1], size[0]
