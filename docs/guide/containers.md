# 📦 Smart containers

Drop-in replacements for `dict` and `list` that add type casting, uniqueness and
slicing — while staying ordinary `dict`/`list` subclasses you can pass anywhere.

## `CastedDict` — cast keys and values on the way in

Give it a key cast and a value cast (either may be `None` to skip). Every
assignment — including `update` and construction — is cast eagerly, so what you
store is already the right type:

```python
from python_utils import containers

d = containers.CastedDict(int, int)
d['3'] = '4'
d.update({'5': '6'})
d                       # {3: 4, 5: 6}
```

Use the subscription syntax to keep type checkers happy:

```python
typed: containers.CastedDict[int, int] = containers.CastedDict(int, int)
```

`copy()` and `d | other` return a `CastedDict` with the same casts, so later
assignments to the result are cast as well. The values that are already
stored are not cast a second time:

```python
c = d.copy()
c['7'] = '8'
c                       # {3: 4, 5: 6, 7: 8}
type(d | {'9': '10'})   # CastedDict, holding {3: 4, 5: 6, 9: 10}
```

Keys are cast when they are stored, not when they are looked up, so `d[3]`
finds the entry above and `d['3']` raises `KeyError`. The casts come first in
the constructor and the initial data after them, as in
`CastedDict(int, int, {'1': '2'})`. A mapping in the place of a cast raises
`TypeError`.

## `LazyCastedDict` — cast values only when read

Same idea, but values are stored raw and cast on access. Handy when casting is
expensive and you only read a subset of the keys. Note that values are **not**
cached, so the cast runs on every read:

```python
from python_utils import containers

d = containers.LazyCastedDict(int, int)
d['3'] = '4'
d.update({'5': '6'})

d                       # {3: '4', 5: '6'}   <- values still raw
d[3]                    # 4                   <- cast on access
list(d.values())        # [4, 6]
```

Every read through the dictionary casts: indexing, `get`, `pop`, `popitem`,
`setdefault`, `values`, `items` and `==`. The key of a lookup is cast too, for
`in`, `get`, `del` and `pop` as for indexing:

```python
'3' in d                # True
d == {3: 4, 5: 6}       # True
d.pop('5')              # 6
```

The comparison casts when it runs in `LazyCastedDict`, which is the case
with `d` on the left and with a plain `dict`, another casted dictionary or a
`collections.UserDict` on the left. A `dict` subclass on the left, such as
`collections.OrderedDict` or `collections.defaultdict`, runs its own
comparison first, and that compares the values as they are stored:
`d == OrderedDict({3: 4})` is `True` and `OrderedDict({3: 4}) == d` is
`False`.

A key that the key cast rejects with a `TypeError`, a `ValueError` or an
`ArithmeticError` is missing for `in`, `get`, `del` and `pop`: `'spam' in d`
is `False` and `del d['spam']` raises `KeyError`. Such a key is never looked
up as it is.

A stored `None` is returned as `None` and is not passed to the value cast.
`copy()` and `d | other` return a `LazyCastedDict` with the values still raw.
`dict(d)` copies the storage directly and holds the raw values as well. That
holds for a class that keeps the `__iter__` of `dict`. For a subclass with its
own `__iter__`, `dict(d)` reads every item through `keys()` and `__getitem__`
instead, so it gets the cast values, and it casts every stored key a second
time, which can raise `KeyError` when the key cast does not return a stored
key unchanged. `dict.items(d)` gives the stored pairs of any subclass.

## `UniqueList` — a list that rejects duplicates

By default duplicates are silently ignored; set `on_duplicate='raise'` to turn
them into errors instead. Uniqueness is enforced across `append`, `insert`,
`extend` and item assignment, backed by an internal `set` for O(1) membership
tests:

```python
from python_utils import containers

u = containers.UniqueList(1, 2, 3)
u.append(2)             # ignored
u                       # [1, 2, 3]

strict = containers.UniqueList(1, 2, 3, on_duplicate='raise')
strict.append(2)        # ValueError: Duplicate value: 2
```

The order of the list and the internal `set` depends on the write. An addition,
`insert`, `append` or `extend`, changes the list first and the `set` after it.
When `insert`, `append` or `extend` cannot add the value to the `set`, because
its `__hash__` or an `__eq__` called for two items of the same hash raises, the
write of the list is taken back by position and the error is raised. An item
assignment changes the `set` before the list: the new value enters it and the
old item leaves it, each in one step, so when either step raises, nothing is
written, the new value leaves again and the first error is raised. When the new
value cannot leave either and the `set` cannot be built from the items, the list
is unchanged but the new value stays in the `set`, an accepted limit. While
`sort` runs, the list is empty and so is the `set` that stands in for it, so a
key function finds no member in the list, where 4.2.2 answered from the items of
before the sort.

`pop`, `del` and `remove` change the list first and then hash the removed items,
once each, to take them out of the `set`, as in 4.2.2. They keep the items they
removed from the list, and `pop` returns its item, whatever the `set` does after
the write. When the items cannot be taken out of the `set`, it is built again
from the items the list keeps, and when that fails as well the removed items go
back into the `set`, so the `set` of before stays whole. No `Exception` of that
step reaches the caller. An interruption that is not an `Exception`, such as
`KeyboardInterrupt`, is raised once the `set` is settled, so the item stays
removed and `pop` raises instead of returning it. An item whose `__hash__` or
`__eq__` method changes the list while one of them writes it, or answers
otherwise during the write than before it, is not supported. The list and its
internal `set` can then disagree, and `UniqueList` does not detect it.

