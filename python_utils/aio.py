"""Asyncio equivalents of common synchronous helpers.

These bring ``itertools``-style ergonomics to ``async for``: ``acount`` is an
async counter, while ``acontainer`` and ``adict`` collect an async iterable
into a concrete container.
"""

import asyncio
import collections.abc
import contextlib
import decimal
import itertools
import math
import operator
import typing

from python_utils import _special

#: Numeric type (``int`` or ``float``) produced by ``acount``.
_N = typing.TypeVar('_N', int, float)
#: Element type of the async iterables being consumed.
_T = typing.TypeVar('_T')
#: Key type when collecting an async iterable of pairs into a dict.
_K = typing.TypeVar('_K')
#: Value type when collecting an async iterable of pairs into a dict.
_V = typing.TypeVar('_V')
#: Concrete collection returned by a custom container factory.
_C = typing.TypeVar('_C', bound=collections.abc.Collection[typing.Any])


def _is_finite(value: typing.Any) -> bool:
    """Tell whether a counter argument is neither nan nor infinite.

    A number of a built-in type is judged by the plain value it stores,
    which is the one that the count adds up, whatever the ``__float__``,
    ``is_finite`` or ordering of a subclass says. The value is a number
    that ``_entry_number`` read: a value it gave back unread is not asked
    here (TIME-R21-03).
    """
    value = _special.plain_number(value)
    if _special.is_a(value, int):
        # An int is always finite, and it can be too large for `isfinite`.
        return True
    if _special.is_a(value, decimal.Decimal):
        # Asked without a float in between: `Decimal('1e400')` is finite
        # where its float is infinity, and a signalling nan has no float.
        return decimal.Decimal.is_finite(value)
    if _special.is_a(value, complex):
        # Finite only when both parts are: `complex(inf, 0)` is infinite.
        # The float check refuses a complex number with `TypeError`.
        return math.isfinite(value.real) and math.isfinite(value.imag)
    try:
        return math.isfinite(value)
    except OverflowError:
        # Too large for a float, which only a finite number can be:
        # `Fraction(10**400)` for one.
        return True


def _check_number(value: typing.Any, name: str) -> None:
    """Raise ``TypeError`` for a value that ``itertools.count`` refuses.

    ``acount`` counted with ``itertools.count`` before, and that takes
    numbers only. Asking it keeps the same line between what counts and
    what does not: ``Decimal``, ``Fraction`` and complex numbers do, text
    and lists do not, although ``'a' + 2 * 'b'`` has a result.
    """
    try:
        itertools.count(value)
    except TypeError:
        raise TypeError(
            f'{name} must be a number, not '
            f'{_special.describe_class(value)}: '
            f'{_special.describe(value)}'
        ) from None


def _check_count_arguments(
    arguments: tuple[typing.Any, typing.Any, typing.Any],
    numbers: tuple[typing.Any, typing.Any, typing.Any],
) -> None:
    """Raise for arguments that give a count without end.

    ``arguments`` are ``start``, ``step`` and ``stop`` as they were passed
    in, for the messages, and ``numbers`` the numbers that
    ``_entry_number`` read from them once, for the checks, so a conversion
    of a caller's number is not asked again here (TIME-R20-01).

    Raises:
        ValueError: If the count would never end or never move.
    """
    start, step, stop = arguments
    start_number, step_number, stop_number = numbers
    if not _unread(start, start_number) and not _is_finite(start_number):
        raise ValueError(f'start must be finite: {_special.describe(start)}')
    if not _unread(step, step_number) and not _is_finite(step_number):
        raise ValueError(f'step must be finite: {_special.describe(step)}')
    if stop is None:
        return
    if not _unread(stop, stop_number) and _special.is_nan(stop_number):
        raise ValueError(f'stop must not be nan: {_special.describe(stop)}')


def _unread(argument: typing.Any, number: typing.Any) -> bool:
    """Tell whether ``_entry_number`` gave a caller's value back unread.

    That is a value of another class that converts to no number, or whose
    conversion failed at entry. It counts as finite and as no nan, as a
    failed conversion did in the checks, without converting it again: a
    second conversion could give another answer (TIME-R21-03).
    """
    return number is argument and not _special.is_plain(argument)


def _entry_number(value: typing.Any) -> typing.Any:
    """Read a ``step`` or a ``stop`` once, as the number it stands for.

    A number of a built-in type is the plain value it stores. A number of
    another type whose class converts it, such as ``numpy.int64``, is the
    int its ``__index__`` gives, exactly, or else the float its
    ``__float__`` gives, the float the finiteness and nan checks read
    (TIME-R10-03). A number whose class also gives its exact ratio, by
    ``as_integer_ratio`` or by an int ``numerator`` and ``denominator``,
    and whose float rounds that ratio, such as a ``numpy.longdouble`` with
    more precision than a float, is the ``Fraction`` of the ratio instead,
    so a bound just above a float is not rounded onto it (TIME-R20-02).
    Any other value, and one whose conversion fails, is returned as it is
    and keeps its own ordering.
    """
    if value is None or _special.is_plain(value):
        return value
    plain: typing.Any = _special.plain_number(value)
    if plain is not value:
        return plain
    cls: type[object] = type(typing.cast(object, value))
    # A float out of range overflows: `float(gmpy2.mpq(10**400))` for one.
    with contextlib.suppress(TypeError, ValueError, OverflowError):
        if _special.type_has(cls, '__index__'):
            return int.__add__(operator.index(value), 0)
        if _special.type_has(cls, '__float__'):
            number: float = float.__float__(float(value))
            ratio: tuple[int, int] | None = _exact_ratio(value, cls)
            if ratio is None or (
                math.isfinite(number)
                and float.as_integer_ratio(number) == ratio
            ):
                return number
            return _special.new_fraction(*ratio)
    return value


