# 🔢 Conversions & formatting

Forgiving converters and human-friendly formatters for the messy, real-world data
you get from users, files and APIs.

## Numbers out of strings

`to_int` and `to_float` return a `default` (itself `0` by default) when the
conversion raises one of the errors in `exception`, which are `ValueError`,
`TypeError` and `OverflowError` unless you pass your own tuple. Any other error
of the conversion, such as one from the `__int__` of your own class, is raised
as it is, and so is the `TypeError` for a `regexp` that is no pattern, which
is checked before anything is converted. Opt into regexp extraction to pull
the first number out of surrounding text:

```python
from python_utils import converters

converters.to_int('abc')                    # 0
converters.to_int('spam15eggs', regexp=True) # 15
converters.to_int('nope', default=-1)        # -1

converters.to_float('pi is 3.14', regexp=True)  # 3.14

converters.to_int('abc', exception=(TypeError,))
# ValueError: invalid literal for int() with base 10: 'abc'
converters.to_int('abc', regexp=123)
# TypeError: unknown argument for regexp parameter: 123
```

`regexp=True` uses a sensible built-in pattern; pass your own `str` or compiled
`re.Pattern` for full control. With capture groups in the pattern, `to_int`
reads the last group and `to_float` the first. Both read the whole match when
the pattern has no groups, or when the group they would read took no part in
the match:

```python
converters.to_int('a1b2', regexp=r'(\d)\D(\d)')         # 2
converters.to_float('a1b2', regexp=r'(\d)\D(\d)')       # 1.0
converters.to_int('12', regexp=r'(\d+)|(a)')            # 12
converters.to_float('12', regexp=r'(a)?\d+')            # 12.0
```

A string in which the pattern finds nothing gives the `default`, even when the
string as a whole is a number. That holds for `str` and `bytes`. Other input
that a `bytes` pattern can search, such as a `bytearray`, is converted as a
whole when the pattern is not in it, as in 4.2.2. An empty `str` or
`bytes` that the pattern cannot search, such as `b''` with a pattern of
text, is converted as it is by `to_int`, as in 4.2.2. The search itself
decides that by raising `TypeError`: it is called once on an empty `str`
or `bytes`, so a search object of your own that accepts `bytes` is asked,
whatever its `pattern` attribute says. That holds whenever the search object
is truthy. A pattern string, `''` included, is compiled first, and a compiled
pattern always is, so `regexp=''` searches. Other empty input, such as `None`
or an empty `bytearray`, and any input with a search object of your own whose
`bool()` is false are converted without a search, as in 4.2.2. `to_float` has no such
fall-through: the `TypeError` of the search is handled by the `exception`
tuple like any other error, also as in 4.2.2:

```python
converters.to_int(b'', default=9, exception=(ValueError,), regexp=True)
# 9
converters.to_float(b'', default=9, exception=(ValueError,), regexp=True)
# TypeError: cannot use a string pattern on a bytes-like object
```

## Text and bytes

`to_str` and `to_unicode` normalise between `str` and `bytes` with configurable
encoding and error handling. A `bytearray` or `memoryview` is read as the bytes
it holds:

```python
from python_utils import converters

converters.to_unicode(b'a')   # 'a'
converters.to_str('a')        # b'a'
```

## `scale_1024` — human-readable sizes

Scale a number by powers of 1024 and get back both the scaled value and the
power, ready to index into a list of prefixes (`['', 'Ki', 'Mi', ...]`):

```python
from python_utils import converters

converters.scale_1024(1, 3)       # (1.0, 0)   -> 1 B
converters.scale_1024(2048, 3)    # (2.0, 1)   -> 2 KiB
converters.scale_1024(-2048, 3)   # (-2.0, 1)  -> -2 KiB
converters.scale_1024(2048, 3.0)
# TypeError: n_prefixes must be an integer, got 3.0
```

`n_prefixes` is the number of prefixes that you have, so it has to be an
integer: a `float` or text raises `TypeError` instead of being rounded.

A number that is no `numbers.Integral` and too large for a `float`, such
as a `Decimal` or `Fraction` beyond the float range, counts as infinity
with its sign, and infinity takes the largest prefix. A number with
`__index__` gets its sign from the int it stands for, anything else from
`<=`. An `int` or other `numbers.Integral` is divided by the power of 1024
exactly before it becomes a `float`, so it scales without that rounding,
and one whose quotient is still beyond the float range raises
`OverflowError`, as in 4.2.2:

```python
converters.scale_1024(2**1024, 200)   # (16.0, 102)
converters.scale_1024(2**2000, 9)
# OverflowError: integer division result too large for a float
```
 A subclass of `Decimal`
is read as the plain `Decimal` it holds, so its own `is_nan` and `__float__`
are not called.

## `remap` — move a value between ranges

Linearly remap a value from one range to another. Pass a `decimal.Decimal`
anywhere and the whole computation is done in `Decimal` to avoid floating-point
error; otherwise it follows Python's usual `int`/`float` promotion, where any
real number that is not an integer (a `float`, a `fractions.Fraction`, a numpy
float scalar) selects `float`:

```python
import decimal
from python_utils import converters

converters.remap(500, 0, 1000, 0, 100)                # 50
converters.remap(46.0, 0.0, 100.0, -80.0, 10.0)       # -38.6  (46% volume -> dB)
converters.remap(decimal.Decimal('250.0'), 0.0, 1000.0, 0.0, 100.0)
# Decimal('25.0')
```

A subclass of `Fraction` is read once, as the plain Fraction of its
`numerator` and `denominator`, and `remap` compares and converts that plain
Fraction from then on, so its own `__eq__` or `__float__` is not called.
On the `Decimal` path a subclass of `int`, `float`, `str`, `tuple` or `list`
is read by the value it holds, on PyPy as on CPython, so its own conversion
and sequence methods are not called either.

