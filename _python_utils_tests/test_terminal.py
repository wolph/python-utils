"""Tests for the terminal size detection in ``python_utils.terminal``.

No test looks at the terminal that runs the tests. The in-process tests
replace every source of a size with a stub, and the subprocess tests hand
their child a pseudo-terminal with a window size of its own.
"""

import collections.abc
import ctypes
import os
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
        tput_calls: The commands that were run through ``subprocess.Popen``.
    """

    def __init__(self) -> None:
        """Start without any terminal."""
        self.stdout: tuple[int, int] | None = None
        self.descriptors: dict[int, tuple[int, int]] = {}
        self.controlling: tuple[int, int] | None = None
        self.tput: tuple[bytes, bytes] | None = None
        self.tput_calls: list[list[str]] = []

    def get_terminal_size(self, fd: int = 1) -> os.terminal_size:
        """Stand in for ``os.get_terminal_size``."""
        if self.stdout is None:
            raise OSError(25, 'Inappropriate ioctl for device')

        return os.terminal_size(self.stdout)

    def ioctl(self, fd: int, request: int, arg: bytes) -> bytes:
        """Stand in for ``fcntl.ioctl`` with the ``TIOCGWINSZ`` request.

        The kernel answers with a ``winsize`` of four shorts. Python 3.14
        refuses a buffer that is too small for it, and so does this stub.
        """
        assert request == TIOCGWINSZ
        if fd not in self.descriptors:
            raise OSError(25, 'Inappropriate ioctl for device')

        if len(arg) < struct.calcsize('hhhh'):
            raise SystemError('buffer overflow')

        return struct.pack('hhhh', *self.descriptors[fd], 0, 0)

    def ctermid(self) -> str:
        """Stand in for ``os.ctermid``."""
        return '/dev/python-utils-fake-tty'

    def popen(self, command: list[str], **kwargs: object) -> 'FakeProcess':
        """Stand in for ``subprocess.Popen``, which only ``tput`` uses."""
        self.tput_calls.append(command)
        if self.tput is None:
            raise FileNotFoundError(2, 'No such file or directory', 'tput')

        return FakeProcess(self.tput[command == ['tput', 'lines']])


class FakeProcess:
    """The result of a ``tput`` call."""

    def __init__(self, output: bytes) -> None:
        """Store the output of the command."""
        self.output: bytes = output

    def communicate(self, input: object = None) -> tuple[bytes, bytes]:
        """Return the output and an empty standard error."""
        return self.output, b''


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeTerminal:
    """Replace every source of a terminal size with a ``FakeTerminal``.

    IPython, ``blessings`` and the Windows console are switched off, and
    ``COLUMNS`` and ``LINES`` are unset. A test switches on what it needs.
    """
    fake_terminal: FakeTerminal = FakeTerminal()
    real_open: collections.abc.Callable[..., int] = os.open
    real_close: collections.abc.Callable[[int], None] = os.close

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
            real_close(fd)

    fcntl: types.ModuleType = types.ModuleType('fcntl')
    fcntl.__dict__['ioctl'] = fake_terminal.ioctl
    termios: types.ModuleType = types.ModuleType('termios')
    termios.__dict__['TIOCGWINSZ'] = TIOCGWINSZ

    monkeypatch.delenv('COLUMNS', raising=False)
    monkeypatch.delenv('LINES', raising=False)
    monkeypatch.setitem(sys.modules, 'IPython', None)
    monkeypatch.setitem(sys.modules, 'blessings', None)
    monkeypatch.setitem(sys.modules, 'fcntl', fcntl)
    monkeypatch.setitem(sys.modules, 'termios', termios)
    monkeypatch.setattr(
        os, 'get_terminal_size', fake_terminal.get_terminal_size
    )
    monkeypatch.setattr(os, 'ctermid', fake_terminal.ctermid, raising=False)
    monkeypatch.setattr(os, 'open', fake_open)
    monkeypatch.setattr(os, 'close', fake_close)
    monkeypatch.setattr(subprocess, 'Popen', fake_terminal.popen)
    monkeypatch.delattr(ctypes, 'windll', raising=False)
    return fake_terminal


def test_terminal_on_stdout(fake: FakeTerminal) -> None:
    """Report the terminal on standard output, minus one column."""
    fake.stdout = (132, 50)
    assert terminal.get_terminal_size() == (131, 50)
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

    assert terminal.get_terminal_size() == (131, 50)
    assert fake.tput_calls == []


def test_controlling_terminal(fake: FakeTerminal) -> None:
    """Measure the controlling terminal when every stream is redirected."""
    fake.controlling = (50, 132)
    assert terminal.get_terminal_size() == (131, 50)
    assert fake.descriptors == {}


def test_no_terminal_gives_the_default(fake: FakeTerminal) -> None:
    """Keep the default size without a terminal, and leave ``tput`` alone.

    ``tput cols`` prints 80 without a terminal, from the terminfo entry,
    so asking it would turn the default width of 79 into 80.
    """
    fake.tput = (b'80\n', b'24\n')
    assert terminal.get_terminal_size() == (79, 24)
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
    fake.tput = (b'100\n', b'40\n')
    assert terminal.get_terminal_size() == (99, 40)
    assert fake.tput_calls == [['tput', 'cols'], ['tput', 'lines']]

    fake.tput = None
    assert terminal.get_terminal_size() == (79, 24)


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

    assert terminal.get_terminal_size() == expected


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

    assert terminal.get_terminal_size() == expected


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
    the terminal that runs the tests reaches it.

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
    assert size_in_child(sizes) == repr(expected)
