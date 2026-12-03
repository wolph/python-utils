"""Record the ints that a module of ``python_utils`` copies.

A copy through ``int.__add__(value, 0)`` allocates as much as ``value``
holds, and no interpreter hook shows it: ``tracemalloc`` does not exist on
PyPy. The tests replace the name ``int`` in the module under test with
``RecordingInt``, which answers ``issubclass`` as ``int`` does and records
the size of every copy (PR4-R9-ERROR-06).
"""

import types
import typing

import pytest


class _LikeInt(type):
    """A metaclass whose classes count as ``int`` for ``issubclass``."""

    def __subclasscheck__(cls, subclass: type) -> bool:
        """Return whether ``subclass`` derives from ``int``."""
        return issubclass(subclass, int)


class RecordingInt(metaclass=_LikeInt):
    """Stand in for ``int``, recording the bits of every copied value.

    Attributes:
        copies: The ``int.bit_length`` of each value that ``__add__`` got.
    """

    copies: typing.ClassVar[list[int]] = []

    # Functions of this module, not the builtins themselves, whose
    # docstrings PyPy would collect as doctests here.
    @staticmethod
    def bit_length(value: int) -> int:
        """Return the bits of ``value`` as ``int`` does."""
        return int.bit_length(value)


def _int_gt(value: int, other: int) -> bool:
    """Compare as ``int`` does."""
    return int.__gt__(value, other)


def _int_add(value: int, other: int) -> int:
    """Record the size of ``value`` and add as ``int`` does."""
    RecordingInt.copies.append(int.bit_length(value))
    return int.__add__(value, other)


def _int_repr(value: int) -> str:
    """Write ``value`` as ``int`` does."""
    return int.__repr__(value)


# `int.__gt__(value, other)` and its kin in the module under test read
# these attributes. They are set after the class, as a special method
# without `self` does not match the one that `object` or `int` defines.
type.__setattr__(RecordingInt, '__gt__', staticmethod(_int_gt))
type.__setattr__(RecordingInt, '__add__', staticmethod(_int_add))
type.__setattr__(RecordingInt, '__repr__', staticmethod(_int_repr))


def record_int_copies(
    monkeypatch: pytest.MonkeyPatch, module: types.ModuleType
) -> list[int]:
    """Make ``module`` use ``RecordingInt`` for ``int``.

    Args:
        monkeypatch: Undoes the change after the test.
        module: The module of ``python_utils`` under test.

    Returns:
        The list that the bits of every copy go to, empty at first.
    """
    copies: list[int] = []
    monkeypatch.setattr(RecordingInt, 'copies', copies)
    monkeypatch.setattr(module, 'int', RecordingInt, raising=False)
    return copies