def _first_items(values: object, count: int) -> tuple[object, ...]:
    """Return a tuple as it is, or at most ``count`` items of an iterable."""
    if type(values) is tuple:
        return typing.cast('tuple[object, ...]', values)
    iterable: collections.abc.Iterable[object] = typing.cast(
        'collections.abc.Iterable[object]', values
    )
    return tuple(itertools.islice(iter(iterable), count))


def _exact_ratio(value: typing.Any, cls: type) -> tuple[int, int] | None:
    """Return the exact ratio of ints that a number of another class gives.

    It is asked of ``as_integer_ratio`` or else of ``numerator`` and
    ``denominator``, once, and taken only as two ints with a positive
    denominator. A result of ``as_integer_ratio`` that is no tuple is read
    for at most three items. None for a class without them, and for a
    number whose ratio fails, as that of an infinity or a nan does.
    """
    parts: typing.Any
    try:
        if _special.type_has(cls, 'as_integer_ratio'):
            ratio: typing.Any = value.as_integer_ratio()
            # At most three items are read of anything but a tuple, enough
            # to tell a pair, so an endless iterator is no endless read
            # (TIME-R21-04).
            parts = _first_items(ratio, 3)
        elif _special.type_has(cls, 'numerator') and _special.type_has(
            cls, 'denominator'
        ):
            parts = (value.numerator, value.denominator)
        else:
            return None
    except (TypeError, ValueError, OverflowError, AttributeError):
        return None
    if not (
        len(parts) == 2
        and _special.is_a(parts[0], int)
        and _special.is_a(parts[1], int)
    ):
        return None
    numerator: int = int.__add__(parts[0], 0)
    denominator: int = int.__add__(parts[1], 0)
    if denominator <= 0:
        return None
    return numerator, denominator


def _is_zero(step: typing.Any) -> bool:
    """Tell whether a step is zero by the number it stands for, not its truth.

    ``bool()`` asks a subclass for its own ``__bool__``, which can call a
    step of one false. ``step`` is the number that ``_entry_number`` read
    once: the plain value of a built-in number type, the one its sums add
    up, and the number that a number of another type converts to. Any
    other value is asked as it is. The exact float count does not ask
    here: it reads the step by its exact ratio.
    """
    return not step


def _descending(step: typing.Any, stop: typing.Any) -> bool:
    """Tell once whether a count with a ``stop`` counts down.

    ``step`` is the number that ``_entry_number`` read once, the one its
    finiteness was read from, so the ordering of a caller's step is never
    asked (TIME-R10-03, TIME-R20-01). A value that converts to no number
    is compared with 0 once, here, and not again for every value. A
    complex step raises the ``TypeError`` of that comparison, as it always
    did with a ``stop``. Without a ``stop`` the direction is not needed and
    nothing is compared.
    """
    if stop is None:
        return False
    descending: bool = step < 0
    return descending


def _refuse_zero_step(step: typing.Any) -> typing.NoReturn:
    """Raise the ``ValueError`` for a step of zero next to a ``stop``."""
    raise ValueError(
        f'step must not be zero when stop is given: {_special.describe(step)}'
    )


def _reached(value: typing.Any, descending: bool, stop: typing.Any) -> bool:
    """Tell whether ``value`` is at or past ``stop`` in counting direction.

    Args:
        value: The value of the count, a ``start`` as it was passed in or
            a value of the arithmetic of a caller's class included. One of
            a built-in number type is compared as the plain value it
            stores, read once here.
        descending: Whether the count goes down, from ``_descending``.
        stop: The bound as ``_count`` read it once, or None.
    """
    if not _special.is_plain(value):
        value = _special.plain_number(value)
    return _beyond(value, descending, stop)


def _beyond(value: typing.Any, descending: bool, stop: typing.Any) -> bool:
    """Tell whether a plain ``value`` is at or past ``stop``.

    ``_reached`` without the read of the plain value, for the values that
    the counts compute themselves from plain arguments.
    """
    if stop is None:
        return False
    # A count down has `stop` as its lower bound.
    reached: bool = value <= stop if descending else value >= stop
    return reached


def _exact_fraction(value: typing.Any) -> typing.Any:
    """Return a finite int, float or ``Fraction`` exactly, as a ``Fraction``.

    The ratio of a float or an int comes from ``float.as_integer_ratio`` or
    ``int.as_integer_ratio`` itself, which reads the stored value that the
    sums of a float or an int use. ``Fraction(value)`` asks a subclass for
    its own ``as_integer_ratio`` or ``numerator`` instead, and a subclass
    can give another value there than the one it adds with. A ``Fraction``
    of any load of ``fractions`` is made from the ``numerator`` and the
    ``denominator`` it gives, which the sums of a ``Fraction`` with a float
    read as well. ``Fraction(value)`` would ask ``numbers.Rational``
    first, which hashes the class of the value.

    Returns:
        A ``Fraction`` equal to the value that the sums of ``value`` use.
    """
    # Imported lazily, only a count with a float needs it.
    import fractions

    if _special.is_a(value, float):
        return fractions.Fraction(*float.as_integer_ratio(value))
    if _special.is_a(value, int):
        return fractions.Fraction(*int.as_integer_ratio(value))
    return fractions.Fraction(value.numerator, value.denominator)


