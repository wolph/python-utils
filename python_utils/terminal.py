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

import builtins
import contextlib
import os
import sys
import typing

if typing.TYPE_CHECKING:
    import collections.abc
    import subprocess


def __getattr__(name: str) -> typing.Any:
    """Import ``converters`` on first access, as 5.0.0 offered it (PEP 562).

    ``get_terminal_size`` imports it only in the one probe that needs it,
    so an import of this module does not load ``re`` and ``decimal``.

    Raises:
        AttributeError: For any other name.
    """
    if name == 'converters':
        from . import converters

        return converters

    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')


#: A terminal size as ``(width, height)`` in character cells.
Dimensions = tuple[int, int]
#: A ``Dimensions`` tuple, or ``None`` if the size could not be determined.
OptionalDimensions = Dimensions | None
#: A raw terminal size as ``(width, height)`` strings, before ``int`` casting.
_StrDimensions = tuple[str, str]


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
#: ``tput`` once ``tput`` has ended, to end the reading of its output, where
#: the end is signalled in that pipe itself.
_TOKEN_SIZE: int = 16
#: The longest step, in seconds, of the wait of a reader that a selector
#: waits for, between two looks at whether the parent has given the read
#: ends up.
_POLL_INTERVAL: float = 0.1
#: The first and the longest pause, in seconds, of a reader that peeks a
#: pipe no selector can wait for, as on Windows, while the pipe is empty.
#: The pause doubles from the first to the longest and starts over after
#: every read, so output is read within a few milliseconds of its arrival.
_PEEK_PAUSES: tuple[float, float] = (0.001, 0.01)
#: Whether the end of the reading is signalled in the output pipe itself.
#: Windows cannot wait for two pipes at once, so it writes a token there.
#: Elsewhere a separate control pipe carries the signal, and every byte of
#: the output pipe counts as output (R9-PIPE-01).
_SHARED_PIPE: bool = os.name == 'nt'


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

    A process that does not end once it is killed is left behind. An error
    of the kill or of the wait is suppressed, so that the exception that
    made the caller stop the process is the one that is raised, and the
    wait follows even a kill that failed (PR85-R9-PIPE-INTERRUPT).

    Args:
        process: The child process.
    """
    with contextlib.suppress(Exception):
        process.kill()
    with contextlib.suppress(Exception):
        process.wait(timeout=_TPUT_TIMEOUT)


def _wait(process: subprocess.Popen[bytes]) -> int:
    """Wait ``_TPUT_TIMEOUT`` seconds for ``process`` to end.

    Args:
        process: The child process.

    Returns:
        The exit status of the process.

    Raises:
        subprocess.TimeoutExpired: When the process does not end in time.
        BaseException: Whatever else the wait raises, such as
            ``KeyboardInterrupt``. Either way the process is killed and
            reaped with the same limit first (PR85-R9-PIPE-INTERRUPT).
    """
    try:
        return process.wait(timeout=_TPUT_TIMEOUT)
    except BaseException:
        _stop(process)
        raise


class _PipeReader:
    """Read the output of a child process from a pipe, in a thread.

    The thread keeps the first ``limit`` bytes and reads every further
    byte only to drop it, so neither the child nor a descendant that
    inherited the pipe can block on it or make the parent hold more. When
    more than ``limit`` bytes arrive, the child is killed.

    The parent keeps the write end of the pipe open and ends the reading with a
    signal once the child has ended. No end of file is awaited, which a
    descendant that holds the write end could put off for as long as it runs.
    Where ``shared`` is false, the signal is a byte on a separate control pipe,
    which is closed after it, so a process that holds a copy of the write end
    of the control pipe cannot keep the signal away (PR85-R12-PIPE-FORK). The
    thread waits for both pipes at once and, once the signal arrives, reads
    what the output pipe already holds without waiting for more, so every byte
    that the child wrote before it ended counts, and every byte of the output
    pipe is output: the limit holds to the byte. Where ``shared`` is true, as
    on Windows, the signal is a token of random bytes in the output pipe
    itself. The token is new for every reader, so no output contains it by
    chance, and its first byte is nowhere else in it, so the token cannot
    overlap itself and no byte of output is taken for its start
    (PR85-R13-PIPE-TOKEN-OVERLAP). The longest end of the output that is a
    start of the token waits for the next bytes, so the overflow check can
    lag by ``len(token) - 1`` bytes at most.

    The descriptors of the read ends are closed by the parent once the
    thread has ended, or by the thread itself when the parent gave up on
    it, never while the thread may still read them: a descriptor that is
    closed under a read can be reused for another file. Where a selector
    can wait for a pipe, the thread stops within ``_POLL_INTERVAL``
    seconds of the parent giving up on it, on a control pipe that no
    signal reached and on a shared pipe whose token never came because
    ``os.dup`` failed (PR85-R12-PIPE-FORK). On Windows, where no
    selector can wait for a pipe, the thread asks ``PeekNamedPipe`` how
    many bytes the pipe holds and reads only those, so it stops in the
    same way (PR85-R11-PIPE-ABANDON). Only where a pipe can neither be
    selected nor peeked does such a thread keep its read end until the
    end of the pipe, which a descendant that holds a write end can put off
    for as long as it runs.
    """

    def __init__(self, descriptor: int, limit: int, shared: bool) -> None:
        """Prepare to read ``descriptor``, keeping ``limit`` bytes at most.

        Args:
            descriptor: The read end of the pipe, owned by the reader now.
            limit: The most bytes of output that are valid.
            shared: Whether the signal travels in the output pipe itself.
        """
        import math
        import threading

        self.descriptor: int = descriptor
        self.limit: int = limit
        self.shared: bool = shared
        self.token: bytes = (
            _without_overlap(os.urandom(_TOKEN_SIZE)) if shared else b''
        )
        #: The bytes that may be the start of the token, not yet output.
        self.pending: bytes = b''
        self.data: bytearray = bytearray()
        self.total: int = 0
        self.failed: bool = False
        #: Whether the deadline stopped the reading of queued output.
        self.cut_short: bool = False
        #: When the reading of queued output stops, set by ``finish``.
        self.deadline: float = math.inf
        self.on_overflow: collections.abc.Callable[[], object] | None = None
        self.lock: threading.Lock = threading.Lock()
        self.done: bool = False
        self.abandoned: bool = False
        self.thread: threading.Thread = threading.Thread(
            target=self.run, name='python-utils-tput-reader', daemon=True
        )
        # Last, so that nothing after it can fail and leave it open.
        self.control: tuple[int, int] | None = None if shared else os.pipe()
        self.signalled: bool = shared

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
        """Read up to the signal or the end of the pipe, then hand back."""
        try:
            if self.control is None:
                self.read_shared()
            else:
                self.select(self.control[0])
        except OSError:
            self.failed = True
        finally:
            with self.lock:
                self.done = True
                if self.abandoned:
                    self.close()

    def select(self, control: int) -> None:
        """Read the output pipe until its end or the signal on ``control``.

        The wait takes steps of ``_POLL_INTERVAL`` seconds at most, and
        the thread stops once the parent has given it up, also when no
        signal arrives because a process holds copies of both write ends
        (PR85-R12-PIPE-FORK).

        Args:
            control: The read end of the control pipe.
        """
        import selectors

        os.set_blocking(self.descriptor, False)
        with selectors.DefaultSelector() as selector:
            selector.register(self.descriptor, selectors.EVENT_READ)
            selector.register(control, selectors.EVENT_READ)
            while not self.abandoned:
                ready: set[int] = {
                    key.fd for key, _ in selector.select(_POLL_INTERVAL)
                }
                if control in ready:
                    self.drain()
                    return
                if self.descriptor in ready and self.read_available():
                    return

            self.cut_short = True

    def read_shared(self) -> None:
        """Read a pipe that carries the token, up to it or the end.

        Where a selector can wait for the pipe, the pipe does not block
        and the thread waits for it in steps of ``_POLL_INTERVAL`` seconds
        at most, and stops once the parent has given the read end up. So
        a token that never came, because ``os.dup`` failed, does not keep
        the thread and the read end alive past the deadline of the
        cleanup while a descendant holds the write end
        (PR85-R11-PIPE-ABANDON). Where a selector cannot wait for a pipe,
        as on Windows, ``read_peeking`` takes over.
        """
        import selectors

        with selectors.DefaultSelector() as selector:
            try:
                selector.register(self.descriptor, selectors.EVENT_READ)
                selector.select(0)
                os.set_blocking(self.descriptor, False)
            except (AttributeError, OSError, ValueError):
                self.read_peeking(_pipe_peek(self.descriptor))
                return

            while not self.abandoned:
                ended: bool | None = self.read_if_ready()
                if ended is None:
                    selector.select(_POLL_INTERVAL)
                elif ended:
                    return

            self.give_up()

    def read_peeking(
        self, peek: collections.abc.Callable[[], int | None] | None
    ) -> None:
        """Read a pipe that no selector can wait for, as on Windows.

        With ``peek``, which tells how many bytes the pipe holds, a read
        is made only when it does not wait. While the pipe is empty the
        thread pauses for the times of ``_PEEK_PAUSES`` and checks after
        each pause whether the parent gave it up, so a descendant that
        holds the write end cannot keep the thread and the read end alive
        (PR85-R11-PIPE-ABANDON). A pipe whose writers are all gone cannot
        be peeked, and then the read finds its end. Without ``peek`` every
        read waits for data or the end of the pipe.

        Args:
            peek: What ``_pipe_peek`` returned for the read end.
        """
        import time

        if peek is None:
            while not self.read():
                pass
            return

        first, longest = _PEEK_PAUSES
        pause: float = first
        while not self.abandoned:
            if peek() == 0:
                time.sleep(pause)
                pause = min(pause * 2, longest)
            elif self.read():
                return
            else:
                pause = first

        self.give_up()

    def give_up(self) -> None:
        """End a reading that the parent gave up before its end.

        The bytes held back as a possible start of the token are output,
        as at the end of the pipe.
        """
        self.cut_short = True
        self.keep(self.pending)
        self.pending = b''

    def read_if_ready(self) -> bool | None:
        """Read one chunk of a pipe that carries the token, without waiting.

        Returns:
            What ``read`` returns, or ``None`` when the pipe holds nothing
            yet.
        """
        try:
            return self.read()
        except BlockingIOError:
            return None

    def read_available(self) -> bool:
        """Read one chunk of the output pipe without waiting.

        Returns:
            ``True`` at the end of the pipe.
        """
        try:
            chunk: bytes = os.read(self.descriptor, _READ_SIZE)
        except BlockingIOError:
            return False

        self.keep(chunk)
        return not chunk

    def drain(self) -> None:
        """Read what the output pipe holds, under the deadline and limit."""
        import time

        while not self.overflow:
            if time.monotonic() >= self.deadline:
                self.cut_short = True
                return
            try:
                chunk: bytes = os.read(self.descriptor, _READ_SIZE)
            except BlockingIOError:
                return
            if not chunk:
                return
            self.keep(chunk)

    def read(self) -> bool:
        """Read one chunk of a pipe that carries the token as well.

        The longest end of the bytes read that is a start of the token
        waits for the next chunk. Every other byte is output.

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

        cut: int = len(buffer) - _token_start(buffer, self.token)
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
        """End the reading, and close the read ends or hand them over.

        One deadline of ``_TPUT_TIMEOUT`` seconds covers the signal and
        the wait for the thread together.

        Args:
            writer: The write end of the output pipe, which the parent
                keeps.

        Returns:
            Whether the thread read up to the signal, or the end of the
            pipe, within the deadline.
        """
        import time

        self.deadline = time.monotonic() + _TPUT_TIMEOUT
        try:
            if self.thread.is_alive():
                self.signal(writer)
                self.thread.join(
                    timeout=max(self.deadline - time.monotonic(), 0)
                )
        finally:
            handed_over: bool = self.release()

        return (
            not handed_over
            and self.done
            and not self.failed
            and not self.cut_short
        )

    def signal(self, writer: int) -> None:
        """Tell the thread that the child has ended.

        A byte is written on the control pipe, which is closed then,
        neither of which waits. The token is
        written by a thread of its own on a copy of ``writer``, and waited
        for until the deadline, so a pipe that does not take it cannot
        hold the parent.

        Args:
            writer: The write end of the output pipe.
        """
        import threading
        import time

        if self.control is not None:
            self.close_control_writer()
            return

        duplicate: int = os.dup(writer)

        def write() -> None:
            try:
                with contextlib.suppress(OSError):
                    os.write(duplicate, self.token)
            finally:
                os.close(duplicate)

        try:
            writing: threading.Thread = threading.Thread(
                target=write, name='python-utils-tput-signal', daemon=True
            )
            writing.start()
        except BaseException:
            os.close(duplicate)
            raise

        writing.join(timeout=max(self.deadline - time.monotonic(), 0))

    def close_control_writer(self) -> None:
        """Write a byte on the control pipe and close its write end, once.

        The byte is the signal, as a process that the child forked
        without ``exec`` can hold a copy of the write end, which keeps the
        control pipe from its end (PR85-R12-PIPE-FORK). One byte fits in
        the empty pipe, so the write does not wait. When it fails, the
        closing is still the signal, and the thread stops once the parent
        gives it up.
        """
        if not self.signalled and self.control is not None:
            self.signalled = True
            try:
                with contextlib.suppress(OSError):
                    os.write(self.control[1], b'\0')
            finally:
                os.close(self.control[1])

    def close(self) -> None:
        """Close the read ends of the output and the control pipe."""
        try:
            os.close(self.descriptor)
        finally:
            if self.control is not None:
                os.close(self.control[0])

    def release(self) -> bool:
        """Close the read ends, or hand them to a thread that may still read.

        The write end of the control pipe is the parent's, and is closed
        here in any case.

        Returns:
            Whether the thread got the read ends, which it closes once its
            read returns.
        """
        try:
            self.close_control_writer()
        finally:
            with self.lock:
                handed_over: bool = self.thread.is_alive() and not self.done
                self.abandoned = handed_over

            if not handed_over:
                self.close()

        return handed_over


