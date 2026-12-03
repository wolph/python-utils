# Changelog

## Unreleased

- Keep finite results in `remap` when an intermediate float product overflows
  or rounds to zero, contributed by @fbirds5230 in PR #81. Mapping `1e200` or
  `1e-200` from a range back to itself now returns the original value instead
  of infinity or zero, and `remap(1e-200, 0.0, 1e-200, 1e-200, 2e-200)`
  returns `2e-200` where 4.2.2 returned `new_min`. Code that checked for an
  `inf` result to detect overflow needs to check the inputs instead. Those
  inputs are computed with `fractions.Fraction`, which `remap` imports on the
  first such call. Ordinary float rounding, integer floor division and
  Decimal arithmetic are unchanged.

### Special values in time, generators, aio and decorators

- Format an aware datetime in `format_time` on its own wall clock, with its
  offset, as PR #68 proposed. 4.2.2 converted it to the local time zone and
  dropped the offset. `format_time(datetime.datetime(2000, 1, 2, 3, 4, 5,
  123456, tzinfo=datetime.timezone.utc))` returned the local wall clock,
  `'2000-01-02 04:04:05'` with `TZ=Europe/Amsterdam`, and now returns
  `'2000-01-02 03:04:05+00:00'` in every zone.
  `format_time(datetime.datetime.min.replace(tzinfo=datetime.timezone.utc))`
  returned `'9999-12-31 23:59:59.999999'` and now returns
  `'0001-01-01 00:00:00+00:00'`. Both occurrences of a repeated hour keep
  their own offset: for 02:45 on 2024-10-27 in `Europe/Amsterdam` a precision
  of one hour gives `'2024-10-27 02:00:00+02:00'` with `fold=0` and
  `'2024-10-27 02:00:00+01:00'` with `fold=1`. The offset is the UTC
  offset of the input, also where the truncated wall time falls in a gap
  or a repeated hour of its zone or before a transition: 03:30 on
  2024-10-27 in `Europe/Amsterdam`, which is `+01:00`, gives
  `'2024-10-27 00:00:00+01:00'` for a precision of one day, and so the
  result keeps the offset that the input was written with. A naive
  datetime is still written without an offset. Its truncation changed
  separately, as the entry on naive datetimes below describes.
  One whose `tzinfo` gives no offset raised
  `TypeError` in 4.2.2 and is now written from its wall clock without an
  offset. One with a fixed offset is no longer converted either: under
  `TZ=UTC`, `format_time(datetime.datetime(2000, 1, 2, 3, 45,
  tzinfo=datetime.timezone(datetime.timedelta(hours=5, minutes=30))))`
  returned `'2000-01-01 22:15:00'` in 4.2.2 and now returns
  `'2000-01-02 03:45:00+05:30'`. Code that relied on the conversion to
  local time needs to call `astimezone()` first. A `datetime`
  subclass goes through the same arithmetic, so `format_time` no longer
  calls `timestamp()` or `fromtimestamp()` and an error from the operators
  of the subclass is raised unchanged. That includes a result before the
  first datetime: `datetime.datetime.min` is only returned where the
  subtraction of `datetime.datetime` itself would run. The wall clock is
  read from the fields the datetime stores, as that subtraction reads
  them, and not from the `replace(tzinfo=None)` of a subclass. Where the
  subtraction of `datetime.datetime` made the result, the zone and `fold`
  of the input are put back with its `replace` as well. A subclass with a
  subtraction of its own, such as `pandas.Timestamp`, still has it called,
  so its error is raised, but the result is written from the truncated
  wall clock, as `datetime.datetime` counts it. 4.2.2 wrote
  `'2024-06-15 13:45:30'` for
  `pandas.Timestamp('2024-06-15 13:45:30.123456789')` and so does 5.0: the
  nanoseconds the `Timestamp` keeps past the fields are not written, and
  its count in absolute time does not move an aware result across a
  transition of its zone. `pandas.NaT`, whose subtraction gives itself
  back, is written as `'NaT'`, where 4.2.2 raised `ValueError`.
- Reject a precision in `format_time` that is not a positive `timedelta`,
  before the timestamp is looked at. `format_time(1.234,
  datetime.timedelta(0))` raised `ZeroDivisionError` in 4.2.2 and now raises
  `ValueError: precision must be positive`. `format_time(1.234,
  datetime.timedelta(seconds=-1))` returned `'0:00:02'`, a value rounded up,
  and now raises the same `ValueError`. A precision of another type, such as
  `format_time(1.234, 1)`, raised `TypeError` for a number and nothing at
  all for `format_time(None, 1)`, and now always raises `TypeError`.
  `format_time(datetime.timedelta.min, datetime.timedelta(days=7))` raised
  `OverflowError` and now returns `'-999999999 days, 0:00:00'`, the smallest
  timedelta. That value is only returned where the subtraction of
  `datetime.timedelta` itself would run. A `timedelta` subclass with a `-`
  of its own, or a remainder whose own reflected `-` Python asks first, is
  subtracted as in 4.2.2, and an `OverflowError` that it or the `%` of the
  subclass raises is still passed on. Both checks compare the plain values
  of a subclass and never call its ordering, so `format_time` still asks a
  `timedelta` subclass for `%` and `-` only. One
  whose `<` raises `TypeError` or always returns `True` formats
  `seconds=1` as `'0:00:01'`, as in 4.2.2, and a precision subclass is
  positive or not by its value, whatever its `<=` returns.