def _exact_stop(stop: typing.Any) -> typing.Any:
    """Return ``stop`` as a bound that an exact ``Fraction`` compares with.

    Returns:
        A finite int or float as the ``Fraction`` of its stored value, and
        an infinite float as a plain float. A ``Fraction`` or a ``Decimal``
        as it is. A ``Decimal`` compares exactly with a ``Fraction``,
        whatever the decimal context is, and it is not converted to one:
        the ratio of ints of ``Decimal('1e999999999')`` has a billion
        digits. None for every other type, which only the rounded float is
        compared with.
    """
    if (
        _special.is_a(stop, decimal.Decimal)
        or _special.fraction_class(stop) is not None
    ):
        return stop
    if _special.is_a(stop, float) and not math.isfinite(float.__float__(stop)):
        # Infinity has no ratio, and a plain one compares with a Fraction.
        return float.__float__(stop)
    if _special.is_a(stop, (int, float)):
        return _exact_fraction(stop)
    return None


def _scaled_bound(
    exact_stop: typing.Any, denominator: int, descending: bool
) -> typing.Any:
    """Return what the numerators of a float count are compared with.

    A numerator ``n`` over ``denominator`` is at or past a ``Fraction``
    stop exactly when ``n`` is at or past the int that rounds the stop
    times the denominator towards the count, the ceiling for a count up
    and the floor for a count down. An infinity compares with an int
    exactly as it is.

    Args:
        exact_stop: A plain ``Fraction``, a plain float infinity or None.
        denominator: The denominator of every value of the count.
        descending: Whether the count goes down.

    Returns:
        An int, a float infinity, or None for no bound.
    """
    # Imported lazily, only a count with a float needs it.
    import fractions

    if type(exact_stop) is fractions.Fraction:
        scaled: fractions.Fraction = exact_stop * denominator
        return math.floor(scaled) if descending else math.ceil(scaled)
    return exact_stop


def _float_count(
    start: typing.Any, step: typing.Any, stop: typing.Any
) -> collections.abc.Iterator[typing.Any]:
    """Count in floats without adding up a rounding error.

    The value at ``index`` is the exact ``start + index * step``, rounded
    to a float once. Adding ``step`` again and again rounds every time,
    which drifts away from the exact value and stops moving altogether
    once the step is smaller than the distance between two floats. The
    first value is checked as that float and as ``start``, and yielded
    as ``start`` itself.

    Args:
        start: The first value: an int, a float or a ``Fraction``.
        step: The step: an int, a float or a ``Fraction``.
        stop: The bound, None for a count without one.
    """
    # Imported lazily, only a count with a float needs it.
    import fractions

    # The stored values, whatever a subclass says of its own ratio or its
    # truth. The direction and the zero check go by the same exact step.
    exact_start: fractions.Fraction = _exact_fraction(start)
    exact_step: fractions.Fraction = _exact_fraction(step)
    if stop is not None and not exact_step:
        _refuse_zero_step(step)
    descending: bool = exact_step < 0
    # The value at `index` is `(first + index * increment) / denominator`,
    # counted in ints. The true division of two ints rounds once, exactly
    # as `float()` of the `Fraction` does.
    denominator: int = math.lcm(
        exact_start.denominator, exact_step.denominator
    )
    first: int = exact_start.numerator * (
        denominator // exact_start.denominator
    )
    increment: int = exact_step.numerator * (
        denominator // exact_step.denominator
    )
    exact_stop: typing.Any = _exact_stop(stop)
    # A `Decimal` would need all of its digits as an int, so each value is
    # compared with it as a `Fraction` instead, and so is a subclass of
    # `Fraction`, whose own arithmetic is not asked.
    by_fraction: bool = not (
        exact_stop is None
        or type(exact_stop) is fractions.Fraction
        or type(exact_stop) is float
    )
    bound: typing.Any = (
        exact_stop
        if by_fraction
        else _scaled_bound(exact_stop, denominator, descending)
    )
    return _float_values(
        start,
        step,
        stop,
        _FloatCount(first, increment, denominator, bound, by_fraction),
        descending,
    )


class _FloatCount(typing.NamedTuple):
    """The ints of an exact float count, as ``_float_count`` sets it up.

    The value at ``index`` is ``(first + index * increment) / denominator``,
    and ``bound`` is what its numerator is compared with: an int, a float
    infinity, or None for no bound. With ``by_fraction`` the bound is a
    ``Decimal`` or a ``Fraction`` subclass, compared with the ``Fraction``
    of each value instead.
    """

    first: int
    increment: int
    denominator: int
    bound: typing.Any
    by_fraction: bool


def _float_values(
    start: typing.Any,
    step: typing.Any,
    stop: typing.Any,
    count: _FloatCount,
    descending: bool,
) -> collections.abc.Iterator[typing.Any]:
    """Yield the values of an exact float count, set up by its caller."""
    # Imported lazily, only a count with a float needs it.
    import fractions

    first: int = count.first
    increment: int = count.increment
    denominator: int = count.denominator
    bound: typing.Any = count.bound
    by_fraction: bool = count.by_fraction
    index: int = 0
    while True:
        numerator: int = first + index * increment
        value: typing.Any = (
            fractions.Fraction(numerator, denominator)
            if by_fraction
            else numerator
        )
        if _beyond(value, descending, bound):
            return
        item: float
        try:
            item = numerator / denominator
        except OverflowError:
            if stop is None:
                raise OverflowError(
                    f'value {index} of the count from '
                    f'{_special.describe(start)} in steps of '
                    f'{_special.describe(step)} is beyond the float range'
                ) from None
            return
        # Rounding can lift a value below `stop` onto it.
        if _beyond(item, descending, stop):
            return
        if not index:
            # The first value is `start` as it was passed in: an int stays
            # an int and `-0.0` keeps its sign, as for `itertools.count`.
            # A stop that is only compared with the float can lie between
            # that float and `start`, so `start` itself is compared too.
            if _reached(start, descending, stop):
                return
            item = start
        yield item
        index += 1


