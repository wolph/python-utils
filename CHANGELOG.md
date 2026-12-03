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

### Special values in converters and formatters

- Raise `TypeError` in `camel_to_underscore` for a name that is not a `str`.
  `camel_to_underscore(b'SpamEggs')` raised `AttributeError` in 4.2.2 and
  `camel_to_underscore(['Ab'])` returned `'ab'`. Both now raise
  `TypeError: expected str, got bytes` (or `got list`). `apply_recursive`
  with `camel_to_underscore` raises the same `TypeError` for a key that is
  not a `str`, where `{1: 'a'}` raised an unrelated `TypeError` and
  `{('A', 'b'): 1}` returned `{'ab': 1}`.
- Pass the keyword arguments of `apply_recursive` on to the function.
  `apply_recursive(f, {'AbC': 1}, extra=5)` called `f('AbC')` in 4.2.2 and
  now calls `f('AbC', extra=5)`. A function that does not accept the
  keywords now raises `TypeError`, where 4.2.2 dropped them.
- Raise `ValueError` in `apply_recursive` when two keys of one dict convert
  to the same name. `apply_recursive(camel_to_underscore, {'AbC': 1,
  'ab_c': 2})` returned `{'ab_c': 2}` in 4.2.2 and lost the first value. It
  now raises `ValueError: keys 'AbC' and 'ab_c' both convert to 'ab_c'`.
- Convert the keys of dicts inside lists and tuples in `apply_recursive`.
  `apply_recursive(camel_to_underscore, {'A': [{'BcD': 1}]})` returned
  `{'a': [{'BcD': 1}]}` in 4.2.2 and now returns `{'a': [{'bc_d': 1}]}`.
  Only values whose type is exactly `list` or `tuple` are walked, and they
  come back as a new `list` or `tuple`. Subclasses of them, such as named
  tuples, are left untouched. A list is walked with the items that it holds
  when its walk begins, so a function that adds items to the list while it
  converts the keys inside it cannot extend the walk. A `dict` that the data
  refers to more than once through dicts alone is converted once per
  reference, as in 4.2.2, so every place in the result holds an independent
  copy. Everything that the data reaches through a `list` or `tuple`, the lists and tuples themselves
  and every dict inside them, is converted once per call: every reference
  through a list or tuple gets the same result and the function sees its
  keys once. 4.2.2 returned these unchanged, so they were shared there as
  well, and the walk stays linear in the objects that 4.2.2 did not walk,
  so data that shares a list or a dict at every level below a list does not
  cost twice as much per level. A `dict` subclass still comes back as a
  plain `dict` and other mapping types are still returned unconverted,
  which the docstring now states.
- Walk a chain of dicts nested in dicts in `apply_recursive` with one stack
  frame per level on every interpreter. 4.2.2 used two per level on
  CPython 3.10 and 3.11, so a chain of 500 dicts raised `RecursionError`
  there and is now converted, as it already was on CPython 3.12 and later.
  A dict that contains itself still raises `RecursionError`.
- Cap the months of `timesince` at eleven inside a year.
  `timesince(datetime.timedelta(days=360))` returned `'12 months ago'` in
  4.2.2 and now returns `'11 months and 4 weeks ago'`. The same holds for
  360 to 364 days on top of any number of years. Shorter and longer
  differences are unchanged.
- Read a `bytearray` or `memoryview` as the bytes it holds in `to_unicode`
  and `to_str`. `to_unicode(bytearray(b'12'))` returned `"bytearray(b'12')"`
  in 4.2.2 and now returns `'12'`. `to_str(memoryview(b'ab'))` returned
  `b'<memory at 0x...>'` and now returns `b'ab'`.
- Catch `OverflowError` by default in `to_int` and `to_float`. The default
  `exception` argument is now `(ValueError, TypeError, OverflowError)`.
  `to_int(float('inf'), default=-1)` and `to_float(10**400, default=-1)`
  raised `OverflowError` in 4.2.2 and now return `-1`. An `exception` tuple
  passed by the caller is used as given.
