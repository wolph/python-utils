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
`d == OrderedDict({3: 4, 5: 6})` is `True` and
`OrderedDict({3: 4, 5: 6}) == d` is `False`.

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

Every write hashes the items it adds or removes before it changes the list.
Item assignment, the deletion of one item, `insert`, `append`, `extend`,
`pop` and `remove` write the list first and change the internal `set` after
it, one item at a time, with the hashes stored before. When that change
raises, which only an `__eq__` called for two items of the same hash can do,
the write of the list is taken back by position, without hashing or
comparing anything, and the error is raised.
Slice assignment and the deletion of a slice build the new `set` before the
list is written. An item whose `__hash__` or `__eq__` method changes the
list while one of them writes it, or answers otherwise during the write than
before it, is not supported. The list and its internal `set` can then
disagree, and `UniqueList` does not detect it.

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
`frozenset` is equal when the deque holds the same items and none of them
twice, so `SliceableDeque([1, 1, 2]) == {1, 2}` is `False`. A slice keeps the
`maxlen` of the deque it was taken from. `pop(index)` only removes the first
or the last item, and raises `IndexError` for an index in between.

See the {doc}`API reference <../python_utils>` for every method and overload.