- Read an int that is too large for a float as infinity wherever a duration
  is expected. All four calls raised `OverflowError: int too large to convert
  to float` in 4.2.2 and now do what `float('inf')` does in the same place:
  `timeout_generator(100, 10**400, maximum_interval=1)` sleeps `1` each
  round, `timeout_generator(10**400, 0.01)` runs without a deadline,
  `abatcher(source, 2, interval=10**400)` batches by size alone and flushes
  the rest when the source ends, and `aio_generator_timeout_detector(source,
  timeout=10**400)` or `total_timeout=10**400` never times out. For an
  infinite `interval` in `abatcher` and an infinite `timeout` in the detector
  the wait is now started without a timer. The detector awaits its source in
  the task of the consumer then, exactly as it does without a timeout. With
  `timeout=float('inf')` 4.2.2 went through `asyncio.wait_for`, which runs
  the source in a task of its own on Python 3.10 and 3.11, so a
  `contextvars.ContextVar` that the source sets is now set for the consumer
  as well on those versions.
- Check the interval arguments of `timeout_generator` and
  `aio_timeout_generator` when the first item is requested, with the same
  result in both. A negative or nan `interval` or `maximum_interval` and a
  negative, nan or infinite `interval_multiplier` raise `ValueError`. In
  4.2.2 `timeout_generator(0.5, -1)` yielded one item and then raised the
  `ValueError` of the platform's `time.sleep`, while
  `aio_timeout_generator(0.5, -1)` ran without sleeping at all, and
  `aio_timeout_generator(0.5, float('inf'))` never stopped. The
  `interval_multiplier` is converted to a float when it is checked. A
  finite one beyond the float range counts as infinite:
  `timeout_generator(100, 0.01, interval_multiplier=fractions.Fraction(
  10**400))` raised `OverflowError` after its first sleep in 4.2.2 and now
  raises the `ValueError` before the first item. So does a multiplier
  whose type has an `__index__` beyond the float range and no `__float__`,
  with the sign of its index. A `decimal.Decimal`
  multiplier raised `TypeError` after the first sleep and is now used as
  its float. A multiplier whose type has neither `__float__` nor
  `__index__`, such as text or a buffer like `memoryview(b'2')`, raises
  `TypeError` before the first item, where 4.2.2 yielded one or two items
  before the multiplication raised it. Whether a multiplier is negative is decided by the number
  itself, so `interval_multiplier=fractions.Fraction(-1, 10**400)`, whose
  float is `-0.0`, raises the `ValueError` as well. A multiplier of zero
  stays accepted, `-0.0` included. The type is checked first, so a complex
  multiplier always raises the `TypeError`, also
  `complex(float('nan'), 0)`, which raised the `ValueError` for nan in
  earlier 5.0 work. The number is then read once, by the value it stores,
  and every check uses that value: a subclass of `float`, `int`, `Decimal`
  or `Fraction` is never asked for its own comparisons, `__bool__` or
  `__float__`, so a float subclass holding `2.0` whose `<` always says
  `True` doubles the interval as `2.0` does.
- Never sleep more than `2**31 - 1` seconds in `timeout_generator` and
  `aio_timeout_generator`. A longer sleep, an infinite one included,
  becomes a sleep until the timeout. `timeout_generator(0.5, float('inf'))`
  raised `OverflowError: timestamp out of range for platform time_t` after
  the first item in 4.2.2 and now yields two items, half a second apart.
  `timeout_generator(100, 0.01, interval_multiplier=1e308)` raised the same
  `OverflowError` on its second sleep and now sleeps `0.01`, then until the
  100 seconds are over, and ends. Without a finite `timeout` there is
  nothing to sleep until, so `timeout_generator(float('inf'),
  float('inf'))` raises `ValueError` when that sleep is due. A sleep of up
  to `2**31 - 1` seconds is slept in full and is not shortened to the
  timeout.
- Never ask the sleep function for more than `2**22` seconds, about 48
  days, in one request in `timeout_generator` and `aio_timeout_generator`.
  A longer sleep is requested in consecutive pieces of at most that length,
  and so is the sleep until the timeout. `timeout_generator(100,
  5_000_000)` passed `5000000` to `time.sleep` in 4.2.2, which raises
  `OverflowError` on Windows before Python 3.11, and now requests `4194304`
  and then `805696` seconds. A sleep of up to `2**22` seconds is one
  request, as it was.
- Read a `total_timeout` of zero in `aio_generator_timeout_detector` as "no
  timeout", the way `timeout` already reads it.
  `aio_generator_timeout_detector(source, total_timeout=0)` raised
  `TimeoutError: Total timeout reached` before the first item in 4.2.2 and
  now yields every item. nan raises `ValueError` for both parameters when
  the first item is requested. In 4.2.2 `timeout=float('nan')` raised
  `TimeoutError` at once and `total_timeout=float('nan')` never fired.
  Negative timeouts still fire at once.