def _pipe_peek(
    descriptor: int,
) -> collections.abc.Callable[[], int | None] | None:
    """Return a function that tells how many bytes a Windows pipe holds.

    It asks ``PeekNamedPipe`` of ``kernel32`` for the handle of
    ``descriptor``, which does not wait. The function returns ``None``
    when the pipe cannot be peeked, as when all its writers are gone.

    Args:
        descriptor: The read end of a pipe.

    Returns:
        The function, or ``None`` where ``msvcrt`` or ``ctypes.windll`` is
        missing, as everywhere but on Windows.
    """
    import importlib

    try:
        # `msvcrt` first, so ctypes is not loaded where it cannot help.
        msvcrt: typing.Any = importlib.import_module('msvcrt')
        import ctypes

        windll: typing.Any = vars(ctypes)['windll']
        # A pointer, since a handle can be wider than the C `int` that
        # ctypes passes a Python `int` as.
        handle: ctypes.c_void_p = ctypes.c_void_p(
            msvcrt.get_osfhandle(descriptor)
        )
        peek_named_pipe: typing.Any = windll.kernel32.PeekNamedPipe
    except (ImportError, KeyError, AttributeError, OSError):
        return None

    def peek() -> int | None:
        """Return the bytes that the pipe holds, or ``None`` on failure."""
        available: ctypes.c_ulong = ctypes.c_ulong(0)
        if not peek_named_pipe(
            handle, None, 0, None, ctypes.byref(available), None
        ):
            return None

        return available.value

    return peek