On the `Decimal` path an intermediate value may leave the exponent range of
the current decimal context, as long as the result fits in it. That recovery
runs when an operation overflows, or when one before the quotient underflows:
the conversion of a `Fraction`, a range, the offset or the product. A quotient
or a sum with `new_min` that underflows is rounded in the context as in 4.2.2,
so such a call keeps its 4.2.2 result, flags and exceptions. When the
numbers lie close enough together in their exponents, so that the exact
computation needs at most four digits per digit of the precision plus 100
(on PyPy also no more than `sys.get_int_max_str_digits()`), such a call is
computed exactly and the result is rounded once in the current context.
Numbers further apart are computed in the widest exponent range at the
precision of the context instead, rounding every operation, which can round
a subnormal result twice. The bound keeps a crafted operand from forcing a
computation with millions of digits. That works while every intermediate value
of the 4.2.2 arithmetic fits the widest exponent range that `decimal` has,
`decimal.MAX_EMAX` and `decimal.MIN_EMIN`. An intermediate value beyond
it signals `decimal.Overflow` or `decimal.Underflow` in the current context,
even when the result itself would fit. The exact computation also multiplies
`new_min` by the input range, which 4.2.2 does not. It scales that product by
a power of ten, so it has no such limit.

## `camel_to_underscore` & `apply_recursive`

Convert CamelCase to snake_case, and apply any string transform to every key of a
(possibly nested) `dict`, including the dicts inside its lists and tuples:

```python
from python_utils import formatters

formatters.camel_to_underscore('SpamEggsAndBacon')   # 'spam_eggs_and_bacon'

formatters.apply_recursive(
    formatters.camel_to_underscore,
    {'SpamEggs': {'FooBar': 1}},
)                                                    # {'spam_eggs': {'foo_bar': 1}}

def prefix(key: str, prefix: str = '') -> str:
    return prefix + key

formatters.apply_recursive(prefix, {'spam': {'eggs': 1}}, prefix='x_')
# {'x_spam': {'x_eggs': 1}}

formatters.apply_recursive(str.lower, {'Spam': 1, 'spam': 2})
# ValueError: keys 'Spam' and 'spam' both convert to 'spam'
```

Extra keyword arguments of `apply_recursive` are passed on to the function
with every key. Two keys of one dict that convert to the same key raise
`ValueError`, instead of one value silently replacing the other. The message
names both keys when the earlier one can be told without running code of
yours. When it cannot, for instance because earlier keys that hold the same
value converted to a `str` subclass or to a number, it names the later key and
the key it converts to.

## Error messages

The error messages of these functions write the value they are about without
running code of yours, so a broken `__repr__` cannot replace the error being
reported. Builtin numbers, text and bytes look as their `repr` writes them, a
`Decimal`, a `Fraction` and the `datetime` types are written from their
stored fields, and a list, tuple or dict is written item by item, at most two
levels deep, eight items per level and 200 characters in all, with `...` for
the rest and for an item that would not fit. A subclass of `str` is written
as `str.__repr__` writes it, and anything else as `<QualName object>`. The
checks that end in such an error read the class of the value and the
namespaces of its bases, so a `__class__` property or the `__getattr__` of a
metaclass is not called either:

```python
converters.to_int('abc', regexp=spam)
# TypeError: unknown argument for regexp parameter: <Spam object>
```

On PyPy, whose `decimal` is written in Python, a `Decimal` is formatted from
its four stored fields without asking the current context, and one with an
exponent of more than six digits, or with more digits than
`sys.get_int_max_str_digits()` allows, is written as `<Decimal object>`.

## `timesince` & `format_time`

`timesince` gives a Django-style "time ago" string; `format_time` renders
timedeltas, datetimes, dates and raw seconds uniformly:

```python
import datetime
from python_utils import formatters, time

now = datetime.datetime.now()
formatters.timesince(now - datetime.timedelta(seconds=61))   # '1 minute and 1 second ago'

time.format_time(1)                                          # '0:00:01'
time.format_time(datetime.timedelta(seconds=3661))           # '1:01:01'
time.format_time(datetime.datetime(2000, 1, 2, 3, 4, 5))     # '2000-01-02 03:04:05'
time.format_time(None)                                       # '--:--:--'

formatters.timesince(datetime.timedelta(days=360))           # '11 months and 4 weeks ago'
```

`timesince` counts a year as 365 days and a month as 30 days. Twelve months
of 30 days are 5 days short of a year, so inside a year the months stop at
eleven and the days that are left go to the weeks and days.

For timezone-aware datetimes, `timesince` counts elapsed time across daylight
saving transitions. Naive datetimes are compared with the current local time.

`format_time` truncates a datetime to its `precision` on the wall clock the
datetime shows, so the local time zone plays no part. An aware datetime keeps
its offset: `format_time(datetime.datetime(2000, 1, 2, 3, 4, 5,
tzinfo=datetime.timezone.utc))` gives `'2000-01-02 03:04:05+00:00'`. That
offset is the one of the input, also where the truncated wall time lies on the
other side of a daylight saving transition.

The `precision` of `format_time` must be a positive `timedelta`, and it is
checked first, before the value to format is looked at. A precision of another
type raises `TypeError`, so `format_time(None, 1)` raises where 4.2.2 returned
`'--:--:--'`. A precision of zero or below raises `ValueError`, where 4.2.2
raised `ZeroDivisionError` for zero and rounded up for a negative one:
`format_time(1.234, datetime.timedelta(seconds=-1))` returned `'0:00:02'`.

See the {doc}`API reference <../python_utils>` for every parameter.