- Reject a negative or nan `interval` in `abatcher` with `ValueError`, when
  iteration begins and before the source is consumed. `abatcher(source, 2,
  interval=-1)` ignored the size in 4.2.2, returned `[[0], [1], [2], [3],
  [4]]` for five items and called `asyncio.wait` in a busy loop while the
  source was idle. `interval=float('nan')` gave the same batches. An
  interval of `None`, `0` or `timedelta(0)` still means no interval.
  Every other interval is checked as well, also one that is as false as
  zero: `abatcher(source, 2, interval='')` returned `[[0, 1], [2, 3],
  [4]]` for five items in 4.2.2, as if there was no interval, and now
  raises the `TypeError` that `interval='a'` raised already. The same
  holds for `[]`, `b''`, `()`, `{}`, `set()`, `Decimal(0)`,
  `Fraction(0)` and `0j`, none of which is a type that an interval can
  have.
- End an `acount` of floats that has a reachable `stop`. When one of
  `start` and `step` is a float and the other an int, a float or a
  `Fraction`, the value at `index` is now the exact `start + index * step`,
  rounded to a float once, where 4.2.2 added the step again and again. A
  float next to a complex number, as in `acount(0.5, 1j)`, still adds the
  step again and again, and so does an int or `Fraction` subclass with
  arithmetic of its own, as in 4.2.2. The arithmetic that a float subclass
  defines does not keep it from the formula when the other argument
  qualifies. A count of ints still adds the step again and again, so
  `acount(3, -1, stop=-float('inf'))` never ends, as in 4.2.2. `acount(1e16, 1,
  stop=1e16 + 4)` yielded `1e16` forever in 4.2.2, because adding `1` to
  that float changes nothing, and now yields `1e16`, `1e16` and
  `1.0000000000000002e16` and ends. The first value is `start` as it was
  passed in, as in 4.2.2 and `itertools.count`, and the values after it are
  floats, so `acount(0, 0.5, stop=1)` gives the int `0` and then `0.5`. No
  intermediate value overflows: `acount(-1e308, 1e308,
  stop=1.6e308)` yields `-1e308`, `0.0` and `1e308`. A `Fraction` next to a
  float is part of the same float count, so `acount(-1e308,
  Fraction.from_float(1e308), stop=1.6e308)` yields the same three values
  and `acount(Fraction(1, 2), 0.25, stop=1)` yields `Fraction(1, 2)` and
  then the float `0.75`. A value beyond the
  float range ends a count with a `stop` and raises `OverflowError` without
  one, where `acount(1e308, 1e308)` yielded `inf` from the second value on.
  A `step` of zero with a `stop` raises `ValueError`, as `range` does, and
  so do a nan or infinite `start` or `step` and a nan `stop`:
  `acount(0, 0, stop=3)` and `acount(float('nan'), stop=3)` never stopped
  in 4.2.2. A complex `start` or `step` is finite only when both of its
  parts are: `acount(complex(float('inf'), 0), 1)` yielded `(inf+0j)`
  forever in 4.2.2 and now raises `ValueError`, while a finite complex count
  is unchanged: it adds the step again and again, as in 4.2.2, so
  `acount(complex(-1e308, 0), complex(1e308, 0))` still yields `(1e+308+0j)`
  as its third value, which the formula would compute as `inf` because the
  product `2 * step` overflows. Int counts are unchanged. `Decimal` arguments, and `Fraction`
  arguments without a float, count in their own arithmetic by the same
  formula. For a `Decimal` only
  the value itself has to fit the exponent range of the current context,
  not the product of index and step: with a precision of 3 and an `Emax` of
  2, `acount(Decimal('-900'), Decimal('900'), stop=Decimal('950'))` yields
  `-900`, `0` and `900`, as it did in 4.2.2. The value is rounded once,
  after the sum, so in that context `acount(Decimal('-999'),
  Decimal('501'), stop=Decimal('4'))` yields `-999`, `-498` and `3`, as
  4.2.2 did. Only a value that is yielded or compared with `stop` is
  computed: 4.2.2 computed one value ahead, so the same call raised
  `Overflow` or `Inexact` after `3`, whichever the context trapped, for
  `1005`, a value it never yielded, and without those traps left
  `Overflow`, `Inexact` and `Rounded` flagged. It now ends after `3` with
  no flags. A `Decimal` value is compared with `stop` exactly before it is
  rounded, and then as rounded: with a precision of 3,
  `acount(Decimal('0.999'), Decimal('0.0016'), stop=Decimal('1.0005'))`
  yielded `0.999` and then `1.00` forever in 4.2.2, and raised `Inexact`
  with that trap, and now yields `0.999` and ends without a signal,
  because the exact second value, `1.0006`, is past `stop`. The exact
  value is computed with at most `4 * prec + 100` digits, and a value
  that needs more is compared as the context rounds it, with its precision
  and its exponent range, as in 4.2.2. One beyond the largest number of
  the context is compared as rounded to its precision: past `stop` it ends
  the count without a signal, and short of it raises `Overflow` when the
  context traps it, as in 4.2.2. The first value is `start` as it was
  passed in on every path, so `acount(1, Decimal('0.5'))` starts with the
  int `1` and `acount(-0.0, 1)` with `-0.0`. It is still checked against
  `stop` as it was passed in, so a `start` past `stop` yields nothing, as
  in 4.2.2, where its float or the decimal context rounds it back. In a
  count without a `Decimal` it is checked as the value of the formula as
  well. In a count with a `Decimal` it is not rounded in the decimal
  context at all: with a precision of 3 and an `Emax` of 2,
  `acount(Decimal('1000'), Decimal('-1'))` yields `1000`, `999` and `998`,
  as in 4.2.2, where rounding `1000` to three digits overflows, and with a
  precision of 3 and rounding up, `acount(Decimal('1.2341'),
  Decimal('0.1'), stop=Decimal('1.235'))` yields `1.2341`, as in 4.2.2,
  although it rounds to `1.24`. The value after `start` is computed when
  it is needed, so where 4.2.2 raised a trapped `Inexact` or `Overflow`
  for it at the first request, before `start` was handed out, the count
  now yields `start` first, and a value after it that is past `stop`
  signals nothing at all. A `float` subclass, such as
  `numpy.float64`, is part of the exact float count whatever arithmetic it
  defines, because a float converts exactly: one that counts from `1e16` in
  steps of `1` towards a `stop` of `1e16 + 4` with an `__add__` of its own
  yielded `1e16` forever in 4.2.2 and now ends, and its values after the
  first are plain floats. The count reads such a float by
  `float.as_integer_ratio` itself, and an int subclass next to a float by
  `int.as_integer_ratio`, as their sums do: a float subclass whose own
  `as_integer_ratio` says that its value is zero was counted by its stored
  value in 4.2.2, because adding the step never asks for the ratio, and so
  it is here. The direction of the
  count and the check for a step of zero go by the same exact value, and a
  float or an int `stop` is nan by its value alone, not by its own `!=`.
  A step of zero is told by its value, never by its own `__bool__`: a
  `Fraction` or `Decimal` subclass that holds 1 and calls itself false
  counts as a step of one, as it did in 4.2.2, and one that holds 0 and
  calls itself true raises the `ValueError` with a `stop`. Next to a float,
  a `Fraction` step is read by its exact ratio.
  Another number whose class defines its own
  `__add__`, `__radd__`, `__mul__` or `__rmul__`, and one of a class that
  is not built in, such as `numpy.float32`, is still counted by adding the
  step again and again, as in 4.2.2, with the new checks of the arguments,
  so such a count can still miss its `stop`. Every argument of a built-in
  number type, a subclass included, is read once, as the plain value it
  stores: the checks, the direction of the count, the comparisons with
  `stop` and the sums of the built-in arithmetic use that value and never
  the comparisons, `__bool__`, `__float__` or `is_finite` of the subclass.
  `acount(0, 1, stop=s)`, with `s` an int subclass holding 3 whose `<=`
  always says `True`, yielded nothing in 4.2.2 and now yields `0`, `1` and
  `2`. A count in the arithmetic of a caller's class compares each of its
  values with `stop` the same way, as the plain number that value stores.