def _without_overlap(token: bytes) -> bytes:
    """Return ``token`` with its first byte nowhere else in it.

    Every other copy of the first byte is changed in its lowest bit. An end
    of such a token that is also its start would begin with the first byte
    at a later position, so there is none, and ``bytes.find`` cannot match
    the token early across the end of the output and the token. A token
    whose first byte is unique already is returned as it is.

    Args:
        token: Random bytes, at least one.

    Returns:
        The token that the reader looks for.
    """
    first: bytes = token[:1]
    return first + token[1:].replace(first, bytes([token[0] ^ 1]))


def _token_start(buffer: bytes, token: bytes) -> int:
    """Return how long the longest end of ``buffer`` that starts ``token`` is.

    Args:
        buffer: The bytes read so far that are not output yet.
        token: The token that ends the output.

    Returns:
        The length, shorter than ``token``.
    """
    for length in range(min(len(token) - 1, len(buffer)), 0, -1):
        if buffer.endswith(token[:length]):
            return length

    return 0


def _release(
    reader: _PipeReader | int, writer_end: int, unwinding: bool
) -> bool:
    """Finish the reader and close the write end, each step on its own.

    Every step is tried, also after the other failed, so a failing signal
    to the reader still closes the write end. While the capture unwinds
    from an error of its own, such as the ``KeyboardInterrupt`` of the
    wait, an error of a step is dropped, so the original error is the one
    that propagates (PR85-R10-PIPE-01). Otherwise the first error of a
    step is raised, once both were tried.

    Args:
        reader: The reader of the output pipe, or the read end itself when
            no reader could be made, which is then closed.
        writer_end: The write end of the output pipe.
        unwinding: Whether the capture is unwinding from an error.

    Returns:
        What ``reader.finish`` returned, and ``False`` without a reader or
        when it failed.

    Raises:
        Exception: The first error of a step, when not unwinding.
    """
    ended: bool = False
    errors: list[Exception] = []
    try:
        if isinstance(reader, int):
            _close_into(errors, reader)
        else:
            try:
                ended = reader.finish(writer_end)
            except Exception as error:
                errors.append(error)
    finally:
        # Also after a second interruption, which propagates.
        _close_into(errors, writer_end)

    if errors and not unwinding:
        raise errors[0]

    return ended


