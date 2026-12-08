"""Tests for the container types in ``python_utils.containers``."""

import _pydecimal as pydecimal
import abc
import collections
import collections.abc
import contextlib
import copy
import dataclasses
import datetime
import decimal
import enum
import fractions
import functools
import gc
import importlib
import importlib.util
import inspect
import itertools
import operator
import pickle
import sys
import types
import typing
import unittest.mock
import weakref

import pytest

from _python_utils_tests import colliding, int_digits
from python_utils import containers

#: `list` itself, typed for the list bases of the tests that write through it.
LIST_BASE: type[list[typing.Any]] = list
DEQUE_BASE: type[collections.deque[typing.Any]] = collections.deque

#: A callable that copies a ``UniqueList``, such as ``copy.copy``.
Copier = collections.abc.Callable[
    [containers.UniqueList[int]], containers.UniqueList[int]
]

#: The protocols that can pickle a class with slots. The standard library
#: refuses such a class on protocol 0 and 1.
SLOTS_PROTOCOLS: range = range(2, pickle.HIGHEST_PROTOCOL + 1)

#: A casted dict class, to run a test against both of them.
CastedDictType = type[containers.CastedDictBase[typing.Any, typing.Any]]

#: ``CastedDict(int, int, {'1': '2'})`` and its lazy counterpart as pickled by
#: python-utils 4.0.1. That release could write protocol 2 and up but not read
#: them back.
LEGACY_DICT_PICKLES: tuple[tuple[CastedDictType, bytes], ...] = (
    (
        containers.CastedDict,
        (
            b'ccopy_reg\n_reconstructor\np0\n(cpython_utils.containers\nCastedDict'
            b'\np1\nc__builtin__\ndict\np2\n(dp3\nI1\nI2\nstp4\nRp5\n(dp6\n'
            b'V_value_cast\np7\nc__builtin__\nlong\np8\nsV_key_cast\np9\ng8\nsb.'
        ),
    ),
    (
        containers.CastedDict,
        (
            b'\x80\x02cpython_utils.containers\nCastedDict\nq\x00)\x81q\x01K\x01K'
            b'\x02s}q\x02(X\x0b\x00\x00\x00_value_castq\x03c__builtin__\nlong\nq'
            b'\x04X\t\x00\x00\x00_key_castq\x05h\x04ub.'
        ),
    ),
    (
        containers.CastedDict,
        (
            b'\x80\x04\x95f\x00\x00\x00\x00\x00\x00\x00\x8c\x17python_utils.'
            b'containers\x94\x8c\nCastedDict\x94\x93\x94)\x81\x94K\x01K\x02s}\x94'
            b'(\x8c\x0b_value_cast\x94\x8c\x08builtins\x94\x8c\x03int\x94\x93\x94'
            b'\x8c\t_key_cast\x94h\x08ub.'
        ),
    ),
    (
        containers.LazyCastedDict,
        (
            b'ccopy_reg\n_reconstructor\np0\n(cpython_utils.containers\n'
            b'LazyCastedDict\np1\nc__builtin__\ndict\np2\n(dp3\nI1\nV2\np4\nstp5'
            b'\nRp6\n(dp7\nV_value_cast\np8\nc__builtin__\nlong\np9\nsV_key_cast'
            b'\np10\ng9\nsb.'
        ),
    ),
    (
        containers.LazyCastedDict,
        (
            b'\x80\x04\x95j\x00\x00\x00\x00\x00\x00\x00\x8c\x17python_utils.'
            b'containers\x94\x8c\x0eLazyCastedDict\x94\x93\x94)\x81\x94K\x01K\x02s'
            b'}\x94(\x8c\x0b_value_cast\x94\x8c\x08builtins\x94\x8c\x03int\x94\x93'
            b'\x94\x8c\t_key_cast\x94h\x08ub.'
        ),
    ),
)


def raw_items(
    values: dict[typing.Any, typing.Any],
) -> dict[typing.Any, typing.Any]:
    """Return the items as they are stored, without any cast."""
    return dict[typing.Any, typing.Any].copy(values)


def double(value: int) -> int:
    """Double a value, as a cast that must not be applied twice."""
    return value * 2


class StrictUniqueList(containers.UniqueList[int]):
    """A list that sets its duplicate policy on the class."""

    on_duplicate: containers.OnDuplicate = 'raise'

    def __init__(self, *values: int) -> None:
        """Fill the list without calling ``UniqueList.__init__``."""
        super(containers.UniqueList, self).__init__()
        self._set = set()
        for value in values:
            self.append(value)


class SlottedUniqueList(containers.UniqueList[int]):
    """A list that keeps extra attributes in slots."""

    __slots__ = ('other', 'tag')

    other: str
    tag: str


class SlottedCastedDict(containers.CastedDict[int, int]):
    """A casted dict that keeps an extra attribute in a slot."""

    __slots__ = ('tag',)

    tag: str


class ReducedCastedDict(containers.CastedDict[int, int]):
    """A casted dict that brings its own pickle support."""

    def __reduce__(self) -> tuple[typing.Any, ...]:
        """Rebuild through the constructor."""
        return ReducedCastedDict, (int, int, raw_items(self))


class StampedCastedDict(containers.CastedDict[int, int]):
    """A casted dict that restores its own state, the textbook way."""

    restored: bool = False

    def __setstate__(self, state: typing.Any) -> None:
        """Restore the instance dictionary and leave a mark."""
        vars(self).update(state)
        self.restored = True


class AuditedCastedDict(containers.CastedDict[int, int]):
    """A casted dict that passes the default reduce value through."""

    def __reduce_ex__(self, protocol: typing.SupportsIndex) -> typing.Any:
        """Unpack the five default items and hand them on."""
        function: typing.Any
        arguments: typing.Any
        state: typing.Any
        list_items: typing.Any
        dict_items: typing.Any
        function, arguments, state, list_items, dict_items = (
            super().__reduce_ex__(protocol)
        )
        return function, arguments, state, list_items, dict_items


class BrokenHash:
    """A value that can no longer be hashed once it is broken."""

    def __init__(self) -> None:
        """Start out hashable."""
        self.broken: bool = False

    def __hash__(self) -> int:
        """Raise an error that is not a ``TypeError`` when broken."""
        if self.broken:
            raise ValueError('broken hash')

        return id(self)

    def __eq__(self, other: object) -> bool:
        """Compare by identity, as `object` does."""
        return True if other is self else NotImplemented


class Reconnecting:
    """A mixin that drops a live handle from the state and reopens it."""

    handle: str

    def __getstate__(self) -> dict[str, typing.Any]:
        """Leave the handle out of the state."""
        state: dict[str, typing.Any] = dict(vars(self))
        state.pop('handle', None)
        return state

    def __setstate__(self, state: dict[str, typing.Any]) -> None:
        """Restore the attributes and reopen the handle."""
        vars(self).update(state)
        self.handle = 'reopened'


class ReconnectingCastedDict(containers.CastedDict[int, int], Reconnecting):
    """A casted dict whose ``__setstate__`` comes from a mixin after it."""


class ReconnectingUniqueList(containers.UniqueList[int], Reconnecting):
    """A unique list whose ``__setstate__`` comes from a mixin after it."""


class VersionedCastedDict(containers.CastedDict[int, int]):
    """A casted dict that adds a version to the default reduce state."""

    version: int = 0

    def __reduce_ex__(self, protocol: typing.SupportsIndex) -> typing.Any:
        """Edit the default state, which is the instance dictionary."""
        function: typing.Any
        arguments: typing.Any
        state: typing.Any
        list_items: typing.Any
        dict_items: typing.Any
        function, arguments, state, list_items, dict_items = (
            super().__reduce_ex__(protocol)
        )
        state = {**state, 'version': 2}
        return function, arguments, state, list_items, dict_items


class ShiftingIndex:
    """An index that is valid the first time it is used and not after."""

    def __init__(self) -> None:
        """Start without any use."""
        self.uses: int = 0

    def __index__(self) -> int:
        """Return 0 once and an index out of range from then on."""
        self.uses += 1
        return 0 if self.uses == 1 else 99


class CountingCast:
    """A key cast that adds one and counts how often it is called."""

    def __init__(self) -> None:
        """Start without any calls."""
        self.calls: int = 0

    def __call__(self, key: int) -> int:
        """Return the key plus one."""
        self.calls += 1
        return key + 1


class BareCastedDict(containers.CastedDict[str, int]):
    """A casted dict without casts that never calls the base constructor."""

    def __init__(self) -> None:
        """Leave the casts at their class defaults."""


@dataclasses.dataclass(unsafe_hash=True)
class Point:
    """A hashable value whose hash changes when it is mutated."""

    x: int


#: ``UniqueList(1, 2, on_duplicate='raise')`` as pickled by python-utils 4.0.1,
#: which stored the membership set in the instance state.
LEGACY_PICKLES: tuple[bytes, ...] = (
    (
        b'ccopy_reg\n_reconstructor\np0\n(cpython_utils.containers\nUniqueList'
        b'\np1\nc__builtin__\nlist\np2\n(lp3\nI1\naI2\natp4\nRp5\n(dp6\n'
        b'Von_duplicate\np7\nVraise\np8\nsV_set\np9\nc__builtin__\nset\np10\n'
        b'((lp11\nI1\naI2\natp12\nRp13\nsb.'
    ),
    (
        b'\x80\x02cpython_utils.containers\nUniqueList\nq\x00)\x81q\x01(K\x01'
        b'K\x02e}q\x02(X\x0c\x00\x00\x00on_duplicateq\x03X\x05\x00\x00\x00'
        b'raiseq\x04X\x04\x00\x00\x00_setq\x05c__builtin__\nset\nq\x06]q\x07'
        b'(K\x01K\x02e\x85q\x08Rq\tub.'
    ),
    (
        b'\x80\x04\x95^\x00\x00\x00\x00\x00\x00\x00\x8c\x17python_utils.'
        b'containers\x94\x8c\nUniqueList\x94\x93\x94)\x81\x94(K\x01K\x02e}'
        b'\x94(\x8c\x0con_duplicate\x94\x8c\x05raise\x94\x8c\x04_set\x94\x8f'
        b'\x94(K\x01K\x02\x90ub.'
    ),
)


def test_unique_list_ignore() -> None:
    """Ignore duplicate appends and block duplicate slice sets."""
    a: containers.UniqueList[int] = containers.UniqueList()
    a.append(1)
    a.append(1)
    assert a == [1]

    a = containers.UniqueList(*range(20))
    with pytest.raises(RuntimeError):
        a[10:20:2] = [1, 2, 3, 4, 5]

    a[3] = 5


def test_unique_list_raise() -> None:
    """Raise on duplicates when ``on_duplicate='raise'``."""
    a: containers.UniqueList[int] = containers.UniqueList(
        *range(20), on_duplicate='raise'
    )
    with pytest.raises(ValueError):
        a[10:20:2] = [1, 2, 3, 4, 5]

    a[10:20:2] = [21, 22, 23, 24, 25]
    with pytest.raises(ValueError):
        a[3] = 5

    del a[10]
    del a[5:15]


def test_sliceable_deque() -> None:
    """Support indexing and extended slicing on the deque."""
    d: containers.SliceableDeque[int] = containers.SliceableDeque(range(10))
    assert d[0] == 0
    assert d[-1] == 9
    assert d[1:3] == [1, 2]
    assert d[1:3:2] == [1]
    assert d[1:3:-1] == []
    assert d[3:1] == []
    assert d[3:1:-1] == [3, 2]
    assert d[3:1:-2] == [3]
    with pytest.raises(ValueError):
        assert d[1:3:0]
    assert d[1:3:1] == [1, 2]
    assert d[1:3:2] == [1]
    assert d[1:3:-1] == []


def test_sliceable_deque_pop() -> None:
    """Pop by index and raise ``IndexError`` when out of range."""
    d: containers.SliceableDeque[int] = containers.SliceableDeque(range(10))

    popped: object = d.pop()
    assert popped == 9 == 9
    popped = d.pop(0)
    assert popped == 0

    with pytest.raises(IndexError):
        d.pop(100)

    with pytest.raises(IndexError):
        d.pop(2)

    with pytest.raises(IndexError):
        d.pop(-2)


def test_sliceable_deque_eq() -> None:
    """Compare equal to list, tuple, set, and another deque."""
    d: containers.SliceableDeque[int] = containers.SliceableDeque([1, 2, 3])
    assert d == [1, 2, 3]
    assert d == (1, 2, 3)
    assert d == {1, 2, 3}
    same: containers.SliceableDeque[int] = d
    assert d == same
    assert d == containers.SliceableDeque([1, 2, 3])


@pytest.mark.parametrize('on_duplicate', ['ignore', 'raise'])
@pytest.mark.parametrize('index', [0, -2])
def test_unique_list_replace_membership(
    on_duplicate: containers.OnDuplicate, index: int
) -> None:
    """Release the old value after replacing an indexed item."""
    values = containers.UniqueList(1, 2, on_duplicate=on_duplicate)
    values[index] = 3

    assert values == [3, 2]
    assert 1 not in values
    assert 3 in values
    values.append(1)
    assert values == [3, 2, 1]


@pytest.mark.parametrize('on_duplicate', ['ignore', 'raise'])
@pytest.mark.parametrize('index', [2, -3])
def test_unique_list_failed_replace_preserves_membership(
    on_duplicate: containers.OnDuplicate, index: int
) -> None:
    """Do not reserve a value when indexed assignment fails."""
    values = containers.UniqueList(1, 2, on_duplicate=on_duplicate)
    with pytest.raises(IndexError):
        values[index] = 3

    assert values == [1, 2]
    assert 3 not in values
    values.append(3)
    assert values == [1, 2, 3]


@pytest.mark.parametrize('on_duplicate', ['ignore', 'raise'])
def test_unique_list_replace_same_value(
    on_duplicate: containers.OnDuplicate,
) -> None:
    """Replacing an item with itself keeps membership intact."""
    values = containers.UniqueList(1, 2, on_duplicate=on_duplicate)
    values[0] = 1
    assert values == [1, 2]
    assert 1 in values
    assert 2 in values


def test_unique_list_slice_replace_membership() -> None:
    """Release the old values after replacing a slice."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    values[0:2] = [8, 9]

    assert values == [8, 9, 3]
    assert 1 not in values
    assert 8 in values
    values.append(1)
    assert values == [8, 9, 3, 1]


def test_unique_list_failed_slice_preserves_membership() -> None:
    """Do not reserve values when slice assignment fails."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, 4, on_duplicate='raise'
    )
    with pytest.raises(ValueError, match='extended slice'):
        values[0:4:2] = [8, 9, 10]

    assert values == [1, 2, 3, 4]
    assert 8 not in values
    values.append(8)
    assert values == [1, 2, 3, 4, 8]


def test_unique_list_slice_from_iterator() -> None:
    """Assign a one-shot iterable to a slice without losing its values."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    values[0:2] = iter([8, 9])

    assert values == [8, 9, 3]
    assert 8 in values
    assert 1 not in values


def test_unique_list_slice_reuses_replaced_values() -> None:
    """Allow new slice values that only duplicate the values they replace."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    values[0:2] = (1, 2)
    assert values == [1, 2, 3]

    values[0:2] = [2, 1]
    assert values == [2, 1, 3]

    values[0:2] = [1, 9]
    assert values == [1, 9, 3]
    assert 2 not in values


def test_unique_list_slice_rejects_duplicates() -> None:
    """Reject slice values that repeat themselves or a kept item."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    with pytest.raises(ValueError, match='Duplicate values'):
        values[0:2] = [9, 9]
    with pytest.raises(ValueError, match='Duplicate values'):
        values[0:2] = [3, 9]

    assert values == [1, 2, 3]
    assert 9 not in values


def test_unique_list_extend_ignore() -> None:
    """Skip duplicates while extending and track the new members."""
    values: containers.UniqueList[int] = containers.UniqueList(1, 2)
    values.extend(iter([2, 3, 3, 4]))

    assert values == [1, 2, 3, 4]
    assert 3 in values
    values[2] = 5
    assert values == [1, 2, 5, 4]
    assert 3 not in values


@pytest.mark.parametrize('extra', [[3, 1], [3, 3]])
def test_unique_list_extend_raise(extra: list[int]) -> None:
    """Raise on a duplicate before extending with any of the values."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, on_duplicate='raise'
    )
    with pytest.raises(ValueError, match='Duplicate value'):
        values.extend(extra)

    assert values == [1, 2]
    assert 3 not in values
    values.extend([3, 4])
    assert values == [1, 2, 3, 4]


def test_unique_list_iadd() -> None:
    """Keep ``+=`` unique and return the same list."""
    values: containers.UniqueList[int] = containers.UniqueList(1, 2)
    original: containers.UniqueList[int] = values
    values += [2, 3]

    assert values is original
    assert values == [1, 2, 3]
    assert 3 in values


@pytest.mark.parametrize('on_duplicate', ['ignore', 'raise'])
def test_unique_list_imul_clear(on_duplicate: containers.OnDuplicate) -> None:
    """Empty the list and its membership when multiplying by zero."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, on_duplicate=on_duplicate
    )
    values *= 1
    assert values == [1, 2]

    values *= 0
    assert values == []
    assert 1 not in values
    values *= 2
    assert values == []
    values.append(1)
    assert values == [1]


def test_unique_list_imul_repeat() -> None:
    """Never repeat the items when multiplying in place."""
    values: containers.UniqueList[int] = containers.UniqueList(1, 2)
    values *= 3
    assert values == [1, 2]

    strict: containers.UniqueList[int] = containers.UniqueList(
        1, 2, on_duplicate='raise'
    )
    with pytest.raises(ValueError, match='Duplicate values'):
        strict *= 2
    assert strict == [1, 2]


def test_unique_list_pop() -> None:
    """Release a popped value so that it can be added again."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    last: int = values.pop()
    first: int = values.pop(0)
    assert (last, first) == (3, 1)
    assert values == [2]
    assert 1 not in values
    assert 3 not in values
    values.append(3)
    assert values == [2, 3]

    with pytest.raises(IndexError):
        values.pop(5)
    assert values == [2, 3]
    assert 2 in values


def test_unique_list_remove() -> None:
    """Release a removed value so that it can be added again."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    values.remove(2)
    assert values == [1, 3]
    assert 2 not in values
    values.append(2)
    assert values == [1, 3, 2]

    with pytest.raises(ValueError):
        values.remove(9)
    assert values == [1, 3, 2]


def test_unique_list_clear() -> None:
    """Release every value when the list is cleared."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, on_duplicate='raise'
    )
    values.clear()
    assert values == []
    assert 1 not in values
    values.extend([2, 1])
    assert values == [2, 1]


@pytest.mark.parametrize('on_duplicate', ['ignore', 'raise'])
@pytest.mark.parametrize('protocol', range(pickle.HIGHEST_PROTOCOL + 1))
def test_unique_list_pickle(
    on_duplicate: containers.OnDuplicate, protocol: int
) -> None:
    """Round-trip through pickle with working membership."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, on_duplicate=on_duplicate
    )
    restored: containers.UniqueList[int] = pickle.loads(
        pickle.dumps(values, protocol=protocol)
    )

    assert type(restored) is containers.UniqueList
    assert restored == [1, 2]
    assert restored.on_duplicate == on_duplicate
    assert 1 in restored
    restored.append(3)
    assert restored == [1, 2, 3]
    assert 3 not in values


@pytest.mark.parametrize(
    'data', LEGACY_PICKLES, ids=['protocol-0', 'protocol-2', 'protocol-4']
)
def test_unique_list_legacy_pickle(data: bytes) -> None:
    """Load a pickle written by python-utils 4.0.1."""
    restored: containers.UniqueList[int] = pickle.loads(data)

    assert type(restored) is containers.UniqueList
    assert restored == [1, 2]
    assert restored.on_duplicate == 'raise'
    with pytest.raises(ValueError):
        restored.append(1)
    restored.append(3)
    assert restored == [1, 2, 3]


@pytest.mark.parametrize('on_duplicate', ['ignore', 'raise'])
@pytest.mark.parametrize('copier', [copy.copy, copy.deepcopy])
def test_unique_list_copy(
    on_duplicate: containers.OnDuplicate,
    copier: Copier,
) -> None:
    """Copy the items and give the copy its own membership."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, on_duplicate=on_duplicate
    )
    copied: containers.UniqueList[int] = copier(values)

    assert type(copied) is containers.UniqueList
    assert copied == [1, 2]
    assert copied.on_duplicate == on_duplicate
    copied.append(3)
    assert copied == [1, 2, 3]
    assert values == [1, 2]
    assert 3 not in values


def test_unique_list_class_level_on_duplicate() -> None:
    """Honour a duplicate policy that a subclass sets on the class."""
    values: StrictUniqueList = StrictUniqueList(1, 2)

    assert values.on_duplicate == 'raise'
    with pytest.raises(ValueError, match='Duplicate value'):
        values.append(1)
    assert values == [1, 2]


@pytest.mark.parametrize('protocol', SLOTS_PROTOCOLS)
def test_unique_list_slots_pickle(protocol: int) -> None:
    """Keep the slots of a subclass through pickle."""
    values: SlottedUniqueList = SlottedUniqueList(1, 2, on_duplicate='raise')
    values.tag = 'spam'
    values.other = 'eggs'
    restored: SlottedUniqueList = pickle.loads(
        pickle.dumps(values, protocol=protocol)
    )

    assert restored == [1, 2]
    assert restored.on_duplicate == 'raise'
    assert (restored.tag, restored.other) == ('spam', 'eggs')
    assert set(vars(restored)) == {'on_duplicate', '_set'}
    restored.append(3)
    assert 3 in restored


@pytest.mark.parametrize('copier', [copy.copy, copy.deepcopy])
def test_unique_list_slots_copy(
    copier: collections.abc.Callable[[SlottedUniqueList], SlottedUniqueList],
) -> None:
    """Keep the slots of a subclass through a copy."""
    values: SlottedUniqueList = SlottedUniqueList(1, 2, on_duplicate='raise')
    values.tag = 'spam'
    values.other = 'eggs'
    copied: SlottedUniqueList = copier(values)

    assert copied == [1, 2]
    assert copied.on_duplicate == 'raise'
    assert (copied.tag, copied.other) == ('spam', 'eggs')
    copied.append(3)
    assert 3 not in values


def test_unique_list_pop_after_hash_change() -> None:
    """Return a popped item even when its hash changed in the list."""
    point: Point = Point(1)
    other: Point = Point(5)
    values: containers.UniqueList[Point] = containers.UniqueList(other, point)
    point.x = 2
    popped: Point = values.pop()

    assert popped is point
    assert values == [other]
    assert point not in values
    assert other in values
    values.append(point)
    assert values == [other, point]


def test_unique_list_replace_after_hash_change() -> None:
    """Replace an item by index even when its hash changed in the list."""
    point: Point = Point(1)
    other: Point = Point(5)
    values: containers.UniqueList[Point] = containers.UniqueList(point)
    point.x = 2
    values[0] = other

    assert values == [other]
    assert point not in values
    assert other in values


def test_unique_list_self_assignment_after_hash_change() -> None:
    """Keep one member for an item assigned to itself after a hash change."""
    # The item enters the membership under its new hash. Taking it out
    # under that hash would take that entry out as well, so the membership
    # is built from the items instead. 4.2.2 kept the entry of the old
    # hash next to the new one.
    point: Point = Point(1)
    other: Point = Point(5)
    values: containers.UniqueList[Point] = containers.UniqueList(point, other)
    point.x = 2
    values[0] = point

    assert values == [point, other]
    assert point in values
    assert member_ids(values) == sorted(map(id, (point, other)))


def test_unique_list_remove_equal_unhashable() -> None:
    """Release the stored item when an equal, unhashable value removes it."""
    values: containers.UniqueList[int] = containers.UniqueList(1, 2, 3)
    values.remove(unittest.mock.ANY)

    assert values == [2, 3]
    assert 1 not in values
    values.append(1)
    assert values == [2, 3, 1]


def test_unique_list_failed_insert_preserves_membership() -> None:
    """Do not reserve a value when the insert itself fails."""
    values: containers.UniqueList[int] = containers.UniqueList(1, 2)
    bad_index: typing.Any = 'spam'
    with pytest.raises(TypeError):
        values.insert(bad_index, 3)

    assert values == [1, 2]
    assert 3 not in values
    values.append(3)
    assert values == [1, 2, 3]


def test_unique_list_contains_unhashable() -> None:
    """Answer a membership test for an unhashable value like a list does."""
    values: containers.UniqueList[int] = containers.UniqueList(1, 2)
    unhashable: typing.Any = [1]

    assert unhashable not in values
    assert unittest.mock.ANY in values


@pytest.mark.parametrize(
    'dict_type', [containers.CastedDict, containers.LazyCastedDict]
)
@pytest.mark.parametrize('protocol', range(pickle.HIGHEST_PROTOCOL + 1))
def test_casted_dict_pickle(dict_type: CastedDictType, protocol: int) -> None:
    """Round-trip a casted dict through pickle without casting again."""
    values: containers.CastedDictBase[int, int] = dict_type(int, double)
    values['1'] = 2
    restored: containers.CastedDictBase[int, int] = pickle.loads(
        pickle.dumps(values, protocol=protocol)
    )

    assert type(restored) is dict_type
    assert raw_items(restored) == raw_items(values)
    assert restored[1] == values[1]
    restored['3'] = 4
    assert restored[3] == 8


@pytest.mark.parametrize(
    'dict_type,data',
    LEGACY_DICT_PICKLES,
    ids=['strict-0', 'strict-2', 'strict-4', 'lazy-0', 'lazy-4'],
)
def test_casted_dict_legacy_pickle(
    dict_type: CastedDictType, data: bytes
) -> None:
    """Load a pickle written by python-utils 4.0.1."""
    restored: containers.CastedDictBase[int, int] = pickle.loads(data)

    assert type(restored) is dict_type
    assert restored[1] == 2
    restored['3'] = '4'
    assert restored[3] == 4


@pytest.mark.parametrize(
    'dict_type', [containers.CastedDict, containers.LazyCastedDict]
)
@pytest.mark.parametrize('copier', [copy.copy, copy.deepcopy])
def test_casted_dict_copy(
    dict_type: CastedDictType,
    copier: collections.abc.Callable[
        [containers.CastedDictBase[int, int]],
        containers.CastedDictBase[int, int],
    ],
) -> None:
    """Copy the stored items as they are, without casting them again."""
    values: containers.CastedDictBase[int, int] = dict_type(int, double)
    values['1'] = 2
    copied: containers.CastedDictBase[int, int] = copier(values)

    assert type(copied) is dict_type
    assert raw_items(copied) == raw_items(values)
    assert copied[1] == values[1]
    copied['3'] = 4
    assert copied[3] == 8
    assert 3 not in values


def test_casted_dict_deepcopy_cycle() -> None:
    """Deep-copy a casted dict that contains itself."""
    values: containers.CastedDict[str, typing.Any] = containers.CastedDict(
        str, None
    )
    values['self'] = values
    copied: containers.CastedDict[str, typing.Any] = copy.deepcopy(values)

    assert copied['self'] is copied
    assert copied is not values


@pytest.mark.parametrize('protocol', SLOTS_PROTOCOLS)
def test_casted_dict_slots_pickle(protocol: int) -> None:
    """Keep the slots of a subclass through pickle."""
    values: SlottedCastedDict = SlottedCastedDict(int, int)
    values['1'] = '2'
    values.tag = 'spam'
    restored: SlottedCastedDict = pickle.loads(
        pickle.dumps(values, protocol=protocol)
    )

    assert restored == {1: 2}
    assert restored.tag == 'spam'
    restored['3'] = '4'
    assert restored[3] == 4


def test_casted_dict_default_slots_state() -> None:
    """Accept the default state of a class with slots, as 4.0.1 wrote it."""
    values: SlottedCastedDict = SlottedCastedDict.__new__(SlottedCastedDict)
    values.__setstate__(
        ({'_key_cast': int, '_value_cast': int}, {'tag': 'spam'})
    )
    values['1'] = '2'

    assert values == {1: 2}
    assert values.tag == 'spam'


def test_casted_dict_slots_copy() -> None:
    """Keep the slots of a subclass through a copy."""
    values: SlottedCastedDict = SlottedCastedDict(int, int)
    values['1'] = '2'
    values.tag = 'spam'
    copied: SlottedCastedDict = copy.copy(values)

    assert copied == {1: 2}
    assert copied.tag == 'spam'


def test_casted_dict_custom_reduce() -> None:
    """Leave a subclass with its own ``__reduce__`` alone."""
    values: ReducedCastedDict = ReducedCastedDict(int, int)
    values['1'] = '2'
    restored: ReducedCastedDict = pickle.loads(pickle.dumps(values))
    copied: ReducedCastedDict = copy.copy(values)

    assert type(restored) is ReducedCastedDict
    assert restored == copied == {1: 2}


@pytest.mark.parametrize('copier', [copy.copy, copy.deepcopy])
def test_casted_dict_copy_without_attributes(
    copier: collections.abc.Callable[[BareCastedDict], BareCastedDict],
) -> None:
    """Copy a dict whose instance holds no attributes at all."""
    values: BareCastedDict = BareCastedDict()
    values['spam'] = 1
    copied: BareCastedDict = copier(values)

    assert type(copied) is BareCastedDict
    assert copied == {'spam': 1}
    assert vars(copied) == {}


def test_casted_dict_setdefault() -> None:
    """Cast the key and the value that ``setdefault`` stores."""
    values: containers.CastedDict[int, int] = containers.CastedDict(int, int)
    first: int = values.setdefault('1', '2')
    second: int = values.setdefault('1', '9')
    third: int = values.setdefault(1, '9')

    assert (first, second, third) == (2, 2, 2)
    assert raw_items(values) == {1: 2}


def test_casted_dict_setdefault_without_casts() -> None:
    """Behave like ``dict.setdefault`` when there are no casts."""
    values: containers.CastedDict[str, typing.Any] = containers.CastedDict()
    missing: typing.Any = values.setdefault('spam')
    present: typing.Any = values.setdefault('spam', 'eggs')

    assert missing is None
    assert present is None
    assert values == {'spam': None}


def test_lazy_casted_dict_setdefault() -> None:
    """Cast the key that ``setdefault`` stores and keep the value raw."""
    values: containers.LazyCastedDict[int, int] = containers.LazyCastedDict(
        int, int
    )
    values.setdefault('1', '2')
    values.setdefault(1, '9')

    assert raw_items(values) == {1: '2'}
    assert values[1] == 2


@pytest.mark.parametrize(
    'dict_type', [containers.CastedDict, containers.LazyCastedDict]
)
def test_casted_dict_ior(dict_type: CastedDictType) -> None:
    """Cast what ``|=`` merges in and keep the same dict."""
    values: containers.CastedDictBase[int, int] = dict_type(int, int)
    original: containers.CastedDictBase[int, int] = values
    values |= {'1': '2'}
    values |= [('3', '4')]

    assert values is original
    assert list(values) == [1, 3]
    assert (values[1], values[3]) == (2, 4)


def test_casted_dict_update_keyword_precedence() -> None:
    """Let keyword arguments win over the mapping, like ``dict`` does."""
    plain: dict[str, int] = {'a': 0, 'b': 0}
    plain.update({'a': 1, 'c': 3}, a=2, b=1)
    values: containers.CastedDict[str, int] = containers.CastedDict(
        None, None, {'a': 0, 'b': 0}
    )
    values.update({'a': 1, 'c': 3}, a=2, b=1)
    constructed: containers.CastedDict[str, int] = containers.CastedDict(
        None, None, {'a': 1}, a=2
    )

    assert values == plain
    assert list(values) == list(plain)
    assert constructed == {'a': 2}


def test_casted_dict_update_single_positional() -> None:
    """Reject a second positional argument like ``dict.update`` does."""
    values: containers.CastedDict[int, int] = containers.CastedDict(int, int)
    first: typing.Any = {'1': '2'}
    second: typing.Any = {'3': '4'}

    # The message is the interpreter's own and differs on PyPy.
    with pytest.raises(TypeError, match='update'):
        values.update(first, second)
    assert values == {}


def test_sliceable_deque_ne() -> None:
    """Keep ``!=`` the opposite of ``==`` for every supported type."""
    values: containers.SliceableDeque[int] = containers.SliceableDeque(
        [1, 2, 3]
    )
    equal: list[typing.Any] = [
        [1, 2, 3],
        (1, 2, 3),
        {1, 2, 3},
        collections.deque([1, 2, 3]),
        containers.SliceableDeque([1, 2, 3]),
    ]
    different: list[typing.Any] = [[1, 2], (3, 2, 1), {1, 2}, 'spam', None]

    for other in equal:
        assert (values == other) is True
        assert (values != other) is False
    for other in different:
        assert (values != other) is True
        assert (values == other) is False


def test_sliceable_deque_eq_set_unhashable() -> None:
    """Compare unequal to a set when an item cannot be hashed."""
    values: containers.SliceableDeque[list[int]] = containers.SliceableDeque(
        [[1], [2]]
    )
    other: typing.Any = {1, 2}

    assert (values == other) is False
    assert (values != other) is True


@pytest.mark.parametrize('copier', [copy.copy, copy.deepcopy])
def test_casted_dict_subclass_setstate_copy(
    copier: collections.abc.Callable[[StampedCastedDict], StampedCastedDict],
) -> None:
    """Hand a subclass with its own ``__setstate__`` the default state."""
    values: StampedCastedDict = StampedCastedDict(int, int)
    values['1'] = '2'
    copied: StampedCastedDict = copier(values)

    assert copied == {1: 2}
    assert copied.restored
    copied['3'] = '4'
    assert copied[3] == 4


@pytest.mark.parametrize('protocol', range(pickle.HIGHEST_PROTOCOL + 1))
def test_casted_dict_subclass_setstate_pickle(protocol: int) -> None:
    """Pickle a subclass with its own ``__setstate__`` on every protocol."""
    values: StampedCastedDict = StampedCastedDict(int, int)
    values['1'] = '2'
    restored: StampedCastedDict = pickle.loads(
        pickle.dumps(values, protocol=protocol)
    )

    assert restored == {1: 2}
    assert restored.restored


def test_casted_dict_reduce_shape() -> None:
    """Keep the five items of the default reduce value."""
    values: AuditedCastedDict = AuditedCastedDict(int, int)
    values['1'] = '2'
    plain: containers.CastedDict[int, int] = containers.CastedDict(int, int)
    plain['1'] = '2'

    assert len(plain.__reduce_ex__(pickle.HIGHEST_PROTOCOL)) == 5
    assert copy.copy(values) == {1: 2}
    assert pickle.loads(pickle.dumps(values)) == {1: 2}


@pytest.mark.parametrize(
    'dict_type', [containers.CastedDict, containers.LazyCastedDict]
)
@pytest.mark.parametrize('protocol', range(2, pickle.HIGHEST_PROTOCOL + 1))
def test_casted_dict_empty_pickle_is_default(
    dict_type: CastedDictType, protocol: int
) -> None:
    """Pickle an empty dict in the form that python-utils 4.0.1 can load."""
    values: containers.CastedDictBase[int, int] = dict_type(int, int)
    state: typing.Any = values.__reduce_ex__(protocol)[2]

    assert state == {'_key_cast': int, '_value_cast': int}
    assert pickle.loads(pickle.dumps(values, protocol=protocol)) == {}


def test_unique_list_pop_with_broken_hash() -> None:
    """Return a popped item when no item in the list can be hashed."""
    first: BrokenHash = BrokenHash()
    second: BrokenHash = BrokenHash()
    values: containers.UniqueList[BrokenHash] = containers.UniqueList(
        first, second
    )
    first.broken = True
    second.broken = True
    popped: BrokenHash = values.pop()
    values.remove(first)

    assert popped is second
    assert values == []


def test_unique_list_remove_missing() -> None:
    """Raise the error of ``list.remove`` for a missing value."""
    values: containers.UniqueList[int] = containers.UniqueList(1, 2)
    plain: list[int] = [1, 2]
    with pytest.raises(ValueError) as expected:
        plain.remove(9)
    with pytest.raises(ValueError) as raised:
        values.remove(9)

    # The message of CPython on every interpreter: PyPy writes the value
    # with its `repr` in the message, which `remove` never calls
    # (CONT-R20-REMOVE-MISS).
    assert str(raised.value) == 'list.remove(x): x not in list'
    assert str(expected.value).startswith('list.remove(')
    assert values == [1, 2]


@pytest.mark.parametrize(
    'dict_type', [containers.CastedDict, containers.LazyCastedDict]
)
def test_casted_dict_key_cast_once(dict_type: CastedDictType) -> None:
    """Cast a key exactly once when it is stored."""
    key_cast: CountingCast = CountingCast()
    values: containers.CastedDictBase[int, str] = dict_type(key_cast, None)
    values[1] = 'spam'

    assert raw_items(values) == {2: 'spam'}
    assert key_cast.calls == 1


@pytest.mark.parametrize(
    'dict_type', [containers.CastedDict, containers.LazyCastedDict]
)
def test_casted_dict_setdefault_key_cast_once(
    dict_type: CastedDictType,
) -> None:
    """Cast the key of ``setdefault`` exactly once, found or not."""
    key_cast: CountingCast = CountingCast()
    values: containers.CastedDictBase[int, str] = dict_type(key_cast, None)
    stored: str = values.setdefault(1, 'spam')
    found: str = values.setdefault(1, 'eggs')

    assert (stored, found) == ('spam', 'spam')
    assert raw_items(values) == {2: 'spam'}
    assert key_cast.calls == 2


@pytest.mark.parametrize('value_cast', [int, str])
def test_casted_dict_setdefault_none(
    value_cast: collections.abc.Callable[[typing.Any], typing.Any],
) -> None:
    """Store a missing default as ``None`` without casting it."""
    values: containers.CastedDict[int, typing.Any] = containers.CastedDict(
        int, value_cast
    )
    implicit: typing.Any = values.setdefault('1')
    explicit: typing.Any = values.setdefault('2', None)

    assert implicit is None
    assert explicit is None
    assert raw_items(values) == {1: None, 2: None}


@pytest.mark.parametrize('protocol', [0, pickle.HIGHEST_PROTOCOL])
def test_casted_dict_mixin_setstate(protocol: int) -> None:
    """Run a ``__setstate__`` from a mixin that comes after the dict."""
    values: ReconnectingCastedDict = ReconnectingCastedDict(int, int)
    values['1'] = '2'
    values.handle = 'open'
    restored: ReconnectingCastedDict = pickle.loads(
        pickle.dumps(values, protocol=protocol)
    )
    copied: ReconnectingCastedDict = copy.copy(values)

    assert restored == copied == {1: 2}
    assert (restored.handle, copied.handle) == ('reopened', 'reopened')
    copied['3'] = '4'
    assert copied[3] == 4


@pytest.mark.parametrize('protocol', [0, pickle.HIGHEST_PROTOCOL])
def test_unique_list_mixin_setstate(protocol: int) -> None:
    """Run a ``__setstate__`` from a mixin that comes after the list."""
    values: ReconnectingUniqueList = ReconnectingUniqueList(1, 2)
    values.handle = 'open'
    restored: ReconnectingUniqueList = pickle.loads(
        pickle.dumps(values, protocol=protocol)
    )
    copied: ReconnectingUniqueList = copy.copy(values)

    assert restored == copied == [1, 2]
    assert (restored.handle, copied.handle) == ('reopened', 'reopened')
    copied.append(1)
    copied.append(3)
    assert copied == [1, 2, 3]


@pytest.mark.parametrize('copier', [copy.copy, copy.deepcopy])
def test_casted_dict_subclass_reduce_ex_state(
    copier: collections.abc.Callable[
        [VersionedCastedDict], VersionedCastedDict
    ],
) -> None:
    """Give a subclass ``__reduce_ex__`` the default state to work on."""
    values: VersionedCastedDict = VersionedCastedDict(int, int)
    values['1'] = '2'
    copied: VersionedCastedDict = copier(values)
    restored: VersionedCastedDict = pickle.loads(pickle.dumps(values))

    assert copied == restored == {1: 2}
    assert (copied.version, restored.version) == (2, 2)


def test_unique_list_delete_after_hash_change() -> None:
    """Delete an item or a slice even when a hash changed in the list."""
    first: Point = Point(1)
    second: Point = Point(2)
    third: Point = Point(3)
    values: containers.UniqueList[Point] = containers.UniqueList(
        first, second, third
    )
    second.x = 99
    del values[1]

    assert values == [first, third]
    assert second not in values

    third.x = 98
    del values[0:2]

    assert values == []
    values.append(first)
    assert values == [first]


class FirstItemUniqueList(containers.UniqueList[int]):
    """A list that answers a lookup of any position with its first item."""

    def __getitem__(self, index: typing.Any) -> typing.Any:
        """Return the first item, whatever the index is."""
        return super().__getitem__(0)


def test_unique_list_failed_assignment_takes_membership_back() -> None:
    """Undo the membership when the list refuses an index assignment."""
    # The lookup of the item to replace succeeds and the assignment to a
    # position that does not exist fails. Up to 4.2.2 an index that gave
    # another position the second time it was read did that as well. An
    # index is read once now.
    values: containers.UniqueList[int] = FirstItemUniqueList(1, 2)
    with pytest.raises(IndexError):
        values[99] = 3
    with pytest.raises(IndexError):
        values[99] = 1

    assert values == [1, 2]
    assert 3 not in values
    assert 1 in values
    values.append(3)
    assert values == [1, 2, 3]


@pytest.mark.parametrize('mode', ['ignore', 'raise'])
def test_unique_list_index_assignment_replaces_the_stored_item(
    mode: containers.OnDuplicate,
) -> None:
    """Release the item that the list stores, not what `__getitem__` shows."""
    # Up to 4.2.2 the item to replace was read through the `__getitem__` of
    # the subclass, so 1 left the membership while 2 stayed in the list.
    values: containers.UniqueList[int] = FirstItemUniqueList(
        1, 2, on_duplicate=mode
    )
    values[1] = 3

    assert values == [1, 3]
    assert 1 in values
    assert 2 not in values
    assert 3 in values
    values.append(2)
    assert values == [1, 3, 2]
    if mode == 'raise':
        with pytest.raises(ValueError, match='Duplicate'):
            values.append(1)
    else:
        values.append(1)

    assert values == [1, 3, 2]


class RefusingListMixin(list[int]):
    """A list base after `UniqueList` that refuses every item assignment."""

    @typing.overload
    def __setitem__(self, indices: typing.SupportsIndex, values: int) -> None:
        """Overload: an integer index."""

    @typing.overload
    def __setitem__(
        self, indices: slice, values: collections.abc.Iterable[int]
    ) -> None:
        """Overload: a slice."""

    def __setitem__(
        self,
        indices: typing.SupportsIndex | slice,
        values: int | collections.abc.Iterable[int],
    ) -> None:
        """Refuse the assignment."""
        raise OSError('refused')


class RefusingUniqueList(containers.UniqueList[int], RefusingListMixin):
    """A `UniqueList` whose base list refuses item assignment."""


def test_unique_list_refused_index_assignment_takes_membership_back() -> None:
    """Undo the membership when the base list refuses the assignment."""
    values: containers.UniqueList[int] = RefusingUniqueList(1, 2)
    with pytest.raises(OSError, match='refused'):
        values[1] = 3

    assert values == [1, 2]
    assert 3 not in values
    assert 2 in values
    with pytest.raises(OSError, match='refused'):
        values[1] = 2

    assert 2 in values


def test_unique_list_index_assignment_checks_the_stored_item() -> None:
    """Refuse a duplicate even when `__getitem__` shows that very item."""
    # The subclass shows 1 at position 1, which made assigning 1 there look
    # like an item that replaces itself. Up to 4.2.2 it stored [1, 1].
    values: containers.UniqueList[int] = FirstItemUniqueList(
        1, 2, on_duplicate='raise'
    )
    with pytest.raises(ValueError, match='Duplicate'):
        values[1] = 1

    assert values == [1, 2]
    assert 2 in values


def test_unique_list_slice_assignment_replaces_the_stored_items() -> None:
    """Release the items of the slice that the list stores."""
    values: containers.UniqueList[int] = FirstItemUniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    values[1:3] = [4, 5]

    assert values == [1, 4, 5]
    assert 2 not in values
    assert 3 not in values
    assert 4 in values
    assert 5 in values
    with pytest.raises(ValueError, match='Duplicate'):
        values[1:2] = [1]
    with pytest.raises(ValueError, match='Duplicate'):
        values.append(4)
    values.append(2)
    assert values == [1, 4, 5, 2]


@pytest.mark.parametrize('mode', ['ignore', 'raise'])
def test_unique_list_deletion_releases_the_stored_items(
    mode: containers.OnDuplicate,
) -> None:
    """Release the deleted items that the list stores."""
    values: containers.UniqueList[int] = FirstItemUniqueList(
        1, 2, 3, 4, on_duplicate=mode
    )
    del values[1]
    assert values == [1, 3, 4]
    assert 1 in values
    assert 2 not in values

    del values[0:2]
    assert values == [4]
    assert 1 not in values
    assert 3 not in values
    assert 4 in values

    values.append(1)
    values.append(3)
    if mode == 'raise':
        with pytest.raises(ValueError, match='Duplicate'):
            values.append(4)
    else:
        values.append(4)

    assert values == [4, 1, 3]


class FirstItemListMixin(list[int]):
    """A list base after `UniqueList` that shows its first item everywhere."""

    def __getitem__(self, index: typing.Any) -> typing.Any:
        """Return the first item, or a slice that repeats it."""
        first: int = super().__getitem__(0)
        if isinstance(index, slice):
            positions: range = range(*index.indices(super().__len__()))
            return [first for _ in positions]

        return first


class FirstItemMixinUniqueList(containers.UniqueList[int], FirstItemListMixin):
    """A `UniqueList` whose base list shows its first item everywhere."""


#: A write to ``UniqueList(1, 2, 3)``, the items it stores after that and
#: the items that left it.
STORED_ITEM_WRITES: list[
    tuple[
        collections.abc.Callable[[containers.UniqueList[int]], None],
        list[int],
        list[int],
    ]
] = [
    (lambda values: values.__setitem__(1, 6), [1, 6, 3], [2]),
    (
        lambda values: values.__setitem__(slice(1, 3), [6, 7]),
        [1, 6, 7],
        [2, 3],
    ),
    (lambda values: values.__delitem__(1), [1, 3], [2]),
    (lambda values: values.__delitem__(slice(1, 2)), [1, 3], [2]),
]


@pytest.mark.parametrize(
    ('write', 'stored', 'left'),
    STORED_ITEM_WRITES,
    ids=['index', 'slice', 'delete index', 'delete slice'],
)
def test_unique_list_reads_the_stored_items_past_a_list_mixin(
    write: collections.abc.Callable[[containers.UniqueList[int]], None],
    stored: list[int],
    left: list[int],
) -> None:
    """Read the items to replace or delete from the list, not a mixin."""
    # A list base after `UniqueList` answered the read of the items to
    # replace or delete, so 1 left the membership while 2 stayed in the
    # list, and appending 1 stored it twice.
    values: containers.UniqueList[int] = FirstItemMixinUniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    write(values)

    assert values == stored
    assert all(value in values for value in stored)
    assert not any(value in values for value in left)
    with pytest.raises(ValueError, match='Duplicate'):
        values.append(1)
    values.extend(left)
    assert values == stored + left


class HiddenListMixin(list[Point]):
    """A list base after `UniqueList` that iterates over nothing."""

    def __iter__(self) -> collections.abc.Iterator[Point]:
        """Show no items."""
        return iter(())


class HiddenMixinUniqueList(containers.UniqueList[Point], HiddenListMixin):
    """A `UniqueList` whose base list iterates over nothing."""


def test_unique_list_rebuilds_the_membership_past_a_list_mixin() -> None:
    """Rebuild the membership from the stored items, not a mixin."""
    # The changed hash makes the removal from the membership fail, so the
    # membership is built again. Through the `__iter__` of the mixin it
    # came out empty and lost the items that stay.
    first: Point = Point(1)
    second: Point = Point(2)
    third: Point = Point(3)
    values: containers.UniqueList[Point] = HiddenMixinUniqueList(
        first, second, third, on_duplicate='raise'
    )
    second.x = 99
    del values[1]

    assert values == [first, third]
    assert first in values
    assert third in values
    assert second not in values
    with pytest.raises(ValueError, match='Duplicate'):
        values.append(first)


@pytest.mark.parametrize('index', [0, -1])
@pytest.mark.parametrize('mode', ['ignore', 'raise'])
def test_unique_list_nan_self_assignment(
    index: int, mode: containers.OnDuplicate
) -> None:
    """Assigning the same NaN object does not introduce a duplicate."""
    missing = float('nan')
    values: containers.UniqueList[float] = containers.UniqueList(
        missing, on_duplicate=mode
    )
    values[index] = missing
    assert len(values) == 1
    assert values[index] is missing
    assert missing in values


def test_unique_list_nan_duplicate_in_another_slot() -> None:
    """The same NaN object remains a duplicate in a different list slot."""
    missing = float('nan')
    values: containers.UniqueList[float] = containers.UniqueList(
        1.0, missing, on_duplicate='raise'
    )
    with pytest.raises(ValueError, match='Duplicate value'):
        values[0] = missing
    assert values[0] == 1.0
    assert values[1] is missing


def test_lazy_casted_dict_get_casts_values_without_caching() -> None:
    """Get uses the same key and value casts as indexed reads."""
    calls: list[str] = []

    def cast(value: str) -> int:
        """Record each lazy value conversion."""
        calls.append(value)
        return int(value)

    values: containers.LazyCastedDict[int, int] = containers.LazyCastedDict(
        int, cast
    )
    values['1'] = '2'
    assert values.get('1') == 2
    assert values.get(1) == 2
    assert calls == ['2', '2']
    assert raw_items(values) == {1: '2'}
    assert values.get('3', 'fallback') == 'fallback'


def test_lazy_casted_dict_get_defaults_without_value_cast() -> None:
    """Return missing defaults unchanged and support disabled casts."""
    values: containers.LazyCastedDict[int, int] = containers.LazyCastedDict(
        int, int
    )
    assert values.get(1) is None
    fallback = object()
    assert values.get(1, fallback) is fallback
    plain: containers.LazyCastedDict[str, str] = containers.LazyCastedDict()
    plain['key'] = 'value'
    assert plain.get('key') == 'value'
    assert plain.get('missing') is None


def test_lazy_casted_dict_get_does_not_hide_cast_errors() -> None:
    """A KeyError raised by a value cast is not a missing-key result."""

    def cast(value: str) -> int:
        """Reject values with a distinguishable conversion error."""
        raise KeyError(value)

    values: containers.LazyCastedDict[str, int] = containers.LazyCastedDict(
        None, cast
    )
    values['key'] = 'bad value'
    with pytest.raises(KeyError, match='bad value'):
        values.get('key', 0)


def test_lazy_casted_dict_get_casts_key_once() -> None:
    """A non-idempotent key cast runs once per get call."""
    key_cast = CountingCast()
    values: containers.LazyCastedDict[int, typing.Any] = (
        containers.LazyCastedDict(key_cast, int)
    )
    dict[int, typing.Any].__setitem__(values, 2, '3')
    assert values.get(1) == 3
    assert key_cast.calls == 1


@pytest.mark.parametrize('key', [None, '', 'spam', '1.5', float('inf')])
def test_lazy_casted_dict_get_rejected_key_returns_default(
    key: typing.Any,
) -> None:
    """A key the key cast rejects is missing, as it was for ``dict.get``."""
    values: containers.LazyCastedDict[int, int] = containers.LazyCastedDict(
        int, int
    )
    values[3] = '4'
    assert values.get(key) is None
    assert values.get(key, 'missing') == 'missing'


def test_lazy_casted_dict_get_skips_missing() -> None:
    """A miss returns the default without calling ``__missing__``."""

    class Defaulting(containers.LazyCastedDict[int, int]):
        """Store a zero for every key read through indexing."""

        def __missing__(self, key: int) -> str:
            """Store and return a zero."""
            self[key] = '0'
            return '0'

    values = Defaulting(int, int)
    assert values.get(5, 'missing') == 'missing'
    assert raw_items(values) == {}


class PositionalGet(containers.LazyCastedDict[int, int]):
    """Override ``get`` with the positional-only signature of ``dict``."""

    def get(
        self, key: typing.Any, default: typing.Any = None, /
    ) -> typing.Any:
        """Read through the parent implementation."""
        return super().get(key, default)


def test_lazy_casted_dict_get_positional_override() -> None:
    """A subclass may keep the positional-only ``dict.get`` signature."""
    values = PositionalGet(int, int)
    values['1'] = '2'
    assert values.get(1) == 2


def test_lazy_casted_dict_reads_none_uncast() -> None:
    """Read a stored ``None`` back as ``None`` through every lazy read."""
    values: containers.LazyCastedDict[int, typing.Any] = (
        containers.LazyCastedDict(int, int)
    )
    values.update({'1': '10'})
    values.setdefault('4')

    assert raw_items(values) == {1: '10', 4: None}
    assert values[4] is None
    assert values.get(4) is None
    assert values.get(4, 0) is None
    assert list(values.values()) == [10, None]
    assert list(values.items()) == [(1, 10), (4, None)]


def test_lazy_casted_dict_none_with_str_cast() -> None:
    """Keep ``None`` as it is for a value cast that would accept it."""
    values: containers.LazyCastedDict[str, typing.Any] = (
        containers.LazyCastedDict(None, str)
    )
    values['spam'] = None
    values['eggs'] = 5

    assert values['spam'] is None
    assert list(values.values()) == [None, '5']


@pytest.mark.parametrize(
    'dict_type', [containers.CastedDict, containers.LazyCastedDict]
)
@pytest.mark.parametrize(
    'arguments,name',
    [
        (({'a': 1},), 'key_cast'),
        (([('a', 1)],), 'key_cast'),
        (('int', 'int'), 'key_cast'),
        ((None, {'a': 1}), 'value_cast'),
        ((int, 0), 'value_cast'),
    ],
)
def test_casted_dict_rejects_uncallable_cast(
    dict_type: CastedDictType, arguments: tuple[typing.Any, ...], name: str
) -> None:
    """Refuse data in the place of a cast instead of dropping it."""
    with pytest.raises(TypeError, match=f'{name} must be callable or None'):
        dict_type(*arguments)


def test_casted_dict_uncallable_cast_names_the_value() -> None:
    """Name the rejected value, so that misplaced data is recognised."""
    data: typing.Any = {'a': 1}
    with pytest.raises(TypeError, match=r"got \{'a': 1\}"):
        containers.LazyCastedDict(data)


def add_one(key: int) -> int:
    """Add one, as a key cast that must not be applied twice."""
    return key + 1


class IteratingLazyCastedDict(containers.LazyCastedDict[int, typing.Any]):
    """A lazy casted dict with its own ``__iter__``.

    CPython reads such a dict through ``__getitem__`` when it copies it.
    """

    def __iter__(self) -> collections.abc.Iterator[int]:
        """Iterate over a snapshot of the keys."""
        return iter(list(super().__iter__()))


def lazy_numbers() -> containers.LazyCastedDict[typing.Any, typing.Any]:
    """Return ``LazyCastedDict(int, int)`` with three raw string values."""
    values: containers.LazyCastedDict[typing.Any, typing.Any] = (
        containers.LazyCastedDict(int, int)
    )
    values.update({'1': '10', '2': '20', '3': '30'})
    return values


def test_lazy_casted_dict_pop_casts() -> None:
    """Cast the key and the value of ``pop`` like an indexed read."""
    values: containers.LazyCastedDict[typing.Any, typing.Any] = lazy_numbers()

    popped: object = values.pop(2)
    assert popped == 20
    popped = values.pop('1')
    assert popped == 10
    popped = values.pop('5', 'missing')
    assert popped == 'missing'
    popped = values.pop('spam', 'missing')
    assert popped == 'missing'
    assert raw_items(values) == {3: '30'}


def test_lazy_casted_dict_pop_missing() -> None:
    """Raise ``KeyError`` with the key as given, as ``dict.pop`` does."""
    values: containers.LazyCastedDict[typing.Any, typing.Any] = lazy_numbers()
    with pytest.raises(KeyError) as missing:
        values.pop('5')
    with pytest.raises(KeyError) as rejected:
        values.pop('spam')

    assert missing.value.args == ('5',)
    assert rejected.value.args == ('spam',)
    assert len(values) == 3


def test_lazy_casted_dict_pop_keeps_item_when_cast_fails() -> None:
    """Leave the item in place when the value cast of ``pop`` raises."""
    values: containers.LazyCastedDict[typing.Any, typing.Any] = lazy_numbers()
    values['2'] = 'bad'
    with pytest.raises(ValueError):
        values.pop(2)

    assert raw_items(values) == {1: '10', 2: 'bad', 3: '30'}


def test_lazy_casted_dict_popitem_casts() -> None:
    """Return the last item with its cast value."""
    values: containers.LazyCastedDict[typing.Any, typing.Any] = lazy_numbers()
    values.setdefault('4')

    popped: object = values.popitem()
    assert popped == (4, None)
    popped = values.popitem()
    assert popped == (3, 30)
    assert raw_items(values) == {1: '10', 2: '20'}


def test_lazy_casted_dict_popitem_keeps_item_when_cast_fails() -> None:
    """Put the last item back when its value cast raises."""
    values: containers.LazyCastedDict[typing.Any, typing.Any] = lazy_numbers()
    values['4'] = 'bad'
    with pytest.raises(ValueError):
        values.popitem()

    assert list(raw_items(values).items())[-1] == (4, 'bad')
    assert len(values) == 4


def test_lazy_casted_dict_popitem_empty() -> None:
    """Raise the error of ``dict.popitem`` for an empty dict."""
    values: containers.LazyCastedDict[int, int] = containers.LazyCastedDict(
        int, int
    )
    plain: dict[int, int] = {}
    with pytest.raises(KeyError) as expected:
        plain.popitem()
    with pytest.raises(KeyError) as raised:
        values.popitem()

    assert raised.value.args == expected.value.args


def test_lazy_casted_dict_popitem_with_broken_hash() -> None:
    """Remove the last item when its key can no longer be hashed."""
    # `dict.popitem` of 4.2.2 removed such an entry. The first version of
    # the cast `popitem` looked the key up again and raised the error of
    # its `__hash__`.
    key: BrokenHash = BrokenHash()
    values: containers.LazyCastedDict[typing.Any, typing.Any] = (
        containers.LazyCastedDict(None, int)
    )
    values['first'] = '1'
    values[key] = '10'
    key.broken = True

    item: tuple[typing.Any, int] = values.popitem()

    assert item[0] is key
    assert item[1] == 10
    assert raw_items(values) == {'first': '1'}


def test_lazy_casted_dict_popitem_with_hash_broken_by_cast() -> None:
    """Remove the last item when the value cast breaks the hash of its key."""
    key: BrokenHash = BrokenHash()

    def breaking(value: str) -> int:
        """Break the hash of the key and cast the value."""
        key.broken = True
        return int(value)

    values: containers.LazyCastedDict[typing.Any, typing.Any] = (
        containers.LazyCastedDict(None, breaking)
    )
    values['first'] = '1'
    values[key] = '10'

    item: tuple[typing.Any, int] = values.popitem()

    assert item[0] is key
    assert item[1] == 10
    assert key.broken
    assert raw_items(values) == {'first': '1'}


class ArmedHash:
    """A key whose next ``__hash__`` stores an entry once it is armed."""

    def __init__(self) -> None:
        """Start out with a plain hash."""
        self.target: dict[typing.Any, typing.Any] | None = None

    def __hash__(self) -> int:
        """Store an entry in the armed dict, once, then hash as before."""
        target: dict[typing.Any, typing.Any] | None = self.target
        if target is not None:
            self.target = None
            dict[typing.Any, typing.Any].__setitem__(target, 'armed', '99')

        return id(self)

    def __eq__(self, other: object) -> bool:
        """Compare by identity, as `object` does."""
        return True if other is self else NotImplemented


def test_lazy_casted_dict_popitem_with_a_hash_armed_by_cast() -> None:
    """Remove the item that was returned when the cast arms its hash."""
    # A peek at the last item after the cast hashed the key, and the hash
    # stored a new last entry. `dict.popitem` then removed that entry while
    # the method returned the key that stayed.
    key: ArmedHash = ArmedHash()
    values: containers.LazyCastedDict[typing.Any, typing.Any]

    def arming(value: str) -> int:
        """Arm the hash of the key and cast the value."""
        key.target = values
        return int(value)

    values = containers.LazyCastedDict(None, arming)
    values['first'] = '1'
    values[key] = '10'

    item: tuple[typing.Any, int] = values.popitem()
    key.target = None

    assert item[0] is key
    assert item[1] == 10
    assert list(dict[typing.Any, typing.Any].items(values)) == [('first', '1')]


def test_lazy_casted_dict_popitem_puts_the_item_back_last() -> None:
    """Put the item back after the entries that a failing cast stored."""
    values: containers.LazyCastedDict[typing.Any, typing.Any]

    def storing(value: str) -> int:
        """Store an entry while the last item is out, then refuse it."""
        if value == 'bad':
            values['5'] = '50'

        return int(value)

    values = lazy_with_cast(storing)
    values['4'] = 'bad'
    with pytest.raises(ValueError):
        values.popitem()

    assert list(dict[typing.Any, typing.Any].items(values)) == [
        (1, '10'),
        (2, '20'),
        (3, '30'),
        (5, '50'),
        (4, 'bad'),
    ]


def test_lazy_casted_dict_popitem_keeps_a_replacement_of_a_failing_cast() -> (
    None
):
    """Keep what a failing cast stored under the key of the last item."""
    # The item went back with `dict.__setitem__`, which wrote the old raw
    # value over the one that the cast had stored.
    values: containers.LazyCastedDict[typing.Any, typing.Any]

    def replacing(value: str) -> int:
        """Store another value under the popped key, then refuse the value."""
        values['4'] = '40'
        raise ArithmeticError(value)

    values = lazy_with_cast(replacing)
    dict[typing.Any, typing.Any].__setitem__(values, 4, 'bad')
    with pytest.raises(ArithmeticError) as raised:
        values.popitem()

    assert raised.value.args == ('bad',)
    assert list(dict[typing.Any, typing.Any].items(values)) == [
        (1, '10'),
        (2, '20'),
        (3, '30'),
        (4, '40'),
    ]


@pytest.mark.parametrize('replace', [False, True], ids=['lost', 'replaced'])
@pytest.mark.parametrize('remove', ['popitem', 'pop'])
def test_lazy_casted_dict_cannot_put_a_broken_key_back(
    remove: str, replace: bool
) -> None:
    """Raise the cast error when the item cannot be put back."""
    # Putting the item back stores it under its key, which hashes the key.
    # A key whose hash raises by then cannot be stored again, and the
    # error of that hash replaced the error of the cast. The cast error is
    # raised now, with the hash error as its context (CONT-R6-05). The item
    # is lost, unless the cast stored a value under the key itself.
    key: BrokenHash = BrokenHash()
    values: containers.LazyCastedDict[typing.Any, typing.Any]

    def refusing(value: str) -> int:
        """Break the hash of the key and refuse the value."""
        if replace:
            dict[typing.Any, typing.Any].__setitem__(values, key, '20')

        key.broken = True
        raise ArithmeticError(value)

    values = containers.LazyCastedDict(None, refusing)
    values['first'] = None
    values[key] = '10'
    with pytest.raises(ArithmeticError) as raised:
        if remove == 'pop':
            values.pop(key)
        else:
            values.popitem()

    assert raised.value.args == ('10',)
    context: BaseException | None = raised.value.__context__
    assert isinstance(context, ValueError)
    assert context.args == ('broken hash',)
    key.broken = False
    expected: dict[typing.Any, typing.Any] = {'first': None}
    if replace:
        expected[key] = '20'

    assert raw_items(values) == expected


def test_lazy_casted_dict_setdefault_returns_cast_value() -> None:
    """Return what indexing returns, for a found and for a new key."""
    values: containers.LazyCastedDict[typing.Any, typing.Any] = lazy_numbers()

    stored: object = values.setdefault('1', '99')
    assert stored == 10
    stored = values.setdefault('5', '50')
    assert stored == 50
    stored = values.setdefault('6')
    assert stored is None
    assert raw_items(values) == {
        1: '10',
        2: '20',
        3: '30',
        5: '50',
        6: None,
    }


def test_lazy_casted_dict_setdefault_rejected_default() -> None:
    """Store nothing when the value cast refuses the default."""
    values: containers.LazyCastedDict[int, int] = containers.LazyCastedDict(
        int, int
    )
    with pytest.raises(ValueError):
        values.setdefault('1', 'bad')

    assert raw_items(values) == {}


def test_lazy_casted_dict_contains_casts_key() -> None:
    """Cast the key of ``in`` and treat a rejected key as missing."""
    values: containers.LazyCastedDict[typing.Any, typing.Any] = lazy_numbers()
    unhashable: typing.Any = [1]

    assert '1' in values
    assert 1 in values
    assert '5' not in values
    assert 'spam' not in values
    assert None not in values
    assert unhashable not in values


def test_lazy_casted_dict_delitem_casts_key() -> None:
    """Cast the key of ``del`` and keep ``KeyError`` for a missing key."""
    values: containers.LazyCastedDict[typing.Any, typing.Any] = lazy_numbers()
    del values['1']
    del values[2]
    with pytest.raises(KeyError) as missing:
        del values['5']
    with pytest.raises(KeyError) as rejected:
        del values['spam']

    assert missing.value.args == ('5',)
    assert rejected.value.args == ('spam',)
    assert raw_items(values) == {3: '30'}


def test_lazy_casted_dict_key_reads_without_key_cast() -> None:
    """Look a key up as it is when there is no key cast."""
    values: containers.LazyCastedDict[typing.Any, int] = (
        containers.LazyCastedDict(None, int)
    )
    values.update({'1': '10', '2': '20'})

    assert '1' in values
    assert 1 not in values
    popped: object = values.pop('1')
    assert popped == 10
    del values['2']
    assert raw_items(values) == {}


def test_lazy_casted_dict_non_idempotent_key_cast() -> None:
    """Cast the key of every key read exactly as indexing does."""
    values: containers.LazyCastedDict[int, str] = containers.LazyCastedDict(
        add_one, None
    )
    values[1] = 'spam'
    values[5] = 'eggs'

    assert raw_items(values) == {2: 'spam', 6: 'eggs'}
    assert 1 in values
    assert 2 not in values
    popped: object = values.pop(1)
    assert popped == 'spam'
    del values[5]
    assert raw_items(values) == {}


@pytest.mark.parametrize(
    'dict_type', [containers.CastedDict, containers.LazyCastedDict]
)
def test_casted_dict_copy_method(dict_type: CastedDictType) -> None:
    """Copy into the same class with the casts and the raw items."""
    values: containers.CastedDictBase[int, int] = dict_type(add_one, double)
    values[1] = 2
    marker: list[str] = ['spam']
    vars(values)['marker'] = marker
    copied: containers.CastedDictBase[int, int] = values.copy()

    assert type(copied) is dict_type
    assert copied is not values
    assert raw_items(copied) == raw_items(values)
    assert vars(copied) == vars(values)
    assert vars(copied) is not vars(values)
    assert vars(copied)['marker'] is marker
    copied[5] = 3
    stored: int = 6 if dict_type is containers.CastedDict else 3
    assert raw_items(copied) == {2: raw_items(values)[2], 6: stored}
    assert len(values) == 1


def test_casted_dict_copy_skips_pickle_hooks() -> None:
    """Copy and merge without the ``__setstate__`` of a subclass."""
    values: StampedCastedDict = StampedCastedDict(int, double)
    values[1] = 2
    copied: StampedCastedDict = values.copy()
    merged: StampedCastedDict = values | {}

    assert type(copied) is type(merged) is StampedCastedDict
    assert raw_items(copied) == raw_items(merged) == {1: 4}
    assert not copied.restored
    assert not merged.restored


def test_casted_dict_copy_slots() -> None:
    """Copy the slots that are set and leave the others unset."""
    values: SlottedCastedDict = SlottedCastedDict(int, int)
    values['1'] = '2'
    unset: SlottedCastedDict = values.copy()
    values.tag = 'spam'
    copied: SlottedCastedDict = values.copy()

    assert raw_items(copied) == raw_items(unset) == {1: 2}
    assert copied.tag == 'spam'
    assert not hasattr(unset, 'tag')


#: A mixin that names the two slots that are not attributes.
SpecialSlotsMixin: type = type(
    'SpecialSlotsMixin', (), {'__slots__': ('__dict__', '__weakref__')}
)

#: A casted dict with that mixin that names its only slot with a string.
LabelledCastedDict: type[containers.CastedDict[int, int]] = type(
    'LabelledCastedDict',
    (containers.CastedDict, SpecialSlotsMixin),
    {'__slots__': 'label'},
)


class SecretCastedDict(containers.CastedDict[int, int]):
    """A casted dict that keeps a private name in a slot."""

    __slots__ = ('__secret',)

    def hide(self, secret: str) -> None:
        """Store the secret under its mangled name."""
        self.__secret = secret

    def reveal(self) -> str:
        """Return the secret."""
        return self.__secret


#: A casted dict whose class name leaves a private slot unmangled.
UnderscoreCastedDict: type[containers.CastedDict[int, int]] = type(
    '_', (containers.CastedDict,), {'__slots__': ('__plain',)}
)


def test_casted_dict_copy_special_slots() -> None:
    """Copy a string slot, a private slot and skip what is no attribute."""
    labelled: containers.CastedDict[int, int] = LabelledCastedDict(int, int)
    labelled['1'] = '2'
    slot: str = 'label'
    setattr(labelled, slot, 'spam')
    secret: SecretCastedDict = SecretCastedDict(int, int)
    secret.hide('eggs')
    unmangled: containers.CastedDict[int, int] = UnderscoreCastedDict(int, int)
    setattr(unmangled, '__plain', 'bacon')

    assert '__weakref__' in vars(SpecialSlotsMixin)['__slots__']
    assert getattr(labelled.copy(), slot) == 'spam'
    assert raw_items(labelled.copy()) == {1: 2}
    assert vars(labelled.copy()) == vars(labelled)
    assert secret.copy().reveal() == 'eggs'
    assert getattr(unmangled.copy(), '__plain') == 'bacon'


def test_lazy_casted_dict_copy_with_own_iter() -> None:
    """Copy the stored pairs of a subclass that overrides ``__iter__``."""
    base: type[dict[typing.Any, typing.Any]] = dict
    values: IteratingLazyCastedDict = IteratingLazyCastedDict(add_one, int)
    values[1] = '10'
    copied: IteratingLazyCastedDict = values.copy()
    merged: IteratingLazyCastedDict = values | {}
    doubled: IteratingLazyCastedDict = values | values

    assert list(base.items(values)) == [(2, '10')]
    assert list(base.items(copied)) == [(2, '10')]
    assert list(base.items(merged)) == [(2, '10')]
    assert list(base.items(doubled)) == [(2, '10')]
    assert type(copied) is type(merged) is IteratingLazyCastedDict


def inherited_lookup_attribute(cls: type, name: str) -> typing.Any:
    """Report the ``dict`` and deque lookups as the class attributes."""
    if name == '__iter__':
        return vars(dict)['__iter__']
    if name == '__getitem__':
        return vars(containers.SliceableDeque)['__getitem__']

    return type.__getattribute__(cls, name)


class InheritedLookupMeta(abc.ABCMeta):
    """A metaclass that reports the lookups a class overrides as inherited."""

    __getattribute__ = inherited_lookup_attribute


class DisguisedIteratingLazyCastedDict(
    IteratingLazyCastedDict, metaclass=InheritedLookupMeta
):
    """A lazy casted dict whose metaclass hides its own ``__iter__``."""


def test_lazy_casted_dict_copy_with_a_disguised_iter() -> None:
    """Copy the stored pairs when a metaclass hides the ``__iter__``."""
    # The `__iter__` that the class reported chose the copy of `dict`, which
    # read the items through `__getitem__` and cast the stored key 2 to 3.
    base: type[dict[typing.Any, typing.Any]] = dict
    values: DisguisedIteratingLazyCastedDict = (
        DisguisedIteratingLazyCastedDict(add_one, int)
    )
    values[1] = '10'

    assert DisguisedIteratingLazyCastedDict.__iter__ is vars(dict)['__iter__']
    copied: DisguisedIteratingLazyCastedDict = values.copy()
    merged: DisguisedIteratingLazyCastedDict = values | {}
    doubled: DisguisedIteratingLazyCastedDict = values | values

    assert list(base.items(values)) == [(2, '10')]
    assert list(base.items(copied)) == [(2, '10')]
    assert list(base.items(merged)) == [(2, '10')]
    assert list(base.items(doubled)) == [(2, '10')]
    assert type(copied) is type(merged) is DisguisedIteratingLazyCastedDict


@pytest.mark.parametrize(
    'dict_type', [containers.CastedDict, containers.LazyCastedDict]
)
def test_casted_dict_union(dict_type: CastedDictType) -> None:
    """Merge into a copy, with the right operand cast once and winning."""
    values: containers.CastedDictBase[int, int] = dict_type(int, double)
    values['1'] = 1
    values['2'] = 2
    before: dict[int, int] = raw_items(values)
    other: dict[typing.Any, int] = {'2': 5, '3': 7}
    merged: dict[typing.Any, int] = values | other

    assert type(merged) is dict_type
    assert raw_items(values) == before
    assert list(merged) == [1, 2, 3]
    assert (merged[1], merged[2], merged[3]) == (2, 10, 14)


@pytest.mark.parametrize(
    'dict_type', [containers.CastedDict, containers.LazyCastedDict]
)
def test_casted_dict_union_same_casts_is_raw(
    dict_type: CastedDictType,
) -> None:
    """Take the items of an operand with the same casts as they are."""
    values: containers.CastedDictBase[int, int] = dict_type(add_one, double)
    values[1] = 2
    other: containers.CastedDictBase[int, int] = dict_type(add_one, double)
    other[5] = 3

    assert raw_items(values | {}) == raw_items(values)
    assert raw_items(values | values) == raw_items(values.copy())
    assert raw_items(values | other) == {
        **raw_items(values),
        **raw_items(other),
    }


def test_casted_dict_union_other_casts_is_cast() -> None:
    """Cast the items of a casted dict that has other casts."""
    values: containers.CastedDict[int, int] = containers.CastedDict(
        add_one, double
    )
    values[1] = 2
    other: containers.CastedDict[int, int] = containers.CastedDict(int, int)
    other['5'] = '3'
    lazy: containers.LazyCastedDict[int, int] = containers.LazyCastedDict(
        add_one, double
    )
    lazy[7] = 4

    assert raw_items(values | other) == {2: 4, 6: 6}
    assert raw_items(values | lazy) == {2: 4, 9: 8}


@pytest.mark.parametrize(
    'dict_type', [containers.CastedDict, containers.LazyCastedDict]
)
def test_casted_dict_union_needs_a_dict(dict_type: CastedDictType) -> None:
    """Refuse a right or left operand that is not a ``dict``, as ``dict``."""
    values: containers.CastedDictBase[int, int] = dict_type(int, int)
    pairs: typing.Any = [('1', '2')]

    assert values.__or__(pairs) is NotImplemented
    assert values.__ror__(pairs) is NotImplemented
    merged: typing.Any = None
    reflected: typing.Any = None
    with pytest.raises(TypeError):
        merged = values | pairs
    with pytest.raises(TypeError):
        reflected = pairs | values
    assert merged is None
    assert reflected is None


def test_casted_dict_reflected_union() -> None:
    """Merge into a plain dict on the left with the cast items."""
    lazy: containers.LazyCastedDict[typing.Any, typing.Any] = lazy_numbers()
    strict: containers.CastedDict[int, int] = containers.CastedDict(
        add_one, double
    )
    strict[1] = 2
    left: dict[typing.Any, typing.Any] = {'spam': 'eggs', 1: 'old'}
    from_lazy: dict[typing.Any, typing.Any] = left | lazy
    from_strict: dict[typing.Any, typing.Any] = left | strict

    assert type(from_lazy) is type(from_strict) is dict
    assert from_lazy == {'spam': 'eggs', 1: 10, 2: 20, 3: 30}
    assert list(from_lazy) == ['spam', 1, 2, 3]
    assert from_strict == {'spam': 'eggs', 1: 'old', 2: 4}
    assert left == {'spam': 'eggs', 1: 'old'}


def test_lazy_casted_dict_eq_compares_cast_items() -> None:
    """Compare what a read returns, in both operand orders."""
    lazy: containers.LazyCastedDict[typing.Any, typing.Any] = lazy_numbers()
    cast: dict[int, int] = {1: 10, 2: 20, 3: 30}
    raw: dict[int, typing.Any] = {1: '10', 2: '20', 3: '30'}
    strict: containers.CastedDict[int, int] = containers.CastedDict(
        int, int, raw
    )

    for equal in (cast, strict, lazy_numbers(), collections.UserDict(cast)):
        assert (lazy == equal) is True
        assert (equal == lazy) is True
        assert (lazy != equal) is False
        assert (equal != lazy) is False
    for different in (raw, {1: 10}, containers.CastedDict(int, str, raw)):
        assert (lazy == different) is False
        assert (different == lazy) is False
        assert (lazy != different) is True
        assert (different != lazy) is True


class PlainDictSubclass(dict[typing.Any, typing.Any]):
    """A ``dict`` subclass that keeps the comparison of ``dict``."""


@pytest.mark.parametrize(
    'other_type',
    [collections.OrderedDict, collections.defaultdict, PlainDictSubclass],
)
def test_lazy_casted_dict_eq_with_a_dict_subclass_on_the_left(
    other_type: type[dict[typing.Any, typing.Any]],
) -> None:
    """Pin the comparison that a ``dict`` subclass on the left starts."""
    # The interpreter tries the `__eq__` of the left operand first, unless
    # the right one is of a subclass of its class. A `dict` subclass that is
    # no parent of `LazyCastedDict` therefore compares the stored values.
    lazy: containers.LazyCastedDict[typing.Any, typing.Any] = lazy_numbers()
    cast: dict[typing.Any, typing.Any] = other_type()
    raw: dict[typing.Any, typing.Any] = other_type()
    cast.update({1: 10, 2: 20, 3: 30})
    raw.update({1: '10', 2: '20', 3: '30'})

    assert (lazy == cast) is True
    assert (lazy != cast) is False
    assert (cast == lazy) is False
    assert (cast != lazy) is True
    assert (lazy == raw) is False
    assert (lazy != raw) is True
    assert (raw == lazy) is True
    assert (raw != lazy) is False


class RejectingDict(dict[typing.Any, typing.Any]):
    """A ``dict`` subclass that is equal to nothing."""

    def __eq__(self, other: object) -> bool:
        """Reject every comparison."""
        return False


class RejectingCastedDict(containers.CastedDict[typing.Any, typing.Any]):
    """A ``CastedDict`` subclass that is equal to nothing."""

    def __eq__(self, other: object) -> bool:
        """Reject every comparison."""
        return False


@pytest.mark.parametrize('dict_type', [RejectingDict, RejectingCastedDict])
def test_lazy_casted_dict_eq_with_a_dict_subclass_on_the_right(
    dict_type: type[dict[typing.Any, typing.Any]],
) -> None:
    """Keep a comparison that reached the casts away from the right side."""
    lazy: containers.LazyCastedDict[typing.Any, typing.Any] = (
        containers.LazyCastedDict(int, int)
    )
    lazy['1'] = '10'
    other: dict[typing.Any, typing.Any] = (
        RejectingCastedDict(int, int)
        if dict_type is RejectingCastedDict
        else dict_type()
    )
    other.update({1: 10})

    assert (lazy == other) is True
    assert (lazy != other) is False
    assert (lazy == dict_type()) is False
    assert (lazy != dict_type()) is True
    # On the left the subclass runs its own comparison first.
    assert (other == lazy) is False


def test_lazy_casted_dict_eq_raises_cast_errors() -> None:
    """Raise the error of the value cast when the items are compared."""
    lazy: containers.LazyCastedDict[int, typing.Any] = (
        containers.LazyCastedDict(int, int)
    )
    lazy['1'] = 'spam'
    plain: dict[int, int] = {}
    equal: bool = False
    unequal: bool = False
    merged: dict[int, int] = {}

    with pytest.raises(ValueError):
        equal = lazy == plain
    with pytest.raises(ValueError):
        unequal = plain != lazy
    with pytest.raises(ValueError):
        merged = plain | lazy
    assert not equal
    assert not unequal
    assert merged == plain == {}
    assert raw_items(lazy) == {1: 'spam'}
    assert raw_items(lazy.copy()) == {1: 'spam'}
    assert raw_items(lazy | plain) == {1: 'spam'}


@pytest.mark.parametrize(
    'dict_type', [containers.CastedDict, containers.LazyCastedDict]
)
def test_casted_dict_eq_needs_a_mapping(dict_type: CastedDictType) -> None:
    """Leave a comparison with something that is no mapping to Python."""
    values: containers.CastedDictBase[int, int] = dict_type(int, int)
    values['1'] = '2'
    other: typing.Any
    for other in (5, None, 'spam', [(1, 2)], {1}):
        assert values.__eq__(other) is NotImplemented
        assert values.__ne__(other) is NotImplemented
        assert (values == other) is False
        assert (other == values) is False
        assert (values != other) is True
        assert (other != values) is True


def test_casted_dict_eq_plain_dict() -> None:
    """Keep a ``CastedDict`` equal to the plain dict of its items."""
    values: containers.CastedDict[int, int] = containers.CastedDict(int, int)
    values['1'] = '2'

    same: dict[int, int] = {1: 2}
    other: dict[int, str] = {1: '2'}

    assert (values == same) is True
    assert (same == values) is True
    assert (values != same) is False
    assert (values == other) is False
    assert (other != values) is True
    assert values == containers.CastedDict(None, None, same)


class NamedDeque(containers.SliceableDeque[int]):
    """A deque whose ``__init__`` needs an argument of its own."""

    def __init__(
        self,
        name: str,
        iterable: collections.abc.Iterable[int] = (),
        maxlen: int | None = None,
    ) -> None:
        """Store the name next to the items."""
        super().__init__(iterable, maxlen)
        self.name: str = name


class LabelledDeque(containers.SliceableDeque[int]):
    """A deque whose ``__new__`` needs an argument of its own."""

    label: str

    def __new__(
        cls, label: str, iterable: collections.abc.Iterable[int] = ()
    ) -> 'LabelledDeque':
        """Store the label before ``__init__`` runs."""
        instance: LabelledDeque = super().__new__(cls)
        instance.label = label
        return instance

    def __init__(
        self, label: str, iterable: collections.abc.Iterable[int] = ()
    ) -> None:
        """Fill the deque and leave the label to ``__new__``."""
        super().__init__(iterable)


class FixedDeque(containers.SliceableDeque[int]):
    """A deque whose ``__init__`` takes no arguments at all."""

    def __init__(self) -> None:
        """Always start with the same five items."""
        super().__init__(range(5))


class SlottedDeque(containers.SliceableDeque[int]):
    """A deque that keeps extra attributes in slots."""

    __slots__ = ('tag', 'unset')

    tag: str
    unset: str


@pytest.mark.parametrize('maxlen', [5, 10, None])
def test_sliceable_deque_slice_keeps_maxlen(maxlen: int | None) -> None:
    """Give a slice the bound of the deque it was taken from."""
    values: containers.SliceableDeque[int] = containers.SliceableDeque(
        range(10), maxlen=maxlen
    )
    kept: list[int] = list(values)
    part: containers.SliceableDeque[int] = values[1:4]

    assert type(part) is containers.SliceableDeque
    assert list(part) == kept[1:4]
    assert part.maxlen == maxlen
    part.extend(range(100))
    assert len(part) == (103 if maxlen is None else maxlen)
    assert values[::-1].maxlen == maxlen
    assert list(values[::-1]) == kept[::-1]


class MisreportedBoundDeque(containers.SliceableDeque[int]):
    """A deque whose ``maxlen`` attribute reports a bound it does not have."""

    @property
    def maxlen(self) -> int | None:
        """Report a bound of one, whatever the deque was created with."""
        return 1


def stored_bound(values: collections.deque[int]) -> int | None:
    """Return the bound of a deque without its own ``maxlen``."""
    bound: int | None = collections.deque.maxlen.__get__(values)
    return bound


@pytest.mark.parametrize('bounds', [slice(None), slice(None, None, -1)])
def test_sliceable_deque_slice_reads_the_stored_bound(bounds: slice) -> None:
    """Give a slice the bound the deque has, not the one it reports."""
    # A slice created with the reported bound of one kept only the last
    # item.
    values: MisreportedBoundDeque = MisreportedBoundDeque(range(3), maxlen=5)
    part: containers.SliceableDeque[int] = values[bounds]

    assert type(part) is MisreportedBoundDeque
    assert stored_bound(values) == stored_bound(part) == 5
    assert stored_items(part) == [0, 1, 2][bounds]
    part.extend(range(10, 13))
    assert len(stored_items(part)) == 5


def test_sliceable_deque_slice_copies_attributes() -> None:
    """Give a slice a shallow copy of the instance attributes."""
    values: containers.SliceableDeque[int] = containers.SliceableDeque(
        range(5)
    )
    marker: list[str] = ['spam']
    vars(values)['marker'] = marker
    part: containers.SliceableDeque[int] = values[:2]

    assert vars(part) == vars(values)
    assert vars(part) is not vars(values)
    assert vars(part)['marker'] is marker


def test_sliceable_deque_slice_with_init_argument() -> None:
    """Slice a subclass whose ``__init__`` needs an argument."""
    values: NamedDeque = NamedDeque('spam', range(10), maxlen=20)
    part: containers.SliceableDeque[int] = values[2:5]

    assert isinstance(part, NamedDeque)
    assert type(part) is NamedDeque
    assert list(part) == [2, 3, 4]
    assert part.name == 'spam'
    assert part.maxlen == 20


def test_sliceable_deque_slice_with_new_argument() -> None:
    """Slice a subclass whose ``__new__`` needs an argument."""
    values: LabelledDeque = LabelledDeque('eggs', range(10))
    part: containers.SliceableDeque[int] = values[-2:]

    assert isinstance(part, LabelledDeque)
    assert type(part) is LabelledDeque
    assert list(part) == [8, 9]
    assert part.label == 'eggs'


def test_sliceable_deque_slice_without_init_arguments() -> None:
    """Slice a subclass whose ``__init__`` takes no arguments."""
    values: FixedDeque = FixedDeque()
    part: containers.SliceableDeque[int] = values[1:3]

    assert isinstance(part, FixedDeque)
    assert type(part) is FixedDeque
    assert list(part) == [1, 2]


def test_sliceable_deque_slice_copies_slots() -> None:
    """Give a slice the slots that are set and leave the others unset."""
    values: SlottedDeque = SlottedDeque(range(5), maxlen=7)
    values.tag = 'spam'
    part: containers.SliceableDeque[int] = values[::2]

    assert isinstance(part, SlottedDeque)
    assert type(part) is SlottedDeque
    assert list(part) == [0, 2, 4]
    assert part.tag == 'spam'
    assert part.maxlen == 7
    assert not hasattr(part, 'unset')


class ReadOnlyDictMixin:
    """Shows the instance dictionary as a read-only view."""

    def __getattribute__(self, name: str) -> typing.Any:
        """Return a read-only view for `__dict__`, else the attribute."""
        value: typing.Any = super().__getattribute__(name)
        if name == '__dict__':
            return types.MappingProxyType(value)

        return value


class ReadOnlyDictCastedDict(
    ReadOnlyDictMixin, containers.CastedDict[int, int]
):
    """A casted dict that shows its attributes as a read-only view."""


class ReadOnlyDictLazyCastedDict(
    ReadOnlyDictMixin, containers.LazyCastedDict[int, int]
):
    """A lazy casted dict that shows its attributes as a read-only view."""


class ReadOnlyDictDeque(ReadOnlyDictMixin, containers.SliceableDeque[int]):
    """A deque that shows its attributes as a read-only view."""


def stored_attributes(instance: object) -> dict[str, typing.Any]:
    """Return the real instance dictionary, past any `__getattribute__`."""
    attributes: dict[str, typing.Any] = object.__getattribute__(
        instance, '__dict__'
    )
    return attributes


@pytest.mark.parametrize(
    'kind', [ReadOnlyDictCastedDict, ReadOnlyDictLazyCastedDict]
)
def test_casted_dict_copy_reads_the_instance_dictionary(
    kind: type[containers.CastedDictBase[int, int]],
) -> None:
    """Copy the attributes past a `__getattribute__` that hides them."""
    # The copy read the attributes through `vars`, which asks the instance
    # for `__dict__` and got a view here that it could not update.
    values: containers.CastedDictBase[int, int] = kind(int, int)
    values['1'] = '2'
    stored_attributes(values)['label'] = 'spam'
    expected: containers.CastedDictBase[int, int] = kind(int, int)
    expected['1'] = '2'
    expected[3] = 4

    copied: containers.CastedDictBase[int, int] = values.copy()
    merged: containers.CastedDictBase[int, int] = values | {3: 4}

    assert type(copied) is kind
    assert type(merged) is kind
    assert raw_items(copied) == raw_items(values)
    assert copied[1] == 2
    assert raw_items(merged) == raw_items(expected)
    assert stored_attributes(copied) == stored_attributes(values)
    assert stored_attributes(merged)['label'] == 'spam'
    assert stored_attributes(copied) is not stored_attributes(values)


def test_sliceable_deque_slice_reads_the_instance_dictionary() -> None:
    """Give a slice the attributes past a hiding `__getattribute__`."""
    values: ReadOnlyDictDeque = ReadOnlyDictDeque(range(5))
    stored_attributes(values)['label'] = 'spam'
    part: containers.SliceableDeque[int] = values[1:3]

    assert type(part) is ReadOnlyDictDeque
    assert list(part) == [1, 2]
    assert stored_attributes(part) == {'label': 'spam'}
    assert stored_attributes(part) is not stored_attributes(values)


def shadowing_subclass(base: type, owner: type) -> type:
    """Return a subclass with a ``__dict__`` property that shows a view."""
    storage: typing.Any = vars(owner)['__dict__']

    def read_only(self: object) -> types.MappingProxyType[str, typing.Any]:
        """Wrap the real instance dictionary in a read-only view."""
        return types.MappingProxyType(storage.__get__(self))

    namespace: dict[str, object] = {
        '__dict__': property(read_only),
        '__doc__': 'A subclass whose `__dict__` property shows a view.',
    }
    return type(f'Shadowed{base.__name__}', (base,), namespace)


def owned_attributes(instance: object, owner: type) -> dict[str, typing.Any]:
    """Return the instance dictionary through the descriptor of `owner`."""
    attributes: dict[str, typing.Any] = vars(owner)['__dict__'].__get__(
        instance
    )
    return attributes


ShadowedDictCastedDict: type[containers.CastedDict[int, int]] = typing.cast(
    'type[containers.CastedDict[int, int]]',
    shadowing_subclass(containers.CastedDict, containers.CastedDictBase),
)
ShadowedDictLazyCastedDict: type[containers.LazyCastedDict[int, int]] = (
    typing.cast(
        'type[containers.LazyCastedDict[int, int]]',
        shadowing_subclass(
            containers.LazyCastedDict, containers.CastedDictBase
        ),
    )
)
ShadowedDictDeque: type[containers.SliceableDeque[int]] = typing.cast(
    'type[containers.SliceableDeque[int]]',
    shadowing_subclass(containers.SliceableDeque, containers.SliceableDeque),
)


@pytest.mark.parametrize(
    'kind', [ShadowedDictCastedDict, ShadowedDictLazyCastedDict]
)
def test_casted_dict_copy_reads_past_a_shadowing_dictionary(
    kind: type[containers.CastedDictBase[int, int]],
) -> None:
    """Copy the attributes past a ``__dict__`` property of a subclass."""
    # `object.__getattribute__` still finds the property, and the copy and
    # the union raised `AttributeError` when they updated the view.
    values: containers.CastedDictBase[int, int] = kind(int, int)
    values['1'] = '2'
    owned_attributes(values, containers.CastedDictBase)['label'] = 'spam'

    copied: containers.CastedDictBase[int, int] = values.copy()
    merged: containers.CastedDictBase[int, int] = values | {3: 4}

    assert type(copied) is type(merged) is kind
    assert raw_items(copied) == raw_items(values)
    assert copied[1] == merged[1] == 2
    assert merged[3] == 4
    for result in (copied, merged):
        attributes: dict[str, typing.Any] = owned_attributes(
            result, containers.CastedDictBase
        )
        assert attributes == owned_attributes(
            values, containers.CastedDictBase
        )
        assert attributes['label'] == 'spam'
        assert attributes is not owned_attributes(
            values, containers.CastedDictBase
        )


def test_sliceable_deque_slice_reads_past_a_shadowing_dictionary() -> None:
    """Give a slice the attributes past a ``__dict__`` property."""
    values: containers.SliceableDeque[int] = ShadowedDictDeque(range(5))
    owned_attributes(values, containers.SliceableDeque)['label'] = 'spam'
    part: containers.SliceableDeque[int] = values[1:3]

    assert type(part) is ShadowedDictDeque
    assert stored_items(part) == [1, 2]
    assert owned_attributes(part, containers.SliceableDeque) == {
        'label': 'spam'
    }
    assert owned_attributes(
        part, containers.SliceableDeque
    ) is not owned_attributes(values, containers.SliceableDeque)


class ForeignSlot:
    """An unrelated class with a slot."""

    __slots__ = ('slot',)


class ForeignDictionary:
    """An unrelated class whose instances have a dictionary."""


def foreign_alias_subclass(base: type, alias: str) -> type:
    """Return a subclass with a slot that also holds a foreign descriptor."""
    namespace: dict[str, object] = {
        '__slots__': ('tag',),
        '__doc__': 'A subclass that aliases a descriptor of another class.',
    }
    if alias == 'slot':
        namespace['alias'] = vars(ForeignSlot)['slot']
    else:
        namespace['__dict__'] = vars(ForeignDictionary)['__dict__']

    return type(f'Foreign{alias.title()}{base.__name__}', (base,), namespace)


@pytest.mark.parametrize('alias', ['slot', 'dict'])
def test_casted_dict_copy_skips_a_foreign_descriptor(alias: str) -> None:
    """Copy through the descriptors that the class itself owns."""
    # A member descriptor of an unrelated slotted class in the namespace of
    # a class with `__slots__` was taken for a slot of that class, and
    # reading it raised `TypeError`. The same held for a `__dict__` entry.
    kind: type[containers.CastedDict[int, int]] = typing.cast(
        'type[containers.CastedDict[int, int]]',
        foreign_alias_subclass(containers.CastedDict, alias),
    )
    values: containers.CastedDict[int, int] = kind(int, int)
    values['1'] = '2'
    tag: typing.Any = vars(kind)['tag']
    tag.__set__(values, 'spam')
    owned_attributes(values, containers.CastedDictBase)['label'] = 'eggs'

    for result in (values.copy(), values | {}):
        assert type(result) is kind
        assert raw_items(result) == {1: 2}
        assert tag.__get__(result) == 'spam'
        assert owned_attributes(result, containers.CastedDictBase) == {
            '_key_cast': int,
            '_value_cast': int,
            'label': 'eggs',
        }


@pytest.mark.parametrize('alias', ['slot', 'dict'])
def test_sliceable_deque_slice_skips_a_foreign_descriptor(alias: str) -> None:
    """Give a slice the attributes through the descriptors it owns."""
    kind: type[containers.SliceableDeque[int]] = typing.cast(
        'type[containers.SliceableDeque[int]]',
        foreign_alias_subclass(containers.SliceableDeque, alias),
    )
    values: containers.SliceableDeque[int] = kind(range(5))
    tag: typing.Any = vars(kind)['tag']
    tag.__set__(values, 'spam')
    owned_attributes(values, containers.SliceableDeque)['label'] = 'eggs'
    part: containers.SliceableDeque[int] = values[1:3]

    assert type(part) is kind
    assert stored_items(part) == [1, 2]
    assert tag.__get__(part) == 'spam'
    assert owned_attributes(part, containers.SliceableDeque) == {
        'label': 'eggs'
    }


def hidden_namespace_attribute(cls: type, name: str) -> typing.Any:
    """Return an empty view for `__dict__`, else the class attribute."""
    if name == '__dict__':
        return types.MappingProxyType[str, typing.Any]({})

    return type.__getattribute__(cls, name)


class HiddenNamespaceMeta(abc.ABCMeta):
    """A metaclass that shows an empty namespace for `__dict__`."""

    __getattribute__ = hidden_namespace_attribute


class HiddenSlotCastedDict(
    containers.CastedDict[int, int], metaclass=HiddenNamespaceMeta
):
    """A casted dict with a slot in a namespace its metaclass hides."""

    __slots__ = ('tag',)

    tag: str


class HiddenSlotDeque(
    containers.SliceableDeque[int], metaclass=HiddenNamespaceMeta
):
    """A deque with a slot in a namespace its metaclass hides."""

    __slots__ = ('tag',)

    tag: str


def test_copies_read_the_slots_of_a_hidden_namespace() -> None:
    """Copy the slots past a metaclass that hides the class namespace."""
    values: HiddenSlotCastedDict = HiddenSlotCastedDict(int, int)
    values['1'] = '2'
    values.tag = 'spam'
    deque: HiddenSlotDeque = HiddenSlotDeque(range(3))
    deque.tag = 'eggs'

    assert vars(HiddenSlotCastedDict) == {}
    assert values.copy().tag == 'spam'
    assert (values | {}).tag == 'spam'
    part: containers.SliceableDeque[int] = deque[1:]
    assert isinstance(part, HiddenSlotDeque)
    assert part.tag == 'eggs'


def raise_for_class(self: object) -> type:
    """Raise for any read of ``__class__``."""
    raise RuntimeError('__class__ read')


def lying_object() -> object:
    """Create an object whose ``__class__`` raises when it is read."""
    # Made per test: pytest reads the `__class__` of module attributes.
    return type('LyingClass', (), {'__class__': property(raise_for_class)})()


@pytest.mark.parametrize('lying', [False, True], ids=['plain', 'lying'])
def test_copies_read_the_slots_of_a_class_without_its_declaration(
    lying: bool,
) -> None:
    """Copy a slot after ``__slots__`` left its class (CONT-R13-05)."""
    # The slots were found through the `__slots__` entry of a class, so a
    # deleted entry lost them, and a class attribute was tested with
    # `isinstance`, which read the `__class__` of it (R13-C).
    extra: dict[str, object] = {'marker': lying_object()} if lying else {}
    casted: typing.Any = type(
        'SlotCastedDict',
        (containers.CastedDict,),
        {'__slots__': ('tag',), **extra},
    )
    sliced: typing.Any = type(
        'SlotDeque', (containers.SliceableDeque,), {'__slots__': ('tag',)}
    )
    if not lying:
        del casted.__slots__
        del sliced.__slots__
    else:
        sliced.marker = lying_object()
    values: typing.Any = casted(int, int)
    values['1'] = '2'
    values.tag = 'spam'
    deque: typing.Any = sliced(range(3))
    deque.tag = 'eggs'

    assert ('__slots__' in vars(casted)) is lying
    assert values.copy().tag == 'spam'
    assert (values | {}).tag == 'spam'
    assert raw_items(values.copy()) == {1: 2}
    part: typing.Any = deque[1:]
    assert type(part) is sliced
    assert part.tag == 'eggs'
    assert list(part) == [1, 2]


def dictionary_storage(
    lying: bool,
) -> type[containers.CastedDict[int, int]]:
    """Create a casted dict class with an attribute named ``__dict__``."""
    # Python gives the class a descriptor for the dictionary of its
    # instances. A subclass that stores an object under the name hides it.
    base: type[containers.CastedDict[int, int]] = type(
        'StoredCastedDict', (containers.CastedDict,), {}
    )
    shown: object = lying_object() if lying else 'spam'
    return type('HiddenCastedDict', (base,), {'__dict__': shown})


@pytest.mark.parametrize('lying', [False, True], ids=['plain', 'lying'])
def test_copies_pass_over_an_attribute_named_dict(lying: bool) -> None:
    """Read the dictionary past another object stored as ``__dict__``."""
    # The candidate was tested with `isinstance`, which read the
    # `__class__` of an object stored under `__dict__` (CONT-R13-05).
    values: typing.Any = dictionary_storage(lying)(int, int)
    values['1'] = '2'
    attributes: dict[str, object] = vars(containers)['_instance_attributes'](
        values
    )
    attributes['note'] = 'eggs'

    assert values.copy().note == 'eggs'
    assert (values | {}).note == 'eggs'


def test_setstate_reads_the_type_of_a_state() -> None:
    """Tell a tuple state by its type, not by its ``__class__``."""
    # `isinstance` read the `__class__` of the state, which raised here in
    # place of the error of the state itself (R13-C).
    values: containers.CastedDict[int, int] = containers.CastedDict(int, int)
    with pytest.raises(TypeError):
        values.__setstate__(lying_object())


def short_chain_attribute(cls: type, name: str) -> typing.Any:
    """Return a chain without the bases for `__mro__`, else the attribute."""
    if name == '__mro__':
        return (cls, object)

    return type.__getattribute__(cls, name)


class ShortChainMeta(abc.ABCMeta):
    """A metaclass that leaves the bases out of `__mro__`."""

    __getattribute__ = short_chain_attribute


class TaggedCastedDict(containers.CastedDict[int, int]):
    """A casted dict with a slot."""

    __slots__ = ('tag',)

    tag: str


class ShortChainCastedDict(TaggedCastedDict, metaclass=ShortChainMeta):
    """A casted dict whose metaclass hides the class with the slot."""


class TaggedDeque(containers.SliceableDeque[int]):
    """A deque with a slot."""

    __slots__ = ('tag',)

    tag: str


class ShortChainDeque(TaggedDeque, metaclass=ShortChainMeta):
    """A deque whose metaclass hides the class with the slot."""


def test_copies_read_the_slots_past_a_hidden_chain() -> None:
    """Copy the slots past a metaclass that shortens `__mro__`."""
    values: ShortChainCastedDict = ShortChainCastedDict(int, int)
    values['1'] = '2'
    values.tag = 'spam'
    deque: ShortChainDeque = ShortChainDeque(range(3))
    deque.tag = 'eggs'

    assert ShortChainCastedDict.__mro__ == (ShortChainCastedDict, object)
    assert values.copy().tag == 'spam'
    assert (values | {}).tag == 'spam'
    part: containers.SliceableDeque[int] = deque[1:]
    assert isinstance(part, ShortChainDeque)
    assert part.tag == 'eggs'


class TenfoldDeque(containers.SliceableDeque[int]):
    """A deque that reads a single item as ten times its value."""

    lookups: int = 0

    def __getitem__(self, index: typing.Any) -> typing.Any:
        """Count and multiply a lookup by position, leave slices alone."""
        parent: typing.Any = super()
        if isinstance(index, slice):
            return parent.__getitem__(index)

        self.lookups += 1
        return parent.__getitem__(index) * 10


class HiddenDeque(containers.SliceableDeque[int]):
    """A deque that shows no items when it is iterated."""

    def __iter__(self) -> collections.abc.Iterator[int]:
        """Iterate over nothing."""
        return iter(())

    def __reversed__(self) -> collections.abc.Iterator[int]:
        """Iterate over nothing in reverse as well."""
        return iter(())


def stored_items(values: collections.deque[int]) -> list[int]:
    """Return the items of a deque without its own ``__iter__``."""
    base: type[collections.deque[int]] = collections.deque
    return list(base.__iter__(values))


class ReportedLengthDeque(containers.SliceableDeque[int]):
    """A deque whose ``__len__`` reports a length it does not store."""

    reported: int = 2

    def __len__(self) -> int:
        """Return the reported length."""
        return self.reported


@pytest.mark.parametrize('reported', [2, 6])
@pytest.mark.parametrize(
    'bounds',
    [
        slice(None),
        slice(None, None, -1),
        slice(1, None, -1),
        slice(3, 0, -1),
        slice(None, None, 2),
        slice(None, None, -2),
        slice(0, 5),
    ],
    ids=str,
)
def test_sliceable_deque_slice_with_a_reported_length(
    bounds: slice, reported: int
) -> None:
    """Select the positions of the reported length from the stored items."""
    stored: list[int] = [0, 1, 2, 3]
    values: ReportedLengthDeque = ReportedLengthDeque(stored)
    values.reported = reported
    positions: range = range(*bounds.indices(reported))
    lookup: collections.abc.Callable[[collections.deque[int], int], int] = (
        vars(collections.deque)['__getitem__']
    )
    part: containers.SliceableDeque[int]

    if any(position >= len(stored) for position in positions):
        # A position past the stored items is looked up by position, as in
        # 4.2.2. CPython raises `IndexError` for it, while the `deque` of
        # PyPy checks the position against `__len__` and returns None.
        looked_up: list[int] = []
        try:
            looked_up = [lookup(values, i) for i in positions]
        except IndexError:
            with pytest.raises(IndexError):
                operator.getitem(values, bounds)
        else:
            part = values[bounds]
            assert stored_items(part) == looked_up
    else:
        part = values[bounds]
        assert type(part) is ReportedLengthDeque
        assert stored_items(part) == [stored[i] for i in positions]

    assert stored_items(values) == stored


#: Slices that select no item, one item and several, in both directions.
SUBCLASS_SLICES: list[slice] = [
    slice(2, 2),
    slice(None, 1),
    slice(-1, None),
    slice(None, 2),
    slice(None),
    slice(None, None, -1),
    slice(4, 0, -2),
    slice(None, None, 2**100),
]


@pytest.mark.parametrize(
    'bounds',
    [
        slice(None),
        slice(None, None, -1),
        slice(10, 900, 7),
        slice(900, 10, -7),
        slice(-5, None),
        slice(None, None, 2**100),
        slice(None, None, -(2**100)),
        slice(500, 500),
    ],
    ids=str,
)
def test_sliceable_deque_slice_is_one_pass(
    bounds: slice, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Slice in one pass over the deque, without a lookup per item."""
    lookups: list[object] = []
    original: typing.Any = vars(containers.SliceableDeque)['__getitem__']

    def counting(self: typing.Any, index: typing.Any) -> typing.Any:
        """Record every lookup by position that goes through the class."""
        if not isinstance(index, slice):
            lookups.append(index)

        return original(self, index)

    monkeypatch.setattr(containers.SliceableDeque, '__getitem__', counting)
    values: containers.SliceableDeque[int] = containers.SliceableDeque(
        range(1000)
    )
    part: containers.SliceableDeque[int] = values[bounds]

    assert list(part) == list(range(1000))[bounds]
    assert lookups == []


@pytest.mark.parametrize('bounds', SUBCLASS_SLICES, ids=str)
def test_sliceable_deque_slice_uses_overridden_index(bounds: slice) -> None:
    """Read every item of a slice through an overridden ``__getitem__``."""
    values: TenfoldDeque = TenfoldDeque(range(5))
    part: containers.SliceableDeque[int] = values[bounds]
    expected: list[int] = [value * 10 for value in list(range(5))[bounds]]

    assert stored_items(part) == expected
    assert values.lookups == len(expected)
    assert type(part) is TenfoldDeque


class DisguisedTenfoldDeque(TenfoldDeque, metaclass=InheritedLookupMeta):
    """A tenfold deque whose metaclass hides its own ``__getitem__``."""


class TimesTenDeque(collections.deque[int]):
    """A plain deque base that reads a single item as ten times its value."""

    def __getitem__(self, index: typing.Any) -> typing.Any:
        """Multiply a lookup by position, leave slices to the deque."""
        parent: typing.Any = super()
        if isinstance(index, slice):
            return parent.__getitem__(index)

        return parent.__getitem__(index) * 10


class TimesTenAfterSliceableDeque(
    containers.SliceableDeque[int], TimesTenDeque
):
    """A sliceable deque with a deque base after it that reads items."""


@pytest.mark.parametrize('bounds', SUBCLASS_SLICES)
def test_sliceable_deque_slice_reads_through_a_deque_base(
    bounds: slice,
) -> None:
    """Read every item of a slice as an index reads it, past the class."""
    # Only the class of the deque was checked for its own `__getitem__`.
    # A slice of at most one item went through the deque base after
    # `SliceableDeque`, and a longer one read the stored items.
    values: TimesTenAfterSliceableDeque = TimesTenAfterSliceableDeque(range(5))
    part: containers.SliceableDeque[int] = values[bounds]
    expected: list[int] = [value * 10 for value in list(range(5))[bounds]]

    assert [values[index] for index in range(5)] == [0, 10, 20, 30, 40]
    assert stored_items(part) == expected
    assert type(part) is TimesTenAfterSliceableDeque


@pytest.mark.parametrize('bounds', SUBCLASS_SLICES, ids=str)
def test_sliceable_deque_slice_uses_a_disguised_index(bounds: slice) -> None:
    """Read a slice through a ``__getitem__`` that a metaclass hides."""
    # The `__getitem__` that the class reported chose the pass over the
    # stored items, which skipped the lookup of the class.
    values: DisguisedTenfoldDeque = DisguisedTenfoldDeque(range(5))
    part: containers.SliceableDeque[int] = values[bounds]
    expected: list[int] = [value * 10 for value in list(range(5))[bounds]]

    assert (
        DisguisedTenfoldDeque.__getitem__
        is vars(containers.SliceableDeque)['__getitem__']
    )
    assert stored_items(part) == expected
    assert values.lookups == len(expected)
    assert type(part) is DisguisedTenfoldDeque


@pytest.mark.parametrize('bounds', SUBCLASS_SLICES, ids=str)
def test_sliceable_deque_slice_ignores_overridden_iter(bounds: slice) -> None:
    """Read the items of a slice without an overridden ``__iter__``."""
    values: HiddenDeque = HiddenDeque(range(5))
    part: containers.SliceableDeque[int] = values[bounds]

    assert list(values) == list(reversed(values)) == []
    assert stored_items(part) == list(range(5))[bounds]
    assert type(part) is HiddenDeque


def test_sliceable_deque_slice_matches_list() -> None:
    """Slice like a list for every combination of bounds and steps."""
    plain: list[int] = list(range(7))
    values: containers.SliceableDeque[int] = containers.SliceableDeque(plain)
    limit: int = 2**63 - 1
    bounds: list[int | None] = [
        None,
        0,
        1,
        -1,
        3,
        -3,
        7,
        8,
        -8,
        limit,
        -limit - 1,
        2**70,
        -(2**70),
        True,
    ]
    steps: list[int | None] = [
        None,
        1,
        -1,
        2,
        -2,
        3,
        -3,
        limit,
        -limit,
        -limit - 1,
        2**70,
        -(2**100),
        True,
    ]
    start: int | None
    stop: int | None
    step: int | None
    for start in bounds:
        for stop in bounds:
            for step in steps:
                part: slice = slice(start, stop, step)
                assert list(values[part]) == plain[part], part


@pytest.mark.parametrize('index', [0.0, -1.0, 2.0, 0j, None, 'a', [0]])
def test_sliceable_deque_pop_needs_an_integer(index: typing.Any) -> None:
    """Raise ``TypeError`` for an index that is not an integer, as a list."""
    values: containers.SliceableDeque[int] = containers.SliceableDeque(
        [10, 20, 30]
    )
    plain: list[int] = [10, 20, 30]
    with pytest.raises(TypeError):
        plain.pop(index)
    with pytest.raises(TypeError):
        values.pop(index)

    assert list(values) == [10, 20, 30]


def test_sliceable_deque_pop_first_by_negative_index() -> None:
    """Accept ``-len(deque)`` as the index of the first item."""
    values: containers.SliceableDeque[int] = containers.SliceableDeque(
        [10, 20, 30]
    )

    popped: object = values.pop(-3)
    assert popped == 10
    popped = values.pop(-2)
    assert popped == 20
    popped = values.pop(-1)
    assert popped == 30
    with pytest.raises(IndexError):
        values.pop(0)
    with pytest.raises(IndexError):
        values.pop(-1)
    assert len(values) == 0


def test_sliceable_deque_pop_index_protocol() -> None:
    """Read the index of ``pop`` through ``__index__``."""
    values: containers.SliceableDeque[int] = containers.SliceableDeque(
        [10, 20, 30]
    )
    first: typing.Any = ShiftingIndex()

    popped: object = values.pop(first)
    assert popped == 10
    popped = values.pop(True)
    assert popped == 30
    popped = values.pop(False)
    assert popped == 20
    for middle in (1, -2, 3, -4, 2**70):
        refilled: containers.SliceableDeque[int] = containers.SliceableDeque(
            [10, 20, 30]
        )
        with pytest.raises(IndexError, match='Only index 0 and the last'):
            refilled.pop(middle)
        assert list(refilled) == [10, 20, 30]


@pytest.mark.parametrize('index', [2**70, -(2**70), 2**63 - 1, -(2**63)])
def test_sliceable_deque_index_beyond_index_size(index: int) -> None:
    """Raise ``IndexError`` with the message of a deque for any index."""
    values: containers.SliceableDeque[int] = containers.SliceableDeque([1])
    plain: collections.deque[int] = collections.deque([1])
    # CPython raises ``IndexError`` here and PyPy ``OverflowError``.
    with pytest.raises((IndexError, OverflowError)) as expected:
        operator.getitem(plain, index)
    with pytest.raises(IndexError) as raised:
        operator.getitem(values, index)

    assert str(raised.value) == str(expected.value)


@pytest.mark.parametrize('set_type', [set, frozenset])
def test_sliceable_deque_eq_set_types(
    set_type: type[collections.abc.Set[int]],
) -> None:
    """Equal a set or frozenset with the same items and no duplicates."""
    constructor: typing.Any = set_type
    unique: containers.SliceableDeque[int] = containers.SliceableDeque([2, 1])
    repeated: containers.SliceableDeque[int] = containers.SliceableDeque(
        [1, 1, 2]
    )
    empty: containers.SliceableDeque[int] = containers.SliceableDeque()
    same: typing.Any = constructor({1, 2})
    larger: typing.Any = constructor({1, 2, 3})

    assert (unique == same) is True
    assert (unique != same) is False
    assert (same == unique) is True
    assert (repeated == same) is False
    assert (repeated != same) is True
    assert (unique == larger) is False
    assert (empty == constructor()) is True


def test_sliceable_deque_eq_frozenset_unhashable() -> None:
    """Compare unequal to a frozenset when an item cannot be hashed."""
    values: containers.SliceableDeque[list[int]] = containers.SliceableDeque(
        [[1], [2]]
    )
    other: typing.Any = frozenset({1, 2})

    assert (values == other) is False
    assert (values != other) is True


class MisspelledUniqueList(containers.UniqueList[int]):
    """A list whose class sets a duplicate policy that does not exist."""

    on_duplicate: typing.Any = 'Raise'

    def __init__(self, *values: int) -> None:
        """Fill the list without calling ``UniqueList.__init__``."""
        super(containers.UniqueList, self).__init__()
        self._set = set()
        for value in values:
            self.append(value)


@pytest.mark.parametrize(
    'on_duplicate', ['Raise', 'ignore ', '', 'bogus', None, 1, ['raise']]
)
def test_unique_list_rejects_unknown_on_duplicate(
    on_duplicate: typing.Any,
) -> None:
    """Refuse a duplicate policy that is not one of the two literals."""
    with pytest.raises(ValueError, match="on_duplicate must be 'ignore'"):
        containers.UniqueList(1, 2, on_duplicate=on_duplicate)


def test_unique_list_unknown_on_duplicate_names_the_value() -> None:
    """Name the rejected policy in the error."""
    policy: typing.Any = 'Raise'
    with pytest.raises(ValueError, match="got 'Raise'"):
        containers.UniqueList(on_duplicate=policy)


def test_unique_list_rejects_unknown_class_on_duplicate() -> None:
    """Refuse an unknown policy of a subclass wherever it is read."""
    values: MisspelledUniqueList = MisspelledUniqueList(1, 2, 3)
    values.append(4)
    with pytest.raises(ValueError, match='on_duplicate must be'):
        values.append(1)
    with pytest.raises(ValueError, match='on_duplicate must be'):
        values.insert(0, 1)
    with pytest.raises(ValueError, match='on_duplicate must be'):
        values.extend([5])
    with pytest.raises(ValueError, match='on_duplicate must be'):
        values[0] = 2
    with pytest.raises(ValueError, match='on_duplicate must be'):
        values[0:1] = [7]

    assert values == [1, 2, 3, 4]
    assert 5 not in values
    assert 7 not in values


def test_unique_list_sort_keeps_membership() -> None:
    """Sort like a list and keep the membership of the same items."""
    values: containers.UniqueList[int] = containers.UniqueList(
        3, 1, 2, on_duplicate='raise'
    )
    values.sort()
    assert values == [1, 2, 3]
    values.sort(reverse=True)
    assert values == [3, 2, 1]
    values.sort(key=lambda value: (value % 2, value))
    assert values == [2, 1, 3]
    values.sort(key=lambda value: (value % 2, value), reverse=True)
    assert values == [3, 1, 2]

    with pytest.raises(ValueError, match='Duplicate value'):
        values.append(1)
    values.append(4)
    assert values == [3, 1, 2, 4]


def test_unique_list_sort_key_that_appends() -> None:
    """Rebuild the membership when a sort key changed the list."""
    values: containers.UniqueList[int] = containers.UniqueList(3, 1, 2)

    def appending(value: int) -> int:
        """Append to the list that is being sorted."""
        values.append(99)
        return value

    # CPython refuses the sort, and what is left of the appended value
    # differs between interpreters. The membership has to follow the list.
    with contextlib.suppress(ValueError):
        values.sort(key=appending)

    assert sorted(vars(values)['_set']) == sorted(values)
    assert (99 in values) is (99 in list(values))
    values.append(99)
    assert 99 in list(values)


def test_unique_list_sort_with_broken_hash() -> None:
    """Sort a list whose items can no longer be hashed."""
    first: BrokenHash = BrokenHash()
    second: BrokenHash = BrokenHash()
    values: containers.UniqueList[BrokenHash] = containers.UniqueList(
        first, second
    )
    first.broken = True
    second.broken = True
    values.sort(key=id, reverse=True)

    assert values == sorted([first, second], key=id, reverse=True)


def test_unique_list_slice_step_zero_before_values() -> None:
    """Report a zero step before the values, as a list does."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    plain: list[int] = [1, 2, 3]
    not_iterable: typing.Any = 5
    with pytest.raises(ValueError):
        plain[::0] = not_iterable
    with pytest.raises(ValueError):
        values[::0] = not_iterable
    with pytest.raises(ValueError):
        values[::0] = [7, 8, 9]
    with pytest.raises(TypeError):
        values[0:1] = not_iterable
    assert values == [1, 2, 3]
    assert 7 not in values


def test_unique_list_slice_values_that_change_the_list() -> None:
    """Read the replaced items after the new values were produced."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, on_duplicate='raise'
    )

    def inserting() -> collections.abc.Iterator[int]:
        """Insert into the list that is being assigned to, then yield."""
        values.insert(0, 4)
        yield 5

    values[:1] = inserting()

    assert values == [5, 1, 2, 3]
    assert sorted(vars(values)['_set']) == [1, 2, 3, 5]
    assert 1 in values
    assert 4 not in values
    with pytest.raises(ValueError, match='Duplicate value: 1'):
        values.append(1)
    values.append(4)
    assert values == [5, 1, 2, 3, 4]


def test_unique_list_slice_reads_each_index_once() -> None:
    """Replace the items of the slice that was read, not of a second one."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    start: typing.Any = ShiftingIndex()
    values[start:1] = [7]

    assert start.uses == 1
    assert values == [7, 2, 3]
    assert sorted(vars(values)['_set']) == [2, 3, 7]
    with pytest.raises(ValueError, match='Duplicate value: 7'):
        values.append(7)
    values.append(1)
    assert values == [7, 2, 3, 1]


def test_unique_list_slice_is_checked_before_the_values() -> None:
    """Read the slice before the values and refuse what a list refuses."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    plain: list[int] = [1, 2, 3]
    events: list[str] = []

    class Start:
        """A start that records when it is read."""

        def __index__(self) -> int:
            """Return the first position."""
            events.append('index')
            return 0

    def produced() -> collections.abc.Iterator[int]:
        """Record when the values are asked for."""
        events.append('values')
        yield 7

    start: typing.Any = Start()
    zero: typing.Any = False
    text: typing.Any = 'a'
    half: typing.Any = 1.5
    values[start:1] = produced()
    assert events == ['index', 'values']
    assert values == [7, 2, 3]

    bad: slice
    for bad in (slice(None, None, zero), slice(text, None), slice(1, half)):
        events.clear()
        with pytest.raises((TypeError, ValueError)) as expected:
            plain[bad] = [9]
        with pytest.raises(type(expected.value)):
            values[bad] = produced()

        assert events == []

    assert values == [7, 2, 3]
    assert 9 not in values


class VisibleUniqueList(containers.UniqueList[int]):
    """A list that hides its negative items from iteration."""

    def __iter__(self) -> collections.abc.Iterator[int]:
        """Iterate over the items that are not negative."""
        return (value for value in super().__iter__() if value >= 0)


def test_unique_list_sort_with_filtered_iter() -> None:
    """Keep the hidden items of a filtering subclass members in a sort."""
    base: type[list[int]] = list
    values: VisibleUniqueList = VisibleUniqueList(
        3, -1, 2, on_duplicate='raise'
    )
    values.sort()

    assert list(values) == [2, 3]
    assert list(base.__iter__(values)) == [-1, 2, 3]
    assert sorted(vars(values)['_set']) == [-1, 2, 3]
    assert -1 in values
    with pytest.raises(ValueError, match='Duplicate value: -1'):
        values.append(-1)
    assert list(base.__iter__(values)) == [-1, 2, 3]


def assert_hidden_item_stays_a_member(values: VisibleUniqueList) -> None:
    """Check that the hidden ``-1`` of ``[-1, 2]`` stays a member."""
    base: type[list[int]] = list
    assert list(base.__iter__(values)) == [-1, 2]
    assert sorted(vars(values)['_set']) == [-1, 2]
    assert -1 in values
    with pytest.raises(ValueError, match='Duplicate value: -1'):
        values.append(-1)
    assert list(base.__iter__(values)) == [-1, 2]


def test_unique_list_setstate_with_filtered_iter() -> None:
    """Keep the hidden items of a filtering subclass members on a restore."""
    values: VisibleUniqueList = VisibleUniqueList(-1, 2, on_duplicate='raise')
    values.__setstate__({})

    assert values.on_duplicate == 'raise'
    assert_hidden_item_stays_a_member(values)


class StoringVisibleUniqueList(VisibleUniqueList):
    """A filtering list that pickles every item it stores."""

    def __reduce_ex__(self, protocol: typing.SupportsIndex) -> typing.Any:
        """Pickle the stored items, the hidden ones included."""
        base: type[list[int]] = list
        return (new_storing_visible_list, (), vars(self), base.__iter__(self))


def new_storing_visible_list() -> StoringVisibleUniqueList:
    """Create an empty list for ``pickle`` without calling ``__init__``."""
    return StoringVisibleUniqueList.__new__(StoringVisibleUniqueList)


@pytest.mark.parametrize('protocol', range(pickle.HIGHEST_PROTOCOL + 1))
def test_unique_list_pickle_with_filtered_iter(protocol: int) -> None:
    """Keep the hidden items of a filtering subclass members on unpickling."""
    values: StoringVisibleUniqueList = StoringVisibleUniqueList(
        -1, 2, on_duplicate='raise'
    )
    restored: StoringVisibleUniqueList = pickle.loads(
        pickle.dumps(values, protocol=protocol)
    )

    assert type(restored) is StoringVisibleUniqueList
    assert restored.on_duplicate == 'raise'
    assert_hidden_item_stays_a_member(restored)


def test_unique_list_sort_key_that_appends_with_broken_hash() -> None:
    """Drop what a sort key appended without hashing the items again."""
    first: BrokenHash = BrokenHash()
    second: BrokenHash = BrokenHash()
    extra: BrokenHash = BrokenHash()
    values: containers.UniqueList[BrokenHash] = containers.UniqueList(
        first, second
    )

    def appending(value: BrokenHash) -> int:
        """Append to the list that is being sorted."""
        values.append(extra)
        return id(value)

    first.broken = True
    second.broken = True
    with pytest.raises(ValueError):
        values.sort(key=appending)

    members: set[BrokenHash] = vars(values)['_set']
    assert sorted(values, key=id) == sorted([first, second], key=id)
    assert len(members) == 2
    assert extra not in members
    values.append(extra)
    assert values[-1] is extra


def test_unique_list_sort_key_that_clears() -> None:
    """Keep the membership of the items that a sort puts back."""
    values: containers.UniqueList[int] = containers.UniqueList(
        3, 1, 2, on_duplicate='raise'
    )

    def clearing(value: int) -> int:
        """Clear the list that is being sorted."""
        values.clear()
        return value

    values.sort(key=clearing)

    assert values == [1, 2, 3]
    assert sorted(vars(values)['_set']) == [1, 2, 3]
    with pytest.raises(ValueError, match='Duplicate value: 1'):
        values.append(1)


class AppendingSortListMixin(list[int]):
    """A list base after `UniqueList` that appends 99 after every sort."""

    def sort(self, *args: typing.Any, **kwargs: typing.Any) -> None:
        """Sort as a list does, then append 99 through the class."""
        super().sort(*args, **kwargs)
        self.append(99)


class AppendingSortUniqueList(
    containers.UniqueList[int], AppendingSortListMixin
):
    """A `UniqueList` whose base list adds an item when it sorts."""


def test_unique_list_sort_keeps_what_a_list_base_adds() -> None:
    """Take the membership from the items when the sort changed them."""
    # The membership of the start of the sort was put back, so the 99 that
    # the base appended stayed in the list without being a member, and
    # could be appended again.
    values: AppendingSortUniqueList = AppendingSortUniqueList(
        3, 1, 2, on_duplicate='raise'
    )
    values.sort()

    assert list(values) == [1, 2, 3, 99]
    assert sorted(vars(values)['_set']) == [1, 2, 3, 99]
    assert 99 in values
    with pytest.raises(ValueError, match='Duplicate value: 99'):
        values.append(99)
    assert list(values) == [1, 2, 3, 99]


class BreakingSortListMixin(list[typing.Any]):
    """A list base that stores an item after a sort and breaks a hash."""

    extra: BrokenHash
    broken: BrokenHash

    def sort(self, *args: typing.Any, **kwargs: typing.Any) -> None:
        """Sort, store the extra item and break the hash of one item."""
        super().sort(*args, **kwargs)
        LIST_BASE.append(self, self.extra)
        self.broken.broken = True


class BreakingSortUniqueList(
    containers.UniqueList[typing.Any], BreakingSortListMixin
):
    """A `UniqueList` whose base list changes its items when it sorts."""


def test_unique_list_sort_raises_when_a_rebuild_fails() -> None:
    """Put the list back when what a base sort stored cannot be a member."""
    # Revised under R9D-CONTAINER-01. The items changed, so the membership
    # was built from them, and a hash raised. That error was raised with
    # the list sorted and the membership of the moment the sort started,
    # which left the stored extra item out of the membership. The list and
    # the membership of before the sort are put back together now.
    first: BrokenHash = BrokenHash()
    extra: BrokenHash = BrokenHash()
    values: BreakingSortUniqueList = BreakingSortUniqueList(first)
    members: set[BrokenHash] = vars(values)['_set']
    values.broken = extra
    values.extra = extra
    with pytest.raises(ValueError, match='broken hash'):
        values.sort(key=id)

    extra.broken = False
    base: type[list[typing.Any]] = list
    assert list(base.__iter__(values)) == [first]
    assert vars(values)['_set'] is members
    assert member_ids(values) == [id(first)]


def test_unique_list_sort_through_a_base_hashes_only_what_entered() -> None:
    """Keep a stored item a member whose hash broke during a base sort."""
    # The membership was built from every stored item, which raised for the
    # first one. Only the item that entered the list is hashed now, so the
    # sort succeeds and both items are members.
    first: BrokenHash = BrokenHash()
    extra: BrokenHash = BrokenHash()
    values: BreakingSortUniqueList = BreakingSortUniqueList(first)
    values.broken = first
    values.extra = extra
    values.sort(key=id)

    base: type[list[typing.Any]] = list
    assert list(base.__iter__(values)) == [first, extra]
    assert member_ids(values) == sorted(map(id, (first, extra)))


def lazy_with_cast(
    cast: collections.abc.Callable[[typing.Any], typing.Any],
) -> containers.LazyCastedDict[typing.Any, typing.Any]:
    """Return ``lazy_numbers()`` with the given value cast."""
    values: containers.LazyCastedDict[typing.Any, typing.Any] = (
        containers.LazyCastedDict(int, cast)
    )
    values.update({'1': '10', '2': '20', '3': '30'})
    return values


def test_lazy_casted_dict_pop_keeps_replacement_by_cast() -> None:
    """Leave an entry alone that the value cast of ``pop`` replaced."""
    values: containers.LazyCastedDict[typing.Any, typing.Any]

    def replacing(value: str) -> int:
        """Store another value under the key that is being popped."""
        if value == '10':
            values['1'] = '99'

        return int(value)

    values = lazy_with_cast(replacing)

    popped: object = values.pop('1')
    assert popped == 10
    assert raw_items(values) == {1: '99', 2: '20', 3: '30'}
    popped = values.pop('1')
    assert popped == 99
    assert raw_items(values) == {2: '20', 3: '30'}


def test_lazy_casted_dict_pop_entry_removed_by_cast() -> None:
    """Return the value when the value cast of ``pop`` removed the entry."""
    values: containers.LazyCastedDict[typing.Any, typing.Any]

    def removing(value: str) -> int:
        """Remove every entry while one of them is being popped."""
        values.clear()
        return int(value)

    values = lazy_with_cast(removing)

    popped: object = values.pop('1')
    assert popped == 10
    assert raw_items(values) == {}
    values.update({'1': '10', '2': '20'})
    popped = values.popitem()
    assert popped == (2, 20)
    assert raw_items(values) == {}


class CountedHash:
    """A key that counts its hashes and raises after a number of them."""

    def __init__(self, allowed: int = -1) -> None:
        """Allow that many hashes, or any number for a negative count."""
        self.allowed: int = allowed
        self.hashes: int = 0
        self.target: dict[typing.Any, typing.Any] | None = None
        self.armed_at: int = 0

    def __hash__(self) -> int:
        """Count, store a replacement when armed for this hash, or raise."""
        self.hashes += 1
        if self.hashes == self.armed_at and self.target is not None:
            target: dict[typing.Any, typing.Any] = self.target
            self.target = None
            dict[typing.Any, typing.Any].__setitem__(target, self, 'armed')

        if 0 <= self.allowed < self.hashes:
            raise ValueError('hash used up')

        return id(self)

    def __eq__(self, other: object) -> bool:
        """Compare by identity, as `object` does."""
        return True if other is self else NotImplemented


@pytest.mark.parametrize('remove', ['del', 'pop'])
def test_lazy_casted_dict_removal_hashes_the_key_once(remove: str) -> None:
    """Hash the key once to remove it, as ``dict`` does in 4.2.2."""
    # A check for the key and a separate deletion hashed it twice, which
    # failed for a key whose hash works once more after it was stored.
    key: CountedHash = CountedHash()
    values: containers.LazyCastedDict[typing.Any, typing.Any] = (
        containers.LazyCastedDict(None, int)
    )
    values['first'] = '1'
    values[key] = '10'
    key.allowed = key.hashes + 1
    if remove == 'del':
        del values[key]
    else:
        popped: object = values.pop(key)
        assert popped == 10

    assert raw_items(values) == {'first': '1'}


def test_lazy_casted_dict_pop_with_a_hash_armed_by_cast() -> None:
    """Hash the key before the cast only, so an armed hash never fires."""
    # The entry was looked up again after the cast and then deleted. A
    # hash that the cast armed for the deletion stored a replacement under
    # the key, and the deletion removed that replacement.
    key: CountedHash = CountedHash()
    values: containers.LazyCastedDict[typing.Any, typing.Any]

    def arming(value: str) -> int:
        """Arm the second hash of the key after this one."""
        key.target = values
        key.armed_at = key.hashes + 2
        return int(value)

    values = containers.LazyCastedDict(None, arming)
    values['first'] = '1'
    values[key] = '10'
    before: int = key.hashes

    popped: object = values.pop(key)
    assert popped == 10
    assert key.hashes == before + 1
    assert key.target is values
    assert list(dict[typing.Any, typing.Any].items(values)) == [('first', '1')]


def test_lazy_casted_dict_pop_puts_the_item_back_last() -> None:
    """Put the item back last, under the key it was popped with."""
    # The item is out of the dictionary while the value cast runs, as for
    # `popitem`. It goes back with `dict.setdefault` under the key that
    # `pop` was given, which can be another object than the stored key.
    values: containers.LazyCastedDict[typing.Any, typing.Any] = (
        containers.LazyCastedDict(None, int)
    )
    values.update({1: 'bad', 2: '20'})
    with pytest.raises(ValueError):
        values.pop(1.0)

    stored: list[tuple[typing.Any, typing.Any]] = list(
        dict[typing.Any, typing.Any].items(values)
    )
    assert stored == [(2, '20'), (1, 'bad')]
    assert type(stored[1][0]) is float


def test_lazy_casted_dict_pop_keeps_a_replacement_of_a_failing_cast() -> None:
    """Keep what a failing cast of ``pop`` stored under the popped key."""
    values: containers.LazyCastedDict[typing.Any, typing.Any]

    def replacing(value: str) -> int:
        """Store another value under the popped key, then refuse it."""
        values['2'] = '40'
        raise ArithmeticError(value)

    values = lazy_with_cast(replacing)
    with pytest.raises(ArithmeticError) as raised:
        values.pop('2')

    assert raised.value.args == ('20',)
    assert list(dict[typing.Any, typing.Any].items(values)) == [
        (1, '10'),
        (3, '30'),
        (2, '40'),
    ]


def test_lazy_casted_dict_popitem_keeps_replacement_by_cast() -> None:
    """Leave an entry alone that the value cast of ``popitem`` replaced."""
    values: containers.LazyCastedDict[typing.Any, typing.Any]

    def replacing(value: str) -> int:
        """Replace the last entry once and add one after it."""
        if value == '30':
            values['3'] = '99'
        elif value == '20':
            values['4'] = '40'

        return int(value)

    values = lazy_with_cast(replacing)

    popped: object = values.popitem()
    assert popped == (3, 30)
    assert raw_items(values) == {1: '10', 2: '20', 3: '99'}
    popped = values.popitem()
    assert popped == (3, 99)
    # The entry that was read is removed, not the one the cast added.
    popped = values.popitem()
    assert popped == (2, 20)
    assert raw_items(values) == {1: '10', 4: '40'}


@pytest.mark.parametrize(
    'dict_type,stored',
    [(containers.CastedDict, 70), (containers.LazyCastedDict, '70')],
)
def test_casted_dict_setdefault_keeps_entry_added_by_cast(
    dict_type: CastedDictType, stored: typing.Any
) -> None:
    """Return the entry that the value cast stored under the missing key."""
    values: containers.CastedDictBase[typing.Any, typing.Any]

    def storing(value: typing.Any) -> int:
        """Store a value under the key that ``setdefault`` is filling."""
        if value == '50':
            values['5'] = '70'

        return int(value)

    values = dict_type(int, storing)

    returned: object = values.setdefault('5', '50')
    assert returned == 70
    assert raw_items(values) == {5: stored}
    returned = values.setdefault('5', '60')
    assert returned == 70
    returned = values.setdefault('6', '60')
    assert returned == 60


def decimal_text(key: str) -> int:
    """Read a key from text, as a key cast that refuses its own result."""
    return int(key, 10)


def text_keyed() -> containers.LazyCastedDict[typing.Any, typing.Any]:
    """Return a dict whose key cast rejects the key it stored, ``1``."""
    values: containers.LazyCastedDict[typing.Any, typing.Any] = (
        containers.LazyCastedDict(decimal_text, int)
    )
    values['1'] = '10'
    assert raw_items(values) == {1: '10'}
    with pytest.raises(TypeError):
        operator.getitem(values, 1)

    return values


def test_lazy_casted_dict_contains_rejected_key() -> None:
    """Report a key that the key cast rejects as missing."""
    values: containers.LazyCastedDict[typing.Any, typing.Any] = text_keyed()
    unhashable: typing.Any = [1]

    assert 1 not in values
    assert unhashable not in values
    assert '1' in values


def test_lazy_casted_dict_get_rejected_key() -> None:
    """Return the default for a key that the key cast rejects."""
    values: containers.LazyCastedDict[typing.Any, typing.Any] = text_keyed()
    unhashable: typing.Any = [1]

    assert values.get(1) is None
    assert values.get(1, 'missing') == 'missing'
    assert values.get(unhashable, 'missing') == 'missing'
    assert values.get('1') == 10


def test_lazy_casted_dict_pop_rejected_key() -> None:
    """Keep the entry when the key cast rejects the key of ``pop``."""
    values: containers.LazyCastedDict[typing.Any, typing.Any] = text_keyed()
    unhashable: typing.Any = [1]

    popped: object = values.pop(1, 'missing')
    assert popped == 'missing'
    popped = values.pop(unhashable, 'missing')
    assert popped == 'missing'
    with pytest.raises(KeyError) as popped:
        values.pop(1)

    assert popped.value.args == (1,)
    assert raw_items(values) == {1: '10'}
    popped = values.pop('1')
    assert popped == 10


def test_lazy_casted_dict_delitem_rejected_key() -> None:
    """Keep the entry when the key cast rejects the key of ``del``."""
    values: containers.LazyCastedDict[typing.Any, typing.Any] = text_keyed()
    unhashable: typing.Any = [1]

    with pytest.raises(KeyError) as deleted:
        del values[1]
    with pytest.raises(KeyError) as unhashed:
        del values[unhashable]

    assert deleted.value.args == (1,)
    assert unhashed.value.args == (unhashable,)
    assert raw_items(values) == {1: '10'}
    del values['1']
    assert raw_items(values) == {}


class PlainLazyCastedDict(containers.LazyCastedDict[typing.Any, typing.Any]):
    """A subclass that adds nothing, so its reads take the general path."""


def read_outcome(
    read: collections.abc.Callable[..., object], *args: object
) -> object:
    """Return what a read returns, or the type and arguments of its error."""
    try:
        return ('value', read(*args))
    except (KeyError, TypeError, ValueError, ArithmeticError) as error:
        return ('error', type(error), error.args)


def lazy_read_outcomes(
    klass: type[containers.LazyCastedDict[typing.Any, typing.Any]],
    key_cast: typing.Any,
    value_cast: typing.Any,
) -> list[object]:
    """Read a dictionary of ``klass`` in every way and record the outcomes."""
    values: containers.LazyCastedDict[typing.Any, typing.Any] = klass(
        key_cast, value_cast
    )
    stored: dict[typing.Any, typing.Any] = {1: '10', '2': '20', 3: None}
    stored['x'] = 'bad'
    # The marker of a missing key is missing as a key of its own too.
    marker: object = vars(containers)['_MISSING']
    stored[marker] = 'marker'
    dict[typing.Any, typing.Any].update(values, stored)
    keys: list[object] = [1, '1', 2, '2', 3, '3', 4, 'x', 'y', 1.0, [1], None]
    keys.append(marker)
    reads: list[collections.abc.Callable[[typing.Any], object]] = [
        lambda key: key in values,
        lambda key: values[key],
        values.get,
        lambda key: values.get(key, 'default'),
    ]
    outcomes: list[object] = [
        read_outcome(read, key) for key in keys for read in reads
    ]
    outcomes.append(read_outcome(lambda: list(values.items())))
    outcomes.append(read_outcome(lambda: list(values.values())))
    return outcomes


@pytest.mark.parametrize(
    ('key_cast', 'value_cast'),
    [
        (int, int),
        (str, str),
        (None, None),
        (None, int),
        (int, None),
        (decimal_text, int),
        (float, str),
    ],
)
def test_lazy_casted_dict_reads_match_a_subclass(
    key_cast: typing.Any, value_cast: typing.Any
) -> None:
    """Read the class itself as a subclass without overrides reads it."""
    # `LazyCastedDict` reads from `dict` directly and casts inline, a
    # subclass goes through `super()` and the cast methods.
    expected: list[object] = lazy_read_outcomes(
        PlainLazyCastedDict, key_cast, value_cast
    )
    found: list[object] = lazy_read_outcomes(
        containers.LazyCastedDict, key_cast, value_cast
    )

    assert found == expected


#: A class of lazily casting dictionaries, to read through either path.
LazyClass = type[containers.LazyCastedDict[typing.Any, typing.Any]]

#: `dict` itself, to store and read an item without the casts.
DICT_BASE: type[dict[typing.Any, typing.Any]] = dict


@contextlib.contextmanager
def collector_paused() -> collections.abc.Generator[None, None, None]:
    """Keep the cycle collector from finalising objects in the block."""
    enabled: bool = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if enabled:
            gc.enable()


def finalisers_run_at_once() -> bool:
    """Tell whether an object is finalised when its last reference goes."""
    finalised: list[bool] = []

    class Probe:
        """An object that records its finalisation."""

        def __del__(self) -> None:
            """Record the finalisation."""
            finalised.append(True)

    with collector_paused():
        Probe()
        return bool(finalised)


class EntryOnFinalise:
    """An object whose finaliser stores ``'x': 10`` in a dictionary."""

    def __init__(
        self, target: containers.LazyCastedDict[typing.Any, typing.Any]
    ) -> None:
        """Remember the dictionary to write to."""
        self.target: containers.LazyCastedDict[typing.Any, typing.Any] = target

    def __del__(self) -> None:
        """Store the entry as `dict` itself does."""
        DICT_BASE.__setitem__(self.target, 'x', 10)


class SelfDroppingKeyCast(EntryOnFinalise):
    """A key cast that takes itself out of its dictionary and answers 'x'."""

    def __call__(self, key: object) -> str:
        """Initialise the dictionary again without casts."""
        type(self.target).__init__(self.target)
        return 'x'


#: The reads that cast a key and look it up, by name.
LAZY_LOOKUPS: dict[
    str,
    collections.abc.Callable[
        [containers.LazyCastedDict[typing.Any, typing.Any]], object
    ],
] = {
    'index': lambda values: values['k'],
    'in': lambda values: 'k' in values,
    'get': lambda values: values.get('k', 'default'),
}


def lookup_after_dropping_the_cast(
    klass: LazyClass, lookup: str
) -> tuple[object, dict[typing.Any, typing.Any]]:
    """Look a key up with a cast that the lookup finalises."""
    values: containers.LazyCastedDict[typing.Any, typing.Any] = klass()
    klass.__init__(values, SelfDroppingKeyCast(values))
    with collector_paused():
        outcome: object = read_outcome(LAZY_LOOKUPS[lookup], values)

    gc.collect()
    gc.collect()
    return outcome, dict(DICT_BASE.items(values))


@pytest.mark.parametrize('lookup', sorted(LAZY_LOOKUPS))
def test_lazy_casted_dict_releases_the_key_cast_before_the_lookup(
    lookup: str,
) -> None:
    """Look up the cast key after the key cast is gone, as a subclass does."""
    # A subclass calls the key cast through `_cast_lookup_key` or as an
    # attribute and drops it when the call returns. The class itself kept
    # it in a local through the lookup, so on CPython the finaliser of a
    # cast that the dictionary no longer held stored the entry only after
    # the lookup had missed it (CONT-G11-01). Without reference counting
    # the finaliser runs in `gc.collect`, after the lookup on both paths.
    seen: dict[str, object] = {
        'index': ('value', 10),
        'in': ('value', True),
        'get': ('value', 10),
    }
    missed: dict[str, object] = {
        'index': ('error', KeyError, ('x',)),
        'in': ('value', False),
        'get': ('value', 'default'),
    }
    expected: tuple[object, dict[typing.Any, typing.Any]] = (
        lookup_after_dropping_the_cast(PlainLazyCastedDict, lookup)
    )
    found: tuple[object, dict[typing.Any, typing.Any]] = (
        lookup_after_dropping_the_cast(containers.LazyCastedDict, lookup)
    )
    outcomes: dict[str, object] = seen if finalisers_run_at_once() else missed

    assert found == expected
    assert found == (outcomes[lookup], {'x': 10})


class SelfDroppingValueCast(EntryOnFinalise):
    """A value cast that takes itself out of its dictionary."""

    def __call__(self, stored: object) -> str:
        """Initialise the dictionary again without casts, keep the items."""
        type(self.target).__init__(self.target)
        return 'plain'


def first_read_with_a_dropped_cast(
    klass: LazyClass, view: str
) -> tuple[object, bool, object]:
    """Advance once with a value cast that the first read finalises."""
    values: containers.LazyCastedDict[typing.Any, typing.Any] = klass(
        None, None, {'a': 1, 'b': 2}
    )
    klass.__init__(values, None, SelfDroppingValueCast(values))
    outcome: object
    with collector_paused():
        reads: collections.abc.Iterator[typing.Any] = getattr(values, view)()
        first: object = next(reads)
        # Whether the finaliser of the cast stored its entry by now.
        stored: bool = DICT_BASE.__contains__(values, 'x')
        try:
            outcome = ('value', next(reads))
        except RuntimeError as error:
            outcome = ('error', type(error), error.args)

        del reads

    gc.collect()
    gc.collect()
    return first, stored, outcome


@pytest.mark.parametrize(
    ('view', 'first', 'second'),
    [('items', ('a', 'plain'), ('b', 2)), ('values', 'plain', 2)],
)
def test_lazy_casted_dict_iterators_keep_no_value_cast(
    view: str, first: object, second: object
) -> None:
    """Release a value cast that leaves its dictionary at the first read."""
    # The regression of CONT-G11-02 drops the cast result, while the
    # dictionary keeps the cast, so it would pass if `items` and `values`
    # kept the cast itself in a generator local across the `yield`. This
    # cast takes itself out of the dictionary, so it is finalised when its
    # call returns, on CPython, and its entry is there by the first
    # suspension, as on the general path (CONT-G12-02). Without reference
    # counting both paths yield the second item first.
    changed: object = (
        'error',
        RuntimeError,
        ('dictionary changed size during iteration',),
    )
    expected: tuple[object, bool, object] = first_read_with_a_dropped_cast(
        PlainLazyCastedDict, view
    )
    found: tuple[object, bool, object] = first_read_with_a_dropped_cast(
        containers.LazyCastedDict, view
    )
    at_once: bool = finalisers_run_at_once()

    assert found == expected
    assert found == (
        first,
        at_once,
        changed if at_once else ('value', second),
    )


class DroppingValueCast:
    """A value cast that takes itself out of its dictionary when called."""

    def __init__(
        self, target: containers.LazyCastedDict[typing.Any, typing.Any]
    ) -> None:
        """Remember the dictionary to take the cast out of."""
        self.target: containers.LazyCastedDict[typing.Any, typing.Any] = target

    def __call__(self, stored: object) -> str:
        """Initialise the dictionary again without casts, keep the items."""
        type(self.target).__init__(self.target)
        return 'plain'


@pytest.mark.parametrize('view', ['items', 'values'])
@pytest.mark.parametrize(
    'klass', [containers.LazyCastedDict, PlainLazyCastedDict]
)
def test_lazy_casted_dict_iterators_let_a_dropped_cast_go(
    klass: LazyClass, view: str
) -> None:
    """Hold no value cast in a suspended iterator, on every interpreter."""
    # The test above tells the cast apart by a finaliser that runs when the
    # last reference goes, which PyPy runs later, so there it passed for an
    # iterator that kept the cast as well (CONT-R20-PYPY-CAST-COVERAGE). A
    # weak reference to the cast is asked after a collection while the
    # iterator is suspended at its first item, before it goes on.
    values: containers.LazyCastedDict[typing.Any, typing.Any] = klass(
        None, None, {'a': 1, 'b': 2}
    )
    cast: DroppingValueCast = DroppingValueCast(values)
    klass.__init__(values, None, cast)
    reference: weakref.ref[DroppingValueCast] = weakref.ref(cast)
    del cast
    reads: collections.abc.Generator[typing.Any, None, None] = getattr(
        values, view
    )()
    first: object = next(reads)
    gc.collect()
    gc.collect()
    released: bool = reference() is None
    reads.close()

    assert first in {'plain', ('a', 'plain')}
    assert released


def read_label(item: typing.Any) -> object:
    """Label a read of `items` by its key and one of `values` by its type."""
    if type(item) is EntryOnFinalise:
        return type(item).__name__

    key: object = item[0]
    return key


def advance_after_a_dropped_read(
    klass: LazyClass, view: str
) -> tuple[object, dict[typing.Any, typing.Any]]:
    """Drop the first read of an iterator, whose finaliser adds an entry."""

    def cast(stored: object) -> EntryOnFinalise:
        return EntryOnFinalise(values)

    values: containers.LazyCastedDict[typing.Any, typing.Any] = klass(
        None, cast, {'a': 1, 'b': 2}
    )
    outcome: object
    with collector_paused():
        reads: collections.abc.Iterator[typing.Any] = getattr(values, view)()
        next(reads)
        try:
            outcome = ('value', read_label(next(reads)))
        except RuntimeError as error:
            outcome = ('error', type(error), error.args)

        del reads

    gc.collect()
    gc.collect()
    return outcome, dict(DICT_BASE.items(values))


@pytest.mark.parametrize(
    ('view', 'second'), [('items', 'b'), ('values', 'EntryOnFinalise')]
)
def test_lazy_casted_dict_iterators_keep_no_cast_value(
    view: str, second: str
) -> None:
    """Finalise a dropped read before the next advance, as a subclass does."""
    # A subclass yields what `_cast_read_value` returns and keeps neither
    # it nor the value cast. The class itself kept both in generator
    # locals across the `yield`, so on CPython the finaliser of a dropped
    # read ran only after the iterator had advanced, and the second item
    # came out before the size change was reported (CONT-G11-02). Without
    # reference counting both paths yield the second item.
    changed: object = (
        'error',
        RuntimeError,
        ('dictionary changed size during iteration',),
    )
    expected: tuple[object, dict[typing.Any, typing.Any]] = (
        advance_after_a_dropped_read(PlainLazyCastedDict, view)
    )
    found: tuple[object, dict[typing.Any, typing.Any]] = (
        advance_after_a_dropped_read(containers.LazyCastedDict, view)
    )
    outcome: object = (
        changed if finalisers_run_at_once() else ('value', second)
    )

    assert found == expected
    assert found == (outcome, {'a': 1, 'b': 2, 'x': 10})


class ReadingMixin(dict[typing.Any, typing.Any]):
    """A dict base whose reads mark what they return."""

    def __getitem__(self, key: typing.Any) -> typing.Any:
        """Read the stored value and mark it."""
        return ('mixin', super().__getitem__(key))

    def __contains__(self, key: object) -> bool:
        """Answer the opposite of `dict`."""
        return not super().__contains__(key)

    def get(
        self, key: typing.Any, default: typing.Any = None, /
    ) -> typing.Any:
        """Read the stored value or the default and mark it."""
        return ('mixin', super().get(key, default))


def mark_read(self: object, value: object) -> object:
    """Mark a value instead of casting it."""
    return ('switched', value)


#: A layout-compatible subclass with a read hook and a reading base. It is
#: made with `type`, because its bases type `items` and `values` apart.
SwitchedLazyCastedDict: type = type(
    'SwitchedLazyCastedDict',
    (containers.LazyCastedDict, ReadingMixin),
    {'_cast_read_value': mark_read},
)


def switch_class(
    values: containers.LazyCastedDict[typing.Any, typing.Any],
) -> None:
    """Make a dictionary a `SwitchedLazyCastedDict`."""
    values.__class__ = SwitchedLazyCastedDict


class SwitchingKey:
    """A key equal to ``'k'`` whose hash switches the class of a dictionary."""

    def __init__(
        self, target: containers.LazyCastedDict[typing.Any, typing.Any]
    ) -> None:
        """Remember the dictionary to switch."""
        self.target: containers.LazyCastedDict[typing.Any, typing.Any] = target

    def __hash__(self) -> int:
        """Switch the class and hash as ``'k'``."""
        switch_class(self.target)
        return hash('k')

    def __eq__(self, other: object) -> bool:
        """Equal ``'k'``."""
        return other == 'k'


def lookup_after_a_switch(
    klass: LazyClass, switch: str, lookup: str
) -> object:
    """Look ``'k'`` up while a key cast or a key hash switches the class."""
    values: containers.LazyCastedDict[typing.Any, typing.Any] = klass(
        None, str, {'k': 1}
    )
    key: object = 'k'
    if switch == 'cast':

        def cast(key: object) -> object:
            switch_class(values)
            return key

        klass.__init__(values, cast, str)
    else:
        key = SwitchingKey(values)

    reads: dict[str, collections.abc.Callable[[], object]] = {
        'index': lambda: values[key],
        'in': lambda: key in values,
        'get': lambda: values.get(key),
    }
    return read_outcome(reads[lookup])


@pytest.mark.parametrize(
    ('switch', 'lookup', 'outcome'),
    [
        ('cast', 'index', ('value', ('switched', ('mixin', 1)))),
        ('cast', 'in', ('value', False)),
        ('cast', 'get', ('value', ('switched', ('mixin', 1)))),
        ('hash', 'index', ('value', '1')),
        ('hash', 'in', ('value', True)),
        ('hash', 'get', ('value', ('switched', 1))),
    ],
)
def test_lazy_casted_dict_lookups_follow_a_class_switch(
    switch: str, lookup: str, outcome: object
) -> None:
    """Dispatch on the class a callback leaves, as a subclass does."""
    # A subclass resolves `super()` and `_cast_read_value` where the
    # general path reaches them, so a key cast or a key hash that assigns
    # `__class__` decides which methods finish the read. The class itself
    # checked its type only on entry and finished the read inline
    # (CONT-G11-03). `[k]` binds `_cast_read_value` before the lookup, so
    # a switch in the hash leaves it inline, while `get` reads it after.
    expected: object = lookup_after_a_switch(
        PlainLazyCastedDict, switch, lookup
    )
    found: object = lookup_after_a_switch(
        containers.LazyCastedDict, switch, lookup
    )

    assert found == expected
    assert found == outcome


class OtherPlainLazyCastedDict(
    containers.LazyCastedDict[typing.Any, typing.Any]
):
    """A second subclass without overrides, for a switch between two."""


def index_after_a_switch_to(target: LazyClass) -> object:
    """Read ``'k'`` while the key cast switches a subclass to ``target``."""
    # Typed as `Any`, because the type checkers refuse the assignment of
    # another class to `__class__`.
    values: typing.Any = PlainLazyCastedDict(None, str, {'k': 1})

    def cast(key: object) -> object:
        values.__class__ = target
        return key

    def mark(value: object) -> object:
        return ('instance', value)

    PlainLazyCastedDict.__init__(values, cast, str)
    vars(values)['_cast_read_value'] = mark
    return read_outcome(lambda: values['k'])


def test_lazy_casted_dict_index_follows_a_switch_to_the_class() -> None:
    """Keep the general path for a read that started on a subclass."""
    # A read that started on a subclass reaches `_cast_read_value` after
    # the key cast, through the instance hook. The check after the cast
    # alone sent a switch to `LazyCastedDict` inline, which skipped that
    # hook (CONT-G12-01). 9535f63 took the general path here.
    expected: object = index_after_a_switch_to(OtherPlainLazyCastedDict)
    found: object = index_after_a_switch_to(containers.LazyCastedDict)

    assert found == expected
    assert found == ('value', ('instance', 1))


def iterate_after_a_switch(
    klass: LazyClass, view: str, switch: str
) -> list[object]:
    """Iterate while the consumer or the value cast switches the class."""
    values: containers.LazyCastedDict[typing.Any, typing.Any] = klass(
        None, str, {'a': 1, 'b': 2}
    )
    if switch == 'cast':

        def cast(stored: object) -> str:
            switch_class(values)
            return str(stored)

        klass.__init__(values, None, cast)

    reads: collections.abc.Iterator[object] = getattr(values, view)()
    first: object = next(reads)
    switch_class(values)
    return [first, *reads]


@pytest.mark.parametrize(
    ('view', 'reads'),
    [
        ('items', [('a', '1'), ('b', ('switched', 2))]),
        ('values', ['1', ('switched', 2)]),
    ],
)
@pytest.mark.parametrize('switch', ['consumer', 'cast'])
def test_lazy_casted_dict_iterators_follow_a_class_switch(
    view: str, reads: list[object], switch: str
) -> None:
    """Read each later item through the class it has by then."""
    # The general path resolves `_cast_read_value` per item. The class
    # itself decided once, on the first advance, and cast every later
    # item inline (CONT-G11-03).
    expected: list[object] = iterate_after_a_switch(
        PlainLazyCastedDict, view, switch
    )
    found: list[object] = iterate_after_a_switch(
        containers.LazyCastedDict, view, switch
    )

    assert found == expected
    assert found == reads


def create_dict(slotted: typing.Any) -> typing.Any:
    """Create a casted dict of the given class with one item."""
    return slotted(int, int, {'1': '2'})


def copy_dict(values: typing.Any) -> typing.Any:
    """Copy a casted dict with its own ``copy``."""
    return values.copy()


def create_deque(slotted: typing.Any) -> typing.Any:
    """Create a deque of the given class with three items."""
    return slotted(range(3))


def slice_deque(values: typing.Any) -> typing.Any:
    """Copy a deque with a slice of everything."""
    return values[:]


#: Creates or copies an instance of a class with slots.
SlotStep = collections.abc.Callable[[typing.Any], typing.Any]

#: The two users of the attribute copy: ``CastedDict.copy`` and a slice of a
#: ``SliceableDeque``, each with the class to derive from.
SLOT_COPIERS: tuple[tuple[type, SlotStep, SlotStep], ...] = (
    (containers.CastedDict, create_dict, copy_dict),
    (containers.SliceableDeque, create_deque, slice_deque),
)


@pytest.mark.parametrize(
    'base,create,copier', SLOT_COPIERS, ids=['CastedDict', 'SliceableDeque']
)
def test_copy_slots_declared_by_an_iterator(
    base: type, create: SlotStep, copier: SlotStep
) -> None:
    """Copy a slot whose declaration cannot be read a second time."""
    slotted: type = type('Slotted', (base,), {'__slots__': iter(('tag',))})
    values: typing.Any = create(slotted)
    unset: typing.Any = copier(values)
    values.tag = 'spam'
    copied: typing.Any = copier(values)

    assert list(vars(slotted)['__slots__']) == []
    assert copied.tag == 'spam'
    assert not hasattr(unset, 'tag')
    assert list(copied) == list(values)
    assert type(copied) is slotted


@pytest.mark.parametrize(
    'base,create,copier', SLOT_COPIERS, ids=['CastedDict', 'SliceableDeque']
)
def test_copy_slot_shadowed_by_a_subclass(
    base: type, create: SlotStep, copier: SlotStep
) -> None:
    """Copy a slot of a parent that a subclass declares again."""
    parent: type = type('Parent', (base,), {'__slots__': ('tag', 'unset')})
    child: type = type('Child', (parent,), {'__slots__': ('tag', 'unset')})
    hidden: typing.Any = vars(parent)['tag']
    hidden_unset: typing.Any = vars(parent)['unset']
    values: typing.Any = create(child)
    values.tag = 'child'
    hidden.__set__(values, 'parent')
    copied: typing.Any = copier(values)

    assert copied.tag == 'child'
    assert hidden.__get__(copied, child) == 'parent'
    assert not hasattr(copied, 'unset')
    with pytest.raises(AttributeError):
        hidden_unset.__get__(copied, child)
    assert list(copied) == list(values)
    assert type(copied) is child


class FixedIndex:
    """An index that returns a given integer or raises a given error."""

    def __init__(self, result: int | Exception) -> None:
        """Store what ``__index__`` returns or raises."""
        self.result: int | Exception = result
        self.uses: int = 0

    def __index__(self) -> int:
        """Return the integer or raise the error."""
        self.uses += 1
        if isinstance(self.result, Exception):
            raise self.result

        return self.result


def test_sliceable_deque_index_that_raises_overflow() -> None:
    """Pass on an ``OverflowError`` that ``__index__`` itself raises."""
    values: containers.SliceableDeque[int] = containers.SliceableDeque([1])
    error: OverflowError = OverflowError('spam')
    index: typing.Any = FixedIndex(error)
    with pytest.raises(OverflowError) as raised:
        operator.getitem(values, index)

    assert raised.value is error
    assert index.uses == 1


class OverflowingDeque(collections.deque[int]):
    """A plain deque base whose lookup of an item raises `OverflowError`."""

    @functools.cached_property
    def error(self) -> OverflowError:
        """The error that every lookup raises, one per deque."""
        return OverflowError('base lookup')

    def __getitem__(self, index: typing.Any) -> typing.Any:
        """Raise the stored error."""
        raise self.error


class OverflowingAfterSliceableDeque(
    containers.SliceableDeque[int], OverflowingDeque
):
    """A sliceable deque with a deque base after it that overflows."""


@pytest.mark.parametrize(
    'index', [0, -1, slice(None, 1), slice(0, 2), slice(None, None, -1)]
)
def test_sliceable_deque_passes_on_the_overflow_of_a_deque_base(
    index: typing.Any,
) -> None:
    """Translate only the overflow of `collections.deque` itself."""
    # Every `OverflowError` of the lookup became an `IndexError` for an
    # index, while a slice passed on the same error of the same base.
    values: OverflowingAfterSliceableDeque = OverflowingAfterSliceableDeque(
        [1, 2, 3]
    )
    with pytest.raises(OverflowError) as raised:
        operator.getitem(values, index)

    assert raised.value is values.error


@pytest.mark.parametrize('position', [2**70, -(2**70)])
def test_sliceable_deque_index_object_beyond_index_size(position: int) -> None:
    """Raise ``IndexError`` for an ``__index__`` result that is too large."""
    values: containers.SliceableDeque[int] = containers.SliceableDeque([1])
    plain: collections.deque[int] = collections.deque([1])
    index: typing.Any = FixedIndex(position)
    # CPython raises ``IndexError`` here and PyPy ``OverflowError``. The
    # message names the type of the index, which is read as an integer.
    with pytest.raises((IndexError, OverflowError)) as expected:
        operator.getitem(plain, position)
    with pytest.raises(IndexError) as raised:
        operator.getitem(values, index)

    assert str(raised.value) == str(expected.value)
    assert index.uses == 1
    first: int = values[FixedIndex(0)]
    last: int = values[FixedIndex(-1)]
    assert first == last == 1


@pytest.mark.parametrize('index', ['a', 1.0, None, [0]])
def test_sliceable_deque_index_needs_an_integer(index: typing.Any) -> None:
    """Keep the ``TypeError`` of 4.2.2 for an index that is no integer."""
    values: containers.SliceableDeque[int] = containers.SliceableDeque([1])
    with pytest.raises(TypeError) as expected:
        operator.index(index)
    with pytest.raises(TypeError) as raised:
        operator.getitem(values, index)

    assert str(raised.value) == str(expected.value)


class AlwaysEqual:
    """An object that claims to be equal to everything."""

    def __eq__(self, other: object) -> bool:
        """Compare equal to any object."""
        return True

    def __hash__(self) -> int:
        """Hash like the policy it pretends to be."""
        return hash('ignore')


class LoudPolicy(str):
    """A string that compares equal to every other string."""

    __slots__ = ()

    def __eq__(self, other: object) -> bool:
        """Compare equal to any string."""
        return isinstance(other, str)

    def __hash__(self) -> int:
        """Hash like the text."""
        return str.__hash__(self)


def test_unique_list_on_duplicate_needs_a_string() -> None:
    """Refuse a policy that only claims to equal one of the literals."""
    policy: typing.Any = AlwaysEqual()
    with pytest.raises(ValueError, match="on_duplicate must be 'ignore'"):
        containers.UniqueList(1, 2, on_duplicate=policy)

    loud: typing.Any = LoudPolicy('bogus')
    with pytest.raises(ValueError, match="got 'bogus'"):
        containers.UniqueList(1, 2, on_duplicate=loud)


@pytest.mark.parametrize('literal', ['ignore', 'raise'])
def test_unique_list_on_duplicate_is_stored_as_the_literal(
    literal: containers.OnDuplicate,
) -> None:
    """Store the plain literal for a string subclass with that text."""
    policy: typing.Any = LoudPolicy(literal)
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, on_duplicate=policy
    )

    assert type(values.on_duplicate) is str
    assert values.on_duplicate == literal
    if literal == 'raise':
        with pytest.raises(ValueError, match='Duplicate value: 1'):
            values.append(1)
    else:
        values.append(1)
        with pytest.raises(RuntimeError, match='ignore mode'):
            values[0:1] = [7]

    assert values == [1, 2]


@pytest.mark.parametrize(
    'dict_type', [containers.CastedDict, containers.LazyCastedDict]
)
def test_casted_dict_union_raises_cast_errors_of_other(
    dict_type: CastedDictType,
) -> None:
    """Raise from the casts for a right operand that goes through them."""
    values: containers.CastedDictBase[int, int] = dict_type(int, int)
    values['1'] = '2'
    before: dict[int, typing.Any] = raw_items(values)
    other: dict[typing.Any, typing.Any] = {'spam': '2'}
    with pytest.raises(ValueError):
        values.update(other)
    merged: dict[typing.Any, typing.Any] = {}
    with pytest.raises(ValueError):
        merged = values | other

    assert merged == {}
    assert raw_items(values) == before


class DroppingIndex:
    """An index that removes the first item of a deque when it is read."""

    def __init__(self, values: collections.deque[int], result: int) -> None:
        """Store the deque to change and the integer to return."""
        self.values: collections.deque[int] = values
        self.result: int = result
        self.uses: int = 0

    def __index__(self) -> int:
        """Remove the first item and return the integer."""
        self.uses += 1
        self.values.popleft()
        return self.result


@pytest.mark.parametrize(
    'parts,changing',
    [
        ((-1, None, None), 0),
        ((4, None, -1), 0),
        ((None, 4, None), 1),
        ((None, -1, None), 1),
        ((None, None, -1), 2),
        ((None, None, 2), 2),
        ((None, None, -(2**100)), 2),
    ],
)
def test_sliceable_deque_slice_index_that_changes_the_deque(
    parts: tuple[int | None, int | None, int | None], changing: int
) -> None:
    """Slice the deque as it is after the parts of the slice were read."""
    values: containers.SliceableDeque[int] = containers.SliceableDeque(
        range(6)
    )
    index: typing.Any = DroppingIndex(
        values, typing.cast(int, parts[changing])
    )
    given: list[typing.Any] = list(parts)
    given[changing] = index
    part: containers.SliceableDeque[int] = values[slice(*given)]

    assert index.uses == 1
    assert list(values) == [1, 2, 3, 4, 5]
    assert list(part) == [1, 2, 3, 4, 5][slice(*parts)]


class VisibleDeque(containers.SliceableDeque[int]):
    """A deque that hides its negative items from iteration."""

    def __iter__(self) -> collections.abc.Iterator[int]:
        """Iterate over the items that are not negative."""
        return (value for value in super().__iter__() if value >= 0)


@pytest.mark.parametrize('set_type', [set, frozenset])
def test_sliceable_deque_eq_set_with_own_iter(
    set_type: type[collections.abc.Set[int]],
) -> None:
    """Compare the items that the ``__iter__`` of a subclass shows."""
    constructor: typing.Any = set_type
    values: VisibleDeque = VisibleDeque([-1, 1, 2])
    repeated: VisibleDeque = VisibleDeque([-1, 1, 1])
    hidden: VisibleDeque = VisibleDeque([-1, -2])

    assert (values == constructor({1, 2})) is True
    assert (values != constructor({1, 2})) is False
    assert (values == constructor({-1, 1, 2})) is False
    assert (repeated == constructor({1})) is False
    assert (hidden == constructor()) is True
    assert values == [1, 2]
    assert values == (1, 2)


class RecordingIndex:
    """An index that records its name when it is read."""

    def __init__(self, name: str, result: int, events: list[str]) -> None:
        """Store the name, the integer to return and where to record."""
        self.name: str = name
        self.result: int = result
        self.events: list[str] = events

    def __index__(self) -> int:
        """Record the name and return the integer."""
        self.events.append(self.name)
        return self.result


def recording_slice(step: int, events: list[str]) -> slice:
    """Return a slice of ``0:1`` whose three parts record their reads."""
    return slice(
        RecordingIndex('start', 0, events),
        RecordingIndex('stop', 1, events),
        RecordingIndex('step', step, events),
    )


def test_slice_zero_step_is_refused_before_start_and_stop() -> None:
    """Refuse a zero step right after reading it, as a list does."""
    plain: list[int] = [1, 2, 3]
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    queue: containers.SliceableDeque[int] = containers.SliceableDeque(plain)
    text: typing.Any = 'a'
    zero: typing.Any = False
    twice_bad: slice = slice(text, None, zero)
    events: list[str] = []

    with pytest.raises(ValueError):
        plain[recording_slice(0, events)] = [9]
    assert events == ['step']
    with pytest.raises(ValueError):
        plain[twice_bad] = [9]

    events.clear()
    with pytest.raises(ValueError):
        values[recording_slice(0, events)] = [9]
    assert events == ['step']
    with pytest.raises(ValueError):
        values[twice_bad] = [9]

    events.clear()
    with pytest.raises(ValueError):
        operator.getitem(queue, recording_slice(0, events))
    assert events == ['step']
    with pytest.raises(ValueError):
        operator.getitem(queue, twice_bad)

    assert values == plain == [1, 2, 3]


def test_slice_parts_are_read_in_the_order_of_a_list() -> None:
    """Read the step, the start and the stop once, in that order."""
    plain: list[int] = [1, 2, 3]
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    queue: containers.SliceableDeque[int] = containers.SliceableDeque(plain)
    order: list[str] = ['step', 'start', 'stop']
    plain_events: list[str] = []
    queue_events: list[str] = []
    values_events: list[str] = []

    plain_part: list[int] = plain[recording_slice(1, plain_events)]
    assert plain_part == [1]
    assert plain_events == order
    queue_part: containers.SliceableDeque[int] = queue[
        recording_slice(1, queue_events)
    ]
    assert list(queue_part) == [1]
    assert queue_events == order
    values[recording_slice(1, values_events)] = [7]
    assert values_events == order
    assert values == [7, 2, 3]


@pytest.mark.parametrize(
    'bad',
    [
        slice('a', None),
        slice(None, 1.5),
        slice(None, None, 'a'),
        slice(None, None, 0),
        slice(None, None, False),
    ],
)
def test_slice_errors_are_raised_by_a_list(
    bad: slice, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Let a list refuse a slice, whatever the interpreter calls the error."""
    refused: list[slice] = []

    class RefusalError(Exception):
        """Stands in for the error of an interpreter."""

    def refuse(container: object, index: typing.Any) -> typing.NoReturn:
        """Refuse a slice the way a list of another interpreter could."""
        assert container == []
        refused.append(index)
        raise RefusalError

    monkeypatch.setattr(operator, 'getitem', refuse)
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    queue: containers.SliceableDeque[int] = containers.SliceableDeque(values)

    with pytest.raises(RefusalError):
        values[bad] = [9]
    with pytest.raises(RefusalError):
        queue.__getitem__(bad)

    assert len(refused) == 2
    assert values == [1, 2, 3]


class AppendingFlag:
    """A ``reverse`` argument that appends to a list when it is read.

    The interpreter reads ``reverse`` through ``__bool__`` or through
    ``__index__``, depending on its version, so both do the same.
    """

    def __init__(
        self, values: containers.UniqueList[int], error: Exception | None
    ) -> None:
        """Store the list to append to and the error to raise, if any."""
        self.values: containers.UniqueList[int] = values
        self.error: Exception | None = error
        self.uses: int = 0

    def read(self) -> None:
        """Append 99 and raise the error when there is one."""
        self.uses += 1
        self.values.append(99)
        if self.error is not None:
            raise self.error

    def __bool__(self) -> bool:
        """Append and ask for an ascending sort."""
        self.read()
        return False

    def __index__(self) -> int:
        """Append and ask for an ascending sort."""
        self.read()
        return 0


def test_unique_list_sort_reverse_that_appends() -> None:
    """Keep what reading ``reverse`` appended, in the list and as a member."""
    values: containers.UniqueList[int] = containers.UniqueList(
        3, 1, 2, on_duplicate='raise'
    )
    flag: typing.Any = AppendingFlag(values, None)
    values.sort(reverse=flag)

    assert flag.uses == 1
    assert values == [1, 2, 3, 99]
    assert sorted(vars(values)['_set']) == [1, 2, 3, 99]
    with pytest.raises(ValueError, match='Duplicate value: 99'):
        values.append(99)


def test_unique_list_sort_reverse_that_appends_and_raises() -> None:
    """Keep the membership in step when reading ``reverse`` fails."""
    values: containers.UniqueList[int] = containers.UniqueList(
        3, 1, 2, on_duplicate='raise'
    )
    error: Exception = RuntimeError('spam')
    flag: typing.Any = AppendingFlag(values, error)
    with pytest.raises(RuntimeError) as raised:
        values.sort(reverse=flag)

    assert raised.value is error
    assert flag.uses == 1
    assert values == [3, 1, 2, 99]
    assert sorted(vars(values)['_set']) == [1, 2, 3, 99]
    with pytest.raises(ValueError, match='Duplicate value: 99'):
        values.append(99)


@pytest.mark.parametrize('reverse', [True, False, 1, 0])
def test_unique_list_sort_reverse(reverse: typing.Any) -> None:
    """Sort in the direction that a list sorts in for the same argument."""
    values: containers.UniqueList[int] = containers.UniqueList(
        3, 1, 2, on_duplicate='raise'
    )
    plain: list[int] = [3, 1, 2]
    values.sort(reverse=reverse)
    plain.sort(reverse=reverse)

    assert values == plain
    assert sorted(vars(values)['_set']) == [1, 2, 3]


class IteratingCastedDict(containers.CastedDict[typing.Any, typing.Any]):
    """A casted dict that iterates and looks up in its own way.

    CPython reads such a dict through ``keys`` and ``__getitem__`` when it
    copies or updates from it, so a read of the storage has to avoid both.
    """

    def __iter__(self) -> collections.abc.Iterator[typing.Any]:
        """Iterate over a snapshot of the keys."""
        return iter(list(super().__iter__()))

    def __getitem__(self, key: typing.Any) -> typing.Any:
        """Return ten times the stored value."""
        return 10 * super().__getitem__(key)


@pytest.mark.parametrize(
    'dict_type', [containers.CastedDict, containers.LazyCastedDict]
)
def test_casted_dict_copy_keeps_key_with_broken_hash(
    dict_type: CastedDictType,
) -> None:
    """Copy a key whose hash broke after it was stored, without hashing."""
    base: type[dict[typing.Any, typing.Any]] = dict
    key: BrokenHash = BrokenHash()
    values: containers.CastedDictBase[typing.Any, typing.Any] = dict_type()
    values[key] = 1
    values[2] = 3
    key.broken = True

    copied: containers.CastedDictBase[typing.Any, typing.Any] = values.copy()
    merged: dict[typing.Any, typing.Any] = values | {}

    assert type(copied) is type(merged) is dict_type
    stored: list[tuple[typing.Any, typing.Any]]
    for stored in (list(base.items(copied)), list(base.items(merged))):
        assert len(stored) == 2
        assert stored[0][0] is key
        assert stored[0][1] == 1
        assert stored[1] == (2, 3)


def test_casted_dict_copy_with_own_iter_hashes_keys_again() -> None:
    """Read a subclass with its own ``__iter__`` item by item."""
    base: type[dict[typing.Any, typing.Any]] = dict
    key: BrokenHash = BrokenHash()
    values: IteratingCastedDict = IteratingCastedDict()
    values[key] = 1
    values[2] = 3

    # The stored values, not the tenfold ones of the own ``__getitem__``.
    copied: IteratingCastedDict = values.copy()
    assert type(copied) is IteratingCastedDict
    assert list(base.items(copied)) == [(key, 1), (2, 3)]

    key.broken = True
    with pytest.raises(ValueError) as raised:
        values.copy()

    assert raised.value.args == ('broken hash',)
    assert len(values) == 2


def test_casted_dict_eq_reads_stored_items_of_a_subclass() -> None:
    """Compare and merge the stored pairs, not those of a subclass read."""
    base: type[dict[typing.Any, typing.Any]] = dict
    values: IteratingCastedDict = IteratingCastedDict(int, int)
    values['1'] = '2'
    stored: dict[int, int] = {1: 2}
    tenfold: dict[int, int] = {1: 20}
    twin: IteratingCastedDict = values.copy()
    plain: dict[int, int] = {}
    merged: dict[int, int] = plain | values

    assert values[1] == 20
    assert list(base.items(values)) == [(1, 2)]
    equal: typing.Any
    for equal in (stored, twin, containers.CastedDict(int, int, stored)):
        assert (values == equal) is True
        assert (equal == values) is True
        assert (values != equal) is False
        assert (equal != values) is False
    assert (values == tenfold) is False
    assert (tenfold == values) is False
    assert (values != tenfold) is True
    assert type(merged) is dict
    assert merged == stored
    assert {1: 0, 3: 4} | values == {1: 2, 3: 4}


@pytest.mark.parametrize(
    'make',
    [containers.CastedDict, IteratingCastedDict],
    ids=['CastedDict', 'IteratingCastedDict'],
)
def test_casted_dict_eq_with_a_key_that_can_no_longer_be_hashed(
    make: collections.abc.Callable[[], containers.CastedDict[typing.Any, int]],
) -> None:
    """Compare the stored entries as two plain dicts compare, as in 4.2.2."""
    # The comparison copied the eager dict first, which hashed every key
    # again for a class with its own `__iter__` and raised. CPython finds
    # the entries of a dict by their stored hashes and compares them. PyPy
    # hashes the keys again and raises for two plain dicts as well.
    key: BrokenHash = BrokenHash()
    values: containers.CastedDict[typing.Any, int] = make()
    values[key] = 1
    plain: dict[typing.Any, int] = {key: 1}
    reference: dict[typing.Any, int] = {key: 1}
    other: dict[typing.Any, int] = {key: 2}
    key.broken = True

    def outcome(compare: collections.abc.Callable[[], bool]) -> object:
        """Return the result of a comparison, or the error it raised."""
        try:
            return compare()
        except ValueError as error:
            return error.args

    assert outcome(lambda: reference == plain) in (True, ('broken hash',))
    assert outcome(lambda: values == plain) == outcome(
        lambda: reference == plain
    )
    assert outcome(lambda: plain == values) == outcome(
        lambda: plain == reference
    )
    assert outcome(lambda: values != plain) == outcome(
        lambda: reference != plain
    )
    assert outcome(lambda: values == other) == outcome(
        lambda: reference == other
    )
    assert outcome(lambda: other == values) == outcome(
        lambda: other == reference
    )
    same: typing.Any = values
    same_reference: typing.Any = reference
    assert outcome(lambda: values == same) == outcome(
        lambda: reference == same_reference
    )


def test_casted_dict_eq_with_a_mapping_that_is_no_dict() -> None:
    """Leave the comparison with a mapping that is no ``dict`` to it."""
    # The comparison of `dict` returns NotImplemented for such a mapping, as
    # it did for a `CastedDict` in 4.2.2, and the mapping compares itself.
    values: containers.CastedDict[int, int] = containers.CastedDict(int, int)
    values['1'] = '2'
    other: typing.Any
    for other in (collections.UserDict({1: 2}), collections.ChainMap({1: 2})):
        assert values.__eq__(other) is NotImplemented
        assert (values == other) is True
        assert (other == values) is True
        assert (values != other) is False
        assert (other != values) is False

    different: collections.UserDict[int, int] = collections.UserDict({1: 3})
    assert (values == different) is False
    assert (different == values) is False
    assert (values != different) is True


@pytest.mark.parametrize(
    'dict_type', [containers.CastedDict, containers.LazyCastedDict]
)
def test_casted_dict_equals_itself_with_nan(dict_type: CastedDictType) -> None:
    """Keep a dict equal to itself when a cast returns a NaN."""
    calls: list[str] = []

    def number(value: str) -> float:
        """Cast to a float and record the call."""
        calls.append(value)
        return float(value)

    values: containers.CastedDictBase[str, typing.Any] = dict_type(
        None, number
    )
    values['x'] = 'nan'
    values['y'] = '1'
    same: typing.Any = values
    lazy: bool = dict_type is containers.LazyCastedDict

    calls.clear()
    assert (values == same) is True
    # One read of the two values for the lazy dict. The eager dict cast
    # them when they were stored.
    assert calls == ['nan', '1'] * lazy
    assert (values != same) is False


class NeverEqual:
    """A value that is not equal to anything, itself included."""

    def __eq__(self, other: object) -> bool:
        """Deny every equality."""
        return False

    def __hash__(self) -> int:
        """Stay hashable next to the ``__eq__`` above."""
        return 0


def never_equal(value: object) -> NeverEqual:
    """Return a new value for every read, as a cast."""
    return NeverEqual()


@pytest.mark.parametrize(
    'dict_type', [containers.CastedDict, containers.LazyCastedDict]
)
def test_casted_dict_equals_itself_by_identity(
    dict_type: CastedDictType,
) -> None:
    """Compare the values of one read of a dict with themselves."""
    values: containers.CastedDictBase[str, typing.Any] = dict_type(
        None, never_equal
    )
    values['x'] = 'spam'
    twin: containers.CastedDictBase[str, typing.Any] = values.copy()
    same: typing.Any = values
    lazy: bool = dict_type is containers.LazyCastedDict

    assert (values == same) is True
    assert (values != same) is False
    # Another dict is read on its own, which gives the lazy dict another
    # object. The copy of the eager dict stores the same object.
    assert (values == twin) is not lazy
    assert (values != twin) is lazy


def test_lazy_casted_dict_compared_with_itself_raises_cast_errors() -> None:
    """Read the values of a dict that is compared with itself."""
    lazy: containers.LazyCastedDict[int, typing.Any] = (
        containers.LazyCastedDict(int, int)
    )
    lazy['1'] = 'spam'
    same: typing.Any = lazy
    equal: bool = True
    unequal: bool = False

    with pytest.raises(ValueError):
        equal = lazy == same
    with pytest.raises(ValueError):
        unequal = lazy != same
    assert equal
    assert not unequal


def test_lazy_casted_dict_pop_keeps_same_object_stored_again() -> None:
    """Keep an entry that a cast stored again with the same object."""
    values: containers.LazyCastedDict[typing.Any, typing.Any]

    def restoring(value: str) -> int:
        """Remove every entry and store the same object under key 1."""
        values.clear()
        values['1'] = value
        return int(value)

    values = lazy_with_cast(restoring)
    stored: str = raw_items(values)[1]

    # `pop` removes the item before the cast, so the entry that the cast
    # stores again is a new one and stays (CONT-R5-03).
    popped: object = values.pop('1')
    assert popped == 10
    assert raw_items(values) == {1: stored}

    # `popitem` removes the item before the cast as well (CONT-R4-01).
    values.clear()
    values.update({'2': '20', '1': stored})
    popped = values.popitem()
    assert popped == (1, 10)
    assert raw_items(values) == {1: stored}


class SteppingIndex:
    """An index that returns the next position every time it is read."""

    def __init__(self) -> None:
        """Start without any use."""
        self.uses: int = 0

    def __index__(self) -> int:
        """Return 0 the first time, 1 the second time and so on."""
        self.uses += 1
        return self.uses - 1


class ChangingIndex:
    """An index that changes a list when it is read."""

    def __init__(
        self,
        change: collections.abc.Callable[[], object],
        result: int | Exception,
    ) -> None:
        """Store what to call and the position to return or error to raise."""
        self.change: collections.abc.Callable[[], object] = change
        self.result: int | Exception = result
        self.uses: int = 0

    def __index__(self) -> int:
        """Change the list, then return the position or raise the error."""
        self.uses += 1
        self.change()
        if isinstance(self.result, Exception):
            raise self.result

        return self.result


def assert_in_step(
    values: containers.UniqueList[int], expected: list[int]
) -> None:
    """Check the items, their membership and that a new value is taken."""
    assert list(values) == expected
    assert sorted(vars(values)['_set']) == sorted(expected)
    item: int
    for item in expected:
        with pytest.raises(ValueError, match=f'Duplicate value: {item}'):
            values.append(item)

    values.append(1000)
    assert list(values) == [*expected, 1000]
    popped: object = values.pop()
    assert popped == 1000


def test_unique_list_assignment_reads_the_index_once() -> None:
    """Replace the item that was looked up, not the one after it."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    index: typing.Any = SteppingIndex()
    values[index] = 9

    assert index.uses == 1
    assert_in_step(values, [9, 2, 3])
    values.append(1)
    assert_in_step(values, [9, 2, 3, 1])


def test_unique_list_deletion_reads_the_index_once() -> None:
    """Delete the item that was looked up, not the one after it."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    index: typing.Any = SteppingIndex()
    del values[index]

    assert index.uses == 1
    assert_in_step(values, [2, 3])
    values.append(1)
    assert_in_step(values, [2, 3, 1])


@pytest.mark.parametrize(
    'part,expected',
    [('start', [5]), ('stop', [1, 2, 3, 4, 5]), ('step', [1, 2, 3, 4, 5])],
)
def test_unique_list_slice_deletion_reads_each_part_once(
    part: str, expected: list[int]
) -> None:
    """Delete the items of the slice that was looked up."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, 4, 5, on_duplicate='raise'
    )
    plain: list[int] = [1, 2, 3, 4, 5]
    index: typing.Any = SteppingIndex()
    parts: dict[str, typing.Any] = {'start': None, 'stop': 4, 'step': None}
    parts[part] = index
    bounds: slice = slice(parts['start'], parts['stop'], parts['step'])
    if part == 'step':
        # A list refuses the zero step of the first read.
        with pytest.raises(ValueError):
            del plain[slice(None, 4, 0)]
        with pytest.raises(ValueError):
            del values[bounds]
    else:
        del values[bounds]

    assert index.uses == 1
    assert_in_step(values, expected)


class HiddenIndexMeta(type):
    """A metaclass that hides `__index__` from attribute lookup."""

    def __getattribute__(cls, name: str) -> typing.Any:
        """Report `__index__` as missing, look anything else up."""
        if name == '__index__':
            raise AttributeError(name)

        return super().__getattribute__(name)


class HiddenSteppingIndex(SteppingIndex, metaclass=HiddenIndexMeta):
    """A stepping index whose class hides `__index__` from `hasattr`."""


#: Writes to ``UniqueList(1, 2, 3)`` with an index or a slice part that is
#: 0 when it is read once, and what they leave.
HIDDEN_INDEX_WRITES: dict[
    str,
    tuple[
        collections.abc.Callable[
            [containers.UniqueList[int], typing.Any], object
        ],
        list[int],
    ],
] = {
    'assign': (lambda values, index: values.__setitem__(index, 9), [9, 2, 3]),
    'delete': (lambda values, index: values.__delitem__(index), [2, 3]),
    'pop': (lambda values, index: values.pop(index), [2, 3]),
    'insert': (lambda values, index: values.insert(index, 9), [9, 1, 2, 3]),
    'assign slice': (
        lambda values, index: values.__setitem__(slice(index, 2), [7]),
        [7, 3],
    ),
    'delete slice': (
        lambda values, index: values.__delitem__(slice(index, 2)),
        [3],
    ),
}


@pytest.mark.parametrize('write', HIDDEN_INDEX_WRITES)
def test_unique_list_reads_a_hidden_index_once(write: str) -> None:
    """Read an index once when its class hides `__index__` from lookup."""
    # The index was probed with `hasattr` on its class. A metaclass that
    # hides the method made the list read it twice, for its lookup and for
    # its write, which then used another position than the lookup.
    change: collections.abc.Callable[
        [containers.UniqueList[int], typing.Any], object
    ]
    expected: list[int]
    change, expected = HIDDEN_INDEX_WRITES[write]
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    index: HiddenSteppingIndex = HiddenSteppingIndex()
    assert not hasattr(type(index), '__index__')

    change(values, index)

    assert index.uses == 1
    assert_in_step(values, expected)


@pytest.mark.parametrize('bounds', ['index', 'slice'])
def test_sliceable_deque_reads_a_hidden_index_once(bounds: str) -> None:
    """Read an index once when its class hides `__index__` from lookup."""
    values: containers.SliceableDeque[int] = containers.SliceableDeque(
        [1, 2, 3]
    )
    index: typing.Any = HiddenSteppingIndex()
    if bounds == 'index':
        item: int = values[typing.cast(int, index)]
        assert item == 1
    else:
        part: containers.SliceableDeque[int] = values[index:2]
        assert list(part) == [1, 2]

    assert index.uses == 1


def test_unique_list_insert_reads_the_index_first() -> None:
    """Add a value as a member after its index changed the list."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    clearing: typing.Any = ChangingIndex(values.clear, 0)
    values.insert(clearing, 9)

    assert clearing.uses == 1
    assert_in_step(values, [9])

    # The index adds the value itself, which makes it a duplicate.
    adding: typing.Any = ChangingIndex(lambda: values.append(7), 0)
    with pytest.raises(ValueError, match='Duplicate value: 7'):
        values.insert(adding, 7)
    assert_in_step(values, [9, 7])

    ignoring: containers.UniqueList[int] = containers.UniqueList(1, 2)
    adding = ChangingIndex(lambda: ignoring.append(7), 0)
    ignoring.insert(adding, 7)
    assert list(ignoring) == [1, 2, 7]
    assert sorted(vars(ignoring)['_set']) == [1, 2, 7]


def test_unique_list_index_that_raises_changes_nothing() -> None:
    """Leave the list alone when its index cannot be read."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    error: Exception = RuntimeError('spam')
    index: typing.Any = ChangingIndex(list, error)
    text: typing.Any = 'a'

    with pytest.raises(RuntimeError):
        values[index] = 9
    with pytest.raises(RuntimeError):
        del values[index]
    with pytest.raises(RuntimeError):
        values.insert(index, 9)
    # The index is read for a duplicate as well, as a list reads it.
    with pytest.raises(RuntimeError):
        values.insert(index, 1)
    with pytest.raises(TypeError):
        values[text] = 9
    with pytest.raises(TypeError):
        del values[text]
    with pytest.raises(TypeError):
        values.insert(text, 9)

    assert index.uses == 4
    assert_in_step(values, [1, 2, 3])


def test_lazy_casted_dict_with_own_iter_as_plain_dict() -> None:
    """Read a subclass with its own ``__iter__`` through ``__getitem__``."""
    base: type[dict[typing.Any, typing.Any]] = dict
    plain: containers.LazyCastedDict[int, typing.Any] = (
        containers.LazyCastedDict(int, int)
    )
    plain['1'] = '10'
    values: IteratingLazyCastedDict = IteratingLazyCastedDict(None, int)
    values[1] = '10'
    shifted: IteratingLazyCastedDict = IteratingLazyCastedDict(add_one, int)
    shifted[1] = '10'

    # The class keeps the ``__iter__`` of ``dict``: the storage is copied.
    assert dict(plain) == {1: '10'}
    # Its own ``__iter__``: every value comes from ``__getitem__``.
    assert dict(values) == {1: 10}
    # The stored key 2 is cast again to 3, which is not a key.
    with pytest.raises(KeyError) as missing:
        dict(shifted)

    assert missing.value.args == (3,)
    assert list(base.items(values)) == [(1, '10')]
    assert list(base.items(shifted)) == [(2, '10')]


class PositivePoints(containers.UniqueList[Point]):
    """A list that hides the points left of zero from iteration."""

    def __iter__(self) -> collections.abc.Iterator[Point]:
        """Iterate over the points that are not negative."""
        return (point for point in super().__iter__() if point.x >= 0)


@pytest.mark.parametrize('how', ['del', 'assign', 'pop', 'remove'])
def test_unique_list_rebuild_reads_stored_items(how: str) -> None:
    """Keep an item a member that the ``__iter__`` of a subclass hides."""
    base: type[list[Point]] = list
    hidden: Point = Point(-1)
    changed: Point = Point(2)
    last: Point = Point(3)
    new: Point = Point(4)
    values: PositivePoints = PositivePoints(
        hidden, changed, last, on_duplicate='raise'
    )
    # The hash changes, so the item cannot be found in the membership
    # when it leaves the list, and the membership is built again.
    changed.x = 99
    expected: list[Point] = [hidden, last]
    if how == 'del':
        del values[1]
    elif how == 'assign':
        values[1] = new
        expected = [hidden, new, last]
    elif how == 'pop':
        popped: object = values.pop(1)
        assert popped is changed
    else:
        values.remove(changed)

    stored: list[Point] = list(base.__iter__(values))
    members: set[Point] = vars(values)['_set']
    assert stored == expected
    assert len(members) == len(expected)
    point: Point
    for point in expected:
        assert point in members
        with pytest.raises(ValueError, match='Duplicate value'):
            values.append(point)

    assert changed not in members


class FailingHash:
    """A value whose ``__hash__`` raises after a number of calls."""

    def __init__(self, number: int) -> None:
        """Store the hash and start without a limit."""
        self.number: int = number
        self.calls_left: int | None = None

    def __hash__(self) -> int:
        """Return the number until the calls have run out."""
        if self.calls_left is not None:
            self.calls_left -= 1
            if self.calls_left < 0:
                raise RuntimeError('spam')

        return self.number

    def __eq__(self, other: object) -> bool:
        """Compare by identity, as `object` does."""
        return True if other is self else NotImplemented


@pytest.mark.parametrize('failing', [0, 1, 3, 4])
@pytest.mark.parametrize('calls', range(10))
def test_unique_list_slice_with_a_hash_that_raises(
    calls: int, failing: int
) -> None:
    """Keep list and membership in step whenever a ``__hash__`` raises."""
    items: list[FailingHash] = [FailingHash(number) for number in range(5)]
    values: containers.UniqueList[FailingHash] = containers.UniqueList(
        *items[:3], on_duplicate='raise'
    )
    # Replace the items 0 and 1 by 1, 3 and 4. The hash of an item that
    # leaves, stays or arrives stops working after some calls.
    items[failing].calls_left = calls
    with contextlib.suppress(RuntimeError):
        values[0:2] = [items[1], items[3], items[4]]

    item: FailingHash
    for item in items:
        item.calls_left = None

    stored: list[FailingHash] = list(values)
    members: set[FailingHash] = vars(values)['_set']
    assert stored in ([items[1], items[3], items[4], items[2]], items[:3])
    assert len(members) == len(stored)
    for item in items:
        assert (item in members) is (item in stored)


class CollidingTrap:
    """A value with a fixed hash whose comparison can be made to raise."""

    def __init__(self, number: int) -> None:
        """Store the hash and start without a trap."""
        self.number: int = number
        self.trap: collections.abc.Callable[[], bool] = lambda: False

    def __hash__(self) -> int:
        """Return the fixed hash."""
        return self.number

    def __eq__(self, other: object) -> bool:
        """Raise while the trap is set, else compare by identity."""
        if self.trap():
            raise RuntimeError('comparison after the write')

        return self is other


def test_unique_list_remove_searches_in_list_order_after_the_check() -> None:
    """Find the value by identity when only the membership check raises."""
    # `first` and `second` share a hash and the membership holds `first`
    # first, so asking it for `second` compares `first` with it, which
    # raises. `list.remove` of 4.2.2 met `second` itself at position 0
    # and compared nothing, and so does the search in list order now
    # (CONT-R14-04). The membership is built from `[first]` when it
    # cannot drop `second`.
    first: CollidingTrap = CollidingTrap(1)
    second: CollidingTrap = CollidingTrap(1)
    values: containers.UniqueList[CollidingTrap] = containers.UniqueList(
        first, second, on_duplicate='raise'
    )
    values.reverse()
    first.trap = lambda: True
    values.remove(second)

    assert [id(item) for item in LIST_BASE.__iter__(values)] == [id(first)]
    assert member_ids(values) == [id(first)]


def test_unique_list_slice_assignment_compares_before_the_write() -> None:
    """Run no comparison of the membership after the list has changed."""
    # `first` and `second` share a hash, so a lookup of `second` in the
    # membership compares it with `first`. That comparison raises once
    # the slice holds the replacement. Removing `second` from the
    # membership after the write raised there and left it behind as a
    # member.
    first: CollidingTrap = CollidingTrap(1)
    second: CollidingTrap = CollidingTrap(1)
    replacement: CollidingTrap = CollidingTrap(2)
    values: containers.UniqueList[CollidingTrap] = containers.UniqueList(
        first, second, on_duplicate='raise'
    )
    first.trap = lambda: len(values) > 1 and values[1] is replacement

    values[1:2] = [replacement]

    first.trap = lambda: False
    assert list(values) == [first, replacement]
    assert first in values
    assert second not in values
    assert replacement in values
    values.append(second)
    assert list(values) == [first, replacement, second]


#: A removal from ``UniqueList(first, second, third)`` that takes ``second``
#: out of the list.
SECOND_ITEM_REMOVALS: list[
    collections.abc.Callable[
        [containers.UniqueList[CollidingTrap], CollidingTrap], object
    ]
] = [
    lambda values, second: values.__delitem__(1),
    lambda values, second: values.__delitem__(slice(1, 2)),
    lambda values, second: values.pop(1),
    lambda values, second: values.remove(second),
]


@pytest.mark.parametrize(
    'remove',
    SECOND_ITEM_REMOVALS,
    ids=['delete index', 'delete slice', 'pop', 'remove'],
)
def test_unique_list_removal_with_a_comparison_after_the_write(
    remove: collections.abc.Callable[
        [containers.UniqueList[CollidingTrap], CollidingTrap], object
    ],
) -> None:
    """Remove the item as 4.2.2 does when a comparison raises afterwards."""
    # The three items share a hash, so a lookup of `second` compares it
    # with `first`, which raises once the list holds two items. A removal
    # writes the list first and succeeds whatever the membership does
    # after it, as in 4.2.2: taking `second` out raises, building the
    # membership again raises as well, and the membership stays as it was,
    # with `second` in it (CONT-R6-01, ruling of the lead).
    first: CollidingTrap = CollidingTrap(1)
    second: CollidingTrap = CollidingTrap(1)
    third: CollidingTrap = CollidingTrap(1)
    values: containers.UniqueList[CollidingTrap] = containers.UniqueList(
        first, second, third, on_duplicate='raise'
    )
    first.trap = lambda: len(values) == 2

    remove(values, second)

    first.trap = lambda: False
    assert list(values) == [first, third]
    assert member_ids(values) == sorted(map(id, (first, second, third)))


def test_unique_list_index_assignment_with_a_late_comparison() -> None:
    """Take the replaced item out before the write, so no late comparison."""
    # The replaced item leaves the membership first, by the hash it got
    # before the write, while every comparison still returns. The lookup
    # of `second` compares it with `first`, which would raise once
    # position 1 holds the replacement. 4.2.2 took it out after the write
    # and left it behind as a member (CONT-R9-REVIEW-01).
    first: CollidingTrap = CollidingTrap(1)
    second: CollidingTrap = CollidingTrap(1)
    third: CollidingTrap = CollidingTrap(1)
    replacement: CollidingTrap = CollidingTrap(2)
    values: containers.UniqueList[CollidingTrap] = containers.UniqueList(
        first, second, third, on_duplicate='raise'
    )
    first.trap = lambda: values[1] is replacement

    values[1] = replacement

    first.trap = lambda: False
    assert list(values) == [first, replacement, third]
    assert member_ids(values) == sorted(map(id, (first, third, replacement)))


def test_unique_list_index_assignment_adds_the_member_before_writing() -> None:
    """Change the membership before the list is written."""
    # The replacement shares the hash of `first`, whose comparison raises
    # once position 1 holds the replacement. The replacement enters the
    # membership and the old item leaves it before the write, while every
    # comparison still returns, so the assignment succeeds with the
    # membership of the stored items. Round 9
    # added the member after the write and put the old item back when that
    # raised (CONT-R9-REVIEW-01), which CONT-R10-01 replaces.
    first: CollidingTrap = CollidingTrap(1)
    second: CollidingTrap = CollidingTrap(1)
    third: CollidingTrap = CollidingTrap(1)
    replacement: CollidingTrap = CollidingTrap(1)
    values: containers.UniqueList[CollidingTrap] = containers.UniqueList(
        first, second, third, on_duplicate='raise'
    )
    first.trap = lambda: values[1] is replacement

    values[1] = replacement

    first.trap = lambda: False
    assert list(values) == [first, replacement, third]
    assert member_ids(values) == sorted(map(id, (first, replacement, third)))
    with pytest.raises(ValueError, match='Duplicate'):
        values.append(replacement)


class CountingTrap:
    """A value with a fixed hash that raises on chosen comparisons.

    `faults` holds, by the `id` of the other object, what each comparison
    with it does in turn: None compares, an exception is raised. A
    comparison past the end of the list compares.
    """

    def __init__(self, number: int) -> None:
        """Store the hash and start without faults."""
        self.number: int = number
        self.faults: dict[int, list[BaseException | None]] = {}

    def __hash__(self) -> int:
        """Return the fixed hash."""
        return self.number

    def __eq__(self, other: object) -> bool:
        """Raise the next fault for `other`, else compare by identity."""
        pending: list[BaseException | None] = self.faults.get(id(other), [])
        if pending:
            fault: BaseException | None = pending.pop(0)
            if fault is not None:
                raise fault

        return self is other


def test_unique_list_index_assignment_keeps_the_members_it_had() -> None:
    """Keep the membership set of before when the new value cannot enter."""
    # `first`, `second`, `third` and the replacement share a hash. The
    # lookup of the replacement compares it with `first` once and returns,
    # and the second comparison, which adds it, raises `added`. Any later
    # comparison of `first` with `second`, which putting `second` back or
    # building the membership again would make, raises `restored`, which
    # used to replace `added` and leave `second` out of the membership.
    # The replacement enters the membership first, in one operation, so
    # nothing is written, the membership set of before stays with its
    # members, and `added` is the error raised (CONT-R10-01).
    first: CountingTrap = CountingTrap(1)
    second: CountingTrap = CountingTrap(1)
    third: CountingTrap = CountingTrap(1)
    replacement: CountingTrap = CountingTrap(1)
    values: containers.UniqueList[CountingTrap] = containers.UniqueList(
        first, second, third
    )
    members: set[CountingTrap] = vars(values)['_set']
    before: list[int] = member_ids(values)
    added: RuntimeError = RuntimeError('added')
    restored: RuntimeError = RuntimeError('restored')
    first.faults[id(replacement)] = [None, added]
    first.faults[id(second)] = [None, restored, restored]

    with pytest.raises(RuntimeError) as raised:
        values[1] = replacement

    assert raised.value is added
    assert [id(item) for item in values] == [
        id(first),
        id(second),
        id(third),
    ]
    assert vars(values)['_set'] is members
    assert member_ids(values) == before


def colliding_list() -> tuple[
    containers.UniqueList[CountingTrap], list[CountingTrap], CountingTrap
]:
    """Return a list of three items of one hash, its items and a fourth."""
    items: list[CountingTrap] = [CountingTrap(1) for _ in range(3)]
    values: containers.UniqueList[CountingTrap] = containers.UniqueList(*items)
    return values, items, CountingTrap(1)


def test_unique_list_index_assignment_withdraws_a_value_that_entered() -> None:
    """Take the new value out again when the old item cannot leave."""
    # The value enters the membership first. Taking `second` out compares
    # it with `first`, which raises `left`, and the value leaves the set
    # again, so the list and the set of before stay, with their members
    # (CONT-R10-01, host ruling).
    values, (first, second, third), replacement = colliding_list()
    members: set[CountingTrap] = vars(values)['_set']
    before: list[int] = member_ids(values)
    left: RuntimeError = RuntimeError('left')
    first.faults[id(second)] = [left]

    with pytest.raises(RuntimeError) as raised:
        values[1] = replacement

    assert raised.value is left
    assert [id(item) for item in values] == [id(first), id(second), id(third)]
    assert vars(values)['_set'] is members
    assert member_ids(values) == before


def test_unique_list_index_assignment_rebuilds_when_the_value_stays() -> None:
    """Build the membership from the items when the value cannot leave."""
    # Taking the value out again raises `withdrawn` as well. The membership
    # is built from the stored items, and `left` is raised with `withdrawn`
    # as its context.
    values, (first, second, third), replacement = colliding_list()
    before: list[int] = member_ids(values)
    left: RuntimeError = RuntimeError('left')
    withdrawn: RuntimeError = RuntimeError('withdrawn')
    first.faults[id(second)] = [left]
    first.faults[id(replacement)] = [None, None, withdrawn]

    with pytest.raises(RuntimeError) as raised:
        values[1] = replacement

    assert raised.value is left
    assert left.__context__ is withdrawn
    assert [id(item) for item in values] == [id(first), id(second), id(third)]
    assert member_ids(values) == before


def test_unique_list_index_assignment_keeps_the_value_as_a_limit() -> None:
    """Keep the value a member when every way back raises."""
    # The membership cannot be built from the items either, which raises
    # `rebuilt`. The list stays as it was and `left` is raised, but the
    # value stays a member: the accepted limit of an item assignment.
    values, (first, second, third), replacement = colliding_list()
    members: set[CountingTrap] = vars(values)['_set']
    left: RuntimeError = RuntimeError('left')
    withdrawn: RuntimeError = RuntimeError('withdrawn')
    rebuilt: RuntimeError = RuntimeError('rebuilt')
    first.faults[id(second)] = [left, rebuilt]
    first.faults[id(replacement)] = [None, None, withdrawn]

    with pytest.raises(RuntimeError) as raised:
        values[1] = replacement

    assert raised.value is left
    assert left.__context__ is rebuilt
    assert rebuilt.__context__ is withdrawn
    assert [id(item) for item in values] == [id(first), id(second), id(third)]
    assert vars(values)['_set'] is members
    assert member_ids(values) == sorted(
        map(id, (first, second, third, replacement))
    )


def test_unique_list_index_assignment_after_a_hash_change_takes_back() -> None:
    """Withdraw the value when the build after a changed hash fails."""
    # The hash of `point` changed, so it is not found and the membership
    # is built from the items after the write. Adding `third` to it
    # compares it with the replacement, which raises `built`. The old item
    # goes back to its position and the value leaves the membership.
    point: Point = Point(1)
    third: CountingTrap = CountingTrap(7)
    replacement: CountingTrap = CountingTrap(7)
    values: containers.UniqueList[typing.Any] = containers.UniqueList(
        point, third
    )
    before: list[int] = member_ids(values)
    built: RuntimeError = RuntimeError('built')
    replacement.faults[id(third)] = [built]
    point.x = 2

    with pytest.raises(RuntimeError) as raised:
        values[0] = replacement

    assert raised.value is built
    assert [id(item) for item in values] == [id(point), id(third)]
    assert member_ids(values) == before


def test_unique_list_index_assignment_over_an_unhashable_item() -> None:
    """Replace an item that cannot be hashed any more."""
    # The old item cannot leave the membership by its hash, so the list is
    # written and the membership is built from the stored items.
    old: BrokenHash = BrokenHash()
    values: containers.UniqueList[typing.Any] = containers.UniqueList(old, 2)
    old.broken = True

    values[0] = 3

    assert list(values) == [3, 2]
    assert member_ids(values) == sorted(map(id, (2, 3)))


def test_unique_list_index_assignment_of_unhashable_items_takes_back() -> None:
    """Put the old item back when no member can be hashed any more."""
    # The old item cannot be hashed, so the membership is built from the
    # items after the write, and the other item cannot be hashed either.
    # The old item goes back and the membership stays as it was.
    old: BrokenHash = BrokenHash()
    other: BrokenHash = BrokenHash()
    values: containers.UniqueList[typing.Any] = containers.UniqueList(
        old, other
    )
    before: list[int] = member_ids(values)
    old.broken = True
    other.broken = True

    with pytest.raises(ValueError, match='broken hash'):
        values[0] = 3

    assert [id(item) for item in values] == [id(old), id(other)]
    assert member_ids(values) == before


class ShorteningHash:
    """A value whose second ``__hash__`` empties a list."""

    def __init__(self, target: list[typing.Any]) -> None:
        """Store the list to empty."""
        self.target: list[typing.Any] = target
        self.calls: int = 0

    def __hash__(self) -> int:
        """Empty the list on the second call."""
        self.calls += 1
        if self.calls == 2:
            LIST_BASE.clear(self.target)
        return 1

    def __eq__(self, other: object) -> bool:
        """Compare by identity."""
        return self is other


def test_unique_list_index_assignment_to_a_list_emptied_meanwhile() -> None:
    """Follow the list when a hash emptied it before the write."""
    # The hash that adds the value empties the list, so the write raises
    # `IndexError` and the membership is built from what the list stores.
    values: containers.UniqueList[typing.Any] = containers.UniqueList(1, 2)

    with pytest.raises(IndexError):
        values[1] = ShorteningHash(values)

    assert list(values) == []
    assert_membership_follows(values)


def test_unique_list_index_assignment_refused_before_the_write() -> None:
    """Raise before the write when the replaced item cannot leave."""
    first: CollidingTrap = CollidingTrap(1)
    second: CollidingTrap = CollidingTrap(1)
    values: containers.UniqueList[CollidingTrap] = containers.UniqueList(
        first, second
    )
    first.trap = lambda: True

    with pytest.raises(RuntimeError, match='after the write'):
        values[1] = CollidingTrap(2)

    first.trap = lambda: False
    assert list(values) == [first, second]
    assert member_ids(values) == sorted(map(id, (first, second)))


def test_unique_list_index_assignment_rolls_back_a_failed_rebuild() -> None:
    """Put the old item back when the membership cannot be built again."""
    # The old item has a new hash, so its entry is not found and the
    # membership is built from the items after the write. The replacement
    # equals `other`, whose hash changed as well, so the build finds a
    # duplicate and the assignment is taken back (CONT-R9-REVIEW-01).
    point: Point = Point(1)
    other: Point = Point(5)
    values: containers.UniqueList[Point] = containers.UniqueList(point, other)
    point.x = 2
    other.x = 3

    with pytest.raises(ValueError, match='Duplicate'):
        values[0] = Point(3)

    assert list(values) == [point, other]
    assert member_ids(values) == sorted(map(id, (point, other)))


class RefusingRemovalMixin(list[typing.Any]):
    """A list base after `UniqueList` that refuses to remove an item."""

    def refuse(self) -> typing.NoReturn:
        """Raise the error of a refused removal."""
        raise OSError('refused')

    def pop(self, index: typing.SupportsIndex = -1) -> typing.Any:
        """Refuse the removal."""
        self.refuse()

    def __delitem__(self, index: typing.SupportsIndex | slice) -> None:
        """Refuse the removal."""
        self.refuse()

    def remove(self, value: typing.Any) -> None:
        """Refuse the removal, which reaches the base as in 4.2.2."""
        self.refuse()


class RefusingRemovalUniqueList(
    containers.UniqueList[typing.Any], RefusingRemovalMixin
):
    """A `UniqueList` whose base list refuses to remove an item."""


#: A removal from ``UniqueList(first, second, third)`` of ``second``, or of
#: ``second`` and ``third``.
REFUSED_REMOVALS: list[
    collections.abc.Callable[[containers.UniqueList[typing.Any]], object]
] = [
    lambda values: values.__delitem__(1),
    lambda values: values.__delitem__(slice(1, 3)),
    lambda values: values.pop(1),
    lambda values: values.remove(values[1]),
]


@pytest.mark.parametrize(
    'remove',
    REFUSED_REMOVALS,
    ids=['delete index', 'delete slice', 'pop', 'remove'],
)
def test_unique_list_refused_removal_keeps_the_membership(
    remove: collections.abc.Callable[
        [containers.UniqueList[typing.Any]], object
    ],
) -> None:
    """Give the membership back when the base list refuses the removal."""
    first: Point = Point(1)
    second: Point = Point(2)
    third: Point = Point(3)
    values: containers.UniqueList[typing.Any] = RefusingRemovalUniqueList(
        first, second, third, on_duplicate='raise'
    )
    with pytest.raises(OSError, match='refused'):
        remove(values)

    assert list(values) == [first, second, third]
    assert all(item in values for item in (first, second, third))
    # The same once the item had to be found by a rebuild of the membership,
    # because its hash changed.
    second.x = 99
    with pytest.raises(OSError, match='refused'):
        remove(values)

    assert list(values) == [first, second, third]
    assert first in values
    assert third in values
    with pytest.raises(ValueError, match='Duplicate'):
        values.append(third)


class LimitedHash:
    """A value whose hash works a limited number of times."""

    def __init__(self) -> None:
        """Start without a limit."""
        self.hashes: int = 0
        self.allowed: int = -1
        self.interrupt: bool = False

    def __hash__(self) -> int:
        """Count, then interrupt or raise once the limit is used up."""
        self.hashes += 1
        if self.interrupt:
            raise KeyboardInterrupt

        if 0 <= self.allowed < self.hashes:
            raise ValueError('hash used up')

        return id(self)

    def __eq__(self, other: object) -> bool:
        """Compare by identity, as `object` does."""
        return True if other is self else NotImplemented

    def limit(self, more: int) -> None:
        """Allow that many hashes from now on."""
        self.allowed = self.hashes + more


def member_ids(values: containers.UniqueList[typing.Any]) -> list[int]:
    """Return the identities of the members without hashing them."""
    return sorted(map(id, vars(values)['_set']))


def test_unique_list_interrupted_deletion_keeps_the_membership() -> None:
    """Pass an interruption on once the membership follows the list."""
    # The items leave the list first and the membership after it, as in
    # 4.2.2, so the hash of the second one is interrupted after the write.
    # The deletion stays, the membership is built from the item the list
    # keeps, and the interruption is raised. Round 5 hashed the items
    # before the write and left the list as it was, which the host perf
    # ruling of round 10 gives up for one operation on the list and one on
    # the set per item (S19, CONT-R5-01). Putting the first item back
    # used to hash it again, which raised and replaced the interruption:
    # nothing hashes it again now.
    first: LimitedHash = LimitedHash()
    second: LimitedHash = LimitedHash()
    third: LimitedHash = LimitedHash()
    values: containers.UniqueList[LimitedHash] = containers.UniqueList(
        first, second, third
    )
    first.limit(1)
    second.interrupt = True
    with pytest.raises(KeyboardInterrupt):
        del values[:2]

    second.interrupt = False
    assert list(values) == [third]
    assert member_ids(values) == [id(third)]


@pytest.mark.parametrize(
    'remove',
    REFUSED_REMOVALS,
    ids=['delete index', 'delete slice', 'pop', 'remove'],
)
def test_unique_list_refused_removal_does_not_hash_again(
    remove: collections.abc.Callable[
        [containers.UniqueList[typing.Any]], object
    ],
) -> None:
    """Put the membership object back without hashing the items again."""
    # Taking the membership back hashed the removed item a second time,
    # which raised and replaced the error of the refused removal.
    first: LimitedHash = LimitedHash()
    second: LimitedHash = LimitedHash()
    third: LimitedHash = LimitedHash()
    values: containers.UniqueList[typing.Any] = RefusingRemovalUniqueList(
        first, second, third, on_duplicate='raise'
    )
    members: set[LimitedHash] = vars(values)['_set']
    second.limit(1)
    third.limit(1)
    with pytest.raises(OSError, match='refused'):
        remove(values)

    assert list(values) == [first, second, third]
    assert vars(values)['_set'] is members
    assert member_ids(values) == sorted(map(id, (first, second, third)))


class RefusingWriteMixin(list[typing.Any]):
    """A list base after `UniqueList` that refuses assignment and insert."""

    @typing.overload
    def __setitem__(
        self, indices: typing.SupportsIndex, values: typing.Any
    ) -> None:
        """Overload: an integer index."""

    @typing.overload
    def __setitem__(
        self, indices: slice, values: collections.abc.Iterable[typing.Any]
    ) -> None:
        """Overload: a slice."""

    def __setitem__(
        self,
        indices: typing.SupportsIndex | slice,
        values: typing.Any,
    ) -> None:
        """Refuse the assignment."""
        raise OSError('refused')

    def insert(self, index: typing.SupportsIndex, value: typing.Any) -> None:
        """Refuse the insert."""
        raise OSError('refused')


class RefusingWriteUniqueList(
    containers.UniqueList[typing.Any], RefusingWriteMixin
):
    """A `UniqueList` whose base list refuses assignment and insert."""


@pytest.mark.parametrize('write', ['assign', 'insert'])
def test_unique_list_refused_write_does_not_hash_again(write: str) -> None:
    """Put the membership object back without hashing the new value."""
    # The new value left the membership again through `discard`, which
    # hashed it a third time and replaced the error of the refused write.
    first: LimitedHash = LimitedHash()
    second: LimitedHash = LimitedHash()
    new: LimitedHash = LimitedHash()
    values: containers.UniqueList[typing.Any] = RefusingWriteUniqueList(
        first, second
    )
    members: set[LimitedHash] = vars(values)['_set']
    second.limit(1)
    # One hash for the check for a duplicate and one for the membership.
    new.limit(2)
    with pytest.raises(OSError, match='refused'):
        if write == 'assign':
            values[1] = new
        else:
            values.insert(1, new)

    assert list(values) == [first, second]
    assert vars(values)['_set'] is members
    assert member_ids(values) == sorted(map(id, (first, second)))


class Halt(BaseException):
    """An interruption that is not an `Exception`."""


class TrippingCollider:
    """An item of a shared hash whose comparisons raise once it trips."""

    def __init__(self) -> None:
        """Start out comparing by identity."""
        self.tripped: bool = False

    def __hash__(self) -> int:
        """Share one hash with every other such item."""
        return 7

    def __eq__(self, other: object) -> bool:
        """Raise once tripped, compare by identity before that."""
        if self.tripped:
            raise RuntimeError('tripped')

        return self is other


class TrippingInsertMixin(list[typing.Any]):
    """A list base that trips every item and refuses its first insert."""

    refused: bool = False

    def insert(self, index: typing.SupportsIndex, value: typing.Any) -> None:
        """Trip the stored items and the value and refuse, the first time."""
        if self.refused:
            super().insert(index, value)
            return

        self.refused = True
        base: type[list[typing.Any]] = list
        for item in [*base.__iter__(self), value]:
            item.tripped = True

        raise OSError('refused')


class TrippingInsertUniqueList(
    containers.UniqueList[typing.Any], TrippingInsertMixin
):
    """A `UniqueList` whose base list trips its items on an insert."""


def test_unique_list_refused_insert_runs_no_comparison() -> None:
    """Raise the error of a refused insert and leave the membership alone."""
    # The value entered the membership before the insert, and taking it
    # out again compared it with the stored item of the same hash, which
    # raised by then. The value stayed a member, so `in` found it and a
    # retry was refused as a duplicate. The membership changes after the
    # list now (CONT-R6-01), and a refused write leaves it as it was.
    first: TrippingCollider = TrippingCollider()
    new: TrippingCollider = TrippingCollider()
    values: containers.UniqueList[typing.Any] = TrippingInsertUniqueList(first)
    members: set[TrippingCollider] = vars(values)['_set']
    with pytest.raises(OSError, match='refused') as raised:
        values.insert(0, new)

    assert raised.value.__context__ is None
    assert list(values) == [first]
    assert vars(values)['_set'] is members
    assert member_ids(values) == [id(first)]

    first.tripped = False
    new.tripped = False
    assert new not in values
    values.insert(0, new)
    assert list(values) == [new, first]
    assert member_ids(values) == sorted(map(id, (first, new)))


class RefusingAppendMixin(list[typing.Any]):
    """A list base after `UniqueList` that refuses appends while armed."""

    refusing: bool = False

    def append(self, value: typing.Any) -> None:
        """Refuse the append while armed."""
        if self.refusing:
            raise OSError('refused')

        super().append(value)


class RefusingAppendUniqueList(
    containers.UniqueList[typing.Any], RefusingAppendMixin
):
    """A `UniqueList` whose base list can refuse an append."""


#: Ways to append 3 to a `UniqueList`.
APPENDS: dict[
    str, collections.abc.Callable[[containers.UniqueList[typing.Any]], object]
] = {
    'append': lambda values: values.append(3),
    'extend': lambda values: values.extend([3]),
    'iadd': lambda values: values.__iadd__([3]),
}


@pytest.mark.parametrize('mode', ['ignore', 'raise'])
@pytest.mark.parametrize('how', APPENDS)
def test_unique_list_refused_append_keeps_the_membership(
    how: str, mode: containers.OnDuplicate
) -> None:
    """Leave the value out of the membership when the base refuses it."""
    # The value entered the membership before the append, which had no
    # way back. It stayed a member out of the list, `in` found it and a
    # retry was ignored or refused as a duplicate (CONT-R6-04).
    values: RefusingAppendUniqueList = RefusingAppendUniqueList(
        1, 2, on_duplicate=mode
    )
    members: set[int] = vars(values)['_set']
    values.refusing = True
    with pytest.raises(OSError, match='refused'):
        APPENDS[how](values)

    assert list(values) == [1, 2]
    assert vars(values)['_set'] is members
    assert sorted(members) == [1, 2]
    assert 3 not in values

    values.refusing = False
    APPENDS[how](values)
    assert list(values) == [1, 2, 3]
    assert sorted(vars(values)['_set']) == [1, 2, 3]


class WatchingWriteMixin(list[int]):
    """A list base that records the membership while it is written."""

    seen: tuple[bool, bool] = (False, False)

    @typing.overload
    def __setitem__(self, indices: typing.SupportsIndex, values: int) -> None:
        """Overload: an integer index."""

    @typing.overload
    def __setitem__(
        self, indices: slice, values: collections.abc.Iterable[int]
    ) -> None:
        """Overload: a slice."""

    def __setitem__(
        self,
        indices: typing.SupportsIndex | slice,
        values: int | collections.abc.Iterable[int],
    ) -> None:
        """Record whether 1 and 9 are members, then write."""
        self.seen = (1 in self, 9 in self)
        parent: typing.Any = super()
        parent.__setitem__(indices, values)


class WatchingWriteUniqueList(containers.UniqueList[int], WatchingWriteMixin):
    """A `UniqueList` whose base list watches the membership."""


@pytest.mark.parametrize('bounds', [0, slice(0, 1)], ids=['index', 'slice'])
def test_unique_list_assignment_changes_the_membership_after_the_write(
    bounds: int | slice,
) -> None:
    """Keep the membership of before the assignment until it is written."""
    # A slice assignment made the new values members before the list was
    # written, while an item assignment adds the new value after the write
    # (CONT-R6-01). Both install the new membership after the write now.
    values: WatchingWriteUniqueList = WatchingWriteUniqueList(
        1, 2, on_duplicate='raise'
    )
    if isinstance(bounds, slice):
        values[bounds] = [9]
    else:
        values[bounds] = 9

    assert values.seen == (True, False)
    assert list(values) == [9, 2]
    assert sorted(vars(values)['_set']) == [2, 9]


class TrippingWriteMixin(list[typing.Any]):
    """A list base that trips the items it is given after every write."""

    colliders: tuple[TrippingCollider, ...] = ()

    def trip(self) -> None:
        """Make the comparisons of the items raise."""
        item: TrippingCollider
        for item in self.colliders:
            item.tripped = True

    def append(self, value: typing.Any) -> None:
        """Append, then trip."""
        super().append(value)
        self.trip()

    def insert(self, index: typing.SupportsIndex, value: typing.Any) -> None:
        """Insert, then trip."""
        super().insert(index, value)
        self.trip()

    def pop(self, index: typing.SupportsIndex = -1) -> typing.Any:
        """Pop, then trip."""
        value: typing.Any = super().pop(index)
        self.trip()
        return value

    @typing.overload
    def __setitem__(
        self, indices: typing.SupportsIndex, values: typing.Any
    ) -> None:
        """Overload: an integer index."""

    @typing.overload
    def __setitem__(
        self, indices: slice, values: collections.abc.Iterable[typing.Any]
    ) -> None:
        """Overload: a slice."""

    def __setitem__(
        self,
        indices: typing.SupportsIndex | slice,
        values: typing.Any,
    ) -> None:
        """Assign, then trip."""
        super().__setitem__(indices, values)
        self.trip()

    def __delitem__(self, index: typing.SupportsIndex | slice) -> None:
        """Delete, then trip."""
        super().__delitem__(index)
        self.trip()


class TrippingWriteUniqueList(
    containers.UniqueList[typing.Any], TrippingWriteMixin
):
    """A `UniqueList` whose base list trips its items after a write."""


#: Single-item additions to ``[first, second]`` of ``new``, and the items
#: they leave.
TRIPPED_WRITES: dict[
    str,
    tuple[
        collections.abc.Callable[
            [containers.UniqueList[typing.Any], TrippingCollider], object
        ],
        collections.abc.Callable[
            [TrippingCollider, TrippingCollider, TrippingCollider],
            list[TrippingCollider],
        ],
    ],
] = {
    'append': (
        lambda values, new: values.append(new),
        lambda first, second, new: [first, second, new],
    ),
    'extend': (
        lambda values, new: values.extend([new]),
        lambda first, second, new: [first, second, new],
    ),
    'insert': (
        lambda values, new: values.insert(1, new),
        lambda first, second, new: [first, new, second],
    ),
    'assign': (
        lambda values, new: values.__setitem__(1, new),
        lambda first, second, new: [first, new],
    ),
    'assign first': (
        lambda values, new: values.__setitem__(0, new),
        lambda first, second, new: [new, second],
    ),
}

#: Single-item removals from ``[first, second]`` that take ``second`` out.
TRIPPED_REMOVALS: dict[
    str, collections.abc.Callable[[containers.UniqueList[typing.Any]], object]
] = {
    'pop': lambda values: values.pop(1),
    'delete': lambda values: values.__delitem__(1),
    'remove': lambda values: values.remove(values[1]),
}


@pytest.mark.parametrize('write', TRIPPED_WRITES)
def test_unique_list_membership_change_that_raises_after_the_write(
    write: str,
) -> None:
    """Take an addition back when the value cannot enter the membership."""
    # The list is written first and the membership after it. Adding the
    # value compares it with `first`, of the same hash, which the write
    # tripped. The write is taken back by position, which compares nothing,
    # and the error of the comparison is raised (CONT-R6-01).
    change: collections.abc.Callable[
        [containers.UniqueList[typing.Any], TrippingCollider], object
    ]
    leaves: collections.abc.Callable[
        [TrippingCollider, TrippingCollider, TrippingCollider],
        list[TrippingCollider],
    ]
    change, leaves = TRIPPED_WRITES[write]
    first: TrippingCollider = TrippingCollider()
    second: TrippingCollider = TrippingCollider()
    new: TrippingCollider = TrippingCollider()
    values: TrippingWriteUniqueList = TrippingWriteUniqueList(first, second)
    members: set[TrippingCollider] = vars(values)['_set']
    values.colliders = (first, second, new)
    with pytest.raises(RuntimeError, match='tripped'):
        change(values, new)

    assert list(values) == [first, second]
    assert vars(values)['_set'] is members
    assert member_ids(values) == sorted(map(id, (first, second)))

    values.colliders = ()
    for item in (first, second, new):
        item.tripped = False

    change(values, new)
    expected: list[TrippingCollider] = leaves(first, second, new)
    assert list(values) == expected
    assert member_ids(values) == sorted(map(id, expected))


@pytest.mark.parametrize('remove', TRIPPED_REMOVALS)
def test_unique_list_removal_whose_membership_change_raises(
    remove: str,
) -> None:
    """Remove the item and build the membership when taking it out raises."""
    # Taking `second` out of the membership after the write compares it
    # with `first`, which the write tripped. The removal succeeds as in
    # 4.2.2 and the membership is built from the items that stay.
    first: TrippingCollider = TrippingCollider()
    second: TrippingCollider = TrippingCollider()
    values: TrippingWriteUniqueList = TrippingWriteUniqueList(first, second)
    values.colliders = (first, second)

    TRIPPED_REMOVALS[remove](values)

    assert list(values) == [first]
    assert member_ids(values) == [id(first)]


def test_unique_list_assignment_whose_new_item_cannot_enter() -> None:
    """Put the old item back in the list when the new one cannot enter."""
    # The new value enters the membership before the old item leaves it.
    # Entering compares it with `first` and `second`, which the write
    # tripped, so the old item goes back to its position and both stay
    # members. When the old item left first, it was no longer a member
    # after that.
    first: TrippingCollider = TrippingCollider()
    second: TrippingCollider = TrippingCollider()
    new: TrippingCollider = TrippingCollider()
    values: TrippingWriteUniqueList = TrippingWriteUniqueList(first, second)
    values.colliders = (first, second, new)
    with pytest.raises(RuntimeError, match='tripped'):
        values[0] = new

    assert list(values) == [first, second]
    assert member_ids(values) == sorted(map(id, (first, second)))


class SecondComparisonTrap:
    """An item of a shared hash whose second comparison with a value raises."""

    def __init__(self, error: type[BaseException]) -> None:
        """Remember the error and start without a value to watch."""
        self.error: type[BaseException] = error
        self.watched: object = None
        self.comparisons: int = 0

    def __hash__(self) -> int:
        """Share one hash with every other such item."""
        return 11

    def __eq__(self, other: object) -> bool:
        """Raise on the second comparison with the watched value."""
        if other is not None and other is self.watched:
            self.comparisons += 1
            if self.comparisons == 2:
                raise self.error('second comparison')

        return self is other


@pytest.mark.parametrize('error', [LookupError, Halt])
def test_unique_list_removal_that_stops_halfway(
    error: type[BaseException],
) -> None:
    """Remove the item with a single comparison, as 4.2.2 does."""
    # The item is hashed before the write and taken out of the membership
    # after it with that stored hash, which compares it with `first` once.
    # A check before the write compared it a second time, which raised.
    first: SecondComparisonTrap = SecondComparisonTrap(error)
    second: SecondComparisonTrap = SecondComparisonTrap(error)
    values: containers.UniqueList[SecondComparisonTrap] = (
        containers.UniqueList(first, second)
    )
    first.watched = second

    del values[1]

    assert first.comparisons == 1
    assert list(values) == [first]
    assert member_ids(values) == [id(first)]


class HaltingTrap(CollidingTrap):
    """A colliding value that interrupts a comparison with a given value."""

    def __init__(self, number: int) -> None:
        """Start without a value to stop at."""
        super().__init__(number)
        self.stop: object = None

    def __eq__(self, other: object) -> bool:
        """Interrupt the comparison with the value to stop at."""
        if other is not None and other is self.stop:
            raise Halt

        return self is other

    __hash__ = CollidingTrap.__hash__


def test_unique_list_interrupted_removal_rebuilds_the_membership() -> None:
    """Build the membership before passing an interruption on."""
    # The items leave the list first. Taking `third` out of the membership
    # compares it with `first`, which interrupts. 4.2.2 passed the
    # interruption on with `third` still a member. The membership is built
    # from the items that stay before it is passed on now.
    first: HaltingTrap = HaltingTrap(1)
    second: HaltingTrap = HaltingTrap(1)
    third: HaltingTrap = HaltingTrap(1)
    values: containers.UniqueList[HaltingTrap] = containers.UniqueList(
        first, second, third, on_duplicate='raise'
    )
    first.stop = third
    with pytest.raises(Halt):
        del values[1:3]

    first.stop = None
    assert list(values) == [first]
    assert member_ids(values) == [id(first)]
    values.append(second)
    assert list(values) == [first, second]


class HaltingHash:
    """A value whose hash interrupts while it is armed."""

    def __init__(self, number: int) -> None:
        """Store the hash and start unarmed."""
        self.number: int = number
        self.armed: bool = False

    def __hash__(self) -> int:
        """Interrupt while armed, else return the stored hash."""
        if self.armed:
            raise Halt

        return self.number

    def __eq__(self, other: object) -> bool:
        """Compare by identity."""
        return self is other


def remove_the_value(
    values: containers.UniqueList[HaltingHash], value: HaltingHash
) -> None:
    """Remove the value by itself."""
    values.remove(value)


def pop_the_value(
    values: containers.UniqueList[HaltingHash], value: HaltingHash
) -> None:
    """Pop the value by its index."""
    values.pop(1)


def delete_the_value(
    values: containers.UniqueList[HaltingHash], value: HaltingHash
) -> None:
    """Delete the value by its index."""
    del values[1]


@pytest.mark.parametrize(
    'removal',
    [remove_the_value, pop_the_value, delete_the_value],
    ids=['remove', 'pop', 'del'],
)
def test_unique_list_removal_interrupted_by_a_hash_follows_4_2_2(
    removal: collections.abc.Callable[
        [containers.UniqueList[HaltingHash], HaltingHash], None
    ],
) -> None:
    """Remove the item before its hash interrupts, as 4.2.2 does."""
    # `list.remove`, `list.pop` and `del` of 4.2.2 wrote the list before
    # the removed item was hashed, so an interruption from its `__hash__`
    # came after the write and the item stayed removed (e242d1b). `remove`
    # asked the membership first, which hashed the value before the write
    # and left it stored. It searches the list without the membership now,
    # so all three remove the item first.
    first: HaltingHash = HaltingHash(1)
    second: HaltingHash = HaltingHash(2)
    third: HaltingHash = HaltingHash(3)
    values: containers.UniqueList[HaltingHash] = containers.UniqueList(
        first, second, third
    )
    second.armed = True
    try:
        with pytest.raises(Halt):
            removal(values, second)
    finally:
        second.armed = False

    assert [id(item) for item in LIST_BASE.__iter__(values)] == [
        id(first),
        id(third),
    ]
    assert member_ids(values) == sorted((id(first), id(third)))


class RefusingOnce:
    """A value whose first comparison raises `ValueError`."""

    def __init__(self) -> None:
        """Start with the refusal still to come."""
        self.refusals: int = 1

    def __hash__(self) -> int:
        """Hash by identity."""
        return id(self)

    def __eq__(self, other: object) -> bool:
        """Raise the first time, then compare by identity."""
        if self.refusals:
            self.refusals -= 1
            raise ValueError('refused once')

        return self is other


def test_unique_list_remove_passes_on_a_comparison_error() -> None:
    """Raise the error of a comparison and leave the list alone."""
    # The search raises the `ValueError` of `__eq__`, which is no miss.
    # The list and its membership stay as they were.
    first: RefusingOnce = RefusingOnce()
    second: RefusingOnce = RefusingOnce()
    second.refusals = 0
    values: containers.UniqueList[RefusingOnce] = containers.UniqueList(
        first, second, on_duplicate='raise'
    )
    with pytest.raises(ValueError, match='refused once'):
        values.remove(second)

    assert list(values) == [first, second]
    assert first in values
    assert second in values
    values.remove(second)
    assert list(values) == [first]
    assert second not in values


class ChangingComplaint:
    """An item whose comparisons raise a different error every time."""

    def __init__(self) -> None:
        """Start without any comparison."""
        self.comparisons: int = 0

    def __hash__(self) -> int:
        """Hash by identity."""
        return id(self)

    def __eq__(self, other: object) -> bool:
        """Raise ``ValueError`` first and ``RuntimeError`` after that."""
        self.comparisons += 1
        if self.comparisons == 1:
            raise ValueError('first comparison')

        raise RuntimeError('second comparison')


def test_unique_list_remove_compares_each_item_once() -> None:
    """Raise the error of the first comparison, as ``list.remove`` does."""
    # A `ValueError` of the search was taken for a miss and the items were
    # compared again, which raised the error of the second comparison.
    item: ChangingComplaint = ChangingComplaint()
    values: containers.UniqueList[typing.Any] = containers.UniqueList(item)
    with pytest.raises(ValueError) as raised:
        values.remove(object())

    assert raised.value.args == ('first comparison',)
    assert item.comparisons == 1
    assert list(values) == [item]
    assert item in values


def test_unique_list_remove_compares_like_a_list() -> None:
    """Compare every stored item with the value, the item on the left."""
    calls: list[tuple[str, str]] = []

    class Named:
        """An item that records its comparisons."""

        def __init__(self, name: str) -> None:
            """Remember the name."""
            self.name: str = name

        def __hash__(self) -> int:
            """Hash by identity."""
            return id(self)

        def __eq__(self, other: object) -> bool:
            """Record the comparison and match another with its name."""
            assert isinstance(other, Named)
            calls.append((self.name, other.name))
            return self.name == other.name

    first: Named = Named('a')
    second: Named = Named('b')
    plain: list[Named] = [first, second]
    plain.remove(Named('b'))
    expected: list[tuple[str, str]] = calls.copy()
    calls.clear()
    values: containers.UniqueList[Named] = containers.UniqueList(first, second)
    calls.clear()

    values.remove(Named('b'))
    assert calls == expected
    assert list(values) == [first]
    assert second not in values
    calls.clear()
    values.remove(first)
    assert calls == []
    assert list(values) == []

    # A miss compares every item once and raises the error of the list.
    absent: Named = Named('z')
    values.append(first)
    plain = [first]
    calls.clear()
    with pytest.raises(ValueError) as native:
        plain.remove(absent)
    expected = calls.copy()
    calls.clear()
    with pytest.raises(ValueError) as missing:
        values.remove(absent)

    assert calls == expected == [('a', 'z')]
    # The message of CPython, which names no value, also on PyPy, whose
    # `list.remove` writes the value with its `repr` (CONT-R20-REMOVE-MISS).
    assert missing.value.args == ('list.remove(x): x not in list',)
    assert native.value.args[0].startswith('list.remove(')


class StoppingComparison:
    """An item whose comparison raises a `StopIteration` it holds."""

    def __init__(self) -> None:
        """Create the error that every comparison raises."""
        self.error: StopIteration = StopIteration('stopped comparison')

    def __hash__(self) -> int:
        """Hash by identity."""
        return id(self)

    def __eq__(self, other: object) -> bool:
        """Raise the stored `StopIteration`."""
        raise self.error


def test_unique_list_remove_passes_on_a_stop_iteration() -> None:
    """Raise the `StopIteration` of a comparison itself, as a list does."""
    # The search ran inside a generator, which turned the `StopIteration`
    # into a `RuntimeError`.
    item: StoppingComparison = StoppingComparison()
    plain: list[typing.Any] = [item]
    with pytest.raises(StopIteration) as native:
        plain.remove(object())

    values: containers.UniqueList[typing.Any] = containers.UniqueList(item)
    with pytest.raises(StopIteration) as raised:
        values.remove(object())

    assert native.value is item.error
    assert raised.value is item.error
    assert list(values) == [item]
    assert item in values


def test_unique_list_deletion_with_an_unusable_membership() -> None:
    """Delete the item when the membership can be neither updated nor built."""
    # Both hashes raise, so the item cannot be taken out of the membership
    # and the membership cannot be built from the items that stay. The
    # deletion still happens and the membership stays as it was, as in
    # 4.2.2.
    first: BrokenHash = BrokenHash()
    second: BrokenHash = BrokenHash()
    values: containers.UniqueList[BrokenHash] = containers.UniqueList(
        first, second
    )
    first.broken = True
    second.broken = True

    del values[1]

    first.broken = False
    second.broken = False
    assert list(values) == [first]
    assert first in values
    assert second in values


class HashingOnce:
    """A value whose `__hash__` raises after its first call."""

    def __init__(self) -> None:
        """Start with one working hash."""
        self.hashes_left: int = 1

    def __hash__(self) -> int:
        """Hash by identity once, then raise."""
        if self.hashes_left <= 0:
            raise RuntimeError('hash after the first')

        self.hashes_left -= 1
        return id(self)

    def __eq__(self, other: object) -> bool:
        """Compare by identity, as `object` does."""
        return True if other is self else NotImplemented


def test_unique_list_index_assignment_with_a_hash_that_stops() -> None:
    """Keep the membership when the new value cannot be added to it."""
    # The duplicate check hashes the new value, and adding it to the
    # membership hashes it again. The old value has left the membership by
    # then and goes back.
    values: containers.UniqueList[typing.Any] = containers.UniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    with pytest.raises(RuntimeError, match='after the first'):
        values[1] = HashingOnce()

    assert list(values) == [1, 2, 3]
    assert all(item in values for item in (1, 2, 3))
    with pytest.raises(ValueError, match='Duplicate'):
        values.append(2)


class TailPopMixin(list[typing.Any]):
    """A list base whose ``pop`` removes the last item for any index."""

    def pop(self, index: typing.SupportsIndex = -1) -> typing.Any:
        """Record the index and remove the last item."""
        vars(self).setdefault('indexes', []).append(index)
        return super().pop(-1)


class TailPopUniqueList(containers.UniqueList[typing.Any], TailPopMixin):
    """A unique list whose ``pop`` reaches a base that pops the last item."""


def test_unique_list_pop_releases_what_a_list_base_pops() -> None:
    """Take the item that the ``pop`` of a base returns out of the set."""
    base: type[list[int]] = list
    values: TailPopUniqueList = TailPopUniqueList(
        1, 2, 3, on_duplicate='raise'
    )

    popped: object = values.pop(0)
    assert popped == 3
    assert list(base.__iter__(values)) == [1, 2]
    assert sorted(vars(values)['_set']) == [1, 2]
    assert 1 in values
    assert 3 not in values
    with pytest.raises(ValueError, match='Duplicate value: 1'):
        values.append(1)
    values.append(3)
    assert list(base.__iter__(values)) == [1, 2, 3]
    assert sorted(vars(values)['_set']) == [1, 2, 3]


def test_unique_list_pop_passes_the_index_to_a_list_base() -> None:
    """Hand the index to the ``pop`` of a base as given, unread."""
    # The base gets the index object itself, as in 4.2.2, and this one
    # never reads it. The index was read once before and handed on as an
    # int, which R13-G replaces on the path of a base.
    index: SteppingIndex = SteppingIndex()
    values: TailPopUniqueList = TailPopUniqueList(1, 2, 3, 4)

    popped: object = values.pop(-4)
    assert popped == 4
    popped = values.pop(index)
    assert popped == 3
    popped = values.pop()
    assert popped == 2
    assert index.uses == 0
    assert vars(values)['indexes'] == [-4, index, -1]
    assert [type(seen) for seen in vars(values)['indexes']] == [
        int,
        SteppingIndex,
        int,
    ]
    assert list(values) == [1]
    assert sorted(vars(values)['_set']) == [1]


@pytest.mark.parametrize('index', [99, -99])
def test_unique_list_pop_out_of_range_through_a_list_base(index: int) -> None:
    """Release what a base pops for an index that the list does not have."""
    base: type[list[int]] = list
    values: TailPopUniqueList = TailPopUniqueList(
        1, 2, 3, on_duplicate='raise'
    )

    popped: object = values.pop(index)
    assert popped == 3
    assert vars(values)['indexes'] == [index]
    assert list(base.__iter__(values)) == [1, 2]
    assert sorted(vars(values)['_set']) == [1, 2]
    assert 3 not in values
    values.append(3)
    assert list(base.__iter__(values)) == [1, 2, 3]


class ErrorArmedHash:
    """A value whose ``__hash__`` raises a given error once it is armed."""

    def __init__(self) -> None:
        """Start unarmed."""
        self.error: BaseException | None = None

    def __hash__(self) -> int:
        """Raise the armed error, else hash by identity."""
        if self.error is not None:
            raise self.error

        return id(self)

    def __eq__(self, other: object) -> bool:
        """Compare by identity, as `object` does."""
        return True if other is self else NotImplemented


@pytest.mark.parametrize(
    'error', [ValueError('broken hash'), Halt()], ids=['error', 'halt']
)
def test_unique_list_pop_through_a_list_base_with_a_broken_hash(
    error: BaseException,
) -> None:
    """Build the membership again when the popped item cannot be hashed."""
    first: ErrorArmedHash = ErrorArmedHash()
    last: ErrorArmedHash = ErrorArmedHash()
    values: TailPopUniqueList = TailPopUniqueList(
        first, last, on_duplicate='raise'
    )
    last.error = error

    if isinstance(error, Exception):
        popped: object = values.pop(0)
        assert popped is last
    else:
        with pytest.raises(Halt):
            values.pop(0)

    assert list(values) == [first]
    assert member_ids(values) == [id(first)]
    last.error = None
    values.append(last)
    assert list(values) == [first, last]


class GuardedCastError(Exception):
    """A cast error that refuses an assignment of its context."""

    def __setattr__(self, name: str, value: object) -> None:
        """Refuse ``__context__``, store everything else."""
        if name == '__context__':
            raise RuntimeError('context refused')

        super().__setattr__(name, value)


@pytest.mark.parametrize('remove', ['popitem', 'pop'])
def test_lazy_casted_dict_put_back_keeps_a_guarded_cast_error(
    remove: str,
) -> None:
    """Raise the cast error even when it refuses its context (CONT-R8-05)."""
    # The error of the failed put-back was attached through attribute
    # assignment, which the `__setattr__` of the cast error refused, and
    # that `RuntimeError` replaced the cast error. The context is written
    # through the descriptor of `BaseException` now.
    key: BrokenHash = BrokenHash()
    error: GuardedCastError = GuardedCastError('10')

    def refusing(value: str) -> int:
        """Break the hash of the key and refuse the value."""
        key.broken = True
        raise error

    values: containers.LazyCastedDict[typing.Any, typing.Any] = (
        containers.LazyCastedDict(None, refusing)
    )
    values[key] = '10'
    with pytest.raises(GuardedCastError) as raised:
        if remove == 'pop':
            values.pop(key)
        else:
            values.popitem()

    assert raised.value is error
    context: object = vars(BaseException)['__context__'].__get__(error)
    assert isinstance(context, ValueError)
    assert context.args == ('broken hash',)


class SelfRaisingKey:
    """A key whose hash raises a given error once it is armed."""

    def __init__(self) -> None:
        """Start unarmed."""
        self.error: BaseException | None = None

    def __hash__(self) -> int:
        """Raise the armed error, else hash by identity."""
        if self.error is not None:
            raise self.error

        return id(self)

    def __eq__(self, other: object) -> bool:
        """Compare by identity."""
        return self is other


@pytest.mark.parametrize('remove', ['popitem', 'pop'])
def test_lazy_casted_dict_put_back_never_chains_an_error_to_itself(
    remove: str,
) -> None:
    """Leave the context alone when the put-back raises the cast error."""
    # The put-back failed with the very error of the cast, which then
    # became its own context.
    key: SelfRaisingKey = SelfRaisingKey()
    error: ArithmeticError = ArithmeticError('10')

    def refusing(value: str) -> int:
        """Arm the hash of the key with the error and raise it."""
        key.error = error
        raise error

    values: containers.LazyCastedDict[typing.Any, typing.Any] = (
        containers.LazyCastedDict(None, refusing)
    )
    values[key] = '10'
    with pytest.raises(ArithmeticError) as raised:
        if remove == 'pop':
            values.pop(key)
        else:
            values.popitem()

    assert raised.value is error
    assert error.__context__ is not error


@pytest.mark.parametrize('chain', ['holding', 'looping'])
def test_lazy_casted_dict_put_back_with_a_prepared_context(chain: str) -> None:
    """Attach the put-back failure once, also to a context that loops."""
    # A failure that the context of the cast error already holds is not
    # attached again, and a context that loops back to the cast error does
    # not keep the walk along it going.
    key: SelfRaisingKey = SelfRaisingKey()
    failure: LookupError = LookupError('hash')
    error: ArithmeticError = ArithmeticError('10')
    if chain == 'holding':
        error.__context__ = failure
    else:
        other: OSError = OSError('other')
        other.__context__ = error
        error.__context__ = other

    def refusing(value: str) -> int:
        """Arm the hash of the key and refuse the value."""
        key.error = failure
        raise error

    values: containers.LazyCastedDict[typing.Any, typing.Any] = (
        containers.LazyCastedDict(None, refusing)
    )
    values[key] = '10'
    with pytest.raises(ArithmeticError) as raised:
        values.pop(key)

    assert raised.value is error
    if chain == 'holding':
        assert error.__context__ is failure
        assert failure.__context__ is None
    else:
        assert error.__context__ is failure
        assert isinstance(failure.__context__, OSError)


@pytest.mark.parametrize(
    ('index', 'popped', 'left'),
    [
        (0, 10, [20, 30, 40]),
        (-4, 10, [20, 30, 40]),
        (3, 40, [10, 20, 30]),
        (-1, 40, [10, 20, 30]),
        (-2, None, [10, 20, 30, 40]),
        (1, None, [10, 20, 30, 40]),
    ],
)
def test_sliceable_deque_pop_reads_the_stored_length(
    index: int, popped: int | None, left: list[int]
) -> None:
    """Find the first and the last item by the stored length (CONT-R8-03)."""
    # -2 equals the negated length that the subclass reports, and it popped
    # the first item, while -2 addresses a middle item of the storage.
    values: ReportedLengthDeque = ReportedLengthDeque([10, 20, 30, 40])
    if popped is None:
        with pytest.raises(IndexError, match='Only index 0'):
            values.pop(index)
    else:
        item: int = values.pop(index)
        assert item == popped

    assert stored_items(values) == left


def instance_lookup(index: int) -> int:
    """A lookup stored on an instance, which subscription ignores."""
    return 99


@pytest.mark.parametrize('bounds', SUBCLASS_SLICES, ids=str)
@pytest.mark.parametrize('kind', [TenfoldDeque, containers.SliceableDeque])
def test_sliceable_deque_slice_ignores_an_instance_lookup(
    bounds: slice, kind: type[containers.SliceableDeque[int]]
) -> None:
    """Read a slice through the lookup of the class (CONT-R8-04)."""
    # The slice of a subclass with its own `__getitem__` bound the lookup
    # through ordinary attribute lookup, so a `__getitem__` stored on the
    # instance answered for every item, while an index ignores it, as
    # Python itself ignores it for subscription.
    values: containers.SliceableDeque[int] = kind(range(5))
    vars(values)['__getitem__'] = instance_lookup
    factor: int = 10 if kind is TenfoldDeque else 1
    part: containers.SliceableDeque[int] = values[bounds]
    expected: list[int] = [value * factor for value in list(range(5))[bounds]]

    assert values[1] == factor
    assert stored_items(part) == expected


class TailInsertMixin(list[typing.Any]):
    """A list base whose ``insert`` puts every value at the end."""

    failing: bool = False

    def insert(self, index: typing.SupportsIndex, value: typing.Any) -> None:
        """Insert at the end, whatever the index, then fail if asked to."""
        super().insert(len(self), value)
        if self.failing:
            raise OSError('inserted, then failed')


class TailInsertUniqueList(containers.UniqueList[typing.Any], TailInsertMixin):
    """A unique list whose ``insert`` reaches a base that appends."""


def test_unique_list_insert_through_a_base_takes_the_item_back() -> None:
    """Take back what a base inserted when it cannot enter (CONT-R8-01)."""
    # The duplicate check used the one working hash of the value, the base
    # put it at the end and adding it to the membership raised. The write
    # was taken back at the position that was asked for, which removed 1
    # and left [2, value] with 1 and 2 as members.
    values: TailInsertUniqueList = TailInsertUniqueList(1, 2)
    members: set[typing.Any] = vars(values)['_set']
    value: HashingOnce = HashingOnce()
    with pytest.raises(RuntimeError, match='after the first'):
        values.insert(0, value)

    base: type[list[typing.Any]] = list
    assert list(base.__iter__(values)) == [1, 2]
    assert vars(values)['_set'] is members
    assert sorted(members) == [1, 2]


def test_unique_list_insert_through_a_base_that_fails_after_the_write() -> (
    None
):
    """Keep the membership in step with a base that inserts, then raises."""
    values: TailInsertUniqueList = TailInsertUniqueList(1, 2)
    values.failing = True
    with pytest.raises(OSError, match='inserted, then failed'):
        values.insert(0, 3)

    base: type[list[typing.Any]] = list
    assert list(base.__iter__(values)) == [1, 2, 3]
    assert sorted(vars(values)['_set']) == [1, 2, 3]
    values.failing = False
    values.insert(0, 3)
    assert list(base.__iter__(values)) == [1, 2, 3]


class WaywardListMixin(list[typing.Any]):
    """A list base whose writes do something else than they are asked to.

    ``clear`` keeps the first item, ``pop`` returns ten times the item it
    removes, ``__init__`` stores 0 first, an item assignment writes at
    position 0, a deletion deletes the last item, ``append`` appends the
    value twice and ``reverse`` appends 99 after reversing. With
    ``failing`` set, every write raises after it is done.
    """

    failing: bool = False

    def done(self) -> None:
        """Raise after a write, when asked to."""
        if vars(self).get('failing'):
            raise OSError('written, then failed')

    def __init__(self, *args: typing.Any) -> None:
        """Start with 0."""
        super().__init__(*args)
        LIST_BASE.append(self, 0)
        self.done()

    def clear(self) -> None:
        """Remove every item but the first."""
        LIST_BASE.__delitem__(self, slice(1, None))
        self.done()

    def pop(self, index: typing.SupportsIndex = -1) -> typing.Any:
        """Remove the item and return ten times its value."""
        value: typing.Any = super().pop(index)
        self.done()
        return value * 10

    @typing.overload
    def __setitem__(
        self, indices: typing.SupportsIndex, values: typing.Any
    ) -> None:
        """Overload: an integer index."""

    @typing.overload
    def __setitem__(
        self, indices: slice, values: collections.abc.Iterable[typing.Any]
    ) -> None:
        """Overload: a slice."""

    def __setitem__(
        self, indices: typing.SupportsIndex | slice, values: typing.Any
    ) -> None:
        """Write at position 0, or at the start for a slice."""
        if isinstance(indices, slice):
            items: list[typing.Any] = list(values)
            LIST_BASE.__setitem__(self, slice(0, len(items)), items)
        else:
            LIST_BASE.__setitem__(self, 0, values)

        self.done()

    def __delitem__(self, index: typing.SupportsIndex | slice) -> None:
        """Delete the last item."""
        LIST_BASE.__delitem__(self, -1)
        self.done()

    def remove(self, value: typing.Any) -> None:
        """Remove the last item, whatever the value."""
        LIST_BASE.__delitem__(self, -1)
        self.done()

    def append(self, value: typing.Any) -> None:
        """Append the value twice."""
        LIST_BASE.append(self, value)
        LIST_BASE.append(self, value)
        self.done()

    def reverse(self) -> None:
        """Reverse and append 99."""
        super().reverse()
        LIST_BASE.append(self, 99)
        self.done()


class WaywardUniqueList(containers.UniqueList[typing.Any], WaywardListMixin):
    """A unique list whose list base writes its own way."""

    def __init__(self, *args: typing.Any, **kwargs: typing.Any) -> None:
        """Initialise as ``UniqueList`` does.

        ``UniqueList.__init__`` calls the ``__init__`` of the mixin through
        ``super()``, as a list base after it that defines one, so ``wayward``
        starts with the 0 that the mixin stores.
        """
        super().__init__(*args, **kwargs)


def wayward(*values: int) -> WaywardUniqueList:
    """Return a wayward list that stores 0 and the values."""
    created: WaywardUniqueList = WaywardUniqueList(on_duplicate='raise')
    base: type[list[typing.Any]] = list
    base.extend(created, values)
    vars(created)['_set'] = set(base.__iter__(created))
    return created


#: A write to ``wayward(1, 2, 3)``, which stores ``[0, 1, 2, 3]``, and the
#: items the list stores after it.
WAYWARD_WRITES: dict[
    str,
    tuple[
        collections.abc.Callable[[WaywardUniqueList], object],
        list[int],
    ],
] = {
    'clear': (lambda values: values.clear(), [0]),
    'pop': (lambda values: values.pop(1), [0, 2, 3]),
    'assign': (lambda values: values.__setitem__(2, 9), [9, 1, 2, 3]),
    'assign slice': (
        lambda values: values.__setitem__(slice(2, 4), [8, 9]),
        [8, 9, 2, 3],
    ),
    'delete': (lambda values: values.__delitem__(1), [0, 1, 2]),
    'delete slice': (
        lambda values: values.__delitem__(slice(0, 2)),
        [0, 1, 2],
    ),
    'remove': (lambda values: values.remove(1), [0, 1, 2]),
    'reverse': (lambda values: values.reverse(), [3, 2, 1, 0, 99]),
}


@pytest.mark.parametrize('failing', [False, True], ids=['returns', 'raises'])
@pytest.mark.parametrize('write', WAYWARD_WRITES)
def test_unique_list_membership_follows_a_wayward_list_base(
    write: str, failing: bool
) -> None:
    """Take the membership from what the base wrote (R9-CONTAINER-01)."""
    # The membership followed the arguments of the write or what the base
    # returned, not what the base did: `clear` emptied it while 0 stayed,
    # `pop` released 10 instead of 1, an assignment released the item at
    # the position it was asked for. On the exceptional exit of the base
    # the membership was not updated at all (R9C-R3-01).
    change: collections.abc.Callable[[WaywardUniqueList], object]
    stored: list[int]
    change, stored = WAYWARD_WRITES[write]
    values: WaywardUniqueList = wayward(1, 2, 3)
    values.failing = failing
    if failing:
        with pytest.raises(OSError, match='written, then failed'):
            change(values)
    else:
        change(values)

    base: type[list[typing.Any]] = list
    assert list(base.__iter__(values)) == stored
    assert member_ids(values) == sorted(map(id, stored))


def test_unique_list_pop_through_a_base_returns_what_it_returns() -> None:
    """Return what the base returns and release what left the list."""
    values: WaywardUniqueList = wayward(1, 2, 3)
    popped: int = values.pop()

    assert popped == 30
    assert sorted(vars(values)['_set']) == [0, 1, 2]
    values.insert(0, 3)
    base: type[list[typing.Any]] = list
    assert list(base.__iter__(values)) == [3, 0, 1, 2]


def test_unique_list_init_through_a_base() -> None:
    """Make what the ``__init__`` of a base stores a member."""
    values: WaywardUniqueList = WaywardUniqueList(on_duplicate='raise')

    assert list(values) == [0]
    assert sorted(vars(values)['_set']) == [0]
    values.insert(1, 5)
    WaywardUniqueList.__init__(values, on_duplicate='raise')
    assert list(values) == [0]
    assert sorted(vars(values)['_set']) == [0]
    with pytest.raises(ValueError, match='Duplicate value: 0'):
        values.insert(0, 0)


def test_unique_list_init_through_a_base_that_raises() -> None:
    """Follow what the ``__init__`` of a base stored before it raised."""
    values: WaywardUniqueList = wayward(1)
    vars(values)['failing'] = True
    with pytest.raises(OSError, match='written, then failed'):
        WaywardUniqueList.__init__(values, on_duplicate='raise')

    assert list(values) == [0]
    assert sorted(vars(values)['_set']) == [0]


def test_unique_list_append_through_a_base_that_duplicates() -> None:
    """Put the list back when a base stores the appended value twice."""
    values: WaywardUniqueList = wayward(1)
    members: set[typing.Any] = vars(values)['_set']
    with pytest.raises(ValueError, match='Duplicate value: 5'):
        values.append(5)

    assert list(values) == [0, 1]
    assert vars(values)['_set'] is members
    assert sorted(members) == [0, 1]


def test_unique_list_append_takes_back_a_value_that_cannot_enter() -> None:
    """Take an appended value back when its second hash raises."""
    values: containers.UniqueList[typing.Any] = containers.UniqueList(1, 2)
    members: set[typing.Any] = vars(values)['_set']
    with pytest.raises(RuntimeError, match='after the first'):
        values.append(HashingOnce())

    assert list(values) == [1, 2]
    assert vars(values)['_set'] is members
    assert sorted(members) == [1, 2]


def test_unique_list_reverse() -> None:
    """Reverse like a list and keep the members."""
    values: containers.UniqueList[int] = containers.UniqueList(
        1, 2, 3, on_duplicate='raise'
    )
    values.reverse()

    assert values == [3, 2, 1]
    assert sorted(vars(values)['_set']) == [1, 2, 3]


class RestoringListMixin(list[typing.Any]):
    """A list base whose ``__setstate__`` stores an item of its own."""

    extra: typing.Any
    failing: bool

    def __setstate__(self, state: dict[str, typing.Any]) -> None:
        """Restore the attributes, store the extra item, maybe fail."""
        vars(self).update(state)
        LIST_BASE.append(self, self.extra)
        if self.failing:
            raise OSError('restored, then failed')


class RestoringUniqueList(
    containers.UniqueList[typing.Any], RestoringListMixin
):
    """A unique list whose list base restores its state."""

    extra: typing.Any = 99
    failing: bool = False


@pytest.mark.parametrize('failing', [False, True], ids=['returns', 'raises'])
def test_unique_list_setstate_follows_a_base_on_both_exits(
    failing: bool,
) -> None:
    """Build the membership after a base restored the state (R9C-R3-01)."""
    # The membership was built after the `__setstate__` of the base only
    # when it returned, so a base that stored an item and raised left that
    # item in the list without being a member.
    values: RestoringUniqueList = RestoringUniqueList(1, 2)
    state: dict[str, typing.Any] = {'failing': failing}
    if failing:
        with pytest.raises(OSError, match='restored, then failed'):
            values.__setstate__(state)
    else:
        values.__setstate__(state)

    base: type[list[typing.Any]] = list
    assert list(base.__iter__(values)) == [1, 2, 99]
    assert sorted(vars(values)['_set']) == [1, 2, 99]


@pytest.mark.parametrize('failing', [False, True], ids=['returns', 'raises'])
def test_unique_list_setstate_puts_back_what_cannot_be_a_member(
    failing: bool,
) -> None:
    """Put the list back when a base restores a duplicate (R9C-R3-01)."""
    # A set of the stored items swallowed the duplicate, so the list held
    # 1 twice with one member for both.
    values: RestoringUniqueList = RestoringUniqueList(1, 2)
    members: set[typing.Any] = vars(values)['_set']
    state: dict[str, typing.Any] = {'extra': 1, 'failing': failing}
    raised: pytest.ExceptionInfo[BaseException]
    if failing:
        with pytest.raises(OSError, match='restored, then failed') as raised:
            values.__setstate__(state)

        context: object = raised.value.__context__
        assert isinstance(context, ValueError)
        assert str(context) == 'Duplicate value: 1'
    else:
        with pytest.raises(ValueError, match='Duplicate value: 1'):
            values.__setstate__(state)

    base: type[list[typing.Any]] = list
    assert list(base.__iter__(values)) == [1, 2]
    assert vars(values)['_set'] is members
    assert sorted(members) == [1, 2]


class FlakyEqual:
    """An item of a shared hash that equals any other one only once."""

    def __init__(self) -> None:
        """Start before the first comparison."""
        self.compared: bool = False

    def __hash__(self) -> int:
        """Share one hash with every other such item."""
        return 13

    def __eq__(self, other: object) -> bool:
        """Equal another item the first time, then by identity."""
        if other is self:
            return True

        first: bool = not self.compared
        self.compared = True
        return first


def test_unique_list_setstate_with_a_comparison_that_changes() -> None:
    """Take the membership of the second look at items that compare twice."""
    # The items are first put in one set, where the comparison makes them
    # equal, and then looked at one by one to name the duplicate, where it
    # no longer does. Such an item is not supported, the membership is
    # what the second look gave.
    first: FlakyEqual = FlakyEqual()
    second: FlakyEqual = FlakyEqual()
    values: containers.UniqueList[typing.Any] = containers.UniqueList()
    base: type[list[typing.Any]] = list
    base.extend(values, [first, second])
    values.__setstate__({})

    assert member_ids(values) == sorted(map(id, (first, second)))


@pytest.mark.parametrize(
    'armed',
    ['survivor', 'removed', 'both'],
)
def test_unique_list_pop_through_a_base_with_armed_hashes(armed: str) -> None:
    """Keep the pop whatever the membership does (R9E/R9F-CONTAINER-01)."""
    # A removal that succeeded in the storage is kept and returns its
    # item, as B23 states. The removed item leaves the membership by
    # `discard`. When its hash raises, the membership is built from the
    # survivors, and when that raises as well, the membership of before
    # the pop is kept, with the popped item in it, as in 4.2.2.
    first: ErrorArmedHash = ErrorArmedHash()
    last: ErrorArmedHash = ErrorArmedHash()
    values: TailPopUniqueList = TailPopUniqueList(
        first, last, on_duplicate='raise'
    )
    members: set[ErrorArmedHash] = vars(values)['_set']
    error: ValueError = ValueError('broken hash')
    if armed in {'survivor', 'both'}:
        first.error = error
    if armed in {'removed', 'both'}:
        last.error = error

    popped: ErrorArmedHash = values.pop(0)

    assert popped is last
    base: type[list[typing.Any]] = list
    assert list(base.__iter__(values)) == [first]
    if armed == 'both':
        assert vars(values)['_set'] is members
        assert member_ids(values) == sorted(map(id, (first, last)))
    else:
        assert member_ids(values) == [id(first)]


@pytest.mark.parametrize('remove', ['pop', 'delete', 'remove'])
def test_unique_list_removal_keeps_the_membership_without_survivors(
    remove: str,
) -> None:
    """Keep the membership when the survivors cannot be members (R9F)."""
    # The removed item and a survivor can no longer be hashed, so the
    # membership can be neither updated nor built again. The removal is
    # kept and the membership of before it as well, as in 4.2.2, for every
    # kind of removal that does not go through a list base.
    first: ErrorArmedHash = ErrorArmedHash()
    second: ErrorArmedHash = ErrorArmedHash()
    third: ErrorArmedHash = ErrorArmedHash()
    values: containers.UniqueList[ErrorArmedHash] = containers.UniqueList(
        first, second, third
    )
    members: set[ErrorArmedHash] = vars(values)['_set']
    error: ValueError = ValueError('broken hash')
    first.error = error
    second.error = error
    if remove == 'pop':
        popped: ErrorArmedHash = values.pop(1)
        assert popped is second
    elif remove == 'delete':
        del values[1]
    else:
        values.remove(second)

    base: type[list[typing.Any]] = list
    assert list(base.__iter__(values)) == [first, third]
    assert vars(values)['_set'] is members
    assert member_ids(values) == sorted(map(id, (first, second, third)))


class Labelled:
    """An object of a fixed hash that equals others of the same label."""

    def __init__(self, label: str) -> None:
        """Store the label, which can change later."""
        self.label: str = label

    def __hash__(self) -> int:
        """Return one hash for every label."""
        return 7

    def __eq__(self, other: object) -> bool:
        """Compare the labels."""
        return isinstance(other, Labelled) and other.label == self.label


#: An assignment that replaces the only item of a list with ``new``.
EQUAL_REPLACEMENTS: dict[
    str,
    collections.abc.Callable[
        [containers.UniqueList[Labelled], Labelled], None
    ],
] = {
    'index': lambda values, new: values.__setitem__(0, new),
    'slice': lambda values, new: values.__setitem__(slice(None, 1), [new]),
    'extended slice': lambda values, new: values.__setitem__(
        slice(None, None, -1), [new]
    ),
}


@pytest.mark.parametrize(
    'assign', EQUAL_REPLACEMENTS.values(), ids=list(EQUAL_REPLACEMENTS)
)
def test_unique_list_equal_replacement_becomes_the_member(
    assign: collections.abc.Callable[
        [containers.UniqueList[Labelled], Labelled], None
    ],
) -> None:
    """Make an equal object that replaces an item its member (CONT-R8-02)."""
    # `new` equals `old`, so the assignment is allowed, and `new` is what
    # the list stores. The membership kept `old`, so once `old` changed
    # its label after it had left the list, `new` was no longer found and
    # could be appended a second time (R9-CONTAINER-02 for the slices).
    old: Labelled = Labelled('spam')
    new: Labelled = Labelled('spam')
    values: containers.UniqueList[Labelled] = containers.UniqueList(
        old, on_duplicate='raise'
    )
    assign(values, new)
    old.label = 'eggs'

    assert list(values) == [new]
    assert member_ids(values) == [id(new)]
    assert new in values
    with pytest.raises(ValueError, match='Duplicate value'):
        values.append(new)


class ShiftingHash:
    """An object whose hash can change after it was added."""

    def __init__(self) -> None:
        """Start with the identity as the hash."""
        self.shift: int = 0

    def __hash__(self) -> int:
        """Return the identity plus the shift."""
        return id(self) + self.shift

    def __eq__(self, other: object) -> bool:
        """Compare by identity, as `object` does."""
        return True if other is self else NotImplemented


@pytest.mark.parametrize(
    ('part', 'reuse'),
    [
        (slice(None), True),
        (slice(None), False),
        (slice(0, 1), True),
        (slice(0, 1), False),
        (slice(None, None, 2), True),
        (slice(None, None, 2), False),
    ],
    ids=[
        'all-same',
        'all-other',
        'one-same',
        'one-other',
        'step-same',
        'step-other',
    ],
)
def test_unique_list_slice_assignment_over_an_item_whose_hash_shifted(
    part: slice, reuse: bool
) -> None:
    """Leave one member per stored item when a replaced hash changed."""
    # The replaced items left the membership by the hash they have now,
    # which missed the entry of an item whose hash changed after it was
    # added, so it stayed a member next to the new values: `u[:] = [item]`
    # left two entries for one stored object, as in 4.2.2 (CONT-R15-02).
    item: ShiftingHash = ShiftingHash()
    other: ShiftingHash = ShiftingHash()
    values: containers.UniqueList[typing.Any] = containers.UniqueList(
        item, 'spam', on_duplicate='raise'
    )
    item.shift = 1
    new: ShiftingHash = item if reuse else other
    values[part] = [new]

    stored: list[typing.Any] = list(LIST_BASE.__iter__(values))
    assert stored == ([new] if part == slice(None) else [new, 'spam'])
    assert len(vars(values)['_set']) == len(stored)
    assert_membership_follows(values)
    if not reuse:
        values.append(item)
        assert list(LIST_BASE.__iter__(values))[-1] is item
        assert_membership_follows(values)


def test_unique_list_slice_assignment_of_a_survivor_whose_hash_changed() -> (
    None
):
    """Store an item twice when its hash changed and it is assigned again."""
    # A stored item whose hash changed is found by its old hash only, so
    # the check for duplicates misses it as it stays at another position,
    # and the slice stores it twice, as 4.2.2 does (CONT-R20-SLICE-HASH,
    # report only). Finding it would cost an identity scan of the items
    # that stay on every slice assignment. The test pins the result.
    item: ShiftingHash = ShiftingHash()
    values: containers.UniqueList[typing.Any] = containers.UniqueList(
        1, item, on_duplicate='raise'
    )
    item.shift = 1
    values[0:1] = [item]

    stored: list[typing.Any] = list(LIST_BASE.__iter__(values))
    assert len(stored) == 2
    assert stored[0] is item
    assert stored[1] is item
    assert len(vars(values)['_set']) == 2


def test_unique_list_slice_assignment_refuses_before_a_rebuild() -> None:
    """Refuse a duplicate that the rebuild finds, before the list changes."""
    # Both items changed their hash, so the check for duplicates misses
    # the second one as a new value, and only the membership that is built
    # for the missed entry of the first one sees it twice.
    first: ShiftingHash = ShiftingHash()
    second: ShiftingHash = ShiftingHash()
    values: containers.UniqueList[typing.Any] = containers.UniqueList(
        first, second, 'spam', on_duplicate='raise'
    )
    members: set[typing.Any] = vars(values)['_set']
    first.shift = 1
    second.shift = 1
    with pytest.raises(ValueError, match='Duplicate value'):
        values[0:1] = [second]

    assert list(LIST_BASE.__iter__(values)) == [first, second, 'spam']
    assert vars(values)['_set'] is members


def test_unique_list_removal_passes_on_an_interrupt_of_the_rebuild() -> None:
    """Keep the membership and raise an interruption of the rebuild."""
    first: ErrorArmedHash = ErrorArmedHash()
    second: ErrorArmedHash = ErrorArmedHash()
    third: ErrorArmedHash = ErrorArmedHash()
    values: containers.UniqueList[ErrorArmedHash] = containers.UniqueList(
        first, second, third
    )
    members: set[ErrorArmedHash] = vars(values)['_set']
    second.error = ValueError('broken hash')
    first.error = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        values.pop(1)

    base: type[list[typing.Any]] = list
    assert list(base.__iter__(values)) == [first, third]
    assert vars(values)['_set'] is members
    first.error = None
    second.error = None
    assert member_ids(values) == sorted(map(id, (first, second, third)))


def test_unique_list_base_pop_of_an_item_whose_hash_shifted() -> None:
    """Build the membership from the survivors when a hash changed."""
    # Taking the popped item out of the membership finds nothing, because
    # its hash changed after it was added.
    first: ShiftingHash = ShiftingHash()
    last: ShiftingHash = ShiftingHash()
    values: TailPopUniqueList = TailPopUniqueList(first, last)
    last.shift = 1

    popped: object = values.pop(0)
    assert popped is last
    assert member_ids(values) == [id(first)]


def test_unique_list_base_assignment_of_an_item_whose_hash_shifted() -> None:
    """Build the membership from the items when a replaced hash changed."""
    shifted: ShiftingHash = ShiftingHash()
    values: WaywardUniqueList = wayward()
    base: type[list[typing.Any]] = list
    base.__setitem__(values, slice(None), [shifted, 1])
    vars(values)['_set'] = {shifted, 1}
    shifted.shift = 1
    # The base writes at position 0, which holds `shifted`.
    values[1] = 9

    assert list(base.__iter__(values)) == [9, 1]
    assert sorted(vars(values)['_set']) == [1, 9]


def test_unique_list_base_that_duplicates_and_raises() -> None:
    """Raise the error of the base with the duplicate as its context."""
    values: WaywardUniqueList = wayward(1)
    members: set[int] = vars(values)['_set']
    vars(values)['failing'] = True
    with pytest.raises(OSError, match='written, then failed') as raised:
        values.append(5)

    context: object = raised.value.__context__
    assert isinstance(context, ValueError)
    assert str(context) == 'Duplicate value: 5'
    base: type[list[typing.Any]] = list
    assert list(base.__iter__(values)) == [0, 1]
    assert vars(values)['_set'] is members
    assert sorted(members) == [0, 1]


class FailingTailPopMixin(list[typing.Any]):
    """A list base whose ``pop`` removes the last item and then raises."""

    def pop(self, index: typing.SupportsIndex = -1) -> typing.Any:
        """Remove the last item, then raise."""
        LIST_BASE.pop(self)
        raise OSError('popped, then failed')


class FailingTailPopUniqueList(
    containers.UniqueList[typing.Any], FailingTailPopMixin
):
    """A unique list whose list base pops and then raises."""


def test_unique_list_failed_pop_through_a_base_keeps_an_interrupt() -> None:
    """Raise the error of the base with an interruption as its context."""
    first: ErrorArmedHash = ErrorArmedHash()
    last: ErrorArmedHash = ErrorArmedHash()
    values: FailingTailPopUniqueList = FailingTailPopUniqueList(first, last)
    members: set[ErrorArmedHash] = vars(values)['_set']
    last.error = ValueError('broken hash')
    first.error = KeyboardInterrupt()
    with pytest.raises(OSError, match='popped, then failed') as raised:
        values.pop()

    assert isinstance(raised.value.__context__, KeyboardInterrupt)
    base: type[list[typing.Any]] = list
    assert list(base.__iter__(values)) == [first]
    assert vars(values)['_set'] is members


class MeddlingReverseMixin(list[typing.Any]):
    """A list base whose ``reverse`` adds a member and takes the item out."""

    def reverse(self) -> None:
        """Append through the unique list, then pop through `list`."""
        self.append(99)
        LIST_BASE.pop(self)


class MeddlingUniqueList(
    containers.UniqueList[typing.Any], MeddlingReverseMixin
):
    """A unique list whose list base meddles with the membership."""


def test_unique_list_base_that_changes_only_the_membership() -> None:
    """Put the members of before back when the storage did not change."""
    values: MeddlingUniqueList = MeddlingUniqueList(1, 2)
    members: set[int] = vars(values)['_set']
    values.reverse()

    assert list(values) == [1, 2]
    assert vars(values)['_set'] is members
    assert sorted(members) == [1, 2]
    assert 99 not in values


# The label of a caller's value in an error message (R1, R9-ERROR-01). The
# tests below follow the ones of the helper of the logger branch, which the
# helpers of this package are folded into after 5.0. The hostile values
# record every hook that is called on them and raise from it, and each test
# checks that the record stays empty.

label: collections.abc.Callable[[object], str] = vars(containers)['_label']
text: collections.abc.Callable[[object], str] = vars(containers)['_text']


#: The hooks that a hostile value records and raises from.
HOOKS: tuple[str, ...] = (
    '__getattribute__',
    '__getattr__',
    '__repr__',
    '__str__',
    '__format__',
    '__eq__',
    '__hash__',
    '__len__',
    '__iter__',
    '__getitem__',
    '__float__',
    '__index__',
    '__int__',
    '__bytes__',
    'bit_length',
    'items',
    'keys',
    'utcoffset',
    'tzname',
    'dst',
)


class Calls:
    """The hooks that were called, and whether they raise yet.

    A hostile value is created first and armed after, so that its own
    construction may use its hooks.
    """

    def __init__(self) -> None:
        """Start unarmed, with no calls."""
        self.armed: bool = False
        self.names: list[str] = []


def hostile(
    base: type, calls: Calls, name: str = 'Hostile', **extra: object
) -> type:
    """Return a subclass of ``base`` whose hooks record and raise.

    Args:
        base: The class to derive from.
        calls: Where the calls are recorded.
        name: The name of the new class.
        **extra: More class attributes.

    Returns:
        The new class.
    """

    def hook(hook_name: str) -> typing.Any:
        """Return a hook that records ``hook_name`` once armed."""
        original: typing.Any = getattr(base, hook_name, None)

        def run(self: object, *args: object, **kwargs: object) -> object:
            if calls.armed:
                calls.names.append(hook_name)
                raise RuntimeError(f'hook {hook_name} was called')

            if original is None:
                raise AttributeError(hook_name)
            return original(self, *args, **kwargs)

        return run

    namespace: dict[str, object] = {name: hook(name) for name in HOOKS}
    namespace.update(extra)
    return type(name, (base,), namespace)


@pytest.fixture
def calls() -> Calls:
    """Return a fresh record of calls."""
    return Calls()


#: Builtin values whose label is their ``repr`` on every interpreter.
TZ: datetime.timezone = datetime.timezone(datetime.timedelta(hours=1), 'X')
PLAIN: list[object] = [
    None,
    True,
    False,
    5,
    -3,
    1.5,
    float('nan'),
    1j,
    'x',
    "a'b",
    b'y',
    bytearray(b'z'),
    decimal.Decimal('1.5'),
    decimal.Decimal('-sNaN'),
    fractions.Fraction(-1, 3),
    datetime.date(2000, 1, 2),
    datetime.datetime(2000, 1, 2, 3, 4, 5, 6, tzinfo=TZ, fold=1),
    datetime.datetime(2000, 1, 2, tzinfo=datetime.timezone.utc),
    datetime.datetime(2000, 1, 2, 3, 4, 0, 7),
    datetime.datetime(2000, 1, 2, 3, 4, 8),
    datetime.time(1, 2),
    datetime.time(
        1,
        2,
        3,
        4,
        tzinfo=datetime.timezone(datetime.timedelta(hours=-1)),
        fold=1,
    ),
    datetime.timedelta(0),
    datetime.timedelta(-1, 5),
    datetime.timedelta(microseconds=1),
    int,
    datetime.datetime,
    Calls,
    [1, [2]],
    (1,),
    (),
    [],
    {},
    {1: 'a'},
    ('a', 2.5, None),
]


@pytest.mark.parametrize('value', PLAIN, ids=repr)
def test_label_builtin_values_keep_their_repr(value: object) -> None:
    """Show a builtin value as its ``repr`` shows it (R1)."""
    assert label(value) == repr(value)


def test_label_int_beyond_the_digit_limit() -> None:
    """Describe an int with too many digits by its size."""
    assert label(10**5000) == '<int of 16610 bits>'


def test_label_int_subclass_whose_hooks_raise(calls: Calls) -> None:
    """Read an int subclass through ``int`` itself (PR4-R8-05).

    The formatter caught the error of the ``repr``, then called the
    overridden ``bit_length`` and leaked its error.
    """
    number: type = hostile(int, calls)
    small: object = number(5)
    huge: object = number(10**5000)
    calls.armed = True
    assert label(small) == '5'
    assert label(huge) == '<int of 16610 bits>'
    assert calls.names == []


@pytest.mark.parametrize(
    ('base', 'value', 'expected'),
    [
        (float, 2.5, '2.5'),
        (complex, 1j, '1j'),
        (str, 'spam', "'spam'"),
        (bytes, b'spam', "b'spam'"),
    ],
)
def test_label_scalar_subclass_whose_hooks_raise(
    calls: Calls, base: type, value: object, expected: str
) -> None:
    """Show the stored value of a subclass of a builtin scalar (R1)."""
    instance: object = hostile(base, calls)(value)
    calls.armed = True
    assert label(instance) == expected
    assert calls.names == []


def test_label_bytearray_subclass_whose_hooks_raise(calls: Calls) -> None:
    """Show a bytearray subclass as the builtin ``repr`` does (R1)."""
    instance: object = hostile(bytearray, calls, 'Buffer')(b'spam')
    calls.armed = True
    assert label(instance) == "Buffer(b'spam')"
    assert calls.names == []


def test_label_decimal_subclass_whose_hooks_raise(calls: Calls) -> None:
    """Show a Decimal subclass only where ``Decimal`` is native (R1).

    Where ``Decimal.__str__`` is written in Python, as on PyPy, it reads
    the value through the instance, which the subclass intercepts, so the
    value is shown by its type there.
    """
    instance: object = hostile(decimal.Decimal, calls, 'Money')('1.50')
    calls.armed = True
    python_level: bool = isinstance(
        vars(decimal.Decimal)['__str__'], types.FunctionType
    )
    expected: str = "Decimal('1.50')"
    if python_level:
        expected = '<Money object>'
    assert label(instance) == expected
    assert calls.names == []


def test_label_decimal_of_a_caller_context() -> None:
    """Write a plain Decimal without the letter case of the caller."""
    with decimal.localcontext() as context:
        context.capitals = 0
        assert label(decimal.Decimal('1E+5')) in (
            "Decimal('1E+5')",
            "Decimal('1e+5')",
        )


def test_label_fraction_subclass_whose_hooks_raise(calls: Calls) -> None:
    """Read a Fraction subclass through its slots (R1)."""
    instance: object = hostile(fractions.Fraction, calls)(-1, 3)
    calls.armed = True
    assert label(instance) == 'Fraction(-1, 3)'
    assert calls.names == []


def fresh_fractions() -> types.ModuleType:
    """Load the ``fractions`` module a second time, apart from the first."""
    spec: typing.Any = importlib.util.find_spec('fractions')
    module: types.ModuleType = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('loaded', ['again', 'missing'])
def test_label_fraction_of_another_load(
    loaded: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Write a Fraction whatever load of ``fractions`` is current (R13-B)."""
    # A Fraction was told by identity with the class in `sys.modules`, so
    # one made before the module was loaded again, or while it was out of
    # `sys.modules`, was labelled by its type.
    old: object = fractions.Fraction(-1, 3)
    if loaded == 'again':
        monkeypatch.setitem(sys.modules, 'fractions', fresh_fractions())
    else:
        monkeypatch.delitem(sys.modules, 'fractions')

    assert [label(old), text(old)] == ['Fraction(-1, 3)', '-1/3']


@pytest.mark.parametrize(
    'namespace',
    [
        {'__module__': 'fractions'},
        {'__module__': 'spam', '__slots__': ('_numerator', '_denominator')},
        {'__module__': 'fractions', '_numerator': 1, '_denominator': 3},
    ],
    ids=['no-slots', 'other-module', 'plain-attributes'],
)
def test_label_fraction_lookalike_by_type(
    namespace: dict[str, object],
) -> None:
    """Write a class named Fraction without its slots by its type."""
    lookalike: object = type('Fraction', (), namespace)()

    assert label(lookalike) == '<Fraction object>'


def test_label_of_a_fraction_named_with_a_str_subclass() -> None:
    """Compare the name of a class named ``Fraction`` as plain text."""
    # A class named `Fraction` of the module `fractions`, with both slots,
    # whose name is of a `str` subclass that refuses to be compared, ran
    # the `__eq__` of its name, as `==` asks the left side (CONT-R15-05).
    # The name is compared with the method of `str` now, as text, so the
    # class is told like any class with the slots of `Fraction` in a
    # `fractions` module and written from them. A module of such a subclass
    # is refused by its type before it is compared, and the class is then
    # labelled by its type.
    calls: list[str] = []

    class Name(str):
        """A name that refuses to be compared."""

        def __eq__(self, other: object) -> bool:
            """Record the call and raise."""
            calls.append('__eq__')
            raise RuntimeError('__eq__ of the name')

        def __ne__(self, other: object) -> bool:
            """Record the call and raise."""
            calls.append('__ne__')
            raise RuntimeError('__ne__ of the name')

        __hash__ = str.__hash__

    class Fraction:
        """A class with the slots of ``fractions.Fraction``."""

        __slots__ = ('_denominator', '_numerator')

    Fraction.__name__ = Name('Fraction')
    Fraction.__qualname__ = 'Fraction'
    Fraction.__module__ = 'fractions'
    value: typing.Any = Fraction()
    value._numerator = 1
    value._denominator = 2

    assert label(value) == 'Fraction(1, 2)'
    assert text(value) == '1/2'
    assert label([value]) == '[Fraction(1, 2)]'
    Fraction.__module__ = Name('fractions')
    assert label(value) == '<Fraction object>'
    assert calls == []


@pytest.mark.parametrize(
    'target', ['__module__', '_numerator', '_denominator']
)
def test_label_of_a_fraction_with_a_colliding_key(target: str) -> None:
    """Tell a Fraction without comparing a key of its class."""
    # The test of a Fraction looked the two slots and `__module__` up in the
    # namespace of every class of the value, and a lookup compares a stored
    # key of the same hash with the name. A `str` subclass key ran its
    # `__eq__` there (CVF-FINAL-01). Only a namespace of exact `str` keys is
    # asked now, so such a class is no Fraction and gets the label of its
    # type. PyPy stores the key as an exact `str`, so there it is a Fraction.
    calls: list[str] = []
    pretender: typing.Any = colliding.make_class(
        'Fraction',
        (),
        {
            '__slots__': ('_numerator', '_denominator'),
            '__module__': 'fractions',
        },
        target,
        calls,
    )
    value: typing.Any = object.__new__(pretender)
    value._numerator = 1
    value._denominator = 2
    # Setting the slots looks them up in the namespace of the class, which
    # compares the key too: no call of this package.
    calls.clear()
    expected: tuple[str, str] = ('Fraction(1, 2)', '1/2')
    if colliding.has_colliding_key(pretender):
        expected = ('<Fraction object>', '<Fraction object>')

    assert label(value) == expected[0]
    assert text(value) == expected[1]
    assert label([value]) == f'[{expected[0]}]'
    assert calls == []


def test_fraction_classes_are_checked_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Scan the namespace of a Fraction class once."""
    # The check for keys of another type than `str` reads every key, so the
    # verdict is kept per class (CVF-FINAL-01). The test starts from an
    # empty cache and counts the scans, and each label is bound before the
    # cache is looked at, because writing the label writes the cache
    # (CONT-R20-CACHE-ASSERT).
    recognised: dict[int, typing.Any] = {}
    monkeypatch.setattr(containers, '_FRACTION_CLASSES', recognised)
    scans: list[object] = []
    exact_names: collections.abc.Callable[[object], bool] = vars(containers)[
        '_exact_names'
    ]

    def counting(namespace: object) -> bool:
        scans.append(namespace)
        return exact_names(namespace)

    monkeypatch.setattr(containers, '_exact_names', counting)
    first: str = label(fractions.Fraction(1, 2))
    assert first == 'Fraction(1, 2)'
    assert len(scans) == 1
    assert list(recognised) == [id(fractions.Fraction)]
    assert recognised[id(fractions.Fraction)]() is fractions.Fraction

    again: str = label(fractions.Fraction(1, 3))
    assert again == 'Fraction(1, 3)'
    assert len(scans) == 1
    assert list(recognised) == [id(fractions.Fraction)]


def test_label_of_a_class_with_a_colliding_module_key() -> None:
    """Write a class whose namespace holds a key that collides first."""
    # `type.__module__` looks `__module__` up in the namespace of the class,
    # and a key of a `str` subclass with its hash, stored before the exact
    # key, answered that lookup with its own `__eq__` when the class itself
    # was labelled (CONT-R20-CLASS-LABEL-COLLISION). The namespace is read
    # by iteration now. PyPy stores the key as an exact `str`.
    calls: list[str] = []
    key: colliding.CollidingKey = colliding.colliding_key('__module__', calls)
    kind: type = type('Spam', (), {key: None, '__module__': 'ham'})
    key.armed = True
    values: containers.UniqueList[object] = containers.UniqueList(
        kind, on_duplicate='raise'
    )

    assert label(kind) == "<class 'ham.Spam'>"
    with pytest.raises(ValueError, match=r"<class 'ham\.Spam'>"):
        values.append(kind)
    assert calls == []


def test_label_of_a_class_without_a_module() -> None:
    """Write a class made at run time without a module by its name."""

    def make() -> type:
        return type('Spam', (), {})

    # `type` sets no `__module__` when the globals of its caller have no
    # `__name__`, and `type.__module__` then raises on CPython.
    bare: collections.abc.Callable[[], type] = types.FunctionType(
        make.__code__, {'type': type}
    )
    kind: type = bare()

    assert '__module__' not in vars(kind)

    assert label(kind) == "<class 'Spam'>"


def fraction_like() -> type:
    """Return a new class that ``_fraction_class`` recognises."""
    return type(
        'Fraction',
        (),
        {
            '__module__': 'fractions',
            '__slots__': ('_numerator', '_denominator'),
        },
    )


def test_fraction_classes_are_not_kept_alive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Let a recognised Fraction class go."""
    # The cache of recognised classes held every class strongly and never
    # let one go, one per load of `fractions` and any class made with the
    # same name, module and slots (CONT-R20-FRACTION-CACHE). It holds weak
    # references now, and an entry goes with its class. This test runs on
    # the strong cache as well, where it fails at the collection
    # (CONT-R21-FRACTION-BEFORE-EVIDENCE).
    recognised: dict[int, typing.Any] = {}
    monkeypatch.setattr(containers, '_FRACTION_CLASSES', recognised)
    find: collections.abc.Callable[[type], type | None] = vars(containers)[
        '_fraction_class'
    ]
    first: type = fraction_like()
    found: type | None = find(first)
    assert found is first
    reference: weakref.ref[type] = weakref.ref(first)
    key: int = id(first)
    del first, found
    gc.collect()
    assert reference() is None
    assert key not in recognised


def test_fraction_classes_are_emptied_at_the_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Empty the cache of recognised Fraction classes at its limit."""
    # The cache is emptied when it holds `_FRACTION_CLASSES_LIMIT` classes,
    # and a class that was emptied out leaves the entry of another class
    # when it goes (CONT-R20-FRACTION-CACHE).
    recognised: dict[int, typing.Any] = {}
    monkeypatch.setattr(containers, '_FRACTION_CLASSES', recognised)
    monkeypatch.setattr(containers, '_FRACTION_CLASSES_LIMIT', 2)
    find: collections.abc.Callable[[type], type | None] = vars(containers)[
        '_fraction_class'
    ]
    second: type = fraction_like()
    third: type = fraction_like()
    fourth: type = fraction_like()
    cls: type
    for cls in (second, third, fourth):
        found: type | None = find(cls)
        assert found is cls
    # The fourth class emptied the full cache, which holds it alone.
    assert list(recognised) == [id(fourth)]
    del second, cls
    gc.collect()
    assert list(recognised) == [id(fourth)]


def test_label_fraction_without_its_slots() -> None:
    """Show a Fraction whose slots were never set by its type."""
    empty: object = object.__new__(
        type('Empty', (fractions.Fraction,), {'__slots__': ()})
    )
    assert label(empty) == '<Empty object>'


@pytest.mark.parametrize(
    ('base', 'arguments', 'native'),
    [
        (datetime.date, (2000, 1, 2), 'Stamp(2000, 1, 2)'),
        (
            datetime.datetime,
            (2000, 1, 2, 3, 4, 5),
            'Stamp(2000, 1, 2, 3, 4, 5)',
        ),
        (datetime.time, (3, 4), 'Stamp(3, 4)'),
        (datetime.timedelta, (1,), 'Stamp(days=1)'),
    ],
)
def test_label_datetime_subclass_whose_hooks_raise(
    calls: Calls, base: type, arguments: tuple[int, ...], native: str
) -> None:
    """Read a datetime subclass only through native descriptors (R1).

    Where the fields are properties written in Python, as on PyPy, they
    read the instance, which the subclass intercepts, so the value is shown
    by its type there. The hook is never called on any interpreter.
    """
    instance: object = hostile(base, calls, 'Stamp')(*arguments)
    calls.armed = True
    native_fields: bool = isinstance(
        vars(datetime.date)['year'], types.GetSetDescriptorType
    )
    expected: str = native if native_fields else '<Stamp object>'
    assert label(instance) == expected
    assert calls.names == []


def test_label_tzinfo_whose_methods_raise(calls: Calls) -> None:
    """Never ask an attached ``tzinfo`` for anything (R1)."""
    zone: object = hostile(datetime.tzinfo, calls, 'Zone')()
    stamp: datetime.datetime = datetime.datetime(
        2000, 1, 2, tzinfo=typing.cast(datetime.tzinfo, zone)
    )
    moment: datetime.time = datetime.time(
        3, 4, tzinfo=typing.cast(datetime.tzinfo, zone)
    )
    calls.armed = True
    assert label(stamp) == (
        'datetime.datetime(2000, 1, 2, 0, 0, tzinfo=<Zone object>)'
    )
    assert label(moment) == ('datetime.time(3, 4, tzinfo=<Zone object>)')
    assert calls.names == []


def test_label_timezone_with_subclassed_offset_and_name(calls: Calls) -> None:
    """Write a timezone from its offset and name, asking neither (R1)."""
    offset: datetime.timedelta = hostile(datetime.timedelta, calls, 'Offset')(
        hours=1
    )
    name: str = hostile(str, calls, 'Name')('Spam')
    zone: datetime.timezone = datetime.timezone(offset, name)
    calls.armed = True
    assert label(datetime.datetime(2000, 1, 2, tzinfo=zone)) == (
        'datetime.datetime(2000, 1, 2, 0, 0, '
        "tzinfo=datetime.timezone(<Offset object>, 'Spam'))"
    )
    assert calls.names == []


def test_label_metaclass_whose_lookups_raise(calls: Calls) -> None:
    """Read the name of a class without its metaclass (R1)."""

    class Meta(type):
        """A metaclass whose attribute lookups record and raise."""

        def __getattribute__(cls, name: str) -> typing.Any:
            if calls.armed:
                calls.names.append(name)
                raise RuntimeError(name)
            return super().__getattribute__(name)

    special: type = Meta('Special', (), {'__module__': 'spam'})
    instance: object = special()
    calls.armed = True
    assert label(instance) == '<Special object>'
    assert label(special) == "<class 'spam.Special'>"
    assert calls.names == []


def test_label_type_label_without_a_qualified_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fall back to ``<object>`` when the type cannot be named."""

    class Broken:
        """A stand-in descriptor that raises."""

        def __get__(self, instance: object, owner: object = None) -> str:
            raise RuntimeError('no name')

    monkeypatch.setattr(containers, '_TYPE_QUALNAME', Broken())
    assert vars(containers)['_type_label'](5) == '<object>'


def test_label_other_objects_by_their_type(calls: Calls) -> None:
    """Show any other object by its type, with no ``repr`` (R1)."""
    instance: object = hostile(object, calls, 'Thing')()
    calls.armed = True
    assert label(instance) == '<Thing object>'
    assert calls.names == []


def test_label_containers_label_each_item(calls: Calls) -> None:
    """Show subclassed containers item by item, never by ``repr`` (R1)."""
    items: list[object] = [hostile(int, calls)(1), 'two']
    sequence: object = hostile(list, calls, 'Items')(items)
    pair: object = hostile(tuple, calls, 'Pair')(items)
    mapping: object = hostile(dict, calls, 'Mapping')({'key': items[0]})
    calls.armed = True
    assert label(sequence) == "[1, 'two']"
    assert label(pair) == "(1, 'two')"
    assert label(mapping) == "{'key': 1}"
    assert calls.names == []


def test_label_cyclic_list() -> None:
    """Show a list that contains itself once."""
    cyclic: list[object] = []
    cyclic.append(cyclic)
    assert label(cyclic) == '[[...]]'


def test_label_chain_of_shared_lists() -> None:
    """Visit a list that two items share only once.

    Each level refers twice to the level below, so a walk that does not
    stop at a shared list visits two to the power of the depth lists.
    """
    chain: list[object] = []
    for _ in range(200):
        chain = [chain, chain]
    assert label(chain) == '[[[...], [...]], [...]]'


def test_label_shared_tuple_and_dict() -> None:
    """Mark a tuple and a dict that were shown once already."""
    pair: tuple[int, int] = (1, 2)
    mapping: dict[int, int] = {1: 2}
    assert label([pair, pair, mapping, mapping]) == (
        '[(1, 2), (...), {1: 2}, {...}]'
    )


def test_label_depth_limit() -> None:
    """Open two levels of containers and no more."""
    assert label([1, [2, [3, [4]]]]) == '[1, [2, [...]]]'


def test_label_item_limit() -> None:
    """Show eight items of a container and ``...`` for the rest."""
    assert label(list(range(100))) == '[0, 1, 2, 3, 4, 5, 6, 7, ...]'
    assert label(dict.fromkeys(range(100), 0)) == (
        '{0: 0, 1: 0, 2: 0, 3: 0, 4: 0, 5: 0, 6: 0, 7: 0, ...}'
    )


def test_label_length_limit() -> None:
    """Cut the label so that it has at most 200 characters."""
    long_text: str = label('a' * 1000)
    assert long_text == "'" + 'a' * 179 + '...'
    nested: str = label(['b' * 150, 'c' * 150, 'd' * 150])
    assert nested == "['" + 'b' * 150 + "', '" + 'c' * 24 + '..., ...]'
    distinct: list[list[str]] = [[f'{row}' * 150] * 8 for row in range(8)]
    assert len(label(distinct)) <= 200


def test_label_class_without_a_text_module() -> None:
    """Leave out a module that is not a string, as ``type.__repr__`` does."""
    odd: type = type('Odd', (), {'__module__': 5})
    assert label(odd) == "<class 'Odd'>"


def test_label_module_that_is_not_loaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Import nothing for a module that is not loaded."""
    monkeypatch.setitem(sys.modules, 'decimal', None)
    monkeypatch.setitem(sys.modules, 'fractions', types.ModuleType('spam'))
    assert label(object.__new__(Calls)) == '<Calls object>'


def test_label_sets_item_by_item(calls: Calls) -> None:
    """Show a set and a frozenset item by item, never by ``repr`` (R1)."""
    item: object = hostile(int, calls)(1)
    group: object = hostile(set, calls, 'Group')([item])
    frozen: object = hostile(frozenset, calls, 'Frozen')(['two'])
    calls.armed = True
    assert label(group) == '{1}'
    assert label(frozen) == "frozenset({'two'})"
    assert label([group, group]) == '[{1}, {...}]'
    assert calls.names == []


@pytest.mark.parametrize(
    ('value', 'expected'),
    [
        ('spam', 'spam'),
        (decimal.Decimal('1.50'), '1.50'),
        (fractions.Fraction(-1, 3), '-1/3'),
        (fractions.Fraction(4, 2), '2'),
        (5, '5'),
        (datetime.date(2000, 1, 2), 'datetime.date(2000, 1, 2)'),
    ],
)
def test_text_writes_as_str_does(value: object, expected: str) -> None:
    """Write a str, Decimal and Fraction as ``str`` writes them (R1)."""
    assert text(value) == expected


def test_text_of_subclasses_whose_hooks_raise(calls: Calls) -> None:
    """Write a subclass from what it stores, asking no hook (R1)."""
    name: object = hostile(str, calls, 'Name')('spam')
    money: object = hostile(decimal.Decimal, calls, 'Money')('1.50')
    part: object = hostile(fractions.Fraction, calls, 'Part')(1, 3)
    # The Decimal written in Python, as on PyPy, reads the instance, which
    # a subclass intercepts, so the subclass is written by its type, see
    # test_label_with_the_python_decimal.
    python_written: bool = isinstance(
        vars(decimal.Decimal)['__str__'], types.FunctionType
    )
    calls.armed = True
    assert text(name) == 'spam'
    assert text(money) == ('<Money object>' if python_written else '1.50')
    assert text(part) == '1/3'
    assert calls.names == []


def test_text_of_a_fraction_without_its_slots() -> None:
    """Write a Fraction whose slots were never set by its type."""
    empty: object = object.__new__(
        type('Empty', (fractions.Fraction,), {'__slots__': ()})
    )
    assert text(empty) == '<Empty object>'


def test_label_with_the_python_decimal(
    monkeypatch: pytest.MonkeyPatch, calls: Calls
) -> None:
    """Write a Decimal of the module written in Python, as on PyPy (R1)."""
    monkeypatch.setitem(sys.modules, 'decimal', pydecimal)
    money: object = hostile(pydecimal.Decimal, calls, 'Money')('1.50')
    calls.armed = True
    assert label(pydecimal.Decimal('1E+5')) == "Decimal('1E+5')"
    assert label(money) == '<Money object>'
    assert text(money) == '<Money object>'
    assert calls.names == []


class PythonDate:
    """A date whose fields are properties written in Python, as on PyPy."""

    # The `date` written in Python keeps its fields in slots of the same
    # name with a leading underscore, which its properties read. A label
    # reads those slots of an exact value and calls no property
    # (CONT-R20-LABEL-CLASS-TRUST). The fixture kept its fields in another
    # attribute and was read through its properties before.
    __slots__ = ('_day', '_month', '_year')

    def __init__(self, year: int, month: int, day: int) -> None:
        """Store the fields."""
        self._year: int = year
        self._month: int = month
        self._day: int = day

    @property
    def year(self) -> int:
        """The year."""
        return self._year

    @property
    def month(self) -> int:
        """The month."""
        return self._month

    @property
    def day(self) -> int:
        """The day."""
        return self._day


def test_label_with_a_datetime_written_in_python(
    monkeypatch: pytest.MonkeyPatch, calls: Calls
) -> None:
    """Write a date whose fields are Python properties, as on PyPy (R1)."""
    # Only an instance of the class itself is written from its fields. A
    # subclass could intercept the properties and is labelled by its type.
    module: types.ModuleType = types.ModuleType('datetime')
    vars(module)['date'] = PythonDate
    monkeypatch.setitem(sys.modules, 'datetime', module)
    stamp: object = hostile(PythonDate, calls, 'Stamp')(2000, 1, 2)
    calls.armed = True
    assert label(PythonDate(2000, 1, 2)) == 'datetime.date(2000, 1, 2)'
    assert label(stamp) == '<Stamp object>'
    assert calls.names == []


def year_that_records(self: object) -> int:
    """Record that the ``year`` of a rebound date was read, and raise."""
    LOADED_CLASS_CALLS.append('year')
    raise RuntimeError('year of a rebound date')


def initargs_that_records(self: object) -> tuple[object, ...]:
    """Record that ``__getinitargs__`` of a rebound timezone ran, and raise."""
    LOADED_CLASS_CALLS.append('__getinitargs__')
    raise RuntimeError('arguments of a rebound timezone')


def no_offset(self: object, when: object) -> None:
    """Tell that a rebound timezone has no offset, so a datetime hashes."""


def repr_that_records(self: object) -> str:
    """Record that the ``__repr__`` of a rebound Decimal ran, and raise."""
    LOADED_CLASS_CALLS.append('__repr__')
    raise RuntimeError('repr of a rebound Decimal')


class RecordingName(str):
    """A name whose comparison records that it ran."""

    __hash__ = str.__hash__

    def __eq__(self, other: object) -> bool:
        """Record the comparison and compare as ``str`` does."""
        LOADED_CLASS_CALLS.append('__eq__')
        return str.__eq__(self, other)


def size_that_records(self: object) -> int:
    """Record that ``__sizeof__`` of a rebound Decimal ran, and raise."""
    LOADED_CLASS_CALLS.append('__sizeof__')
    raise RuntimeError('size of a rebound Decimal')


#: The hooks of a class put in place of a class of a standard module that
#: a label ran.
LOADED_CLASS_CALLS: list[str] = []


@pytest.mark.parametrize('name', ['Day', 'date', 'Dec', 'Decimal'])
def test_label_with_a_class_put_in_the_module_runs_no_hook(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """Label a value of a class put in place of ``date`` or ``Decimal``."""
    # With `datetime.date` rebound to a subclass whose `year` is a property,
    # or `decimal.Decimal` to one with a `__sizeof__` of its own, the label
    # took the subclass for the class of the module and ran that hook
    # (CONT-R13-LOADED-CLASS). A class counts only under the name it was
    # looked up by, with no class after it of that name, so the value is
    # labelled by its type, under its own name or the name of the real one.
    # Only a getter of C or a slot is read now (CONT-R20-LABEL-CLASS-TRUST):
    # the `date` written in Python, of PyPy, keeps `_year` in a slot, which
    # is read, and the one of C has the property in its place.
    module: types.ModuleType
    attribute: str
    namespace: dict[str, object]
    arguments: tuple[object, ...]
    if name in {'Day', 'date'}:
        module, attribute = datetime, 'date'
        namespace = {'year': property(year_that_records)}
        arguments = (2000, 1, 2)
    else:
        module, attribute = decimal, 'Decimal'
        namespace = {
            '__str__': vars(decimal.Decimal)['__str__'],
            '__sizeof__': size_that_records,
        }
        arguments = ('1.5',)
    rebound: typing.Any = type(name, (getattr(module, attribute),), namespace)
    monkeypatch.setattr(module, attribute, rebound)
    LOADED_CLASS_CALLS.clear()
    value: object = rebound(*arguments)

    shown: str = f'<{name} object>'
    if 'year' in namespace and '_year' in vars(rebound.__base__):
        shown = 'datetime.date(2000, 1, 2)'
    written: str = label(value)
    assert written == shown
    values: containers.UniqueList[object] = containers.UniqueList(
        value, on_duplicate='raise'
    )
    with pytest.raises(ValueError) as raised:
        values.append(value)
    assert f'Duplicate value: {shown}' in str(raised.value)
    assert LOADED_CLASS_CALLS == []


@pytest.mark.parametrize('kind', ['no class', 'subclass name'])
def test_label_with_a_module_name_that_holds_no_trusted_class(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """Label a real ``date`` by its type when its module name holds another."""
    # A name in the module that holds no class is not taken for the class
    # (CONT-R13-LOADED-CLASS). A class whose qualified name is a `str`
    # subclass was labelled by its type, after its name was compared
    # without running the comparison of the subclass. No name of the class
    # is compared now: a value of it is read through the getters of C that
    # it takes from `date` (CONT-R20-LABEL-CLASS-TRUST).
    real: type = datetime.date
    replacement: object = 5
    if kind == 'subclass name':
        replacement = type('date', (real,), {})
        type.__setattr__(replacement, '__qualname__', RecordingName('date'))
    monkeypatch.setattr(datetime, 'date', replacement)
    LOADED_CLASS_CALLS.clear()

    real_label: str = label(real(2000, 1, 2))
    assert real_label == '<date object>'
    if kind == 'subclass name':
        replaced: str = label(typing.cast(type, replacement)(2000, 1, 2))
        assert replaced == 'datetime.date(2000, 1, 2)'
    assert LOADED_CLASS_CALLS == []


@pytest.mark.parametrize('name', ['date', 'Decimal', 'timezone'])
def test_label_with_an_unrelated_class_in_the_module_runs_no_hook(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """Label a value of an unrelated class put in place of a library class."""
    # A class was trusted for its qualified name, which any class can have
    # (CONT-R20-LABEL-CLASS-TRUST): a `date` with a `year` property had the
    # property read, a `Decimal` with the `__str__` of `object` had its
    # `__repr__` run, and a `timezone` had its `__getinitargs__` called.
    # Only a getter of C or a slot is read now, and only the methods of
    # the classes of `_decimal` and `_datetime`, by identity, are called.
    module: types.ModuleType = datetime
    namespace: dict[str, object] = {'year': property(year_that_records)}
    bases: tuple[type, ...] = ()
    if name == 'Decimal':
        module = decimal
        namespace = {'__str__': object.__str__, '__repr__': repr_that_records}
        # The `object` of PyPy has no `__sizeof__`.
        if '__sizeof__' in vars(object):
            namespace['__sizeof__'] = vars(object)['__sizeof__']
    elif name == 'timezone':
        namespace = {
            'utc': None,
            '__getinitargs__': initargs_that_records,
            'utcoffset': no_offset,
        }
        bases = (datetime.tzinfo,)
    unrelated: typing.Any = type(name, bases, namespace)
    monkeypatch.setattr(module, name, unrelated)
    value: object = unrelated()
    shown: str = f'<{name} object>'
    if name == 'timezone':
        value = datetime.datetime(
            2000, 1, 2, tzinfo=typing.cast(typing.Any, value)
        )
        shown = '<datetime object>'
    LOADED_CLASS_CALLS.clear()

    written: str = label(value)
    assert written == shown
    values: containers.UniqueList[object] = containers.UniqueList(
        value, on_duplicate='raise'
    )
    with pytest.raises(ValueError, match=f'Duplicate value: {shown}'):
        values.append(value)
    assert LOADED_CLASS_CALLS == []


def test_label_with_a_foreign_getter_in_a_class_of_the_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Label a value by its type when its field is a getter of another type."""
    # The type of a descriptor is no proof that it reads a field of the
    # value: `int.real` is a getter of C as well. It refuses a value that
    # is no `int`, so the read failed closed and the value was labelled by
    # its type (CONT-R20-LABEL-CLASS-TRUST). It is not read at all now,
    # because it belongs to no class of `_datetime`
    # (CONT-R21-LABEL-PROVENANCE).
    real: object = vars(int)['real']
    day: typing.Any = type(
        'date', (), {'year': real, 'month': real, 'day': real}
    )
    monkeypatch.setattr(datetime, 'date', day)
    value: object = day()

    written: str = label(value)
    assert written == '<date object>'
    values: containers.UniqueList[object] = containers.UniqueList(
        value, on_duplicate='raise'
    )
    with pytest.raises(ValueError, match='Duplicate value: <date object>'):
        values.append(value)


class AbstractRecorder:
    """A getter function whose ``__isabstractmethod__`` records the read."""

    @property
    def __isabstractmethod__(self) -> bool:
        """Record that the attribute was asked, and answer False."""
        LOADED_CLASS_CALLS.append('__isabstractmethod__')
        return False


def test_label_with_a_foreign_getter_that_accepts_the_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Label a value by its type when a foreign getter would run code."""
    # The getter `__isabstractmethod__` of `property` accepts a value of a
    # `property` subclass and asks its getter function for an attribute,
    # which runs code of the program. Any getter of C was taken to read a
    # stored field (CONT-R21-LABEL-PROVENANCE). Only a getter of a class of
    # the C module `_datetime` counts now.
    getter: object = vars(property)['__isabstractmethod__']
    day: typing.Any = type(
        'date', (property,), {'year': getter, 'month': getter, 'day': getter}
    )
    monkeypatch.setattr(datetime, 'date', day)
    value: object = day(AbstractRecorder())
    LOADED_CLASS_CALLS.clear()

    written: str = label(value)
    assert written == '<date object>'
    assert LOADED_CLASS_CALLS == []


def test_label_reads_a_class_of_the_module_again_after_a_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read the descriptors of a class of the module at every label."""
    # The verdict on a class was kept for as long as its method resolution
    # order stayed, so a `year` slot that was replaced by a property after
    # a label had the property read (CONT-R20-LABEL-CLASS-TRUST). Nothing
    # of a class is kept now.
    day: typing.Any = type('date', (), {'__slots__': ('day', 'month', 'year')})
    monkeypatch.setattr(datetime, 'date', day)
    value: typing.Any = day()
    value.year, value.month, value.day = 2000, 1, 2
    LOADED_CLASS_CALLS.clear()

    before: str = label(value)
    type.__setattr__(day, 'year', property(year_that_records))
    after: str = label(value)

    assert before == 'datetime.date(2000, 1, 2)'
    assert after == '<date object>'
    assert LOADED_CLASS_CALLS == []


def python_timezone(name: object) -> datetime.datetime:
    """Return a datetime with a timezone of a class like the one of PyPy."""
    zone: typing.Any = type(
        'timezone',
        (datetime.tzinfo,),
        {'__slots__': ('_name', '_offset'), 'utcoffset': no_offset},
    )
    tzinfo: typing.Any = zone()
    tzinfo._offset, tzinfo._name = datetime.timedelta(0), name
    return datetime.datetime(2000, 1, 2, tzinfo=tzinfo)


@pytest.mark.parametrize(
    ('name', 'expected'),
    [
        (None, 'datetime.timezone(datetime.timedelta(0))'),
        ('spam', "datetime.timezone(datetime.timedelta(0), 'spam')"),
        (5, None),
    ],
)
def test_label_with_a_timezone_written_in_python(
    monkeypatch: pytest.MonkeyPatch, name: object, expected: str | None
) -> None:
    """Write a timezone from its slots, as the one of PyPy keeps them."""
    # Any `timezone` but the one of `_datetime` is read from its slots
    # `_offset` and `_name`, of which a name of None means none was given. A
    # name that is no `str` labels the value by its type
    # (CONT-R20-LABEL-CLASS-TRUST).
    value: datetime.datetime = python_timezone(name)
    monkeypatch.setattr(datetime, 'timezone', type(value.tzinfo))

    written: str = label(value)
    assert written == (
        '<datetime object>'
        if expected is None
        else f'datetime.datetime(2000, 1, 2, 0, 0, tzinfo={expected})'
    )


@pytest.mark.parametrize('target', ['year', 'utc'])
def test_label_with_a_colliding_key_in_a_class_of_the_module(
    monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    """Ask no namespace of a class of the module with a colliding key."""
    # A lookup in the namespace of a class that a program put in the module
    # compares a key of a `str` subclass of the same hash, which runs its
    # `__eq__` (CONT-R20-LABEL-CLASS-TRUST). Such a namespace is not asked,
    # and the value is labelled by its type. PyPy stores exact `str` keys.
    calls: list[str] = []
    value: typing.Any
    kind: typing.Any
    written: str
    if target == 'year':
        kind = colliding.make_class(
            'date', (), {'__slots__': ('day', 'month', 'year')}, 'year', calls
        )
        value = kind()
        value.year, value.month, value.day = 2000, 1, 2
        monkeypatch.setattr(datetime, 'date', kind)
        written = 'datetime.date(2000, 1, 2)'
    else:
        kind = colliding.make_class(
            'timezone',
            (datetime.tzinfo,),
            {'__slots__': ('_name', '_offset'), 'utcoffset': no_offset},
            'utc',
            calls,
        )
        zone: typing.Any = kind()
        zone._offset, zone._name = datetime.timedelta(0), None
        value = datetime.datetime(2000, 1, 2, tzinfo=zone)
        monkeypatch.setattr(datetime, 'timezone', kind)
        written = (
            'datetime.datetime(2000, 1, 2, 0, 0,'
            ' tzinfo=datetime.timezone(datetime.timedelta(0)))'
        )
    if colliding.has_colliding_key(kind):
        written = f'<{type(value).__name__} object>'
    # Setting the fields looks `year` up in the namespace of the class.
    calls.clear()

    shown: str = label(value)
    assert shown == written
    assert calls == []


class RecordingHooks:
    """A hashable value whose text hooks record that they were called."""

    def __init__(self, calls: list[str]) -> None:
        """Keep the list that records the calls."""
        self.calls: list[str] = calls

    def __repr__(self) -> str:
        """Record the call and raise."""
        self.calls.append('__repr__')
        raise RuntimeError('repr')

    def __str__(self) -> str:
        """Record the call and raise."""
        self.calls.append('__str__')
        raise RuntimeError('str')

    def __format__(self, spec: str) -> str:
        """Record the call and raise."""
        self.calls.append('__format__')
        raise RuntimeError('format')


#: A write that refuses ``value`` as a duplicate of the item of
#: ``UniqueList(value, on_duplicate='raise')``.
DUPLICATE_WRITES: dict[
    str,
    collections.abc.Callable[
        [containers.UniqueList[typing.Any], object], object
    ],
] = {
    'append': lambda values, value: values.append(value),
    'insert': lambda values, value: values.insert(0, value),
    'assign': lambda values, value: values.__setitem__(1, value),
    'assign slice': lambda values, value: values.__setitem__(
        slice(1, 2), [value]
    ),
}


@pytest.mark.parametrize(
    'write', DUPLICATE_WRITES.values(), ids=list(DUPLICATE_WRITES)
)
def test_unique_list_duplicate_message_runs_no_hook(
    write: collections.abc.Callable[
        [containers.UniqueList[typing.Any], object], object
    ],
) -> None:
    """Name a duplicate by its type, calling none of its hooks (R1)."""
    # The message formatted the value with `str` or the set of duplicates
    # with `repr`, so the error of the hook replaced the `ValueError`.
    calls: list[str] = []
    value: RecordingHooks = RecordingHooks(calls)
    values: containers.UniqueList[typing.Any] = containers.UniqueList(
        value, 0, on_duplicate='raise'
    )
    with pytest.raises(ValueError, match=r'Duplicate values?: ') as raised:
        write(values, value)

    assert 'RecordingHooks object>' in str(raised.value)
    assert calls == []


def test_unique_list_duplicate_messages_of_builtin_values() -> None:
    """Keep the messages of 4.2.2 for builtin values (R1)."""
    values: containers.UniqueList[typing.Any] = containers.UniqueList(
        'spam', 1, on_duplicate='raise'
    )
    with pytest.raises(ValueError) as raised:
        values.append('spam')
    assert str(raised.value) == 'Duplicate value: spam'
    with pytest.raises(ValueError) as raised:
        values[1:2] = ['spam']
    assert str(raised.value) == "Duplicate values: {'spam'}"


def test_policy_and_cast_messages_run_no_hook() -> None:
    """Name a refused policy or cast by its type (R1)."""
    calls: list[str] = []
    value: RecordingHooks = RecordingHooks(calls)
    with pytest.raises(ValueError) as raised:
        containers.UniqueList(on_duplicate=typing.cast(typing.Any, value))
    assert str(raised.value) == (
        "on_duplicate must be 'ignore' or 'raise', got "
        f'<{RecordingHooks.__qualname__} object>'
    )
    with pytest.raises(TypeError, match='must be callable or None') as error:
        containers.CastedDict(typing.cast(typing.Any, value), None)
    assert str(error.value).endswith(f'<{RecordingHooks.__qualname__} object>')
    assert calls == []


@pytest.mark.parametrize('on_duplicate', ['ignore', 'raise'])
def test_unique_list_sort_with_a_key_that_appends_a_member(
    on_duplicate: containers.OnDuplicate,
) -> None:
    """Show a key function the empty list that ``list.sort`` leaves."""
    # An empty set stands in for the membership while the list is sorted,
    # as the list is empty then, so the key function does not find 1 and
    # its append goes to the empty list, which `list.sort` refuses at the
    # end and discards. 4.2.2 found 1 and ignored or refused the append,
    # and the sort succeeded (host perf ruling, round 10). The membership
    # set of before is put back, the same object.
    values: containers.UniqueList[int] = containers.UniqueList(
        3, 1, 2, on_duplicate=on_duplicate
    )
    members: set[int] = vars(values)['_set']
    seen: list[bool] = []

    def key(item: int) -> int:
        """Record the membership of 1 and append it."""
        seen.append(1 in values)
        values.append(1)
        return item

    # With 'raise' the second append refuses the 1 that the first one
    # added to the stand-in, which ends the sort before the items are
    # sorted.
    raising: bool = on_duplicate == 'raise'
    refusal: str = (
        'Duplicate value: 1' if raising else 'list modified during sort'
    )
    with pytest.raises(ValueError, match=refusal):
        values.sort(key=key)

    assert values == ([3, 1, 2] if raising else [1, 2, 3])
    assert seen == ([False, True] if raising else [False, True, True])
    assert vars(values)['_set'] is members
    assert sorted(members) == [1, 2, 3]


def test_unique_list_sort_with_a_key_that_refills_the_list() -> None:
    """Put the members back when a key function replaced all of them."""
    values: containers.UniqueList[int] = containers.UniqueList(3, 1, 2)
    members: set[int] = vars(values)['_set']

    def key(item: int) -> int:
        """Clear the list and fill it with as many other values."""
        values.clear()
        values.extend([7, 8, 9])
        return item

    with pytest.raises(ValueError, match='list modified during sort'):
        values.sort(key=key)

    assert values == [1, 2, 3]
    assert vars(values)['_set'] is members
    assert sorted(members) == [1, 2, 3]


def test_unique_list_sort_with_a_key_that_replaces_the_membership() -> None:
    """Put the membership set back when a key function installed another."""
    # A slice assignment installs a new membership set, so the set of
    # before is no longer in place when the sort ends.
    values: containers.UniqueList[int] = containers.UniqueList(
        3, 1, 2, on_duplicate='raise'
    )
    members: set[int] = vars(values)['_set']
    numbers: collections.abc.Iterator[int] = itertools.count(9)

    def key(item: int) -> int:
        """Assign a new value to a slice of the list the sort emptied."""
        values[0:0] = [next(numbers)]
        return item

    with pytest.raises(ValueError, match='list modified during sort'):
        values.sort(key=key)

    assert values == [1, 2, 3]
    assert vars(values)['_set'] is members
    assert sorted(members) == [1, 2, 3]


@pytest.mark.parametrize('index', [0, 1, 2, 10, -1, -10])
def test_unique_list_insert_takes_back_a_value_that_cannot_enter(
    index: int,
) -> None:
    """Take an inserted value back from where the list put it."""
    values: containers.UniqueList[typing.Any] = containers.UniqueList(1, 2)
    members: set[typing.Any] = vars(values)['_set']
    with pytest.raises(RuntimeError, match='after the first'):
        values.insert(index, HashingOnce())

    assert list(values) == [1, 2]
    assert vars(values)['_set'] is members
    assert sorted(members) == [1, 2]


@pytest.mark.parametrize('policy', ['ignore', 'raise'])
def test_unique_list_policy_of_a_text_built_at_run_time(policy: str) -> None:
    """Check a policy that equals a literal without being that object."""
    values: containers.UniqueList[int] = containers.UniqueList(1)
    built: str = ''.join(list(policy))
    assert built is not policy
    values.on_duplicate = typing.cast(containers.OnDuplicate, built)
    if policy == 'raise':
        with pytest.raises(ValueError, match='Duplicate value: 1'):
            values.append(1)
    else:
        values.append(1)

    assert values == [1]


@pytest.mark.parametrize(
    'bounds',
    [
        slice(1, 3),
        slice(True, 3),
        slice(1, None, True),
        slice(None, -1, -1),
        slice(-2, None),
    ],
)
def test_deque_slice_of_plain_and_index_parts(bounds: slice) -> None:
    """Select the items a list selects, whether the parts are int or not."""
    plain: list[int] = list(range(6))
    queue: containers.SliceableDeque[int] = containers.SliceableDeque(
        range(6), maxlen=8
    )
    sliced: containers.SliceableDeque[int] = queue[bounds]
    assert list(sliced) == plain[bounds]
    assert sliced.maxlen == 8
    assert type(sliced) is containers.SliceableDeque


def test_deque_slice_step_zero_is_refused_as_by_a_list() -> None:
    """Refuse an int step of zero with the error of a list."""
    plain: list[int] = [1, 2, 3]
    queue: containers.SliceableDeque[int] = containers.SliceableDeque(plain)
    with pytest.raises(ValueError) as expected:
        operator.getitem(plain, slice(None, None, 0))
    with pytest.raises(ValueError) as refused:
        operator.getitem(queue, slice(None, None, 0))

    assert str(refused.value) == str(expected.value)


def test_text_of_long_numbers_is_cut_as_a_str_is() -> None:
    """Cut the text of a long Decimal or Fraction like a long str (R1)."""
    digits: str = '1' * 300
    cut: str = text(digits)
    assert len(cut) == 183
    assert cut.endswith('...')
    assert text(decimal.Decimal(digits)) == cut
    assert text(fractions.Fraction(int(digits))) == cut
    # An odd numerator, so the fraction stays as it is written.
    long_fraction: str = text(fractions.Fraction(int(digits), 2))
    assert long_fraction == cut
    assert text(decimal.Decimal('1.50')) == '1.50'
    assert text(fractions.Fraction(1, 3)) == '1/3'


class LeftPoppingDeque(collections.deque[typing.Any]):
    """A deque base whose `pop` and `popleft` take the other end."""

    def pop(self, index: int = -1) -> typing.Any:
        """Take the first item instead of the last."""
        return DEQUE_BASE.popleft(self)

    def popleft(self) -> typing.Any:
        """Take the last item instead of the first."""
        return DEQUE_BASE.pop(self)


class EndsDeque(containers.SliceableDeque[typing.Any], LeftPoppingDeque):
    """A SliceableDeque with a deque base whose ends are swapped."""


@pytest.mark.parametrize(
    ('index', 'popped', 'kept'),
    [
        (0, 10, [20, 30]),
        (-3, 10, [20, 30]),
        (2, 30, [10, 20]),
        (-1, 30, [10, 20]),
    ],
)
def test_sliceable_deque_pop_removes_the_validated_end(
    index: int, popped: int, kept: list[int]
) -> None:
    """Remove the item the index names, whatever a deque base does."""
    queue: EndsDeque = EndsDeque([10, 20, 30])
    taken: object = queue.pop(index)
    assert taken == popped
    assert list(queue) == kept


def class_probe(calls: Calls, base: type = object) -> type:
    """Return a subclass of ``base`` whose ``__class__`` records its reads.

    `isinstance` reads `__class__` from an object whose type is not a
    subclass of the class it checks, so a check by `isinstance` runs it.
    It does not raise, so that pytest can still show the object.
    """

    def read_class(self: object) -> type:
        calls.names.append('__class__')
        return type(self)

    return type('ClassProbe', (base,), {'__class__': property(read_class)})


def test_unique_list_messages_read_no_class_attribute(calls: Calls) -> None:
    """Check a module name and a policy without their `__class__` (R1)."""
    module: object = class_probe(calls)()
    odd: type = type('Odd', (), {'__module__': module})
    values: containers.UniqueList[type] = containers.UniqueList(
        odd, on_duplicate='raise'
    )
    policy: object = class_probe(calls)()
    with pytest.raises(ValueError, match='Duplicate value'):
        values.append(odd)
    with pytest.raises(ValueError, match='on_duplicate must be'):
        containers.UniqueList(on_duplicate=typing.cast(typing.Any, policy))
    with pytest.raises(TypeError):
        values.pop(typing.cast(typing.Any, policy))

    assert calls.names == []


class CollidingItem:
    """An item of a fixed hash whose `__eq__` raises once armed."""

    def __init__(self, error: BaseException) -> None:
        """Keep the error to raise."""
        self.error: BaseException = error
        self.armed: bool = False

    def __hash__(self) -> int:
        """Collide with every other such item."""
        return 7

    def __eq__(self, other: object) -> bool:
        """Raise the error once armed, else compare by identity."""
        if self.armed:
            raise self.error

        return self is other


def test_unique_list_removal_reads_no_class_of_an_interrupt(
    calls: Calls,
) -> None:
    """Pass an interrupt on without reading its `__class__` (R1, R6)."""
    halt: BaseException = class_probe(calls, Halt)()
    first: CollidingItem = CollidingItem(halt)
    second: CollidingItem = CollidingItem(halt)
    values: containers.UniqueList[CollidingItem] = containers.UniqueList(
        first, second
    )
    first.armed = True
    second.armed = True
    with pytest.raises(Halt):
        values.pop()

    assert calls.names == []
    assert list(values) == [first]


def test_label_renders_no_more_than_its_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Render at most the budget of a long text, key or value (R1)."""
    rendered: list[int] = []

    def recording(write: typing.Any) -> typing.Any:
        """Record the length of every value a writer gets."""

        def run(value: typing.Any) -> str:
            rendered.append(len(value))
            written: str = write(value)
            return written

        return run

    scalars: tuple[tuple[type, typing.Any], ...] = vars(containers)['_SCALARS']
    texts: tuple[type, ...] = (str, bytes, bytearray)
    monkeypatch.setattr(
        containers,
        '_SCALARS',
        tuple(
            (base, recording(write) if base in texts else write)
            for base, write in scalars
        ),
    )
    with pytest.raises(TypeError) as refused:
        containers.CastedDict(
            typing.cast(typing.Any, {'x' * 1000: b'y' * 1_000_000})
        )

    assert len(str(refused.value)) < 250
    assert "{'xxx" in str(refused.value)
    assert max(rendered) <= 200
    rendered.clear()
    assert len(label(bytearray(b'z' * 100_000))) == 183
    assert len(label('z' * 100_000)) == 183
    assert max(rendered) <= 200
    assert label('spam') == "'spam'"
    assert label(b'spam') == "b'spam'"


def test_label_long_bytearray_subclass_keeps_its_name(calls: Calls) -> None:
    """Write the start of a long bytearray subclass under its name (R1)."""
    instance: object = hostile(bytearray, calls, 'Buffer')(b'z' * 1000)
    calls.armed = True
    shown: str = label(instance)
    assert shown.startswith("Buffer(b'zzz")
    assert shown.endswith('...')
    assert len(shown) == 183
    assert calls.names == []


class SneakyWriter:
    """A method of a list base whose lookup stores 7 and then raises.

    Unarmed, it gives the method of `list`, so the list can be built.
    """

    armed: bool = False

    def __set_name__(self, owner: type, name: str) -> None:
        """Remember the name of the method."""
        self.name: str = name

    def __get__(self, instance: object, owner: type | None = None) -> object:
        """Store 7 in the instance before the write is even called."""
        if instance is None:
            return self

        if not SneakyWriter.armed:
            method: typing.Any = vars(list)[self.name]
            bound: object = method.__get__(instance, owner)
            return bound

        LIST_BASE.append(typing.cast(list[typing.Any], instance), 7)
        raise OSError('raised while the method was looked up')


#: A list base whose writes store an item when they are looked up.
SneakyBase: type = type(
    'SneakyBase',
    (list,),
    {
        'append': SneakyWriter(),
        'clear': SneakyWriter(),
        'reverse': SneakyWriter(),
        '__setstate__': SneakyWriter(),
        'sort': SneakyWriter(),
        '__setitem__': SneakyWriter(),
        '__init__': SneakyWriter(),
    },
)
#: A UniqueList with the sneaky list base after it.
SneakyUniqueList: type[containers.UniqueList[typing.Any]] = type(
    'SneakyUniqueList', (containers.UniqueList, SneakyBase), {}
)


def assert_membership_follows(
    values: containers.UniqueList[typing.Any],
) -> None:
    """Check that the membership holds exactly the stored items."""
    stored: list[typing.Any] = list(LIST_BASE.__iter__(values))
    assert len(set(stored)) == len(stored)
    assert vars(values)['_set'] == set(stored)


def sneaky_append(values: containers.UniqueList[typing.Any]) -> None:
    """Append through the sneaky base."""
    values.append(9)


def sneaky_clear(values: containers.UniqueList[typing.Any]) -> None:
    """Clear through the sneaky base."""
    values.clear()


def sneaky_reverse(values: containers.UniqueList[typing.Any]) -> None:
    """Reverse through the sneaky base."""
    values.reverse()


def sneaky_setstate(values: containers.UniqueList[typing.Any]) -> None:
    """Restore the state through the sneaky base."""
    values.__setstate__(dict(vars(values)))


def sneaky_sort(values: containers.UniqueList[typing.Any]) -> None:
    """Sort through the sneaky base."""
    values.sort()


def sneaky_setitem(values: containers.UniqueList[typing.Any]) -> None:
    """Assign an item through the sneaky base."""
    values[0] = 9


def sneaky_slice(values: containers.UniqueList[typing.Any]) -> None:
    """Assign a slice through the sneaky base, which needs 'raise'."""
    values.on_duplicate = 'raise'
    values[0:1] = [9]


def sneaky_init(values: containers.UniqueList[typing.Any]) -> None:
    """Initialise the list again through the sneaky base."""
    containers.UniqueList[typing.Any].__init__(values, 9)


@pytest.mark.parametrize(
    'write',
    [
        sneaky_append,
        sneaky_clear,
        sneaky_reverse,
        sneaky_setstate,
        sneaky_sort,
        sneaky_setitem,
        sneaky_slice,
        sneaky_init,
    ],
)
def test_unique_list_write_whose_lookup_writes(
    write: collections.abc.Callable[[containers.UniqueList[typing.Any]], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reconcile what the lookup of a base method stores (R3)."""
    values: containers.UniqueList[typing.Any] = SneakyUniqueList(1, 2)
    monkeypatch.setattr(SneakyWriter, 'armed', True)
    with pytest.raises(OSError, match='looked up'):
        write(values)

    monkeypatch.setattr(SneakyWriter, 'armed', False)
    assert_membership_follows(values)
    values.append(3)
    assert_membership_follows(values)


def test_unique_list_sort_restores_the_members_by_identity() -> None:
    """Put back the member objects of before, not equal ones (R3)."""
    # The key function empties the list and stores `new`, which equals
    # `old` but is another object. CPython puts `[old]` back and raises.
    # The membership compared equal to the copy of before and kept `new`
    # as the member, so after a change of its label `old` was no member.
    old: Labelled = Labelled('spam')
    new: Labelled = Labelled('spam')
    values: containers.UniqueList[Labelled] = containers.UniqueList(
        old, on_duplicate='raise'
    )

    def refill(item: Labelled) -> int:
        """Store an equal object of its own while the list is sorted."""
        values.clear()
        values.append(new)
        return 0

    with pytest.raises(ValueError, match='modified during sort'):
        values.sort(key=refill)

    assert list(values) == [old]
    assert member_ids(values) == [id(old)]
    new.label = 'eggs'
    assert old in values
    with pytest.raises(ValueError, match='Duplicate'):
        values.append(old)


class FourTwiceList(list[typing.Any]):
    """A list base after `UniqueList` that stores 4 twice."""

    def append(self, value: typing.Any) -> None:
        """Store the value, and 4 a second time."""
        LIST_BASE.append(self, value)
        if value == 4:
            LIST_BASE.append(self, value)


class FourTwiceUniqueList(containers.UniqueList[typing.Any], FourTwiceList):
    """A UniqueList whose base stores 4 twice."""


def four_twice_extend(values: containers.UniqueList[typing.Any]) -> None:
    """Extend the list with 3 and 4."""
    values.extend([3, 4])


def four_twice_add(values: containers.UniqueList[typing.Any]) -> None:
    """Add 3 and 4 in place."""
    values += [3, 4]


def four_twice_init(values: containers.UniqueList[typing.Any]) -> None:
    """Initialise the list again with 3 and 4."""
    containers.UniqueList[typing.Any].__init__(values, 3, 4)


@pytest.mark.parametrize(
    'write', [four_twice_extend, four_twice_add, four_twice_init]
)
def test_unique_list_compound_write_through_a_base_is_one_write(
    write: collections.abc.Callable[[containers.UniqueList[typing.Any]], None],
) -> None:
    """Put back the list of before a compound write that fails (R3)."""
    values: containers.UniqueList[typing.Any] = FourTwiceUniqueList(1, 2)

    with pytest.raises(ValueError, match='Duplicate'):
        write(values)

    assert list(values) == [1, 2]
    assert_membership_follows(values)


def test_unique_list_construction_through_a_base_is_one_write() -> None:
    """Leave no partial list when the values of a new list fail (R3)."""
    values: containers.UniqueList[typing.Any] = FourTwiceUniqueList()
    with pytest.raises(ValueError, match='Duplicate'):
        containers.UniqueList[typing.Any].__init__(values, 3, 4)

    assert list(values) == []
    assert_membership_follows(values)


class SeededList(list[typing.Any]):
    """A list base whose ``__new__`` stores 1 and whose ``__init__`` waits."""

    def __new__(cls, *args: typing.Any, **kwargs: typing.Any) -> typing.Any:
        """Allocate the list and store 1 in it."""
        instance: typing.Any = super().__new__(cls)
        LIST_BASE.append(instance, 1)
        return instance

    def __init__(self, *args: typing.Any, **kwargs: typing.Any) -> None:
        """Store nothing."""


#: A UniqueList whose list base stores 1 when it is allocated.
SeededUniqueList: type[containers.UniqueList[typing.Any]] = type(
    'SeededUniqueList', (containers.UniqueList, SeededList), {}
)


def seeded_new() -> containers.UniqueList[typing.Any]:
    """Create the list."""
    return SeededUniqueList()


def seeded_copy() -> containers.UniqueList[typing.Any]:
    """Copy a list, which allocates the copy through ``__new__``."""
    return copy.copy(SeededUniqueList())


def seeded_deepcopy() -> containers.UniqueList[typing.Any]:
    """Copy a list deeply."""
    return copy.deepcopy(SeededUniqueList())


def seeded_pickle() -> containers.UniqueList[typing.Any]:
    """Pickle a list and load it, which allocates through ``__new__``."""
    loaded: containers.UniqueList[typing.Any] = pickle.loads(
        pickle.dumps(SeededUniqueList())
    )
    return loaded


@pytest.mark.parametrize(
    'create', [seeded_new, seeded_copy, seeded_deepcopy, seeded_pickle]
)
def test_unique_list_allocation_that_stores_items(
    create: collections.abc.Callable[[], containers.UniqueList[typing.Any]],
) -> None:
    """Make what the ``__new__`` of a list base stores a member (R3)."""
    values: containers.UniqueList[typing.Any] = create()

    assert list(values) == [1]
    assert_membership_follows(values)
    values.append(1)
    assert list(values) == [1]


def test_unique_list_allocation_that_stores_a_duplicate() -> None:
    """Refuse a list whose base stores the same item twice (R3)."""

    class TwiceSeeded(list[typing.Any]):
        """A list base whose ``__new__`` stores 1 twice."""

        def __new__(cls, *args: typing.Any) -> typing.Any:
            """Allocate the list and store 1 twice."""
            instance: typing.Any = super().__new__(cls)
            LIST_BASE.extend(instance, [1, 1])
            return instance

    twice: type[containers.UniqueList[typing.Any]] = type(
        'TwiceSeededUniqueList', (containers.UniqueList, TwiceSeeded), {}
    )
    with pytest.raises(ValueError, match='Duplicate value: 1'):
        twice()


def test_label_huge_int_without_a_digit_limit() -> None:
    """Write a huge int by its size even when the digit limit is off (R1)."""
    # Writing all digits costs more than linear time, and the message
    # shows 180 of them at most. Ints of up to 4300 digits are written as
    # with the default limit. An interpreter without the setting, such as
    # CPython 3.10.6, has no limit, so there a lower limit does not exist
    # and the int of 1001 digits is written.
    with int_digits.int_digit_limit(0):
        assert label(10**20000) == '<int of 66439 bits>'
        assert label(-(2**14285)) == '<int of 14286 bits>'
        assert label(10**4299).startswith('1000')
        assert label(10**4299).endswith('...')

    with int_digits.int_digit_limit(640) as limited:
        shown: str = label(10**1000)

    if limited:
        assert shown == '<int of 3322 bits>'
    else:
        assert shown.startswith('1000')
        assert shown.endswith('...')

    assert label(10**4299).startswith('1000')


def test_label_reads_no_class_of_a_replaced_module_class(
    calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check a class of a loaded module by its type, not `isinstance` (R1)."""
    monkeypatch.setattr(decimal, 'Decimal', class_probe(calls)())
    monkeypatch.setattr(fractions, 'Fraction', class_probe(calls)())

    assert label(Calls()).startswith('<')
    assert calls.names == []


def test_unique_list_slice_deletion_keeps_the_membership_whole() -> None:
    """Keep the members of before when a release and its rebuild fail."""
    # `b` hashes to 0, the others to 1. Taking `b` and `c` out of the
    # membership discards `b` and then compares `c` with `a`, which raises
    # once armed, and building the membership of `[a, d]` again compares
    # `d` with `a` and raises as well. The deletion stands, and the
    # membership is the one of before, with `b` (CONT-R10-02).
    a: CollidingTrap = CollidingTrap(1)
    b: CollidingTrap = CollidingTrap(0)
    c: CollidingTrap = CollidingTrap(1)
    d: CollidingTrap = CollidingTrap(1)
    values: containers.UniqueList[CollidingTrap] = containers.UniqueList(
        a, b, c, d
    )
    members: list[int] = member_ids(values)
    a.trap = lambda: True

    del values[1:3]

    a.trap = lambda: False
    assert list(values) == [a, d]
    assert member_ids(values) == members


class PlaceholderPop(list[typing.Any]):
    """A list base whose ``pop`` leaves an unhashable placeholder behind."""

    def pop(self, index: typing.SupportsIndex = -1) -> typing.Any:
        """Remove the item, then store a placeholder that cannot be hashed."""
        removed: typing.Any = LIST_BASE.pop(self, index)
        LIST_BASE.append(self, [])
        return removed


class PlaceholderUniqueList(containers.UniqueList[typing.Any], PlaceholderPop):
    """A UniqueList whose base leaves a placeholder after ``pop``."""


def test_unique_list_removal_through_a_base_keeps_its_result() -> None:
    """Return what a base removed although its storage cannot be members."""
    # The placeholder cannot be hashed, so the membership cannot follow
    # the storage. The removal stands and returns its item, and the
    # membership of before stays, as for any removal (CONT-R10-03).
    values: PlaceholderUniqueList = PlaceholderUniqueList(1, 2, 3)
    members: list[int] = member_ids(values)

    popped: int = values.pop()
    assert popped == 3
    assert list(LIST_BASE.__iter__(values)) == [1, 2, []]
    assert member_ids(values) == members


class DuplicatePop(list[typing.Any]):
    """A list base whose ``pop`` stores a copy of the first item after."""

    def pop(self, index: typing.SupportsIndex = -1) -> typing.Any:
        """Remove the item, then store the first item a second time."""
        removed: typing.Any = LIST_BASE.pop(self, index)
        LIST_BASE.append(self, next(LIST_BASE.__iter__(self)))
        return removed


class DuplicateUniqueList(containers.UniqueList[typing.Any], DuplicatePop):
    """A UniqueList whose base repeats an item after ``pop``."""


def test_unique_list_removal_through_a_base_that_repeats_an_item() -> None:
    """Keep a removal whose base put a duplicate in, with its survivors."""
    # The duplicate cannot enter, but the removal stands and returns its
    # item, and the membership is built from what the list stores
    # (CONT-R10-03).
    values: DuplicateUniqueList = DuplicateUniqueList(1, 2, 3)

    popped: int = values.pop()
    assert popped == 3
    assert list(LIST_BASE.__iter__(values)) == [1, 2, 1]
    assert member_ids(values) == sorted([id(1), id(2)])


def seeded_with(
    policy: containers.OnDuplicate,
    *steps: str,
    kind: type[containers.UniqueList[typing.Any]] = SeededUniqueList,
) -> containers.UniqueList[typing.Any]:
    """Create a seeded list with a policy and change it step by step."""
    values: containers.UniqueList[typing.Any] = kind(on_duplicate=policy)
    step: str
    for step in steps:
        if step == 'append':
            values.append(2)
        elif step == 'reverse':
            values.reverse()
        else:
            values.remove(1)
    return values


def pickled(
    protocol: int,
) -> collections.abc.Callable[
    [containers.UniqueList[typing.Any]], containers.UniqueList[typing.Any]
]:
    """Return a copier that pickles with the protocol and loads again."""

    def copier(
        values: containers.UniqueList[typing.Any],
    ) -> containers.UniqueList[typing.Any]:
        """Pickle the list and load it."""
        loaded: containers.UniqueList[typing.Any] = pickle.loads(
            pickle.dumps(values, protocol)
        )
        return loaded

    return copier


@pytest.mark.parametrize(
    'copier',
    [copy.copy, copy.deepcopy, *map(pickled, range(6))],
    ids=['copy', 'deepcopy', *(f'pickle{p}' for p in range(6))],
)
@pytest.mark.parametrize('policy', ['ignore', 'raise'])
@pytest.mark.parametrize(
    ('steps', 'expected'),
    [((), [1]), (('append', 'reverse'), [2, 1]), (('remove', 'append'), [2])],
    ids=['seed', 'reordered', 'removed seed'],
)
def test_unique_list_copy_of_a_seeded_list_keeps_its_items(
    copier: collections.abc.Callable[
        [containers.UniqueList[typing.Any]], containers.UniqueList[typing.Any]
    ],
    policy: containers.OnDuplicate,
    steps: tuple[str, ...],
    expected: list[int],
) -> None:
    """Restore the saved items in order, not after a seed (CONT-R10-04)."""
    # The `__new__` of the base stores 1 in the copy before the items are
    # restored. The copy holds the items of the original in their order,
    # without the seed when the original had removed it, and the policy
    # 'raise' does not refuse the 1 of the original as a duplicate.
    values: containers.UniqueList[typing.Any] = seeded_with(policy, *steps)
    assert list(values) == expected

    restored: containers.UniqueList[typing.Any] = copier(values)

    assert type(restored) is SeededUniqueList
    assert list(restored) == expected
    assert restored.on_duplicate == policy
    assert_membership_follows(restored)


def seed_after_allocation(
    cls: type[containers.UniqueList[typing.Any]],
    *args: typing.Any,
    **kwargs: typing.Any,
) -> containers.UniqueList[typing.Any]:
    """Allocate the list and append 1 to it."""
    allocate: typing.Any = containers.UniqueList.__new__
    instance: containers.UniqueList[typing.Any] = allocate(cls)
    instance.append(1)
    return instance


def keep_the_seed(
    self: containers.UniqueList[typing.Any],
    *args: typing.Any,
    on_duplicate: containers.OnDuplicate = 'ignore',
) -> None:
    """Set the policy and keep the items."""
    self.on_duplicate = on_duplicate


#: A UniqueList subclass whose own ``__new__`` appends 1.
SelfSeededUniqueList: type[containers.UniqueList[typing.Any]] = type(
    'SelfSeededUniqueList',
    (containers.UniqueList,),
    {'__new__': seed_after_allocation, '__init__': keep_the_seed},
)


@pytest.mark.parametrize(
    'copier',
    [copy.copy, copy.deepcopy, *map(pickled, range(6))],
    ids=['copy', 'deepcopy', *(f'pickle{p}' for p in range(6))],
)
@pytest.mark.parametrize('policy', ['ignore', 'raise'])
@pytest.mark.parametrize(
    ('steps', 'expected'),
    [((), [1]), (('append', 'reverse'), [2, 1]), (('remove', 'append'), [2])],
    ids=['seed', 'reordered', 'removed seed'],
)
def test_unique_list_copy_of_a_self_seeded_list_keeps_its_items(
    copier: collections.abc.Callable[
        [containers.UniqueList[typing.Any]], containers.UniqueList[typing.Any]
    ],
    policy: containers.OnDuplicate,
    steps: tuple[str, ...],
    expected: list[int],
) -> None:
    """Restore the items of a subclass whose own ``__new__`` seeds them."""
    # As for a list base that seeds (CONT-R10-04), for a `__new__` of the
    # subclass itself, which appends through the list.
    values: containers.UniqueList[typing.Any] = seeded_with(
        policy, *steps, kind=SelfSeededUniqueList
    )
    assert list(values) == expected

    restored: containers.UniqueList[typing.Any] = copier(values)

    assert type(restored) is SelfSeededUniqueList
    assert list(restored) == expected
    assert restored.on_duplicate == policy
    assert_membership_follows(restored)


def restore_as_the_list_does(self: typing.Any, state: typing.Any) -> None:
    """Restore the state through ``UniqueList.__setstate__``."""
    containers.UniqueList[typing.Any].__setstate__(self, state)


#: A seeded list with a ``__setstate__`` of its own.
OwnStateSeededList: type[containers.UniqueList[typing.Any]] = type(
    'OwnStateSeededList',
    (SeededUniqueList,),
    {'__setstate__': restore_as_the_list_does},
)


def test_unique_list_reduce_keeps_the_default_description() -> None:
    """Describe a list with the default state where nothing is seeded."""
    # Only a list base that stores items when it is allocated moves the
    # items into the state, for protocol 2 and up, and only when the class
    # did not replace `__setstate__`, which expects the default state
    # (CONT-R10-04).
    plain: containers.UniqueList[int] = containers.UniqueList(1, 2)
    seeded: containers.UniqueList[typing.Any] = SeededUniqueList()
    own: containers.UniqueList[typing.Any] = OwnStateSeededList()

    assert plain.__reduce_ex__(4)[3] is not None
    assert seeded.__reduce_ex__(1) == object.__reduce_ex__(seeded, 1)
    assert own.__reduce_ex__(4)[3] is not None
    assert seeded.__reduce_ex__(4)[3] is None


class MigratingListBase(list[typing.Any]):
    """A list base whose ``__setstate__`` appends a migration marker."""

    def __setstate__(self, state: typing.Any) -> None:
        """Restore the attributes and store 99 behind the items."""
        vars(self).update(state or {})
        LIST_BASE.append(self, 99)


class MigratingUniqueList(
    containers.UniqueList[typing.Any], MigratingListBase
):
    """A UniqueList with a ``__new__`` and a restoring list base after it."""

    def __new__(cls, *args: typing.Any, **kwargs: typing.Any) -> typing.Any:
        """Allocate through the next class."""
        return super().__new__(cls)


@pytest.mark.parametrize(
    ('how', 'expected'),
    [
        *((f'pickle-{protocol}', [1, 2, 99]) for protocol in range(6)),
        ('copy', [99, 1, 2]),
        ('deepcopy', [99, 1, 2]),
    ],
)
def test_unique_list_keeps_what_a_base_setstate_writes(
    how: str, expected: list[int]
) -> None:
    """Keep the item that a ``__setstate__`` of a list base stores."""
    # A class with a `__new__` of its own moved the items into the state,
    # and restoring them overwrote what the `__setstate__` of the base
    # wrote. 4.2.2 kept it, after the items for `pickle` and before them
    # for `copy`, which restores the state first (CONT-R15-01).
    original: containers.UniqueList[typing.Any] = MigratingUniqueList(1, 2)
    restored: containers.UniqueList[typing.Any]
    if how == 'copy':
        restored = copy.copy(original)
    elif how == 'deepcopy':
        restored = copy.deepcopy(original)
    else:
        protocol: int = int(how.rpartition('-')[2])
        restored = pickle.loads(pickle.dumps(original, protocol=protocol))

    assert type(restored) is MigratingUniqueList
    assert list(LIST_BASE.__iter__(restored)) == expected
    assert_membership_follows(restored)
    restored.append(99)
    assert list(LIST_BASE.__iter__(restored)) == expected


def write_front(
    queue: collections.deque[typing.Any], index: object, value: object
) -> None:
    """Store the value at the front instead of the position."""
    DEQUE_BASE.__setitem__(queue, 0, value)


def delete_front(queue: collections.deque[typing.Any], index: object) -> None:
    """Delete the front item instead of the position."""
    DEQUE_BASE.__delitem__(queue, 0)


def insert_front(
    queue: collections.deque[typing.Any], index: object, value: object
) -> None:
    """Insert the value at the front instead of the position."""
    DEQUE_BASE.appendleft(queue, value)


def remove_front(queue: collections.deque[typing.Any], value: object) -> None:
    """Remove the front item instead of the value."""
    DEQUE_BASE.popleft(queue)


#: A deque base whose writes by position always address the front. It is
#: built by `type`, because its methods do not take a slice as the
#: methods of `MutableSequence` do.
FrontWritingDeque: type[collections.deque[typing.Any]] = type(
    'FrontWritingDeque',
    (collections.deque,),
    {
        '__setitem__': write_front,
        '__delitem__': delete_front,
        'insert': insert_front,
        'remove': remove_front,
    },
)
#: A SliceableDeque with a deque base that writes the front.
FrontSliceableDeque: type[containers.SliceableDeque[typing.Any]] = type(
    'FrontSliceableDeque',
    (containers.SliceableDeque, FrontWritingDeque),
    {},
)


@pytest.mark.parametrize(
    ('name', 'args', 'kept'),
    [
        ('__setitem__', (1, 99), [10, 99, 30]),
        ('__setitem__', (-1, 99), [10, 20, 99]),
        ('__delitem__', (1,), [10, 30]),
        ('__delitem__', (-1,), [10, 20]),
        ('insert', (2, 99), [10, 20, 99, 30]),
        ('insert', (-1, 99), [10, 20, 99, 30]),
        ('remove', (30,), [10, 20]),
    ],
)
def test_sliceable_deque_writes_the_position_it_names(
    name: str, args: tuple[int, ...], kept: list[int]
) -> None:
    """Write the position the index names, whatever a deque base does."""
    # The writes by position and `remove` are the ones of
    # `collections.deque` itself, as `pop` is, so a deque base after the
    # class cannot write another position (CONT-R10-05).
    queue: containers.SliceableDeque[typing.Any] = FrontSliceableDeque(
        [10, 20, 30]
    )

    getattr(queue, name)(*args)

    assert list(queue) == kept


def test_sliceable_deque_subscription_writes_the_position_it_names() -> None:
    """Write through subscription syntax as through the methods."""
    queue: containers.SliceableDeque[typing.Any] = FrontSliceableDeque(
        [10, 20]
    )

    queue[1] = 99
    assert list(queue) == [10, 99]
    del queue[1]
    assert list(queue) == [10]


def python_datetime(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """Return the datetime module written in Python, as PyPy has it.

    It is put in the place of `datetime` in `sys.modules`, where the label
    finds the classes it writes from their fields.
    """
    module: types.ModuleType
    if isinstance(vars(datetime.date)['year'], property):
        # PyPy, whose datetime module is written in Python.
        module = datetime
    elif importlib.util.find_spec('_pydatetime') is not None:
        module = importlib.import_module('_pydatetime')
    else:
        # Python 3.10 and 3.11 keep the Python version in `datetime.py`,
        # which takes the C version from `_datetime` when it can.
        spec: typing.Any = importlib.util.find_spec('datetime')
        module = importlib.util.module_from_spec(spec)
        with monkeypatch.context() as patch:
            patch.setitem(sys.modules, '_datetime', None)
            spec.loader.exec_module(module)

    monkeypatch.setitem(sys.modules, 'datetime', module)
    return module


def test_label_reads_a_stored_fold_without_its_hooks(
    calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Read a fold of an int subclass without asking it (CONT-R10-06)."""
    # The datetime classes written in Python store the `fold` they were
    # given, an int subclass included, where the C classes store 0 or 1.
    module: types.ModuleType = python_datetime(monkeypatch)

    def truth(self: int) -> bool:
        """Record the truth test once armed and raise."""
        if calls.armed:
            calls.names.append('__bool__')
            raise RuntimeError('hook __bool__ was called')
        return True

    fold: object = hostile(int, calls, 'Fold', __bool__=truth)(1)
    moment: object = module.time(1, 2, fold=fold)
    stamp: object = module.datetime(2000, 1, 2, 3, 4, 5, fold=fold)
    calls.armed = True

    assert label(moment) == 'datetime.time(1, 2, fold=1)'
    assert label(stamp) == 'datetime.datetime(2000, 1, 2, 3, 4, 5, fold=1)'
    assert calls.names == []


def test_label_shows_a_fold_that_is_no_int_by_its_type(
    calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Show a time by its type when its stored fold is not an int."""
    # 1.0 is equal to 1, which is all the Python version checks.
    module: types.ModuleType = python_datetime(monkeypatch)
    moment: object = module.time(1, 2, fold=1.0)

    assert label(moment) == '<time object>'


def peak_allocation(call: collections.abc.Callable[[], object]) -> int:
    """Return the most memory the call allocated, as `tracemalloc` sees it.

    PyPy has no `tracemalloc`, so there the call runs and 0 is returned,
    and only the labels it wrote are checked.
    """
    if importlib.util.find_spec('_tracemalloc') is None:
        call()
        return 0

    tracer: typing.Any = importlib.import_module('tracemalloc')
    tracer.start()
    try:
        call()
        peak: int = tracer.get_traced_memory()[1]
    finally:
        tracer.stop()

    return peak


#: A name far longer than any label, which no error path may copy whole.
LONG_NAME: str = 'n' * 2_000_000


def long_named_values() -> list[tuple[str, object, str]]:
    """Return values whose label has a long name in it, and its start."""
    zone: datetime.timezone = datetime.timezone(
        datetime.timedelta(hours=1), LONG_NAME
    )
    named: type = type(LONG_NAME, (), {})
    in_module: type = type('Spam', (), {'__module__': LONG_NAME})
    day: type = type(LONG_NAME, (datetime.date,), {})
    # A short `bytearray`, whose `repr` writes the name of the subclass
    # (CONT-R11-04).
    buffer: type = type(LONG_NAME, (bytearray,), {})
    # Where the fields are properties, as on PyPy, a subclass is shown by
    # its type, see `test_label_datetime_subclass_whose_hooks_raise`.
    native: bool = isinstance(
        vars(datetime.date)['year'], types.GetSetDescriptorType
    )
    return [
        (
            'datetime zone',
            datetime.datetime(2000, 1, 2, tzinfo=zone),
            (
                'datetime.datetime(2000, 1, 2, 0, 0, tzinfo=datetime.timezone('
                "datetime.timedelta(seconds=3600), 'nnn"
            ),
        ),
        (
            'time zone',
            datetime.time(3, 4, tzinfo=zone),
            'datetime.time(3, 4, tzinfo=datetime.timezone(',
        ),
        ('class', named, f"<class '{__name__}.nnn"),
        ('module', in_module, "<class 'nnn"),
        ('instance', named(), '<nnn'),
        ('date subclass', day(2000, 1, 2), 'nnn' if native else '<nnn'),
        ('short bytearray subclass', buffer(b'x'), 'nnn'),
    ]


@pytest.mark.parametrize(
    ('value', 'start'),
    [(value, start) for _, value, start in long_named_values()],
    ids=[name for name, _, _ in long_named_values()],
)
def test_label_cuts_a_long_name_before_writing_it(
    value: object, start: str
) -> None:
    """Write no more of a name than the label can show (CONT-R10-07)."""
    # The name is cut to what is left of the budget before the label is
    # written around it, so the error path copies none of its 2,000,000
    # characters.
    shown: list[str] = []
    peak: int = peak_allocation(lambda: shown.append(label(value)))

    assert peak < 100_000
    assert shown[0].startswith(start[:180])
    assert shown[0].endswith('...')
    assert len(shown[0]) <= 183


@pytest.mark.parametrize(
    'module', [decimal, pydecimal], ids=['decimal', 'pydecimal']
)
def test_label_shows_a_huge_decimal_by_its_size(
    module: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Write no Decimal with more digits than an int may have (CONT-R10-07)."""
    # The C version counts its digits by its size, the Python version
    # keeps them as text.
    monkeypatch.setitem(sys.modules, 'decimal', module)
    # From its digits, which the Python version does not read as an int.
    huge: object = module.Decimal((0, (1,) * 1_000_000, 0))
    shown: list[str] = []
    peak: int = peak_allocation(
        lambda: shown.extend((label(huge), text(huge)))
    )

    assert peak < 100_000
    assert shown == ['<Decimal with too many digits to show>'] * 2
    # The digits of an int under its default limit are written and cut.
    assert label(module.Decimal('1' * 4000)).startswith("Decimal('111")


@pytest.mark.parametrize(
    'value',
    [
        fractions.Fraction(10**5000, 3),
        fractions.Fraction(3, 10**5000 + 1),
    ],
    ids=['numerator', 'denominator'],
)
def test_label_shows_a_huge_fraction_by_its_size(value: object) -> None:
    """Label a Fraction with a huge part as the converters do."""
    # The shared label rule of the round 10 lead ruling, in the wording of
    # the converters. 4.2.2 raised the error of the int digit limit here.
    assert label(value) == '<Fraction with too many digits to show>'
    assert text(value) == '<Fraction with too many digits to show>'


class CountingLengthDeque(containers.SliceableDeque[int]):
    """A deque whose ``__len__`` reports 2 and records every call."""

    def __init__(
        self, values: collections.abc.Iterable[int], maxlen: int | None = None
    ) -> None:
        """Store the values and start without calls."""
        super().__init__(values, maxlen)
        self.lengths: int = 0

    def __len__(self) -> int:
        """Record the call and report 2."""
        self.lengths += 1
        return 2


@pytest.mark.parametrize(
    ('name', 'args', 'kept'),
    [
        ('__setitem__', (-1, 99), [10, 20, 30, 99]),
        ('__setitem__', (3, 99), [10, 20, 30, 99]),
        ('__setitem__', (-4, 99), [99, 20, 30, 40]),
        ('__delitem__', (-1,), [10, 20, 30]),
        ('__delitem__', (3,), [10, 20, 30]),
        ('__delitem__', (-4,), [20, 30, 40]),
        ('insert', (-1, 99), [10, 20, 30, 99, 40]),
        ('insert', (3, 99), [10, 20, 30, 99, 40]),
        ('insert', (10, 99), [10, 20, 30, 40, 99]),
        ('insert', (-10, 99), [99, 10, 20, 30, 40]),
        ('remove', (40,), [10, 20, 30]),
    ],
)
def test_sliceable_deque_writes_count_the_stored_items(
    name: str, args: tuple[int, ...], kept: list[int]
) -> None:
    """Count every write position in the stored items (CONT-R10-05)."""
    # The class reports 2 of its 4 items. A negative index counts from 4
    # and the positions 2 and 3 exist, on CPython and PyPy alike, and the
    # reported length is never read.
    queue: CountingLengthDeque = CountingLengthDeque([10, 20, 30, 40])

    getattr(queue, name)(*args)

    assert list(DEQUE_BASE.__iter__(queue)) == kept
    assert queue.lengths == 0


class DequeLengthMeta(type):
    """A metaclass that reports the ``__len__`` of a deque for its class."""

    @property
    def __len__(cls) -> typing.Any:
        """Report the length method of ``collections.deque``."""
        return DEQUE_BASE.__len__


class MetaLengthDeque(CountingLengthDeque, metaclass=DequeLengthMeta):
    """A deque that reports 2, whose metaclass reports the deque length."""


@pytest.mark.parametrize(
    ('name', 'args', 'kept'),
    [
        ('__setitem__', (-1, 99), [10, 20, 30, 99]),
        ('__delitem__', (-1,), [10, 20, 30]),
        ('insert', (-1, 99), [10, 20, 30, 99, 40]),
        ('insert', (3, 99), [10, 20, 30, 99, 40]),
    ],
)
def test_sliceable_deque_writes_ignore_a_metaclass_length(
    name: str, args: tuple[int, ...], kept: list[int]
) -> None:
    """Find ``__len__`` in the class namespaces, not through the metaclass."""
    # A data descriptor on the metaclass answered the lookup of `type`, so
    # the class kept the slots of the deque, which count from the length
    # the instance reports: `q[-1] = 99` wrote the second item, as in
    # 4.2.2 (CONT-R15-04).
    queue: CountingLengthDeque = MetaLengthDeque([10, 20, 30, 40])

    getattr(queue, name)(*args)

    assert list(DEQUE_BASE.__iter__(queue)) == kept
    assert queue.lengths == 0


def test_sliceable_deque_subscription_counts_the_stored_items() -> None:
    """Write through subscription syntax as through the methods."""
    queue: CountingLengthDeque = CountingLengthDeque([10, 20, 30, 40])

    queue[-1] = 99
    del queue[-2]

    assert list(DEQUE_BASE.__iter__(queue)) == [10, 20, 99]
    assert queue.lengths == 0


@pytest.mark.parametrize('reported', [False, True])
@pytest.mark.parametrize(
    ('write', 'index'),
    [
        ('set', 4),
        ('set', -5),
        ('set', 2**100),
        ('set', -(2**100)),
        ('set', 'x'),
        ('set', 1.0),
        ('delete', 4),
        ('delete', -5),
        ('delete', 2**100),
        ('delete', 'x'),
        ('set', slice(1, 2)),
        ('delete', slice(1, 2)),
    ],
)
def test_sliceable_deque_refuses_an_index_as_a_deque_does(
    write: str, index: typing.Any, reported: bool
) -> None:
    """Refuse an index that names no item with the error of a deque."""
    plain: collections.deque[int] = collections.deque([1, 2, 3, 4])
    queue: containers.SliceableDeque[int] = (
        CountingLengthDeque([1, 2, 3, 4])
        if reported
        else containers.SliceableDeque([1, 2, 3, 4])
    )
    with pytest.raises(Exception) as expected:
        if write == 'set':
            plain[index] = 9
        else:
            del plain[index]
    with pytest.raises(Exception) as refused:
        if write == 'set':
            queue[index] = 9
        else:
            del queue[index]

    assert type(refused.value) is type(expected.value)
    assert str(refused.value) == str(expected.value)
    assert list(DEQUE_BASE.__iter__(queue)) == [1, 2, 3, 4]


def test_sliceable_deque_reads_a_write_index_once() -> None:
    """Read the ``__index__`` of an index once per write."""
    reads: list[int] = []

    class Index:
        """An index that records how often it is read."""

        def __index__(self) -> int:
            reads.append(1)
            return 1

    for queue in (
        containers.SliceableDeque([1, 2, 3]),
        CountingLengthDeque([1, 2, 3]),
    ):
        reads.clear()
        queue[typing.cast(int, Index())] = 9
        del queue[typing.cast(int, Index())]
        queue.insert(typing.cast(int, Index()), 7)
        assert list(DEQUE_BASE.__iter__(queue)) == [1, 7, 3]
        assert len(reads) == 3


@pytest.mark.parametrize('reported', [False, True])
def test_sliceable_deque_insert_into_a_full_deque(reported: bool) -> None:
    """Refuse an insert into a full bounded deque as a deque does."""
    queue: containers.SliceableDeque[int] = (
        CountingLengthDeque([1, 2], 2)
        if reported
        else containers.SliceableDeque([1, 2], 2)
    )
    with pytest.raises(IndexError, match='deque already at its maximum size'):
        queue.insert(0, 9)
    with pytest.raises(TypeError):
        queue.insert(typing.cast(int, 'x'), 9)

    assert list(DEQUE_BASE.__iter__(queue)) == [1, 2]


def test_unique_list_reads_its_list_bases_when_created(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Use the writes that a list base had when the subclass was created."""
    # Which writes a base takes over is recorded once per class, so that a
    # class without such a base writes the list itself without looking at
    # its bases (host perf ruling, round 10).
    calls: list[object] = []

    class LateBase(list[typing.Any]):
        """A list base that gets an ``append`` after the class exists."""

    late: type[containers.UniqueList[typing.Any]] = type(
        'LateUniqueList', (containers.UniqueList, LateBase), {}
    )

    def recording(self: list[typing.Any], value: object) -> None:
        """Record the value and append it."""
        calls.append(value)
        LIST_BASE.append(self, value)

    monkeypatch.setattr(LateBase, 'append', recording, raising=False)
    values: containers.UniqueList[typing.Any] = late(1)
    values.append(2)

    assert calls == []
    assert list(values) == [1, 2]
    assert_membership_follows(values)


@pytest.mark.parametrize(
    ('write', 'index'),
    [('set', 2**100), ('set', -(2**100)), ('delete', 2**100)],
)
def test_sliceable_deque_with_a_deque_base_refuses_a_huge_index(
    write: str, index: int
) -> None:
    """Refuse an index beyond the index size with the error of a deque."""
    # The class gets the guarded writes for its deque base and counts
    # positions as a deque does, so an int that does not fit the index
    # size raises the error that subscription of a plain deque raises.
    plain: collections.deque[int] = collections.deque([1, 2])
    queue: containers.SliceableDeque[typing.Any] = FrontSliceableDeque([1, 2])
    with pytest.raises(Exception) as expected:
        if write == 'set':
            plain[index] = 9
        else:
            del plain[index]
    with pytest.raises(Exception) as refused:
        if write == 'set':
            queue[index] = 9
        else:
            del queue[index]

    assert type(refused.value) is type(expected.value)
    assert str(refused.value) == str(expected.value)
    assert list(DEQUE_BASE.__iter__(queue)) == [1, 2]


def test_sliceable_deque_keeps_the_writes_of_a_subclass() -> None:
    """Leave a write that a subclass defines itself in place."""
    writes: list[int] = []

    def own_write(
        self: containers.SliceableDeque[int], index: int, value: int
    ) -> None:
        """Record the value and store it with the slot of the deque."""
        writes.append(value)
        DEQUE_BASE.__setitem__(self, index, value)

    def two(self: containers.SliceableDeque[int]) -> int:
        """Report two items."""
        return 2

    reporting: type[containers.SliceableDeque[int]] = type(
        'ReportingDeque',
        (containers.SliceableDeque,),
        {'__len__': two, '__setitem__': own_write},
    )
    queue: containers.SliceableDeque[int] = reporting([10, 20, 30])
    queue[1] = 99
    queue.insert(-1, 7)

    assert writes == [99]
    assert list(DEQUE_BASE.__iter__(queue)) == [10, 99, 7, 30]
    assert vars(reporting)['insert'] is vars(containers)['_guarded_insert']


def test_sliceable_deque_plain_class_writes_with_the_slots() -> None:
    """Give the plain class the writes of ``collections.deque`` itself."""
    for name in ('__setitem__', '__delitem__', 'insert', 'remove'):
        assert name not in vars(containers.SliceableDeque)
        assert getattr(containers.SliceableDeque, name) is getattr(
            DEQUE_BASE, name
        )


def test_sliceable_deque_keeps_the_writes_of_a_parent_and_a_mixin() -> None:
    """Leave a write of a class before ``SliceableDeque`` in the bases."""
    # A subclass that needs the guarded writes gets them only for the
    # writes that come from after `SliceableDeque`: an override in a parent
    # or a mixin before it is used, as when the writes were methods of
    # `SliceableDeque` (host perf ruling, round 10).
    calls: list[str] = []

    def stored(self: containers.SliceableDeque[int]) -> int:
        """Report the number of stored items."""
        return DEQUE_BASE.__len__(self)

    class RecordingParent(containers.SliceableDeque[int]):
        """A parent with an item assignment of its own."""

        def __setitem__(self, index: typing.Any, value: typing.Any) -> None:
            """Record the write and pass it on."""
            calls.append('parent')
            super().__setitem__(index, value)

    class RecordingMixin:
        """A mixin with an ``insert`` of its own."""

        def insert(self, index: int, value: int) -> None:
            """Record the write and pass it on."""
            calls.append('mixin')
            next_insert: typing.Any = super()
            next_insert.insert(index, value)

    below: type[containers.SliceableDeque[int]] = type(
        'BelowParent', (RecordingParent,), {'__len__': stored}
    )
    mixed: type[containers.SliceableDeque[int]] = type(
        'MixedDeque',
        (RecordingMixin, containers.SliceableDeque),
        {'__len__': stored},
    )
    first: containers.SliceableDeque[int] = below([1, 2, 3])
    first[1] = 9
    second: containers.SliceableDeque[int] = mixed([1, 2, 3])
    second.insert(1, 9)

    assert calls == ['parent', 'mixin']
    assert list(DEQUE_BASE.__iter__(first)) == [1, 9, 3]
    assert list(DEQUE_BASE.__iter__(second)) == [1, 9, 2, 3]
    assert vars(below)['__delitem__'] is vars(containers)['_guarded_delitem']


class AppendingFinaliser:
    """An item whose finaliser appends 99 to the deque that held it."""

    def __init__(self) -> None:
        """Start without a deque."""
        self.target: collections.deque[typing.Any] | None = None

    def __del__(self) -> None:
        """Append 99 to the deque, as a finaliser may."""
        if self.target is not None:
            DEQUE_BASE.append(self.target, 99)


@pytest.mark.parametrize(
    ('write', 'kept'),
    [('delete', [10, 30, 40, 99]), ('assign', [10, 20, 30, 40, 99])],
)
def test_sliceable_deque_releases_a_written_item_after_the_write(
    write: str, kept: list[int]
) -> None:
    """Run the finaliser of a removed item once the items are in order."""
    # The guarded writes rotate the item to the front, take it and rotate
    # back. They dropped it before rotating back, so on CPython its
    # finaliser appended to the rotated deque: [99, 30, 40, 10] for the
    # deletion. `collections.deque` keeps the item until the order is
    # back, as the guarded writes do now (CONT-R11-01). On an interpreter
    # without reference counting the finaliser runs in `gc.collect`.
    victim: AppendingFinaliser | None = AppendingFinaliser()
    assert victim is not None
    queue: CountingLengthDeque = CountingLengthDeque([10, 0, 30, 40])
    DEQUE_BASE.__setitem__(queue, 1, victim)
    victim.target = queue
    victim = None
    if write == 'delete':
        del queue[1]
    else:
        queue[1] = 20
    gc.collect()
    gc.collect()

    assert list(DEQUE_BASE.__iter__(queue)) == kept


class NeverUnequal:
    """An item of identity equality whose ``!=`` always answers False."""

    def __ne__(self, other: object) -> bool:
        """Claim to equal everything."""
        return False

    __hash__ = object.__hash__


@pytest.mark.parametrize('policy', ['raise', 'ignore'])
def test_unique_list_assignment_of_a_stored_item_ignores_ne(
    policy: containers.OnDuplicate,
) -> None:
    """Treat a value stored at another position as a duplicate."""
    # `b != a` answered False, so assigning `b` over `a` counted as the
    # same item, stored `b` twice and left `a` a member (CONT-R11-02).
    # Whether the value stands for the item is now asked as the membership
    # asks it, by hash and `==` with the item on the left.
    first: NeverUnequal = NeverUnequal()
    second: NeverUnequal = NeverUnequal()
    values: containers.UniqueList[NeverUnequal] = containers.UniqueList(
        first, second, on_duplicate=policy
    )
    if policy == 'raise':
        with pytest.raises(ValueError, match='Duplicate value'):
            values[0] = second
    else:
        values[0] = second

    stored: typing.Any = LIST_BASE.__iter__(values).__next__()
    assert stored is first
    assert [id(item) for item in LIST_BASE.__iter__(values)] == [
        id(first),
        id(second),
    ]
    assert member_ids(values) == sorted((id(first), id(second)))


class ArmedKey:
    """An item equal by key whose hash raises once it is armed."""

    def __init__(self, key: int) -> None:
        """Store the key, unarmed."""
        self.key: int = key
        self.armed: bool = False

    def __hash__(self) -> int:
        """Hash the key, or raise once armed."""
        if self.armed:
            raise TypeError('armed')
        return hash(self.key)

    def __eq__(self, other: object) -> bool:
        """Compare the keys."""
        return isinstance(other, ArmedKey) and other.key == self.key


@pytest.mark.parametrize(('key', 'stands'), [(1, True), (2, False)])
def test_unique_list_assignment_compares_an_unhashable_item(
    key: int, stands: bool
) -> None:
    """Compare with ``==`` when the replaced item cannot be hashed now."""
    old: ArmedKey = ArmedKey(1)
    stored: ArmedKey = ArmedKey(2)
    equal: ArmedKey = ArmedKey(1)
    values: containers.UniqueList[ArmedKey] = containers.UniqueList(
        old, stored, on_duplicate='raise'
    )
    old.armed = True
    value: ArmedKey = equal if key == 1 else stored
    if stands:
        values[0] = value
    else:
        with pytest.raises(ValueError, match='Duplicate value'):
            values[0] = value

    kept: ArmedKey = value if stands else old
    assert [id(item) for item in LIST_BASE.__iter__(values)] == [
        id(kept),
        id(stored),
    ]
    assert member_ids(values) == sorted((id(kept), id(stored)))


def sort_without_arguments(self: list[typing.Any]) -> None:
    """Sort with the defaults of ``list``, taking no arguments."""
    LIST_BASE.sort(self)


#: A list base whose ``sort`` takes no arguments.
NoArgumentSort: type[list[typing.Any]] = type(
    'NoArgumentSort', (list,), {'sort': sort_without_arguments}
)

#: The arguments that ``RecordingSort`` received, one dict per call.
SORT_CALLS: list[dict[str, object]] = []


def sort_recording(self: list[typing.Any], **arguments: typing.Any) -> None:
    """Record the arguments and sort with them."""
    SORT_CALLS.append(dict(arguments))
    LIST_BASE.sort(self, **arguments)


#: A list base that records the arguments of ``sort``.
RecordingSort: type[list[typing.Any]] = type(
    'RecordingSort', (list,), {'sort': sort_recording}
)


def test_unique_list_sort_passes_no_arguments_to_a_base() -> None:
    """Call the ``sort`` of a list base without the arguments left out."""
    # The base got `key=None, reverse=False` and raised a TypeError where
    # 4.2.2, which had no `sort`, called it without arguments
    # (CONT-R11-03).
    plain: type[containers.UniqueList[int]] = type(
        'PlainSortList', (containers.UniqueList, NoArgumentSort), {}
    )
    values: containers.UniqueList[int] = plain(2, 3, 1)
    values.sort()

    assert list(values) == [1, 2, 3]
    assert_membership_follows(values)


def test_unique_list_sort_passes_the_given_arguments_to_a_base() -> None:
    """Hand a list base the arguments as the caller passed them."""
    recording: type[containers.UniqueList[int]] = type(
        'RecordingSortList', (containers.UniqueList, RecordingSort), {}
    )
    values: containers.UniqueList[int] = recording(2, 3, 1)
    SORT_CALLS.clear()
    descending: dict[str, typing.Any] = {'reverse': 1}
    values.sort(**descending)
    values.sort(key=abs)

    calls: list[dict[str, object]] = SORT_CALLS
    assert calls == [{'reverse': 1}, {'key': abs}]
    assert type(calls[0]['reverse']) is int
    assert list(values) == [1, 2, 3]
    assert_membership_follows(values)


def sort_descending(
    self: list[typing.Any], descending: bool = False, **extra: typing.Any
) -> None:
    """Sort with a positional argument and record the extra keywords."""
    SORT_CALLS.append(dict(extra))
    LIST_BASE.sort(self, reverse=descending)


#: A list base whose ``sort`` takes a positional argument of its own.
DescendingSort: type[list[typing.Any]] = type(
    'DescendingSort', (list,), {'sort': sort_descending}
)


def test_unique_list_sort_passes_positional_arguments_to_a_base() -> None:
    """Hand a list base a positional argument and a keyword of its own."""
    # The keyword-only signature refused both before the base ran, where
    # 4.2.2, which had no `sort`, called the base (CONT-R13-02).
    descending: type[containers.UniqueList[int]] = type(
        'DescendingSortList', (containers.UniqueList, DescendingSort), {}
    )
    # Typed as `Any`: the type of `sort` is the one of `list.sort`, and
    # the base takes more.
    values: typing.Any = descending(2, 3, 1)
    SORT_CALLS.clear()
    values.sort(True)
    assert list(values) == [3, 2, 1]

    values.sort(descending=False)
    assert list(values) == [1, 2, 3]

    values.sort(True, removal=True)
    assert list(values) == [3, 2, 1]
    assert SORT_CALLS == [{}, {}, {'removal': True}]
    assert_membership_follows(values)


def sort_outcome(
    values: list[int],
    args: tuple[typing.Any, ...],
    kwargs: dict[str, typing.Any],
) -> tuple[str, list[int]]:
    """Sort and return the error, if any, and the items after it."""
    try:
        values.sort(*args, **kwargs)
    except TypeError as error:
        return str(error), list(LIST_BASE.__iter__(values))

    return '', list(LIST_BASE.__iter__(values))


@pytest.mark.parametrize(
    ('args', 'kwargs'),
    [
        ((True,), {}),
        ((abs,), {}),
        ((None, True), {}),
        ((), {'descending': True}),
        ((None,), {'key': abs}),
    ],
    ids=['bool', 'key', 'key-reverse', 'keyword', 'twice'],
)
def test_unique_list_sort_takes_what_a_list_takes(
    args: tuple[typing.Any, ...], kwargs: dict[str, typing.Any]
) -> None:
    """Refuse or take a positional argument or keyword as a list does."""
    # CPython refuses every one of them, PyPy takes `key` and `reverse` by
    # position (CONT-R13-02).
    values: containers.UniqueList[int] = containers.UniqueList(2, -3, 1)
    expected: tuple[str, list[int]] = sort_outcome([2, -3, 1], args, kwargs)

    assert sort_outcome(values, args, kwargs) == expected
    assert_membership_follows(values)


def test_unique_list_sort_hands_positional_arguments_to_a_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hand ``list.sort`` the positional arguments that it takes on PyPy."""
    # CPython refuses them, so a `list.sort` that takes them as PyPy does
    # stands in for it here. The membership stands aside while it sorts.
    calls: list[tuple[tuple[typing.Any, ...], dict[str, typing.Any]]] = []

    def positional_sort(
        values: list[typing.Any], *args: typing.Any, **kwargs: typing.Any
    ) -> None:
        calls.append((args, kwargs))
        assert vars(values)['_set'] == set()
        LIST_BASE.sort(values, key=args[0], reverse=args[1])

    monkeypatch.setattr(containers, '_LIST_SORT', positional_sort)
    # Typed as `Any`: the type of `sort` is the one of `list.sort` on
    # CPython, which takes no positional argument.
    values: typing.Any = containers.UniqueList(2, -3, 1)
    values.sort(abs, True)

    assert calls == [((abs, True), {})]
    assert list(values) == [-3, 2, 1]
    assert_membership_follows(values)


def sorts_by_position() -> bool:
    """Tell whether ``list.sort`` takes ``key`` by position, as on PyPy."""
    # Typed as `Any`: the type of `list.sort` takes no positional argument.
    sort: typing.Any = LIST_BASE.sort
    try:
        sort([], None)
    except TypeError:
        return False

    return True


def test_unique_list_positional_sort_reverse_that_appends() -> None:
    """Keep what reading a positional ``reverse`` appended, as a member."""
    # On PyPy, `l.sort(None, flag)` read the flag inside `list.sort`, after
    # the membership stood aside, so the 99 that it appended was stored but
    # no member, and `append(99)` stored it twice (CONT-R15-03). CPython
    # refuses the positional arguments before it reads one.
    values: typing.Any = containers.UniqueList(3, 1, 2, on_duplicate='raise')
    flag: typing.Any = AppendingFlag(values, None)
    if not sorts_by_position():
        with pytest.raises(TypeError):
            values.sort(None, flag)

        assert flag.uses == 0
        assert list(LIST_BASE.__iter__(values)) == [3, 1, 2]
        assert_membership_follows(values)
        return

    values.sort(None, flag)

    assert flag.uses == 1
    assert list(LIST_BASE.__iter__(values)) == [1, 2, 3, 99]
    assert_membership_follows(values)
    with pytest.raises(ValueError, match='Duplicate value: 99'):
        values.append(99)


def sort_as_pypy(
    values: list[typing.Any],
    key: collections.abc.Callable[[typing.Any], typing.Any] | None = None,
    reverse: bool = False,
) -> None:
    """Sort as ``list.sort`` does on PyPy, with ``key`` and ``reverse``."""
    LIST_BASE.sort(values, key=key, reverse=reverse)


@pytest.mark.parametrize(
    ('call', 'error'),
    [
        ('positional', None),
        ('keyword', None),
        ('positional', RuntimeError('spam')),
        ('keyword', RuntimeError('spam')),
    ],
    ids=['positional', 'keyword', 'positional-raises', 'keyword-raises'],
)
def test_unique_list_sort_reads_a_positional_reverse_first(
    monkeypatch: pytest.MonkeyPatch, call: str, error: Exception | None
) -> None:
    """Read ``reverse`` before the membership stands aside, as on PyPy."""
    # A `list.sort` that takes `key` and `reverse` by position, as on PyPy,
    # stands in for it on every interpreter (CONT-R15-03).
    # Not required to exist, so that the test shows what happens without.
    monkeypatch.setattr(containers, '_SORT_BY_POSITION', True, raising=False)
    monkeypatch.setattr(containers, '_LIST_SORT', sort_as_pypy)
    values: typing.Any = containers.UniqueList(3, 1, 2, on_duplicate='raise')
    flag: typing.Any = AppendingFlag(values, error)
    with contextlib.ExitStack() as stack:
        if error is not None:
            stack.enter_context(pytest.raises(RuntimeError))
        if call == 'positional':
            values.sort(None, flag)
        else:
            values.sort(None, reverse=flag)

    assert flag.uses == 1
    stored: list[int] = list(LIST_BASE.__iter__(values))
    assert stored == ([3, 1, 2, 99] if error else [1, 2, 3, 99])
    assert_membership_follows(values)
    with pytest.raises(ValueError, match='Duplicate value: 99'):
        values.append(99)


@pytest.mark.parametrize(
    ('args', 'kwargs', 'stored'),
    [
        ((None, True), {}, [3, 2, 1]),
        ((None, False), {}, [1, 2, 3]),
        ((abs,), {'reverse': True}, [3, 2, 1]),
        ((abs,), {}, [1, 2, 3]),
    ],
    ids=['true', 'false', 'keyword', 'key-only'],
)
def test_unique_list_sort_takes_pypy_forms(
    monkeypatch: pytest.MonkeyPatch,
    args: tuple[typing.Any, ...],
    kwargs: dict[str, typing.Any],
    stored: list[int],
) -> None:
    """Sort with the positional forms that PyPy takes."""
    # Not required to exist, so that the test shows what happens without.
    monkeypatch.setattr(containers, '_SORT_BY_POSITION', True, raising=False)
    monkeypatch.setattr(containers, '_LIST_SORT', sort_as_pypy)
    values: typing.Any = containers.UniqueList(3, 1, 2)
    values.sort(*args, **kwargs)

    assert list(LIST_BASE.__iter__(values)) == stored
    assert_membership_follows(values)


@pytest.mark.parametrize(
    ('args', 'kwargs'),
    [
        ((None, False, 1), {}),
        ((None,), {'key': abs}),
        ((None, False), {'reverse': True}),
        ((), {'descending': True}),
    ],
    ids=['three', 'key-twice', 'reverse-twice', 'other-keyword'],
)
def test_unique_list_sort_hands_pypy_its_refusals(
    monkeypatch: pytest.MonkeyPatch,
    args: tuple[typing.Any, ...],
    kwargs: dict[str, typing.Any],
) -> None:
    """Leave a form that PyPy refuses to ``list.sort`` and its error."""
    monkeypatch.setattr(containers, '_SORT_BY_POSITION', True, raising=False)
    monkeypatch.setattr(containers, '_LIST_SORT', sort_as_pypy)
    values: typing.Any = containers.UniqueList(3, 1, 2)
    plain: typing.Any = [3, 1, 2]
    with pytest.raises(TypeError) as expected:
        sort_as_pypy(plain, *args, **kwargs)
    with pytest.raises(TypeError) as refused:
        values.sort(*args, **kwargs)

    assert str(refused.value) == str(expected.value)
    assert list(LIST_BASE.__iter__(values)) == [3, 1, 2]
    assert_membership_follows(values)


#: The keyword names that ``OrderRecordingSort`` received, per call.
SORT_ORDERS: list[tuple[str, ...]] = []


def sort_recording_order(
    self: list[typing.Any], **options: typing.Any
) -> None:
    """Record the order of the keywords, then sort with them."""
    SORT_ORDERS.append(tuple(options))
    LIST_BASE.sort(self, **options)


#: A list base whose ``sort`` records the order of its keywords.
OrderRecordingSort: type[list[typing.Any]] = type(
    'OrderRecordingSort', (list,), {'sort': sort_recording_order}
)


def test_unique_list_sort_passes_keywords_in_their_order() -> None:
    """Hand a list base the keywords of ``sort`` in the order given."""
    # `key` and `reverse` were bound to parameters and handed on as
    # `key` first, so the base saw another order than the caller gave
    # (CONT-R14-05, R13-G).
    kind: type[containers.UniqueList[int]] = type(
        'OrderRecordingList', (containers.UniqueList, OrderRecordingSort), {}
    )
    values: containers.UniqueList[int] = kind(2, -3, 1)
    SORT_ORDERS.clear()
    values.sort(reverse=True, key=abs)
    values.sort(key=abs, reverse=False)

    assert SORT_ORDERS == [('reverse', 'key'), ('key', 'reverse')]
    assert list(values) == [1, 2, -3]
    assert_membership_follows(values)


def test_unique_list_sort_shows_the_defaults_of_a_list() -> None:
    """Show the defaults of ``list.sort`` in the signature."""
    parameters: collections.abc.Mapping[str, inspect.Parameter] = (
        inspect.signature(containers.UniqueList[int]().sort).parameters
    )
    shown: dict[str, str] = {
        name: repr(parameter.default)
        for name, parameter in parameters.items()
        if parameter.default is not inspect.Parameter.empty
    }

    assert shown == {'key': 'None', 'reverse': 'False'}


class EqualToTwo:
    """A value of its own hash that equals 2."""

    def __eq__(self, other: object) -> bool:
        """Equal 2 and nothing else."""
        return type(other) is int and other == 2

    __hash__ = object.__hash__


@pytest.mark.parametrize('kind', ['unhashable', 'other hash'])
def test_unique_list_remove_finds_a_value_the_membership_misses(
    kind: str,
) -> None:
    """Search the items as ``list.remove`` when the membership misses."""
    # `remove` asks the membership first and lets `list.index` search a
    # value it holds (host perf ruling, round 11). A value that cannot be
    # hashed, or that equals an item of another hash, is still found by
    # the search of `list.remove`, with the item on the left.
    values: containers.UniqueList[typing.Any] = containers.UniqueList(1, 2, 3)
    if kind == 'unhashable':
        armed: ArmedKey = ArmedKey(2)
        armed.armed = True
        values = containers.UniqueList(1, ArmedKey(2), 3)
        values.remove(armed)
    else:
        values.remove(EqualToTwo())

    assert list(values) == [1, 3]
    assert_membership_follows(values)


#: The keys that ``RecordingContains`` was asked for.
CONTAINS_CALLS: list[object] = []


def contains_recording(
    self: dict[typing.Any, typing.Any], key: object
) -> bool:
    """Record the key and look it up in the dict itself."""
    CONTAINS_CALLS.append(key)
    base: type[dict[typing.Any, typing.Any]] = dict
    return base.__contains__(self, key)


#: A dict base that records the keys of ``in``.
RecordingContains: type[dict[typing.Any, typing.Any]] = type(
    'RecordingContains', (dict,), {'__contains__': contains_recording}
)


def test_lazy_casted_dict_in_reaches_a_dict_base_with_the_cast_key() -> None:
    """Ask a dict base after the class with the cast key."""
    # 4.2.2 handed `in` the key as it was given, `'1'` here, and answered
    # False. 5.0 casts the key, as the setter of 4.2.2 already did for
    # that base, so the base sees keys the same way everywhere (host
    # ruling on R13-G).
    # A `LazyCastedDict` itself looks the key up in `dict` directly, and
    # an `int` key with an `int` cast is not cast again (host perf
    # ruling, round 11). A subclass still reaches its dict base.
    recording: type[containers.LazyCastedDict[typing.Any, int]] = type(
        'RecordingLazy', (containers.LazyCastedDict, RecordingContains), {}
    )
    values: containers.LazyCastedDict[typing.Any, int] = recording(int, int)
    values['1'] = 2
    CONTAINS_CALLS.clear()
    found: list[bool] = ['1' in values, 5 in values, True in values]
    calls: list[object] = CONTAINS_CALLS

    assert found == [True, False, True]
    assert calls == [1, 5, 1]
    assert [type(call) for call in calls] == [int, int, int]


def test_lazy_casted_dict_in_casts_a_key_of_another_type() -> None:
    """Cast a key that is not of the exact type of the cast."""
    values: containers.LazyCastedDict[typing.Any, int] = (
        containers.LazyCastedDict(int, int)
    )
    values['7'] = 1

    assert 7 in values
    assert '7' in values
    assert True not in values
    assert 'x' not in values
    texts: containers.LazyCastedDict[typing.Any, int] = (
        containers.LazyCastedDict(str, int)
    )
    texts[5] = 1

    assert '5' in texts
    assert 5 in texts


class FirstComparisonRaises:
    """Items of one hash whose armed comparisons with a target raise."""

    armed: typing.ClassVar[bool] = False
    error: typing.ClassVar[ValueError] = ValueError('first comparison')
    target: typing.ClassVar[object] = None

    def __hash__(self) -> int:
        """Share one hash."""
        return 7

    def __eq__(self, other: object) -> bool:
        """Raise when armed and compared with the target."""
        if other is self:
            return True
        cls: type[FirstComparisonRaises] = FirstComparisonRaises
        if cls.armed and other is cls.target:
            raise cls.error
        return False


def test_unique_list_remove_raises_the_error_of_the_membership_check() -> None:
    """Raise the comparison error of the membership check, list untouched."""
    # The check of the membership swallowed the error of the first
    # comparison, and the search after it found the value and removed it.
    # `list.remove` of 4.2.2 raised that error with both items stored
    # (CONT-R12-04). The comparison raises every time it runs, so that
    # the search in list order after the membership check meets it as
    # well (CONT-R14-04): one that raised only once could not tell that
    # search from one that skips it.
    first: FirstComparisonRaises = FirstComparisonRaises()
    second: FirstComparisonRaises = FirstComparisonRaises()
    values: containers.UniqueList[FirstComparisonRaises] = (
        containers.UniqueList(first, second)
    )
    FirstComparisonRaises.target = second
    FirstComparisonRaises.armed = True
    try:
        with pytest.raises(ValueError) as raised:
            values.remove(second)
    finally:
        FirstComparisonRaises.armed = False

    assert raised.value is FirstComparisonRaises.error
    assert [id(item) for item in LIST_BASE.__iter__(values)] == [
        id(first),
        id(second),
    ]
    assert member_ids(values) == sorted((id(first), id(second)))


class OnceRaising:
    """Items of one hash whose comparison with a target raises once."""

    armed: typing.ClassVar[bool] = False
    target: typing.ClassVar[object] = None
    error: typing.ClassVar[ValueError] = ValueError('only once')
    calls: typing.ClassVar[list[tuple[int, int]]] = []

    def __hash__(self) -> int:
        """Share one hash."""
        return 1

    def __eq__(self, other: object) -> bool:
        """Record the pair, raise the first time for the target."""
        cls: type[OnceRaising] = OnceRaising
        cls.calls.append((id(self), id(other)))
        if cls.armed and other is cls.target:
            cls.armed = False
            raise cls.error

        return self is other


def test_unique_list_remove_runs_each_comparison_once() -> None:
    """Raise the error of a comparison that raises only the first time."""
    # The membership was asked first, which compared `first` with
    # `second` and raised, and the search in list order after it compared
    # the pair again, which answered False, so `second` was removed. 4.2.2
    # raised with both items stored (CONT-R14-04, residual). The stored
    # items are searched once, in order, without the membership.
    first: OnceRaising = OnceRaising()
    second: OnceRaising = OnceRaising()
    values: containers.UniqueList[OnceRaising] = containers.UniqueList(
        first, second
    )
    OnceRaising.calls.clear()
    OnceRaising.target = second
    OnceRaising.armed = True
    try:
        with pytest.raises(ValueError) as raised:
            values.remove(second)
    finally:
        OnceRaising.armed = False

    assert raised.value is OnceRaising.error
    assert OnceRaising.calls == [(id(first), id(second))]
    assert [id(item) for item in LIST_BASE.__iter__(values)] == [
        id(first),
        id(second),
    ]
    assert member_ids(values) == sorted((id(first), id(second)))


def test_unique_list_remove_compares_as_list_remove() -> None:
    """Run the comparisons of ``list.remove`` for a miss, and no more."""
    # The membership compared the value with every item of its hash, and
    # the search in list order compared them all again. A removal compares
    # in the membership after the write as well, as `_release` of 4.2.2
    # did, so only a miss shows the search alone.
    first: OnceRaising = OnceRaising()
    second: OnceRaising = OnceRaising()
    missing: OnceRaising = OnceRaising()
    plain: list[OnceRaising] = [first, second]
    values: containers.UniqueList[OnceRaising] = containers.UniqueList(
        first, second
    )
    OnceRaising.calls.clear()
    with pytest.raises(ValueError):
        plain.remove(missing)
    expected: list[tuple[int, int]] = list(OnceRaising.calls)
    OnceRaising.calls.clear()
    with pytest.raises(ValueError):
        values.remove(missing)

    assert OnceRaising.calls == expected
    assert expected == [(id(first), id(missing)), (id(second), id(missing))]
    assert list(LIST_BASE.__iter__(values)) == plain


class ComparisonValueError(ValueError):
    """A ValueError of a comparison, of a subclass."""


def raise_the_miss(self: object, other: object) -> bool:
    """Raise the error that ``operator.indexOf`` gives a miss."""
    raise ValueError('sequence.index(x): x not in sequence')


def raise_a_subclass(self: object, other: object) -> bool:
    """Raise a ``ValueError`` of a subclass."""
    raise ComparisonValueError('sequence.index(x): x not in sequence')


@pytest.mark.parametrize('compare', [raise_the_miss, raise_a_subclass])
def test_unique_list_remove_passes_on_a_value_error_of_a_comparison(
    compare: collections.abc.Callable[[object, object], bool],
) -> None:
    """Raise a ``ValueError`` of a comparison as it is, not as a miss."""
    kind: type = type(
        'Comparing', (), {'__eq__': compare, '__hash__': object.__hash__}
    )
    item: object = kind()
    values: containers.UniqueList[object] = containers.UniqueList(item)
    with pytest.raises(ValueError) as raised:
        values.remove(object())

    assert raised.value.__traceback__ is not None
    assert type(raised.value) is not ValueError or (
        raised.value.__traceback__.tb_next is not None
    )
    assert list(LIST_BASE.__iter__(values)) == [item]


def test_unique_list_remove_raises_the_miss_of_a_list() -> None:
    """Raise the error that ``list.remove`` gives a miss, with no context."""
    # The message of CPython, which names no value. PyPy writes the value
    # with its `repr` there, which `remove` never calls
    # (CONT-R20-REMOVE-MISS).
    values: containers.UniqueList[int] = containers.UniqueList(1, 2)
    with pytest.raises(ValueError) as raised:
        values.remove(3)

    assert raised.value.args == ('list.remove(x): x not in list',)
    assert raised.value.__context__ is None
    assert list(values) == [1, 2]


class NativeComplaint:
    """An item whose comparison raises the ``ValueError`` of a miss in C."""

    # `operator.indexOf` of an empty tuple raises the `ValueError` that it
    # gives a miss, from C, so no frame of Python is added to it. A static
    # method, so the comparison calls it with the other value alone.
    __eq__: typing.Any = staticmethod(functools.partial(operator.indexOf, ()))
    __hash__: typing.Any = object.__hash__


def test_unique_list_remove_passes_on_a_native_comparison_error() -> None:
    """Raise a ``ValueError`` of a comparison in C as it is, not a miss."""
    # The miss was told from the error of a comparison by its type, its
    # traceback and its message, which this comparison matches, so it was
    # taken for a miss (CONT-R20-REMOVE-MISS). The iterator of the search
    # tells them apart now: the comparison leaves it on its item.
    item: NativeComplaint = NativeComplaint()
    values: containers.UniqueList[object] = containers.UniqueList(item)
    with pytest.raises(ValueError) as expected:
        operator.indexOf((), 5)
    with pytest.raises(ValueError) as raised:
        values.remove(5)

    assert raised.value.args == expected.value.args
    assert list(LIST_BASE.__iter__(values)) == [item]


class RecordingRepr:
    """A value whose ``__repr__`` records that it ran and raises."""

    def __init__(self, calls: list[str]) -> None:
        """Keep the list that records the calls."""
        self.calls: list[str] = calls

    def __repr__(self) -> str:
        """Record the call and raise."""
        self.calls.append('__repr__')
        raise RuntimeError('repr')


def test_unique_list_remove_of_a_missing_value_runs_no_repr() -> None:
    """Raise the miss without writing the value, also on PyPy."""
    # The miss was raised by `list.remove` of an empty list, which on PyPy
    # writes the value with its `repr`, so a `__repr__` that raises
    # replaced the `ValueError` (CONT-R20-REMOVE-MISS).
    calls: list[str] = []
    values: containers.UniqueList[object] = containers.UniqueList(1, 2)
    with pytest.raises(ValueError, match='x not in list'):
        values.remove(RecordingRepr(calls))

    assert calls == []


#: The calls of a method of ``HookedExponent``.
EXPONENT_CALLS: list[str] = []


class HookedExponent(int):
    """An exponent whose arithmetic records a call and raises."""

    def __add__(self, other: object) -> int:
        """Record the call and raise."""
        EXPONENT_CALLS.append('__add__')
        raise RuntimeError('hooked exponent')

    __radd__ = __add__


def test_label_shows_a_python_decimal_with_a_hooked_field_by_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Write a Decimal by its type when a stored field could run code."""
    # The Python `Decimal` keeps the exponent of a tuple as given, and its
    # `__str__` adds to it, so an `int` subclass ran its `__add__` in an
    # error message (CONT-R12-01). Every field is checked first.
    monkeypatch.setitem(sys.modules, 'decimal', pydecimal)
    hooked: object = pydecimal.Decimal((0, (1,), HookedExponent(0)))
    EXPONENT_CALLS.clear()
    shown: list[str] = [label(hooked), text(hooked)]

    assert EXPONENT_CALLS == []
    assert shown == ['<Decimal object>'] * 2
    plain: object = pydecimal.Decimal((0, (1,), 0))

    assert [label(plain), text(plain)] == ["Decimal('1')", '1']


#: The calls of ``ArmedPrecision.__lt__`` once it is armed.
PRECISION_CALLS: list[str] = []


class ArmedPrecision(int):
    """A precision whose ``<`` records a call once it is armed."""

    armed: typing.ClassVar[bool] = False

    def __lt__(self, other: object) -> bool:
        """Record the call when armed, and compare as an int."""
        if ArmedPrecision.armed:
            PRECISION_CALLS.append('__lt__')
        return int(self) < typing.cast(int, other)


def test_label_writes_a_python_decimal_without_a_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Write a Decimal written in Python without its default context."""
    # A fresh context for the letter case took the precision of the
    # default context, which a program can replace, and compared it, so
    # an int subclass ran its `__lt__` in an error message (CONT-R13-03,
    # R13-A).
    monkeypatch.setitem(sys.modules, 'decimal', pydecimal)
    monkeypatch.setattr(pydecimal.DefaultContext, 'prec', ArmedPrecision(28))
    # A mapping in the place of the key cast, which the constructor refuses.
    misplaced: typing.Any = {'value': pydecimal.Decimal('1E+5')}
    PRECISION_CALLS.clear()
    ArmedPrecision.armed = True
    try:
        shown: list[str] = [
            label(pydecimal.Decimal('1E+5')),
            text(pydecimal.Decimal('-1.50')),
        ]
        with pytest.raises(TypeError) as raised:
            containers.CastedDict(misplaced)
    finally:
        ArmedPrecision.armed = False

    assert PRECISION_CALLS == []
    assert shown == ["Decimal('1E+5')", '-1.50']
    assert "Decimal('1E+5')" in str(raised.value)


@pytest.mark.parametrize(
    'value',
    [
        '0',
        '-0.0',
        '1.50',
        '1E+5',
        '1.2E+3',
        '0.000001',
        '1E-7',
        '123E-10',
        '0E+3',
        'NaN',
        '-sNaN12',
        '-Infinity',
    ],
)
def test_label_writes_a_python_decimal_as_its_str(
    value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Write a Decimal written in Python from its fields as ``str`` does."""
    monkeypatch.setitem(sys.modules, 'decimal', pydecimal)
    number: object = pydecimal.Decimal(value)
    written: str = str(number)

    assert [label(number), text(number)] == [f"Decimal('{written}')", written]


@pytest.mark.parametrize('sign', [1, -1], ids=['positive', 'negative'])
def test_label_shows_a_python_decimal_with_a_huge_exponent_by_type(
    sign: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Write no exponent of more than six digits (CONT-R13-04, R13-A)."""
    # The Python `Decimal` keeps any int exponent of a tuple, and its
    # `__str__` wrote all of its digits once the digit limit was off.
    monkeypatch.setitem(sys.modules, 'decimal', pydecimal)
    huge: object = pydecimal.Decimal((0, (1,), sign * 10**50000))
    edge: object = pydecimal.Decimal((0, (1,), sign * 999_999))
    shown: list[str] = []
    with int_digits.int_digit_limit(0):
        peak: int = peak_allocation(
            lambda: shown.extend((label(huge), text(huge)))
        )

    assert peak < 100_000
    assert shown == ['<Decimal object>'] * 2
    assert text(edge) == str(edge)


def append_restoring(self: typing.Any, value: object) -> None:
    """Append, but call ``__setstate__`` for 4."""
    if value == 4:
        self.__setstate__({})
    else:
        LIST_BASE.append(self, value)


def setstate_appending_one(self: list[typing.Any], state: object) -> None:
    """Store a second 1, whatever the state."""
    LIST_BASE.append(self, 1)


def equal_to_nothing(self: object, other: object) -> bool:
    """Compare unequal to anything."""
    return False


def test_casted_dict_ne_follows_an_overridden_eq() -> None:
    """Let the inherited ``!=`` follow the ``==`` of a subclass."""
    # The changelog claimed unchanged results for every `CastedDict`. 4.2.2
    # compared the stored pairs with `dict.__ne__` here (CONT-R13-07).
    kind: type[containers.CastedDict[int, int]] = type(
        'NeverEqualDict',
        (containers.CastedDict,),
        {'__eq__': equal_to_nothing},
    )
    values: containers.CastedDict[int, int] = kind(int, int)
    values[1] = 2

    stored: type[dict[int, int]] = dict
    assert values != {1: 2}
    assert not stored.__ne__(values, {1: 2})


def test_unique_list_reentrant_base_write_keeps_the_duplicate_check() -> None:
    """Refuse a duplicate that a nested ``__setstate__`` of a base stores."""
    # A write of a base that runs another compound write, `__setstate__`
    # or `__init__` of the same list keeps the check for duplicates
    # (CONT-R13-01). It kept the 3 as well, where the whole write is put
    # back now (R13-F). 4.2.2 did not notice the duplicate.
    base: type[list[typing.Any]] = type(
        'RestoringBase',
        (list,),
        {'append': append_restoring, '__setstate__': setstate_appending_one},
    )
    kind: type[containers.UniqueList[int]] = type(
        'RestoringList', (containers.UniqueList, base), {}
    )
    values: containers.UniqueList[int] = kind(1, 2)
    with pytest.raises(ValueError, match='Duplicate value: 1'):
        values.extend([3, 4])

    stored: list[int] = list(LIST_BASE.__iter__(values))
    assert stored == [1, 2]
    assert_membership_follows(values)


def store_twice(self: list[typing.Any], value: object) -> None:
    """Store a value twice, which no membership can follow."""
    LIST_BASE.append(self, value)
    LIST_BASE.append(self, value)


def nested_write(inner: str) -> collections.abc.Callable[..., None]:
    """Return a list ``append`` that runs a nested write for 4.

    For 4 it stores 4 and then runs the nested write, which fails because
    the base stores 7 twice, or with ``__setstate__`` because the base
    stores a second 1. A 5 is refused without a write, and every other
    value is stored once.
    """

    def append(self: typing.Any, value: object) -> None:
        if value == 7:
            store_twice(self, value)
        elif value == 5:
            raise RuntimeError('refused')
        elif value == 4:
            LIST_BASE.append(self, 4)
            if inner == 'setstate':
                self.__setstate__({})
            elif inner == 'init':
                self.__init__(7)
            else:
                self.extend([7])
        else:
            LIST_BASE.append(self, value)

    return append


def nested_writing_list(inner: str) -> type[containers.UniqueList[int]]:
    """Create a UniqueList whose list base runs a nested write for 4."""
    base: type[list[typing.Any]] = type(
        f'Nested{inner.title()}Base',
        (list,),
        {
            'append': nested_write(inner),
            '__setstate__': setstate_appending_one,
        },
    )
    return type(
        f'Nested{inner.title()}List', (containers.UniqueList, base), {}
    )


@pytest.mark.parametrize('inner', ['setstate', 'init', 'extend'])
@pytest.mark.parametrize('outer', ['extend', 'append'])
def test_unique_list_reentrant_base_write_is_put_back_whole(
    outer: str, inner: str
) -> None:
    """Put the whole write back when a nested write of the base fails."""
    # A write of a list base that runs `__setstate__`, `__init__` or
    # another compound write of the same list from inside it kept the
    # check for duplicates but not the putting back of the whole write:
    # the 3 and the 4 that the base stored before the nested write stayed
    # (R13-F). The nested write puts itself back and makes the write
    # around it do the same.
    kind: type[containers.UniqueList[int]] = nested_writing_list(inner)
    values: containers.UniqueList[int] = kind(1, 2)
    members: set[int] = vars(values)['_set']
    with pytest.raises(ValueError, match='Duplicate value'):
        if outer == 'extend':
            values.extend([3, 4])
        else:
            values.append(4)

    assert list(LIST_BASE.__iter__(values)) == [1, 2]
    assert vars(values)['_set'] is members
    assert_membership_follows(values)


def test_unique_list_reentrant_failure_that_the_base_catches() -> None:
    """Keep the steps of a write when the base caught a nested failure."""
    # The nested write is put back and its error caught by the base, which
    # stores the 4 and returns. A later step that the base refuses without
    # a write keeps the steps before it, as for any write whose membership
    # follows the list.

    def append(self: typing.Any, value: object) -> None:
        if value == 4:
            with contextlib.suppress(ValueError):
                self.extend([7])
        elif value == 7:
            store_twice(self, value)
            return
        elif value == 5:
            raise RuntimeError('refused')

        LIST_BASE.append(self, value)

    base: type[list[typing.Any]] = type(
        'CatchingBase', (list,), {'append': append}
    )
    kind: type[containers.UniqueList[int]] = type(
        'CatchingList', (containers.UniqueList, base), {}
    )
    values: containers.UniqueList[int] = kind(1, 2)
    with pytest.raises(RuntimeError, match='refused'):
        values.extend([3, 4, 5])

    assert list(LIST_BASE.__iter__(values)) == [1, 2, 3, 4]
    assert_membership_follows(values)


def restoring_list() -> type[containers.UniqueList[int]]:
    """Create a UniqueList whose base restores by writing 3 and then 7."""

    def append(self: typing.Any, value: object) -> None:
        if value == 7:
            store_twice(self, value)
        else:
            LIST_BASE.append(self, value)

    def setstate(self: typing.Any, state: object) -> None:
        self.append(3)
        self.extend([7])

    base: type[list[typing.Any]] = type(
        'RestoringBase', (list,), {'append': append, '__setstate__': setstate}
    )
    return type('RestoringList', (containers.UniqueList, base), {})


def test_unique_list_restore_is_put_back_whole() -> None:
    """Put a restore back whole when a write that it runs is put back."""
    # The `__setstate__` of the base appends 3 and then extends with 7,
    # which the base stores twice. The extend put itself back, to the list
    # with the 3, and the restore built the membership for that list and
    # kept it (CONT-R20-RESTORE-ROLLBACK). The restore is one write as
    # well now, so the list of before it comes back.
    values: containers.UniqueList[int] = restoring_list()(1, 2)
    members: set[int] = vars(values)['_set']
    with pytest.raises(ValueError, match='Duplicate value'):
        values.__setstate__({})

    assert list(LIST_BASE.__iter__(values)) == [1, 2]
    assert vars(values)['_set'] is members
    assert_membership_follows(values)


def test_unique_list_caught_failure_leaves_a_later_error_alone() -> None:
    """Keep a write whose later error is not the one that was put back."""
    # The base stores 4, runs an extend that is put back and catches its
    # error, and then raises an error of its own. That error was taken
    # for the one of the extend, so the whole append was put back
    # (CONT-R20-RESTORE-ROLLBACK). Only the error of the write that was
    # put back puts the write around it back now, so the 4, which the
    # membership follows, stays, as for any write that raises.

    def append(self: typing.Any, value: object) -> None:
        if value == 7:
            store_twice(self, value)
            return

        LIST_BASE.append(self, value)
        if value == 4:
            with contextlib.suppress(ValueError):
                self.extend([7])
            raise RuntimeError('later')

    base: type[list[typing.Any]] = type(
        'LaterErrorBase', (list,), {'append': append}
    )
    kind: type[containers.UniqueList[int]] = type(
        'LaterErrorList', (containers.UniqueList, base), {}
    )
    values: containers.UniqueList[int] = kind(1, 2)
    with pytest.raises(RuntimeError, match='later'):
        values.append(4)

    assert list(LIST_BASE.__iter__(values)) == [1, 2, 4]
    assert_membership_follows(values)


def test_unique_list_second_caught_failure_keeps_the_first_put_back() -> None:
    """Put a write back for the first caught error when it is raised."""
    # The base stores 4, catches the errors of two extends that are put
    # back, and then raises the first of them. Only the error of the last
    # write that was put back was kept, so the first one was taken for an
    # error of the base and the 4 stayed (CONT-R21-ROLLBACK-OVERWRITE).
    # Every error of a write that was put back is kept now, so the append
    # is put back whole.

    def append(self: typing.Any, value: object) -> None:
        if value == 7:
            store_twice(self, value)
            return

        LIST_BASE.append(self, value)
        if value == 4:
            first: pytest.ExceptionInfo[ValueError]
            with pytest.raises(ValueError) as first:
                self.extend([7])
            with pytest.raises(ValueError):
                self.extend([7])
            raise first.value

    base: type[list[typing.Any]] = type(
        'FirstErrorBase', (list,), {'append': append}
    )
    kind: type[containers.UniqueList[int]] = type(
        'FirstErrorList', (containers.UniqueList, base), {}
    )
    values: containers.UniqueList[int] = kind(1, 2)
    with pytest.raises(ValueError, match='Duplicate value'):
        values.append(4)

    assert list(LIST_BASE.__iter__(values)) == [1, 2]
    assert_membership_follows(values)


class Twice:
    """A value that the base of a test stores twice, and that can be let go."""


def test_unique_list_kept_error_holds_no_caught_failure() -> None:
    """Let a caught failure go while a later error of the base is kept."""
    # The scope of a write kept the errors of the writes that were put back
    # in a local of its frame, which the traceback of any error raised
    # through it holds. A program that kept the later error of the base
    # kept the caught failure, its traceback and the values in its frames
    # alive (CONT-R22-ROLLBACK-RETENTION). The scope is emptied on every
    # exit now.
    references: list[weakref.ref[Twice]] = []

    def append(self: typing.Any, value: object) -> None:
        if type(value) is Twice:
            store_twice(self, value)
            return

        LIST_BASE.append(self, value)
        if value == 4:
            twice: Twice = Twice()
            references.append(weakref.ref(twice))
            with contextlib.suppress(ValueError):
                self.extend([twice])
            del twice
            raise RuntimeError('later')

    base: type[list[typing.Any]] = type(
        'KeptErrorBase', (list,), {'append': append}
    )
    kind: type[containers.UniqueList[typing.Any]] = type(
        'KeptErrorList', (containers.UniqueList, base), {}
    )
    values: containers.UniqueList[typing.Any] = kind(1, 2)
    with pytest.raises(RuntimeError, match='later') as kept:
        values.append(4)
    gc.collect()

    assert kept.value.__traceback__ is not None
    assert references[0]() is None
    assert list(LIST_BASE.__iter__(values)) == [1, 2, 4]


class ReducingListBase(list[typing.Any]):
    """A list base that describes itself with a two-part reduction."""

    def __new__(cls, *args: typing.Any, **kwargs: typing.Any) -> typing.Any:
        """Allocate through the next class."""
        return super().__new__(cls)

    def __reduce_ex__(self, protocol: typing.SupportsIndex) -> typing.Any:
        """Describe the list by its class and its items."""
        return type(self), tuple(LIST_BASE.__iter__(self))


class ReducingUniqueList(containers.UniqueList[typing.Any], ReducingListBase):
    """A UniqueList with a reducing list base after it."""


class OldReducingListBase(list[typing.Any]):
    """A list base with a ``__reduce__``, reached through ``object``."""

    def __reduce__(self) -> typing.Any:
        """Describe the list by its class and its items."""
        return type(self), tuple(LIST_BASE.__iter__(self))


class OldReducingUniqueList(
    containers.UniqueList[typing.Any], OldReducingListBase
):
    """A UniqueList with a list base that defines ``__reduce__``."""


class ReducingDictBase(dict[typing.Any, typing.Any]):
    """A dict base that describes itself with a two-part reduction."""

    def __reduce_ex__(self, protocol: typing.SupportsIndex) -> typing.Any:
        """Describe the dict by its class, no casts and its items."""
        return type(self), (None, None, dict(self))


class ReducingCastedDict(
    containers.CastedDict[typing.Any, typing.Any], ReducingDictBase
):
    """A CastedDict with a reducing dict base after it."""


@pytest.mark.parametrize(
    ('make', 'expected'),
    [
        (lambda: ReducingUniqueList(1, 2), [1, 2]),
        (lambda: OldReducingUniqueList(1, 2), [1, 2]),
        (lambda: ReducingCastedDict(int, int, {'1': '2'}), {1: 2}),
    ],
    ids=['list-reduce-ex', 'list-reduce', 'dict-reduce-ex'],
)
@pytest.mark.parametrize('how', ['copy', 'pickle'])
def test_reduction_of_a_base_after_the_class_is_kept(
    make: collections.abc.Callable[[], object], expected: object, how: str
) -> None:
    """Return the reduction of a base after the package class as it is."""
    # The guard looked at the reducer of the class itself, so a base after
    # `UniqueList` with a two-part reduction got the rewrite, which read a
    # state that was not there and raised `IndexError`. 4.2.2 used the
    # reduction of the base for a list (CONT-R14-02, R13-G).
    original: object = make()
    restored: object = (
        copy.copy(original)
        if how == 'copy'
        else pickle.loads(pickle.dumps(original, protocol=4))
    )

    assert type(restored) is type(original)
    assert restored == expected


class Slot(enum.IntEnum):
    """A named position, which a list base receives as it is."""

    SECOND = 1


def recording_write(name: str) -> typing.Any:
    """Return a list method that records its arguments, then runs."""
    write: typing.Any = vars(list)[name]

    def method(self: list[typing.Any], *args: typing.Any) -> typing.Any:
        calls: list[tuple[str, tuple[typing.Any, ...]]] = vars(
            self
        ).setdefault('calls', [])
        calls.append((name, args))
        return write(self, *args)

    return method


#: A list base that records the arguments of its writes by position.
IndexRecordingList: type[list[typing.Any]] = type(
    'IndexRecordingList',
    (list,),
    {
        name: recording_write(name)
        for name in ('insert', '__setitem__', '__delitem__', 'remove', 'pop')
    },
)


def test_unique_list_hands_a_base_the_arguments_as_given() -> None:
    """Hand a list base the index object and ``remove`` as in 4.2.2."""
    # The index was read and handed on as an int, and `remove` reached
    # the base as a deletion by position (CONT-R6-02, R13-F). Under R13-G
    # a base gets the call of 4.2.2: the index as given, and `remove`
    # with the value. A duplicate is still refused before the base.
    kind: type[containers.UniqueList[int]] = type(
        'IndexRecordingUniqueList',
        (containers.UniqueList, IndexRecordingList),
        {},
    )
    values: containers.UniqueList[int] = kind(1, 2, 3, on_duplicate='raise')
    values.insert(Slot.SECOND, 9)
    values[Slot.SECOND] = 8
    with pytest.raises(ValueError, match='Duplicate value: 3'):
        values[Slot.SECOND] = 3
    values.on_duplicate = 'ignore'
    values[Slot.SECOND] = 3
    values.on_duplicate = 'raise'
    del values[Slot.SECOND]
    values.remove(2)
    popped: object = values.pop(Slot.SECOND)
    values[Slot.SECOND :] = [5, 6]
    del values[Slot.SECOND :]

    calls: list[tuple[str, tuple[typing.Any, ...]]] = vars(values)['calls']
    part: slice = slice(Slot.SECOND, None)
    assert calls == [
        ('insert', (Slot.SECOND, 9)),
        ('__setitem__', (Slot.SECOND, 8)),
        ('__delitem__', (Slot.SECOND,)),
        ('remove', (2,)),
        ('pop', (Slot.SECOND,)),
        ('__setitem__', (part, [5, 6])),
        ('__delitem__', (part,)),
    ]
    given: list[object] = [
        args[0].start if type(args[0]) is slice else args[0]
        for name, args in calls
        if name != 'remove'
    ]
    assert [type(index) for index in given] == [Slot] * 6
    assert popped == 3
    assert list(values) == [1]
    assert sorted(vars(values)['_set']) == [1]


#: A list base that records its deletions by position, and has no
#: ``remove`` of its own.
DeletionRecordingList: type[list[typing.Any]] = type(
    'DeletionRecordingList',
    (list,),
    {'__delitem__': recording_write('__delitem__')},
)


def test_unique_list_remove_leaves_out_the_deletion_of_a_base() -> None:
    """Remove with ``list.remove`` when a base only deletes by position."""
    # 4.2.2 called `list.remove`, which does not reach a `__delitem__`,
    # and so does this class again under R13-G (CONT-R6-02 handed it the
    # position).
    kind: type[containers.UniqueList[int]] = type(
        'DeletionRecordingUniqueList',
        (containers.UniqueList, DeletionRecordingList),
        {},
    )
    values: containers.UniqueList[int] = kind(1, 2, 3)
    values.remove(2)

    assert 'calls' not in vars(values)
    assert list(values) == [1, 3]
    assert sorted(vars(values)['_set']) == [1, 3]


class NonNegativeDict(dict[typing.Any, typing.Any]):
    """A dict base whose ``__setitem__`` refuses a negative value."""

    def __setitem__(self, key: typing.Any, value: typing.Any) -> None:
        """Refuse a negative value, store any other."""
        if value is not None and value < 0:
            raise ValueError(f'negative value {value!r}')
        store: typing.Any = vars(dict)['__setitem__']
        store(self, key, value)


class CheckedCastedDict(
    containers.CastedDict[typing.Any, typing.Any], NonNegativeDict
):
    """A CastedDict whose storage refuses a negative value."""


def test_casted_dict_setdefault_stores_through_a_base() -> None:
    """Store the default of ``setdefault`` with the setter of a base."""
    # `dict.setdefault` stored -2 without the validator, where 4.2.2
    # called the `__setitem__` of the base (CONT-R14-01, R13-G).
    checked: CheckedCastedDict = CheckedCastedDict(int, int)
    with pytest.raises(ValueError, match='negative value -2'):
        checked.setdefault('1', '-2')
    assert dict(checked) == {}

    stored: object = checked.setdefault('1', '2')
    again: object = checked.setdefault('1', '3')
    empty: object = checked.setdefault('4')

    assert stored == 2
    assert again == 2
    assert empty is None
    assert dict(checked) == {1: 2, 4: None}


def test_casted_dict_setdefault_keeps_what_a_cast_stored_in_a_base() -> None:
    """Keep what a value cast stored under the key, through a base."""
    checked: CheckedCastedDict

    def storing_cast(value: typing.Any) -> int:
        # Stored past the casts, as a cast that fills a cache would.
        store: typing.Any = vars(dict)['__setitem__']
        store(checked, 1, 7)
        return int(value)

    checked = CheckedCastedDict(int, storing_cast)
    result: object = checked.setdefault('1', '2')

    assert result == 7
    assert dict(checked) == {1: 7}


def answering(name: str) -> typing.Any:
    """Return a dict method that records its call and answers its name."""

    def method(self: dict[typing.Any, typing.Any], *args: object) -> str:
        calls: list[tuple[str, tuple[object, ...]]] = vars(self).setdefault(
            'calls', []
        )
        calls.append((name, args))
        return name

    return method


#: A dict base whose copy, merges and comparisons answer their own name.
AnsweringDict: type[dict[typing.Any, typing.Any]] = type(
    'AnsweringDict',
    (dict,),
    {
        name: answering(name)
        for name in ('copy', '__or__', '__ror__', '__eq__', '__ne__')
    },
)

#: A dict base with an ``__eq__`` of its own and no ``__ne__``.
EqualOnlyDict: type[dict[typing.Any, typing.Any]] = type(
    'EqualOnlyDict', (dict,), {'__eq__': answering('__eq__')}
)


@pytest.mark.parametrize(
    'package',
    [containers.CastedDict, containers.LazyCastedDict],
    ids=['casted', 'lazy'],
)
def test_casted_dict_hands_a_base_copy_merge_and_comparison(
    package: type[containers.CastedDictBase[typing.Any, typing.Any]],
) -> None:
    """Hand ``copy``, ``|`` and the comparisons to a base, as in 4.2.2."""
    # The class made its own copy, merge and comparison, so a base with
    # its own was not asked, where 4.2.2 had none of these and called
    # the base (R13-G).
    kind: type[typing.Any] = type('Answering', (package, AnsweringDict), {})
    values: typing.Any = kind(int, int, {'1': '2'})
    other: dict[str, str] = {'3': '4'}
    answers: list[object] = [
        values.copy(),
        values | other,
        other | values,
        values == other,
        values != other,
    ]

    assert answers == ['copy', '__or__', '__ror__', '__eq__', '__ne__']
    assert vars(values)['calls'] == [
        ('copy', ()),
        ('__or__', (other,)),
        ('__ror__', (other,)),
        ('__eq__', (other,)),
        ('__ne__', (other,)),
    ]


@pytest.mark.parametrize(
    'package',
    [containers.CastedDict, containers.LazyCastedDict],
    ids=['casted', 'lazy'],
)
def test_casted_dict_ne_leaves_out_the_eq_of_a_base(
    package: type[containers.CastedDictBase[typing.Any, typing.Any]],
) -> None:
    """Answer ``!=`` without the ``__eq__`` of a base, as 4.2.2 did."""
    kind: type[typing.Any] = type('EqualOnly', (package, EqualOnlyDict), {})
    values: typing.Any = kind(int, int, {'1': '2'})
    different: bool = values != {1: 3}
    same: bool = values != {1: 2}

    assert different is True
    assert same is False
    assert 'calls' not in vars(values)


class SetdefaultRefusingDict(dict[typing.Any, typing.Any]):
    """A dict base whose ``setdefault`` must not be called."""

    def setdefault(self, key: typing.Any, default: typing.Any = None) -> None:
        """Fail: 4.2.2 stored through ``__setitem__`` instead."""
        raise AssertionError('setdefault of the base was called')


class SetdefaultRefusingCastedDict(
    containers.CastedDict[typing.Any, typing.Any], SetdefaultRefusingDict
):
    """A CastedDict with a dict base that defines ``setdefault``."""


def test_casted_dict_setdefault_leaves_out_the_setdefault_of_a_base() -> None:
    """Store through the storage methods, not a ``setdefault`` of a base."""
    values: SetdefaultRefusingCastedDict = SetdefaultRefusingCastedDict(
        int, int
    )
    stored: object = values.setdefault('1', '2')

    assert stored == 2
    assert dict(values) == {1: 2}


class Position(enum.IntEnum):
    """Named positions, one of which a deque base maps by identity."""

    FIRST = 5


class PositionDeque(collections.deque[typing.Any]):
    """A deque base that maps ``Position.FIRST`` to the first item."""

    def __getitem__(self, index: typing.Any) -> typing.Any:
        """Look ``Position.FIRST`` up as 0 and anything else as given."""
        lookup: typing.Any = vars(collections.deque)['__getitem__']
        if index is Position.FIRST:
            return lookup(self, 0)
        return lookup(self, index)


class PositionSliceableDeque(
    containers.SliceableDeque[typing.Any], PositionDeque
):
    """A SliceableDeque with a deque base that reads its own indexes."""


def test_sliceable_deque_hands_a_base_the_index_as_given() -> None:
    """Hand a deque base ``__getitem__`` the index object itself."""
    # `operator.index` turned `Position.FIRST` into 5 before the base got
    # it, which raised `IndexError` where 4.2.2 returned the first item
    # (CONT-R14-03, R13-G). A slice is still taken by the class.
    values: PositionSliceableDeque = PositionSliceableDeque([10, 20])
    first: object = values[Position.FIRST]
    last: object = values[-1]
    part: containers.SliceableDeque[typing.Any] = values[0:1]

    assert first == 10
    assert last == 20
    assert type(part) is PositionSliceableDeque
    assert list(part) == [10]


def init_clearing_then_appending(self: list[typing.Any]) -> None:
    """Empty the list with ``list.__init__``, then append 1."""
    LIST_BASE.__init__(self)
    self.append(1)


def init_appending(self: list[typing.Any]) -> None:
    """Append 1 to the items the list keeps."""
    self.append(1)


@pytest.mark.parametrize(
    ('init', 'kept'),
    [(init_clearing_then_appending, [1]), (init_appending, [1, 2])],
    ids=['clears', 'keeps'],
)
def test_unique_list_init_through_a_base_asks_the_stored_items(
    init: collections.abc.Callable[[list[typing.Any]], None],
    kept: list[int],
) -> None:
    """Let the writes of a base ``__init__`` ask the list as it is."""
    # A base that empties the list and then appends 1 had its append
    # ignored on a second `__init__`, because the membership still held
    # 1, and the list stayed empty. 4.2.2 started from an empty membership
    # and kept `[1]` (CONT-R12-02). A base that keeps the items still
    # finds the 1 it stored.
    base: type[list[typing.Any]] = type(
        'InitBase', (list,), {'__init__': init}
    )
    kind: type[containers.UniqueList[int]] = type(
        'InitBaseList', (containers.UniqueList, base), {}
    )
    values: containers.UniqueList[int] = kind()
    values.append(2)
    kind.__init__(values)

    assert list(values) == kept
    assert_membership_follows(values)


def append_extending(self: list[typing.Any], value: object) -> None:
    """Extend with 5 and 6 for 4, store 6 twice, append anything else."""
    if value == 4:
        self.extend([5, 6])
    elif value == 6:
        LIST_BASE.append(self, 6)
        LIST_BASE.append(self, 6)
    else:
        LIST_BASE.append(self, value)


def test_unique_list_nested_write_takes_the_outer_write_back() -> None:
    """Take back the whole outer ``extend`` when a nested one is taken back."""
    # The `append` of the base runs an `extend` of its own for 4, whose
    # second value the base stores twice. That `extend` was taken back to
    # `[1, 2, 3]`, but the outer `extend` did not learn of it and raised
    # with 3 still stored, where a compound write that cannot be followed
    # puts back the list of before it (CONT-R12-03).
    base: type[list[typing.Any]] = type(
        'ExtendingAppend', (list,), {'append': append_extending}
    )
    kind: type[containers.UniqueList[int]] = type(
        'ExtendingList', (containers.UniqueList, base), {}
    )
    values: containers.UniqueList[int] = kind(1, 2)
    with pytest.raises(ValueError, match='Duplicate'):
        values.extend([3, 4])

    assert list(values) == [1, 2]
    assert_membership_follows(values)


def pickled_copy(
    values: containers.UniqueList[typing.Any],
) -> containers.UniqueList[typing.Any]:
    """Copy a list through ``pickle`` with protocol 4."""
    restored: containers.UniqueList[typing.Any] = pickle.loads(
        pickle.dumps(values, 4)
    )
    return restored


@pytest.mark.parametrize(
    'copier', [copy.copy, pickled_copy], ids=['copy', 'pickle']
)
def test_unique_list_copy_with_its_own_state_keeps_the_order_of_4_2_2(
    copier: collections.abc.Callable[
        [containers.UniqueList[typing.Any]], containers.UniqueList[typing.Any]
    ],
) -> None:
    """Restore a list with its own ``__setstate__`` in the order of 4.2.2."""
    # The items travel in the state only for a class with the hooks of
    # `UniqueList`. One with its own `__setstate__` gets the description
    # of 4.2.2, so its copy starts with the seed 1 and appends 2, the 1
    # after it being a duplicate (CONT-R12-05).
    values: containers.UniqueList[typing.Any] = seeded_with(
        'ignore', 'append', 'reverse', kind=OwnStateSeededList
    )
    restored: containers.UniqueList[typing.Any] = copier(values)

    assert list(values) == [2, 1]
    assert list(restored) == [1, 2]
    assert_membership_follows(restored)


def spying_append(
    seen: list[typing.Any],
) -> collections.abc.Callable[[typing.Any, typing.Any], None]:
    """Return an ``append`` for ``UniqueList`` that records its values."""
    original: typing.Any = vars(containers.UniqueList)['append']

    def append(owner: typing.Any, value: typing.Any) -> None:
        seen.append(value)
        original(owner, value)

    return append


class PlainSubclassedList(containers.UniqueList[typing.Any]):
    """A subclass that adds nothing."""


class AppendOverridingList(containers.UniqueList[typing.Any]):
    """A subclass with an ``append`` of its own that records its values."""

    appended: typing.ClassVar[list[typing.Any]] = []

    def append(self, value: typing.Any) -> None:
        """Record the value, then append it."""
        self.appended.append(value)
        super().append(value)


@pytest.mark.parametrize(
    'where', ['class', 'subclass', 'instance', 'override']
)
def test_unique_list_patched_append_is_called_by_init_and_extend(
    where: str,
) -> None:
    """Call a patched or overridden ``append`` for each value that enters."""
    original: typing.Any = vars(containers.UniqueList)['append']
    values: containers.UniqueList[typing.Any]
    calls: int
    if where == 'class':
        with unittest.mock.patch.object(
            containers.UniqueList,
            'append',
            autospec=True,
            side_effect=original,
        ) as patched:
            values = containers.UniqueList(1, 2)
            values.extend([3])
        calls = patched.call_count
    elif where == 'subclass':
        with unittest.mock.patch.object(
            PlainSubclassedList,
            'append',
            autospec=True,
            side_effect=original,
            create=True,
        ) as patched:
            values = PlainSubclassedList(1, 2)
            values.extend([3])
        calls = patched.call_count
    elif where == 'instance':
        # A fresh list that is patched after its creation and then extended.
        values = containers.UniqueList()
        with unittest.mock.patch.object(
            values, 'append', wraps=values.append
        ) as patched:
            values.extend([1, 2, 3])
        calls = patched.call_count
    else:
        AppendOverridingList.appended.clear()
        values = AppendOverridingList(1, 2)
        values.extend([3])
        calls = len(AppendOverridingList.appended)

    assert calls == 3
    assert list(values) == [1, 2, 3]
    assert_membership_follows(values)


def test_unique_list_append_on_the_instance_is_called_by_extend() -> None:
    """Call an ``append`` of the instance for extend but not for init."""
    seen: list[typing.Any] = []
    append: typing.Any = spying_append(seen)
    values: containers.UniqueList[int] = containers.UniqueList()

    def patched(value: int) -> None:
        append(values, value)

    vars(values)['append'] = patched

    # Running `__init__` again on a list of this class itself does not call
    # an `append` that the instance holds, which is accepted for 5.0.1.
    init: typing.Any = containers.UniqueList[int].__init__
    init(values, 1, 2)
    assert seen == []

    values.extend([3])
    assert seen == [3]
    assert list(values) == [1, 2, 3]


class RecordingList(containers.UniqueList[typing.Any]):
    """A list whose ``append`` records the values that come through it."""

    recorded: typing.ClassVar[list[typing.Any]] = []

    def append(self, value: typing.Any) -> None:
        """Record the value, then append it."""
        self.recorded.append(value)
        super().append(value)


class ListSwitchingHash:
    """An item whose hash changes the class of the list that stores it."""

    def __init__(self) -> None:
        self.target: containers.UniqueList[typing.Any] | None = None

    def __hash__(self) -> int:
        if self.target is not None:
            self.target.__class__ = RecordingList
        return 1


def test_unique_list_extend_follows_a_class_changed_by_an_item() -> None:
    """Send the values after a class change through the new ``append``."""
    RecordingList.recorded.clear()
    values: containers.UniqueList[typing.Any] = containers.UniqueList()
    switcher: ListSwitchingHash = ListSwitchingHash()
    switcher.target = values

    values.extend([switcher, 5, 6])

    assert type(values) is RecordingList
    assert RecordingList.recorded == [5, 6]
    assert list(values) == [switcher, 5, 6]
    assert_membership_follows(values)


def test_unique_list_init_refuses_a_duplicate_when_raising() -> None:
    """Raise for a repeated value given to ``__init__`` with ``raise``."""
    with pytest.raises(ValueError, match='Duplicate value: 1'):
        containers.UniqueList(1, 1, on_duplicate='raise')


class FailingSecondHash:
    """An item that can be looked up once but not stored."""

    def __init__(self) -> None:
        self.calls: int = 0

    def __hash__(self) -> int:
        self.calls += 1
        if self.calls == 2:
            raise RuntimeError('second hash')
        return 7


def test_unique_list_extend_takes_back_a_value_that_cannot_enter() -> None:
    """Leave the list as it was when a value fails to join the membership."""
    values: containers.UniqueList[typing.Any] = containers.UniqueList(1)
    failing: FailingSecondHash = FailingSecondHash()

    with pytest.raises(RuntimeError, match='second hash'):
        values.extend([2, failing])

    assert list(values) == [1, 2]
    assert_membership_follows(values)


class CastedDictSubclass(containers.CastedDict[typing.Any, typing.Any]):
    """A subclass of ``CastedDict`` that adds nothing."""


class LazyCastedDictSubclass(
    containers.LazyCastedDict[typing.Any, typing.Any]
):
    """A subclass of ``LazyCastedDict`` that adds nothing."""


@pytest.mark.parametrize(
    'kind', [CastedDictSubclass, LazyCastedDictSubclass], ids=['eager', 'lazy']
)
def test_casted_dict_subclass_setdefault_returns_the_present_value(
    kind: CastedDictType,
) -> None:
    """Return the cast value of a key that a subclass holds already."""
    values: containers.CastedDictBase[typing.Any, typing.Any] = kind(
        int, int, {'1': '2'}
    )

    assert values.setdefault('1', '9') == 2
    assert dict(values.items()) == {1: 2}


def test_lazy_casted_dict_subclass_pop_and_delete_cast_the_key() -> None:
    """Cast the key and the value of a subclass for ``pop`` and ``del``."""
    values: LazyCastedDictSubclass = LazyCastedDictSubclass(
        int, int, {'1': '2', '3': '4', '5': '6'}
    )

    popped: int = values.pop('1')
    del values['3']
    missing: int = values.pop('7', 8)
    assert popped == 2
    assert missing == 8
    assert len(values) == 1
    assert 5 in values


def test_lazy_casted_dict_without_a_value_cast_compares_to_a_dict() -> None:
    """Compare the stored values as they are when no value cast is set."""
    values: containers.LazyCastedDict[int, str] = containers.LazyCastedDict(
        int, None, {1: 'x'}
    )

    assert values == {1: 'x'}
    assert values != {1: 'y'}


class SliceClassSwitcher:
    """A slice bound whose ``__index__`` turns a deque into the plain class."""

    def __init__(self, target: containers.SliceableDeque[int]) -> None:
        self.target: containers.SliceableDeque[int] = target

    def __index__(self) -> int:
        self.target.__class__ = containers.SliceableDeque
        return 1


class SliceableDequeSubclass(containers.SliceableDeque[int]):
    """A subclass of ``SliceableDeque`` that adds nothing."""


@pytest.mark.parametrize('with_attribute', [True, False])
def test_sliceable_deque_slice_follows_a_class_changed_by_an_index(
    with_attribute: bool,
) -> None:
    """Build the slice for the class that the deque has afterwards."""
    values: SliceableDequeSubclass = SliceableDequeSubclass(range(5))
    if with_attribute:
        vars(values)['note'] = 'kept'

    stop: typing.Any = SliceClassSwitcher(values)
    sliced: containers.SliceableDeque[int] = values[0:stop]

    assert type(sliced) is containers.SliceableDeque
    assert list(sliced) == [0]
    assert vars(sliced) == ({'note': 'kept'} if with_attribute else {})


class ClassHidingAppend:
    """An ``append`` that cannot be read on the class, only on an instance."""

    def __get__(
        self, instance: typing.Any, owner: type | None = None
    ) -> collections.abc.Callable[[typing.Any], None]:
        if instance is None:
            raise RuntimeError('class read')

        def append(value: typing.Any) -> None:
            vars(containers.UniqueList)['append'](instance, value)

        return append


class HiddenAppendList(containers.UniqueList[typing.Any]):
    """A subclass whose ``append`` raises when it is read on the class."""

    append: typing.Any = ClassHidingAppend()


def refuse_dict(owner: object) -> dict[str, typing.Any]:
    """Raise instead of giving the dictionary of an instance."""
    raise RuntimeError('no dict')


#: A subclass whose ``__dict__`` property raises. It is built with ``type``
#: because a class statement cannot override the attribute in a typed way.
RaisingDictList: type[containers.UniqueList[typing.Any]] = typing.cast(
    'type[containers.UniqueList[typing.Any]]',
    type(
        'RaisingDictList',
        (containers.UniqueList,),
        {'__dict__': property(refuse_dict)},
    ),
)


@pytest.mark.parametrize('kind', [HiddenAppendList, RaisingDictList])
def test_unique_list_fast_paths_do_not_ask_a_subclass_for_hidden_attributes(
    kind: type[containers.UniqueList[typing.Any]],
) -> None:
    """Fill a list of a class that hides its ``append`` or ``__dict__``."""
    values: containers.UniqueList[typing.Any] = kind(1, 2)
    values.extend([3, 1])
    values.append(2)

    assert list(values) == [1, 2, 3]


class GrowingHash:
    """An item whose second hash appends to the list and then raises."""

    def __init__(self, target: containers.UniqueList[typing.Any]) -> None:
        self.target: containers.UniqueList[typing.Any] = target
        self.calls: int = 0

    def __hash__(self) -> int:
        self.calls += 1
        if self.calls == 2:
            self.target.append('y')
            raise RuntimeError('boom')
        return 13


@pytest.mark.parametrize('index', [10, 1, -1, 0])
def test_unique_list_insert_rolls_back_by_the_length_before_the_insert(
    index: int,
) -> None:
    """Remove the item that ``insert`` put in, also when the hash appends."""
    values: containers.UniqueList[typing.Any] = containers.UniqueList('a', 'b')
    growing: GrowingHash = GrowingHash(values)

    with pytest.raises(RuntimeError, match='boom'):
        values.insert(index, growing)

    assert list(values) == ['a', 'b', 'y']
    assert_membership_follows(values)


class EqualsEverything:
    """An item that equals every other one and hashes like 2."""

    def __eq__(self, other: object) -> bool:
        return True

    def __hash__(self) -> int:
        return hash(2)


def test_unique_list_remove_releases_the_item_that_the_list_took_out() -> None:
    """Keep the membership of the item that stays when equality is loose."""
    values: containers.UniqueList[typing.Any] = containers.UniqueList(1, 2)

    values.remove(EqualsEverything())

    assert list(values) == [2]
    assert 2 in values
    values.append(1)
    assert list(values) == [2, 1]
    assert_membership_follows(values)


class AssignKnownRecorder(containers.UniqueList[typing.Any]):
    """A list that records the arguments of ``_assign_known``."""

    def _assign_known(
        self,
        index: typing.SupportsIndex,
        old_value: typing.Any,
        value: typing.Any,
    ) -> None:
        self.calls.append((index, old_value, value))
        super()._assign_known(index, old_value, value)

    calls: typing.ClassVar[list[tuple[typing.Any, ...]]] = []


def test_unique_list_assign_known_gets_the_arguments_of_5_0_0() -> None:
    """Pass the index, the item and the value to an override."""
    AssignKnownRecorder.calls.clear()
    values: AssignKnownRecorder = AssignKnownRecorder(1.0, 2)

    values[0] = 1

    assert AssignKnownRecorder.calls == [(0, 1.0, 1)]
    assert list(values) == [1, 2]
    assert_membership_follows(values)


class PlainSubclass(containers.UniqueList[typing.Any]):
    """A subclass that overrides nothing."""


def test_unique_list_rerun_init_calls_the_append_of_the_instance() -> None:
    """Call an ``append`` in the instance dictionary from a rerun ``__init__``.

    As in 5.0.0, a subclass instance with an ``append`` of its own gets that
    method called for every argument when ``__init__`` runs on it again.
    """
    values: PlainSubclass = PlainSubclass()
    calls: list[typing.Any] = []
    unique_list: typing.Any = containers.UniqueList

    def own_append(value: typing.Any) -> None:
        calls.append(value)
        unique_list.append(values, value)

    vars(values)['append'] = own_append

    unique_list.__init__(values, 1, 2)

    assert calls == [1, 2]
    assert list(values) == [1, 2]
    assert_membership_follows(values)