- Stop `acount` from yielding one value too many for a float step.
  `acount(0, 0.1, stop=1.0)` yielded 11 values in 4.2.2, the last one
  `0.9999999999999999`, and now yields 10, from `0` to `0.9`. The values
  themselves no longer carry the added-up error: the ninth is `0.8` where
  it was `0.7999999999999999`.
- Require a `batch_size` in `batcher` and `abatcher` that equals an integer
  of at least 1. `list(batcher(range(5), 2.5))` returned `[[0, 1, 2, 3, 4]]`
  in 4.2.2, one batch without a warning, because no batch length ever equals
  `2.5`, and on an endless source the batch grew until memory ran out. It
  now raises `ValueError`, as do `float('inf')` and nan. `2`, `True`, `2.0`
  and `Decimal(2)` are accepted and converted to `int`. The
  `DeprecationWarning` that 4.2.0 introduced for sizes below 1 is now this
  `ValueError`, as announced: `list(batcher(range(5), 0))` returned
  `[[0, 1, 2, 3, 4]]` with the warning and now raises. A size that is not a
  number raises `TypeError`: `batcher(range(5), '2')` returned one batch.
  The errors are raised when iteration begins, before the source is
  consumed. With an interval, `abatcher` keeps accepting `None` or a size
  below 1 as no size limit, and a size of 0 still yields an empty batch for
  an idle interval. The size is read once, as the number it stores, and
  every check and every batch compare that number, never the size itself:
  4.2.2 compared the length of each batch with the size, so an int
  subclass holding `2` whose `==` always said `False` gave one batch, and
  now it batches by two. An object with only an `__index__` is the int
  that gives.
- Raise `ValueError` from `abatcher` when neither a `batch_size` nor an
  `interval` is given. `abatcher(source)` and `abatcher(source, 0)` raised
  `AssertionError` in 4.2.2, and under `python -O`, which drops asserts,
  they returned everything as one batch.