- Return the default from `to_int` and `to_float` when a regexp was given
  and it finds nothing in a `str` or `bytes` input. 4.2.2 converted the whole
  input instead. `to_float('inf', regexp=True)` returned `inf` and
  `to_int('-5', regexp=r'[a-z]+', default=9)` returned `-5`. They now return
  `0` and `9`. This also changes a call that relied on the fall-through for
  a plain number: `to_int('42', regexp=r'id=(\d+)')` returned `42` and now
  returns the default `0`. Empty input that the regexp cannot search, such
  as `b''` with `regexp=True`, is still converted by `to_int` without a
  search, so `to_int(b'', default=9, exception=(ValueError,), regexp=True)`
  returns `9` as in 4.2.2. `to_float` has no such fall-through and handles
  the `TypeError` of the search with its `exception` tuple, so
  `to_float(b'', default=9, exception=(ValueError,), regexp=True)` raises
  it, as in 4.2.2. Whether the regexp can search empty input is decided by the
  search itself, which raises `TypeError` when it cannot, so a search object
  with a `pattern` attribute of text that searches `bytes` gives the
  default for `b''`. Other input that a `bytes` pattern can search, such as a
  `bytearray` or `memoryview`, is still converted as a whole when the
  pattern is not in it: `to_int(bytearray(b'42'), default=-1,
  regexp=re.compile(rb'id=(\d+)'))` returns `42` as in 4.2.2.
- Use the whole match in `to_int` and `to_float` when the chosen group of
  the regexp took no part in the match.
  `to_int('12', regexp=r'(\d+)|(a)', default=-1)` and
  `to_float('12', regexp=r'(a)?\d+', default=-1)` returned `-1` in 4.2.2 and
  now return `12` and `12.0`. A group that took part and matched the empty
  string still gives the default.
- Scale an `int` beyond the float range in `scale_1024`. The int is divided
  with int true division instead of being converted to `float` first.
  `scale_1024(2**1024, 200)` raised `OverflowError` in 4.2.2 and now returns
  `(16.0, 102)`. Ints inside the float range give the result they gave, and
  an int whose quotient is beyond it still raises `OverflowError`.
- Choose the prefix in `scale_1024` exactly for every `numbers.Integral`,
  not only for `int`. `scale_1024(numpy.int64(2**60 - 1), 9)` returned
  `(1.0, 6)` in 4.2.2 and now returns `(1024.0, 5)`, as the equal `int` does.
- Give `scale_1024` one outcome for infinity, nan and numbers that round to
  zero. A number that is not a `numbers.Integral` is converted to `float`
  once, and such a number too large for a float counts as infinity. A
  `numbers.Integral` is divided exactly first, and one whose quotient is
  still beyond the float range raises `OverflowError`, as in 4.2.2:
  `scale_1024(2**2000, 9)`. A number with
  `__index__` but without `__float__` is read as the int that `__index__`
  returns, which also gives the sign of one beyond the float range. Such a
  number without comparisons raised `TypeError` in 4.2.2 and now scales. So
  does a number with both methods whose `__float__` raises `OverflowError`:
  the int of its `__index__` gives the sign.
  `scale_1024(float('inf'), 9)` raised `OverflowError` in 4.2.2 and now
  returns `(inf, 8)`, the largest prefix. `scale_1024(float('nan'), 9)`
  raised a `ValueError` about integers and now raises
  `ValueError: cannot scale nan`, as `decimal.Decimal('NaN')` and
  `decimal.Decimal('sNaN')` do where they raised `decimal.InvalidOperation`.
  A subclass of `Decimal` is copied into a plain `Decimal` first, so the nan
  test and the conversion read the same number and its own `is_nan` or
  `__float__` is not called. `scale_1024(decimal.Decimal('1E-400'),
  9)` raised `ValueError: math domain error` and now returns `(0.0, 0)`.
  Text and bytes are still no numbers, although `float()` reads them:
  `scale_1024('2048', 3)` raised `TypeError` in 4.2.2 and still does, now
  with the message `x must be a number, got '2048'`.
- Scale negative numbers in `scale_1024`. The size of the number picks the
  prefix and the sign is put back on the scaled value.
  `scale_1024(-2048, 3)` returned `(-2048.0, 0)` in 4.2.2 and now returns
  `(-2.0, 1)`. `scale_1024(float('-inf'), 9)` returned `(-inf, 0)` and now
  returns `(-inf, 8)`, the same power as for `inf`.
- Read `n_prefixes` in `scale_1024` with `operator.index`.
  `scale_1024(2**30, 2.5)` returned `(32768.0, 1.5)` in 4.2.2, a power that
  cannot index a list of prefixes, and now raises
  `TypeError: n_prefixes must be an integer, got 2.5`. So does a float with
  an integer value, such as `3.0`.