def _plain_count(
    first: object, increment: object, bound: object
) -> collections.abc.Iterator[typing.Any] | None:
    """Return the values of ``acount`` for plain arguments, or None.

    Plain means a plain ``int`` or ``float`` for ``start`` and ``step``,
    and None or a plain ``int`` or ``float`` for ``stop``, all finite
    except an infinite ``stop``. These need none of the checks by class of
    ``_count``, which gives them the same values, and the ratios of the
    float count are read from ``as_integer_ratio`` directly, the exact
    numerator and denominator that ``_exact_fraction`` reads in lowest
    terms. Any other argument, and one that ``_count`` refuses, gives None,
    and the caller takes ``_count``, which raises its error.
    """
    start_kind: type[object] = type(first)
    step_kind: type[object] = type(increment)
    stop_kind: type[object] = type(bound)
    # The same objects, typed for the plain int and float operations below.
    start: typing.Any = first
    step: typing.Any = increment
    stop: typing.Any = bound
    if not (
        (start_kind is int or start_kind is float)
        and (step_kind is int or step_kind is float)
        and (stop is None or stop_kind is int or stop_kind is float)
    ):
        return None
    if start_kind is int and step_kind is int and stop_kind is not float:
        # Exact ints, which `range` counts as the sums do.
        if stop is None:
            return itertools.count(start, step)
        if not step:
            _refuse_zero_step(step)
        return iter(range(start, stop, step))
    if start_kind is int and step_kind is int:
        # Ints next to a float stop take the checks of `_count`.
        return None
    # An int is finite, and `math.isfinite` overflows for a large one.
    if not (
        (start_kind is int or math.isfinite(start))
        and (step_kind is int or math.isfinite(step))
        and stop == stop
    ):
        return None
    return _plain_float_count(start, step, stop)