- Reject a nan `timeout` in `timeout_generator` and `aio_timeout_generator`.
  `timeout_generator(float('nan'), 0.01)` never stopped in 4.2.2, because no
  clock value compares with nan, and now raises `ValueError` when the first
  item is requested.
- Check the rate of the `sample` decorator when it is created. The rate is
  a fraction between 0 and 1, and the docstring called it a percentage.
  `sample(50)` let every call through in 4.2.2 and `sample(float('nan'))`
  none at all, and both now raise `ValueError`. `sample('0.5')` raised
  `TypeError` on the first call of the decorated function and now raises it
  at decoration. So does an object whose type has no `__float__` or
  `__index__`, even when its own ordering puts it between 0 and 1. The rate
  is read once, as the number it stores, or as its float for a number of
  another type, and the range check and every call compare that number:
  4.2.2 compared the rate itself on every call, so a float subclass whose
  `__gt__` always said `True` let every call through, and now it samples
  by the value it holds.
- Pass an empty tuple to the `collection` of `listify` when the decorated
  function returns `None`. With `listify(collection=str)` such a function
  returned `'<tuple_iterator object at 0x...>'` in 4.2.2 and now returns
  `'()'`, and `listify(collection=len)` raised `TypeError` and now returns
  `0`. Every collection type gives the empty collection it gave before.
- Raise `TypeError` from `timedelta_to_seconds` for a value that is not a
  `timedelta`. `timedelta_to_seconds(1)` raised `AttributeError: 'int' object
  has no attribute 'seconds'` in 4.2.2. `delta_to_seconds(1)` still returns
  `1`.
- Document that `format_time` rounds a float number of seconds to the
  nearest microsecond before it truncates, as `datetime.timedelta` does.
  `format_time(0.9999996)` returns `'0:00:01'`, in 4.2.2 and now.
- Truncate a naive datetime in `format_time` on the wall clock it shows
  instead of on the UTC grid of the local time zone. With `TZ=Asia/Kolkata`,
  `format_time(datetime.datetime(2024, 6, 15, 13, 45, 30),
  datetime.timedelta(hours=1))` returned `'2024-06-15 13:30:00'` in 4.2.2 and
  now returns `'2024-06-15 13:00:00'`, as it does in every zone. A wall time
  that the local zone skips is no longer moved: with `TZ=Europe/Amsterdam`,
  `format_time(datetime.datetime(2024, 3, 31, 2, 30))` returned
  `'2024-03-31 03:30:00'` and now returns `'2024-03-31 02:30:00'`. A
  truncated value before the first datetime is that first datetime:
  `format_time(datetime.datetime(1, 1, 1, 0, 0, 30),
  datetime.timedelta(days=7))` raised `ValueError: year 0 is out of range`
  on macOS, or returned `'9999-12-31 23:59:59.999999'` where the platform
  could convert the date, and now returns `'0001-01-01 00:00:00'`.
- Stop `format_time` from rounding a naive datetime far from 1970 through
  a float timestamp. `format_time(datetime.datetime(3000, 12, 31, 23, 59, 59,
  999999))` returned `'3001-01-01 00:00:00'` in 4.2.2 and now returns
  `'3000-12-31 23:59:59'`. `format_time(datetime.datetime(2300, 1, 1, 0, 0,
  0, 999999), datetime.timedelta(microseconds=1))` returned
  `'2300-01-01 00:00:00.999998'` and now returns
  `'2300-01-01 00:00:00.999999'`.
- Write the value in an error message of `time`, `generators`, `aio` and
  `decorators` without running any code of its own, so the error that is
  raised is always the one the message was built for. A `__repr__` of the
  value, a `__repr__` of the metaclass of its class and the `__str__` of a
  decorated function are no longer called: in 4.2.2 a value whose
  `__repr__` raised replaced the `TypeError` of `format_time(value)` with
  its own error. Built-in numbers, strings and bytes, a subclass of them
  included, are written by the method of the built-in type, `Decimal` and
  `Fraction` from the value they store, and dates, times and timedeltas as
  their `repr` writes them, from their stored fields, with a `tzinfo` that
  is never asked for its `repr` or its offset. A list, a tuple or a dict is
  written item by item, two levels deep, eight items and 200 characters at
  most, and a container that contains itself is written once. Each item
  is measured by its type before it is written, so an item too long for
  the rest of the 200 characters, a long int or `Decimal` included, is
  never written: the items from there on are left out, as `[1, ...]`. Any
  other value is written by its class, `<Name object>`, so
  `listify(allow_empty=False)` on a function that returns `None` now says
  `<function object> returned None` where 4.2.2 wrote `<function name at
  0x...>`. The name of a class is copied as a plain `str`, so a name of a
  `str` subclass runs none of its methods. An int too long to write is
  written as `<int of 16610 bits>`, and a `Fraction` with such a part as
  `<Fraction with too many digits to show>`. On the pure Python `decimal`
  of PyPy a `Decimal` is written from its four stored fields without
  asking the value or a context, and one with a field of another type,
  more digits than an int may have as text, or an exponent of more than
  six digits, is written by its class. `abatcher(source, 2,
  interval=value)` with a list subclass whose `__repr__` raises now raises
  the `TypeError` for the type of the interval, where 4.2.2 raised the
  error of that `__repr__`.