- Write the bounds of an empty range in the `ValueError` of `remap` with a
  word between them. `remap(1, -5, -5, 0, 1)` raised
  `ValueError: Input range (-5--5) is empty` in 4.2.2 and now raises
  `ValueError: Input range (-5 to -5) is empty`.
- Write the value in an error message of these functions without running
  code of the caller. A value is written per type, through the builtin
  class that holds its state: builtin numbers, text and bytes as their
  `repr` writes them, a `decimal.Decimal`, a `fractions.Fraction` and the
  `datetime` types from their stored fields, and a list, tuple or dict item
  by item, at most two levels deep, eight items per level and 200
  characters in all, with `...` for the rest. An item that would not fit
  is written as `...` too, so a list holding `10**5000` is written as
  `[...]`. Anything else is written as `<QualName object>`, without calling
  its `__repr__`, and a str subclass is written with `str.__repr__`. The
  checks that end in such an error read the class of the value and the
  namespaces of its bases, so a `__class__` property of the value or a
  `__getattr__` of its metaclass is not called either. In 4.2.2 an error of
  the `__repr__` of the value took the place of the error being reported.
  `to_int('abc', regexp=spam)` for an object `spam` whose `__repr__` raises
  now raises `TypeError: unknown argument for regexp parameter:
  <Spam object>`, and an int subclass is written with `int.__repr__`. An int
  that CPython refuses to write, one of more than
  `sys.get_int_max_str_digits()` digits, is described by its size, and a
  `fractions.Fraction` with such a part as
  `<Fraction with too many digits to show>`, as in 4.2.2. On PyPy, whose
  `decimal` is written in Python, a `Decimal` is formatted from its four
  stored fields without asking the current context, and one with an
  exponent of more than six digits, or with more digits than that limit, is
  written as `<Decimal object>`.
  `remap(1, 10**5000, 10**5000, 0, 1)` raised the `ValueError` about the
  limit in 4.2.2 and now raises
  `ValueError: Input range (<int of 16610 bits> to <int of 16610 bits>) is
  empty`. `to_int('abc', regexp=10**5000)` raised the `ValueError` about
  the limit as well and now raises the `TypeError` for an unknown `regexp`
  argument, as it does for `regexp=123`. The same goes for the new messages
  of `scale_1024` and `apply_recursive`. For a list `deep` nested too deeply
  for `repr`, `scale_1024(deep, 3)` raised `TypeError` in 4.2.2 and now
  raises `TypeError: x must be a number, got [[[...]]]`, and
  `to_int('abc', regexp=deep)` raised `RecursionError` in 4.2.2 and now
  raises the `TypeError` for an unknown `regexp` argument.
  On PyPy, `remap` with a `decimal.Decimal` and an argument that
  `Decimal()` does not take raised the error of the pure Python `decimal`,
  which writes the `repr` of the argument, and now raises
  `TypeError: conversion from Spam to Decimal is not supported`, the
  message CPython already gave.
  An int, float, str, tuple or list subclass on the Decimal path is read by
  the value it holds, as CPython read it: on PyPy its own `__int__`,
  `__float__`, `__len__`, `__getitem__` or `__iter__` was called, so a
  subclass that overrides them gave another result there. The parts of a
  `(sign, digits, exponent)` tuple or list are read the same way. A part
  that `Decimal()` does not take there is rejected without its code
  running, with the `ValueError` that CPython gives: on PyPy digits given
  as a dict, set, range or str were iterated and taken, and a sign or
  exponent of your own class was compared with its `__eq__`.
- Raise `ValueError` in `remap` for an argument of the Decimal path that is
  no number. `remap(decimal.Decimal('1'), 0, 'abc', 0, 1)` raised
  `decimal.InvalidOperation` in 4.2.2 and now raises
  `ValueError: old_max must be a number, got 'abc'`, chained from the decimal
  error, as the int path raises `ValueError` for the same argument. That
  holds for `value` and for every bound, and it does not depend on the traps
  of the current decimal context: with `InvalidOperation` untrapped the same
  call returned `Decimal('NaN')` in 4.2.2. An argument of a type that is no
  number and no text, such as `None`, still raises `TypeError` on every path,
  as in 4.2.2. The docstring now states that the
  Decimal path rounds every step to the precision of the current decimal
  context.