def _close_into(errors: list[Exception], descriptor: int) -> None:
    """Close ``descriptor``, and add the error to ``errors`` if that fails.

    Args:
        errors: The errors of the cleanup so far.
        descriptor: The descriptor to close.
    """
    try:
        os.close(descriptor)
    except OSError as error:
        errors.append(error)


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
        reader: _PipeReader = _PipeReader(
            reader_end, _TPUT_OUTPUT_LIMIT, _SHARED_PIPE
        )
    except BaseException:
        _release(reader_end, writer_end, unwinding=True)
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
    except BaseException:
        _release(reader, writer_end, unwinding=True)
        raise

    ended: bool = _release(reader, writer_end, unwinding=False)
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
    found: str | None = os.environ.get(name)
    if found is None:
        return 0

    try:
        value: int = int(found)
    except ValueError:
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


def _as_reported(
    size: tuple[int | None, int | None] | None,
) -> OptionalDimensions:
    """Return the size that ``blessings`` or ``tput`` reports, if usable.

    These report a size of their own, as 4.2.2 returned it: no column is
    taken off, and ``COLUMNS`` and ``LINES``, which both read themselves,
    replace nothing (PR85-R10-DOCS-01). Only a size whose width and height
    are both positive counts (S6).

    Args:
        size: The ``(width, height)``, or ``None`` when there is none.

    Returns:
        ``size``, or ``None`` when it is not usable.
    """
    if size is None or not _is_usable(size):
        return None

    return size[0] or 0, size[1] or 0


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