- Check the type of an argument of `time`, `generators`, `aio` and
  `decorators` by its class alone. `isinstance` asks a value for its
  `__class__` and believes the answer, so in 4.2.2 a proxy whose
  `__class__` named a number or `datetime.timedelta` passed the checks:
  `delta_to_seconds(unittest.mock.Mock(spec=int))` returned the mock, and
  `format_time` of a `Mock(spec=datetime.timedelta)` failed in its
  arithmetic. Both now raise the `TypeError` of the check, and a
  `__class__` that raises is never asked. The classes are compared by
  identity, so the `__eq__` and `__hash__` of a metaclass are not asked
  either. A `Fraction` is recognised by the slots `_numerator` and
  `_denominator` of a class defined in a `fractions` module, so these
  checks do not ask its metaclass, and a `Fraction` of a second load of
  `fractions` counts as one as well. An element that
  `aio_generator_timeout_detector` reads with a timeout is told by its
  class as well: one of a class defined in Python is awaited without
  asking `asyncio.iscoroutine`. A check against another abstract
  class, such as `numbers.Rational` or `collections.abc.Awaitable`, may
  still call the `__hash__` of the metaclass of the caller's class for
  the cache of `ABCMeta`, as `isinstance` did in 4.2.2, so that a class
  registered with such an abstract class keeps counting as one.
- Tell an item from an error by the state of the cancelled request when
  `abatcher` cleans up. A source that returns an exception object as its
  item while it is cancelled, such as `ValueError('an item')`, was reported
  to the event loop as a failure of the source in 4.2.2, and now is not.
  An error that the source raises is still reported.
- Wait at most five seconds for the cancelled request of `abatcher` when
  the batcher is closed early: by `aclose()`, by a cancellation while it
  iterates, or by its finalisation once nothing refers to it. A `break`
  alone does not close a batcher that is still referenced, so it stays
  suspended until one of those happens, as in 4.2.2, and a request that is
  still on its way keeps running.
  `async with contextlib.aclosing(abatcher(...)) as batches:` closes it at
  the end of the block. A source that caught the cancellation and
  kept waiting made that cleanup wait forever in 4.2.2. Such a source is now left running, its request
  stays referenced until it ends, and an error it raises then is reported
  to the event loop instead of being lost.
- Read each element in a task of its own in `aio_generator_timeout_detector`
  and its decorator when the `timeout` is finite, on Python 3.10 and
  3.11, and wait at most five seconds for that task once the timeout
  fires or the consumer is cancelled. A generator that caught the
  cancellation and kept waiting held the timeout off forever in 4.2.2,
  through `asyncio.wait_for`. Such a generator is now left running there,
  its request stays referenced until it ends, and an error it raises then
  is reported to the event loop. The task gets a copy of the context, as
  the task of `asyncio.wait_for` did. On Python 3.12 and later a positive
  `timeout` reads the element in the task of the consumer under
  `asyncio.timeout`, as `asyncio.wait_for` did there, so the detector is
  as fast as in 4.2.2 and a `contextvars.ContextVar` that the generator
  sets, or resets with its token, is set for the consumer as well. The
  bound of five seconds does not hold on that path: a generator that
  catches its cancellation keeps the consumer waiting, as in 4.2.2. The
  timeout starts once `__anext__` has handed over its request, as it did
  with `asyncio.wait_for`, so the time `__anext__` takes to make the
  request does not count. A timeout below zero still makes a task there,
  with a copy of the context, and cancels it at once unless it is done
  already, as `asyncio.wait_for` did. Without a timeout, or with an infinite one, the
  generator still runs in the task of the consumer.
- Count a `timedelta` subclass in `timedelta_to_seconds` and
  `delta_to_seconds` by the days, seconds and microseconds it stores, the
  fields its own sums use. A subclass whose `seconds` property said `7`
  for `timedelta(seconds=2)` gave `7` in 4.2.2 and now gives `2`.

## 4.2.2 - 2026-11-13

- Format naive datetimes outside the platform's timestamp range in
  `format_time`, contributed by @ainuo-AI in PR #78. On Windows,
  `format_time(datetime.datetime(1960, 1, 2, 3, 4, 5))` now returns
  `'1960-01-02 03:04:05'` where 4.2.1 raised `OSError`. Naive dates that no
  platform can convert to a timestamp, such as `datetime.datetime.min`, now
  return their own date where 4.2.1 raised `ValueError` or returned
  `'9999-12-31 23:59:59.999999'`. `format_time(datetime.datetime.max)` is
  truncated to the precision like any other date and gives
  `'9999-12-31 23:59:59'`. Aware datetimes, `datetime` subclasses such as
  `pandas.NaT` and a precision that is not a usable `timedelta` still raise
  or return what they did in 4.2.1.
