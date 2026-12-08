"""Tests for the terminal size detection in ``python_utils.terminal``.

No test looks at the terminal that runs the tests. The in-process tests
replace every source of a size with a stub, and the subprocess tests hand
their child a pseudo-terminal with a window size of its own.

The subprocess tests need POSIX pseudo-terminals and carry the
``needs_pty`` mark, which skips them where ``pty``, ``fcntl`` or ``termios``
does not exist, as on native Windows. The tests with stubs run everywhere.
"""

import builtins
import collections.abc
import contextlib
import ctypes
import importlib.util
import os
import pathlib
import selectors
import shutil
import struct
import subprocess
import sys
import types
import typing

import pytest

from python_utils import terminal

#: The ``TIOCGWINSZ`` request number that the ``termios`` stub hands out.
TIOCGWINSZ: int = 0x5413
#: The file descriptor that the stub of ``os.open`` returns for the
#: controlling terminal.
CONTROLLING_FD: int = 987654
#: The ``PATHEXT`` of the ``fake`` fixture, spelled as the extension of its
#: Windows ``tput``.
WINDOWS_PATHEXT: str = '.exe'


class FakeTerminal:
    """Every source that ``get_terminal_size`` can ask, under test control.

    Attributes:
        stdout: The ``(columns, lines)`` that ``os.get_terminal_size``
            reports for standard output, ``None`` when it is redirected.
        descriptors: The ``(rows, columns)`` that the window size ioctl
            reports per file descriptor. A descriptor that is not listed is
            not a terminal.
        controlling: The ``(rows, columns)`` of the controlling terminal,
            ``None`` when the process has none.
        tput: The output of ``tput cols`` and ``tput lines``, ``None`` when
            ``tput`` cannot be run.
        tput_path: The absolute path of the ``tput`` that ``PATH`` leads
            to, the only program that may be started.
        tput_calls: The commands that were run through ``subprocess.Popen``,
            with ``tput`` in place of its path.
        tput_hangs: How many waits of a ``tput`` process run into their
            timeout before the process answers.
        tput_status: The exit status of a ``tput`` process that answers.
        processes: The ``tput`` processes that were started.
        pipes: The ``(read, write)`` descriptors of every ``os.pipe``.
        duplicates: The descriptors that ``os.dup`` made.
        closed: The descriptors that were closed through ``os.close``.
        ttys: The standard file descriptors for which ``os.isatty`` is true.
    """

    def __init__(self) -> None:
        """Start without any terminal."""
        self.stdout: tuple[int, int] | None = None
        self.descriptors: dict[int, tuple[int, int]] = {}
        self.controlling: tuple[int, int] | None = None
        self.tput: tuple[bytes, bytes] | None = None
        self.tput_path: str = ''
        self.tput_calls: list[list[str]] = []
        self.tput_hangs: int = 0
        self.tput_status: int = 0
        self.processes: list[FakeProcess] = []
        self.pipes: list[tuple[int, int]] = []
        self.duplicates: list[int] = []
        self.closed: list[int] = []
        self.ttys: set[int] = set()

    def isatty(self, fd: int) -> bool:
        """Stand in for ``os.isatty``."""
        return fd in self.ttys

    def get_terminal_size(self, fd: int = 1) -> os.terminal_size:
        """Stand in for ``os.get_terminal_size``."""
        if self.stdout is None:
            raise OSError(25, 'Inappropriate ioctl for device')

        return os.terminal_size(self.stdout)

    def ioctl(self, fd: int, request: int, arg: bytes) -> bytes:
        """Stand in for ``fcntl.ioctl`` with the ``TIOCGWINSZ`` request.

        The kernel answers with a ``winsize`` of four unsigned shorts.
        Python 3.14 refuses a buffer that is too small for it, and so does
        this stub.
        """
        assert request == TIOCGWINSZ
        if fd not in self.descriptors:
            raise OSError(25, 'Inappropriate ioctl for device')

        if len(arg) < struct.calcsize('HHHH'):
            raise SystemError('buffer overflow')

        return struct.pack('HHHH', *self.descriptors[fd], 0, 0)

    def ctermid(self) -> str:
        """Stand in for ``os.ctermid``."""
        return '/dev/python-utils-fake-tty'

    def popen(self, command: list[str], **kwargs: object) -> 'FakeProcess':
        """Stand in for ``subprocess.Popen``, which only ``tput`` uses.

        The program is started by the absolute path that ``PATH`` leads
        to, never by its bare name (PR4-R6-01).
        """
        program, *arguments = command
        assert program == self.tput_path
        assert kwargs['executable'] == self.tput_path
        self.tput_calls.append(['tput', *arguments])
        if self.tput is None:
            raise FileNotFoundError(2, 'No such file or directory', 'tput')

        process: FakeProcess = FakeProcess(
            command,
            self.tput[arguments == ['lines']],
            self.tput_hangs,
            kwargs,
            self.tput_status,
        )
        self.processes.append(process)
        return process


class FakeProcess:
    """A ``tput`` process.

    It has no ``communicate``: the output goes to the write end of the
    pipe that is passed as ``stdout``, written when a wait finds the
    process done, as a real child writes it before it ends.

    Attributes:
        command: The command that was started.
        output: What the command prints.
        hangs: How many waits run into their timeout before it answers.
        options: The keyword arguments that ``subprocess.Popen`` got.
        status: The exit status when it answers.
        timeouts: The timeout of every wait, in order.
        killed: Whether the process was killed.
        interruption: What the first wait raises, when anything.
        kill_error: What the kill raises after it is recorded, when
            anything.
    """

    interruption: BaseException | None = None
    kill_error: Exception | None = None

    def __init__(
        self,
        command: list[str],
        output: bytes,
        hangs: int,
        options: dict[str, object],
        status: int = 0,
    ) -> None:
        """Store the output and the exit status of the command."""
        self.command: list[str] = command
        self.output: bytes = output
        self.hangs: int = hangs
        self.options: dict[str, object] = options
        self.status: int = status
        self.timeouts: list[float | None] = []
        self.killed: bool = False

    @property
    def stdout(self) -> int:
        """Return the descriptor that the process writes to."""
        return typing.cast(int, self.options['stdout'])

    def wait(self, timeout: float | None = None) -> int:
        """Write the output and return the exit status, or time out."""
        self.timeouts.append(timeout)
        if self.interruption is not None and len(self.timeouts) == 1:
            raise self.interruption

        if len(self.timeouts) <= self.hangs:
            assert timeout is not None, 'a wait without a timeout hangs'
            raise subprocess.TimeoutExpired(self.command, timeout)

        if len(self.timeouts) == 1:
            os.write(self.stdout, self.output)

        return -9 if self.killed else self.status

    def kill(self) -> None:
        """Record that the process was killed."""
        self.killed = True
        if self.kill_error is not None:
            raise self.kill_error


def executable(path: pathlib.Path) -> pathlib.Path:
    """Create an empty file at ``path`` that may be executed.

    Args:
        path: Where the file goes. Its directory is created as well.

    Returns:
        ``path``.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'')
    path.chmod(0o755)
    return path


@pytest.fixture
def fake(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> FakeTerminal:
    """Replace every source of a terminal size with a ``FakeTerminal``.

    IPython, ``blessings`` and the Windows console are switched off,
    ``COLUMNS``, ``LINES`` and ``TERM`` are unset and no standard stream is
    a terminal. ``PATH`` is one absolute directory with a ``tput`` in it,
    which ``subprocess.Popen`` does not really start. A test switches on
    what it needs.
    """
    fake_terminal: FakeTerminal = FakeTerminal()
    directory: pathlib.Path = tmp_path / 'fake-bin'
    # A search with `PATHEXT` finds the second name on Windows.
    executable(directory / 'tput')
    executable(directory / 'tput.exe')
    fake_terminal.tput_path = str(
        directory / ('tput.exe' if os.name == 'nt' else 'tput')
    )
    real_open: collections.abc.Callable[..., int] = os.open
    real_close: collections.abc.Callable[[int], None] = os.close
    real_pipe: collections.abc.Callable[[], tuple[int, int]] = os.pipe
    real_dup: collections.abc.Callable[[int], int] = os.dup

    def fake_open(
        path: typing.Any, *args: typing.Any, **kwargs: typing.Any
    ) -> int:
        """Open the fake controlling terminal, or a real file."""
        if path != fake_terminal.ctermid():
            return real_open(path, *args, **kwargs)

        if fake_terminal.controlling is None:
            raise OSError(6, 'Device not configured')

        fake_terminal.descriptors[CONTROLLING_FD] = fake_terminal.controlling
        return CONTROLLING_FD

    def fake_close(fd: int) -> None:
        """Close the fake controlling terminal, or a real descriptor."""
        if fd == CONTROLLING_FD:
            del fake_terminal.descriptors[CONTROLLING_FD]
        else:
            fake_terminal.closed.append(fd)
            real_close(fd)

    def fake_pipe() -> tuple[int, int]:
        """Create a real pipe and record its descriptors."""
        pair: tuple[int, int] = real_pipe()
        fake_terminal.pipes.append(pair)
        return pair

    def fake_dup(fd: int) -> int:
        """Duplicate a real descriptor and record the copy."""
        duplicate: int = real_dup(fd)
        fake_terminal.duplicates.append(duplicate)
        return duplicate

    fcntl: types.ModuleType = types.ModuleType('fcntl')
    fcntl.__dict__['ioctl'] = fake_terminal.ioctl
    termios: types.ModuleType = types.ModuleType('termios')
    termios.__dict__['TIOCGWINSZ'] = TIOCGWINSZ

    monkeypatch.delenv('COLUMNS', raising=False)
    monkeypatch.delenv('LINES', raising=False)
    monkeypatch.delenv('TERM', raising=False)
    monkeypatch.setenv('PATH', str(directory))
    # The extension of the fixture file as it is spelled, so the search on
    # Windows finds `tput.exe` and not the `tput.EXE` of the default
    # `PATHEXT`, which a case-insensitive file system accepts as well and
    # which the exact comparisons of the path would reject
    # (PR85-R13-TEST-WINDOWS-PATHEXT-CASE).
    monkeypatch.setenv('PATHEXT', WINDOWS_PATHEXT)
    monkeypatch.setitem(sys.modules, 'IPython', None)
    monkeypatch.setitem(sys.modules, 'blessings', None)
    monkeypatch.setitem(sys.modules, 'fcntl', fcntl)
    monkeypatch.setitem(sys.modules, 'termios', termios)
    monkeypatch.setattr(
        os, 'get_terminal_size', fake_terminal.get_terminal_size
    )
    monkeypatch.setattr(os, 'ctermid', fake_terminal.ctermid, raising=False)
    monkeypatch.setattr(os, 'isatty', fake_terminal.isatty)
    monkeypatch.setattr(os, 'open', fake_open)
    monkeypatch.setattr(os, 'close', fake_close)
    monkeypatch.setattr(os, 'pipe', fake_pipe)
    monkeypatch.setattr(os, 'dup', fake_dup)
    monkeypatch.setattr(subprocess, 'Popen', fake_terminal.popen)
    monkeypatch.delattr(ctypes, 'windll', raising=False)
    return fake_terminal


def pipes_are_selectable() -> bool:
    """Return whether a selector can wait for a pipe that does not block.

    Windows selects sockets only, which ``select`` finds out once it is
    asked, and Python before 3.12 cannot make a pipe non-blocking there,
    so the control reader of ``_PipeReader`` cannot run on real pipes.
    """
    import selectors

    reader_end, writer_end = os.pipe()
    try:
        os.set_blocking(reader_end, False)
        with selectors.DefaultSelector() as selector:
            selector.register(reader_end, selectors.EVENT_READ)
            selector.select(0)
    except (AttributeError, OSError, ValueError):
        return False
    finally:
        os.close(reader_end)
        os.close(writer_end)
    return True


#: Whether the control reader can run on real pipes here.
SELECTABLE_PIPES: bool = pipes_are_selectable()
#: The pipes that the control reader runs on here (PR85-R9-WINDOWS-TEST).
PIPE_KINDS: list[str] = ['real', 'memory'] if SELECTABLE_PIPES else ['memory']


class MemoryPipes:
    """Pipes in memory, with ``os`` functions and a selector that use them.

    The control reader of ``_PipeReader`` runs on these where real pipes
    cannot be selected, as on Windows. A read end is an even descriptor
    far above those of real files and its write end the next one. Every
    other descriptor goes to the real function.
    """

    FIRST: int = 1 << 20

    def __init__(self) -> None:
        """Start without pipes, keeping the real functions."""
        import threading

        self.real: dict[str, typing.Any] = {
            name: getattr(os, name) for name in ('read', 'write', 'close')
        }
        self.changed: threading.Condition = threading.Condition()
        self.queued: dict[int, bytearray] = {}
        self.opened: set[int] = set()
        self.non_blocking: set[int] = set()
        self.next: int = self.FIRST

    def owns(self, descriptor: int) -> bool:
        """Return whether ``descriptor`` is an end of a pipe in memory."""
        return descriptor - descriptor % 2 in self.queued

    def ready(self, descriptor: int) -> bool:
        """Return whether a read end holds data or is at its end."""
        return (
            bool(self.queued[descriptor]) or descriptor + 1 not in self.opened
        )

    def pipe(self) -> tuple[int, int]:
        """Stand in for ``os.pipe``."""
        with self.changed:
            reader_end: int = self.next
            self.next += 2
            self.queued[reader_end] = bytearray()
            self.opened.update((reader_end, reader_end + 1))
        return reader_end, reader_end + 1

    def read(self, descriptor: int, size: int) -> bytes:
        """Stand in for ``os.read``, which waits unless non-blocking."""
        if not self.owns(descriptor):
            return typing.cast(bytes, self.real['read'](descriptor, size))

        with self.changed:
            while descriptor in self.opened and not self.ready(descriptor):
                if descriptor in self.non_blocking:
                    raise BlockingIOError(11, 'Resource unavailable')
                self.changed.wait()
            if descriptor not in self.opened:
                raise OSError(9, 'Bad file descriptor')
            chunk: bytes = bytes(self.queued[descriptor][:size])
            del self.queued[descriptor][:size]
        return chunk

    def write(self, descriptor: int, data: bytes) -> int:
        """Stand in for ``os.write``."""
        if not self.owns(descriptor):
            return typing.cast(int, self.real['write'](descriptor, data))

        with self.changed:
            assert descriptor % 2 and descriptor in self.opened
            self.queued[descriptor - 1] += data
            self.changed.notify_all()
        return len(data)

    def close(self, descriptor: int) -> None:
        """Stand in for ``os.close``."""
        if not self.owns(descriptor):
            self.real['close'](descriptor)
            return

        with self.changed:
            if descriptor not in self.opened:
                raise OSError(9, 'Bad file descriptor')
            self.opened.discard(descriptor)
            self.changed.notify_all()

    def set_blocking(self, descriptor: int, blocking: bool) -> None:
        """Stand in for ``os.set_blocking`` on a read end."""
        assert self.owns(descriptor)
        if blocking:
            self.non_blocking.discard(descriptor)
        else:
            self.non_blocking.add(descriptor)

    def selector(self) -> 'MemorySelector':
        """Stand in for ``selectors.DefaultSelector``."""
        return MemorySelector(self)


class MemorySelector(contextlib.AbstractContextManager['MemorySelector']):
    """A selector that waits for the read ends of ``MemoryPipes``."""

    def __init__(self, pipes: MemoryPipes) -> None:
        """Start without descriptors."""
        self.pipes: MemoryPipes = pipes
        self.descriptors: list[int] = []

    def __exit__(self, *exception: object) -> None:
        """Forget the descriptors."""
        self.descriptors.clear()

    def register(self, descriptor: int, events: int) -> None:
        """Wait for ``descriptor`` from now on."""
        self.descriptors.append(descriptor)

    def select(
        self, timeout: float | None = None
    ) -> list[tuple[types.SimpleNamespace, int]]:
        """Wait until a descriptor is ready, or ``timeout`` seconds.

        Returns:
            The descriptors that are ready.
        """
        import selectors

        with self.pipes.changed:
            self.pipes.changed.wait_for(
                lambda: any(map(self.pipes.ready, self.descriptors)), timeout
            )
            return [
                (types.SimpleNamespace(fd=descriptor), selectors.EVENT_READ)
                for descriptor in self.descriptors
                if self.pipes.ready(descriptor)
            ]


@pytest.fixture(params=PIPE_KINDS)
def control_pipes(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> str:
    """Run the control reader on real pipes, or on ``MemoryPipes``.

    Real pipes where a selector can wait for them, and pipes in memory
    everywhere, so that the control reader is tested on Windows too
    (PR85-R9-WINDOWS-TEST). A test that uses ``fake`` as well names this
    fixture first, so that ``fake`` records the pipes in memory.
    """
    import selectors

    kind: str = request.param
    if kind == 'memory':
        pipes: MemoryPipes = MemoryPipes()
        for name in ('pipe', 'read', 'write', 'close', 'set_blocking'):
            # Windows has no `os.set_blocking` before Python 3.12.
            monkeypatch.setattr(os, name, getattr(pipes, name), raising=False)
        monkeypatch.setattr(selectors, 'DefaultSelector', pipes.selector)
    return kind


def assert_pipes_closed(fake: FakeTerminal) -> None:
    """Check that both ends of every pipe were closed once.

    So was every copy of a descriptor, which the token of a shared pipe
    is written through (R9-PIPE-01).
    """
    assert fake.pipes
    assert sorted(fake.closed) == sorted(
        [descriptor for pair in fake.pipes for descriptor in pair]
        + fake.duplicates
    )


def test_terminal_on_stdout(fake: FakeTerminal) -> None:
    """Report the terminal on standard output, minus one column."""
    fake.stdout = (132, 50)
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (131, 50)
    assert fake.tput_calls == []


@pytest.mark.parametrize(
    'descriptors', [(0, 2), (2,), (0,), (0, 1, 2)], ids=str
)
def test_terminal_with_redirected_stdout(
    fake: FakeTerminal, descriptors: tuple[int, ...]
) -> None:
    """Measure the terminal on standard input or error (S5).

    ``prog > file`` leaves a terminal on standard input and error, and
    ``prog 2>&1 | tee`` leaves one on standard input. 4.2.2 answered both
    with the default size, which looks like a measured 80 by 24.
    """
    for descriptor in descriptors:
        fake.descriptors[descriptor] = (50, 132)

    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (131, 50)
    assert fake.tput_calls == []


def test_controlling_terminal(fake: FakeTerminal) -> None:
    """Measure the controlling terminal when every stream is redirected."""
    fake.controlling = (50, 132)
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (131, 50)
    assert fake.descriptors == {}


@pytest.mark.parametrize('close_fails', [False, True], ids=str)
def test_controlling_terminal_is_closed_on_an_interrupt(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch, close_fails: bool
) -> None:
    """Close the controlling terminal when its ioctl is interrupted.

    A ``KeyboardInterrupt`` from the window size ioctl went past the
    handlers for ``Exception`` and skipped ``os.close``, in 4.2.2 as well,
    so an application that catches the interrupt kept the descriptor
    (PR85-R14-CONTROLLING-FD). A close that fails then does not replace
    the interrupt.
    """
    fake.controlling = (50, 132)
    real_ioctl: collections.abc.Callable[[int, int, bytes], bytes] = fake.ioctl
    real_close: collections.abc.Callable[[int], None] = os.close
    closes: list[int] = []

    def interrupted_ioctl(fd: int, request: int, arg: bytes) -> bytes:
        """Interrupt the ioctl of the controlling terminal only."""
        if fd == CONTROLLING_FD:
            raise KeyboardInterrupt
        return real_ioctl(fd, request, arg)

    def failing_close(fd: int) -> None:
        """Close as the fixture does, then fail for the terminal."""
        real_close(fd)
        if fd == CONTROLLING_FD:
            closes.append(fd)
            if close_fails:
                raise OSError(9, 'Bad file descriptor')

    monkeypatch.setitem(vars(sys.modules['fcntl']), 'ioctl', interrupted_ioctl)
    monkeypatch.setattr(os, 'close', failing_close)
    with pytest.raises(KeyboardInterrupt):
        terminal.get_terminal_size()

    assert closes == [CONTROLLING_FD]
    assert CONTROLLING_FD not in fake.descriptors


def test_native_terminal_comes_before_blessings(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Measure standard error before ``blessings`` is asked (S5).

    With standard output redirected, the size that ``blessings`` reports
    was returned before the window size ioctl of standard error was
    tried, against S5 and the docstring (PR85-R14-TERMINAL-PROBE-ORDER).
    ``blessings`` is still asked when no terminal can be measured.
    """
    monkeypatch.setitem(sys.modules, 'blessings', fake_blessings(100, 40))
    fake.descriptors[2] = (50, 132)
    measured: tuple[int, int] = terminal.get_terminal_size()
    assert measured == (131, 50)

    del fake.descriptors[2]
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (100, 40)