def _in_notebook() -> bool:
    """Return whether this process is the kernel of an IPython notebook.

    A notebook has imported ``IPython`` already, so a module that is not
    loaded means no notebook, without the cost of a failed import on every
    call of ``get_terminal_size``. 4.2.2 imported ``IPython`` here, which
    also loaded it on the first call wherever it was installed.

    Returns:
        ``True`` when the shell of ``IPython`` is a notebook kernel.
    """
    loaded: typing.Any = sys.modules.get('IPython')
    if loaded is None:
        return False

    import importlib

    shell: object = loaded.get_ipython()
    zmqshell: typing.Any = importlib.import_module('ipykernel.zmqshell')
    return isinstance(shell, zmqshell.ZMQInteractiveShell)


#: The search state, ``sys.path``, ``sys.meta_path``,
#: ``sys.path_hooks`` and ``builtins.__import__``, under which the import
#: system last found no ``blessings`` at all, or ``None``, as the one item of
#: a list.
_blessings_missing: list[tuple[object, ...] | None] = [None]


def _import_blessings() -> typing.Any:
    """Import the optional ``blessings`` library, or tell it is missing.

    A failed search of the import system costs more than all the other
    probes of ``get_terminal_size`` together, so a search that found no
    ``blessings`` is remembered with the search state it ran under, and
    repeated only once that state changes. ``sys.modules`` is asked first
    on every call, so a ``blessings`` that is imported, or blocked with
    ``None``, counts as it does for an ``import`` statement.

    Returns:
        The module, or ``None`` when an earlier search under the same
        search state found nothing.

    Raises:
        ImportError: When the import fails.
    """
    state: tuple[object, ...] | None = None
    if 'blessings' not in sys.modules:
        state = (
            tuple(sys.path),
            tuple(sys.meta_path),
            tuple(sys.path_hooks),
            builtins.__import__,
        )
        if state == _blessings_missing[0]:
            return None

    try:
        import blessings  # type: ignore[import-untyped]
    except ModuleNotFoundError as error:
        if state is not None and error.name == 'blessings':
            _blessings_missing[0] = state
        raise

    return blessings


