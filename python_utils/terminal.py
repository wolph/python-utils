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


def _measured(
    size: OptionalDimensions, requested: Dimensions
) -> OptionalDimensions:
    """Turn the size of a terminal into the size to report.

    ``COLUMNS`` and ``LINES`` win over the terminal, each on its own, as
    they do in ``shutil.get_terminal_size``. One column is taken off,
    because a progress bar that fills the last column makes some terminals
    wrap the line.

    Args:
        size: The ``(width, height)`` of the terminal, or ``None`` when it
            could not be measured.
        requested: The ``(width, height)`` from the environment, with 0 for
            a dimension that it does not give.

    Returns:
        The ``(width, height)`` to report, or ``None`` when ``size`` is
        not usable.
    """
    if size is None or not all(size):
        return None

    return (requested[0] or size[0]) - 1, requested[1] or size[1]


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
    they give.

    Returns:
        width, height: Two integers containing width and height
    """
    w: int | None
    h: int | None
    size: OptionalDimensions
    # What `COLUMNS` and `LINES` ask for, 0 where they say nothing.
    requested: Dimensions = (0, 0)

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
        w, h = shutil.get_terminal_size(fallback=(0, 0))
        if w and h:
            # The off by one is needed due to progressbars in some cases, for
            # safety we'll always subtract it.
            return w - 1, h

        # A dimension that is not 0 here comes from the environment.
        requested = (w, h)
    with contextlib.suppress(Exception):
        # Fall back to the COLUMNS/LINES environment variables when set.
        w = converters.to_int(os.environ.get('COLUMNS'))
        h = converters.to_int(os.environ.get('LINES'))
        if w and h:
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

    if not _has_ioctl():
        # needed for window's python in cygwin's xterm! Where the ioctl
        # exists it has answered above: no terminal is attached, and `tput`
        # would only print the size from the terminfo entry.
        with contextlib.suppress(Exception):
            size = _measured(_get_terminal_size_tput(), requested)
            if size is not None:
                return size

    return (requested[0] or _DEFAULT[0]) - 1, requested[1] or _DEFAULT[1]


def _get_terminal_size_windows() -> OptionalDimensions:  # pragma: no cover
    """Return the terminal size on Windows via the Win32 console API.

    Returns:
        The ``(width, height)`` in cells, or ``None`` if it cannot be read.
    """
    res = None
    try:
        import ctypes

        # stdin handle is -10
        # stdout handle is -11
        # stderr handle is -12

        h = ctypes.windll.kernel32.GetStdHandle(-12)  # type: ignore[attr-defined]
        csbi = ctypes.create_string_buffer(22)
        res = ctypes.windll.kernel32.GetConsoleScreenBufferInfo(h, csbi)  # type: ignore[attr-defined]
    except Exception:
        return None

    if res:
        import struct

        (_, _, _, _, _, left, top, right, bottom, _, _) = struct.unpack(
            'hhhhHhhhhhh', csbi.raw
        )
        w = right - left
        h = bottom - top
        return w, h
    else:
        return None


def _get_terminal_size_tput() -> OptionalDimensions:  # pragma: no cover
    """Return the terminal size by shelling out to ``tput``.

    This is mainly needed for Windows Python running under Cygwin's xterm.

    Returns:
        The ``(width, height)`` in cells, or ``None`` on any failure.
    """
    # get terminal width src: http://stackoverflow.com/questions/263890/
    try:
        import subprocess

        proc = subprocess.Popen(
            ['tput', 'cols'],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        output = proc.communicate(input=None)
        w = int(output[0])
        proc = subprocess.Popen(
            ['tput', 'lines'],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        output = proc.communicate(input=None)
        h = int(output[0])
    except Exception:
        return None
    else:
        return w, h


def _get_terminal_size_linux() -> OptionalDimensions:  # pragma: no cover
    """Return the terminal size on Unix-likes via ``ioctl`` or the environment.

    Tries ``TIOCGWINSZ`` on the standard file descriptors, then the controlling
    terminal, then the ``LINES``/``COLUMNS`` environment variables.

    Returns:
        The ``(width, height)`` in cells, or ``None`` if every method fails.
    """

    def ioctl_gwinsz(fd: int) -> tuple[str, str] | None:
        """Query ``fd`` for its window size via the ``TIOCGWINSZ`` ioctl.

        Returns:
            The ``(rows, cols)`` window size, or ``None`` if the ioctl fails.
        """
        try:
            import fcntl
            import struct
            import termios

            # The kernel writes a `winsize` of four shorts: rows, columns
            # and the size in pixels. A shorter buffer is an overflow, which
            # Python 3.14 reports as a SystemError.
            return typing.cast(
                _OptionalStrDimensions,
                struct.unpack(
                    'hhhh',
                    fcntl.ioctl(fd, termios.TIOCGWINSZ, bytes(8)),
                )[:2],
            )
        except Exception:
            return None

    size: _OptionalStrDimensions
    size = ioctl_gwinsz(0) or ioctl_gwinsz(1) or ioctl_gwinsz(2)

    if not size:
        with contextlib.suppress(Exception):
            fd = os.open(os.ctermid(), os.O_RDONLY)
            size = ioctl_gwinsz(fd)
            os.close(fd)
    if not size:
        try:
            size = os.environ['LINES'], os.environ['COLUMNS']
        except Exception:
            return None

    return int(size[1]), int(size[0])
