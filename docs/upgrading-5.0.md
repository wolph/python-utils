# Upgrading from 4.2 to 5.0

Version 5.0 changes what a number of helpers do with input that 4.2.2 accepted
without complaint and then handled wrongly: a batch size of `2.5`, an infinite
bound in `remap`, a `None` stored in a `LazyCastedDict`, a negative interval in
a timeout generator. Most of those calls now raise a `ValueError` or
`TypeError` at the call, or return a correct result. Code that passes
ordinary values keeps working. Code that relied on one of the old outcomes, or
that catches a specific exception type, needs the changes below.

Each entry shows what 4.2.2 did, what 5.0 does and what to change in your
code. Every example on this page was run against 4.2.2 and 5.0 on CPython
3.13. The [changelog](https://github.com/WoLpH/python-utils/blob/develop/CHANGELOG.md)
lists every case in full, including the ones for subclasses with unusual
bases and for objects that report another class than their own, which this
guide leaves out. The work landed in
[PR 82](https://github.com/WoLpH/python-utils/pull/82),
[PR 83](https://github.com/WoLpH/python-utils/pull/83),
[PR 84](https://github.com/WoLpH/python-utils/pull/84) and
[PR 85](https://github.com/WoLpH/python-utils/pull/85), with residual fixes in
[PR 88](https://github.com/WoLpH/python-utils/pull/88),
[PR 89](https://github.com/WoLpH/python-utils/pull/89),
[PR 90](https://github.com/WoLpH/python-utils/pull/90) and
[PR 91](https://github.com/WoLpH/python-utils/pull/91).

## What stays the same

Python 3.10 and later are supported, as in 4.2.2, and `typing_extensions` is
still the only runtime dependency. The `__all__` of the package and of every
module is the same as in 4.2.2, so no public name was removed, renamed or
added. The bases of `Logged` and `Logurud` do gain a class, `DefaultLogger`
(see {ref}`the logger section <upgrading-logger-on-every-class>`).

## Where to look first

If you only have time for a quick search through your code, these are the
changes most likely to reach you:

- `batcher` and `abatcher` with a batch size below 1, or one that is not a
  whole number. 4.2.0 deprecated sizes below 1 and 5.0 raises `ValueError`.
- `to_int` and `to_float` with a `regexp` that does not match, which now
  return the default instead of converting the whole input.
- `format_time` with an aware `datetime`, which is no longer converted to
  local time.
- `Logurud` calls with `%` arguments, `extra=` or `exc_info=`, which are now
  translated for `loguru`.
- `except OverflowError`, `except AttributeError` or `except AssertionError`
  around these helpers, which may now see a `ValueError`, `TypeError` or
  `IndexError` instead.

## Converters and formatters

Changes from [PR 81](https://github.com/WoLpH/python-utils/pull/81),
[PR 82](https://github.com/WoLpH/python-utils/pull/82) and
[PR 89](https://github.com/WoLpH/python-utils/pull/89).

### `to_int` and `to_float` with a regexp that finds nothing

In 4.2.2 a `regexp` that found nothing in a `str` or `bytes` input made
`to_int` and `to_float` fall back to converting the whole input. A plain
number therefore slipped through a pattern that was meant to pull it out of a
larger text. In 5.0 such a call returns the default:

```python
from python_utils import converters

converters.to_int('42', regexp=r'id=(\d+)')
# 4.2.2: 42
# 5.0:   0

converters.to_float('inf', regexp=True)
# 4.2.2: inf
# 5.0:   0
```

If your code relied on the fall-through, call `to_int` a second time without
the `regexp` when the first call returns the default, or widen the pattern so
that it matches the plain number as well.

A pattern whose chosen group took no part in the match now gives the whole
match, where 4.2.2 gave the default:

```python
converters.to_int('12', regexp=r'(\d+)|(a)', default=-1)
# 4.2.2: -1
# 5.0:   12
```

### `to_int` and `to_float` catch `OverflowError`

The default `exception` argument is now `(ValueError, TypeError,
OverflowError)`, so a value too large for the target type gives the default
instead of an exception:

```python
converters.to_int(float('inf'), default=-1)
# 4.2.2: OverflowError: cannot convert float infinity to integer
# 5.0:   -1

converters.to_float(10**400, default=-1)
# 4.2.2: OverflowError: int too large to convert to float
# 5.0:   -1
```

An `except OverflowError` around these calls no longer fires. An `exception`
tuple that you pass yourself is used as given, so pass one without
`OverflowError` if you want the exception back:

```python
converters.to_int(float('inf'), default=-1, exception=(ValueError, TypeError))
# 4.2.2 and 5.0: OverflowError: cannot convert float infinity to integer
```

### `to_unicode` and `to_str` read buffers

A `bytearray` or `memoryview` is now read as the bytes it holds, where 4.2.2
returned its `repr`:

```python
converters.to_unicode(bytearray(b'12'))
# 4.2.2: "bytearray(b'12')"
# 5.0:   '12'

converters.to_str(memoryview(b'ab'))
# 4.2.2: b'<memory at 0x...>'
# 5.0:   b'ab'
```

### `scale_1024`

`scale_1024` now handles negative numbers, ints beyond the float range and
infinity, and it rejects an `n_prefixes` that is not an integer:

```python
converters.scale_1024(-2048, 3)
# 4.2.2: (-2048.0, 0)
# 5.0:   (-2.0, 1)

converters.scale_1024(2**1024, 200)
# 4.2.2: OverflowError: int too large to convert to float
# 5.0:   (16.0, 102)

converters.scale_1024(float('inf'), 9)
# 4.2.2: OverflowError: cannot convert float infinity to integer
# 5.0:   (inf, 8)

converters.scale_1024(float('nan'), 9)
# 4.2.2: ValueError: cannot convert float NaN to integer
# 5.0:   ValueError: cannot scale nan

converters.scale_1024(2**30, 2.5)
# 4.2.2: (32768.0, 1.5)
# 5.0:   TypeError: n_prefixes must be an integer, got 2.5

converters.scale_1024('2048', 3)
# 4.2.2: TypeError: '<=' not supported between instances of 'str' and 'int'
# 5.0:   TypeError: x must be a number, got '2048'
```

Code that formatted negative sizes by hand, or that caught `OverflowError` for
infinity, can drop that workaround. An `n_prefixes` of `3.0` raises as well,
where 4.2.2 returned `(1024.0, 2.0)` for `scale_1024(2**30, 3.0)`, so convert
it with `int()` first.

### `remap`: errors

`remap` now raises `ValueError` for a bound that is nan or infinite, on the
float path and on the `Decimal` path. 4.2.2 returned `nan` or `inf`, or raised
`decimal.InvalidOperation`:

```python
converters.remap(0.5, float('inf'), float('inf'), 0.0, 1.0)
# 4.2.2: nan
# 5.0:   ValueError: old_min must be finite, got inf

converters.remap(0.5, 0.0, 1.0, 0.0, float('inf'))
# 4.2.2: inf
# 5.0:   ValueError: new_max must be finite, got inf
```

A `Decimal` call with a bound that is not a number raises `ValueError` as well,
chained from the decimal error, where 4.2.2 raised
`decimal.InvalidOperation`:

```python
import decimal

converters.remap(decimal.Decimal('1'), 0, 'abc', 0, 1)
# 4.2.2: InvalidOperation: [<class 'decimal.ConversionSyntax'>]
# 5.0:   ValueError: old_max must be a number, got 'abc'
```

The message for an empty range writes "to" between the bounds and shows them
as they were passed:

```python
converters.remap(1, -5, -5, 0, 1)
# 4.2.2: ValueError: Input range (-5--5) is empty
# 5.0:   ValueError: Input range (-5 to -5) is empty

converters.remap(1.0, 0, 0, 0.0, 1.0)
# 4.2.2: ValueError: Input range (0.0-0.0) is empty
# 5.0:   ValueError: Input range (0 to 0) is empty
```

If a test compares these messages, update the expected text.

### `remap`: results

A `fractions.Fraction`, or any other real number that is not an integer, now
takes the float path. 4.2.2 sent it down the int path, which cut the value to
an integer first:

```python
import fractions

converters.remap(fractions.Fraction(1, 2), 0, 1, 0, 100)
# 4.2.2: 0
# 5.0:   50.0
```

Calls whose arguments or intermediate values leave the float range are now
computed exactly, where 4.2.2 raised `OverflowError` or returned infinity,
zero or a value that had lost most of its bits:

```python
converters.remap(10**400, 0.0, 10**400, 0, 100)
# 4.2.2: OverflowError: int too large to convert to float
# 5.0:   100.0

converters.remap(5, 0, 10, 0.0, 10**400)
# 4.2.2: OverflowError: int too large to convert to float
# 5.0:   inf

converters.remap(1e200, 0.0, 1e200, 0.0, 1e200)
# 4.2.2: inf
# 5.0:   1e+200

converters.remap(0.0, -1e308, 1e308, 0.0, 1.0)
# 4.2.2: 0.0
# 5.0:   0.5

converters.remap(1e-160, 0.0, 1e-160, 0.0, 1e-160)
# 4.2.2: 9.99988867182683e-161
# 5.0:   1e-160
```

Code that checked for an `inf` result to detect an overflow needs to check
the inputs instead. A result that is itself beyond the float range is still
`inf`. The `Decimal` path recovers in the same way from an intermediate value
that leaves the exponent range of the context:

```python
D = decimal.Decimal
converters.remap(D('1E+500000'), 0, D('1E+500000'), 0, D('1E+500000'))
# 4.2.2: Overflow: [<class 'decimal.Overflow'>]
# 5.0:   Decimal('1.000000000000000000000000000E+500000')
```

Ordinary calls, such as `remap(3, 0, 10, 0, 100)` or
`remap(0.3, 0.0, 1.0, -5.0, 5.0)`, return `30` and `-2.0` as they did in
4.2.2.

### `camel_to_underscore` and `apply_recursive`

`camel_to_underscore` raises `TypeError` for a name that is not a `str`:

```python
from python_utils import formatters

formatters.camel_to_underscore(b'SpamEggs')
# 4.2.2: AttributeError: 'int' object has no attribute 'lower'
# 5.0:   TypeError: expected str, got bytes

formatters.camel_to_underscore(['Ab'])
# 4.2.2: 'ab'
# 5.0:   TypeError: expected str, got list
```

A capital sigma that ends a word now becomes the final form `ς`, as
`str.lower` writes it, where 4.2.2 lowercased every letter on its own and
wrote `σ`:

```python
formatters.camel_to_underscore('ΟΔΟΣ')
# 4.2.2: 'οδοσ'
# 5.0:   'οδος'

formatters.camel_to_underscore('ΟΣValue')
# 4.2.2: 'οσ_value'
# 5.0:   'ος_value'
```

No other letter converts differently.

`apply_recursive` changed in three ways. It now converts the keys of dicts
inside lists and tuples, it raises `ValueError` when two keys of one dict
convert to the same name, and it passes its keyword arguments on to the
function:

```python
formatters.apply_recursive(formatters.camel_to_underscore, {'A': [{'BcD': 1}]})
# 4.2.2: {'a': [{'BcD': 1}]}
# 5.0:   {'a': [{'bc_d': 1}]}

formatters.apply_recursive(
    formatters.camel_to_underscore, {'AbC': 1, 'ab_c': 2}
)
# 4.2.2: {'ab_c': 2}
# 5.0:   ValueError: keys 'AbC' and 'ab_c' both convert to 'ab_c'


def lower(name, **kwargs):
    print(name, kwargs)
    return name.lower()


formatters.apply_recursive(lower, {'AbC': 1}, extra=5)
# 4.2.2 prints: AbC {}
# 5.0 prints:   AbC {'extra': 5}
```

Only values of exactly `list` or `tuple` are walked, so a named tuple keeps
the dicts inside it as they are. A function that does not accept the keyword
arguments you pass now gets them anyway and raises the `TypeError` of the
call, where 4.2.2 dropped them:

```python
def lower_only(name):
    return name.lower()


formatters.apply_recursive(lower_only, {'AbC': 1}, extra=5)
# 4.2.2: {'abc': 1}
# 5.0:   TypeError: lower_only() got an unexpected keyword argument 'extra'
```

Remove the keyword arguments from the call or add them to the function. Data
with two keys that collide used to lose a value without a word, so decide
which key wins before you convert it.

### `timesince`

The months of `timesince` stop at eleven inside a year:

```python
import datetime

formatters.timesince(datetime.timedelta(days=360))
# 4.2.2: '12 months ago'
# 5.0:   '11 months and 4 weeks ago'
```

The same holds for 360 to 364 days on top of any number of years:
`timedelta(days=725)` gave `'1 year and 12 months ago'` in 4.2.2 and gives
`'1 year and 11 months ago'` in 5.0.

## Containers

Changes from [PR 84](https://github.com/WoLpH/python-utils/pull/84) and
[PR 88](https://github.com/WoLpH/python-utils/pull/88).

### `LazyCastedDict` casts on every read

In 4.2.2 only `d[key]` and `d.get(key)` cast. `pop`, `popitem`, `setdefault`,
`in` and `del` worked on the raw stored values and keys. In 5.0 every read
casts, and the key of `in`, `del` and `pop` is cast like the key of an
indexed read:

```python
from python_utils.containers import CastedDict, LazyCastedDict

d = LazyCastedDict(int, int)
d['1'] = '10'

d.pop(1)                  # 4.2.2: '10'         5.0: 10
d.popitem()               # 4.2.2: (1, '10')    5.0: (1, 10)
d.setdefault('1', '99')   # 4.2.2: '10'         5.0: 10
'1' in d                  # 4.2.2: False        5.0: True
del d['1']                # 4.2.2: KeyError     5.0: removes the item
```

Each line above starts from the dict as it was set up. A stored `None` is
read back as `None`, where 4.2.2 passed it to the value cast and raised:

```python
d = LazyCastedDict(int, int)
d.setdefault('4')
d[4], d.get(4), list(d.values())
# 4.2.2: TypeError: int() argument must be a string, a bytes-like object or a real number, not 'NoneType'
# 5.0:   (None, None, [None])
```

`setdefault` with a value that the cast refuses now raises and stores
nothing:

```python
LazyCastedDict(int, int).setdefault('1', 'bad')
# 4.2.2: 'bad'
# 5.0:   ValueError: invalid literal for int() with base 10: 'bad'
```

A key that the key cast rejects with a `TypeError`, `ValueError` or
`ArithmeticError` counts as missing, so `'spam' in d` is `False` and
`d.get('spam')` is `None`, as in 4.2.2.

### `copy()` and `|` keep the class

`copy()` and `d | other` on a `CastedDict` or `LazyCastedDict` returned a
plain `dict` in 4.2.2, which no longer cast anything stored in it later. They
now return the class of `d`, with the same casts, and the items of `other`
are cast:

```python
d = LazyCastedDict(int, int)
d['1'] = '10'

type(d.copy()).__name__       # 4.2.2: 'dict'   5.0: 'LazyCastedDict'
type(d | {}).__name__         # 4.2.2: 'dict'   5.0: 'LazyCastedDict'
CastedDict(int, int) | {'1': '2'}
# 4.2.2: {'1': '2'}
# 5.0:   {1: 2}
{} | d
# 4.2.2: {1: '10'}
# 5.0:   {1: 10}
```

If you need a plain `dict` of the cast values, call `dict(d.items())`. Note
that `dict(d)` copies the stored values of a `LazyCastedDict` without casting
them, `{1: '10'}` for the dict above, in 4.2.2 and in 5.0.

### `LazyCastedDict` compares by the cast values

A `LazyCastedDict` now compares by the values a read returns, where 4.2.2
compared the raw stored values:

```python
d == {1: 10}      # 4.2.2: False   5.0: True
d == {1: '10'}    # 4.2.2: True    5.0: False
```

Because the comparison casts every value, a stored value that the cast
refuses raises there:

```python
d['2'] = 'spam'
d == {}
# 4.2.2: False
# 5.0:   ValueError: invalid literal for int() with base 10: 'spam'
```

### The constructors check the casts

A mapping passed where the key cast belongs used to be taken for the key cast
and fail later, or never:

```python
CastedDict({'a': 1})
# 4.2.2: {}
# 5.0:   TypeError: key_cast must be callable or None, got {'a': 1}
```

Pass the casts first and the data after them, as in
`CastedDict(None, None, {'a': 1})`.

### `SliceableDeque`

A slice of a bounded deque now keeps the bound, `pop` reads its index as an
integer and accepts the negative index of the first item, and an index that
is too large raises `IndexError`:

```python
from python_utils.containers import SliceableDeque

SliceableDeque(range(10), maxlen=5)[1:4].maxlen
# 4.2.2: None
# 5.0:   5

SliceableDeque([10, 20, 30]).pop(0.0)
# 4.2.2: 10
# 5.0:   TypeError: 'float' object cannot be interpreted as an integer

SliceableDeque([10, 20, 30]).pop(-3)
# 4.2.2: IndexError: Only index 0 and the last index (`N-1` or `-1`) are supported
# 5.0:   10

SliceableDeque([1])[2**70]
# 4.2.2: OverflowError: cannot fit 'int' into an index-sized integer
# 5.0:   IndexError: cannot fit 'int' into an index-sized integer
```

A comparison with a `set` or `frozenset` now counts the items, so a deque
with a duplicate is no longer equal to the set of its items:

```python
SliceableDeque([1, 1, 2]) == {1, 2}              # 4.2.2: True    5.0: False
SliceableDeque([1, 2]) == frozenset({1, 2})      # 4.2.2: False   5.0: True
```

A slice now reads the deque once. In 4.2.2 every item of a slice was looked
up by its position, which took time quadratic in the length:

```python
d = SliceableDeque(range(100_000))
d[:]
# 4.2.2: 109.4 ms
# 5.0:   0.4 ms
```

Those timings come from one machine and only show the growth: ten times the
items took about 120 times as long in 4.2.2.

### `UniqueList`

An `on_duplicate` policy that is not exactly `'ignore'` or `'raise'` was
accepted in 4.2.2 and gave a mix of both behaviours: with `'Raise'`,
`append` ignored a duplicate while a slice assignment raised for one. It now
raises when the list is made:

```python
from python_utils.containers import UniqueList

UniqueList(1, 2, on_duplicate='Raise')
# 4.2.2: [1, 2]
# 5.0:   ValueError: on_duplicate must be 'ignore' or 'raise', got 'Raise'
```

The membership of a `UniqueList` now stays in step with its items when a
write fails part of the way through, for instance when a sort key changes the
list:

```python
l = UniqueList(3, 1, 2)


def key(value):
    l.append(99)
    return value


l.sort(key=key)
# ValueError: list modified during sort, in both versions
list(l), 99 in l
# 4.2.2: ([1, 2, 3], True)
# 5.0:   ([1, 2, 3], False)

l.append(99)
list(l)
# 4.2.2: [1, 2, 3]
# 5.0:   [1, 2, 3, 99]
```

In 4.2.2, 99 stayed a member that the list did not hold, so the later
`append` was ignored.

### Error messages of the containers

The duplicate, cast and policy messages now write the value without calling
its `__str__` or `__repr__`, so a value whose `__repr__` raises no longer
replaces the `ValueError`. A string keeps the text of 4.2.2, as
`Duplicate value: spam`. Other values are written as their `repr`, where
4.2.2 used `str`:

```python
import datetime

l = UniqueList(datetime.date(2000, 1, 2), on_duplicate='raise')
l.append(datetime.date(2000, 1, 2))
# 4.2.2: ValueError: Duplicate value: 2000-01-02
# 5.0:   ValueError: Duplicate value: datetime.date(2000, 1, 2)
```

A text longer than 180 characters is cut and ends in `...`, and a set of
duplicates shows its first eight items:

```python
l = UniqueList(*range(20), on_duplicate='raise')
l.extend(range(12))
# 4.2.2: ValueError: Duplicate values: {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11}
# 5.0:   ValueError: Duplicate values: {0, 1, 2, 3, 4, 5, 6, 7, ...}
```

If a test compares the full message of a long value, update it.

### Subclasses with bases of their own

A subclass of these containers that adds a `dict`, `list` or `deque` base
after them, or that overrides `__len__`, `__getitem__`, `__iter__` or
`__new__`, may see changed results in slicing, `pop`, item assignment,
`copy` and `pickle`. The
[changelog](https://github.com/WoLpH/python-utils/blob/develop/CHANGELOG.md)
lists each case with its 4.2.2 and 5.0 outcome. A plain `CastedDict`,
`LazyCastedDict`, `SliceableDeque` or `UniqueList` pickles as it did in
4.2.2.

## Logger, terminal, import and exceptions

Changes from [PR 85](https://github.com/WoLpH/python-utils/pull/85) and
[PR 91](https://github.com/WoLpH/python-utils/pull/91).

### `Logged` combined with a built-in type

A class that mixes `Logged` or `Logurud` into `int`, `float`, `str`, `bytes`
or `tuple` used to swallow a value that the type rejects and return an empty
instance. It now raises the `TypeError` of the type:

```python
from python_utils.logger import Logged


class NI(Logged, int):
    pass


class NT(Logged, tuple):
    pass


NI([1])
# 4.2.2: 0
# 5.0:   TypeError: int() argument must be a string, a bytes-like object or a real number, not 'list'

NI(None)
# 4.2.2: 0
# 5.0:   TypeError: int() argument must be a string, a bytes-like object or a real number, not 'NoneType'

NT(5)
# 4.2.2: ()
# 5.0:   TypeError: 'int' object is not iterable
```

`NI(5)` still returns `5`. An argument that only your own `__init__` takes
reaches the native allocator as well, which refuses it:

```python
class Named(Logged, int):
    def __init__(self, value=0, name='spam'):
        self.name = name


Named(5, 'eggs')
# 4.2.2: 0, with the name 'eggs'
# 5.0:   TypeError: 'str' object cannot be interpreted as an integer
```

Give such a class a `__new__` that hands the allocator only the value. This
works on 4.2.2 and 5.0 alike:

```python
class Named(Logged, int):
    def __new__(cls, value=0, name='spam'):
        return super().__new__(cls, value)

    def __init__(self, value=0, name='spam'):
        self.name = name


Named(5, 'eggs')   # 5, with the name 'eggs'
```

(upgrading-logger-on-every-class)=

### A logger on every class from the first use

In 4.2.2 a `Logged` class got its logger when its first instance was made.
Before that, `A.info('x')` raised `AttributeError`, and a subclass showed the
logger of its parent until it had an instance of its own. In 5.0 a class has
its logger from the first use, on the class or on an instance:

```python
class A(Logged):
    pass


class B(A):
    pass


A.info('x')
# 4.2.2: AttributeError: type object 'A' has no attribute 'logger'
# 5.0:   logs 'x'

A()
B.logger.name
# 4.2.2: '__main__.A'
# 5.0:   '__main__.B'
```

A `logger` that you assign in a class body now wins for that class and its
subclasses at every moment. 4.2.2 replaced it with a default logger once a
subclass had an instance:

```python
import logging


class Parent(Logged):
    logger = logging.getLogger('custom')


class Child(Parent):
    pass


Child()
Child.logger.name
# 4.2.2: '__main__.Child'
# 5.0:   'custom'
```

A class whose module and name are empty no longer gets the root logger:

```python
type(' ', (Logged,), {'__module__': ''})().logger.name
# 4.2.2: 'root'
# 5.0:   'python_utils.logged.unnamed'
```

The default logger comes from the new class `DefaultLogger`, which
`Logged.__mro__` now shows:

```python
[c.__name__ for c in Logged.__mro__]
# 4.2.2: ['Logged', 'LoggerBase', 'ABC', 'object']
# 5.0:   ['Logged', 'LoggerBase', 'ABC', 'DefaultLogger', 'object']
```

If code walks the bases of a `Logged` class or compares its MRO, expect the
extra entry.

### `Logurud` translates `logging` arguments for `loguru`

The log methods of `Logurud` take the arguments of `logging`, but 4.2.2
passed several of them to `loguru` in a form it does not understand. 5.0
translates them. These results are the message, the extra fields, the level
name and whether a traceback was attached, as a `loguru` sink saw them:

```python
from python_utils.loguru import Logurud


class L(Logurud):
    pass


l = L()

l.info('pct %s', 5)
# 4.2.2: message 'pct %s'
# 5.0:   message 'pct 5'

l.info('spam', 5)
# 4.2.2: message 'spam'
# 5.0:   TypeError: not all arguments converted during string formatting

l.info('x', extra={'a': 1})
# 4.2.2: extra {'extra': {'a': 1}}
# 5.0:   extra {'a': 1}

l.log(logging.INFO, 'x')
# 4.2.2: level 'Level 20'
# 5.0:   level 'INFO'
```

Inside an `except` block, `exc_info` now does what it does for `logging`:

```python
l.info('x', exc_info=True)
# 4.2.2: no traceback attached
# 5.0:   traceback attached

l.exception('x', exc_info=False)
# 4.2.2: traceback attached
# 5.0:   no traceback attached
```

A message with a `{` is still formatted by `loguru`, so `l.info('{}', 5)` logs
`'5'` in both versions. Because `extra` no longer reaches `loguru` as a
keyword argument, a brace in a message with `extra` no longer breaks the
call:

```python
l.info('{', extra={'a': 1})
# 4.2.2: ValueError: The logging message could not be formatted with the provided arguments.
# 5.0:   message '{', extra {'a': 1}
```

`Logurud` classes have their logger from the first use as well, so
`L.info('x')` logs before the first `L()`, where 4.2.2 raised
`AttributeError`. A sink, filter or patcher that read
`record['extra']['extra']` needs to read `record['extra']` instead. For a call
with `%` arguments, `record['template']` is now `'{}'`. Code that passed
arguments a message does not use now gets the `TypeError` of the `%`
operator, so remove the stray arguments.

### `raise_exception`

`raise_exception` now refuses a class that cannot be raised when you call it,
where 4.2.2 returned a callable that failed when it fired:

```python
from python_utils import exceptions

exceptions.raise_exception(int, 5)
# 4.2.2: <function raise_exception.<locals>.raise_ at 0x...>
# 5.0:   TypeError: exception_class is not a BaseException subclass: <class 'int'>
```

The parameter is annotated `type[BaseException]` instead of
`type[Exception]`, so `mypy --strict` now accepts
`raise_exception(KeyboardInterrupt)`, which it rejected with 4.2.2 as an
incompatible argument type.

### `import_global`

A dotted name that does not end at a module now raises `ImportError`. 4.2.2
copied the methods of a class into your scope, or did nothing at all:

```python
from python_utils import import_

import_.import_global('collections.OrderedDict')
# 4.2.2: copies clear, copy, fromkeys, get, ... into the scope
# 5.0:   ImportError: collections.OrderedDict is not a module

import_.import_global('os.path.join')
# 4.2.2: copies nothing, raises nothing
# 5.0:   ImportError: os.path.join is not a module
```

`exceptions=ImportError` catches it like any other import error, and
`import_global` then returns the `ImportError`. Import the module and take
the attribute from it instead.

A few invalid arguments raise the documented error type now:

```python
import_.import_global(None)
# 4.2.2: AttributeError: 'NoneType' object has no attribute 'split'
# 5.0:   TypeError: name must be a str, got NoneType: None

import_.import_global('os', level=sys.maxsize)
# 4.2.2: OverflowError: Python int too large to convert to C int
# 5.0:   ValueError: level must be at most 2147483647, got 9223372036854775807

import_.import_global('os', level=-1.5)
# 4.2.2: imports os
# 5.0:   TypeError: level must be an int, got float: -1.5
```

(upgrading-terminal)=

### `get_terminal_size`

With standard output redirected, `get_terminal_size` now measures the
terminal on standard input or standard error. These results come from
`prog > file` in a terminal of 132 by 50:

```python
from python_utils import terminal

terminal.get_terminal_size()
# 4.2.2: (79, 24)
# 5.0:   (131, 50)
```

A width or height of zero or less is never returned. This result comes from a
process without a terminal, run with `COLUMNS=1 LINES=24`:

```python
terminal.get_terminal_size()
# 4.2.2: (0, 24)
# 5.0:   (1, 24)
```

`get_terminal_size` no longer imports `IPython` to look for a notebook. With
`IPython` installed and not yet loaded, a call left `IPython` in
`sys.modules` in 4.2.2 and does not in 5.0. Without `IPython` installed, a
call with `COLUMNS` and `LINES` set took 13.9 microseconds in 4.2.2 and 1.0
in 5.0, on one machine.

On a platform without the window size ioctl, such as Windows, the `tput`
fallback is started by its absolute path from the absolute directories of
`PATH`, never from the working directory, and is given one second to answer.
On Windows the console window is now measured including its last column and
row, and `CONOUT$` is measured when neither standard output nor standard
error is a console. These branches run in the test suite with stubbed
consoles and pipes. See {ref}`upgrading-known-limits` for Windows.

## Time, generators, aio and decorators

Changes from [PR 68](https://github.com/WoLpH/python-utils/pull/68),
[PR 83](https://github.com/WoLpH/python-utils/pull/83) and
[PR 90](https://github.com/WoLpH/python-utils/pull/90). The `format_time`
results below were run with `TZ=Europe/Amsterdam` on both versions, unless
the example says otherwise.

### `format_time` keeps the zone of an aware datetime

4.2.2 converted an aware `datetime` to the local time zone and dropped the
offset, so the same value printed differently on every machine. 5.0 writes it
on its own wall clock, with its offset:

```python
import datetime

from python_utils import time

utc = datetime.timezone.utc
time.format_time(datetime.datetime(2000, 1, 2, 3, 4, 5, 123456, tzinfo=utc))
# 4.2.2: '2000-01-02 04:04:05'
# 5.0:   '2000-01-02 03:04:05+00:00'

india = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
time.format_time(datetime.datetime(2000, 1, 2, 3, 45, tzinfo=india))
# 4.2.2: '2000-01-01 23:15:00'
# 5.0:   '2000-01-02 03:45:00+05:30'
```

If you relied on the conversion to local time, call `astimezone()` on the
value first. If you parse the output, allow for the offset at the end.

A naive datetime is still written without an offset, but it is now truncated
and written on the wall clock it shows, never moved through the local zone:

```python
time.format_time(datetime.datetime(2024, 3, 31, 2, 30))
# 4.2.2: '2024-03-31 03:30:00'
# 5.0:   '2024-03-31 02:30:00'

# With TZ=Asia/Kolkata
time.format_time(
    datetime.datetime(2024, 6, 15, 13, 45, 30), datetime.timedelta(hours=1)
)
# 4.2.2: '2024-06-15 13:30:00'
# 5.0:   '2024-06-15 13:00:00'

time.format_time(datetime.datetime(3000, 12, 31, 23, 59, 59, 999999))
# 4.2.2: '3001-01-01 00:00:00'
# 5.0:   '3000-12-31 23:59:59'
```

### `format_time` checks the precision

A precision that is not a positive `timedelta` raises before the value is
looked at:

```python
time.format_time(1.234, datetime.timedelta(0))
# 4.2.2: ZeroDivisionError: integer modulo by zero
# 5.0:   ValueError: precision must be positive, not datetime.timedelta(0)

time.format_time(1.234, datetime.timedelta(seconds=-1))
# 4.2.2: '0:00:02'
# 5.0:   ValueError: precision must be positive, not datetime.timedelta(days=-1, seconds=86399)

time.format_time(1.234, 1)
# 4.2.2: TypeError: unsupported operand type(s) for %: 'datetime.timedelta' and 'int'
# 5.0:   TypeError: precision must be a timedelta, not <class 'int'>: 1
```

### `timedelta_to_seconds` and `delta_to_seconds`

`timedelta_to_seconds` raises `TypeError` for a value that is not a
`timedelta`, and `delta_to_seconds` checks the real class of a value, so a
mock that claims to be an `int` is refused:

```python
import unittest.mock

time.timedelta_to_seconds(1)
# 4.2.2: AttributeError: 'int' object has no attribute 'seconds'
# 5.0:   TypeError: delta must be a timedelta, not <class 'int'>: 1

time.delta_to_seconds(unittest.mock.Mock(spec=int))
# 4.2.2: returns the Mock
# 5.0:   TypeError: Unknown type <class 'unittest.mock.Mock'>: <Mock object>
```

`delta_to_seconds(1)` still returns `1`.

### `batcher` and `abatcher` require a whole batch size

4.2.0 deprecated batch sizes below 1 and announced a `ValueError` for 5.0.
That `ValueError` is here, and it also covers sizes that are not whole
numbers, which 4.2.2 accepted and then never filled:

```python
from python_utils import generators

list(generators.batcher(range(5), 2.5))
# 4.2.2: [[0, 1, 2, 3, 4]]
# 5.0:   ValueError: batch_size must be an integer of at least 1: 2.5

list(generators.batcher(range(5), 0))
# 4.2.2: [[0, 1, 2, 3, 4]], with a DeprecationWarning
# 5.0:   ValueError: batch_size must be an integer of at least 1: 0

list(generators.batcher(range(5), '2'))
# 4.2.2: [[0, 1, 2, 3, 4]]
# 5.0:   TypeError: batch_size must be an integer of at least 1, not <class 'str'>: '2'
```

`2`, `2.0`, `True` and `Decimal(2)` are accepted and converted to `int`. The error is
raised when iteration begins, before the first item is read from the
source. If your code
passed a size below 1 to mean "everything in one batch", pass `None` to
`abatcher` with an interval, or collect the source with `list()`.

`abatcher` without a size and without an interval raised `AssertionError`,
which `python -O` drops. It now raises `ValueError`:

```python
import asyncio


async def source():
    for i in range(5):
        yield i


async def collect(batches):
    return [batch async for batch in batches]


asyncio.run(collect(generators.abatcher(source())))
# 4.2.2: AssertionError: Must specify either batch_size or interval
# 5.0:   ValueError: Must specify either batch_size or interval
```

The `interval` of `abatcher` is checked as well. A negative interval ignored
the size in 4.2.2, and an empty string counted as no interval:

```python
asyncio.run(collect(generators.abatcher(source(), 2, interval=-1)))
# 4.2.2: [[0], [1], [2], [3], [4]]
# 5.0:   ValueError: interval must not be negative: -1

asyncio.run(collect(generators.abatcher(source(), 2, interval='')))
# 4.2.2: [[0, 1], [2, 3], [4]]
# 5.0:   TypeError: Unknown type <class 'str'>: ''

asyncio.run(collect(generators.abatcher(source(), 2, interval=10**400)))
# 4.2.2: OverflowError: int too large to convert to float
# 5.0:   [[0, 1], [2, 3], [4]]
```

An interval of `None`, `0` or `timedelta(0)` still means no interval.

### Closing an `abatcher` early

Closing an `abatcher` early cancels the request it has pending on the source.
A source that catches that cancellation and keeps waiting held the close up
forever in 4.2.2. In 5.0 the close gives up after five seconds:

```python
async def stubborn():
    yield 1
    while True:
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            pass


async def main():
    batches = generators.abatcher(stubborn(), 2, interval=0.1)
    await batches.__anext__()
    await batches.aclose()
    # 4.2.2: still waiting after 15 seconds, when the run was stopped
    # 5.0:   returns after 5 seconds
```

To close a batcher at the end of a block, wrap it in `contextlib.aclosing`:

```python
import contextlib


async def first_batch():
    async with contextlib.aclosing(generators.abatcher(source(), 2)) as batches:
        async for batch in batches:
            return batch


asyncio.run(first_batch())   # [0, 1], and the batcher is closed
```

### `timeout_generator` and `aio_timeout_generator`

Both generators now check their arguments when the first item is requested,
and give the same result. A negative or nan `interval` or `maximum_interval`,
a negative, nan or infinite `interval_multiplier` and a nan `timeout` raise
`ValueError`. In 4.2.2 the synchronous generator failed in `time.sleep`, the
asynchronous one ran without sleeping, and a nan timeout never ended:

```python
for _ in time.timeout_generator(0.5, -1):
    pass
# 4.2.2: ValueError: sleep length must be non-negative, after the first item
# 5.0:   ValueError: interval must not be negative: -1

# aio_timeout_generator(0.5, -1)
# 4.2.2: 17976 items in half a second, without sleeping
# 5.0:   ValueError: interval must not be negative: -1

# timeout_generator(float('nan'), 0.01)
# 4.2.2: still yielding after 2 seconds, when the run was stopped
# 5.0:   ValueError: timeout must not be nan

# timeout_generator(0.5, 0.01, maximum_interval=-1)
# 4.2.2: ValueError: sleep length must be non-negative
# 5.0:   ValueError: maximum_interval must not be negative: -1

# timeout_generator(0.5, 0.01, interval_multiplier=-1)
# 4.2.2: ValueError: sleep length must be non-negative
# 5.0:   ValueError: interval_multiplier must be finite and not negative: -1
```

A sleep longer than `2**31 - 1` seconds, an infinite one included, becomes a
sleep until the timeout, where 4.2.2 raised `OverflowError`:

```python
# Seconds after the start at which each item arrived
# timeout_generator(0.5, float('inf'))
# 4.2.2: OverflowError: timestamp out of range for platform time_t
# 5.0:   [0.0, 0.5]
```

### `aio_generator_timeout_detector`

A `total_timeout` of zero now means no timeout, as a `timeout` of zero already
did, and nan raises `ValueError`:

```python
asyncio.run(collect(time.aio_generator_timeout_detector(source(), total_timeout=0)))
# 4.2.2: TimeoutError: Total timeout reached
# 5.0:   [0, 1, 2, 3, 4]

async def slow_source():
    for i in range(5):
        await asyncio.sleep(0.01)
        yield i


asyncio.run(collect(time.aio_generator_timeout_detector(slow_source(), timeout=float('nan'))))
# 4.2.2: TimeoutError
# 5.0:   ValueError: timeout must not be nan
```

Negative timeouts still fire at once.

### `acount` with floats

A float count used to add the step again and again, so rounding errors piled
up and a `stop` could be missed, or reached one value late. 5.0 computes each
value as `start + index * step`, rounded once:

```python
from python_utils import aio


async def take(counter, n):
    values = []
    async for value in counter:
        values.append(value)
        if len(values) >= n:
            break
    return values


asyncio.run(take(aio.acount(0, 0.1, stop=1.0), 20))
# 4.2.2: [0, 0.1, 0.2, 0.30000000000000004, 0.4, 0.5, 0.6, 0.7,
#         0.7999999999999999, 0.8999999999999999, 0.9999999999999999]
# 5.0:   [0, 0.1, 0.2, 0.30000000000000004, 0.4, 0.5, 0.6000000000000001,
#         0.7000000000000001, 0.8, 0.9]

asyncio.run(take(aio.acount(1e16, 1, stop=1e16 + 4), 5))
# 4.2.2: [1e+16, 1e+16, 1e+16, 1e+16, 1e+16], still counting after 1 second
# 5.0:   [1e+16, 1e+16, 1.0000000000000002e+16]
```

The 5.0 list for `acount(0, 0.1, stop=1.0)` equals
`[i * 0.1 for i in range(10)]`.

A count with a `stop` that can never be reached now raises `ValueError`
instead of running forever:

```python
asyncio.run(take(aio.acount(0, 0, stop=3), 5))
# 4.2.2: [0, 0, 0, 0, 0], still counting after 1 second
# 5.0:   ValueError: step must not be zero when stop is given: 0
```

Int counts are unchanged: `acount(0, 1, stop=3)` gives `0`, `1` and `2` in
both versions.

### `sample` and `listify`

`sample` takes a fraction between 0 and 1 and now checks it when you decorate
the function. 4.2.2 let every call through for `sample(50)` and failed on the
first call for `sample('0.5')`:

```python
from python_utils import decorators

decorators.sample(50)
# 4.2.2: a decorator that let 100 of 100 calls through
# 5.0:   ValueError: sample_rate must be a fraction between 0 and 1: 50

decorators.sample('0.5')
# 4.2.2: a decorator whose first call raised
#        TypeError: '<' not supported between instances of 'float' and 'str'
# 5.0:   TypeError: sample_rate must be a number between 0 and 1, not <class 'str'>: '0.5'
```

Use `sample(0.5)` for half of the calls.

`listify` now passes an empty tuple to its `collection` when the function
returns `None`:

```python
@decorators.listify(collection=str)
def nothing():
    return None


nothing()
# 4.2.2: '<tuple_iterator object at 0x...>'
# 5.0:   '()'
```

## Error messages

Across the package, an error message now writes the value it reports without
running code of that value. A `__repr__` that raised in 4.2.2 replaced the
error that was being reported. In 5.0 such a value is written as
`<ClassName object>`:

```python
class Spam:
    def __repr__(self):
        raise RuntimeError('repr failed')


converters.to_int('abc', regexp=Spam())
# 4.2.2: RuntimeError: repr failed
# 5.0:   TypeError: unknown argument for regexp parameter: <Spam object>
```

An int of more digits than CPython writes by default is described by its size,
where 4.2.2 raised the `ValueError` about the digit limit:

```python
converters.remap(1, 10**5000, 10**5000, 0, 1)
# 4.2.2: ValueError: Exceeds the limit (4300 digits) for integer string conversion ...
# 5.0:   ValueError: Input range (<int of 16610 bits> to <int of 16610 bits>) is empty
```

The 4.2.2 message is shortened here. It goes on to name
`sys.set_int_max_str_digits()`.

A function in a message is written by its class as well:

```python
@decorators.listify(allow_empty=False)
def nothing():
    return None


nothing()
# 4.2.2: TypeError: <function nothing at 0x...> returned `None` and `allow_empty` is `False`
# 5.0:   TypeError: <function object> returned `None` and `allow_empty` is `False`
```

If a test matches on the full text of one of these messages, match the
exception type and the start of the message instead.

(upgrading-known-limits)=

## Known limits

These are known differences or open items in 5.0.

### `super()` on a class that mixes in a logger

On a class that mixes `Logged` or `Logurud` into a class with a descriptor of
its own, `super().name` returns an instance attribute of that name, where
4.2.2 bound the method of the next class. `super()` and a direct read reach
the copied descriptor in the same way, so the copy cannot tell them apart:

```python
from python_utils.logger import Logged
from python_utils.loguru import Logurud


class Mid(Logged):
    @property
    def info(self):
        return 'mid property'


class Both(Logurud, Mid):
    pass


class Other(Mid):
    def info(self, msg):
        return ('Other.info', msg)


class Child(Both, Other):
    pass


child = Child()
vars(child)['info'] = 'instance value'
found = super(Child, child).info
found('spam') if callable(found) else found
# 4.2.2: ('Other.info', 'spam')
# 5.0:   'instance value'
```

### Performance

Most calls cost about what they cost in 4.2.2, and a few are much cheaper:
`get_terminal_size` takes about a tenth of the time because it reads the
environment and the terminal once, `remap` of plain numbers takes about 0.4
times as long, and `to_int` about 0.75 times. The calls that stayed slower
pay for a check that 4.2.2 did not make. The table holds the median of nine
rounds on CPython 3.13, as a ratio to 4.2.2, measured on a machine with
other load on it, which slowed both versions alike:

| Call | 4.2.2 | 5.0 |
|---|---:|---:|
| `Logurud.info('spam')` with no sink | 171 ns | 2.1x |
| `Logurud.info('spam', extra=...)` with no sink | 246 ns | 2.9x |
| `Logurud.log(20, 'spam')` with no sink | 173 ns | 2.3x |
| `Logged.info('spam')` below the level | 291 ns | 1.3x |
| Creating a `Logged` subclass | 2.5 us | 1.3x |
| `import_global('os.path', ...)` | 2.6 us | 1.2x |
| `raise_exception(ValueError)` | 111 ns | 1.2x |
| `LazyCastedDict[key]` | 111 ns | 1.07x |
| `scale_1024(123456789, 1)` | 122 ns | 1.02x |
| `remap` of an `IntEnum` | 444 ns | 1.03x |

A `Logurud` call that no sink takes is slower because 5.0 translates the
`logging` style call and checks `extra` before `loguru` drops it. A call
that reaches a sink spends most of its time in `loguru` itself, so the
difference is smaller there: `Logurud.info('spam %s', 'eggs')` with one sink
costs 4.5 us in 4.2.2 and 1.35 times as much in 5.0. `import_global` checks
the type of every name before it writes the scope.

Constructing an instance of a `Logged` or `Logurud` class whose next
`__new__` is a Python method that takes no arguments is slower: 1.6 times
with an `__init__` of its own, 2.7 times with an inherited `__init__` and
1.8 times with a `staticmethod` as `__init__`. 5.0 passes the constructor
arguments on to that `__new__`, which a class like `int` needs, and calls it
again without them when it rejects them, so this case pays for one
`TypeError`. 4.2.2 never passed the arguments on.

### `format_time` under freezegun

Under `freezegun`, a plain datetime made before a freeze and formatted during
it is written with its own wall clock, where 4.2.2 shifted it by the local UTC
offset. With `TZ=Europe/Amsterdam`:

```python
import datetime

import freezegun

from python_utils import time

value = datetime.datetime(2024, 6, 15, 13, 45, 30)
with freezegun.freeze_time('2020-01-01 12:00:00'):
    time.format_time(value)
# 4.2.2: '2024-06-15 11:45:30'
# 5.0:   '2024-06-15 13:45:30'
```

Outside the freeze both versions write `'2024-06-15 13:45:30'`.

### Windows

The Windows pipe reader peek in `terminal` has not run on native Windows,
because CI has no Windows runner. The Windows console measurement described
under {ref}`get_terminal_size <upgrading-terminal>` runs in the test suite with a
stubbed console buffer only.