def get_terminal_size() -> Dimensions:  # noqa: C901 - one flat chain of probes, each in its own try  # pragma: no cover
    """Get the current size of your terminal.

    Multiple returns are not always a good idea, but in this case it greatly
    simplifies the code so I believe it's justified. It's not the prettiest
    function but that's never really possible with cross-platform code.

    The terminal on standard output is asked first. When standard output is
    redirected, the terminal on standard input or standard error is
    measured instead, and after those the controlling terminal. A measured
    width is reported minus one column. The optional ``blessings`` library
    and ``tput`` report a size of their own, which is returned as they
    report it, as in 4.2.2. Without any terminal the result is
    ``(79, 24)``, where ``COLUMNS`` and ``LINES`` replace the dimension
    they give. Only those two variables do: a terminal that reports one
    number and a zero for the other is not usable, and its one number is
    not carried over to the next terminal or to the default.

    On a platform without the window size ioctl, ``tput`` is asked last,
    and only when a standard stream is a terminal or the ``TERM``
    environment variable is set and not empty, as it is in a Cygwin or
    mintty terminal that hands the process pipes. A process with neither
    gets the default. A ``tput`` that does not answer within a second
    counts as no answer, and so does one that prints more than 64 bytes,
    which is killed once those bytes are read. ``tput`` is started by its
    absolute path, found only in the absolute directories of ``PATH``, with
    the bare extensions of ``PATHEXT`` on Windows.

    An IPython notebook gets ``(79, 24)`` before any other source is asked.
    The notebook is only looked for when ``IPython`` was imported already,
    as it is in a notebook, so a process without ``IPython`` imports
    nothing for it. With ``IPython`` loaded, ``ipykernel.zmqshell`` is
    imported to tell a notebook kernel from another shell, as in 4.2.2.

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

    # Every probe below is guarded by `try`/`except Exception`, which is what
    # `contextlib.suppress(Exception)` does without its object and calls.
    try:
        # Default to 79 characters for IPython notebooks
        if _in_notebook():
            return 79, 24
    except Exception:
        # This source failed, so the next one is tried.
        pass
    try:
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
    except Exception:
        # This source failed, so the next one is tried.
        pass
    try:
        # Fall back to the COLUMNS/LINES environment variables when set.
        # `to_int(None)` is 0, so without either variable nothing is usable.
        columns: str | None = os.environ.get('COLUMNS')
        lines: str | None = os.environ.get('LINES')
        if columns is not None or lines is not None:
            # Imported only here, the one probe that needs it, so an
            # import of this module does not load `re` and `decimal`.
            # Read through the module, so a replaced `converters` attribute
            # wins and `__getattr__` imports it otherwise.
            module: typing.Any = sys.modules[__name__]
            converters: typing.Any = module.converters
            w = converters.to_int(columns)
            h = converters.to_int(lines)
            if _is_usable((w, h)):
                return w, h
    except Exception:
        # This source failed, so the next one is tried.
        pass
    try:
        # The method can return None so we don't unpack it
        size = _measured(_get_terminal_size_linux(), requested)
        if size is not None:
            return size
    except Exception:
        # This source failed, so the next one is tried.
        pass

    try:
        # Windows detection doesn't always work, let's try anyhow
        size = _measured(_get_terminal_size_windows(), requested)
        if size is not None:
            return size
    except Exception:
        # This source failed, so the next one is tried.
        pass

    try:
        # Try the optional `blessings` library if it happens to be installed.
        # It comes after the terminals that can be measured, so a redirected
        # standard output gets the size of standard error (S5,
        # PR85-R14-TERMINAL-PROBE-ORDER).
        blessings: typing.Any = _import_blessings()
        if blessings is not None:
            terminal = blessings.Terminal()
            size = _as_reported((terminal.width, terminal.height))
            if size is not None:
                return size
    except Exception:
        # This source failed, so the next one is tried.
        pass

    if not _has_ioctl() and _may_have_terminal():
        # needed for window's python in cygwin's xterm! Where the ioctl
        # exists it has answered above: no terminal is attached, and `tput`
        # would only print the size from the terminfo entry. It prints that
        # for a process without a terminal on any platform, so it is only
        # asked when a standard stream is a terminal or `TERM` is set. In
        # that xterm the streams can be pipes, and `TERM` is all there is.
        try:
            size = _as_reported(_get_terminal_size_tput())
            if size is not None:
                return size
        except Exception:
            # This source failed, so the next one is tried.
            pass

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


def _get_terminal_size_linux() -> OptionalDimensions:  # noqa: C901 - the probes are a flat chain, split up they lose the fallthrough  # pragma: no cover
    """Return the terminal size on Unix-likes via ``ioctl`` or the environment.

    Tries ``TIOCGWINSZ`` on the standard file descriptors, then the controlling
    terminal, then the ``LINES``/``COLUMNS`` environment variables. Every
    answer is checked on its own: a descriptor whose terminal reports no
    usable size, such as the zeros of a terminal without a window size, does
    not stop the search.

    Returns:
        The ``(width, height)`` in cells, or ``None`` if every method fails.
    """
    modules: tuple[typing.Any, typing.Any, typing.Any] | None
    try:
        # Imported once per call, not once per descriptor.
        import fcntl
        import struct
        import termios

        modules = fcntl, struct, termios
    except Exception:
        modules = None

    def ioctl_gwinsz(fd: int) -> OptionalDimensions:
        """Query ``fd`` for its window size via the ``TIOCGWINSZ`` ioctl.

        Returns:
            The usable ``(rows, cols)`` window size, or ``None`` if the
            ioctl fails or reports a size that is not positive.
        """
        if modules is None:
            return None

        fcntl: typing.Any
        struct: typing.Any
        termios: typing.Any
        fcntl, struct, termios = modules
        try:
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
        try:
            fd = os.open(os.ctermid(), os.O_RDONLY)
            try:
                size = ioctl_gwinsz(fd)
            except BaseException:
                # An interrupt from the ioctl passes the handlers for
                # `Exception`, so the descriptor is closed here, and a
                # close that fails does not replace the interrupt
                # (PR85-R14-CONTROLLING-FD).
                with contextlib.suppress(OSError):
                    os.close(fd)
                raise
            os.close(fd)
        except Exception:
            # This source failed, so the next one is tried.
            pass
    if size is None:
        lines: str | None = os.environ.get('LINES')
        columns: str | None = os.environ.get('COLUMNS')
        if lines is None or columns is None:
            return None

        try:
            size = int(lines), int(columns)
        except Exception:
            return None

        if not _is_usable(size):
            return None

    return size[1], size[0]