def _plain_float_count(
    start: float, step: float, stop: float | None
) -> collections.abc.Iterator[typing.Any]:
    """Set up ``_float_values`` as ``_float_count`` does, without a Fraction.

    ``start`` and ``step`` are finite plain ints or floats, at least one a
    float, and ``stop`` is None or a plain int or float that is no nan.
    """
    start_numerator: int
    start_denominator: int
    step_numerator: int
    step_denominator: int
    start_numerator, start_denominator = start.as_integer_ratio()
    step_numerator, step_denominator = step.as_integer_ratio()
    if stop is not None and not step_numerator:
        _refuse_zero_step(step)
    descending: bool = step_numerator < 0
    denominator: int = math.lcm(start_denominator, step_denominator)
    bound: typing.Any = None
    if type(stop) is float and not math.isfinite(stop):
        bound = stop
    elif stop is not None:
        stop_numerator: int
        stop_denominator: int
        stop_numerator, stop_denominator = stop.as_integer_ratio()
        scaled: int = stop_numerator * denominator
        # The floor of the scaled stop for a count down, else its ceiling.
        bound = (
            scaled // stop_denominator
            if descending
            else -(-scaled // stop_denominator)
        )
    return _float_values(
        start,
        step,
        stop,
        _FloatCount(
            start_numerator * (denominator // start_denominator),
            step_numerator * (denominator // step_denominator),
            denominator,
            bound,
            False,
        ),
        descending,
    )


def _wide_context(context: decimal.Context) -> decimal.Context:
    """Return a context of its own, with the widest exponents and no traps.

    It has the precision and the rounding of ``context``. What is computed
    in it signals nothing in ``context``.
    """
    return decimal.Context(
        prec=context.prec,
        rounding=context.rounding,
        Emax=decimal.MAX_EMAX,
        Emin=decimal.MIN_EMIN,
        traps=[],
    )


def _decimal_item(
    context: decimal.Context, start: typing.Any, step: typing.Any, index: int
) -> typing.Any:
    """Return ``start + index * step``, rounded once in ``context``.

    A fused multiply and add rounds only the sum, so ``-999 + 2 * 501`` is
    exactly 3, where rounding the product of 1002 to three digits first
    gave 1. The product is not rounded at all, so it does not have to fit
    the exponent range either. A float or a ``Fraction`` next to a
    ``Decimal`` goes to the operators, which refuse it in the sum as they
    always did. The product before that sum is computed in a
    context of its own, so it signals nothing: ``itertools.count`` never
    computed it.
    """
    # The types that `Context.fma` takes and computes the way `+` and `*`
    # do. A subclass of one of them gets here only when it inherits its
    # sums and products, so it is computed the same way.
    if (
        _special.is_a(start, int) or _special.is_a(start, decimal.Decimal)
    ) and (_special.is_a(step, int) or _special.is_a(step, decimal.Decimal)):
        return context.fma(index, step, start)
    with decimal.localcontext(_wide_context(context)):
        return start + index * step


def _rounded_decimal_item(
    start: typing.Any, step: typing.Any, index: int
) -> typing.Any:
    """Return ``start + index * step`` as the context of the caller rounds it.

    The value is computed in a copy of the current context without traps,
    so it has the precision, the rounding and the smallest exponent of the
    caller, and signals nothing there. A value that becomes subnormal is
    rounded to the digits the caller keeps of it: with a precision of 3 and
    ``Emin=-2``, ``0.0001 + 0.0000499`` is ``0.0001``.

    Only the largest exponent is raised, to the largest that ``decimal``
    has. That changes nothing for a value that the caller has room for. A
    value beyond its largest number has no rounded value there, only an
    ``Overflow`` signal, and is compared as rounded to its precision then.
    One past ``stop`` ends the count without that signal, as a value that
    is never yielded does, and one short of it is computed in the context
    of the caller, which signals as it did in 4.2.2.
    """
    context: decimal.Context = decimal.getcontext().copy()
    context.clear_traps()
    context.Emax = decimal.MAX_EMAX
    return _decimal_item(context, start, step, index)


def _decimal_digits(value: typing.Any) -> tuple[int, int] | None:
    """Return the adjusted exponent and the exponent of a finite number.

    Returns:
        For a finite ``Decimal`` its ``adjusted()`` and its exponent. For
        an int an upper bound of the first, from its bits, and 0. None for
        every other value, which adds no digits to the exact value. A
        subclass is read as the plain value it stores, so its own methods
        are not asked.
    """
    value = _special.plain_number(value)
    if _special.is_a(value, decimal.Decimal):
        if not value.is_finite():
            return None
        exponent: int = typing.cast(int, value.as_tuple().exponent)
        return value.adjusted(), exponent
    if _special.is_a(value, int):
        # log10(2) is just below 0.30103, so this is never too small.
        return value.bit_length() * 30103 // 100000, 0
    return None


def _exact_digits(
    start: typing.Any, step: typing.Any, stop: typing.Any, index: int
) -> int:
    """Return enough digits to hold ``start + index * step`` exactly.

    The sum is below ten to the power of one more than the larger of the
    adjusted exponents of ``start`` and ``index * step``, and none of its
    digits lies below the lowest exponent of ``start``, ``step`` and
    ``stop``. A float or a ``Fraction`` next to a ``Decimal`` counts as a
    single digit: the operators refuse it whatever the precision is.
    """
    start_digits: tuple[int, int] = _decimal_digits(start) or (0, 0)
    step_digits: tuple[int, int] = _decimal_digits(step) or (0, 0)
    stop_digits: tuple[int, int] | None = _decimal_digits(stop)
    exponents: list[int] = [start_digits[1], step_digits[1]]
    if stop_digits is not None:
        exponents.append(stop_digits[1])
    top: int = max(start_digits[0], step_digits[0] + len(str(index))) + 1
    return top - min(exponents) + 1


def _exact_decimal_item(
    start: typing.Any, step: typing.Any, stop: typing.Any, index: int
) -> typing.Any:
    """Return the exact ``start + index * step``, or None beyond the bound.

    The value is computed with the digits that ``_exact_digits`` estimates,
    but with no more than ``4 * prec + 100`` of the current context, as
    ``remap`` bounds its exact digits. A context of its own that traps
    ``Inexact`` proves that nothing was rounded, and a value that needs
    more digits is None, so the rounded value is compared instead.
    """
    context: decimal.Context = decimal.getcontext()
    exact: decimal.Context = decimal.Context(
        prec=min(
            _exact_digits(start, step, stop, index),
            4 * context.prec + 100,
            decimal.MAX_PREC,
        ),
        Emax=decimal.MAX_EMAX,
        Emin=decimal.MIN_EMIN,
        traps=[decimal.Inexact],
    )
    try:
        return _decimal_item(exact, start, step, index)
    except decimal.Inexact:
        return None


def _decimal_count(
    start: typing.Any, step: typing.Any, stop: typing.Any, descending: bool
) -> collections.abc.Iterator[typing.Any]:
    """Count with a ``Decimal`` ``start`` or ``step``, in its arithmetic.

    The first value is ``start`` itself, only compared with ``stop``,
    which is exact. Rounding ``start + 0 * step`` in the decimal context
    could overflow or flag a value that is never yielded. The formula and
    its rounding start at the second value.
    """
    # Formed in a context of its own, which signals nothing in that of the
    # caller, so that a float or a `Fraction` next to a `Decimal` is refused
    # by the operators before the first value, as it always was.
    _decimal_item(_wide_context(decimal.getcontext()), start, step, 0)
    if _beyond(start, descending, stop):
        return
    yield start
    index: int = 1
    while True:
        # Compared first, exactly: a value at or past `stop` ends the count,
        # also when the context of the caller would round it back or has no
        # room for it, and without a signal there. Where the exact value has
        # too many digits, it is compared as the context of the caller
        # rounds it.
        if stop is not None:
            bound: typing.Any = _exact_decimal_item(start, step, stop, index)
            if bound is None:
                bound = _rounded_decimal_item(start, step, index)
            if _beyond(bound, descending, stop):
                return
        # Rounded once, in the context of the caller, with its exponent
        # range, its traps and its flags. An underflow can round a value
        # onto `stop`.
        item: typing.Any = _decimal_item(
            decimal.getcontext(), start, step, index
        )
        if _beyond(item, descending, stop):
            return
        yield item
        index += 1


def _generic_count(
    start: typing.Any, step: typing.Any, stop: typing.Any, descending: bool
) -> collections.abc.Iterator[typing.Any]:
    """Count in the arithmetic of the arguments, a ``Fraction`` for one.

    ``start`` and ``step`` are plain ints and ``Fraction`` values here, so
    the first value of the formula equals ``start`` exactly and is checked
    like every other one.
    """
    index: int = 0
    while True:
        item: typing.Any = start + index * step
        if _beyond(item, descending, stop):
            return
        yield item
        index += 1


def _first_as_passed(
    start: typing.Any, values: collections.abc.Iterator[typing.Any]
) -> collections.abc.Iterator[typing.Any]:
    """Yield ``start`` as it was passed in for the first of ``values``.

    A count in the plain values of its arguments yields the first value as
    ``start`` itself, as ``itertools.count`` does: an int stays an int, and
    a subclass stays that subclass.
    """
    for _first in values:
        yield start
        break
    yield from values


def _additive_count(
    start: typing.Any, step: typing.Any, stop: typing.Any, descending: bool
) -> collections.abc.Iterator[typing.Any]:
    """Count by adding ``step`` again and again, as ``itertools.count`` does.

    Ints are exact that way. A complex number is counted this way, as it
    was by ``itertools.count``, because the product of the formula leaves
    the float range where the sum does not. A number with arithmetic of its
    own is counted this way too, because adding the step is all that
    ``itertools.count`` ever asked of it.
    """
    counter: itertools.count[typing.Any] = itertools.count(start, step)
    if stop is None:
        # Nothing to compare with, so every value is yielded as it comes.
        yield from counter
    else:
        while True:
            item: typing.Any = next(counter)
            if _reached(item, descending, stop):
                return
            yield item


def _additive_count_to_ratio(
    start: typing.Any, step: typing.Any, stop: typing.Any, descending: bool
) -> collections.abc.Iterator[typing.Any]:
    """Count by adding ``step``, up to a ``Fraction`` read at entry.

    A value of the caller's class that refuses to be compared with the
    ``Fraction`` is read as a number for that comparison, as
    ``_entry_number`` reads it, so the bound read at entry holds, a ratio
    that the float of the stop rounds included (TIME-R20-02, TIME-R21-02).
    """
    counter: itertools.count[typing.Any] = itertools.count(start, step)
    while True:
        item: typing.Any = next(counter)
        reached: bool
        try:
            reached = _reached(item, descending, stop)
        except TypeError:
            reached = _beyond(_entry_number(item), descending, stop)
        if reached:
            return
        yield item


#: The methods that the formula ``start + index * step`` calls.
_ARITHMETIC: tuple[str, ...] = ('__add__', '__radd__', '__mul__', '__rmul__')

#: The number types that the formula is written for.
_BUILTIN_NUMBERS: tuple[type, ...] = (int, float, complex, decimal.Decimal)


def _has_builtin_arithmetic(value: object) -> bool:
    """Tell whether a value adds and multiplies as a built-in number does.

    That is a value of ``int``, ``bool``, ``float``, ``complex``,
    ``Decimal`` or ``Fraction``, or of a subclass that inherits the sums
    and products of that type, and any ``float`` subclass. Another subclass
    that defines its own, and a number of any other class, can rely on its
    own ``__add__`` in a way that the formula does not respect.
    """
    if _special.is_one_of(value, _BUILTIN_NUMBERS):
        return True
    # A float converts exactly whatever arithmetic its class defines, so a
    # float subclass such as `numpy.float64` keeps the exact float count,
    # which ends where adding the step to a large float changes nothing.
    if _special.is_a(value, float):
        return True
    cls: type[object] = type(value)
    base: type
    for base in _BUILTIN_NUMBERS:
        if _special.is_a(value, base):
            return _same_arithmetic(cls, base)
    fraction: type | None = _special.fraction_class(value)
    return fraction is not None and _same_arithmetic(cls, fraction)


def _same_arithmetic(cls: type, base: type) -> bool:
    """Tell whether a class has the arithmetic of its built-in base.

    The methods are read from the namespaces of the classes, so no hook of
    a metaclass runs.
    """
    return all(
        _special.class_attribute(cls, name)
        is _special.class_attribute(base, name)
        for name in _ARITHMETIC
    )


def _count(
    start: typing.Any, step: typing.Any, stop: typing.Any
) -> collections.abc.Iterator[typing.Any]:
    """Yield the values of ``acount``, in the arithmetic that fits them.

    The checks, the direction and the bound are read once, here: a
    ``stop`` of a built-in number type is the plain value it stores, one
    of another type the number it converts to, and every value of the
    count is compared with that.
    """
    plain: collections.abc.Iterator[typing.Any] | None = _plain_count(
        start, step, stop
    )
    if plain is not None:
        return plain
    _check_number(start, 'start')
    _check_number(step, 'step')
    # One read of each argument for every check and for the bound, so a
    # conversion that answers differently each time is asked once
    # (TIME-R20-01). The sums keep the arguments themselves.
    start_number: typing.Any = _entry_number(start)
    step_number: typing.Any = _entry_number(step)
    stop_number: typing.Any = _entry_number(stop)
    _check_count_arguments(
        (start, step, stop), (start_number, step_number, stop_number)
    )
    stop = stop_number
    arithmetic: bool = _has_builtin_arithmetic(
        start
    ) and _has_builtin_arithmetic(step)
    if arithmetic and _counts_in_floats(start, step):
        # The float count tells a step of zero by its exact ratio. It counts
        # in the numbers read at entry, so a `Fraction` that changes while
        # another argument converts changes nothing (TIME-R21-01).
        floats: collections.abc.Iterator[typing.Any] = _float_count(
            start_number, step_number, stop
        )
        if start_number is start:
            return floats
        return _first_as_passed(start, floats)
    if stop is not None and _is_zero(step_number):
        _refuse_zero_step(step)
    descending: bool = _descending(step_number, stop)
    if not arithmetic:
        if _special.fraction_class(stop) is not None:
            # The values of a caller's class need not compare with a
            # ratio: a `numpy.longdouble` refuses a `Fraction` (TIME-R21-02).
            return _additive_count_to_ratio(start, step, stop, descending)
        return _additive_count(start, step, stop, descending)
    if _special.is_a(start, int) and _special.is_a(step, int):
        return _additive_count(start, step, stop, descending)
    if _special.is_a(start, complex) or _special.is_a(step, complex):
        # Counted as `itertools.count` counts it, once both parts of `start`
        # and `step` are known to be finite. The product of the formula
        # leaves the float range where the sum does not: `2 * step` is
        # infinite for a step of `complex(1e308, 0)`, while `-1e308` plus
        # that step twice is `1e308`.
        return _additive_count(start, step, stop, descending)
    # The built-in arithmetic in the plain values that the arguments
    # stored at entry, read once with the checks, so a subclass is never
    # asked for its own methods and a value that changed since is not read
    # again (TIME-R21-01).
    values: collections.abc.Iterator[typing.Any]
    if _special.is_a(start, decimal.Decimal) or _special.is_a(
        step, decimal.Decimal
    ):
        values = _decimal_count(start_number, step_number, stop, descending)
    else:
        values = _generic_count(start_number, step_number, stop, descending)
    return _first_as_passed(start, values)


def _counts_in_floats(start: typing.Any, step: typing.Any) -> bool:
    """Tell whether ``start`` and ``step`` make an exact float count.

    That takes a float, next to an int, a float or a ``Fraction``. A
    ``Fraction`` next to a float gives a float in every sum, so that is a
    float count as well. Counted in the arithmetic of Python,
    ``index * step`` is converted to a float before ``start`` is added and
    overflows where the value itself fits.
    """
    return (
        (_special.is_a(start, float) or _special.is_a(step, float))
        and _exact_number(start)
        and _exact_number(step)
    )


def _exact_number(value: object) -> bool:
    """Tell whether a value is an int, a float or a ``Fraction``."""
    return (
        _special.is_a(value, (int, float))
        or _special.fraction_class(value) is not None
    )


async def acount(
    start: _N = 0,
    step: _N = 1,
    delay: float = 0,
    stop: _N | None = None,
) -> collections.abc.AsyncIterator[_N]:
    """Async equivalent of ``itertools.count()``.

    Counts from ``start`` in steps of ``step``, sleeping ``delay`` seconds
    between values, and stops once ``stop`` (when given) is reached.

    With an int ``start`` and ``step`` the values are exact ints. As soon as
    one of the two is a float, next to an int, a float or a ``Fraction``,
    the value at ``index`` is the exact ``start + index * step``, rounded
    to a float once. A rounding error
    does not add up that way, so ``acount(0, 0.1, stop=1.0)`` yields ten
    values. The exact tenth one is above ``1.0``, because the float ``0.1``
    is slightly more than a tenth. Where the step is smaller than the
    distance between two floats, neighbouring values round to the same
    float and that float is yielded more than once: counting from ``1e16``
    in steps of ``1`` starts with ``1e16`` twice. ``Decimal`` arguments,
    and ``Fraction`` arguments without a float, count in their own
    arithmetic, by the same formula. A ``Decimal`` value is computed in
    the precision of the current context and only the value itself has to
    fit its exponent range, not ``index * step``. It is rounded once, after
    the sum and in that context, so a product with a digit too many cancels
    first and a value at the smallest exponent is not rounded twice. A
    value at or past ``stop`` ends the count before that rounding, so the
    context signals nothing for it unless the rounding alone brings it
    onto ``stop``. A value is
    computed when it is needed and not one ahead, as ``itertools.count``
    computes it, so the decimal context is not signalled for the value after
    the one that ends the count. That holds for every count by the formula.

    A complex ``start`` or ``step`` is counted as ``itertools.count`` counts
    it, by adding ``step`` again and again, once both of its parts are
    known to be finite. The formula would compute ``index * step`` first,
    which is infinite for ``2 * complex(1e308, 0)``, where
    ``acount(complex(-1e308, 0), complex(1e308, 0))`` yields
    ``(1e+308+0j)`` as its third value.

    A ``float`` subclass, such as ``numpy.float64``, is part of the float
    count whatever arithmetic it defines. Its value is read by
    ``float.as_integer_ratio`` itself, and that of an int next to it by
    ``int.as_integer_ratio``, so the ratio, truth or ordering that a
    subclass gives of itself changes neither the values, nor the direction
    of the count, nor the check for a step of zero. A ``Fraction`` step
    next to a float is zero by its ratio, and any other step by the value
    it stores, whatever its own ``__bool__`` says. Every argument of a
    built-in number type, a subclass included, is read once, as the plain
    value it stores, and the checks, the direction of the count, the
    comparisons with ``stop`` and the sums of the built-in arithmetic use
    that value, never the methods of the subclass.

    Another number whose class defines its own sums or products, a
    subclass of ``Decimal`` with an ``__add__`` of its own for one, and a
    number of any class that is not built in, is counted as
    ``itertools.count`` counts it, by adding ``step`` again and again. The
    formula would skip its ``__add__`` or need a product it may not have.
    Such a count keeps the checks of its arguments and of ``stop``, and it
    computes one value ahead, as ``itertools.count`` does. A step below the
    spacing of its values can keep it from reaching ``stop``.

    The first value is ``start`` as it was passed in, as it is for
    ``itertools.count``: ``acount(1, 0.5)`` yields the int ``1`` and then
    the float ``1.5``, a ``start`` of ``-0.0`` keeps its sign and a
    ``Decimal`` keeps its digits and its exponent. The formula gives the
    values after it. The first value is still checked against ``stop`` as
    it was passed in, and in a count without a ``Decimal`` also as the value
    of the formula. In a count with a ``Decimal`` it is never rounded in the
    decimal context, so a ``start`` with more digits than the precision, or
    beyond the largest number of the context, signals nothing and comes
    first as it is.

    Args:
        start: First value to yield, as it is.
        step: Amount added between successive values.
        delay: Seconds to ``asyncio.sleep`` between yields.
        stop: Exclusive bound, ``None`` counts forever. It is an upper bound
            for a positive ``step`` and a lower bound for a negative one, the
            way ``range`` reads it. The count ends as soon as the exact
            value or its rounded float reaches ``stop``, and also when a
            value no longer fits in a float. A ``Decimal`` value is
            compared exactly, and then as it is rounded in the current
            context. The exact value is computed with at most
            ``4 * prec + 100`` digits of that context: a value that needs
            more is compared as that context rounds it, with its precision
            and its exponent range, which can keep a step far below that
            precision from reaching ``stop``. A value beyond the largest
            number of the context is compared as rounded to its precision:
            past ``stop`` it ends the count without a signal, and short of
            it it signals ``Overflow`` there, as in 4.2.2.

    Yields:
        The successive counter values.

    Raises:
        TypeError: If ``start`` or ``step`` is not a number, by the rule of
            ``itertools.count``. It is raised when the first value is
            requested, as the ``ValueError`` is.
        ValueError: If ``start`` or ``step`` is nan or infinite, a complex
            one included when either part is, if ``stop`` is nan, or if
            ``step`` is zero while ``stop`` is given, as for ``range``. It
            is raised when the first value is requested.
        OverflowError: If a value no longer fits in a float and there is no
            ``stop`` to end the count.

    >>> async def demo():
    ...     return [i async for i in acount(stop=3)]
    >>> asyncio.run(demo())
    [0, 1, 2]
    """
    item: _N
    for item in _count(start, step, stop):
        yield item
        await asyncio.sleep(delay)


@typing.overload
async def acontainer(
    iterable: collections.abc.AsyncIterable[_T]
    | collections.abc.Callable[..., collections.abc.AsyncIterable[_T]],
    container: type[tuple[_T, ...]],
) -> tuple[_T, ...]:
    """Overload: collect the async iterable into a ``tuple``."""


@typing.overload
async def acontainer(
    iterable: collections.abc.AsyncIterable[_T]
    | collections.abc.Callable[..., collections.abc.AsyncIterable[_T]],
    container: type[list[_T]] = list,
) -> list[_T]:
    """Overload: collect the async iterable into a ``list`` (the default)."""


@typing.overload
async def acontainer(
    iterable: collections.abc.AsyncIterable[_T]
    | collections.abc.Callable[..., collections.abc.AsyncIterable[_T]],
    container: type[set[_T]],
) -> set[_T]:
    """Overload: collect the async iterable into a ``set``."""


@typing.overload
async def acontainer(
    iterable: collections.abc.AsyncIterable[_T]
    | collections.abc.Callable[..., collections.abc.AsyncIterable[_T]],
    container: collections.abc.Callable[[collections.abc.Iterable[_T]], _C],
) -> _C:
    """Overload: preserve the result type of a custom container factory."""


async def acontainer(
    iterable: collections.abc.AsyncIterable[_T]
    | collections.abc.Callable[..., collections.abc.AsyncIterable[_T]],
    container: collections.abc.Callable[
        [collections.abc.Iterable[_T]], collections.abc.Collection[_T]
    ] = list,
) -> collections.abc.Collection[_T]:
    """
    Asyncio version of list()/set()/tuple()/etc() using an async for loop.

    So instead of doing `[item async for item in iterable]` you can do
    `await acontainer(iterable)`.

    ``container`` may be any factory that accepts the collected items, such
    as ``frozenset`` or a custom function. Its concrete return type is kept.
    """
    iterable_: collections.abc.AsyncIterable[_T]
    if callable(iterable):
        iterable_ = iterable()
    else:
        iterable_ = iterable

    items: list[_T] = [item async for item in iterable_]

    return container(items)


async def adict(
    iterable: collections.abc.AsyncIterable[tuple[_K, _V]]
    | collections.abc.Callable[
        ..., collections.abc.AsyncIterable[tuple[_K, _V]]
    ],
    container: collections.abc.Callable[
        [collections.abc.Iterable[tuple[_K, _V]]],
        collections.abc.Mapping[_K, _V],
    ] = dict,
) -> collections.abc.Mapping[_K, _V]:
    """
    Asyncio version of dict() using an async for loop.

    So instead of doing `{key: value async for key, value in iterable}` you
    can do `await adict(iterable)`.

    """
    iterable_: collections.abc.AsyncIterable[tuple[_K, _V]]
    if callable(iterable):
        iterable_ = iterable()
    else:
        iterable_ = iterable

    items: list[tuple[_K, _V]] = [item async for item in iterable_]

    return container(items)