- Take the float path in `remap` for every real number that is not an
  integer, not only for `float`. `remap(numpy.float32(0.5), 0, 1, 0, 100)`
  and `remap(fractions.Fraction(1, 2), 0, 1, 0, 100)` returned `0` in 4.2.2,
  because the int path cut the value to an integer first. They now return
  `50.0`. Next to a `decimal.Decimal` a Fraction is divided out at the
  precision of the context: `remap(fractions.Fraction(1, 2), 0, 1, 0,
  decimal.Decimal(100))` raised `TypeError` and now returns
  `Decimal('50.0')`. `int`, `bool`, `float` and `Decimal` arguments keep
  their path. A subclass of `Fraction` is read once, through its
  `numerator` and `denominator`, and `remap` works on that plain Fraction
  from then on, so its own `__eq__` or `__float__` is not called.
- Raise `ValueError` in `remap` for a bound that is nan or infinite, on the
  float and on the Decimal path. `remap(0.5, float('inf'), float('inf'),
  0.0, 1.0)` returned `nan` in 4.2.2 and
  `remap(decimal.Decimal('0.5'), decimal.Decimal('Infinity'),
  decimal.Decimal('Infinity'), 0, 1)` raised `decimal.InvalidOperation`.
  Both now raise `ValueError: old_min must be finite`. The same goes for
  calls that returned a number with such a bound:
  `remap(0.5, 0.0, 1.0, 0.0, float('inf'))` returned `inf` and
  `remap(decimal.Decimal('0.5'), decimal.Decimal('NaN'),
  decimal.Decimal('NaN'), 0, 1)` returned `Decimal('NaN')`. On the Decimal
  path this does not depend on the traps of the current decimal context:
  with `decimal.FloatOperation` trapped, `remap(decimal.Decimal(1), 0,
  float('inf'), 0, 1)` raised `decimal.FloatOperation` in 4.2.2 and now
  raises `ValueError: old_max must be finite, got Decimal('Infinity')`. A
  finite float bound still signals `decimal.FloatOperation` there. A `value`
  that is nan or infinite keeps its result when the bounds are finite.
- Remap exactly in `remap` where the conversion to `float` loses an
  argument. `remap(10**400, 0.0, 10**400, 0, 100)` raised `OverflowError` in
  4.2.2 and now returns `100.0`. `remap(2**53 + 1, 2**53, 2**53 + 1, 0.0,
  1.0)` raised `ValueError` for an empty range, because both bounds became
  the same float, and now returns `1.0`. A result beyond the float range is
  infinity: `remap(5, 0, 10, 0.0, 10**400)` raised `OverflowError` and now
  returns `inf`. An empty range is decided by comparing the bounds as they
  were passed, and the message shows them that way:
  `remap(1.0, 0, 0, 0.0, 1.0)` now reports `Input range (0 to 0) is empty`,
  where 4.2.2 wrote `(0.0-0.0)`. The comparison comes before the conversion
  to `float`, so `remap(float('inf'), 0, 0, 0, 10**400)` raised
  `OverflowError` in 4.2.2 and now raises the `ValueError` for its empty
  input range. Such results are calculated with
  `fractions.Fraction`, which `remap` imports on the first such call.
- Return the exact result from `remap` when the inputs are finite and the
  offset or a range is not, because it is wider than the largest float.
  `remap(0.0, -1e308, 1e308, 0.0, 1.0)` returned `0.0` in 4.2.2 and now
  returns `0.5`. `remap(1e308, -1e308, 1e308, 0.0, 1.0)` returned `nan` and
  now returns `1.0`, and `remap(0.5, 0.0, 1.0, -1e308, 1e308)` returned
  `inf` and now returns `0.0`. A result that is itself beyond the float
  range is still infinity, and a `value` that is nan or infinite keeps its
  result.
- Keep a finite result in `remap` when the product or the quotient
  overflows and the sum with `new_min` brings it back.
  `remap(1.5, 0.0, 1.0, -1.7e308, 0.0)` and
  `remap(1.0, 0.0, 0.5, -1e308, 0.0)` returned `inf` in 4.2.2 and now return
  `8.5e+307` and `1e+308`. The exact result is rounded to a float once,
  after `new_min` is added.