def test_no_terminal_gives_the_default(fake: FakeTerminal) -> None:
    """Keep the default size without a terminal, and leave ``tput`` alone.

    ``tput cols`` prints 80 without a terminal, from the terminfo entry,
    so asking it would turn the default width of 79 into 80.
    """
    fake.tput = (b'80\n', b'24\n')
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (79, 24)
    assert fake.tput_calls == []


def test_tput_where_the_ioctl_does_not_exist(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ask ``tput`` on a platform without the window size ioctl.

    That is a Windows Python in a Cygwin terminal, where neither the ioctl
    nor the console API can measure the window.
    """
    monkeypatch.setitem(sys.modules, 'fcntl', None)
    monkeypatch.setitem(sys.modules, 'termios', None)
    fake.ttys = {0}
    fake.tput = (b'100\n', b'40\n')
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (100, 40)
    assert fake.tput_calls == [['tput', 'cols'], ['tput', 'lines']]
    assert [process.timeouts for process in fake.processes] == [[1.0], [1.0]]

    fake.tput = None
    reported = terminal.get_terminal_size()
    assert reported == (79, 24)


@pytest.mark.parametrize('ttys', [(), (0,), (1,), (2,), (0, 1, 2)], ids=str)
def test_tput_needs_a_stream_that_is_a_terminal(
    fake: FakeTerminal,
    monkeypatch: pytest.MonkeyPatch,
    ttys: tuple[int, ...],
) -> None:
    """Leave ``tput`` alone when nothing points at a terminal (R4-08).

    Without a terminal ``tput`` prints the size of a terminfo entry, which
    a detached process would report as measured. ``TERM`` is not set here.
    """
    monkeypatch.setitem(sys.modules, 'fcntl', None)
    monkeypatch.setitem(sys.modules, 'termios', None)
    fake.ttys = set(ttys)
    fake.tput = (b'100\n', b'40\n')
    if ttys:
        reported: tuple[int, int] = terminal.get_terminal_size()
        assert reported == (100, 40)
        assert fake.tput_calls == [['tput', 'cols'], ['tput', 'lines']]
    else:
        reported = terminal.get_terminal_size()
        assert reported == (79, 24)
        assert fake.tput_calls == []


@pytest.mark.parametrize('term', ['xterm-256color', 'cygwin', 'dumb'])
def test_tput_for_a_terminal_behind_pipes(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch, term: str
) -> None:
    """Ask ``tput`` when only ``TERM`` tells of a terminal (PR4-05).

    A Windows Python in a Cygwin or mintty terminal without a pseudo
    console has pipes for its standard streams, so ``os.isatty`` is false
    for all three, and the terminal sets ``TERM``. That is the platform
    that the ``tput`` branch exists for.
    """
    monkeypatch.setitem(sys.modules, 'fcntl', None)
    monkeypatch.setitem(sys.modules, 'termios', None)
    monkeypatch.setenv('TERM', term)
    fake.tput = (b'100\n', b'40\n')
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (100, 40)
    assert fake.tput_calls == [['tput', 'cols'], ['tput', 'lines']]
    assert [process.timeouts for process in fake.processes] == [[1.0], [1.0]]


@pytest.mark.parametrize('term', [None, ''])
def test_tput_stays_unused_for_pipes_without_term(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch, term: str | None
) -> None:
    """Tell redirected pipes from a terminal behind pipes (PR4-05).

    A detached Windows process has pipes or nothing for its standard
    streams as well, and no ``TERM``, or an empty one. It keeps the
    default size and starts no process.
    """
    monkeypatch.setitem(sys.modules, 'fcntl', None)
    monkeypatch.setitem(sys.modules, 'termios', None)
    if term is not None:
        monkeypatch.setenv('TERM', term)

    fake.tput = (b'100\n', b'40\n')
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (79, 24)
    assert fake.tput_calls == []


def test_tput_that_hangs_behind_pipes_is_given_up(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the timeout for the ``tput`` call that ``TERM`` allows."""
    monkeypatch.setitem(sys.modules, 'fcntl', None)
    monkeypatch.setitem(sys.modules, 'termios', None)
    monkeypatch.setenv('TERM', 'xterm')
    fake.tput = (b'100\n', b'40\n')
    fake.tput_hangs = 1
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (79, 24)
    (process,) = fake.processes
    assert process.killed
    assert process.timeouts == [1.0, 1.0]


@pytest.mark.parametrize(
    ('shared', 'control_pipes'),
    [(False, kind) for kind in PIPE_KINDS] + [(True, 'real')],
    ids=[f'control-{kind}' for kind in PIPE_KINDS] + ['shared'],
    indirect=['control_pipes'],
)
def test_tput_answers_through_a_pipe(
    control_pipes: str,
    fake: FakeTerminal,
    monkeypatch: pytest.MonkeyPatch,
    shared: bool,
) -> None:
    """Read the answer of ``tput`` from a pipe that is never awaited.

    ``communicate`` read pipes until their end, which a descendant of
    ``tput`` that inherits them can hold off, so the answer of a ``tput``
    that had exited was given up after two timeouts (PR4-R4-03). The
    output goes to a pipe that a thread reads up to a signal that the
    parent gives once ``tput`` has ended, never to a file (PR4-R6-02).
    Standard input and error go to ``DEVNULL``, the process is waited for
    once, and both ends of every pipe are closed. The signal is a control
    pipe of its own, or a token in the output pipe where the two share
    one, so every second pipe is a control pipe in the first mode
    (R9-PIPE-01). The control pipe also runs on pipes in memory, which
    is the only way it runs on Windows (PR85-R9-WINDOWS-TEST).
    """
    monkeypatch.setattr(terminal, '_SHARED_PIPE', shared)
    monkeypatch.setitem(sys.modules, 'fcntl', None)
    monkeypatch.setitem(sys.modules, 'termios', None)
    fake.ttys = {0}
    fake.tput = (b'100\n', b'40\n')
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (100, 40)
    assert len(fake.processes) == 2
    assert all(
        (descriptor >= MemoryPipes.FIRST) == (control_pipes == 'memory')
        for pair in fake.pipes
        for descriptor in pair
    )
    outputs: list[tuple[int, int]] = fake.pipes if shared else fake.pipes[::2]
    for process, (_, writer) in zip(fake.processes, outputs, strict=True):
        assert process.options['stdin'] == subprocess.DEVNULL
        assert process.options['stderr'] == subprocess.DEVNULL
        assert process.stdout == writer
        assert process.timeouts == [1.0]
        assert not process.killed
    assert_pipes_closed(fake)


def without_ioctl(monkeypatch: pytest.MonkeyPatch) -> None:
    """Take the window size ioctl away, so ``tput`` may be asked."""
    monkeypatch.setitem(sys.modules, 'fcntl', None)
    monkeypatch.setitem(sys.modules, 'termios', None)


@pytest.mark.parametrize(
    'entries', [[''], ['.'], ['relative'], ['', '.', 'relative']], ids=str
)
def test_tput_in_the_working_directory_is_never_started(
    fake: FakeTerminal,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
    entries: list[str],
) -> None:
    """Start no ``tput`` that only a relative ``PATH`` leads to (PR4-R6-01).

    4.2.2 started ``tput`` by its bare name. Windows looks in the working
    directory before ``PATH`` for such a name, and an empty, ``.`` or
    relative entry of ``PATH`` points at the working directory on any
    platform, so a progress bar started in a directory that someone else
    controls could run their program.
    """
    working: pathlib.Path = tmp_path / 'untrusted'
    executable(working / 'tput')
    executable(working / 'tput.exe')
    executable(working / 'relative' / 'tput')
    executable(working / 'relative' / 'tput.exe')
    monkeypatch.chdir(working)
    monkeypatch.setenv('PATH', os.pathsep.join(entries))
    without_ioctl(monkeypatch)
    fake.ttys = {0}
    fake.tput = (b'100\n', b'40\n')
    find_tput: typing.Any = vars(terminal)['_find_tput']
    assert find_tput() is None
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (79, 24)
    assert fake.tput_calls == []


def test_tput_is_started_by_its_absolute_path(
    fake: FakeTerminal,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    """Start the ``tput`` of the first absolute ``PATH`` entry (PR4-R6-01).

    The relative entries before it are skipped, as is a directory of that
    name and a file that may not be executed, and the program is started
    by the absolute path that was found.
    """
    working: pathlib.Path = tmp_path / 'untrusted'
    executable(working / 'tput')
    executable(working / 'relative' / 'tput')
    (tmp_path / 'directory' / 'tput').mkdir(parents=True)
    (tmp_path / 'directory' / 'tput.exe').mkdir(parents=True)
    plain: pathlib.Path = tmp_path / 'plain'
    plain.mkdir()
    (plain / 'tput').write_bytes(b'')
    (plain / 'tput').chmod(0o644)
    monkeypatch.chdir(working)
    monkeypatch.setenv(
        'PATH',
        os.pathsep.join(
            [
                '',
                '.',
                'relative',
                str(tmp_path / 'missing'),
                str(tmp_path / 'directory'),
                # Windows has no execute permission to take away.
                *([] if os.name == 'nt' else [str(plain)]),
                os.path.dirname(fake.tput_path),
            ]
        ),
    )
    without_ioctl(monkeypatch)
    fake.ttys = {0}
    fake.tput = (b'100\n', b'40\n')
    find_tput: typing.Any = vars(terminal)['_find_tput']
    assert find_tput() == fake.tput_path
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (100, 40)
    assert fake.tput_calls == [['tput', 'cols'], ['tput', 'lines']]
    assert [process.command[0] for process in fake.processes] == [
        fake.tput_path,
        fake.tput_path,
    ]


@pytest.mark.parametrize(
    ('entry', 'windows', 'trusted'),
    [
        ('/usr/bin', False, True),
        ('/', False, True),
        ('', False, False),
        ('.', False, False),
        ('bin', False, False),
        ('./bin', False, False),
        ('C:\\cygwin\\bin', True, True),
        ('C:/cygwin/bin', True, True),
        ('C:\\', True, True),
        ('\\\\server\\share\\bin', True, True),
        ('C:bin', True, False),
        ('\\bin', True, False),
        ('/bin', True, False),
        ('bin', True, False),
        ('.', True, False),
        ('', True, False),
    ],
)
def test_tput_directories_that_are_searched(
    entry: str, windows: bool, trusted: bool
) -> None:
    r"""Search only absolute directories for ``tput`` (PR4-R6-01).

    On Windows a path needs a drive or a share as well as a root: ``\bin``
    is on the drive of the working directory, and Python 3.13 stopped
    calling it absolute.
    """
    is_trusted: typing.Any = vars(terminal)['_is_trusted_directory']
    assert is_trusted(entry, windows) is trusted


@pytest.mark.parametrize(
    ('windows', 'pathext', 'names'),
    [
        (False, None, ['tput']),
        (False, '.EXE', ['tput']),
        (True, '.COM;.EXE', ['tput.COM', 'tput.EXE']),
        (True, ';.EXE;;', ['tput.EXE']),
        (True, None, ['tput.COM', 'tput.EXE', 'tput.BAT', 'tput.CMD']),
        (True, '', ['tput.COM', 'tput.EXE', 'tput.BAT', 'tput.CMD']),
    ],
)
def test_tput_names_that_are_searched(
    windows: bool, pathext: str | None, names: list[str]
) -> None:
    """Look for ``tput`` with the extensions of ``PATHEXT`` on Windows."""
    executable_names: typing.Any = vars(terminal)['_executable_names']
    assert executable_names('tput', windows, pathext) == names


def test_fixture_pathext_names_the_windows_tput(fake: FakeTerminal) -> None:
    """Spell the ``PATHEXT`` of the fixture as its Windows ``tput`` file.

    Without it a Windows search used the default ``.EXE`` and found the
    fixture file as ``tput.EXE`` on a case-insensitive file system, which
    the exact path comparisons of ``FakeTerminal.popen`` and the tests
    then rejected (PR85-R13-TEST-WINDOWS-PATHEXT-CASE).
    """
    executable_names: typing.Any = vars(terminal)['_executable_names']
    names: list[str] = executable_names('tput', True, os.environ['PATHEXT'])
    assert names == ['tput.exe']
    windows_tput: pathlib.Path = pathlib.Path(
        os.path.dirname(fake.tput_path), names[0]
    )
    assert windows_tput.is_file()


@pytest.mark.parametrize(
    'pathext',
    [
        '\\..\\..\\Temp\\evil.EXE',
        '.\\..\\evil.EXE',
        '/../evil.EXE',
        '.EXE/../../evil',
        '.EXE:stream',
        'C:evil.EXE',
        '..EXE',
        '.',
        'EXE',
    ],
)
def test_tput_names_skip_extensions_with_path_syntax(pathext: str) -> None:
    """Skip a ``PATHEXT`` entry that is not a bare extension (R9-SECURITY-01).

    The entries were appended to the name as they were, so a separator,
    a drive marker or ``..`` in one made the candidate a path outside the
    directory of ``PATH`` that was searched.
    """
    executable_names: typing.Any = vars(terminal)['_executable_names']
    assert executable_names('tput', True, f'{pathext};.EXE') == ['tput.EXE']


@pytest.mark.parametrize(
    ('directory', 'name', 'windows', 'expected'),
    [
        ('/usr/bin', 'tput', False, '/usr/bin/tput'),
        ('/usr/bin/', 'tput', False, '/usr/bin/tput'),
        ('/', 'tput', False, '/tput'),
        ('/usr/bin', '../tput', False, None),
        ('/usr/bin', 'sub/tput', False, None),
        ('C:\\bin', 'tput.EXE', True, 'C:\\bin\\tput.EXE'),
        ('C:\\bin\\', 'tput.EXE', True, 'C:\\bin\\tput.EXE'),
        ('C:\\', 'tput.EXE', True, 'C:\\tput.EXE'),
        ('\\\\server\\share', 'tput.EXE', True, '\\\\server\\share\\tput.EXE'),
        (
            '\\\\server\\share\\bin',
            'tput.EXE',
            True,
            '\\\\server\\share\\bin\\tput.EXE',
        ),
        ('C:\\bin', '..\\tput.EXE', True, None),
        ('C:\\bin', 'tput/../../x.EXE', True, None),
        ('C:\\bin', 'D:tput.EXE', True, None),
    ],
)
def test_tput_candidate_stays_in_its_directory(
    directory: str, name: str, windows: bool, expected: str | None
) -> None:
    """Join a candidate only inside the searched directory (R9-SECURITY-01)."""
    candidate: typing.Any = vars(terminal)['_candidate']
    assert candidate(directory, name, windows) == expected


@pytest.mark.parametrize(
    ('output', 'expected'),
    [
        (b'100'.ljust(63) + b'\n', (100, 40)),
        (b'100'.ljust(64) + b'\n', (79, 24)),
        (b'100'.ljust(100_000) + b'\n', (79, 24)),
        (b'100\0\n', (79, 24)),
    ],
    ids=['64 bytes', '65 bytes', '100001 bytes', 'NUL byte'],
)
def test_tput_output_is_read_up_to_a_limit(
    fake: FakeTerminal,
    monkeypatch: pytest.MonkeyPatch,
    output: bytes,
    expected: tuple[int, int],
) -> None:
    """Keep at most 64 bytes of ``tput`` and reject more (PR4-R5-04).

    The whole file was read before ``int`` looked at it, so a faulty
    ``tput`` could make ``get_terminal_size`` allocate as much as it wrote
    within the timeout. ``int`` takes the padded number, so only the limit
    rejects the longer outputs. The pipe is read to its end all the same
    and closed (PR4-R6-02). A NUL byte is output like any other.
    """
    monkeypatch.setitem(sys.modules, 'fcntl', None)
    monkeypatch.setitem(sys.modules, 'termios', None)
    fake.ttys = {0}
    fake.tput = (output, b'40\n')
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == expected
    assert_pipes_closed(fake)


@pytest.mark.parametrize('status', [1, 2, 255, -15])
def test_tput_with_an_error_status_is_no_answer(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    """Take no number from a ``tput`` that ends with an error (PR4-R5-04).

    The exit status was ignored, so a wrapper that printed a number and
    failed still gave the terminal a size.
    """
    monkeypatch.setitem(sys.modules, 'fcntl', None)
    monkeypatch.setitem(sys.modules, 'termios', None)
    fake.ttys = {0}
    fake.tput = (b'100\n', b'40\n')
    fake.tput_status = status
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (79, 24)
    (process,) = fake.processes
    assert process.timeouts == [1.0]
    assert not process.killed
    assert_pipes_closed(fake)


@pytest.mark.parametrize('hangs', [1, 2])
def test_tput_that_hangs_is_reaped_and_its_pipe_closed(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch, hangs: int
) -> None:
    """Kill a ``tput`` that does not end, wait for it, close its pipe.

    The second wait has a timeout as well, and the size is the default
    when it runs out too (PR4-R4-03). Both ends of the pipe are closed
    (PR4-R6-02).
    """
    monkeypatch.setitem(sys.modules, 'fcntl', None)
    monkeypatch.setitem(sys.modules, 'termios', None)
    fake.ttys = {0}
    fake.tput = (b'100\n', b'40\n')
    fake.tput_hangs = hangs
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (79, 24)
    (process,) = fake.processes
    assert process.killed
    assert process.timeouts == [1.0, 1.0]
    assert process.options['stdin'] == subprocess.DEVNULL
    assert process.options['stderr'] == subprocess.DEVNULL
    assert_pipes_closed(fake)


def test_tput_stays_unused_where_the_ioctl_exists(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the ioctl as the authority where the platform has it."""
    monkeypatch.setenv('TERM', 'xterm')
    fake.ttys = {0, 1, 2}
    fake.tput = (b'100\n', b'40\n')
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (79, 24)
    assert fake.tput_calls == []


@pytest.mark.parametrize('hangs', [1, 2])
def test_tput_that_hangs_is_given_up(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch, hangs: int
) -> None:
    """Wait for ``tput`` with a timeout, and count none as no answer (R4-08).

    The process is killed and gets one more bounded wait to be collected.
    With ``hangs=2`` that wait times out as well, and the size is still
    the default. No wait is without a timeout.
    """
    monkeypatch.setitem(sys.modules, 'fcntl', None)
    monkeypatch.setitem(sys.modules, 'termios', None)
    fake.ttys = {1}
    fake.tput = (b'100\n', b'40\n')
    fake.tput_hangs = hangs
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (79, 24)
    assert fake.tput_calls == [['tput', 'cols']]
    (process,) = fake.processes
    assert process.killed
    assert process.timeouts == [1.0, 1.0]


#: The seconds that a real helper process gets in the capture tests. They
#: are far more than the helper needs, so the clock decides nothing.
REAL_TIMEOUT: float = 30.0

#: The first line of every helper program. It ends the helper's text lines
#: with CRLF, as native Windows Python does on a redirected standard output,
#: so a helper that relies on text newlines fails the raw-byte assertions
#: on every platform (PR4-R7-03).
WINDOWS_NEWLINES: str = (
    "import sys; sys.stdout.reconfigure(newline='\\r\\n')\n"
)


def capture(code: str, *arguments: str) -> bytes:
    """Run Python ``code`` through ``terminal._capture``.

    The helper's text output gets the line ends of native Windows, which
    ``_capture`` returns as they are. The helpers write raw bytes through
    ``sys.stdout.buffer`` instead.

    Args:
        code: The program for ``python -c``.
        *arguments: Its arguments.

    Returns:
        What ``_capture`` returns.
    """
    capture_output: typing.Any = vars(terminal)['_capture']
    program: str = WINDOWS_NEWLINES + code
    return typing.cast(
        bytes, capture_output([sys.executable, '-c', program, *arguments])
    )


#: A helper that prints a mebibyte and then waits for half a minute.
FLOOD: str = """
import sys, time
sys.stdout.buffer.write(b'1' * 2**20)
sys.stdout.flush()
time.sleep(30)
"""


def test_capture_kills_a_helper_that_prints_too_much(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stop a helper that prints more than the limit at once (PR4-R6-02).

    The output went to a temporary file without a limit, so a faulty
    ``tput`` could fill a small file system before its timeout. The pipe
    is read in a thread that keeps 64 bytes and kills the process as
    soon as more arrive, instead of waiting for the timeout.
    """
    import time

    monkeypatch.setattr(terminal, '_TPUT_TIMEOUT', REAL_TIMEOUT)
    started: float = time.monotonic()
    with pytest.raises(ValueError, match='more than 64 bytes'):
        capture(FLOOD)

    assert time.monotonic() - started < REAL_TIMEOUT / 2


#: A helper that leaves a process behind with its standard output, writes
#: the process id of that process to a file and writes 132 as raw bytes.
DESCENDANT: str = """
import pathlib, subprocess, sys
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
pathlib.Path(sys.argv[1]).write_text(str(child.pid))
sys.stdout.buffer.write(b'132\\n')
"""


def test_capture_does_not_wait_for_a_descendant(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """Take the answer of a helper whose descendant holds the pipe.

    The descendant keeps the write end of the pipe open for half a minute,
    so the pipe does not end. The parent ends the reading itself once the
    helper has ended (PR4-R4-03, PR4-R6-02).
    """
    import signal
    import time

    monkeypatch.setattr(terminal, '_TPUT_TIMEOUT', REAL_TIMEOUT)
    pid_file: pathlib.Path = tmp_path / 'descendant.pid'
    started: float = time.monotonic()
    try:
        captured: bytes = capture(DESCENDANT, str(pid_file))
        assert captured == b'132\n'
        assert time.monotonic() - started < REAL_TIMEOUT / 2
    finally:
        os.kill(int(pid_file.read_text()), signal.SIGTERM)


@pytest.mark.parametrize(
    ('code', 'expected'),
    [
        ('sys.stdout.buffer.write(b"132\\n")', b'132\n'),
        ('import sys; sys.stdout.buffer.write(b"1" + bytes(1))', b'1\0'),
        (
            'sys.stdout.buffer.write(b"132\\n"); raise SystemExit(3)',
            subprocess.CalledProcessError,
        ),
        ('print(1)\nimport time; time.sleep(30)', subprocess.TimeoutExpired),
    ],
    ids=['answer', 'NUL byte', 'status 3', 'hangs'],
)
def test_capture_of_a_real_helper(
    monkeypatch: pytest.MonkeyPatch,
    code: str,
    expected: bytes | type[Exception],
) -> None:
    """Capture the output of real processes through the pipe (PR4-R6-02).

    A NUL byte is output like any other, which ``int`` then rejects.
    """
    if expected is subprocess.TimeoutExpired:
        monkeypatch.setattr(terminal, '_TPUT_TIMEOUT', 0.5)
    else:
        monkeypatch.setattr(terminal, '_TPUT_TIMEOUT', REAL_TIMEOUT)

    if isinstance(expected, bytes):
        captured: bytes = capture(code)
        assert captured == expected
    else:
        with pytest.raises(expected):
            capture(code)


def test_capture_of_a_program_that_cannot_start(
    tmp_path: pathlib.Path,
) -> None:
    """Close both ends of the pipe when the program does not start."""
    capture_output: typing.Any = vars(terminal)['_capture']
    with pytest.raises(OSError):
        capture_output([str(tmp_path / 'missing'), 'cols'])


def test_tput_whose_reader_does_not_start(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kill and reap ``tput`` when no thread can read its output."""

    def fail(self: object, on_overflow: object) -> None:
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(vars(terminal)['_PipeReader'], 'start', fail)
    without_ioctl(monkeypatch)
    fake.ttys = {0}
    fake.tput = (b'100\n', b'40\n')
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (79, 24)
    (process,) = fake.processes
    assert process.killed
    assert process.timeouts == [1.0]
    assert_pipes_closed(fake)


@pytest.mark.parametrize(
    ('failing', 'shared'),
    [
        ('os.urandom', True),
        ('threading.Thread', True),
        ('threading.Thread', False),
        ('os.pipe', False),
    ],
)
def test_tput_whose_reader_cannot_be_made(
    fake: FakeTerminal,
    monkeypatch: pytest.MonkeyPatch,
    failing: str,
    shared: bool,
) -> None:
    """Close both ends of the pipe when the reader fails (PR4-R7-02).

    The pipe was opened before the reader made its token and its thread,
    outside the cleanup, so a failure there left both descriptors open on
    every call. No ``tput`` is started without a reader. The control pipe
    is the last thing that a reader makes, so a failure to open it leaves
    nothing else open (R9-PIPE-01).
    """
    import threading

    def fail(*args: object, **kwargs: object) -> typing.NoReturn:
        raise OSError(24, 'Too many open files')

    module_name, name = failing.split('.')
    module: types.ModuleType = {'os': os, 'threading': threading}[module_name]
    if failing == 'os.pipe':
        opened: collections.abc.Callable[[], tuple[int, int]] = os.pipe

        def open_once() -> tuple[int, int]:
            monkeypatch.setattr(os, 'pipe', fail)
            return opened()

        monkeypatch.setattr(os, 'pipe', open_once)
    else:
        monkeypatch.setattr(module, name, fail)
    monkeypatch.setattr(terminal, '_SHARED_PIPE', shared)
    without_ioctl(monkeypatch)
    fake.ttys = {0}
    fake.tput = (b'100\n', b'40\n')
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (79, 24)
    assert fake.processes == []
    assert_pipes_closed(fake)


def test_tput_whose_reading_fails_to_end(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Close the write end when ending the reading fails (PR4-R7-02).

    The write end was closed after the reader was finished, in the same
    cleanup, so an error there left it open.
    """
    reader_class: typing.Any = vars(terminal)['_PipeReader']
    real_finish: collections.abc.Callable[[object, int], bool] = (
        reader_class.finish
    )

    def finish_and_fail(self: object, writer: int) -> bool:
        real_finish(self, writer)
        raise OSError(32, 'Broken pipe')

    monkeypatch.setattr(reader_class, 'finish', finish_and_fail)
    without_ioctl(monkeypatch)
    fake.ttys = {0}
    fake.tput = (b'100\n', b'40\n')
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (79, 24)
    (process,) = fake.processes
    assert not process.killed
    assert_pipes_closed(fake)


@pytest.mark.parametrize('failing', ['join', 'write'])
def test_tput_whose_reader_fails_to_finish(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    """Close the read end when ending the reading fails (PR4-R7-02).

    The reader wrote its token and waited for its thread before it closed
    the read end or handed it to the thread, so an error in either step
    left the read end open for good. The thread closes it now, once the
    pipe ends. A token that cannot be written now counts as a reading
    that did not end in time (R9-PIPE-01).
    """
    import threading
    import time

    answers: tuple[bytes, bytes] = (b'100\n', b'40\n')
    real_write: collections.abc.Callable[[int, bytes], int] = os.write

    def join(self: object, timeout: float | None = None) -> None:
        raise RuntimeError('interrupted')

    def write(descriptor: int, data: bytes) -> int:
        if data in answers:
            return real_write(descriptor, data)

        raise OSError(32, 'Broken pipe')

    if failing == 'join':
        monkeypatch.setattr(threading.Thread, 'join', join)
    else:
        # The token is written in the shared mode only, by a thread that
        # is waited for until the deadline (R9-PIPE-01).
        monkeypatch.setattr(terminal, '_SHARED_PIPE', True)
        monkeypatch.setattr(terminal, '_TPUT_TIMEOUT', 0.05)
        monkeypatch.setattr(os, 'write', write)

    without_ioctl(monkeypatch)
    fake.ttys = {0}
    fake.tput = answers
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (79, 24)
    deadline: float = time.monotonic() + REAL_TIMEOUT
    while not all(
        descriptor in fake.closed
        for descriptor in [
            *(descriptor for pair in fake.pipes for descriptor in pair),
            *fake.duplicates,
        ]
    ):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    assert_pipes_closed(fake)


def test_tput_whose_output_does_not_end(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Give up on output that does not reach the token in time.

    A descendant that writes into the token of the parent could keep the
    reader from it. Here the token goes to another pipe. The answer
    counts as none, and the thread closes the read end once the pipe
    ends.
    """
    import time

    reader_class: typing.Any = vars(terminal)['_PipeReader']
    real_finish: collections.abc.Callable[[object, int], bool] = (
        reader_class.finish
    )

    def finish_elsewhere(self: object, writer: int) -> bool:
        other_reader, other_writer = os.pipe()
        try:
            return real_finish(self, other_writer)
        finally:
            os.close(other_writer)
            os.close(other_reader)

    monkeypatch.setattr(reader_class, 'finish', finish_elsewhere)
    # Only a shared pipe takes the token (R9-PIPE-01).
    monkeypatch.setattr(terminal, '_SHARED_PIPE', True)
    monkeypatch.setattr(terminal, '_TPUT_TIMEOUT', 0.05)
    without_ioctl(monkeypatch)
    fake.ttys = {0}
    fake.tput = (b'100\n', b'40\n')
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (79, 24)
    (process,) = fake.processes
    assert not process.killed
    deadline: float = time.monotonic() + REAL_TIMEOUT
    while fake.pipes[0][0] not in fake.closed:
        assert time.monotonic() < deadline
        time.sleep(0.01)

    assert all(
        descriptor in fake.closed for pair in fake.pipes for descriptor in pair
    )


def pipe_reader(limit: int, shared: bool) -> tuple[typing.Any, int]:
    """Return a ``_PipeReader`` on a new pipe, and the write end.

    ``shared`` picks the signal in the output pipe, a token, over a
    control pipe of its own (R9-PIPE-01).
    """
    reader_end, writer_end = os.pipe()
    reader: typing.Any = vars(terminal)['_PipeReader'](
        reader_end, limit, shared
    )
    return reader, writer_end


def file_identity(descriptor: int) -> tuple[int, int]:
    """Return the device and inode of the file that ``descriptor`` opens."""
    status: os.stat_result = os.fstat(descriptor)
    return status.st_dev, status.st_ino


def is_closed(descriptor: int, identity: tuple[int, int]) -> bool:
    """Return whether ``descriptor`` no longer opens the file ``identity``.

    The number of a closed descriptor can go to another file at once, in
    any thread, so asking only whether the number is open could see that
    other file, and closing the number to find out would close it. The
    identity of the file decides.

    Args:
        descriptor: The number of the descriptor.
        identity: What ``file_identity`` gave for it while it was open.

    Returns:
        Whether the number is closed or opens another file.
    """
    try:
        return file_identity(descriptor) != identity
    except OSError:
        return True


def test_pipe_reader_keeps_the_limit_and_drains_the_rest() -> None:
    """Hold no more than the limit, read the rest, kill once (PR4-R6-02).

    A shared pipe is read up to the token (R9-PIPE-01).
    """
    killed: list[bool] = []
    reader, writer = pipe_reader(4, True)
    reader.start(lambda: killed.append(True))
    os.write(writer, b'12345' * 100_000)
    finished: bool = reader.finish(writer)
    assert finished
    os.close(writer)
    assert bytes(reader.data) == b'1234'
    assert reader.overflow
    assert reader.total == 500_000
    assert killed == [True]


@pytest.mark.parametrize('split', [1, 8, 15])
def test_pipe_reader_finds_a_token_across_reads(split: int) -> None:
    """End at the token also when it arrives in two pieces.

    The output before the token is kept, a byte that looks like the start
    of the token is output when the rest does not follow, and what comes
    after the token is not read as output.
    """
    reader, writer = pipe_reader(64, True)
    token: bytes = reader.token
    reader.start(lambda: None)
    first: bytes = b'13' + token[:1] + b'2' + token[:split]
    os.write(writer, first)
    import time

    # Wait for the first piece to be read on its own.
    deadline: float = time.monotonic() + REAL_TIMEOUT
    while (
        reader.total + len(reader.pending) < len(first)
        and time.monotonic() < deadline
    ):
        time.sleep(0.01)

    os.write(writer, token[split:] + b'spam')
    reader.thread.join(REAL_TIMEOUT)
    assert reader.done
    assert bytes(reader.data) == b'13' + token[:1] + b'2'
    finished: bool = reader.finish(writer)
    assert finished
    os.close(writer)


@pytest.mark.parametrize('shared', [False, True], ids=['control', 'shared'])
def test_pipe_reader_that_never_started(shared: bool) -> None:
    """Close the read ends of a reader that has no thread.

    The control pipe is closed as well (R9-PIPE-01).
    """
    reader, writer = pipe_reader(64, shared)
    descriptors: list[int] = [reader.descriptor]
    if not shared:
        descriptors += reader.control
    identities: list[tuple[int, int]] = [
        file_identity(descriptor) for descriptor in descriptors
    ]
    finished: bool = reader.finish(writer)
    assert not finished
    os.close(writer)
    for descriptor, identity in zip(descriptors, identities, strict=True):
        assert is_closed(descriptor, identity)


def test_pipe_reader_that_is_given_up() -> None:
    """Leave the read end to a thread that does not end in time.

    A descendant that writes into the token of the parent could keep the
    thread from it. Here the token goes to another pipe. The thread
    closes the read end itself once its read returns, at the end of the
    pipe.
    """
    reader, writer = pipe_reader(64, True)
    opened: tuple[int, int] = file_identity(reader.descriptor)
    other_reader, other_writer = os.pipe()
    reader.start(lambda: None)
    finished: bool = reader.finish(other_writer)
    assert not finished
    assert reader.abandoned
    os.close(other_writer)
    os.close(other_reader)
    os.close(writer)
    reader.thread.join(REAL_TIMEOUT)
    assert reader.done
    assert is_closed(reader.descriptor, opened)


def test_pipe_reader_that_fails() -> None:
    """Count a read that fails as no output."""
    reader_end, writer_end = os.pipe()
    # The write end of a pipe cannot be read.
    reader: typing.Any = vars(terminal)['_PipeReader'](writer_end, 64, True)
    reader.start(lambda: None)
    reader.thread.join(REAL_TIMEOUT)
    assert reader.failed
    finished: bool = reader.finish(writer_end)
    assert not finished
    os.close(reader_end)


#: A token without a repeated byte, so that no part of it overlaps another.
TOKEN: bytes = b'ABCDEFGHIJKLMNOP'

#: The modes of ``_capture`` with a real helper: a control pipe only where
#: pipes can be selected, which Windows cannot (PR85-R9-WINDOWS-TEST).
MODES: dict[str, typing.Any] = {
    'argnames': 'shared',
    'argvalues': [False, True] if SELECTABLE_PIPES else [True],
    'ids': ['control', 'shared'] if SELECTABLE_PIPES else ['shared'],
}


def known_token(size: int) -> bytes:
    """Return the first ``size`` bytes of ``TOKEN``, as ``os.urandom``."""
    return TOKEN[:size]


def use_mode(monkeypatch: pytest.MonkeyPatch, shared: bool) -> None:
    """Pick the signal of ``_capture`` and a known token (R9-PIPE-01)."""
    monkeypatch.setattr(terminal, '_SHARED_PIPE', shared, raising=False)
    monkeypatch.setattr(os, 'urandom', known_token)


#: A helper that prints one byte more than the limit and then waits.
ONE_OVER: str = """
import sys, time
sys.stdout.buffer.write(b'1' * 65)
sys.stdout.flush()
time.sleep(30)
"""


@pytest.mark.parametrize(**MODES)
def test_capture_stops_one_byte_over_the_limit(
    monkeypatch: pytest.MonkeyPatch, shared: bool
) -> None:
    """Kill a helper at 65 bytes of output at once (R9-PIPE-01).

    The last 15 bytes of the output waited for the next read, because
    they could be the start of the token, so 65 bytes counted as 50 and
    the helper ran into its timeout instead of being stopped. A control
    pipe makes every byte output, and a shared pipe holds back only a
    part that really starts the token.
    """
    import time

    use_mode(monkeypatch, shared)
    monkeypatch.setattr(terminal, '_TPUT_TIMEOUT', 5.0)
    started: float = time.monotonic()
    with pytest.raises(ValueError, match='more than 64 bytes'):
        capture(ONE_OVER)

    assert time.monotonic() - started < 2.5


@pytest.mark.parametrize(**MODES)
@pytest.mark.parametrize(
    'output', [b'132\n', b'1' * 63 + b'\n', b''], ids=['answer', '64', 'none']
)
def test_capture_of_a_helper_that_writes_and_exits(
    monkeypatch: pytest.MonkeyPatch, shared: bool, output: bytes
) -> None:
    """Keep every byte that a helper wrote before it exited (R9-PIPE-01)."""
    use_mode(monkeypatch, shared)
    monkeypatch.setattr(terminal, '_TPUT_TIMEOUT', REAL_TIMEOUT)
    code: str = f'import sys; sys.stdout.buffer.write({output!r})'
    captured: bytes = capture(code)
    assert captured == output


def test_capture_does_not_wait_for_a_descendant_on_a_shared_pipe(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """Take the answer before the descendant ends, with a token too."""
    import signal
    import time

    use_mode(monkeypatch, True)
    monkeypatch.setattr(terminal, '_TPUT_TIMEOUT', REAL_TIMEOUT)
    pid_file: pathlib.Path = tmp_path / 'descendant.pid'
    started: float = time.monotonic()
    try:
        captured: bytes = capture(DESCENDANT, str(pid_file))
        assert captured == b'132\n'
        assert time.monotonic() - started < REAL_TIMEOUT / 2
    finally:
        os.kill(int(pid_file.read_text()), signal.SIGTERM)


@pytest.mark.parametrize('ended', [False, True], ids=['open', 'ended'])
def test_pipe_reader_with_the_signal_before_the_output(
    control_pipes: str, ended: bool
) -> None:
    """Read the queued output when the control pipe is ready first.

    The signal comes once the child has ended, so whatever the child
    wrote is in the pipe already and is read without waiting for more,
    up to the end of the pipe when that comes (R9-PIPE-01).
    """
    reader, writer = pipe_reader(64, False)
    reader.close_control_writer()
    os.write(writer, b'132\n')
    if ended:
        os.close(writer)
    reader.start(lambda: None)
    reader.thread.join(REAL_TIMEOUT)
    assert reader.done
    assert bytes(reader.data) == b'132\n'
    finished: bool = reader.finish(writer)
    assert finished
    if not ended:
        os.close(writer)


def test_pipe_reader_up_to_the_end_of_the_output(control_pipes: str) -> None:
    """End the reading at the end of the pipe, before any signal."""
    reader, writer = pipe_reader(64, False)
    reader.start(lambda: None)
    os.write(writer, b'132\n')
    os.close(writer)
    reader.thread.join(REAL_TIMEOUT)
    assert reader.done
    assert bytes(reader.data) == b'132\n'
    finished: bool = reader.finish(writer)
    assert finished


def test_pipe_reader_without_output_yet(control_pipes: str) -> None:
    """Read nothing, without waiting, from a pipe that holds nothing."""
    reader, writer = pipe_reader(64, False)
    os.set_blocking(reader.descriptor, False)
    at_end: bool = reader.read_available()
    assert not at_end
    assert reader.total == 0
    finished: bool = reader.finish(writer)
    assert not finished
    os.close(writer)


def test_pipe_reader_stops_reading_at_the_deadline(control_pipes: str) -> None:
    """Give up on queued output that the deadline cuts short."""
    reader, writer = pipe_reader(64, False)
    reader.deadline = 0.0
    reader.close_control_writer()
    os.write(writer, b'132\n')
    reader.start(lambda: None)
    reader.thread.join(REAL_TIMEOUT)
    assert reader.cut_short
    assert reader.total == 0
    finished: bool = reader.finish(writer)
    assert not finished
    os.close(writer)


def test_pipe_reader_with_a_control_pipe_holds_the_limit(
    control_pipes: str,
) -> None:
    """Hold no more than the limit and kill once, to the byte (R9-PIPE-01).

    After the signal the queued output is only read up to the overflow,
    which decides the answer already.
    """
    killed: list[bool] = []
    reader, writer = pipe_reader(4, False)
    reader.start(lambda: killed.append(True))
    os.write(writer, b'12345' * 100_000)
    finished: bool = reader.finish(writer)
    assert finished
    os.close(writer)
    assert bytes(reader.data) == b'1234'
    assert reader.overflow
    assert killed == [True]


def test_pipe_reader_with_a_control_pipe_that_fails(
    control_pipes: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Count a pipe that cannot be made non-blocking as no output."""

    def fail(descriptor: int, blocking: bool) -> None:
        raise OSError(9, 'Bad file descriptor')

    reader, writer = pipe_reader(64, False)
    monkeypatch.setattr(os, 'set_blocking', fail)
    reader.start(lambda: None)
    reader.thread.join(REAL_TIMEOUT)
    assert reader.failed
    finished: bool = reader.finish(writer)
    assert not finished
    os.close(writer)


def wait_for(condition: collections.abc.Callable[[], bool]) -> None:
    """Wait until ``condition`` holds, ``REAL_TIMEOUT`` seconds at most."""
    import time

    deadline: float = time.monotonic() + REAL_TIMEOUT
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_pipe_reader_lags_less_than_a_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hold back only an end of the output that starts the token.

    That end is ``len(token) - 1`` bytes at most, which is as far as the
    overflow check of a shared pipe can lag, and it counts as output as
    soon as the next byte shows that it is not the token (R9-PIPE-01).
    """
    monkeypatch.setattr(os, 'urandom', known_token)
    killed: list[bool] = []
    reader, writer = pipe_reader(16, True)
    reader.start(lambda: killed.append(True))
    os.write(writer, b'12' + TOKEN[:15])
    wait_for(lambda: reader.total + len(reader.pending) == 17)
    assert (reader.total, reader.pending) == (2, TOKEN[:15])
    assert killed == []
    os.write(writer, b'Z')
    wait_for(lambda: bool(killed))
    assert reader.total == 18
    finished: bool = reader.finish(writer)
    assert finished
    os.close(writer)
    assert bytes(reader.data) == b'12' + TOKEN[:14]
    assert killed == [True]


def test_pipe_reader_token_cannot_overlap_itself(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Count every byte before the token, whatever the random bytes are.

    With a token of one repeated byte, output that ended in that byte
    matched the token one byte early, so 65 bytes passed a limit of 64
    (PR85-R13-PIPE-TOKEN-OVERLAP). The first byte of the token is now
    nowhere else in it, so no end of the token is also its start.
    """

    def repeated(size: int) -> bytes:
        return b'A' * size

    monkeypatch.setattr(os, 'urandom', repeated)
    killed: list[bool] = []
    reader, writer = pipe_reader(64, True)
    token: bytes = reader.token
    reader.start(lambda: killed.append(True))
    os.write(writer, b'1' * 64 + token[:1])
    wait_for(lambda: reader.total + len(reader.pending) == 65)
    os.write(writer, token)
    reader.thread.join(REAL_TIMEOUT)
    finished: bool = reader.finish(writer)
    os.close(writer)
    # The behaviour first, so the test fails on the count of the bytes,
    # and the shape of the token that causes it after that
    # (PR85-R20-PIPE-OVERLAP-REGRESSION).
    assert reader.done
    assert reader.total == 65
    assert reader.overflow
    assert killed == [True]
    assert finished
    assert bytes(reader.data) == b'1' * 64
    assert len(token) == 16
    assert token[:1] not in token[1:]


def test_tput_that_stops_on_the_start_of_the_token(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep output that ends like the start of the token (R9-PIPE-01).

    The token follows it, and the output before the token is the answer,
    which is no number here. Every descriptor is closed.
    """
    use_mode(monkeypatch, True)
    reader_class: typing.Any = vars(terminal)['_PipeReader']
    readers: list[typing.Any] = []
    real_init: collections.abc.Callable[..., None] = reader_class.__init__

    def init(self: typing.Any, *args: typing.Any) -> None:
        real_init(self, *args)
        readers.append(self)

    monkeypatch.setattr(reader_class, '__init__', init)
    without_ioctl(monkeypatch)
    fake.ttys = {0}
    fake.tput = (b'13' + TOKEN[:15], b'40\n')
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (79, 24)
    assert bytes(readers[0].data) == b'13' + TOKEN[:15]
    assert not fake.processes[0].killed
    assert_pipes_closed(fake)


def test_pipe_reader_that_stops_on_the_start_of_the_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Time out on output that ends like the start of the token.

    The token goes to another pipe, so the reading does not end in time
    and the thread gets the read end. At the end of the pipe it keeps the
    bytes it held back as output and closes the read end (R9-PIPE-01).
    """
    use_mode(monkeypatch, True)
    monkeypatch.setattr(terminal, '_TPUT_TIMEOUT', 0.05)
    reader, writer = pipe_reader(64, True)
    opened: tuple[int, int] = file_identity(reader.descriptor)
    reader.start(lambda: None)
    os.write(writer, b'13' + TOKEN[:15])
    wait_for(lambda: reader.total + len(reader.pending) == 17)
    other_reader, other_writer = os.pipe()
    try:
        finished: bool = reader.finish(other_writer)
        assert not finished
    finally:
        os.close(other_writer)
        os.close(other_reader)

    assert reader.abandoned
    os.close(writer)
    reader.thread.join(REAL_TIMEOUT)
    assert bytes(reader.data) == b'13' + TOKEN[:15]
    assert is_closed(reader.descriptor, opened)


def test_pipe_reader_bounds_a_token_write_by_the_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stop waiting for a token write at the deadline (R9-PIPE-01).

    The token was written before the timed wait for the thread, so a
    pipe that did not take it held the parent without a limit. One
    deadline covers the write and the wait now.
    """
    import threading
    import time

    monkeypatch.setattr(os, 'urandom', known_token)
    monkeypatch.setattr(terminal, '_TPUT_TIMEOUT', 0.2)
    released: threading.Event = threading.Event()
    real_write: collections.abc.Callable[[int, bytes], int] = os.write

    def write(descriptor: int, data: bytes) -> int:
        if data == TOKEN:
            released.wait(5.0)
            raise OSError(32, 'Broken pipe')
        return real_write(descriptor, data)

    reader, writer = pipe_reader(64, True)
    opened: tuple[int, int] = file_identity(reader.descriptor)
    reader.start(lambda: None)
    monkeypatch.setattr(os, 'write', write)
    started: float = time.monotonic()
    try:
        finished: bool = reader.finish(writer)
        assert not finished
        assert time.monotonic() - started < 2.0
    finally:
        released.set()
        os.close(writer)

    reader.thread.join(REAL_TIMEOUT)
    assert reader.done
    assert is_closed(reader.descriptor, opened)


def test_pipe_reader_whose_signal_thread_cannot_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Close the copy of the write end when no thread can write the token."""
    import threading

    duplicates: list[int] = []
    real_dup: collections.abc.Callable[[int], int] = os.dup

    def dup(descriptor: int) -> int:
        duplicates.append(real_dup(descriptor))
        return duplicates[-1]

    def fail(self: object) -> None:
        raise RuntimeError("can't start new thread")

    reader, writer = pipe_reader(64, True)
    opened: tuple[int, int] = file_identity(reader.descriptor)
    written: tuple[int, int] = file_identity(writer)
    reader.start(lambda: None)
    monkeypatch.setattr(os, 'dup', dup)
    monkeypatch.setattr(threading.Thread, 'start', fail)
    with pytest.raises(RuntimeError):
        reader.finish(writer)

    # The copy of the write end opens the same file as the write end.
    (duplicate,) = duplicates
    assert is_closed(duplicate, written)
    assert reader.abandoned
    os.close(writer)
    reader.thread.join(REAL_TIMEOUT)
    assert is_closed(reader.descriptor, opened)


@pytest.mark.parametrize(
    ('environment', 'expected'),
    [
        ({'COLUMNS': '100'}, (99, 24)),
        ({'LINES': '50'}, (79, 50)),
        ({'COLUMNS': '100', 'LINES': '50'}, (99, 50)),
        ({'COLUMNS': 'spam', 'LINES': '50'}, (79, 50)),
        ({'COLUMNS': '0', 'LINES': '-5'}, (79, 24)),
    ],
)
def test_environment_without_terminal(
    fake: FakeTerminal,
    monkeypatch: pytest.MonkeyPatch,
    environment: dict[str, str],
    expected: tuple[int, int],
) -> None:
    """Keep what ``COLUMNS`` or ``LINES`` asks for without a terminal.

    The dimension that the environment does not give is the default, as it
    was in 4.2.2.
    """
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == expected


@pytest.mark.parametrize(
    ('environment', 'expected'),
    [
        ({'COLUMNS': '100'}, (99, 50)),
        ({'LINES': '30'}, (131, 30)),
        ({'COLUMNS': '100', 'LINES': '30'}, (99, 30)),
    ],
)
def test_environment_overrides_a_measured_size(
    fake: FakeTerminal,
    monkeypatch: pytest.MonkeyPatch,
    environment: dict[str, str],
    expected: tuple[int, int],
) -> None:
    """Let ``COLUMNS`` and ``LINES`` win over the terminal, each on its own.

    This is what ``shutil.get_terminal_size`` does for a terminal on
    standard output, applied to a terminal on standard error.
    """
    fake.descriptors[2] = (50, 132)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == expected


#: Whether this platform can give a child process a pseudo-terminal.
HAS_PTY: bool = all(
    importlib.util.find_spec(name) is not None
    for name in ('pty', 'fcntl', 'termios')
)
#: Mark for the tests that start a child with ``size_in_child``.
needs_pty: pytest.MarkDecorator = pytest.mark.skipif(
    not HAS_PTY,
    reason='needs POSIX pseudo-terminals: pty, fcntl and termios',
)

#: Program for a child process that writes its terminal size to the file
#: descriptor in its first argument.
CHILD: str = (
    'import os, sys\n'
    'from python_utils import terminal\n'
    'os.write(int(sys.argv[1]), repr(terminal.get_terminal_size()).encode())\n'
)


def size_in_child(
    streams: dict[int, tuple[int, int]],
    environment: dict[str, str] | None = None,
) -> str:
    """Return ``repr(get_terminal_size())`` of a child with its own terminals.

    The child runs in a new session, so it has no controlling terminal, and
    every standard stream that is not listed is ``/dev/null``. Nothing of
    the terminal that runs the tests reaches it. POSIX only: a test that
    calls this carries the ``needs_pty`` mark.

    Args:
        streams: The ``(rows, columns)`` of the pseudo-terminal to put on a
            standard stream, by file descriptor.
        environment: Values for ``COLUMNS`` and ``LINES``, which are unset
            otherwise.

    Returns:
        What the child wrote.
    """
    import fcntl
    import pty
    import termios

    env: dict[str, str] = {
        name: value
        for name, value in os.environ.items()
        if name not in ('COLUMNS', 'LINES')
    }
    env['PYTHONPATH'] = os.pathsep.join(sys.path)
    env.update(environment or {})
    read_fd, write_fd = os.pipe()
    opened: list[int] = [read_fd, write_fd]
    stdio: list[int] = [subprocess.DEVNULL] * 3
    try:
        for descriptor, (rows, columns) in streams.items():
            master, slave = pty.openpty()
            opened += [master, slave]
            fcntl.ioctl(
                slave,
                termios.TIOCSWINSZ,
                struct.pack('HHHH', rows, columns, 0, 0),
            )
            stdio[descriptor] = slave

        subprocess.run(
            [sys.executable, '-c', CHILD, str(write_fd)],
            stdin=stdio[0],
            stdout=stdio[1],
            stderr=stdio[2],
            env=env,
            pass_fds=(write_fd,),
            start_new_session=True,
            check=True,
            timeout=60,
        )
        os.close(write_fd)
        opened.remove(write_fd)
        return os.read(read_fd, 1000).decode()
    finally:
        for descriptor in opened:
            os.close(descriptor)


@needs_pty
@pytest.mark.parametrize(
    ('streams', 'expected'),
    [
        ((0, 1, 2), (131, 50)),
        ((1,), (131, 50)),
        ((0, 2), (131, 50)),
        ((2,), (131, 50)),
        ((0,), (131, 50)),
        ((), (79, 24)),
    ],
    ids=str,
)
def test_pseudo_terminal_on_standard_streams(
    streams: tuple[int, ...], expected: tuple[int, int]
) -> None:
    """Measure a real pseudo-terminal of 132 by 50 on any standard stream.

    In 4.2.2 only the terminal on standard output was measured (S5).
    """
    sizes: dict[int, tuple[int, int]] = dict.fromkeys(streams, (50, 132))
    child_size: str = size_in_child(sizes)
    assert child_size == repr(expected)


@pytest.mark.parametrize(
    ('environment', 'expected'),
    [
        ({'COLUMNS': '1', 'LINES': '24'}, (1, 24)),
        ({'COLUMNS': '1', 'LINES': '1'}, (1, 1)),
        ({'COLUMNS': '1'}, (1, 24)),
        ({'COLUMNS': '2', 'LINES': '24'}, (1, 24)),
        ({'COLUMNS': '3', 'LINES': '24'}, (2, 24)),
    ],
)
def test_width_never_becomes_zero(
    fake: FakeTerminal,
    monkeypatch: pytest.MonkeyPatch,
    environment: dict[str, str],
    expected: tuple[int, int],
) -> None:
    """Take the last column off only when another one is left (S6).

    4.2.2 returned a width of 0 for ``COLUMNS=1``, which a caller divides
    by or multiplies a bar with.
    """
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == expected

    for name in environment:
        monkeypatch.delenv(name)

    fake.stdout = (int(environment['COLUMNS']), expected[1])
    reported = terminal.get_terminal_size()
    assert reported == expected

    fake.stdout = None
    fake.descriptors[2] = (expected[1], int(environment['COLUMNS']))
    reported = terminal.get_terminal_size()
    assert reported == expected


@pytest.mark.parametrize(
    'unusable',
    [(0, 0), (0, 132), (50, 0), (-1, -1), (-1, 132), (50, -1)],
    ids=str,
)
def test_unusable_descriptor_does_not_hide_the_next(
    fake: FakeTerminal, unusable: tuple[int, int]
) -> None:
    """Move on from a descriptor whose terminal reports no usable size (S6).

    A terminal without a window size answers the ioctl with zeros. In
    4.2.2 that answer from standard input ended the search, so a sized
    terminal on standard error was never asked.
    """
    fake.descriptors = {0: unusable, 2: (50, 132)}
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (131, 50)

    fake.descriptors = {0: unusable, 1: unusable, 2: unusable}
    fake.controlling = (40, 100)
    reported = terminal.get_terminal_size()
    assert reported == (99, 40)

    fake.controlling = unusable
    reported = terminal.get_terminal_size()
    assert reported == (79, 24)
    assert fake.descriptors == {0: unusable, 1: unusable, 2: unusable}


@pytest.mark.parametrize(
    ('stdout', 'environment', 'with_stderr', 'without_stderr'),
    [
        ((100, 0), {}, (131, 50), (79, 24)),
        ((0, 40), {}, (131, 50), (79, 24)),
        ((100, 0), {'LINES': '30'}, (131, 30), (79, 30)),
        ((0, 40), {'COLUMNS': '90'}, (89, 50), (89, 24)),
        ((100, 0), {'COLUMNS': '90'}, (89, 50), (89, 24)),
        ((0, 40), {'LINES': '30'}, (131, 30), (79, 30)),
        ((0, 0), {'LINES': '30'}, (131, 30), (79, 30)),
        ((100, 40), {'LINES': '30'}, (99, 30), (99, 30)),
        ((100, 40), {'COLUMNS': '90'}, (89, 40), (89, 40)),
        ((100, 0), {'COLUMNS': '90', 'LINES': '30'}, (89, 30), (89, 30)),
    ],
    ids=str,
)
def test_incomplete_size_on_stdout_is_not_a_request(
    fake: FakeTerminal,
    monkeypatch: pytest.MonkeyPatch,
    stdout: tuple[int, int],
    environment: dict[str, str],
    with_stderr: tuple[int, int],
    without_stderr: tuple[int, int],
) -> None:
    """Reject a terminal on standard output that reports half a size (R4-07).

    ``shutil`` reports the one number that such a terminal has, next to
    its fallback for the other. That number was taken for a ``COLUMNS`` or
    ``LINES`` value and overrode the size of the next terminal, or the
    default. Only the environment is a request. When it gives one of the
    two, ``shutil`` hides what the terminal says for it, so the terminal
    is asked directly.
    """
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    fake.stdout = stdout
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == without_stderr

    fake.descriptors[2] = (50, 132)
    reported = terminal.get_terminal_size()
    assert reported == with_stderr
    assert fake.tput_calls == []


@pytest.mark.parametrize(
    ('value', 'expected'),
    [
        ('100', 99),
        (' 100 ', 99),
        ('+100', 99),
        ('1_00', 99),
        ('0', 131),
        ('-100', 131),
        ('100.0', 131),
        ('spam', 131),
        ('', 131),
    ],
)
def test_environment_is_read_as_shutil_reads_it(
    fake: FakeTerminal,
    monkeypatch: pytest.MonkeyPatch,
    value: str,
    expected: int,
) -> None:
    """Take from ``COLUMNS`` what ``int()`` takes and is positive (R4-07)."""
    import shutil

    monkeypatch.setenv('COLUMNS', value)
    fake.stdout = (132, 50)
    assert shutil.get_terminal_size(fallback=(0, 0)).columns == expected + 1
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (expected, 50)

    fake.stdout = None
    fake.descriptors[2] = (50, 132)
    reported = terminal.get_terminal_size()
    assert reported == (expected, 50)


@pytest.mark.parametrize('stream', [None, 'closed', 'detached'])
def test_one_request_without_a_standard_output(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch, stream: str | None
) -> None:
    """Move on when standard output is not there to be asked (R4-07)."""

    class Unusable:
        """A standard output without a file descriptor."""

        def fileno(self) -> int:
            """Fail as a closed or a detached stream does."""
            if stream == 'closed':
                raise ValueError('I/O operation on closed file')

            raise OSError('no file descriptor')

    monkeypatch.setattr(sys, '__stdout__', stream and Unusable())
    monkeypatch.setenv('COLUMNS', '100')
    fake.stdout = (132, 50)
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (99, 24)

    fake.descriptors[2] = (40, 132)
    reported = terminal.get_terminal_size()
    assert reported == (99, 40)


@needs_pty
def test_pseudo_terminal_with_half_a_size_on_stdout() -> None:
    """Skip a real terminal on standard output that has no rows (R4-07)."""
    child_size: str = size_in_child({1: (0, 100), 2: (50, 132)})
    assert child_size == '(131, 50)'
    child_size = size_in_child({1: (0, 100)})
    assert child_size == '(79, 24)'
    child_size = size_in_child({1: (40, 0), 2: (50, 132)})
    assert child_size == '(131, 50)'
    child_size = size_in_child({1: (0, 100), 2: (50, 132)}, {'LINES': '30'})
    assert child_size == '(131, 30)'


#: Window sizes as ``(rows, columns)`` with a number above 32,767, the
#: largest signed short, and what ``get_terminal_size`` reports for them.
WIDE_SIZES: tuple[tuple[tuple[int, int], tuple[int, int]], ...] = (
    ((50, 40000), (39999, 50)),
    ((50, 32768), (32767, 50)),
    ((50, 65535), (65534, 50)),
    ((40000, 132), (131, 40000)),
    ((65535, 65535), (65534, 65535)),
)


@pytest.mark.parametrize(('size', 'expected'), WIDE_SIZES, ids=str)
@pytest.mark.parametrize('descriptor', [0, 2, CONTROLLING_FD])
def test_window_size_above_a_signed_short(
    fake: FakeTerminal,
    descriptor: int,
    size: tuple[int, int],
    expected: tuple[int, int],
) -> None:
    """Read the window size as the unsigned shorts it is made of (PR4-06).

    ``struct winsize`` has four unsigned shorts. Read as signed ones, a
    terminal of 40,000 columns on standard error had a negative width, and
    a valid measurement was thrown away for the default.
    """
    if descriptor == CONTROLLING_FD:
        fake.controlling = size
    else:
        fake.descriptors[descriptor] = size

    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == expected


@needs_pty
@pytest.mark.parametrize(('size', 'expected'), WIDE_SIZES, ids=str)
def test_pseudo_terminal_wider_than_a_signed_short(
    size: tuple[int, int], expected: tuple[int, int]
) -> None:
    """Measure a real terminal of 40,000 columns behind a redirect (PR4-06).

    Standard output is redirected, so the size comes from the ioctl on
    standard error or standard input.
    """
    child_size: str = size_in_child({2: size})
    assert child_size == repr(expected)
    child_size = size_in_child({0: size})
    assert child_size == repr(expected)
    child_size = size_in_child({0: (0, 0), 2: size})
    assert child_size == repr(expected)


@needs_pty
def test_pseudo_terminal_without_a_size_on_stdin() -> None:
    """Skip a real zero-size terminal on standard input (S6)."""
    child_size: str = size_in_child({0: (0, 0), 2: (50, 132)})
    assert child_size == '(131, 50)'
    child_size = size_in_child({0: (0, 0), 2: (0, 0)})
    assert child_size == '(79, 24)'


@needs_pty
@pytest.mark.parametrize(
    ('environment', 'expected'),
    [
        ({'COLUMNS': '1', 'LINES': '24'}, (1, 24)),
        ({'COLUMNS': '-5', 'LINES': '-5'}, (79, 24)),
        ({'COLUMNS': '0', 'LINES': '0'}, (79, 24)),
        ({'COLUMNS': '1'}, (1, 24)),
    ],
    ids=str,
)
def test_pseudo_terminal_free_environment(
    environment: dict[str, str], expected: tuple[int, int]
) -> None:
    """Check the environment in a real process without a terminal (S6)."""
    child_size: str = size_in_child({}, environment)
    assert child_size == repr(expected)


@pytest.mark.parametrize(
    ('environment', 'expected'),
    [
        ({'COLUMNS': '-5', 'LINES': '-5'}, (79, 24)),
        ({'COLUMNS': '-80', 'LINES': '24'}, (79, 24)),
        ({'COLUMNS': '80', 'LINES': '-24'}, (79, 24)),
        ({'COLUMNS': '0', 'LINES': '24'}, (79, 24)),
        ({'COLUMNS': '80', 'LINES': '24'}, (80, 24)),
        ({'COLUMNS': '1', 'LINES': '24'}, (1, 24)),
        ({'COLUMNS': 'spam', 'LINES': '24'}, (79, 24)),
        ({}, (79, 24)),
    ],
    ids=str,
)
def test_environment_branch_needs_positive_sizes(
    fake: FakeTerminal,
    monkeypatch: pytest.MonkeyPatch,
    environment: dict[str, str],
    expected: tuple[int, int],
) -> None:
    """Accept ``COLUMNS`` and ``LINES`` only when both are positive (S6).

    This branch reads the environment itself when ``shutil`` raises. 4.2.2
    returned ``(-5, -5)`` from it. A usable pair is returned as it is.
    """

    def broken(fallback: tuple[int, int] = (80, 24)) -> os.terminal_size:
        """Stand in for a ``shutil.get_terminal_size`` that fails."""
        raise OSError('no terminal')

    import shutil

    monkeypatch.setattr(shutil, 'get_terminal_size', broken)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == expected


@pytest.mark.parametrize(
    ('environment', 'expected'),
    [
        ({'COLUMNS': '-5', 'LINES': '-5'}, None),
        ({'COLUMNS': '80', 'LINES': '0'}, None),
        ({'COLUMNS': '0', 'LINES': '24'}, None),
        ({'COLUMNS': 'spam', 'LINES': '24'}, None),
        ({'COLUMNS': '80'}, None),
        ({}, None),
        ({'COLUMNS': '80', 'LINES': '24'}, (80, 24)),
        ({'COLUMNS': '1', 'LINES': '1'}, (1, 1)),
    ],
    ids=str,
)
def test_ioctl_probe_checks_its_environment_fallback(
    fake: FakeTerminal,
    monkeypatch: pytest.MonkeyPatch,
    environment: dict[str, str],
    expected: tuple[int, int] | None,
) -> None:
    """Give the last resort of the ioctl probe the same check (S6)."""
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    probe: typing.Any = vars(terminal)['_get_terminal_size_linux']
    probed: tuple[int, int] | None = probe()
    assert probed == expected

    fake.descriptors[1] = (50, 132)
    probed = probe()
    assert probed == (132, 50)


def fake_blessings(
    width: int | None, height: int | None
) -> types.SimpleNamespace:
    """Return a ``blessings`` module whose terminal has a fixed size."""
    size: types.SimpleNamespace = types.SimpleNamespace(
        width=width, height=height
    )
    return types.SimpleNamespace(Terminal=lambda: size)


@pytest.mark.parametrize(
    ('size', 'expected'),
    [
        ((100, 40), (100, 40)),
        ((1, 40), (1, 40)),
        ((None, None), (79, 24)),
        ((100, None), (79, 24)),
        ((0, 40), (79, 24)),
        ((-5, -5), (79, 24)),
        ((100, -5), (79, 24)),
    ],
    ids=str,
)
def test_blessings_needs_positive_sizes(
    fake: FakeTerminal,
    monkeypatch: pytest.MonkeyPatch,
    size: tuple[int | None, int | None],
    expected: tuple[int, int],
) -> None:
    """Accept the size from ``blessings`` only when both are positive."""
    monkeypatch.setitem(sys.modules, 'blessings', fake_blessings(*size))
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == expected


@pytest.mark.parametrize(
    ('output', 'expected'),
    [
        ((b'100', b'40'), (100, 40)),
        ((b'1', b'40'), (1, 40)),
        ((b'0', b'0'), (79, 24)),
        ((b'-1', b'40'), (79, 24)),
        ((b'100', b'-1'), (79, 24)),
        ((b'', b''), (79, 24)),
    ],
    ids=str,
)
def test_tput_needs_positive_sizes(
    fake: FakeTerminal,
    monkeypatch: pytest.MonkeyPatch,
    output: tuple[bytes, bytes],
    expected: tuple[int, int],
) -> None:
    """Accept the size from ``tput`` only when both are positive."""
    monkeypatch.setitem(sys.modules, 'fcntl', None)
    monkeypatch.setitem(sys.modules, 'termios', None)
    fake.ttys = {0}
    fake.tput = output
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == expected


#: The handle that the stub of ``GetStdHandle`` returns for standard error.
STDERR_HANDLE: int = 7
#: The handle that the stub of ``CreateFileW`` returns for ``CONOUT$``.
CONOUT_HANDLE: int = 8
#: The arguments of ``CreateFileW`` after the path: read and write access,
#: shared reading and writing, no security attributes, an existing file, no
#: flags and no template.
CONOUT_ARGUMENTS: tuple[object, ...] = (
    0x80000000 | 0x40000000,
    0x1 | 0x2,
    None,
    3,
    0,
    None,
)


class FakeConsole:
    """A Windows console with a fixed screen buffer.

    Attributes:
        window: The ``(left, top, right, bottom)`` of the visible window on
            standard error, all inclusive, or ``None`` when standard error
            is not a console.
        console: The window of the console that the process is attached
            to, which ``CONOUT$`` opens, or ``None`` when there is no
            console and the open fails.
        handles: The standard handles that were asked for.
        opened: The paths and arguments of every ``CreateFileW`` call.
        closed: The handles that were closed.
        broken: Whether ``GetConsoleScreenBufferInfo`` raises for
            ``CONOUT$``, as a failing foreign call can.
        windll: A ``ctypes.windll`` whose ``kernel32`` has the console
            calls that the Windows branch uses.
    """

    def __init__(
        self,
        window: tuple[int, int, int, int] | None,
        console: tuple[int, int, int, int] | None = None,
    ) -> None:
        """Store the windows that the console reports."""
        self.window: tuple[int, int, int, int] | None = window
        self.console: tuple[int, int, int, int] | None = console
        self.handles: list[int] = []
        self.opened: list[tuple[object, ...]] = []
        self.closed: list[int] = []
        self.broken: bool = False
        self.windll: types.SimpleNamespace = types.SimpleNamespace(
            kernel32=types.SimpleNamespace(
                GetStdHandle=self.get_std_handle,
                GetConsoleScreenBufferInfo=self.get_screen_buffer_info,
                CreateFileW=self.create_file,
                CloseHandle=self.close_handle,
            )
        )

    def get_std_handle(self, number: int) -> int:
        """Return a handle for the standard stream ``number``."""
        self.handles.append(number)
        return STDERR_HANDLE

    def create_file(self, path: str, *args: object) -> int:
        """Open ``CONOUT$``, or fail with ``INVALID_HANDLE_VALUE``."""
        self.opened.append((path, *args))
        if path != 'CONOUT$' or self.console is None:
            return -1

        return CONOUT_HANDLE

    def close_handle(self, handle: int) -> int:
        """Close ``handle``."""
        self.closed.append(handle)
        return 1

    def get_screen_buffer_info(self, handle: int, buffer: typing.Any) -> int:
        """Fill ``buffer`` with a ``CONSOLE_SCREEN_BUFFER_INFO``."""
        window: tuple[int, int, int, int] | None
        if handle == STDERR_HANDLE:
            window = self.window
        else:
            assert handle == CONOUT_HANDLE
            assert handle not in self.closed
            if self.broken:
                raise OSError('the console call failed')

            window = self.console

        if window is None:
            return 0

        # A buffer of 200 by 9001 cells, the cursor, the attributes, the
        # visible window and the largest possible window.
        buffer.raw = struct.pack(
            'hhhhHhhhhhh', 200, 9001, 0, 0, 7, *window, 200, 60
        )
        return 1


@pytest.mark.parametrize(
    ('window', 'expected'),
    [
        ((0, 0, 79, 24), (80, 25)),
        ((0, 8976, 119, 9000), (120, 25)),
        ((10, 5, 10, 5), (1, 1)),
        (None, None),
    ],
    ids=str,
)
def test_windows_console_window_is_inclusive(
    fake: FakeTerminal,
    monkeypatch: pytest.MonkeyPatch,
    window: tuple[int, int, int, int] | None,
    expected: tuple[int, int] | None,
) -> None:
    """Count the last column and row of the Windows console window (W1).

    The window of a console screen buffer is given by the coordinates of
    its first and last cell, so a window from column 0 to 79 is 80 wide.
    4.2.2 subtracted the two and came out one short both ways. The console
    is a stub here: this is not verified on Windows.
    """
    console: FakeConsole = FakeConsole(window)
    monkeypatch.setattr(ctypes, 'windll', console.windll, raising=False)
    probe: typing.Any = vars(terminal)['_get_terminal_size_windows']
    probed: tuple[int, int] | None = probe()
    assert probed == expected
    assert console.handles == [-12]
    assert console.closed == []


def test_windows_console_through_get_terminal_size(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Report the Windows console like any measured terminal (W1)."""
    monkeypatch.setitem(sys.modules, 'fcntl', None)
    monkeypatch.setitem(sys.modules, 'termios', None)
    monkeypatch.setattr(
        ctypes, 'windll', FakeConsole((0, 0, 119, 29)).windll, raising=False
    )
    fake.tput = (b'80', b'24')
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (119, 30)
    assert fake.tput_calls == []

    monkeypatch.setattr(
        ctypes, 'windll', FakeConsole(None).windll, raising=False
    )
    reported = terminal.get_terminal_size()
    assert reported == (79, 24)
    assert fake.tput_calls == []

    fake.ttys = {2}
    reported = terminal.get_terminal_size()
    assert reported == (80, 24)
    assert fake.tput_calls == [['tput', 'cols'], ['tput', 'lines']]


@pytest.mark.parametrize(
    ('console', 'broken', 'expected', 'closed'),
    [
        ((0, 0, 99, 39), False, (100, 40), [CONOUT_HANDLE]),
        ((5, 0, 5, 0), False, (1, 1), [CONOUT_HANDLE]),
        (None, False, None, []),
        ((0, 0, 99, 39), True, None, [CONOUT_HANDLE]),
    ],
    ids=['console', 'one cell', 'no console', 'failing call'],
)
def test_windows_console_of_redirected_outputs(
    fake: FakeTerminal,
    monkeypatch: pytest.MonkeyPatch,
    console: tuple[int, int, int, int] | None,
    broken: bool,
    expected: tuple[int, int] | None,
    closed: list[int],
) -> None:
    """Measure the attached console through ``CONOUT$`` (PR4-R3-04).

    With standard output and standard error redirected, the handle of
    standard error is no console. ``CONOUT$`` opens the screen buffer of the
    console that the process is attached to, whatever its standard handles
    are, and fails when there is no console. The handle is closed after the
    measurement, also when it fails. The console is a stub here: this is
    not verified on Windows.
    """
    stub: FakeConsole = FakeConsole(None, console)
    stub.broken = broken
    monkeypatch.setattr(ctypes, 'windll', stub.windll, raising=False)
    probe: typing.Any = vars(terminal)['_get_terminal_size_windows']
    probed: tuple[int, int] | None = probe()
    assert probed == expected
    assert stub.handles == [-12]
    assert stub.opened == [('CONOUT$', *CONOUT_ARGUMENTS)]
    assert stub.closed == closed


def test_windows_console_of_redirected_outputs_in_get_terminal_size(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Report the attached console when both outputs are redirected.

    ``prog > out.txt 2> err.txt`` in a console of 120 by 30 gave the
    default in 4.2.2, and a Windows installation has no ``tput`` to ask
    (PR4-R3-04).
    """
    monkeypatch.setitem(sys.modules, 'fcntl', None)
    monkeypatch.setitem(sys.modules, 'termios', None)
    fake.ttys = {0}
    stub: FakeConsole = FakeConsole(None, (0, 0, 119, 29))
    monkeypatch.setattr(ctypes, 'windll', stub.windll, raising=False)
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (119, 30)
    assert fake.tput_calls == []
    assert stub.closed == [CONOUT_HANDLE]


class ImportRecorder:
    """A finder that records the modules that are imported, finding none."""

    def __init__(self) -> None:
        """Start without any import."""
        self.names: list[str] = []

    def find_spec(
        self, name: str, path: object = None, target: object = None
    ) -> None:
        """Record ``name`` and leave it to the other finders."""
        self.names.append(name)


def test_terminal_size_imports_no_ipython(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ask a notebook only when ``IPython`` was imported already.

    4.2.2 imported ``IPython`` on every call, which cost a failed import
    each time without it and loaded it with it. A notebook always has it
    imported, so ``sys.modules`` tells the same answer without an import.
    """
    recorder: ImportRecorder = ImportRecorder()
    monkeypatch.delitem(sys.modules, 'IPython')
    monkeypatch.setattr(sys, 'meta_path', [recorder, *sys.meta_path])
    fake.stdout = (132, 50)
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (131, 50)
    assert 'IPython' not in recorder.names


@pytest.mark.parametrize('notebook', [True, False])
def test_terminal_size_in_a_notebook(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch, notebook: bool
) -> None:
    """Report 79 by 24 columns in a notebook of an imported ``IPython``."""

    class ZMQInteractiveShell:
        """The shell of a notebook kernel."""

    ipython: types.ModuleType = types.ModuleType('IPython')
    shell: object = ZMQInteractiveShell() if notebook else object()
    ipython.__dict__['get_ipython'] = lambda: shell
    ipykernel: types.ModuleType = types.ModuleType('ipykernel')
    zmqshell: types.ModuleType = types.ModuleType('ipykernel.zmqshell')
    zmqshell.__dict__['ZMQInteractiveShell'] = ZMQInteractiveShell
    ipykernel.__dict__['zmqshell'] = zmqshell
    monkeypatch.setitem(sys.modules, 'IPython', ipython)
    monkeypatch.setitem(sys.modules, 'ipykernel', ipykernel)
    monkeypatch.setitem(sys.modules, 'ipykernel.zmqshell', zmqshell)
    fake.stdout = (132, 50)
    expected: tuple[int, int] = (79, 24) if notebook else (131, 50)
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == expected


@pytest.mark.parametrize(
    ('interruption', 'hangs'),
    [(KeyboardInterrupt(), 0), (None, 1)],
    ids=['interrupted', 'timed out'],
)
@pytest.mark.parametrize(
    'kill_error', [None, OSError('kill refused')], ids=['killed', 'refused']
)
def test_capture_stops_the_helper_on_any_way_out_of_the_wait(
    fake: FakeTerminal,
    monkeypatch: pytest.MonkeyPatch,
    interruption: BaseException | None,
    hangs: int,
    kill_error: Exception | None,
) -> None:
    """Kill and reap the helper, then close (PR85-R9-PIPE-INTERRUPT).

    A ``KeyboardInterrupt`` from the wait left the helper running while
    the reader was signalled and the pipe closed. The error of a failing
    kill replaced the one that the wait raised.
    """
    fake.tput = (b'100\n', b'40\n')
    fake.tput_hangs = hangs

    def popen(command: list[str], **kwargs: object) -> FakeProcess:
        process: FakeProcess = fake.popen(command, **kwargs)
        process.interruption = interruption
        process.kill_error = kill_error
        return process

    monkeypatch.setattr(subprocess, 'Popen', popen)
    expected: type[BaseException] = (
        subprocess.TimeoutExpired
        if interruption is None
        else KeyboardInterrupt
    )
    capture_output: typing.Any = vars(terminal)['_capture']
    with pytest.raises(expected):
        capture_output([fake.tput_path, 'cols'])

    (process,) = fake.processes
    assert process.killed
    assert process.timeouts == [1.0, 1.0]
    assert_pipes_closed(fake)


@pytest.mark.parametrize(
    ('interruption', 'hangs', 'expected'),
    [
        (KeyboardInterrupt(), 0, KeyboardInterrupt),
        (None, 1, subprocess.TimeoutExpired),
        (None, 0, OSError),
    ],
    ids=['interrupted', 'timed out', 'ended'],
)
@pytest.mark.parametrize('failing', ['dup', 'close'])
def test_capture_keeps_its_error_when_the_reader_cannot_be_signalled(
    fake: FakeTerminal,
    monkeypatch: pytest.MonkeyPatch,
    interruption: BaseException | None,
    hangs: int,
    expected: type[BaseException],
    failing: str,
) -> None:
    """Keep the error of the wait over one of the cleanup (PR85-R10-PIPE-01).

    On a shared pipe the token is written through ``os.dup``, which fails
    when the descriptor table is full. Its ``OSError`` replaced the
    ``KeyboardInterrupt`` of the wait, which the terminal size then
    swallowed, where PR85-R9-PIPE-INTERRUPT promises that the interruption
    propagates. The cleanup error is raised only when the capture would
    otherwise have succeeded, and the pipes are closed in every case,
    also when closing the write end fails after it was closed.
    """
    import time

    fake.tput = (b'100\n', b'40\n')
    fake.tput_hangs = hangs

    def popen(command: list[str], **kwargs: object) -> FakeProcess:
        process: FakeProcess = fake.popen(command, **kwargs)
        process.interruption = interruption
        return process

    def dup(descriptor: int) -> int:
        raise OSError(24, 'Too many open files')

    recorded_close: typing.Callable[[int], None] = os.close

    def close(descriptor: int) -> None:
        recorded_close(descriptor)
        if descriptor == fake.pipes[0][1]:
            raise OSError(9, 'Bad file descriptor')

    monkeypatch.setattr(subprocess, 'Popen', popen)
    if failing == 'dup':
        monkeypatch.setattr(terminal, '_SHARED_PIPE', True)
        monkeypatch.setattr(os, 'dup', dup)
    else:
        monkeypatch.setattr(os, 'close', close)
    capture_output: typing.Any = vars(terminal)['_capture']
    with pytest.raises(expected) as caught:
        capture_output([fake.tput_path, 'cols'])

    errors: dict[str, tuple[int, str]] = {
        'dup': (24, 'Too many open files'),
        'close': (9, 'Bad file descriptor'),
    }
    if expected is OSError:
        assert caught.value.args == errors[failing]
    deadline: float = time.monotonic() + REAL_TIMEOUT
    while not all(
        descriptor in fake.closed for pair in fake.pipes for descriptor in pair
    ):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    assert_pipes_closed(fake)


@pytest.mark.parametrize('source', ['blessings', 'tput'])
@pytest.mark.parametrize(
    ('variable', 'value'), [('COLUMNS', '120'), ('LINES', '30')]
)
def test_blessings_and_tput_sizes_are_returned_as_they_are(
    fake: FakeTerminal,
    monkeypatch: pytest.MonkeyPatch,
    source: str,
    variable: str,
    value: str,
) -> None:
    """Return what ``blessings`` or ``tput`` reports (PR85-R10-DOCS-01).

    4.2.2 returned the size of these sources as they report it, and both
    read ``COLUMNS`` and ``LINES`` themselves. The branch took a column
    off and put ``COLUMNS`` or ``LINES`` in place of what they report, so
    ``COLUMNS=120`` gave ``(119, 40)`` for a report of ``(100, 40)``.
    """
    monkeypatch.setenv(variable, value)
    if source == 'blessings':
        monkeypatch.setitem(sys.modules, 'blessings', fake_blessings(100, 40))
    else:
        monkeypatch.setitem(sys.modules, 'fcntl', None)
        monkeypatch.setitem(sys.modules, 'termios', None)
        fake.ttys = {0}
        fake.tput = (b'100', b'40')
    reported: tuple[int, int] = terminal.get_terminal_size()
    assert reported == (100, 40)


def test_shared_reader_ends_by_the_deadline_without_its_signal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """Stop an abandoned reader at the deadline (PR85-R11-PIPE-ABANDON).

    When ``os.dup`` fails, the token never reaches the pipe, and a
    descendant that holds a write end of it keeps the end of the pipe
    away, so the reader that the parent handed the read end to waited in
    ``os.read`` for as long as the descendant ran. Where a selector can
    wait for a pipe, the reader now waits in steps and stops once the
    parent gives it up, closing the read end. Where it cannot, as on
    Windows, the reader peeks the pipe and stops in the same way.
    """
    import signal

    readers: list[typing.Any] = []
    reader_class: type = vars(terminal)['_PipeReader']

    def make_reader(*args: typing.Any) -> typing.Any:
        reader: typing.Any = reader_class(*args)
        readers.append(reader)
        return reader

    closed: list[int] = []
    real_close: typing.Callable[[int], None] = os.close

    def close(descriptor: int) -> None:
        closed.append(descriptor)
        real_close(descriptor)

    def dup(descriptor: int) -> int:
        raise OSError(24, 'Too many open files')

    use_mode(monkeypatch, True)
    monkeypatch.setattr(terminal, '_TPUT_TIMEOUT', REAL_TIMEOUT)
    monkeypatch.setattr(terminal, '_PipeReader', make_reader)
    monkeypatch.setattr(os, 'close', close)
    monkeypatch.setattr(os, 'dup', dup)
    pid_file: pathlib.Path = tmp_path / 'descendant.pid'
    try:
        with pytest.raises(OSError, match='Too many open files'):
            capture(DESCENDANT, str(pid_file))

        # The parent gives the reader up at once when `os.dup` fails, so
        # the reader stops within `_POLL_INTERVAL`, far below the deadline.
        # On Windows it peeks the pipe instead of selecting it, and stops
        # in the same way (PR85-R11-PIPE-ABANDON).
        (reader,) = readers
        reader.thread.join(2.0)
        assert not reader.thread.is_alive()
        assert reader.descriptor in closed
    finally:
        os.kill(int(pid_file.read_text()), signal.SIGTERM)
        readers[0].thread.join(REAL_TIMEOUT)


class _SocketsOnlySelector(selectors.SelectSelector):
    """A selector that refuses to wait for a pipe, as on Windows."""

    def select(
        self, timeout: float | None = None
    ) -> list[tuple[selectors.SelectorKey, int]]:
        raise OSError(10038, 'An operation was attempted on something')


def test_shared_reader_without_a_selector_for_pipes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read a shared pipe with waiting reads (PR85-R11-PIPE-ABANDON).

    Where a selector cannot wait for a pipe, as on Windows, the reader of
    a shared pipe reads up to the token or the end of the pipe, each read
    waiting for data, as before.
    """
    monkeypatch.setattr(selectors, 'DefaultSelector', _SocketsOnlySelector)
    reader, writer = pipe_reader(64, True)
    reader.start(lambda: None)
    os.write(writer, b'132\n')
    os.close(writer)
    reader.thread.join(REAL_TIMEOUT)
    assert reader.done
    assert not reader.failed
    assert bytes(reader.data) == b'132\n'
    reader.close()


def selected_peek(descriptor: int) -> typing.Callable[[], int | None]:
    """Return a peek of a real pipe, as ``_pipe_peek`` gives on Windows.

    ``select`` stands in for ``PeekNamedPipe``: the pipe holds a byte when
    a read does not wait.
    """
    import select

    def peek() -> int | None:
        return 1 if select.select([descriptor], [], [], 0)[0] else 0

    return peek


def stand_in_peek(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the shared reader peek its pipe, as it does on Windows.

    Where a selector can wait for a pipe, ``select`` stands in for
    ``PeekNamedPipe`` and the selector is one that refuses pipes. On
    Windows the selector refuses them already, and the real
    ``PeekNamedPipe`` runs.
    """
    monkeypatch.setattr(selectors, 'DefaultSelector', _SocketsOnlySelector)
    if SELECTABLE_PIPES:
        monkeypatch.setattr(terminal, '_pipe_peek', selected_peek)


def test_shared_reader_peeks_where_no_selector_waits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stop a reader that peeks once it is given up (PR85-R11-PIPE-ABANDON).

    Where no selector can wait for a pipe, as on Windows, every read
    waited for data or the end of the pipe, so a descendant that kept the
    write end open after ``os.dup`` failed kept the thread and the read
    end alive. The reader asks how many bytes the pipe holds now, reads
    only those, and stops within ``_POLL_INTERVAL`` once the parent gives
    it up, with the bytes held back as a possible start of the token
    kept as output.
    """
    stand_in_peek(monkeypatch)
    closed: list[int] = []
    real_close: typing.Callable[[int], None] = os.close

    def close(descriptor: int) -> None:
        closed.append(descriptor)
        real_close(descriptor)

    monkeypatch.setattr(os, 'close', close)
    import time

    reader, writer = pipe_reader(64, True)
    # The release hands the read end over and tells the reader to stop, so
    # it runs outside an `assert`, which `python -O` strips, and once in
    # any case, also when an earlier step fails
    # (PR85-R20-PIPE-ASSERT-RELEASE).
    released: list[bool] = []
    try:
        reader.start(lambda: None)
        os.write(writer, b'132\n' + reader.token[:1])
        deadline: float = time.monotonic() + REAL_TIMEOUT
        while len(reader.data) < 4 and time.monotonic() < deadline:
            time.sleep(0.01)

        released.append(reader.release())
        assert released == [True]
        reader.thread.join(2.0)
        assert not reader.thread.is_alive()
        assert reader.cut_short
        assert bytes(reader.data) == b'132\n' + reader.token[:1]
        assert reader.descriptor in closed
    finally:
        try:
            if not released:
                reader.release()
            if reader.thread.is_alive():
                reader.thread.join(2.0)
        finally:
            real_close(writer)


def test_shared_reader_peeks_soon_after_output_arrives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read output that arrives after a wait within a few milliseconds.

    The reader that peeks an empty pipe pauses for at most the longest
    time of ``_PEEK_PAUSES``, not ``_POLL_INTERVAL``, so a ``tput`` call
    on Windows does not wait a tenth of a second for an answer that is
    already there (PR85-R11-PIPE-ABANDON). The poll interval is made long
    here, so a pause of that length fails the test.

    The token is a known one. A random token that starts with the newline,
    once in 256 runs, holds the newline back as a possible start of the
    token until the token or the end of the pipe arrives, which this test
    never writes, so ``reader.data`` stopped at ``b'132'``.
    """
    import time

    stand_in_peek(monkeypatch)
    monkeypatch.setattr(terminal, '_POLL_INTERVAL', REAL_TIMEOUT)
    # Before the reader, which draws its token when it is made.
    monkeypatch.setattr(os, 'urandom', known_token)
    reader, writer = pipe_reader(64, True)
    assert not set(reader.token[:1]) & set(b'132\n')
    try:
        reader.start(lambda: None)
        time.sleep(0.2)
        written: float = time.monotonic()
        os.write(writer, b'132\n')
        deadline: float = written + REAL_TIMEOUT
        while len(reader.data) < 4 and time.monotonic() < deadline:
            time.sleep(0.001)

        assert bytes(reader.data) == b'132\n'
        assert time.monotonic() - written < 0.5
    finally:
        os.close(writer)
        reader.thread.join(REAL_TIMEOUT)
        reader.close()


def test_shared_reader_reads_the_end_of_a_pipe_it_cannot_peek(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read on where the peek fails, as once the writers are gone.

    ``PeekNamedPipe`` fails on a pipe whose writers are all gone, and the
    read that follows finds the end (PR85-R11-PIPE-ABANDON).
    """
    monkeypatch.setattr(selectors, 'DefaultSelector', _SocketsOnlySelector)

    def no_peek(descriptor: int) -> typing.Callable[[], int | None]:
        return lambda: None

    monkeypatch.setattr(terminal, '_pipe_peek', no_peek)
    reader, writer = pipe_reader(64, True)
    os.write(writer, b'132\n')
    os.close(writer)
    reader.start(lambda: None)
    reader.thread.join(REAL_TIMEOUT)
    assert reader.done
    assert not reader.failed
    assert not reader.cut_short
    assert bytes(reader.data) == b'132\n'
    reader.close()


def peek_named_pipe(
    available: int | None, handles: list[object]
) -> typing.Callable[..., int]:
    """Return a ``PeekNamedPipe`` that reports ``available`` bytes.

    It stores the count in the ``DWORD`` that the fifth argument points
    to, and fails when ``available`` is ``None``.
    """

    def peek(handle: typing.Any, *args: typing.Any) -> int:
        handles.append(handle.value)
        if available is None:
            return 0

        args[3]._obj.value = available
        return 1

    return peek


def wide_handle(descriptor: int) -> int:
    """Return a handle wider than a C ``int``, as Windows may hand out."""
    return descriptor + 2**40


@pytest.mark.parametrize('available', [0, 7, None])
def test_pipe_peek_asks_peek_named_pipe(
    monkeypatch: pytest.MonkeyPatch, available: int | None
) -> None:
    """Peek a pipe through ``kernel32`` with the handle of the descriptor.

    No Windows runs here, so ``msvcrt`` and ``ctypes.windll`` are stand-ins
    that check what ``_pipe_peek`` passes and answer as Windows would
    (PR85-R11-PIPE-ABANDON).
    """
    handles: list[object] = []
    kernel32: types.SimpleNamespace = types.SimpleNamespace(
        PeekNamedPipe=peek_named_pipe(available, handles)
    )
    monkeypatch.setitem(
        sys.modules,
        'msvcrt',
        types.SimpleNamespace(get_osfhandle=wide_handle),
    )
    monkeypatch.setattr(
        ctypes,
        'windll',
        types.SimpleNamespace(kernel32=kernel32),
        raising=False,
    )
    peek: typing.Any = vars(terminal)['_pipe_peek'](5)
    assert peek() == available
    assert handles == [5 + 2**40]


def test_pipe_peek_without_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """Return no peek where ``msvcrt`` cannot be imported."""
    monkeypatch.setitem(sys.modules, 'msvcrt', None)
    assert vars(terminal)['_pipe_peek'](5) is None


@pytest.mark.parametrize(**MODES)
def test_capture_with_copies_of_both_write_ends(
    monkeypatch: pytest.MonkeyPatch, shared: bool
) -> None:
    """Answer while a worker holds both write ends (PR85-R12-PIPE-FORK).

    A worker that the helper forks without ``exec`` keeps a copy of the
    write end of the output pipe and of the control pipe, so closing the
    write end of the parent never ended the control pipe, and the valid
    answer was lost to the timeout. The parent now writes a byte on the
    control pipe as well. Here the copies are made in the parent, which
    holds them just as such a worker would.
    """
    import time

    use_mode(monkeypatch, shared)
    timeout: float = 5.0
    monkeypatch.setattr(terminal, '_TPUT_TIMEOUT', timeout)
    pipes: list[tuple[int, int]] = []
    real_pipe: typing.Callable[[], tuple[int, int]] = os.pipe

    def pipe() -> tuple[int, int]:
        ends: tuple[int, int] = real_pipe()
        pipes.append(ends)
        return ends

    copies: list[int] = []
    real_popen: typing.Any = subprocess.Popen

    def popen(*args: typing.Any, **kwargs: typing.Any) -> typing.Any:
        copies.extend(os.dup(writer) for _, writer in pipes)
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(os, 'pipe', pipe)
    monkeypatch.setattr(subprocess, 'Popen', popen)
    started: float = time.monotonic()
    try:
        answer: bytes = capture(
            'import sys; sys.stdout.buffer.write(b"132\\n")'
        )
    finally:
        for copy in copies:
            os.close(copy)

    assert answer == b'132\n'
    assert time.monotonic() - started < timeout
    assert len(copies) == (1 if shared else 2)


def test_control_reader_stops_without_its_signal(
    control_pipes: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stop a control reader that no signal reaches (PR85-R12-PIPE-FORK).

    When the byte cannot be written and a copy of the write end keeps
    the control pipe open, which closing it here stands in for, the
    thread used to wait in the selector for as long as the copy lived.
    It now stops once the parent gives it up, and closes the read ends.
    """
    monkeypatch.setattr(terminal, '_TPUT_TIMEOUT', 0.05)
    reader, writer = pipe_reader(64, False)
    control_writer: int = reader.control[1]
    real_write: typing.Callable[[int, bytes], int] = os.write
    real_close: typing.Callable[[int], None] = os.close
    closed: list[int] = []

    def write(descriptor: int, data: bytes) -> int:
        if descriptor == control_writer:
            raise OSError(32, 'Broken pipe')
        return real_write(descriptor, data)

    def close(descriptor: int) -> None:
        closed.append(descriptor)
        if descriptor != control_writer:
            real_close(descriptor)

    monkeypatch.setattr(os, 'write', write)
    monkeypatch.setattr(os, 'close', close)
    reader.start(lambda: None)
    try:
        ended: bool = reader.finish(writer)
        assert not ended
        assert reader.abandoned
        reader.thread.join(REAL_TIMEOUT)
        assert not reader.thread.is_alive()
        assert reader.cut_short
        assert {reader.descriptor, reader.control[0]} <= set(closed)
    finally:
        real_close(control_writer)
        real_close(writer)


def test_converters_is_a_lazy_attribute() -> None:
    """Offer ``terminal.converters`` as 5.0.0 did, imported on first use."""
    from python_utils import converters

    assert terminal.converters is converters
    with pytest.raises(AttributeError, match='no_such_name'):
        terminal.no_such_name  # noqa: B018


def test_failed_blessings_search_is_remembered(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """Search for ``blessings`` again only once ``sys.path`` has changed."""
    monkeypatch.delitem(sys.modules, 'blessings')
    monkeypatch.setattr(terminal, '_blessings_missing', [None])
    # Without the directories that hold `blessings`, it is missing even where
    # it is installed.
    monkeypatch.setattr(
        sys,
        'path',
        [
            entry
            for entry in sys.path
            if not (pathlib.Path(entry or '.') / 'blessings').exists()
        ],
    )
    searches: list[str] = []
    real_import: typing.Any = builtins.__import__

    def counting_import(
        name: str, *args: typing.Any, **kwargs: typing.Any
    ) -> typing.Any:
        """Count the imports of ``blessings`` that reach the import system."""
        if name == 'blessings':
            searches.append(name)

        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, '__import__', counting_import)

    assert terminal.get_terminal_size() == (79, 24)
    assert len(searches) == 1
    assert terminal.get_terminal_size() == (79, 24)
    assert len(searches) == 1

    sys.path.append(str(tmp_path))
    assert terminal.get_terminal_size() == (79, 24)
    assert len(searches) == 2


def test_replaced_converters_attribute_is_used(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Read ``converters`` through the module, as 5.0.0 did."""
    calls: list[str | None] = []

    def to_int(value: str | None) -> int:
        """Record the value and give a size."""
        calls.append(value)
        return 50 if len(calls) == 1 else 20

    monkeypatch.setattr(
        terminal, 'converters', types.SimpleNamespace(to_int=to_int)
    )

    def no_size(*args: typing.Any) -> typing.NoReturn:
        """Fail as `shutil` does when it cannot ask."""
        raise OSError('no size')

    monkeypatch.setattr(shutil, 'get_terminal_size', no_size)
    monkeypatch.setenv('COLUMNS', '100')
    monkeypatch.setenv('LINES', '30')
    assert terminal.get_terminal_size() == (50, 20)
    assert calls == ['100', '30']


def test_import_hook_after_a_failed_blessings_search(
    fake: FakeTerminal, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Search again when ``builtins.__import__`` is replaced."""
    monkeypatch.delitem(sys.modules, 'blessings')
    monkeypatch.setattr(terminal, '_blessings_missing', [None])
    monkeypatch.setattr(
        sys,
        'path',
        [
            entry
            for entry in sys.path
            if not (pathlib.Path(entry or '.') / 'blessings').exists()
        ],
    )
    assert terminal.get_terminal_size() == (79, 24)

    real_import: typing.Any = builtins.__import__

    def hook(name: str, *args: typing.Any, **kwargs: typing.Any) -> typing.Any:
        """Supply a fake ``blessings``."""
        if name == 'blessings':
            return fake_blessings(120, 40)

        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, '__import__', hook)
    assert terminal.get_terminal_size() == (120, 40)