An item or slice assignment of a value that equals the item it replaces, but
is another object, makes the new object the member of the `set`. The old item
can change once it has left the list, and `in` still finds the stored object.
Whether the value equals the item is asked as the `set` asks it, by hash and by
`==` with the item on the left, never by `!=`, so a value that another position
stores is a duplicate.

A slice assignment over an item whose hash changed after it was added cannot
take that item out of the `set` by its hash. The `set` is then built from the
items the list will store, before the list is written, and when that raises, as
for a duplicate, nothing is written and the error is raised. An item that stays
in the list and whose hash changed is not found by the check for duplicates, so
assigning that same item to another position stores it twice, as in 4.2.2.

An error message writes the refused value without calling its `__str__` or
`__repr__`, so a method that raises cannot replace the `ValueError`. A `str` or
a number reads as in 4.2.2, as in `Duplicate value: 2` above, cut after 180
characters, and the duplicates of an `extend` show their first 8 items. An int
of more than 4300 digits is written by its size, as `<int of 66439 bits>`, also
when a program has turned the digit limit of Python off. A `Decimal` of more
than 4300 digits, or a `Fraction` with a numerator or denominator of more, is
written as `<Decimal with too many digits to show>` or
`<Fraction with too many digits to show>`. A class name, a module name, the name
of a `bytearray` subclass or the name of a timezone is cut to what is left of
the 180 characters before the message is written, however long it is. Any other
value that is not a builtin scalar, a `Decimal`, a `Fraction`, a `datetime`
value, a class or a container of those is written by its type, as
`<Spam object>`.

A list base after `UniqueList` in the bases, a mixin between it and `list` with
a write of its own, still gets that write through `super()` with the arguments
of 4.2.2: the index or slice as the caller gave it, the value for `remove`, and
for `sort` the positional and keyword arguments the caller passed and no others.
Which writes a base has is read once, when the subclass is created, so a method
given to a base later is not used, and neither is a list base of a subclass
created below a class whose `__init_subclass__` does not call
`super().__init_subclass__()`. The internal `set` then follows what really left
and entered the list, compared by identity, whether the base returns or raises.
For a write that adds, replaces or reorders items, when the `set` cannot follow,
because an item that entered cannot be hashed or the list holds a duplicate, the
list and the `set` of before the write are put back and the error is raised.
`extend`, `+=` and the values of `__init__` are one write through such a base:
when the `set` cannot follow the write of one value, the list and the `set` of
before the first value are put back, also when that write is part of an `extend`
that the base runs from its own `append`. The same holds when the base runs
another compound write, `__setstate__` or `__init__` of the same list from
inside a write: when the `set` cannot follow that nested write, the nested write
is put back, and so is the write around it, whole. A `__setstate__` of such a
base is a write of its own: when a write that it runs is put back, so is the
whole restore. A base that catches the error of the nested write keeps what it
wrote, as any write does whose `set` follows the list, also when it raises
another error after that. A removal through such a base, `pop`, `remove`, `del`
and `clear`, keeps what the base did and returns its result, as without a base:
the `set` follows what left and entered by identity, and when that raises, it is
built from the items the list keeps, or stays as it was when that fails too.
Items that the `__new__` of such a base stores are members of a new list from
the start. `copy` and `pickle` give the copy the items of the original in their
order, in place of what that `__new__` stores, and so they do for a subclass
whose own `__new__` stores items, as long as the class keeps the `__reduce__`,
`__reduce_ex__` and `__setstate__` of `UniqueList`. A class that replaces one of
them gets the description of 4.2.2, so its copy starts with what its `__new__`
stores and the items of the original follow, as in 4.2.2. So does a class with a
list base after `UniqueList` that defines `__reduce__` or `__reduce_ex__`: the
description of that base is used as it is. A list base after `UniqueList` with a
`__setstate__` of its own gets the description of 4.2.2 as well, so an item that
its `__setstate__` stores stays in the copy.

## `SliceableDeque` — a deque you can slice

A `collections.deque` keeps fast appends and pops at both ends but doesn't
support slicing. `SliceableDeque` adds it, plus friendly equality against lists,
tuples and sets:

```python
from python_utils import containers

s = containers.SliceableDeque([1, 2, 3, 4, 5])
s[1:4]                  # SliceableDeque([2, 3, 4])
s[::-1]                 # SliceableDeque([5, 4, 3, 2, 1])
s == [1, 2, 3, 4, 5]    # True
s == {5, 4, 3, 2, 1}    # True
```

A list or tuple has to hold the same items in the same order. A `set` or
`frozenset` is equal when the deque holds the same items and none of them twice,
so `SliceableDeque([1, 1, 2]) == {1, 2}` is `False`. A slice keeps the `maxlen`
of the deque it was taken from. `pop(index)` only removes the first or the last
item, and raises `IndexError` for an index in between. The first and the last
item are found by the number of items the deque stores, so a subclass whose
`__len__` reports another length does not change which item `pop` removes. They
are removed with `deque.pop` and `deque.popleft` themselves, so a deque base
with a `pop` of its own does not change it either. Item assignment and deletion,
`insert` and `remove` write with the methods of `collections.deque` itself as
well, and count positions in the items the deque stores, so neither a deque base
after `SliceableDeque` nor a `__len__` that reports another length can make them
write another position than the index names, also when a metaclass reports the
`__len__` of a deque for the class. A class that has neither keeps the writes of
`collections.deque` itself. This is decided when the class is created,
so it misses a `__len__` given to a class later and a class created below one
whose `__init_subclass__` does not call `super().__init_subclass__()`. A write
of a subclass, a parent or a mixin before `SliceableDeque` is still used.

See the {doc}`API reference <../python_utils>` for every method and overload.
