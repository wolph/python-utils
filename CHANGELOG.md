# Changelog

## 5.0.0 - 2026-12-07

Upgrading from 4.2? The [upgrade guide](docs/upgrading-5.0.md) lists every
change that calling code can run into, with its 4.2.2 and 5.0 outcome.

- Keep finite results in `remap` when an intermediate float product overflows
  or rounds to zero, contributed by @fbirds5230 in PR
  [#81](https://github.com/wolph/python-utils/pull/81). Mapping `1e200` or
  `1e-200` from a range back to itself now returns the original value instead
  of infinity or zero, and `remap(1e-200, 0.0, 1e-200, 1e-200, 2e-200)`
  returns `2e-200` where 4.2.2 returned `new_min`. Code that checked for an
  `inf` result to detect overflow needs to check the inputs instead. Those
  inputs are computed with `fractions.Fraction`, which `remap` imports on the
  first such call. Ordinary float rounding, integer floor division and
  Decimal arithmetic are unchanged.
- Bring `remap` of an `int` subclass, `scale_1024`, `raise_exception` and
  the log calls of `Logged` and `Logurud` closer to their 4.2.2 cost, in
  PR [#94](https://github.com/wolph/python-utils/pull/94). The calls that
  stay slower than in 4.2.2, and why, are listed under
  [Performance](docs/upgrading-5.0.md#performance) in the upgrade guide.
- Remove the Tidelift references from the README and the funding links,
  in PR [#87](https://github.com/wolph/python-utils/pull/87). Security
  reports go through the private advisory form that `SECURITY.md`
  describes.

### Special values in converters and formatters

- Raise `TypeError` in `camel_to_underscore` for a name that is not a `str`.
  `camel_to_underscore(b'SpamEggs')` raised `AttributeError` in 4.2.2 and
  `camel_to_underscore(['Ab'])` returned `'ab'`. Both now raise
  `TypeError: expected str, got bytes` (or `got list`). `apply_recursive`
  with `camel_to_underscore` raises the same `TypeError` for a key that is
  not a `str`, where `{1: 'a'}` raised an unrelated `TypeError` and
  `{('A', 'b'): 1}` returned `{'ab': 1}`.
- Lowercase the whole name at once in `camel_to_underscore`, so a capital
  sigma that ends a word becomes the final form `ς`, as `str.lower` writes
  it. `camel_to_underscore('ΟΔΟΣ')` returned `'οδοσ'` in 4.2.2 and now
  returns `'οδος'`. No other letter converts differently. Reported in
  [#92](https://github.com/wolph/python-utils/issues/92) and contributed by
  @GreedyC in PR [#93](https://github.com/wolph/python-utils/pull/93).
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
  returns the default `0`. An empty `str` or `bytes` that the regexp cannot
  search, such as `b''` with `regexp=True`, is still converted by `to_int`
  as it is, so `to_int(b'', default=9, exception=(ValueError,),
  regexp=True)` returns `9` as in 4.2.2. When the search object is truthy,
  the search is called once on an empty `str` or `bytes` to find that out,
  where 4.2.2 did not search empty input, so a search object of your own
  now sees `''` or `b''`. A pattern string, `''` included, is compiled
  first, and a compiled pattern always is truthy, so `regexp=''` searches.
  Other empty input, such as `None` or an empty `bytearray`, and any input
  with a search object of your own whose `bool()` is false are converted
  without a search, as in 4.2.2. `to_float` has no such fall-through and
  handles the `TypeError` of the search with its `exception` tuple, so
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
  `__getattr__` of its metaclass is not called either. Those namespaces
  are asked with a lookup, as Python asks them when it makes the class, so
  a key of a `str` subclass with the hash of a method name still compares
  itself with that name there, as in 4.2.2. Reading the keys one by one
  made `scale_1024` and `remap` of a `numpy.int64` or of a plain class with
  `__float__` up to 1.4 times slower. The label of the value reads a
  namespace key by key, so a key of a `str` subclass is never asked to
  compare itself while the error is written. A class that was put in
  `decimal` or `datetime` in place of the class of the library is read only through the getters of a class
  written in C and through slots, never through a property or a method of
  Python. In 4.2.2 an error of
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
  from then on, so its own `__eq__` or `__float__` is not called. A class
  that is registered with `numbers.Real` counts as real, also when its
  metaclass has a `__hash__`, `__eq__` or attribute hook of its own: the
  registries of the number classes are read as weak references and
  compared by identity, so for such a class those hooks are not called,
  and neither is the `__subclasscheck__` of another class registered with
  `numbers.Real`. A class registered through an abstract class of your own
  is not found that way, and on an interpreter without the private
  `abc._get_dump` no registration of such a class is found. A class whose
  metaclass has none of these hooks is asked with `issubclass`, as in
  4.2.2, which on a class it has not seen before asks the classes
  registered with `numbers.Real`, and so can call the `__subclasscheck__`
  of the metaclass of one of them.
- Raise `ValueError` in `remap` for a bound that is nan or infinite, on the
  float and on the Decimal path. `remap(0.5, float('inf'), float('inf'),
  0.0, 1.0)` returned `nan` in 4.2.2 and
  `remap(decimal.Decimal('0.5'), decimal.Decimal('Infinity'),
  decimal.Decimal('Infinity'), 0, 1)` raised `decimal.InvalidOperation`.
  Both now raise `ValueError: old_min must be finite, got inf`. The same goes
  for calls that returned a number with such a bound:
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

### Special values in containers

- Read a stored `None` back as `None` from a `LazyCastedDict`. After
  `d = LazyCastedDict(int, int)` and `d.setdefault('4')`, 4.2.2 raised
  `TypeError` for `d[4]`, `d.get(4)`, `list(d.values())` and
  `list(d.items())`, which made every other entry unreadable through
  iteration as well. They now return `None`, because the lazy value cast
  skips a stored `None`. This also changes `LazyCastedDict(None, str)`, which
  returned `'None'` for a stored `None` and now returns `None`.
- Cast in every read of a `LazyCastedDict`, as `d[key]` and `d.get(key)` already
  did. With `d = LazyCastedDict(int, int)` holding `'1': '10'`, `d.pop(1)`,
  `d.popitem()` and `d.setdefault('1', '99')` returned the raw `'10'` in 4.2.2
  and now return `10`, or `(1, 10)` for `popitem`. The key of `in`, `del` and
  `pop` is cast like the key of an indexed read: `'1' in d` was `False` and is
  now `True`, and `del d['1']` and `d.pop('1')` raised `KeyError` and now remove
  the item. A dict base after `LazyCastedDict` with a `__contains__` of its own
  gets the cast key, as its `__setitem__` did in 4.2.2, where `in` handed it the
  key as it was given, and a `__delitem__`, `pop` or `popitem` of such a base is
  not called: the item is removed by `dict` itself. A key that the key cast
  rejects with a `TypeError`, a `ValueError` or an `ArithmeticError` is missing,
  so `'spam' in d` stays `False` and `del d['spam']` stays a `KeyError`. Such a
  key is no longer looked up as it is, in `get` either. With
  `d = LazyCastedDict(lambda key: int(key, 10), int)` holding `'1': '10'`, the
  cast rejects the stored key `1` itself: `1 in d` was `True` and is now
  `False`, `d.get(1)` returned the raw `'10'` and now returns `None`, and
  `del d[1]` and `d.pop(1)` removed the item and now raise `KeyError`. A
  rejected key that cannot be hashed is missing as well: `[1] in d` and
  `d.get([1])` raised `TypeError` and are now `False` and `None`. `del` and
  `pop` remove the item with a single `dict.pop`, which hashes the cast key
  once, as the `del` and `pop` of 4.2.2 did. `popitem` removes the last item
  with `dict.popitem`, as 4.2.2 did, so the key is not hashed and a key that can
  no longer be hashed goes like any other. `pop` and `popitem` cast the value
  after the item is removed, and what the cast stores in the dictionary stays. A
  value cast that raises puts the item back with `dict.setdefault` and passes
  its error on. The item is then the last one, after any entry that the cast
  added, and `pop` puts it back under the key it was given after the key cast,
  which can be another object than the stored key: with
  `d = LazyCastedDict(None, int)` holding `1: 'bad'`, `d.pop(1.0)` raises
  `ValueError` and leaves the key `1.0`. A value that the cast stored under the
  same key itself stays. Putting the item back hashes the key, so a key whose
  `__hash__` raises at that point is lost, because a `dict` cannot store an item
  without hashing its key. The error of the cast is raised in that case as well,
  with the error of the `__hash__` as its context.
  `LazyCastedDict(int, int).setdefault('1', 'bad')` stored `'bad'` and returned
  it. It now raises the `ValueError` of the value cast and stores nothing. A
  value that a cast stores under the missing key itself is kept and returned by
  `setdefault`, for a `CastedDict` as well. A dict base after the class with a
  `__contains__`, `__getitem__`, `__setitem__` or `setdefault` of its own gets
  the calls of 4.2.2 with the cast key, and not its `setdefault`, so a base
  whose `__setitem__` refuses a negative value still refuses
  `setdefault('1', '-2')` on a `CastedDict(int, int)`.
- Return a casted dict from `copy()` and `|` on a `CastedDict` and a
  `LazyCastedDict`. `d.copy()` and `d | other` returned a plain `dict` in 4.2.2,
  which no longer cast what was stored in it afterwards. Both now return the
  class of `d` with the same casts and instance attributes. The stored items are
  taken over as they are, without a second cast and without calling `__init__`,
  `__setstate__` or an overridden `__iter__`, `__getitem__` or `__setitem__`.
  The items of `other` go through `update`, so they win and are cast once, where
  4.2.2 kept them as they were: `CastedDict(int, int) | {'1': '2'}` was
  `{'1': '2'}` and is now `{1: 2}`. An `other` of the same class with the
  identical casts is taken over as it is stored. `d | other` still needs a
  `dict` on the right. `d.copy()` does not hash the keys again, as in 4.2.2, so
  a key whose `__hash__` raises by now is copied like any other. The exception
  is a subclass with an `__iter__` of its own: its stored items are read and
  stored one by one, which hashes every key again and raises for such a key.
  Whether a class has its own `__iter__` is read from the class namespaces, so a
  metaclass that reports the `__iter__` of `dict` for it does not make the copy
  read the items through `__getitem__` and cast the stored keys again. A dict
  base after the class with a `copy`, `__or__`, `__ror__`, `__eq__` or `__ne__`
  of its own still gets that call, as in 4.2.2, and what it returns is returned
  as it is. `!=` does not ask the `__eq__` of such a base, as 4.2.2 did not.
- Add the cast items of a `LazyCastedDict` to a plain `dict` on the left of
  a union. With the dict above, `{} | d` was `{1: '10'}` and is now
  `{1: 10}`. The result is still a plain `dict`, for a `CastedDict` as well.
- Compare a `LazyCastedDict` by the values a read returns. With the dict
  above, `d == {1: 10}` was `False` and is now `True`, and `d == {1: '10'}`
  was `True` and is now `False`. `!=` is the opposite of `==`. A comparison
  between two casted dicts compares the cast items of both, in either order.
  That holds wherever the comparison reaches the casted dict: with `d` on
  the left, and on the right of a plain `dict` or a `collections.UserDict`.
  A `dict` subclass on the left that is not a parent of the casted dict,
  such as `collections.OrderedDict` or `collections.defaultdict`, runs its
  own comparison first, which compares the stored values as in 4.2.2:
  `OrderedDict({1: 10}) == d` stays `False` while `d == OrderedDict({1: 10})`
  is `True`. Once the comparison reaches the casted dict, the cast items are
  compared with a `dict` by the comparison of `dict` itself, so the
  `__eq__` of a `dict` subclass on the right does not decide it.
  A dict that is compared with itself is read once, so `d == d` stays `True`
  for `d = LazyCastedDict(None, float)` holding `'x': 'nan'`, where two
  reads give two NaN values that are not equal to each other.
  For a `CastedDict` the stored values are the cast values, so the results
  of a class that keeps the comparison it inherits do not change. `!=` is now
  the opposite of `==`, also on a subclass that overrides `__eq__`: with an
  `__eq__` that returns `False` and `1: 2` stored, `d != {1: 2}` is `True`,
  where 4.2.2 compared the stored pairs with the `__ne__` of `dict` and gave
  `False`. The inherited `==` and `!=` compare it through the comparison of
  `dict` itself, as in 4.2.2, which reads the storage and not an `__iter__` or
  `__getitem__` of a subclass. On CPython that comparison finds every
  stored key by the hash it was stored with, so a key whose `__hash__`
  raises by now compares like any other, as it does between two plain
  dicts. A union with a plain `dict` on the left reads the items from
  the storage as well, where 4.2.2 went through the `__getitem__` of a
  subclass that overrides `__iter__`: with a `CastedDict` subclass whose
  `__getitem__` returns ten times the stored value and that stores `1: 2`,
  `{} | d` was `{1: 20}` and is now `{1: 2}`. Because the comparison of a
  `LazyCastedDict` and the union with a plain `dict` on the left read every
  value, a stored value that the value cast refuses raises there as it
  does in `list(d.values())`: after `d['2'] = 'spam'`,
  `d == {}` was `False` and `{} | d` returned the raw values, and both now
  raise `ValueError`. `d.copy()` does not cast and does not raise. In
  `d | other` the items of `d` are taken over as they are stored, and so
  are those of an `other` of the same class with the identical casts. Any
  other right operand goes through `update` and can raise from the casts:
  `LazyCastedDict(int, int) | {'spam': '2'}` raises the `ValueError` of the
  key cast, as `d.update({'spam': '2'})` does.
- Refuse a `key_cast` or `value_cast` that is neither `None` nor callable
  when a `CastedDict` or `LazyCastedDict` is created. `CastedDict({'a': 1})`
  returned `{}` in 4.2.2, because the mapping was taken for the key cast, and
  failed at the first store. `LazyCastedDict({'a': 1}).get('a', 'D')`
  returned `'D'` without any error. Both constructors now raise `TypeError`.
  The initial data still follows the two casts, as in
  `CastedDict(None, None, {'a': 1})`.
- Keep the bound of a `SliceableDeque` in its slices.
  `SliceableDeque(range(10), maxlen=5)[1:4].maxlen` was `None` in 4.2.2, so a
  slice of a bounded deque could grow without limit, and is now `5`. The
  bound is read through the `maxlen` descriptor of `collections.deque`, so
  a subclass with a `maxlen` property that reports another bound still gets
  slices with the bound the deque has. A slice
  is no longer created by calling the class with a generator. It is
  allocated and filled by `collections.deque` and gets a shallow copy of the
  instance attributes and slots, so a subclass with its own `__init__` or
  `__new__` signature keeps its items and attributes where 4.2.2 returned an
  empty deque or raised `TypeError`. Every slot that holds a value is
  copied through its own descriptor, here and in the `copy()` of a casted
  dict, which includes a slot that a subclass declares again under the same
  name, slots that were declared with an iterator and slots of a class whose
  `__slots__` entry was deleted later. The slots are found by the exact type
  of their descriptors, so another object in a class namespace is passed over
  without reading its `__class__`. The instance
  dictionary is read through the descriptor that stores it, and the
  method resolution order and the class namespaces through the descriptors
  of `type`, so a `__getattribute__` or a `__dict__` property that shows
  the instance dictionary as a read-only view, or a metaclass that hides
  the namespace of a class with slots or leaves it out of `__mro__`, does
  not change what is copied. A descriptor is used only in the namespace of
  the class it belongs to, so a subclass that stores the slot or the
  `__dict__` descriptor of an unrelated class under a name of its own
  copies like any other, where the copy raised `TypeError`.
- Slice a `SliceableDeque` in one pass. 4.2.2 looked every item of a slice up by
  its position, and a deque walks to a position from one of its ends, so `d[:]`
  took time quadratic in the length of the deque. A slice now reads the deque
  once, forwards or in reverse for a negative step, and the time is linear. The
  results are those of `list` slicing for every start, stop and step, as before.
  A subclass that overrides `__getitem__` keeps the lookup per item, so its
  slices hold what its own lookup returns, also when a metaclass reports the
  `__getitem__` of `SliceableDeque` for it. That lookup is subscription, as for
  an index, so a `__getitem__` stored on the instance is ignored by a slice as
  it is by an index, where 4.2.2 called it for every item of a slice. So does a
  deque base after `SliceableDeque` with a `__getitem__` of its own, which an
  index reaches through `super()`: every item of a slice goes through it, as in
  4.2.2. A subclass whose `__len__` reports another length than the deque stores
  gets the positions of that length from the stored items, as in 4.2.2, in both
  directions. A position past them is looked up by position as in 4.2.2, which
  raises `IndexError` on CPython. The parts of the slice are read before the
  length of the deque, so a part whose `__index__` method changes the deque
  gives the slice of the deque as it is after that, where 4.2.2 looked up
  positions of the old length and could raise `IndexError`.
- Read the index of `SliceableDeque.pop` as an integer. `SliceableDeque([10,
  20, 30]).pop(0.0)` returned `10` in 4.2.2 and `pop(None)` raised
  `IndexError`. Both now raise `TypeError`, as `list.pop` does, and an object
  with an `__index__` method is accepted. `pop(-3)` on that deque, the negative
  index of the first item, raised `IndexError` and now returns `10`. Every
  other integer still raises the documented `IndexError`. The first and the
  last item are found by the number of items the deque stores, not by a length
  that a `__len__` of a subclass reports: with a subclass that reports a length
  of 2 and stores `[10, 20, 30, 40]`, `pop(1)` removed 40 in 4.2.2 and now
  raises `IndexError`, `pop(-4)` and `pop(3)` raised `IndexError` and now
  remove 10 and 40, and `pop(-2)` still raises `IndexError`. The item is
  removed with the `pop` and `popleft` of `collections.deque` itself, so a
  deque base after `SliceableDeque` whose `pop` takes the first item no longer
  makes `pop(2)` on `[10, 20, 30]` return 10: it returns 30. Item assignment
  and deletion, `insert` and `remove` write with the methods of
  `collections.deque` itself as well: a deque base after `SliceableDeque` whose
  `__setitem__` writes position 0 made `d[1] = 99` on `[10, 20]` give `[99,
  20]` in 4.2.2, and it now gives `[10, 99]`. Their positions count the stored
  items too: on a subclass whose `__len__` reports 2 of 4 items, `d[-1] = 99`
  wrote the second item in 4.2.2 and now writes the fourth, and `d[3] = 99`
  raised `IndexError` on PyPy and now writes the fourth. The results and errors
  of a plain deque are those of 4.2.2. Only a subclass that needs it gets these
  writes as methods: `SliceableDeque` itself, and a subclass without such a
  base or `__len__`, keeps the slots of `collections.deque`, as in 4.2.2, so
  its writes cost what they cost there. This is decided when the class is
  created, so a `__len__` or a write given to a class later is not seen. The
  `__len__` is found in the namespaces of the classes, as `len` finds it, so a
  metaclass that reports the `__len__` of a deque for the class, as a property,
  does not hide one of a subclass: `d[-1] = 99` wrote the second item for it in
  4.2.2 as well, and now writes the fourth.
- Raise `IndexError` for an index beyond the index size in a
  `SliceableDeque`. `SliceableDeque([1])[2**70]` raised `OverflowError` in
  4.2.2, where `collections.deque([1])[2**70]` raises `IndexError` with the
  same message, so an `except IndexError` around a lookup missed it. Only
  the size of the index is reported that way: an `OverflowError` that the
  `__index__` method of an index raises itself still comes through as it
  is, and so does one that a deque base after `SliceableDeque` with a
  `__getitem__` of its own raises, for an index as for a slice. Such a base
  gets an index other than a slice as the caller gave it, as in 4.2.2, so one
  that maps an `IntEnum` member to a position of its own still finds it.
- Compare a `SliceableDeque` with a set by its items and their number.
  `SliceableDeque([1, 1, 2]) == {1, 2}` was `True` in 4.2.2 and is now
  `False`, because a deque that repeats an item is not a set of two items.
  A `frozenset` is compared like a `set`:
  `SliceableDeque([1, 2]) == frozenset({1, 2})` was `False` and is now
  `True`. A deque without duplicates still equals the set of its items in
  any order.
- Refuse an `on_duplicate` for `UniqueList` that is not `'ignore'` or
  `'raise'`. `UniqueList(1, 2, on_duplicate='Raise')` was accepted in 4.2.2
  and then ignored duplicates in `append`, `insert` and `extend` while slice
  assignment raised `ValueError: Duplicate values: {2}`, a mix of both modes.
  It now raises `ValueError`.
  The policy has to be a string, and an object that only compares equal to
  `'ignore'` or `'raise'` is refused as well.
  A subclass that sets an unknown value on the class gets the same
  `ValueError` when the list reads the policy.
- Keep the membership of a `UniqueList` in sync when a sort key changes the
  list. With `l = UniqueList(3, 1, 2)` and a key function that calls
  `l.append(99)`, `l.sort(key=f)` raises `ValueError` and restores `[1, 2, 3]`,
  as a `list` does. In 4.2.2 `99 in l` stayed `True` afterwards and
  `l.append(99)` was ignored. A sort ends with the items it started with, so
  `sort` now puts the membership of that moment back when it ends: `99 in l` is
  `False` and the value can be appended. A key function that calls `l.clear()`
  left a list of three items that reported none of them as a member, and they
  now stay members. An empty set stands in for the membership while the list is
  sorted, and the membership of that moment, which nothing changed, is put back
  and not built again from the items, so a subclass with its own `__iter__` and
  items that can no longer be hashed do not change it, and the sort takes no
  time in the length of the membership. An equal object of its own that a key
  function stored in place of a member does not stay the member, as it did in
  4.2.2. A key function sees an empty membership while the list is sorted, as
  the list is empty then: `v in l` is `False` where 4.2.2 answered from the
  membership of before the sort, and an append of a member in a key function
  goes to the empty list, so `sort` raises `ValueError` as for any other write,
  where 4.2.2 ignored it. A list base after `UniqueList` whose own `sort`
  changes the items, by appending after the sort for example, leaves other
  objects in the list. The membership then follows what left and entered the
  list, compared by identity, so only the items that entered are hashed. When
  one of them cannot be a member, `sort` puts back the list and the membership
  of before the sort and raises the error. Such a base gets the positional and
  keyword arguments the caller passed, the keywords in their order, and no
  others, as in 4.2.2, so a `sort` of its own without parameters still works
  when `l.sort()` leaves them out, and one with a parameter of its own gets
  `l.sort(True)` or `l.sort(descending=True)`. Without such a base, `sort` hands
  those to `list.sort` as they are, which refuses them on CPython and takes
  `key` and `reverse` by position on PyPy. There a `reverse` by position is
  read before the sort, as one by keyword, so what its `__bool__` appends to
  the list stays a member: `l.sort(None, flag)` with a flag that appends 99
  left 99 stored but no member, and `l.append(99)` then stored it twice.
- Rebuild the membership of a `UniqueList` from the items it stores. When
  an item whose hash changed leaves the list, through `pop`, `remove`,
  `del` or an assignment, the membership is built again from the items
  that the list keeps, after the list is written, as in 4.2.2. A removal
  succeeds whether that build works or not, as in 4.2.2, and an assignment
  whose build fails puts the old item back and raises. A slice assignment
  builds that membership from the items the list will store, before the list
  is written, and raises without writing when it fails: `l[:] = [item]` on
  `UniqueList(item, on_duplicate='raise')`, after the hash of `item` changed,
  left two members for
  the one stored item in 4.2.2 and now leaves one. A list that
  `pickle` restores, or that `__setstate__` restores in any other way,
  builds its membership from the items it stores as well. 4.2.2 read the
  list through `__iter__` for both, so in a subclass whose `__iter__` skips
  items the skipped ones were no longer members: they were still in the
  list, `in` returned `False` for them and `append` added them a second
  time. The stored items are read now, through the `__iter__` of
  `list` itself, and all of them stay members. That holds for a list base
  after `UniqueList` with an `__iter__` of its own as well.
- Read the items that an item assignment, a slice assignment or a deletion
  on a `UniqueList` replaces or removes from the list itself, through the
  `__getitem__` of `list` and not through an overridden one, whether a
  subclass or a list base after `UniqueList` in the bases defines it. With
  `l` a subclass whose `__getitem__` returns the first
  item for any index, holding `[1, 2, 3, 4]` with `on_duplicate='raise'`,
  `l[1] = 9` left `[1, 9, 3, 4]` in 4.2.2 with 2 still a member and 1 no
  longer one, so `l.append(1)` added a second 1, and it now leaves 1, 3, 4
  and 9 as members. `l[1] = 1` stored `[1, 1, 3, 4]` and now raises
  `ValueError`. `del l[1]` left 1 out of the membership and 2 in it, and now
  leaves 1, 3 and 4. `l[1:3] = [8, 9]` raised `TypeError` and now stores
  `[1, 8, 9, 4]`. `del l[1:3]` deleted the items, then raised `TypeError`
  with 2 and 3 still members, and now leaves `[1, 4]` with those two as
  members.
- Check the slice before the values in a slice assignment to a
  `UniqueList`. `UniqueList(1, 2, 3, on_duplicate='raise')[::0] = 5` raised
  `TypeError` for the value in 4.2.2 and now raises the `ValueError` for the
  zero step, as a `list` does. A part of the slice with an `__index__`
  method is read once, where 4.2.2 read it for the lookup and again for the
  assignment and could replace other items than it had looked up. The items
  to replace are still read after the values have been produced, so values
  from a generator that changes the list leave the membership in sync. The
  values are no longer hashed after the list has changed: a `__hash__` that
  raised at that point left the replaced items behind as members in 4.2.2,
  so they could not be added again, and it now raises before anything
  changes. The membership after the assignment is built before the list
  is written as well, so no `__eq__` runs after it. With `a` and `b` two
  items of the same hash and an `__eq__` of `a` that raises once position 1
  holds `r`, `l[1:2] = [r]` on `UniqueList(a, b, on_duplicate='raise')`
  stored `[a, r]` in 4.2.2, raised and left `b` a member. It now stores
  `[a, r]` with `a` and `r` as the members.
- Keep the list and the membership of a `UniqueList` in step when a write fails.
  An addition, `insert` and `append`, and a removal, `pop`, `remove` and `del`,
  write the list first and the membership after it, so a list base after
  `UniqueList` that refuses a write leaves the membership as it was. `insert`
  added the value to the membership before the list in 4.2.2 and took it out
  again by hashing it, which could raise, replace the error of the write and
  leave the value a member that `in` found and a retry refused. `append` added
  the value to the membership before the list as well and did not take it out
  when the list refused it, so a list base that refuses `l.append(v)`,
  `l.extend([v])` or `l += [v]` left `v` a member that was not in the list. An
  addition, `append`, `insert` and an item assignment through a list base, that
  cannot enter the membership after the write, because its `__hash__` or an
  `__eq__` that the set calls for two items of the same hash raises, takes the
  write back by position, which hashes and compares nothing, and raises that
  error. With `a` and `b` two items of the same hash and a list base whose
  `insert` makes the `__eq__` of `a` raise, `l.insert(1, b)` on `UniqueList(a)`
  stored `b` in 4.2.2 and now raises with `[a]` left. A removal, `pop`, `del`
  with an index or a slice and `remove`, keeps what it removed and returns its
  result whatever the membership does after the write, as in 4.2.2: when taking
  the items out raises or does not find them, the membership is built again from
  the items the list keeps, and when that raises as well it stays as it was.
  Several items, as for `del l[1:3]`, leave the membership in one step, and when
  that raises or misses and the rebuild raises as well, the removed items go
  back in, so the membership of before stays whole, where some items used to
  stay out of it. The items are hashed after the list is written, once each, as
  in 4.2.2, so a removal takes time in the number of items it removes, and an
  interruption such as `KeyboardInterrupt` from that `__hash__` comes after the
  write, as in 4.2.2. No `Exception` while the membership follows a removal
  reaches the caller, and an interruption that is not an `Exception`, such as
  `KeyboardInterrupt`, is raised once the membership is built from the items the
  list keeps, because swallowing it would be worse than losing the removed
  value. An item assignment is one write that changes the membership before the
  list: the new value enters it, then the old item leaves it, by the hash it had
  before, and only then is the list written. When the new value cannot enter,
  nothing has changed. When the old item cannot leave, the new value leaves
  again, or the membership is built from the stored items when that raises too,
  and the first error is raised with the later ones as its context. Each step is
  one operation on the set, so an assignment takes constant time, as in 4.2.2.
  When every way back raises, the new value stays a member that the list does
  not store, which is an accepted limit. With `a`, `b`, `c` and `r` items of one
  hash and an `__eq__` of `a` that raises once `r` is stored, `l[1] = r` on
  `UniqueList(a, b, c)` raised in 4.2.2 with `[a, r, c]` stored and `b` and `r`
  both members. It now succeeds with `[a, r, c]` stored and those three as
  members, because nothing is compared after the write. When `r` has a hash of
  its own, the assignment now succeeds with `b` no longer a member, where 4.2.2
  left `b` behind. Slice assignment builds its new membership before the list is
  written and installs it after, so a list base after `UniqueList` that reads
  the membership while it writes sees the membership of before the assignment,
  for a slice as for a single item. 4.2.2 counted the new values of a slice as
  members before the list held them. A new value that equals the item it
  replaces, but is another object, now becomes the member that stands for it,
  for a single item and for a slice. 4.2.2 kept the old item as the member, so
  after `l[0] = b` on `UniqueList(a)`, with `a == b`, a change to `a` once it
  had left the list made `b in l` false and let `l.append(b)` store `b` a second
  time. Whether a value equals the item is asked as the membership asks it, by
  hash and by `==` with the item on the left, never by `!=`: with an `__ne__`
  that answers False, `l[0] = b` on `UniqueList(a, b)` stored `b` twice in 4.2.2
  and now treats `b` as a duplicate. `remove` searches the stored items once, as
  `list.remove` does, and deletes the item it finds by its position. A list base
  after `UniqueList` with a `remove` of its own gets the value instead, as in
  4.2.2, and one with only a `__delitem__` of its own is not called by `remove`,
  as in 4.2.2. The error of a comparison is raised as it is, a `StopIteration`
  or a `ValueError` like the one of a miss included, and a value that is not in
  the list raises the `ValueError` of `list.remove` of CPython,
  `list.remove(x): x not in list`, as in 4.2.2. On PyPy, whose `list.remove`
  writes the value with its `repr` in that message, the message is the same as
  on CPython, so no `__repr__` of the value runs. `remove` searches the stored
  items once, in list order, with `operator.indexOf` over the iterator of `list`
  in C, and does not ask the membership, so it runs the comparisons of
  `list.remove` of 4.2.2, each once, and the error of a comparison is raised as
  `list.remove` raises it, with the list untouched: when the value itself is
  stored before the item whose comparison raises, it is found by identity and
  removed, as in 4.2.2, and a comparison that raises only the first time it runs
  is raised, where asking the membership first and searching after it ran it
  twice and removed the value. A value that cannot be hashed, or equals an item
  of another hash, is found the same way. A list base after `UniqueList` with a
  `pop` of its own decides which item `pop` removes: it gets the index object as
  it was given and the item it returns leaves the membership, as in 4.2.2. That
  item is hashed after the write, because it is not known before.
- Read the index of an item assignment, a deletion and an `insert` on a
  `UniqueList` once. With `l = UniqueList(1, 2, 3)` and an index whose
  `__index__` method returns 0 the first time and 1 after that, `l[index] = 9`
  left `[1, 9, 3]` in 4.2.2, with 2 still a member and 1 no longer one, so
  `l.append(1)` added a second 1. It now leaves `[9, 2, 3]` with those three as
  members. `del l[index]` left `[1, 3]` with 2 and 3 as members and now leaves
  `[2, 3]`. `del l[index:]` left `[1]` without any member and now leaves an
  empty list. An index that was out of range the second time it was read made
  the assignment and the deletion raise `IndexError` in 4.2.2, and both now use
  the position of the one read. `l.insert(index, 9)` with an `__index__` method
  that calls `l.clear()` left `[9]` without any member, and 9 is a member now.
  `insert` reads the index before it looks at the value, as a `list` does, so an
  `__index__` method runs for a duplicate value as well, where 4.2.2 ignored or
  refused the duplicate first. The `__index__` method is looked up in the
  namespaces of the class of the index and its bases, where the interpreter
  finds it, so a metaclass that hides it from `hasattr` does not make an
  assignment, a deletion, `pop` or a slice read it twice. A list base after
  `UniqueList` with an `insert`, `__setitem__`, `__delitem__` or `pop` of its
  own gets the index object as it was given, as in 4.2.2, so that it can read it
  itself: on that path the index is read as in 4.2.2.
- Keep the membership of a `UniqueList` in step with a list base after it in
  the bases that does its own write. Such a base, a mixin between `UniqueList`
  and `list` with an `insert` of its own, still gets the write through
  `super()`. The membership now follows what really left and entered the list,
  compared by identity, after the base returns and after it raises. For a write
  that adds, replaces or reorders items, when that fails, because an item that
  entered cannot be hashed or the list holds a duplicate, the list and the
  membership of before the write are put back and the error is raised: the
  error of the base when it raised one, with the failure as its context, or the
  failure itself. With a base whose `insert` puts every value at the end, and a
  value whose second hash raises, `l.insert(0, v)` on `UniqueList(1, 2)` took
  back the item at position 0 and left `[2, v]` with 1 and 2 as members. It now
  raises with `[1, 2]` left, as 4.2.2 did. A base that inserts and then raises
  leaves the inserted item in the list and a member, where the error used to
  leave it out of the membership. A removal through such a base keeps what the
  base removed and returns its result, whatever the membership does: with a
  base whose `pop` removes the last item and then stores an unhashable
  placeholder, `l.pop()` returns the item, as in 4.2.2, and the membership of
  before stays. The same holds for every write that reaches such a base:
  `__init__`, `append` (and so `extend` and `+=`), `insert`, `pop`, `remove`,
  `clear`, `reverse`, item and slice assignment and `del`. A base whose `clear`
  keeps the first item left it in the list without being a member, and it stays
  a member now. A base whose `pop` returns another object than the one it
  removed left the removed one a member, and the membership now loses the
  object that left the list while `pop` still returns what the base returned. A
  base whose `__init__` stores an item of its own left it out of the
  membership, and it is a member now. While such an `__init__` runs, the writes
  it makes ask the items the list stores at that moment, so a base that empties
  the list and appends 1 keeps `[1]` on a second `__init__`, as in 4.2.2, and a
  base that keeps the items does not store 1 twice, as 4.2.2 did. The items
  that the `__new__` of a base stores are members as well, for a new list,
  `copy` and `pickle` alike. With a base whose `__new__` stores 1,
  `l.append(1)` on a new list stored `[1, 1]` in 4.2.2, and so did a list
  loaded by `pickle`. Both now keep `[1]`. `copy` and `pickle` with protocol 2
  and up carry the items of a list with such a base in its state, and put them
  in place of what that `__new__` stores, in their order: a copy of `[2, 1]`
  came back as `[1, 2]`, a copy with the policy `'raise'` raised `ValueError`
  for the 1, and a copy of a list that had removed the 1 got it back. The same
  holds for a subclass whose own `__new__` appends 1: `pickle` with protocol 2
  and up gave `[1, 1, 2, 3]` for `[1, 2, 3]` in 4.2.2. This holds for a class
  that keeps the `__reduce__`, `__reduce_ex__` and `__setstate__` of
  `UniqueList`: one that replaces any of them gets the description of 4.2.2 and
  the order of 4.2.2, and so does a class with a list base after `UniqueList`
  that defines `__reduce__` or `__reduce_ex__`, whose description is returned
  as it is. A class with a list base after `UniqueList` that defines
  `__setstate__` gets the description of 4.2.2 as well, so an item that this
  `__setstate__` stores stays, behind the items for `pickle` and in front of
  them for `copy`, as in 4.2.2. The same holds for a dict base after `CastedDict` or
  `LazyCastedDict` with a reducer of its own, whose two-part description
  raised `IndexError` in 4.2.2 as well. Every other list pickles as in 4.2.2,
  byte for byte.
  `extend`, `+=` and the values of `__init__` are one write through such a
  base: when the membership cannot follow the write of one value, the list and
  the membership of before the first value are put back and the error is
  raised, also when that write is part of an `extend` that the base itself runs
  from its `append`. With a base whose `append` stores 4 twice,
  `l.extend([3, 4])` on `UniqueList(1, 2)` now raises with `[1, 2]` left, where
  the write of 4 alone was taken back and `[1, 2, 3]` stayed. 4.2.2 did not
  notice the duplicate and stored `[1, 2, 3, 4, 4]`. `UniqueList` now defines
  `reverse`, which calls `list.reverse` without such a base. `__setstate__`,
  which `pickle` and `copy` call, builds the membership from the stored items
  when the `__setstate__` of such a base raises as well, where an item that
  base stored before it raised stayed out of the membership. When the stored
  items hold a duplicate or an item that cannot be hashed, the items and the
  membership of before the call are put back and the error is raised, where a
  duplicate used to stay in the list with one member for both. Putting back the
  list and the membership covers a write of such a base that runs another
  compound write, `__setstate__` or `__init__` of the same list from inside it
  as well: when the membership cannot follow the nested write, it is put back,
  and so is the write around it, whole. With a base whose `append` calls
  `__setstate__` for 4 and whose `__setstate__` appends a second 1,
  `l.extend([3, 4])` on `UniqueList(1, 2)` raises `ValueError` for the 1 with
  `[1, 2]` left. 4.2.2 did not notice that duplicate. A `__setstate__` of such a
  base is a write of its own: when a write that it runs is put back, so is the
  whole restore. A base that catches the error of the nested write keeps what it
  wrote, also when it raises another error after that. `sort`
  hands such a base the positional and keyword arguments of the caller
  unchanged. A write by index or slice and `pop` hand it the index or slice as
  it was given, and `remove` hands it the value, as in 4.2.2.
- Write the value in an error message of `UniqueList`, `CastedDict` and
  `LazyCastedDict` without calling a method of the value. The duplicate messages
  called `str` on the value, or `repr` on the set of duplicates, and the
  `on_duplicate` and cast messages called `repr`, so a `__str__` or `__repr__`
  that raised replaced the `ValueError` or `TypeError` with its own error. The
  value is now written per type from what it stores: builtin scalars, `Decimal`,
  `Fraction`, the `datetime` classes and classes as their `repr` writes them,
  containers item by item with at most 200 characters, and any other value by
  its type, as `<QualifiedName object>`. The messages for a `str`, a number, a
  `Decimal` and a `Fraction` are the ones of 4.2.2 up to a length, so
  `Duplicate value: spam` keeps its text. A `str` or a number whose text has
  more than 180 characters is cut after 180 and ends in `...`, and a set of
  duplicates shows its first 8 items followed by `...`, where 4.2.2 wrote them
  whole. Only the start of a long text is written, and an int of more digits
  than the default limit of `sys.set_int_max_str_digits`, 4300, is written by
  its size, as `<int of 66439 bits>`, also when a program has turned that limit
  off, because writing its digits takes more than linear time. A `Decimal` of
  more than 4300 digits is written as `<Decimal with too many digits to show>`,
  and a `Fraction` with a numerator or denominator of more as
  `<Fraction with too many digits to show>`, the wording of the converters of
  this package, so the work of an error message does not grow with the value. A
  `Fraction` is told by the slots of the class of that name in a `fractions`
  module, so one made before that module was loaded again is written the same
  way. Its name and module are compared as plain text, and only a class whose
  namespace holds no key of a `str` subclass is asked for the slots, so the
  `__eq__` of such a name or key does not run. A class name, a module name, the name of a `datetime` or `bytearray`
  subclass, however short the `bytearray`, and the name of a `timezone` are cut
  to what is left of the 180 characters before the message is written. The
  fields of a `datetime` value are read without calling a method of an `int`
  subclass that the classes written in Python, which PyPy uses, store for
  `fold`. On PyPy, whose `decimal` module is written in Python and reads the
  instance and the default context, a `Decimal` is written from its four stored
  fields, as its `__str__` writes them, without calling a method or reading a
  context. A `Decimal` subclass is written by its type there, and so is a
  `Decimal` of that module whose stored sign, digits or exponent is of a
  subclass of `int` or `str`, as the constructor from a tuple keeps them, or
  whose exponent has more than six digits. A duplicate of another type that
  4.2.2 wrote with `str`, such as a `datetime.date`, is now written as its
  `repr`, as `Duplicate value: datetime.date(2000, 1, 2)` where 4.2.2 wrote
  `Duplicate value: 2000-01-02`. A program can put any class in place of
  `datetime.date`, `datetime.timezone` or `decimal.Decimal`, under any name, so
  no class of those modules is trusted for what it is called. A field is read
  only through a slot of the class of the module, or a getter of C that belongs
  to a class of `_datetime`, told by identity, as a getter of another type, such
  as `__isabstractmethod__` of `property`, can run code, and a method is called
  only on the `Decimal` of `_decimal` and the `timezone` of `_datetime`, told by
  identity. Anything else, such as a `date` with a `year` property, a `Decimal`
  with the `__str__` of `object` or a `timezone` with a `__getinitargs__` of its
  own, is written by its type, as `<Day object>`, and its property or method is
  not run. The namespace of such a class is asked only when all its keys are
  exact `str`, and the module only through its namespace, compared key by key.
  The values of `datetime` and `timezone` written in Python, of PyPy, are
  written from the slots that their properties read.

### Special values in logger, terminal, import and exceptions

- Raise the `TypeError` of the built-in type when a class that combines
  `Logged` or `Logurud` with `int`, `float`, `str`, `bytes` or `tuple` gets
  a value that the type rejects (S1). With `class NI(Logged, int)` and
  `class NT(Logged, tuple)`, `NI([1])` and `NI(None)` returned `0` in 4.2.2
  and `NT(5)` returned `()`. They now raise `TypeError`, as `int([1])` and
  `tuple(5)` do. The same holds under a class with an `__init__` of its
  own: with `__init__(self, value)` in the body of `NI`, `NI(None)` and
  `NI([1])` returned `0` in 4.2.2 and raise `TypeError` now. A native
  allocator such as `int.__new__`, `float.__new__`, `str.__new__` or
  `tuple.__new__` rejects a value and an argument that is too many in the
  same way, so arguments that only `__init__` takes now raise its
  `TypeError` as well: with `__init__(self, value=0, name='spam')` in the
  body of `NI`, `NI(5, 'eggs')` returned `0` with the name `'eggs'` in
  4.2.2 and raises `TypeError` now. The constructor arguments are only
  left out of a second `__new__` call when they can belong to an
  `__init__`: the class has an `__init__` written in Python, the
  `__new__` is written in Python, also behind `functools.partial`, and it
  does not bind them. `object.__new__` never gets them, as before. A
  `TypeError` raised inside a `__new__` that took the arguments now
  propagates, where 4.2.2 called that `__new__` again without them. The
  two are told apart by the error itself: Python raises it at the call
  when the arguments do not fit the parameters, so its traceback has no
  frame below the caller, and an error from the body has one. An
  allocator behind `functools.partial` that raises from its body, and
  `int.__new__` running an `__int__` method that raises `TypeError`, now
  propagate the error, where 4.2.2 called them again without arguments
  and returned an instance with the default value, such as `0`. What
  `inspect.signature` reports is not used, so a `__new__` under
  `functools.wraps` or with a `__signature__` of its own is judged by the
  parameters it really has. `LoggedInt(5)`, `LoggedInt('7', base=8)` and a
  base `__new__` written in Python without parameters under a class with
  its own `__init__` keep their results. An object whose class has a
  `__call__` written in Python counts as written in Python, as a `__new__`
  and as an `__init__` (PR4-R8-01): with
  `__new__ = staticmethod(Allocator())` in a base, where
  `Allocator.__call__(self, cls)` returns `object.__new__(cls)`, and
  `__init__(self, value)` in the class, `Child(5)` creates the instance as
  in 4.2.2, where the branch raised `TypeError` before. The types of the
  objects decide, read through their own descriptors, so an object that
  only claims `functools.partial` or `staticmethod` as its `__class__`, or
  reports a `__code__`, counts by what calling it runs (PR4-R9-7). Such an
  object that runs `object.__new__` raises its `TypeError` like any native
  allocator, where 4.2.2 called it again without the value and created the
  instance. The traceback of the `TypeError` is read first, so an error
  from the body of the allocator is passed on before anything else is
  looked at, and when the `__init__` of the class cannot be read the
  `TypeError` is passed on as well, not the error of that lookup
  (PR85-R9-ALLOCATOR). The allocator is judged before the `__init__`, and
  the `__init__` is read from the namespaces of the class: only a
  function, a `staticmethod`, a `classmethod` and a `functools.partial`
  are looked through, and any other descriptor keeps the `TypeError`
  without its `__get__` running, so an `__init__` descriptor whose
  `__get__` raises `SystemExit` no longer replaces the `TypeError` of
  `Child(1, 2)` for an allocator that takes one value, which 4.2.2 raised
  as well (PR85-R15-INIT-ERROR-LOOKUP). Such a `__get__` counts only for
  an object of the type that owns it, and a `__get__` that is `None`
  counts as an unknown descriptor, so a descriptor that borrows the
  `__get__` of `staticmethod` keeps the `TypeError` of the allocator
  (PR85-R20-INIT-BINDER-RECEIVER). An `__init__` made with
  `functools.partialmethod` is judged by what its lookup gives in 4.2.2,
  worked out from the callable that it stores, so with an allocator that
  takes only the class the arguments reach that `__init__` as in 4.2.2,
  also for a builtin, a `functools.partial` or a `staticmethod` of a
  function written in Python (PR85-R20-INIT-PARTIALMETHOD). A
  `staticmethod` or `classmethod` of a native callable, such as
  `functools.partialmethod(staticmethod(print), 'value')`, keeps the
  `TypeError` of the allocator, where 4.2.2 retried and called it
  (PR85-R22-PARTIALMETHOD-STATICMETHOD-DOCS). A class namespace on the way, of the class, of
  the `__init__` or of the callable that it stores, is only read when its
  keys are all exact `str`, so no `__eq__` of a key runs and such a class
  keeps the `TypeError` of the allocator
  (PR85-R21-PARTIALMETHOD-CALLABLE-LOOKUP).
- Give every `Logged` class the logger of its own name from the first use on
  (S14). With `class A(Logged)` and `class B(A)`, `A.info('x')` before any
  instance raised `AttributeError` in 4.2.2, and after `A()` the name of
  `B.logger` was `'__main__.A'` until `B()` ran. `A.info('x')` now logs, and
  `B.logger.name` is `'__main__.B'` at every moment. The logger is created
  on the first read of `logger` on the class or at the first instance,
  never when the class is defined, so a later `logging.config.dictConfig`
  still finds no logger to disable. The name stays the identity of the
  logger, because logging configuration refers to it: two classes with the
  same module and name share one logger, its level and its handlers, also
  when one is a subclass of the other such as
  `type(A.__name__, (A,), {'__module__': A.__module__})`. In 4.2.2 they
  shared it as well once both had an instance. A `logger` that
  is assigned in a class body or on a class now wins for that class and
  its subclasses before and after instantiation: with `logger = custom` in
  the body of `Parent` and `class Child(Parent)`, `Child.logger` after
  `Child()` was a new logger named after `Child` in 4.2.2 and is `custom`
  now. The same goes for a mixin listed after `Logged`: with
  `logger = custom` in the body of `Configured` and
  `class Child(Logged, Configured)`, `Child.logger` was `custom` until
  `Child()` and a new logger named after `Child` from then on in 4.2.2,
  and is `custom` at every moment now. The default lookup comes before
  such a mixin in `__mro__`, so it looks the later classes up first, and
  creates no default logger when one of them has a `logger`. A logger
  assigned to `Logged` itself and deleted again brings the
  default loggers back: after `Logged.logger = custom` and
  `del Logged.logger`, every subclass without a logger of its own gets its
  default logger and can be instantiated, as 4.2.2 gave it one at every
  instance. The default comes from a private class after `LoggerBase` in
  the bases of `Logged` and `Logurud`, which `__bases__` and `__mro__` show.
  It caches the logger on each class. For a class whose metaclass is not
  `type` or `abc.ABCMeta` the cache is read from the namespace of the
  class through the descriptor of `type`, so a `__getattribute__` of the
  metaclass that refuses `__dict__` after the first lookup no longer
  breaks `Child.logger` and the log calls
  (PR85-R17-CLASS-NAMESPACE-HOOK).
  The test
  `test_subclass_inherits_class_body_logger` pinned the 4.2.2 outcome and
  changes with it. `Logurud` follows the same rules, so `MyClass.info('x')`
  works before `MyClass()`, where 4.2.2 raised `AttributeError`. A class
  that inherits both `Logged` and `Logurud` takes its default logger and
  its log methods from the one that comes last in `__mro__`, as 4.2.2,
  where that constructor assigned its logger last: `loguru` for
  `class Both(Logged, Logurud)` and `logging` for
  `class Both(Logurud, Logged)`, now also before the first instance
  (PR85-R10-LOGGER-01). The methods taken that way are found by the type
  of each attribute of the mixin, never by the `__class__` it reports
  (R13-C). They are taken for each class from its own `__mro__`, so in
  `class Child(Both, Other)`, with `Both(Logurud, Mid)` and `Other(Mid)`
  each overriding `info`, `Child().info` reaches `Other.info` as in 4.2.2
  instead of the `Mid.info` taken for `Both` (PR85-R15-INHERITED-DISPATCH).
  A log method taken that way gives the method of the class that it is
  reached through, so an `info` of `Child` that calls `super().info`
  reaches `Other.info` as in 4.2.2 too, and so does `Child.info` for a
  `Child` that has not been resolved yet (PR85-R20-LOGGER-COPIED-SUPER).
  A log call of such a mixed class is a little slower for it. A data
  descriptor, such as a property with a setter, is taken as one, so an
  assignment and a deletion through an instance of `Both` reach the setter
  and deleter of the property that the class of the instance finds, as in
  4.2.2 (PR85-R21-LOGGER-DATA-DESCRIPTOR). Their `__set__` and `__delete__`
  are bound through their own type before the call, so a `staticmethod`
  or `classmethod` gets what Python gives it, one set to `None` raises
  `TypeError` where a missing one raises `AttributeError`, and a read
  takes the value of the instance dictionary first when the descriptor
  has no `__get__` (PR85-R22-LOGGER-DESCRIPTOR-BINDING,
  PR85-R22-LOGGER-DESCRIPTOR-READ-PRECEDENCE). One case differs from
  4.2.2: on a class that mixes a logger into a class with a descriptor
  of its own, `super().name` returns an instance attribute of that name
  where 4.2.2 bound the method of the next class, because `super()` and
  a direct read reach the copy in the same way
  (PR85-R24-SUPER-INSTANCE-SHADOW). A class for which that
  hook does not run, because a base
  before the mixins has an `__init_subclass__` that skips `super()`, is
  resolved the same way from its own `__mro__` on first use, keeping
  what was assigned to it (PR85-R13-LOGGER-INIT-SUBCLASS). A log method that such a class defines itself and
  that calls `super()` reaches the `Logurud` method first, which hands the
  call on to the next class after `Logurud` in the MRO when `Logged` comes
  last, so it logs through `logging` as in 4.2.2 (PR85-R11-LOGGER-SUPER).
  An override of a class in between, such as `Intermediate(Logged)` in
  `class Both(Logurud, Intermediate)`, runs as it did in 4.2.2
  (PR85-R12-LOGGER-MRO). It gets the arguments of the caller as they are,
  a message by keyword included, because the lookup of the `Logurud`
  method returns the method of the next class before any argument is
  bound (PR85-R13-LOGGER-KEYWORD-MESSAGE). An override after `Logurud`
  on a class that logs through `loguru`, such as `Intermediate(LoggerBase)`
  in `class Both(Logurud, Intermediate)`, runs as it did in 4.2.2 as well.
  `LoggerBase` then translates the call for `loguru` once, and the record
  names the override (PR85-R14-LOGGER-COOPERATIVE). The type
  checkers accept the call on the class as well: `wraps_classmethod` now
  returns a type that binds `cls` on the class and on an instance, where
  basedpyright reported `Argument missing for parameter "msg"` for
  `A.info('x')`.
- Never hand the root logger to a `Logged` class (S15).
  `type(' ', (Logged,), {'__module__': ''})()` logged to the root logger in
  4.2.2, because `logging.getLogger` returns it for an empty name and for
  the name `'root'`, and a class with `__module__ = None` raised
  `AttributeError`. Such a name now becomes
  `'python_utils.logged.<qualname>'`, with `'unnamed'` for an empty
  qualified name, and the parts of the name go through `str()`, so the
  class with `__module__ = None` gets the logger `'None.<name>'`.
- Translate the `logging` arguments of the `Logurud` log methods for
  `loguru` instead of dropping them (S16). With `l` an instance of a
  `Logurud` class:
  - `l.info('pct %s', 5)` logged `'pct %s'` in 4.2.2 and logs `'pct 5'`
    now. A message without a `{` that comes with positional arguments is
    formatted with `%` under the rule of `logging`, so a single non-empty
    mapping is the operand itself and `l.info('%(id)s', {'id': 5})` logs
    `'5'`. Arguments that do not fit such a message raise the `TypeError`
    of the `%` operator, where 4.2.2 ignored them: `l.info('spam', 5)`
    logged `'spam'`. A message with a `{` is still formatted by `loguru`,
    so `l.info('{}', 5)` logs `'5'` as before, also when it contains a `%`.
    A call without positional arguments is logged as written, and a
    message that is not a string goes to `loguru` as the object it is, as
    before. A message object that comes with positional arguments raised
    the `ValueError` of `loguru` in 4.2.2, which cannot format an object,
    and is now formatted under the same two rules from its `str()`. The
    type of the message decides and a string is looked at by its stored
    text, so an object that only claims `str` as its `__class__` is such a
    message object, and the `__contains__` of a `str` subclass does not
    run. The `%` or `str.format` of a `str` subclass formats that stored
    text as well, never its `__str__`, so a subclass that stores
    `'value: %s'` and whose `__str__` gives `'{} {}'` logs `'value: 1'`
    for one argument (PR85-R10-LOGGER-02). A brace message of a `str`
    subclass in a call with `extra` or `exc_info` reaches `loguru` as a
    plain copy of its stored text, so its own `format` does not run, where
    4.2.2 and the forwarded calls without those hand `loguru` the subclass
    itself (PR85-R11-LOGGER-BRACE). What
    the log method formats itself is converted with `str()` once, and
    formatted, only when `loguru` emits the record: with
    every sink at `INFO`, `l.debug('%s', value)` does not call
    `value.__str__`, and `l.debug('spam', 5)` raises nothing. That holds
    for a call that `loguru` rejects before it builds the record: below
    the level of every sink, from a disabled module or without a sink. The
    `filter` of a sink runs after the message has been formatted, so with
    one sink at `DEBUG` whose filter rejects every record,
    `l.debug('%d', 'bad')` still raises the `TypeError` of `%`. The text
    reaches `loguru` as the one lazy argument of the message `'{}'`, so
    `record['template']` is `'{}'` for `l.info('pct %s', 5)`, where 4.2.2
    had `'pct %s'`. A sink filter or patcher that reads the template sees
    the message as written for every other call, as in 4.2.2.
  - `l.info('{', extra={'a': 1})` raised `ValueError` in 4.2.2 and logs
    `'{'` now, because `extra` no longer reaches `loguru` as a keyword
    argument.
  - `l.info('x', extra={'a': 1})` gave the record the extra
    `{'extra': {'a': 1}}` in 4.2.2 and gives it `{'a': 1}` now, through
    `bind(**extra)`. Code that read `record['extra']['extra']` needs to
    read `record['extra']`. An empty `extra` adds nothing, where 4.2.2
    added `{'extra': {}}`. The test `test_logurud_keeps_explicit_extra`
    pinned the nested form and changes with it. Because the values are
    bound, a patcher of the core or of a class-body logger sees every one
    of them and can redact it. A key of a `str` subclass is bound by the
    text it stores, so the record holds a plain `str` key and the check
    below holds for a key whose `__hash__` or `__eq__` lies. The one key that `bind` cannot take,
    `'_Logger__self'`, the name of its own first parameter after name
    mangling, is rejected: `l.info('x', extra={'_Logger__self': 1})` gave
    the record the extra `{'extra': {'_Logger__self': 1}}` in 4.2.2 and
    raises `TypeError` naming the key now, before anything is logged. The
    key is written by `str` itself, never by the `__repr__` of a `str`
    subclass. Only the parameters that a keyword can reach are reserved
    (PR4-R8-02): a class-body logger that wraps `loguru` with
    `bind(self, /, **values)` binds `extra={'self': 1}`, where the branch
    rejected the key `'self'`. Those parameters are read only from a
    `bind` that is a Python function or a bound method of one by its type,
    so a `bind` that only claims to be a method reserves nothing
    (PR4-R9-8). An `extra` that is not a mapping, or a key of it that is
    not a `str`, raises `TypeError` naming it before anything is logged
    (PR4-R9-1): `extra=[('a', 1)]` and `extra={1: 2}` gave the record the
    extra `{'extra': [('a', 1)]}` and `{'extra': {1: 2}}` in 4.2.2. That
    holds for a false `extra` such as `[]` too, and a mapping counts by its
    entries, which are read once, so one whose `__bool__` is false keeps
    its fields and an empty one is no `extra` (PR85-R9-EXTRA).
  - `l.info('x', exc_info=True)` logged no traceback in 4.2.2 and attaches
    the active exception now, through `opt(exception=...)`.
    `l.exception('x', exc_info=False)` and `l.exception('x', exc_info=None)`
    attached the exception in 4.2.2 and leave it out now. With
    `logger = loguru.logger.opt(exception=True, depth=1)` in the class
    body, `l.info('x', exc_info=False)` attached the active exception in
    4.2.2 and leaves it out now, with or without an `extra`. Without
    `exc_info` or with `exc_info=None` such a logger still attaches it.
  - `l.log(logging.INFO, 'x')` had the level name `'Level 20'` in 4.2.2 and
    has `'INFO'` now. The same goes for `DEBUG`, `WARNING`, `ERROR` and
    `CRITICAL`. Other numbers keep their anonymous `loguru` level, and the
    name of a level is passed on as before. A level of an `int` or `str`
    subclass counts by the value it stores, where 4.2.2 let `loguru` look
    it up through the `__hash__` and `__eq__` of the subclass, which could
    find another level. A level that is not an `int` or a `str` now raises
    `TypeError` before `loguru` is called.
    `l.log(20.0, 'x')` was passed on in 4.2.2, where `loguru` raised its
    own `TypeError` for it until level 20 had been logged once and logged
    the record under `'Level 20'` from then on, and did nothing at all
    without a sink. The message shows the level without running any code
    of it: `[10**5000]`, beyond the digit limit of CPython, is
    `[<int of 16610 bits>]` and an object of another class is
    `<Name object>`, so the error stays the `TypeError` about the level.
  - `stack_info` and `stacklevel` are still ignored, which the class
    docstring states.
  - A call that needs none of these translations goes to the logger of
    the class exactly as it did in 4.2.2: a message without positional
    arguments or a string with a `{` in it, with `exc_info` left out or
    `None` and without `extra`, and `l.exception('x')` with its default
    `exc_info`. A `loguru` logger from
    the class body keeps every `opt()` option for those calls, so with
    `logger = loguru.logger.opt(record=True, depth=1)` in the class body,
    `l.info('{record[level].name}')` logs `'INFO'`. The log method is one
    frame between the caller and `loguru`: a class-body logger without
    `opt(depth=1)` names the log method in those records, as it did for a
    call on the class in 4.2.2, now with the module `python_utils.loguru`
    where it was `python_utils.logger`. The translated calls (`%`
    formatting, an `exc_info` other than `None`, an `extra`) go through
    `opt()` with the options of the log method. They name the caller, and
    of a class-body logger they keep the bound values and the patchers, not
    its other `opt()` options.
  - A subclass that overrides `_log_kwargs` still sends its keywords to
    `loguru` with every call, as in 4.2.2, ordinary and translated calls
    alike, and `loguru` adds them to the extra of the record. With an
    override that returns `{'tenant': 'a'}`, `l.info('pct %s', 5)` logged
    `'pct %s'` with the extra `{'tenant': 'a'}` in 4.2.2 and logs `'pct 5'`
    with that extra now, and `l.info('x', extra={'b': 1})` gave the extra
    `{'tenant': 'a'}` and gives `{'b': 1, 'tenant': 'a'}` now, because the
    `exc_info` and `extra` of the caller are translated as above. The
    `_log_kwargs` of `Logurud` itself returned `{'extra': extra}` for an
    `extra` in 4.2.2 and returns `{}` now, so an override that adds to
    the keywords of its parent no longer nests the `extra` of the caller.
    The keywords also fill the fields of a message object with positional
    arguments whose text has a `{` in it: `l.info(Text('{tenant} {}'), 1)`,
    with a `Text` whose `str()` is that text, raised `loguru`'s
    `ValueError` in 4.2.2, as every message object with arguments did, and
    logs `'a 1'` now, as the string `'{tenant} {}'` does. A translated
    call goes to the `loguru` method of its own level, `error` for
    `l.exception`, as every call of these methods did in 4.2.2, and only
    `l.log` goes to the generic `log` of `loguru`. So a keyword named like
    the level parameter of that generic method, `_Logger__level`, reaches
    the extra of `l.info('x', exc_info=False)` as it did in 4.2.2.
- Reject a class that cannot be raised in `raise_exception` (S20).
  `raise_exception(int, 5)` returned a callable in 4.2.2 that raised
  `TypeError: exceptions must derive from BaseException` when it fired. The
  call itself now raises `TypeError`, because the class must be a
  `BaseException` subclass. The message shows the value without running
  any code of it, `10**5000` beyond the digit limit of CPython by its
  size and an object of another class by its type, so the error stays
  this `TypeError`. The
  arguments are still not checked early,
  since that would run the constructor of the exception one extra time:
  `raise_exception(ValueError, 'spam', a=1)` keeps returning a callable
  that raises the `TypeError` of `ValueError` when it fires, which the
  docstring now states. The parameter is annotated `type[BaseException]`
  instead of the `type[Exception]` of 4.2.2, so a typed
  `raise_exception(KeyboardInterrupt)` passes the type checkers as it
  passes at run time (PR85-R14-EXCEPTION-ANNOTATION).
- Raise the documented kind of error for three odd calls of `import_global`
  (S18). `import_global('.x', None, ImportError, {}, {})`, a relative name
  in a scope that names no package, spec or module, raised `KeyError` in
  4.2.2 and now gives the `ImportError` that `exceptions=ImportError`
  catches. A relative name in a scope that is no `dict` still raises the
  `TypeError: globals must be a dict` of 4.2.2 (PR4-R9-10).
  `import_global(None)` raised `AttributeError` and now raises
  `TypeError`, as every name that is not a string does. A `level` above
  `2**31 - 1`, such as `sys.maxsize`, raised `OverflowError` and now raises
  `ValueError`. The same goes for such a level next to a relative name,
  where the leading dots replace the level and 4.2.2 imported the name:
  `import_global('.formatters', level=2**31)` raises `ValueError`. So
  does `import_global('os', level=10**5000)`, whose message gives the
  level as `<int of 16610 bits>`, because CPython writes no int of more
  than 4,300 digits by default. A level of an `int` subclass is used by
  the number it stores, so the limit holds for a subclass whose `>` says
  otherwise, which 4.2.2 asked in `max(level, 0)`. In the same way a
  name, a requested name and the `__package__`, `__spec__.parent` or
  `__name__` of the scope that is a `str` subclass count by the text they
  store when `import_global` resolves the package: 4.2.2 called the
  `split` of a name, so one whose `split` lies imported another module.
  The import system itself compares `__package__` with
  `__spec__.parent`, and gets the stored text of a `str` subclass parent
  for it, so the `__eq__` or `__ne__` of that subclass no longer runs
  there, where it did in 4.2.2, and a parent whose text differs still
  gets the warning of the running interpreter (PR85-R11-IMPORT-PARENT). A requested name that only claims `str` as its
  `__class__` is skipped like any other name that is not a string, where
  4.2.2 passed it to `getattr`, which raised `TypeError`. The names of
  `modules` and `__all__` are copied to their stored text before they are
  hashed or compared, so `import_global('os', [Name('sep')])` with
  `class Name(str): __hash__ = None` imports `sep`, where 4.2.2 raised
  `TypeError` from `set(modules)`, and no `__hash__` or `__eq__` of such
  a name runs (PR85-R10-IMPORT-01). The names that `dir()` lists are
  sorted by their stored text when they are all strings, so the `__lt__`
  of a `str` subclass among what a `__dir__` of the module returns no
  longer runs, where 4.2.2 passed its error on. The sorted names then go
  into a set, as the sorted list of `dir()` did in 4.2.2, and are written
  to the scope in the order in which that set iterates them, which is the
  order of 4.2.2 and not the order of `dir()` itself
  (PR85-R11-IMPORT-DIR, PR85-R20-IMPORT-ORDER-DOCS). The namespace
  of a plain module is read without
  `dir()` only when every key is a plain `str`, and a listing with an
  entry that is no string is sorted as `dir()` sorts it, so a namespace
  with an `int` key raises the `TypeError` of that sort before anything
  is imported, as in 4.2.2 (PR85-R12-IMPORT-DIR-FASTPATH). An entry that is no string is
  hashed and skipped as in 4.2.2, so `import_global('os', ['sep', ['x']])`
  raises the `TypeError` of the list, as it did there. A
  scope that is
  a `dict` subclass is read for a relative import with the methods of
  `dict`, as `__import__` reads it, so none of the subclass runs
  (PR4-R9-12). The message of the
  `TypeError` for a name or a level shows it without running any code of
  it. A
  `level` that is not an `int` raises `TypeError` for a name without
  leading dots, whatever its value and the scope of the call are, as it
  did in 4.2.2 for every such level but a negative one:
  `import_global('os', level=-1.5)` imported `os` in 4.2.2 and raises
  `TypeError` now. A requested name that the module does not export is
  still skipped without an error, which the docstring now states. So is a
  name that `dir()` of the module lists but its lookup raises
  `AttributeError` for (PR4-R8-04), where 4.2.2 passed that
  `AttributeError` on. Any other error of such a lookup is still passed
  on, and so is every error of writing a name to the scope, such as the
  `AttributeError` of a read-only scope (PR85-R9-IMPORT-WRITE). For a
  name that `dir()` of the module lists, 4.2.2 passed that error on as
  well. For a name that the module only exports lazily, through `__all__`
  and a module `__getattr__`, 4.2.2 caught every error of the write
  together with the lookup and skipped the name: a scope that refused the
  write with `AttributeError` or `RuntimeError` got nothing and
  `import_global` returned as if the import had worked. That error is
  passed on now (PR85-R15-LAZY-WRITE-CHANGELOG).
- Show the value in the error messages of `raise_exception`,
  `import_global` and `Logurud.log` without running code of the caller
  (R9-ERROR-01). The messages are new in 5.0. A `__repr__`, a
  `__getattribute__` or a property of a metaclass of the value is never
  called, so its error cannot replace the one that is reported: a number,
  a text or a `bytes` value is written by its builtin type, a `Decimal`, a
  `Fraction` and a `datetime` value from what it stores, a class as
  `<class 'module.Name'>`, a list, tuple or dict item by item up to two
  levels, eight items and 200 characters, and every other object as
  `<Name object>`. A `Fraction` is recognised by the slots `_numerator`
  and `_denominator` of a class in a module named `fractions`, of any
  load of that module, so whether `sys.modules['fractions']` holds the
  same class does not matter (R13-B). A recognised class is remembered
  only while it lives (PR85-R21-FRACTION-CACHE-LIFETIME). Only as much of a long text, `bytes` value or int is
  written as the label shows, an int with more than 4300 digits is
  `<int of N bits>` even when `sys.set_int_max_str_digits(0)` lifted the
  limit, and once the 200 characters are used up nothing more is read
  (PR85-R9-LABEL-BUDGET). The same holds for the name of a class, of its
  module, of a `datetime` or `bytearray` subclass, of an attached
  `tzinfo` class and of a `datetime.timezone`, which are cut to the room
  that is left, and a `Decimal` whose digits may not fit in the label is
  `<Decimal object>`. The fields of a `datetime` value are copied as
  plain ints, so the `__bool__` of a fold that PyPy stores as an int
  subclass is never called (PR4-R9-ERROR-05). A class of `datetime` or
  `decimal` counts as the real one only when its qualified name is the
  name it is looked up by and no class after it in its order has that
  name, so with `datetime.date` rebound to a subclass whose `year` is a
  property, a value of that subclass is `<Name object>` and the property
  is never read (PR85-R15-LABEL-CLASS-TRUST). A field or method of such a
  class is read only when it is a native descriptor of the class that
  holds it, never one of `object`, whose `__str__` calls the `__repr__` of
  the class, or a function or property getter of the module itself, so an
  unrelated class named `date`, `timedelta`, `timezone` or `Decimal` with
  fields or methods of its own, put in place of the real one, is shown by
  its type and its code does not run. Where the `datetime` module written
  in C is loaded, as on CPython, a `datetime` class made at run time is
  never read at all. Elsewhere, and for `Decimal`, a class that builds its
  functions on the globals of the module itself is not told apart
  (PR85-R20-LABEL-CLASS-IDENTITY). A label reads the namespace
  of `datetime` or `decimal` only for a value with a class of that name,
  and of a class only when it is named `Fraction`, and asks a namespace
  for a name only when all its keys are exact `str`, so a key of a `str`
  subclass with the hash of that name never runs its `__eq__`. A class
  named `Fraction` with such a key is `<Fraction object>` (CVF-FINAL-01).
  The size of an int, of
  each part of a `Fraction` and of an `import_global` level is read with
  `int.bit_length` or compared through `int` itself before the number is
  copied, so an int too large to show or a level beyond the limit is
  never copied (PR4-R9-ERROR-06). A `Decimal` of the module written in
  Python, as on PyPy, is written only when its sign, digits, exponent and
  special flag hold the exact types and values that the module stores
  itself, so the int subclass exponent that `Decimal((0, (1,), e))` keeps
  as given never runs its `__add__`, and any other one is
  `<Decimal object>` (PR85-R10-DECIMAL-01). The label is written from
  those four fields by the rule of `Decimal.__str__` with the capital `E`
  of the default context, so no method of the `Decimal` runs and no
  context is read or made. It is written only for an `int` sign and
  exponent, `str` digits and a `bool` flag, and an exponent of at most
  six digits, so a `bool` sign or exponent, which that constructor keeps
  as well, and `Decimal('1E+1000000')` are `<Decimal object>` (R13-A). The type of a name or a
  level is checked by its real class, so an object whose `__class__`
  attribute claims `str` or `int` is rejected like any other object of
  its class. A plain `ImportError`
  of a multi-dot `import_global` name is raised again as
  `ModuleNotFoundError` with the stored message of the error, never its
  own `__str__`. Whether it is plain is decided by its type, so an
  `ImportError` that claims `ModuleNotFoundError` as its `__class__` is
  raised again as well (PR4-R9-9), where 4.2.2 passed it on as it was.
- Measure the terminal on standard input or standard error in
  `get_terminal_size` when standard output is redirected (S5). For
  `prog > file` or `prog 2>&1 | tee` in a terminal of 132 by 50, 4.2.2
  returned the default `(79, 24)` and the result is `(131, 50)` now: the
  real size minus one column, as for a terminal on standard output. When
  no stream is a terminal, the controlling terminal is measured, and its
  descriptor is closed again when its window size ioctl is interrupted,
  by a `KeyboardInterrupt` for one, where 4.2.2 left it open
  (PR85-R14-CONTROLLING-FD). These terminals are measured before the
  optional `blessings` library is asked, so with standard output
  redirected and a terminal of 132 by 50 on standard error the result is
  `(131, 50)` even when `blessings` would report `(100, 40)`
  (PR85-R14-TERMINAL-PROBE-ORDER). The
  size that the optional `blessings` library or `tput` reports is
  returned as it is, as in 4.2.2: `blessings` reporting `(100, 40)` gives
  `(100, 40)`, without a column taken off or `COLUMNS` and `LINES` put in
  its place, since both read those variables themselves
  (PR85-R10-DOCS-01). `COLUMNS`
  and `LINES` replace the dimension they give, so `COLUMNS=100` with a
  redirected standard output gives `(99, 50)` in that terminal, where
  4.2.2 gave `(99, 24)`. Without any terminal the result stays `(79, 24)`,
  and `tput` is only asked on a platform without the window size ioctl
  when standard input, output or error is a terminal or the `TERM`
  environment variable is set and not empty, because it prints the columns
  of a terminfo entry otherwise. `TERM` counts for a Windows Python in a
  Cygwin or mintty terminal, whose standard streams can be pipes. A
  process on such a platform with neither a terminal nor `TERM` gets
  `(79, 24)` without a `tput` call. Each `tput` call gets one second to
  answer. After that it is killed, waited for with the same limit, and
  counts as no answer, where 4.2.2 waited for it without a limit. So is a
  `tput` whose wait is interrupted, by a `KeyboardInterrupt` for one,
  before the interruption is passed on, and a kill that fails does not
  replace the error of the wait (PR85-R9-PIPE-INTERRUPT). Neither does
  an error of the cleanup after the wait, such as the `OSError` of the
  `os.dup` that writes the end token on a shared pipe when the descriptor
  table is full: the reader is finished and the write end closed each on
  its own, and such an error is raised only when the call would
  otherwise have succeeded (PR85-R10-PIPE-01). The token then never
  reaches the pipe, so where a selector can wait for a pipe, the thread
  that reads it waits in steps of a tenth of a second and stops once the
  parent gives the pipe up, which it does at once when `os.dup` fails,
  closing its end, also while a process that `tput` left behind holds the pipe open
  (PR85-R11-PIPE-ABANDON). On Windows, where no selector can wait for a
  pipe, the thread asks `PeekNamedPipe` how many bytes the pipe holds,
  reads only those, and stops in the same steps, where it stayed until
  such a process closed the pipe or ended. Elsewhere the parent signals the end of
  `tput` with a byte on a control pipe of the reader before it closes
  it, so a process that `tput` forked without `exec`, and that holds
  copies of both write ends, no longer costs the answer, and a reader
  that no signal reaches stops in the same steps once the parent gives
  it up (PR85-R12-PIPE-FORK). Its
  output goes to a pipe that a thread reads, and standard input and error
  to `os.devnull`. 4.2.2 read its pipes until their end, so a `tput` that
  leaves a process behind with those pipes open, such as `sleep 5 &` in a
  wrapper script, kept 4.2.2 waiting for that process. The parent now
  ends the reading itself once `tput` has ended, and the answer counts at
  once. The answer counts only when `tput` ends with status 0 and prints
  at most 64 bytes: a wrapper that printed `132` and exited with status 1
  gave `(132, 132)` from the `tput` lookup in 4.2.2, and so did one that
  printed `132` followed by a million spaces, after reading all of them.
  Both now count as no answer. No more than 64 bytes are kept and the
  rest is read and dropped, and a `tput` that prints more is killed at
  once: a wrapper that printed 50 MB and then slept kept 4.2.2 reading
  until it ended, and is stopped after the first bytes now, with no file
  in between that it could fill. The limit holds to the byte
  (R9-PIPE-01): the end of the reading is signalled through a pipe of its
  own, so a `tput` that prints 65 bytes and waits is killed at once, and
  the output that `tput` wrote before it ended is read without waiting
  for a descendant. On Windows, which cannot wait for two pipes, the
  signal is a token in the output pipe and the check lags by 15 bytes at
  most. The first byte of the token is nowhere else in it, so output that
  ends like the token begins still counts to the byte, where a token of
  one repeated byte let 65 bytes pass the limit of 64
  (PR85-R13-PIPE-TOKEN-OVERLAP). One deadline of one second covers the signal and the wait for
  the reader.
  4.2.2 started `tput` by its bare name, which Windows looks up in the
  working directory before `PATH`, as an empty, `.` or relative entry of
  `PATH` does on any platform: with `PATH=.:/usr/bin` and a `tput` in the
  working directory that printed `777`, the `tput` lookup gave
  `(777, 777)`. `tput` is now started by its absolute path, found in the
  absolute directories of `PATH` only (with the extensions of `PATHEXT` on
  Windows), and without one the size is the default. An entry of
  `PATHEXT` counts only as a bare extension, a `.` and more characters
  without a separator, a drive marker or `..`, and the file must lie
  directly in the directory that is searched (R9-SECURITY-01), so
  `PATHEXT=\..\Temp\evil.EXE` cannot lead out of a `PATH` directory.
  The window size of a redirected
  terminal is read as the unsigned numbers it consists of, so a terminal
  of 40,000 columns by 50 rows on standard error gives `(39999, 50)`.
- Stop importing `IPython` in `get_terminal_size`. 4.2.2 imported it on
  every call to look for a notebook, which loaded `IPython` on the first
  call wherever it was installed and cost a failed import on every call
  where it was not. A notebook has imported `IPython` already, so only a
  loaded `IPython` is asked now, with the same answer. Without `IPython`
  loaded, a call with `COLUMNS` and `LINES` set took 11 microseconds with
  4.2.2 on CPython 3.13 and takes 1.1 now, on the machine it was measured
  on.
- Never return a width or height of zero or less from `get_terminal_size`
  (S6). With `COLUMNS=1 LINES=24` the result was `(0, 24)` in 4.2.2 and is
  `(1, 24)` now, because the last column is only taken off when the width
  is above 1. A size from any source now counts only when both numbers are
  positive. The branch that reads `COLUMNS` and `LINES` itself returned
  `(-5, -5)` for `COLUMNS=-5 LINES=-5` when `shutil` failed, and such
  values now give `(79, 24)` when no terminal is attached. The ioctl probe
  checks every file descriptor on its own, so a terminal without a window
  size on standard input, which answers `(0, 0)`, no longer hides a sized
  terminal on standard error. A terminal on standard output that reports
  one number and a zero, such as 100 columns and 0 rows, is skipped as a
  whole: with a terminal of 132 by 50 on standard error the result is
  `(131, 50)`, and `(79, 24)` without one, where 4.2.2 returned `(99, 24)`.
  The same holds when `COLUMNS` or `LINES` gives the other number, so
  `LINES=30` on that terminal gives `(79, 30)` where 4.2.2 gave `(99, 30)`.
- Count the last column and row of the Windows console window (W1). The
  Windows branch of `get_terminal_size` computed `right - left` and
  `bottom - top` from window coordinates that are both inclusive, so a
  window of 80 by 25 came out as `(79, 24)`. It now computes
  `right - left + 1` and `bottom - top + 1`. When standard error is not a
  console either, the branch now opens `CONOUT$`, the screen buffer of the
  console that the process is attached to, measures its window and closes
  the handle again. `prog > out.txt 2> err.txt` in a console of 120 by 30
  gave `(79, 24)` in 4.2.2, since a Windows installation has no `tput` to
  ask, and gives `(119, 30)` now. A process without a console still gets
  the default. This branch is tested with a stubbed console buffer and was
  not run on Windows.
- Raise `ImportError` in `import_global` for a dotted name that does not
  end at a module (S17). `import_global('collections.OrderedDict')` copied
  12 method names of the class, such as `clear` and `copy`, into the global
  scope in 4.2.2, and `import_global('os.path.join')` did nothing without
  an error. Both now raise `ImportError` saying that the target is not a
  module, which `exceptions=ImportError` catches like any other. The type
  of the target decides, not the class it reports: an attribute that holds
  `unittest.mock.Mock(spec=types.ModuleType)` had its public methods, such
  as `assert_called`, copied into the scope in 4.2.2 and now raises the
  same `ImportError`. An object of another type still counts as a module when `sys.modules` holds it
  under the name that is imported, as it does for a module that replaced
  itself. The same object reached through another name is an attribute and
  raises the `ImportError`. The same rules decide whether a step of a
  dotted name can lead to a submodule: `import_global('pkg.fake.nope')`
  with `fake` such a `Mock` raised the `AttributeError` of the `Mock`,
  which has no `__name__`, past `exceptions=ImportError` in 4.2.2, and
  raises `ImportError` now. A submodule of an object that `sys.modules`
  holds under the name that led to it is imported under that name, so
  `import_global('pkg.fake.child')` imports `pkg.fake.child` once
  `sys.modules` holds such a `Mock` as `pkg.fake`, where 4.2.2 raised the
  same `AttributeError`. The `__name__` of a module on the way counts by
  its stored text when it is a `str` subclass, so a detached module whose
  name has a `__format__` that raises gives the `ImportError` of the
  missing submodule below it instead of that error, and a `__name__` that
  is no string names no submodule and gives the same `ImportError`
  (PR85-R13-IMPORT-PARENT-FORMAT). For a relative name, the package of the scope
  is read once, before the import, by the rule of the import system, and
  the import and the lookup in `sys.modules` both use that answer. Only a
  target that is not a module is looked up there, so a scope whose
  `__spec__.parent` answers once and then raises imports a module as it
  did in 4.2.2. `__import__` gets a copy of the scope with `__package__`
  set to that answer, so a `builtins.__import__` hook still finds
  `__name__` and the other names of the importing module, as in 4.2.2.
  The copy hashes no key again: a `dict` is copied with the hashes that
  it stores, so a key that has nothing to do with the import and whose
  hash fails once it is stored no longer makes the import fail, as it did
  not in 4.2.2. A `dict` subclass is copied from its storage with every
  string key as the text that it stores and without the keys that are no
  string, so a hook finds no such key in the copy of a subclass scope
  (PR85-R10-IMPORT-02). The names that the import system reads,
  `__package__`, `__spec__`, `__name__` and `__path__`, come into that
  copy from the reads of the resolution and from lookups in the scope,
  never from a `str` subclass key copied to its stored text, so a key
  that stores `'__spec__'` under another hash, which the import system
  does not find, does not give a hook a spec (PR85-R11-IMPORT-SCOPE). A
  `__spec__` of `None` that the lookup finds stays in the copy as `None`,
  as a hook read it in 4.2.2 (PR85-R12-IMPORT-SPEC-NONE). In that copy `__spec__` is a view of the spec of the caller, where 4.2.2
  passed the scope itself: its `parent` is the parent of the spec as it was
  read once, because with `__package__` set the import system reads
  `__spec__.parent` again to compare the two, and every other attribute,
  such as `origin`, `loader` and `name`, is that of the spec, so a hook
  that reads them gets what 4.2.2 gave it. A `__package__` that differs
  from that parent gets the warning of the import system itself, with the
  category and the message of the running interpreter, as in 4.2.2:
  `DeprecationWarning` on Python 3.12 and later and `ImportWarning` before
  and on PyPy, so `-W error::DeprecationWarning` stops such an import on
  Python 3.12 and later. The view is not the spec, so a hook that compares it
  with the spec by identity, `isinstance` or `==` finds a difference. The test `test_import_global_looks_an_attribute_up_once` used a
  list as its target and now uses a module.

### Special values in time, generators, aio and decorators

- Format an aware datetime in `format_time` on its own wall clock, with its
  offset, as @ShahadatTest proposed in PR
  [#68](https://github.com/wolph/python-utils/pull/68). 4.2.2 converted it
  to the local time zone and dropped the offset. `format_time(datetime.datetime(2000, 1, 2, 3, 4, 5,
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
  A `step` or `stop` of a class that is not built in but converts as a
  number, such as `numpy.int64`, is read once as well, as the exact int of
  its `__index__` or else the float of its `__float__`, the number its
  checks read, and each argument is converted once for all of its checks.
  A stop whose class also gives an exact ratio, by `as_integer_ratio` or
  by `numerator` and `denominator`, that its float rounds, as a
  `numpy.longdouble` of more precision can, is the `Fraction` of that
  ratio, and a value of a caller's class that refuses to be compared with
  it is read as a number for that comparison. Its own ordering no longer decides the direction of the
  count, and a `stop` that changes after the first value no longer moves
  the bound. The sums still use the caller's own step.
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
  never written: the items from there on are left out, as `[1, ...]`. An
  item whose text turns out longer than its room, as text with escaped
  characters such as NUL can, is left out whole as well, and a label too
  long for its brackets and its `...` is written again with less room for
  its items, so no item is ever cut in its middle. Any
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
  asking `asyncio.iscoroutine`, and an `asyncio.Future` or a future whose
  marker is a slot or a plain value is told without asking `__class__`.
  A future whose marker is a descriptor or a property is told by
  `asyncio.isfuture`, as in 4.2.2: it reads `__class__`, looks the marker
  up on that class first, and asks the instance only when the class
  lookup succeeds. The nan check of a `stop` of `acount`
  and of the other numbers no longer asks `numbers.Rational`: an int and
  a `Fraction` are told by their class, and a rational of another class,
  one registered with `numbers.Rational` included, by the float it
  converts to, which is never nan. A `Fraction` rate of `sample` is
  checked and compared by its numerator and denominator, with the result
  the `Fraction` gave, so the comparisons of `fractions.Fraction`, which
  ask `numbers.Rational`, do not run. The check of what `on_timeout`
  returns against `collections.abc.Awaitable` may still call the
  `__hash__` of the metaclass of its class for the cache of `ABCMeta`,
  as `isinstance` did in 4.2.2, so that a class registered with that
  abstract class keeps counting as one.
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
  generator still runs in the task of the consumer. Where the detector
  waits in a task of its own, a future that `__anext__` hands over, an
  `asyncio.Future` or another future that `asyncio.isfuture` takes, is
  waited for and cancelled itself and never hashed, a Future of another
  loop raises `ValueError` and is left alone, and a request that cannot
  be awaited raises `TypeError` without calling `on_timeout`, as
  `asyncio.ensure_future` had `asyncio.wait_for` do in 4.2.2. From
  Python 3.12 on a done future of another loop gives its result at a
  negative timeout, as `asyncio.wait_for` gave it there, and a pending one
  raises the `ValueError` where 4.2.2 waited for it without end. A future
  is told by the marker of the instance, as `asyncio.isfuture` tells it
  (by `asyncio.isfuture` itself when that marker is a descriptor), its
  loop is read as asyncio reads it, by `get_loop()` or else `_loop`,
  and a request whose `__await__` is None is refused like one without.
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