- The Sigstore bundles on the GitHub release are made by the repository's
  new `sign.yml` workflow (PR #79) instead of a personal login. The GPG
  signatures and `SHA256SUMS.asc` are signed with the same key as before.

## 4.2.1 - 2026-11-13

- Resolve relative names with two or more leading dots in `import_global`,
  contributed by @hakarrr in PR #77. From inside `spam.eggs`,
  `import_global('..bacon')` now imports `spam.bacon`, where 4.2.0 raised
  `ModuleNotFoundError` for every such name. A call that passed
  `exceptions=ImportError` and got that error back now imports the names
  into the global scope instead. A multi-dot name that does not resolve
  still raises `ModuleNotFoundError`, and an empty or dots-only name fails
  as it did in 4.2.0.

## 4.2.0 - 2026-11-05

- Deprecate batch sizes below 1 in `batcher`, and in `abatcher` without an
  interval, contributed by @tongwentao in PR #64. A `DeprecationWarning` is
  issued when iteration starts, before the source is consumed, and the
  results and errors stay as they were. A test suite that turns warnings
  into errors fails on such a size from this release on. These sizes will
  raise `ValueError` in 5.0. With an interval, `abatcher` keeps accepting
  `None` or a size below 1 as no size limit, without a warning.
- Accept a value that does not equal itself, such as `float('nan')`, when it
  is assigned back to its own slot of a `UniqueList` with
  `on_duplicate='raise'`, contributed by @ShahadatTest in PR #65. 4.1.4
  raised `ValueError: Duplicate value` for it, while any other value could
  already be assigned to its own slot.
- Import the lazy exports that a module's `__getattr__` serves for the names
  in its `__all__` with `import_global`, contributed by @ShahadatTest in
  PR #66. 4.1.4 skipped every name that `dir()` does not list. On Python
  3.13 and later, `import_global('typing')` now also imports
  `AsyncContextManager`, `ContextManager`, `ForwardRef`, `Match` and
  `Pattern`, as it already did on 3.10 to 3.12. A lazy export that fails to
  resolve is still skipped.
- Apply the key and value casts of a `LazyCastedDict` in `get`, as indexing
  already did, contributed by @ShahadatTest in PR #67. On an int-keyed
  dict, `d.get('3')` now finds the key stored as `3`, and `get` returns the
  cast value where 4.1.4 returned the raw stored value. A raw value that the
  value cast rejects now raises from `get` as it does from `d[k]`.
  `dict.get(d, k)` still reads the raw value.
- Annotate the `default` of `to_float` as `int | float`, contributed by
  @rupayon123 in PR #69. The documented `to_float('abc', default=0.0)` was a
  type error under mypy and pyright. A `# type: ignore` added for it is now
  reported as unused under `mypy --strict`.
- Keep `from python_utils.types import *` working on Python 3.15, contributed
  by @maoxor in PR #70. Python 3.15 removed `typing.ByteString` and
  `typing.no_type_check_decorator`, so the star import raised
  `AttributeError` there. Both names stay exported on 3.10 to 3.14, at their
  4.1.4 positions in `__all__`, and 3.15 joins the CI matrix and the
  classifiers.
- Choose the binary prefix of `scale_1024` from the exact integer threshold,
  contributed by @ShahadatTest in PR #71. 4.1.4 took the prefix from a
  logarithm, which rounded an integer just below a boundary up to it:
  `scale_1024(2**60 - 1, 9)` returned `(1.0, 6)` and `scale_1024(2**50 - 1, 9)`
  returned `(0.9999999999999991, 5)`, while `scale_1024(2**40 - 1, 9)` already
  returned `(1023.9999999990687, 3)`. Every power now behaves like the lower
  ones: `(1024.0, 5)` and `(1023.9999999999991, 4)`, so a progressbar2
  `DataSize` prints ``1024.0 PiB`` where 4.1.4 printed ``1.0 EiB`` for a
  value a few bytes below an exbibyte. Only ints take the exact comparison.
  Any other number goes through `float()` as before.
- Keep the return type of a custom `container` in `acontainer`, contributed
  by @ShahadatTest in PR #72. The overloads only typed `list`, `set` and
  `tuple`, so `await acontainer(source, frozenset)` was a type error under
  mypy and pyright and its result came back as `Any`, while the call already
  worked at runtime. A fourth overload types any factory that takes the
  collected items, so `frozenset[int]` and `deque[int]` are inferred now.
  Runtime behaviour is unchanged. A `# type: ignore` written for such a call
  is now reported as unused under `mypy --strict`, and a factory that does
  not return a collection, such as `sum`, is rejected with `type-var`
  instead of `call-overload`.

## 4.1.4 - 2026-10-21

- Build from the source distribution with `uv_build` 0.13 and later. The
  build requirement was `uv_build>=0.11,<0.13`, so a frontend other than uv,
  such as `python -m build` or a distribution package build, refused to
  build 4.1.3 once uv_build 0.13 was the installed version. The bound is
  now `<1`, contributed by @dvzrv in PR #61 and widened on top. uv itself
  was never stopped by the bound, since it builds with its bundled backend
  regardless.

## 4.1.3 - 2026-10-19

- Flush a nonempty `abatcher` batch when its interval expires instead of
  waiting a full interval again after each item, contributed by
  @harbinresearcher in PR #60. A source that stalls after a partial batch
  now yields that batch after one interval, where 4.1.2 took up to two. A
  source faster than the interval gets its batches cut at the deadline, so
  the item that arrives just after it opens the next batch instead of
  closing the current one. An item that arrives exactly at the deadline
  still joins the batch it was waiting on.

## 4.1.2 - 2026-10-13

- Count the time that passed across a daylight saving change in `timesince`
  for a timezone-aware datetime, contributed by @pralav-25 in PR #56 and
  completed in PR #58. Two datetimes that share a tzinfo subtract by wall
  clock, so an hour went missing or was counted twice around the change. A
  pendulum datetime in the future across such a change is no longer
  described as `-1 hours ago`.
- Raise the error of a tzinfo whose `utcoffset()` raises or returns
  something other than a `timedelta` from `timesince`, where 4.1.1 printed a
  wall-clock difference.

## 4.1.1 - 2026-10-11

- Split a short acronym from the word after it in `camel_to_underscore`, as
  the docstring describes, contributed by @pralav-25 in PR #57. `IPad`,
  `IOError` and `ABCd` now become `i_pad`, `io_error` and `ab_cd` instead of
  `ipad`, `ioerror` and `abcd`.
- Keep a plural acronym whole in `camel_to_underscore`, so `GetURLs` becomes
  `get_urls` instead of `get_ur_ls`. `IDs` and `UserIDs` still become `ids`
  and `user_ids`.

## 4.1.0 - 2026-10-02

- Keep `UniqueList` membership in sync when replacing an indexed item, and
  leave membership unchanged when the index is out of range, contributed by
  @shkyyy18 in PR #51.
- Keep `UniqueList` membership in sync for slice assignment, `extend`, `pop`,
  `remove`, `clear`, `+=` and `*=`, so `extend` and `+=` no longer add
  duplicates and removed values can be added again.
- Accept one-shot iterables in `UniqueList` slice assignment, allow a slice to
  reuse the values it replaces, and reject a slice that repeats a value.
- Make `copy.copy` and `copy.deepcopy` of a `UniqueList` return a working copy
  with its own membership.
- Leave `UniqueList` membership unchanged when `insert` fails, and answer `in`
  for an unhashable value the way a `list` does.
- Make `CastedDict` and `LazyCastedDict` load from `pickle` on every protocol,
  including pickles written by 4.0.1, and stop `copy.copy` and `copy.deepcopy`
  from casting the stored values a second time.
- Cast what `setdefault` and `|=` store in a `CastedDict` or `LazyCastedDict`.
  A `None` default is stored as it is.
- Cast the key of a `LazyCastedDict` once when it is stored. It was cast twice.
- Let keyword arguments win over the mapping in `update` and the constructor
  of the casted dicts, as `dict` does.
- Make `!=` the opposite of `==` for `SliceableDeque`, and compare unequal to a
  set when an item is unhashable.
- Remove the iterable of mappings from the `DictUpdateArgs` type alias. The
  code never accepted that shape.
- Log the traceback in `Logged.exception()`, and name the caller in every
  record of `Logged` instead of `logger.py`. Code that passed `stacklevel=2`
  to work around the wrong caller now points one frame too high.
- Stop `Logurud` from crashing on a message with a brace in it. A message
  without arguments is logged as written, so braces that were doubled to avoid
  the crash now show doubled.
- Keep the value of a class that combines `Logged` or `Logurud` with a type
  such as `int` or `str`.
- Use the whole match in `to_int` and `to_float` for a pattern without a
  group, and never return a negative power from `scale_1024`.
- Count every day once in `timesince`, describe a negative timedelta by its
  size, and accept a timezone-aware datetime.
- Keep an acronym whole before an underscore or a digit in
  `camel_to_underscore`, so `HTTP_OK` becomes `http_ok`.
- Let `import_global` import a nested module that nothing imported before.
- Cancel the pending item of `abatcher` when the consumer stops early. A
  source that is an async generator ends at that point, where a leaked task
  used to take its next item.
- Restart the interval of `abatcher` after a full batch, and accept an
  iterator whose `__anext__` returns a future.
- Accept a plain function as `on_timeout` in `aio_generator_timeout_detector`.
- Truncate `format_time` exactly for a precision below one second, and print
  the placeholder for `nan`.
- Limit the first sleep of `timeout_generator` and `aio_timeout_generator` to
  `maximum_interval`.
- Let `acount` count down to a `stop` with a negative step.
- Log a skipped call of `sample` through the logger of its module instead of
  the root logger, which installed a handler on it.
- Keep the name, docstring and signature of a function under `listify`, and
  leave the annotations of the wrapped function alone in `wraps_classmethod`.
- Return the value of `total_seconds()` from `timedelta_to_seconds` for a
  duration with a fraction.
- Correct docstrings that described something else than the code does, among
  them `to_str` returning `bytes` and the timeouts that read `0` as none.
- Run the timing tests on a fake clock, so they no longer depend on sleep
  accuracy, and ship `conftest.py` in the sdist.

## 4.0.1 - 2026-08-30

- Allow `uv_build` 0.12.x, contributed by @felixonmars in PR #49.
- Keep the `python_utils.types` export list unique.
- Delay newly published dependencies and development tools by 14 days before resolution.