- Return the correctly rounded result from `remap` when the float product
  is subnormal, which is nonzero but below `sys.float_info.min` and has
  lost most of its bits. `remap(1e-160, 0.0, 1e-160, 0.0, 1e-160)` returned
  `9.99988867182683e-161` in 4.2.2 and now returns `1e-160`. A call keeps
  its 4.2.2 result bit for bit, the low bits that float arithmetic loses to
  cancellation included, when none of the recoveries in this list applies
  to it: the conversion to `float` loses no argument, no intermediate value
  leaves the float range, and the product is neither subnormal nor rounded
  to zero. A normal product alone does not decide that:
  `remap(1.0, 0.0, 0.5, -1e308, 0.0)` has one, and its quotient overflows.
- Keep the result of `remap` on the Decimal path when an intermediate value
  leaves the exponent range of the context and the result fits in it.
  `remap(decimal.Decimal('1E+500000'), 0, decimal.Decimal('1E+500000'), 0,
  decimal.Decimal('1E+500000'))` raised `decimal.Overflow` in 4.2.2 and now
  returns a `Decimal` equal to `1E+500000`. The same call with `1E-600000`
  returned a zero, `Decimal('0E-400026')`, and now returns
  `Decimal('1E-600000')`. This recovery runs when an operation overflows, or
  when one before the quotient underflows: the conversion of a `Fraction`, a
  range, the offset or the product. A quotient or a sum with `new_min` that
  underflows is rounded in the context as in 4.2.2, so with `prec=3`,
  `Emin=-2` and `ROUND_HALF_EVEN`, `remap(decimal.Decimal(1), 0, 689,
  decimal.Decimal('0E-200'), 1)` still returns `Decimal('0.0015')`. When the
  numbers lie close enough together in
  their exponents for the exact computation to need at most four digits per
  digit of the precision plus 100, on PyPy also no more than
  `sys.get_int_max_str_digits()`, the call is computed exactly and the
  exact result is rounded once in the context, with its own traps and
  flags, so a result that does not fit still signals `Overflow` or
  `Underflow` and a subnormal result is rounded only once. With the same
  context, `remap(decimal.Decimal('0.0123'), 0, decimal.Decimal('0.0456'),
  0, decimal.Decimal('0.0456'))` returned `Decimal('0.0132')` in 4.2.2,
  because the product underflowed, and now returns `Decimal('0.0123')`.
  Numbers further apart, such
  as the `1E+500000` and `1E-600000` calls, are repeated with the widest exponent range at the
  same precision instead, rounding every operation, which can round a
  subnormal result twice. The bound keeps a crafted operand from forcing a
  computation with millions of digits. A zero keeps the sign that the 4.2.2
  arithmetic gives it on both routes: with `prec=3`, `Emin=-2` and
  `Emax=2`, `remap(decimal.Decimal('-0'), 0, decimal.Decimal('1E+1000'),
  decimal.Decimal('-0'), 1)` raised `decimal.Overflow` in 4.2.2 and now
  returns a negative zero. Both work while every intermediate
  value of the 4.2.2 arithmetic fits the widest range itself,
  `decimal.MAX_EMAX` and `decimal.MIN_EMIN`. The exact computation also
  multiplies `new_min` by the input range, which 4.2.2 does not. It scales
  that product by a power of ten, so it has no such limit. With `prec=3`
  and `Emax` at `E = decimal.MAX_EMAX // 2 + 1`, `0.01899 * 10**E` mapped
  from `0` and `10**E` to `9 * 10**E` and `4 * 10**E` raised
  `decimal.Overflow` in 4.2.2 and now returns `8.91 * 10**E`, the exact
  result rounded once. An intermediate value
  beyond it signals as it did in 4.2.2: with `Emax` at `decimal.MAX_EMAX // 2 + 1` the same call for the
  largest power of ten of that context still raises `decimal.Overflow`, or
  returns `Decimal('Infinity')` with the flag when the trap is off. Calls
  without such an intermediate value keep their result, exponent, flags and
  exceptions. Two Decimal bounds are an empty range only when they are
  equal, where 4.2.2 also raised `ValueError` for bounds whose difference
  underflowed to zero. None of this applies to a `value` that is nan or
  infinite: there is no finite result to keep, so such a call keeps its
  4.2.2 outcome, signals and flags.
  `remap(decimal.Decimal('Infinity'), 0, 1, decimal.Decimal('-9E+999999'),
  decimal.Decimal('9E+999999'))` still raises `decimal.Overflow`.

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
