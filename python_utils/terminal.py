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
#: The most bytes of ``tput`` output that are read. A terminal dimension
#: with its line end fits many times over, and longer output is no answer.
_TPUT_OUTPUT_LIMIT: int = 64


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
    ``\\bin`` is on the drive of the working directory.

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


def _executable_names(
    name: str, windows: bool, pathext: str | None
) -> list[str]:
    """Return the file names that a program called ``name`` can have.

    Args:
        name: The name of the program, without an extension.
        windows: Whether the extensions of ``PATHEXT`` apply.
        pathext: The value of ``PATHEXT``, ``None`` when it is not set.

    Returns:
        ``name`` itself, or on Windows ``name`` with every extension of
        ``PATHEXT`` in its order.
    """
    if not windows:
        return [name]

    extensions: list[str] = (pathext or _DEFAULT_PATHEXT).split(';')
    return [name + extension for extension in extensions if extension]


def _find_tput() -> str | None:
    """Return the absolute path of the ``tput`` program.

    Only the absolute directories of ``PATH`` are searched, in their
    order, and never the working directory, which Windows searches first
    for a program that is started by its bare name.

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
            candidate: str = os.path.join(directory, name)
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate

    return None


def _tput(executable: str, capability: str) -> int:
    """Return the number that ``tput`` prints for ``capability``.

    The output goes to a temporary file, and standard input and error to
    ``os.devnull``. No pipe is read until its end, which a descendant of
    ``tput`` that inherits it could hold off for as long as it runs, so
    the wait is for the process alone and its file is read after it has
    ended. The output counts only when ``tput`` ends with status 0, and
    at most ``_TPUT_OUTPUT_LIMIT`` bytes of it are read.

    Args:
        executable: The absolute path of ``tput``.
        capability: The terminfo capability, ``cols`` or ``lines``.

    Returns:
        The value of the capability.

    Raises:
        subprocess.TimeoutExpired: When ``tput`` does not end within
            ``_TPUT_TIMEOUT`` seconds. The process is killed and waited
            for with the same limit.
        subprocess.CalledProcessError: When ``tput`` ends with another
            status than 0.
        OSError: When ``tput`` cannot be started.
        ValueError: When ``tput`` prints something else than a number, or
            more than ``_TPUT_OUTPUT_LIMIT`` bytes.
    """
    import subprocess
    import tempfile

    with tempfile.TemporaryFile() as output:
        process: subprocess.Popen[bytes] = subprocess.Popen(
            [executable, capability],
            executable=executable,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.DEVNULL,
        )
        try:
            status: int = process.wait(timeout=_TPUT_TIMEOUT)
        except subprocess.TimeoutExpired:
            process.kill()
            # Reap the process, with a limit as well: a process that does
            # not end once it is killed is left behind.
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=_TPUT_TIMEOUT)

            raise

        if status != 0:
            raise subprocess.CalledProcessError(
                status, [executable, capability]
            )

        # The process wrote through a descriptor of its own, which moved
        # the position of the file that both share. One byte more than the
        # limit is read to tell output of the limit from longer output.
        output.seek(0)
        answer: bytes = output.read(_TPUT_OUTPUT_LIMIT + 1)
        if len(answer) > _TPUT_OUTPUT_LIMIT:
            raise ValueError(
                f'tput printed more than {_TPUT_OUTPUT_LIMIT} bytes'
            )

        return int(answer)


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
