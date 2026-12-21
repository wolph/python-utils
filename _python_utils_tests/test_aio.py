"""Tests for the async helpers in ``python_utils.aio``."""

import asyncio
import cmath
import datetime
import decimal
import fractions
import itertools
import math
import numbers
import time

import pytest

from _python_utils_tests import int_digits, loud, pretend
from python_utils import aio, types


@pytest.mark.asyncio
async def test_acount(monkeypatch: pytest.MonkeyPatch) -> None:
    """Count with a delay between yields until reaching ``stop``."""
    sleeps: types.List[float] = []

    async def mock_sleep(delay: float) -> None:
        """Record each requested delay instead of sleeping."""
        sleeps.append(delay)

    monkeypatch.setattr(asyncio, 'sleep', mock_sleep)

    async for _i in aio.acount(delay=1, stop=3.5):
        pass

    assert len(sleeps) == 4
    assert sum(sleeps) == 4


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop,expected',
    [
        (10, -2, 0, [10, 8, 6, 4, 2]),
        (0, -1, -3, [0, -1, -2]),
        (1.5, -0.5, 0, [1.5, 1.0, 0.5]),
        # Nothing to count when `start` is already past `stop`, in either
        # direction. This is what `range` does as well.
        (0, -1, 5, []),
        (5, 1, 3, []),
        (0, 2, 5, [0, 2, 4]),
    ],
)
async def test_acount_stop_follows_step_direction(
    start: float, step: float, stop: float, expected: types.List[float]
) -> None:
    """Count down to a lower ``stop`` when the step is negative."""
    limit: int = len(expected) + 5
    items: types.List[float] = []
    item: float
    # `acount` is annotated as a plain iterator, closing takes a generator.
    counter: types.AsyncGenerator[float, None] = types.cast(
        types.AsyncGenerator[float, None],
        aio.acount(start=start, step=step, stop=stop),
    )
    async for item in counter:
        items.append(item)
        # A counter that misses its `stop` never ends by itself.
        if len(items) == limit:
            break

    await counter.aclose()

    assert items == expected


#: More items than any bounded count in this module has.
LIMIT: int = 50

#: An int that no float can hold.
TOO_LARGE: int = 10**400


async def count(
    start: types.Any = 0,
    step: types.Any = 1,
    stop: types.Any = None,
    limit: int = LIMIT,
) -> types.List[types.Any]:
    """Collect at most ``limit`` values of ``acount``.

    A counter that misses its ``stop`` never ends by itself. The limit
    turns that into a list that is too long, so a test fails on it.
    """
    items: types.List[types.Any] = []
    # `acount` is annotated as a plain iterator, closing takes a generator.
    counter: types.AsyncGenerator[types.Any, None] = types.cast(
        types.AsyncGenerator[types.Any, None],
        aio.acount(start=start, step=step, stop=stop),
    )
    try:
        async for item in counter:
            items.append(item)
            if len(items) == limit:
                break
    finally:
        await counter.aclose()

    return items


async def first_value(
    start: types.Any = 0, step: types.Any = 1, stop: types.Any = None
) -> types.Any:
    """Request the first value of ``acount``, once.

    The arguments are checked on that request, so an error for them comes
    from this one call and not from a later value.
    """
    # `acount` is annotated as a plain iterator, closing takes a generator.
    counter: types.AsyncGenerator[types.Any, None] = types.cast(
        types.AsyncGenerator[types.Any, None],
        aio.acount(start=start, step=step, stop=stop),
    )
    try:
        return await counter.__anext__()
    finally:
        await counter.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop,expected',
    [
        # The step of 1 is half the distance between two floats here, so
        # the first two exact values round to the same float.
        (1e16, 1, 1e16 + 4, [1e16, 1e16, 1.0000000000000002e16]),
        (-1e16, -1, -1e16 - 4, [-1e16, -1e16, -1.0000000000000002e16]),
        (
            2.0**53,
            1.0,
            2.0**53 + 6,
            [
                9007199254740992.0,
                9007199254740992.0,
                9007199254740994.0,
                9007199254740996.0,
                9007199254740996.0,
                9007199254740996.0,
            ],
        ),
        # No intermediate value overflows, although `step * 2` would.
        (-1e308, 1e308, 1.6e308, [-1e308, 0.0, 1e308]),
        (1e308, -1e308, -1.6e308, [1e308, 0.0, -1e308]),
        # A value beyond the float range ends the count.
        (1e308, 1e308, float('inf'), [1e308]),
        (-1e308, -1e308, -float('inf'), [-1e308]),
    ],
)
async def test_acount_float_count_ends(
    start: float, step: float, stop: float, expected: types.List[float]
) -> None:
    """End a float count at ``stop``, however the values round."""
    items: types.List[float] = await count(start, step, stop)

    assert items == expected
    assert all(type(item) is float for item in items)


def exact_decimal(value: fractions.Fraction) -> decimal.Decimal:
    """Return the ``Decimal`` that equals a binary fraction, digit by digit."""
    with decimal.localcontext() as context:
        # The default 28 digits round a value such as `1 + 2**-54`.
        context.prec = 100
        return decimal.Decimal(value.numerator) / decimal.Decimal(
            value.denominator
        )


#: The exact second value of a count from 1.0 in steps of `2**-54`. As a
#: float it is 1.0 again, because the step is a quarter of the distance
#: between 1.0 and the next float.
SECOND: fractions.Fraction = fractions.Fraction(2**54 + 1, 2**54)

#: A bound between the exact second and third value of that count.
BETWEEN: fractions.Fraction = fractions.Fraction(2**55 + 3, 2**55)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'direction',
    [1, -1],
    ids=['up', 'down'],
)
@pytest.mark.parametrize(
    'bound,expected',
    [(SECOND, [1.0]), (BETWEEN, [1.0, 1.0])],
    ids=['second', 'between'],
)
@pytest.mark.parametrize(
    'convert', [fractions.Fraction, exact_decimal], ids=['fraction', 'decimal']
)
async def test_acount_exact_value_reaches_fraction_or_decimal_stop(
    direction: int,
    bound: fractions.Fraction,
    expected: types.List[float],
    convert: types.Callable[[fractions.Fraction], types.Any],
) -> None:
    """End when the exact value reaches a ``stop`` that is no float."""
    # The rounded values stay at 1.0 for three rounds, below the bound, so
    # only the exact value can tell that the bound was reached.
    stop: types.Any = convert(direction * bound)
    assert float(stop) == direction * 1.0
    assert stop != direction

    items: types.List[float] = await count(
        direction * 1.0, direction * 2.0**-54, stop
    )

    assert items == [direction * item for item in expected]


class _NoRatio(decimal.Decimal):
    """A ``Decimal`` that refuses to be written out as a ratio of ints."""

    def as_integer_ratio(self) -> types.Tuple[int, int]:
        """Fail, where an exponent of a billion would take all memory."""
        raise AssertionError('the stop was converted to a ratio of ints')


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop,expected',
    [
        (0.0, 1.0, f'1e{decimal.MAX_EMAX}', [0.0, 1.0, 2.0]),
        (0.0, -1.0, f'-1e{decimal.MAX_EMAX}', [0.0, -1.0, -2.0]),
        (0.0, 1.0, f'1e{decimal.MIN_EMIN}', [0.0]),
        (0.0, -1.0, f'-1e{decimal.MIN_EMIN}', [0.0]),
        (0.5, 0.5, '1.5', [0.5, 1.0]),
    ],
    ids=['huge', 'negative_huge', 'tiny', 'negative_tiny', 'ordinary'],
)
async def test_acount_decimal_stop_is_compared_as_it_is(
    start: float, step: float, stop: str, expected: types.List[float]
) -> None:
    """Compare a ``Decimal`` stop without writing it out as a fraction."""
    # The ratio of ints of `Decimal(f'1e{decimal.MAX_EMAX}')` has
    # `decimal.MAX_EMAX + 1` digits.
    # A comparison of the exact value with the Decimal itself has no use
    # for them.
    items: types.List[float] = await count(
        start, step, _NoRatio(stop), limit=3
    )

    assert items == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop',
    [
        (1.0, 1.0, f'1e{decimal.MIN_EMIN}'),
        (1.0, 0.5, f'9e{decimal.MIN_ETINY}'),
        (-1.0, -1.0, f'-1e{decimal.MIN_EMIN}'),
        (1.0, 1.0, f'-1e{decimal.MAX_EMAX}'),
        (-1.0, -1.0, f'1e{decimal.MAX_EMAX}'),
    ],
    ids=['tiny', 'tiniest', 'negative_tiny', 'negative_huge', 'huge'],
)
async def test_acount_decimal_stop_already_reached_ends_at_once(
    start: float, step: float, stop: str
) -> None:
    """End a count that starts past a ``Decimal`` stop without any cost."""
    # The stop lies between zero and the first value, or far on the other
    # side of it. Written out as a ratio of ints it would have a
    # denominator of a billion digits, which `_NoRatio` refuses to build.
    began: float = time.perf_counter()

    items: types.List[float] = await count(start, step, _NoRatio(stop))

    assert items == []
    assert time.perf_counter() - began < 1


@pytest.mark.asyncio
@pytest.mark.parametrize('direction', [1, -1], ids=['up', 'down'])
async def test_acount_float_count_with_infinite_decimal_stop(
    direction: int,
) -> None:
    """End a float count at the float range for an infinite ``Decimal``."""
    stop: decimal.Decimal = decimal.Decimal('Infinity') * direction
    items: types.List[float] = await count(
        direction * 1e308, direction * 1e308, stop
    )

    assert items == [direction * 1e308]


@pytest.mark.asyncio
async def test_acount_absorbed_step_stays_below_stop() -> None:
    """Never yield ``stop`` itself when rounding lifts a value onto it."""
    stop: float = 2.0**53 + 10
    items: types.List[float] = await count(2.0**53, 1.0, stop)

    assert len(items) == 10
    assert items == sorted(items)
    assert items[-1] == 2.0**53 + 8
    assert all(item < stop for item in items)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step',
    [
        (0, 0),
        (0, 0.0),
        (0, -0.0),
        (1.5, 0),
        (decimal.Decimal(0), decimal.Decimal(0)),
        (False, False),
    ],
)
async def test_acount_zero_step_with_stop(
    start: types.Any, step: types.Any
) -> None:
    """Raise for a step of zero with a ``stop``, as ``range`` does."""
    with pytest.raises(ValueError, match='step must not be zero'):
        await first_value(start, step, 3)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,expected',
    [(5, 0, [5, 5, 5]), (1.5, 0.0, [1.5, 1.5, 1.5])],
)
async def test_acount_zero_step_without_stop(
    start: float, step: float, expected: types.List[float]
) -> None:
    """Repeat the start forever without a ``stop``, as ``count`` does."""
    outcome: types.Any = await count(start, step, limit=3)
    assert outcome == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('stop', [None, 3])
@pytest.mark.parametrize(
    'start,step,message',
    [
        (float('nan'), 1, 'start must be finite'),
        (float('inf'), 1, 'start must be finite'),
        (-float('inf'), 1, 'start must be finite'),
        (decimal.Decimal('NaN'), 1, 'start must be finite'),
        (decimal.Decimal('-Infinity'), 1, 'start must be finite'),
        (0, float('nan'), 'step must be finite'),
        (0, float('inf'), 'step must be finite'),
        (0, -float('inf'), 'step must be finite'),
        (0, decimal.Decimal('Infinity'), 'step must be finite'),
    ],
    ids=str,
)
async def test_acount_rejects_nan_and_infinity(
    start: types.Any, step: types.Any, message: str, stop: types.Any
) -> None:
    """Raise for a start or step that never gets anywhere."""
    with pytest.raises(ValueError, match=message):
        await first_value(start, step, stop)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop,expected',
    [
        (0, 1, 3.5, [0, 1, 2, 3]),
        (0, 0.5, 2, [0, 0.5, 1.0, 1.5]),
        (0.5, 1, 3, [0.5, 1.5, 2.5]),
        (0, 1, float('inf'), [0, 1, 2, 3, 4, 5]),
        (0.5, 1, float('inf'), [0.5, 1.5, 2.5, 3.5, 4.5, 5.5]),
        (0, -1, -float('inf'), [0, -1, -2, -3, -4, -5]),
    ],
    ids=str,
)
async def test_acount_plain_arguments_match_the_exact_count(
    start: types.Any, step: types.Any, stop: types.Any, expected: list[float]
) -> None:
    """Count plain ints and floats as 5.0.0 does, next to a float stop."""
    items: types.List[types.Any] = await count(start, step, stop, limit=6)

    assert items == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('start', [0, 0.0])
async def test_acount_plain_arguments_reject_a_nan_stop(
    start: types.Any,
) -> None:
    """Raise for a nan stop, as 5.0.0 does, also for plain arguments."""
    with pytest.raises(ValueError, match='stop must not be nan'):
        await first_value(start, 1, float('nan'))


#: Complex numbers with a nan or an infinite part, real or imaginary.
NOT_FINITE_COMPLEX: types.List[complex] = [
    complex(float('nan'), 0),
    complex(0, float('nan')),
    complex(float('inf'), 0),
    complex(0, -float('inf')),
]


@pytest.mark.asyncio
@pytest.mark.parametrize('stop', [None, 3])
@pytest.mark.parametrize('value', NOT_FINITE_COMPLEX, ids=repr)
@pytest.mark.parametrize('position', ['start', 'step'])
async def test_acount_rejects_complex_that_is_not_finite(
    position: str, value: complex, stop: types.Any
) -> None:
    """Raise for a complex start or step with a part that is not finite."""
    # A complex number is finite only when both of its parts are. The
    # float check refuses a complex number with `TypeError`, which counted
    # as finite, so `complex(inf, 0)` was yielded as the first value.
    start: types.Any = value if position == 'start' else 0
    step: types.Any = value if position == 'step' else 1
    with pytest.raises(ValueError, match=f'^{position} must be finite: '):
        await first_value(start, step, stop)


class _Whole:
    """A number that ``int()`` converts and ``float()`` does not."""

    def __init__(self, value: int) -> None:
        """Store the value."""
        self.value: int = value

    def __int__(self) -> int:
        """Return the value, which makes this a number to ``itertools``."""
        return self.value

    def __add__(self, other: int) -> '_Whole':
        """Add an int."""
        return _Whole(self.value + other)

    def __eq__(self, other: object) -> bool:
        """Compare the values."""
        return isinstance(other, _Whole) and other.value == self.value

    def __hash__(self) -> int:
        """Hash the value."""
        return hash(self.value)


@pytest.mark.asyncio
async def test_acount_number_without_a_float_counts() -> None:
    """Count a number that the float check cannot ask, as before."""
    # `math.isfinite` raises `TypeError` for it, which is no reason to
    # refuse what `itertools.count` takes.
    outcome: types.Any = await count(_Whole(1), 1, limit=3)
    assert outcome == [
        _Whole(1),
        _Whole(2),
        _Whole(3),
    ]


@pytest.mark.asyncio
async def test_acount_finite_complex_counts() -> None:
    """Keep counting a complex start and step whose parts are finite."""
    outcome: types.Any = await count(1 + 1j, 0.5 - 1j, limit=3)
    assert outcome == [
        1 + 1j,
        1.5 + 0j,
        2 - 1j,
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step',
    [
        (complex(-1e308, 0), complex(1e308, 0)),
        (complex(-1e308, 0), 1e308),
        (-1e308, complex(1e308, 0)),
        (complex(-1e308, 1), 1),
    ],
    ids=['complex_step', 'float_step', 'float_start', 'int_step'],
)
async def test_acount_complex_adds_the_step(
    start: types.Any, step: types.Any
) -> None:
    """Count a complex number by adding the step, as ``count`` does."""
    # The product `2 * step` of the formula is infinite for a step of
    # 1e308, where the sum `-1e308 + 1e308 + 1e308` is not.
    expected: types.List[types.Any] = list(
        itertools.islice(itertools.count(start, step), 3)
    )
    items: types.List[types.Any] = await count(start, step, limit=3)

    assert [repr(item) for item in items] == [repr(item) for item in expected]
    assert all(cmath.isfinite(item) for item in items)


@pytest.mark.asyncio
@pytest.mark.parametrize('stop', [None, 3])
@pytest.mark.parametrize(
    'start,step,message',
    [
        ('a', 'b', 'start must be a number'),
        ('a', 1, 'start must be a number'),
        ([], 1, 'start must be a number'),
        (None, 1, 'start must be a number'),
        (datetime.timedelta(1), 1, 'start must be a number'),
        (0, 'b', 'step must be a number'),
        (0.5, 'b', 'step must be a number'),
        (0, [1], 'step must be a number'),
        (0, None, 'step must be a number'),
        (0, datetime.timedelta(1), 'step must be a number'),
    ],
    ids=str,
)
async def test_acount_rejects_start_and_step_that_are_no_number(
    start: types.Any, step: types.Any, message: str, stop: types.Any
) -> None:
    """Raise ``TypeError`` before the first value, as ``count`` does."""
    # Without the check `'a' + index * 'b'` counts 'a', 'ab', 'abb' and on.
    with pytest.raises(TypeError, match=message):
        await first_value(start, step, stop)

    # The arguments that `itertools.count` takes are the ones that count.
    with pytest.raises(TypeError):
        itertools.count(start, step)


@pytest.mark.asyncio
@pytest.mark.parametrize('position', ['start', 'step'])
async def test_acount_rejects_list_beyond_the_recursion_limit(
    position: str,
) -> None:
    """Raise the ``TypeError`` of a list whose ``repr`` raises."""
    # A million levels are beyond the recursion limit and the stack of
    # every supported interpreter, so `repr` raises `RecursionError`.
    nested: types.List[types.Any] = []
    for _ in range(10**6):
        nested = [nested]
    arguments: types.Dict[str, types.Any] = {'start': 0, 'step': 1}
    arguments[position] = nested

    with pytest.raises(TypeError, match=f'{position} must be a number'):
        await first_value(arguments['start'], arguments['step'])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step', [(0, 1), (0.0, 1.0), (decimal.Decimal(0), 1)]
)
async def test_acount_rejects_nan_stop(
    start: types.Any, step: types.Any
) -> None:
    """Raise for a ``stop`` that no value ever reaches."""
    with pytest.raises(ValueError, match='stop must not be nan'):
        await first_value(start, step, float('nan'))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop,length',
    [
        (decimal.Decimal('1e400'), 1, None, 3),
        (decimal.Decimal('-1e400'), -1, None, 3),
        (0, decimal.Decimal('1e400'), None, 3),
        (fractions.Fraction(10**400), 1, None, 3),
        (fractions.Fraction(-(10**400)), 1, None, 3),
        (0, fractions.Fraction(10**400), None, 3),
        (
            fractions.Fraction(10**400),
            1,
            fractions.Fraction(10**400) + 2,
            2,
        ),
        (
            decimal.Decimal('1e400'),
            decimal.Decimal('1e400'),
            decimal.Decimal('3e400'),
            2,
        ),
    ],
    ids=[
        'decimal_start',
        'negative_decimal_start',
        'decimal_step',
        'fraction_start',
        'negative_fraction_start',
        'fraction_step',
        'fraction_stop',
        'decimal_stop',
    ],
)
async def test_acount_finite_numbers_beyond_float_keep_counting(
    start: types.Any, step: types.Any, stop: types.Any, length: int
) -> None:
    """Count a finite ``Decimal`` or ``Fraction`` that no float can hold."""
    # As a float the Decimal is infinity and the Fraction does not convert,
    # but both are finite and count in their own arithmetic.
    items: types.List[types.Any] = await count(start, step, stop, limit=3)

    assert items == [start + index * step for index in range(length)]
    # The first value is `start` itself, an int next to two of the steps.
    assert type(items[0]) is type(start)
    assert all(
        isinstance(item, (decimal.Decimal, fractions.Fraction))
        for item in items[1:]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize('stop', [None, 3])
@pytest.mark.parametrize(
    'start,step,message',
    [
        (decimal.Decimal('sNaN'), 1, 'start must be finite'),
        (0, decimal.Decimal('sNaN'), 'step must be finite'),
        (decimal.Decimal(0), decimal.Decimal('sNaN'), 'step must be finite'),
    ],
    ids=['start', 'step', 'decimal_step'],
)
async def test_acount_rejects_signalling_nan(
    start: types.Any, step: types.Any, message: str, stop: types.Any
) -> None:
    """Raise the ``ValueError`` of the argument for a signalling nan."""
    with pytest.raises(ValueError, match=message):
        await first_value(start, step, stop)


@pytest.mark.asyncio
@pytest.mark.parametrize('stop', ['NaN', 'sNaN', '-NaN', '-sNaN'])
@pytest.mark.parametrize(
    'start,step', [(0, 1), (0.0, 1.0), (decimal.Decimal(0), 1)]
)
async def test_acount_rejects_decimal_nan_stop(
    start: types.Any, step: types.Any, stop: str
) -> None:
    """Raise ``ValueError`` for a nan ``stop``, quiet or signalling."""
    # Comparing a signalling nan raises `decimal.InvalidOperation` in the
    # default context, even with `==`.
    with pytest.raises(ValueError, match='stop must not be nan'):
        await first_value(start, step, decimal.Decimal(stop))


@pytest.mark.asyncio
async def test_acount_overflow_without_stop() -> None:
    """Raise ``OverflowError`` for a value beyond float without a stop."""
    items: types.List[float] = []
    item: float
    with pytest.raises(OverflowError, match='beyond the float range'):
        async for item in aio.acount(1e308, 1e308):
            items.append(item)
            # A counter that passes the float range unnoticed goes on
            # forever, with infinity as its value.
            assert len(items) < LIMIT

    assert items == [1e308]


@pytest.mark.asyncio
@pytest.mark.parametrize('sign', [1, -1])
async def test_acount_overflow_names_step_beyond_the_digit_limit(
    sign: int,
) -> None:
    """Raise ``OverflowError`` for a step that the interpreter cannot print."""
    with int_digits.int_digit_limit(int_digits.DEFAULT_LIMIT):
        # More digits than the interpreter converts to text by default.
        step: int = sign * 10**5000
        items: types.List[float] = []
        item: float
        with pytest.raises(OverflowError, match='beyond the float range'):
            async for item in aio.acount(1.0, step):
                items.append(item)
                assert len(items) < LIMIT

        assert items == [1.0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop,expected',
    [
        (2**53, 1, 2**53 + 3, [2**53, 2**53 + 1, 2**53 + 2]),
        (TOO_LARGE, 1, TOO_LARGE + 2, [TOO_LARGE, TOO_LARGE + 1]),
        (0, TOO_LARGE, 2 * TOO_LARGE, [0, TOO_LARGE]),
        (0, 1, 2.5, [0, 1, 2]),
        (0, 1, decimal.Decimal('2.5'), [0, 1, 2]),
        (3, -1, -float('inf'), [3, 2, 1, 0, -1]),
    ],
    ids=['2**53', 'huge_start', 'huge_step', 'float_stop', 'decimal', 'inf'],
)
async def test_acount_int_count_stays_exact(
    start: int, step: int, stop: types.Any, expected: types.List[int]
) -> None:
    """Count in exact ints, whatever their size and the type of ``stop``."""
    items: types.List[int] = await count(start, step, stop, limit=5)

    assert items == expected
    assert all(type(item) is int for item in items)


@pytest.mark.asyncio
async def test_acount_bool_counts_as_int() -> None:
    """Count bools as the ints they are, as ``count`` does."""
    items: types.List[int] = await count(True, True, 3)

    # CPython starts with the int 1 and PyPy with `True` itself, which is
    # what `itertools.count` does on each of them.
    assert items == [1, 2]
    assert items == list(itertools.islice(itertools.count(True, True), 2))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop,expected',
    [
        (0, 0.5, 2, [0.0, 0.5, 1.0, 1.5]),
        (0.5, 1, 3, [0.5, 1.5, 2.5]),
        (0.5, 0.5, decimal.Decimal(2), [0.5, 1.0, 1.5]),
        (0.5, 0.5, fractions.Fraction(2), [0.5, 1.0, 1.5]),
        (5e-324, 5e-324, 2e-323, [5e-324, 1e-323, 1.5e-323]),
    ],
)
async def test_acount_float_count_yields_floats(
    start: float, step: float, stop: types.Any, expected: types.List[float]
) -> None:
    """Yield floats after the start as soon as the start or the step is one."""
    items: types.List[float] = await count(start, step, stop)

    assert items == expected
    # The first value is `start` itself, an int in the first case.
    assert type(items[0]) is type(start)
    assert all(type(item) is float for item in items[1:])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop,expected',
    [
        (
            decimal.Decimal('0'),
            decimal.Decimal('0.1'),
            decimal.Decimal('0.3'),
            [decimal.Decimal(text) for text in ('0', '0.1', '0.2')],
        ),
        (
            decimal.Decimal('0.5'),
            1,
            3,
            [decimal.Decimal(text) for text in ('0.5', '1.5', '2.5')],
        ),
        (
            fractions.Fraction(1, 3),
            fractions.Fraction(1, 3),
            1,
            [fractions.Fraction(1, 3), fractions.Fraction(2, 3)],
        ),
        (1j, 1, None, [1j, 1 + 1j, 2 + 1j]),
    ],
    ids=['decimal', 'decimal_int_step', 'fraction', 'complex'],
)
async def test_acount_other_numbers_use_their_own_arithmetic(
    start: types.Any,
    step: types.Any,
    stop: types.Any,
    expected: types.List[types.Any],
) -> None:
    """Count ``Decimal`` and other numbers by the same formula, exactly."""
    items: types.List[types.Any] = await count(start, step, stop, limit=3)

    assert items == expected
    assert [type(item) for item in items] == [type(start)] * len(items)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop,expected',
    [
        (
            0,
            0.1,
            1.0,
            [
                0.0,
                0.1,
                0.2,
                0.30000000000000004,
                0.4,
                0.5,
                0.6000000000000001,
                0.7000000000000001,
                0.8,
                0.9,
            ],
        ),
        (
            0,
            0.1,
            0.8,
            [
                0.0,
                0.1,
                0.2,
                0.30000000000000004,
                0.4,
                0.5,
                0.6000000000000001,
                0.7000000000000001,
            ],
        ),
        (1.0, -0.1, 0.5, [1.0, 0.9, 0.8, 0.7, 0.6]),
    ],
)
async def test_acount_float_step_does_not_add_up_errors(
    start: float, step: float, stop: float, expected: types.List[float]
) -> None:
    """Yield as many values as fit below ``stop``, and not one more."""
    # Adding 0.1 ten times gives 0.9999999999999999, which is below 1.0 and
    # was yielded as an eleventh value. The exact tenth multiple of the
    # float 0.1 is above 1.0.
    items: types.List[float] = await count(start, step, stop)

    assert items == expected
    assert items == [start + index * step for index in range(len(items))]


@pytest.mark.asyncio
async def test_acontainer() -> None:
    """Collect an async iterable into the requested container."""

    async def async_gen() -> types.AsyncIterable[int]:
        """Yield 1, 2, 3 asynchronously."""
        yield 1
        yield 2
        yield 3

    async def empty_gen() -> types.AsyncIterable[int]:
        """Yield nothing as an async generator."""
        if False:
            yield 1

    outcome: types.Any = await aio.acontainer(async_gen)
    assert outcome == [1, 2, 3]
    outcome = await aio.acontainer(async_gen())
    assert outcome == [1, 2, 3]
    outcome = await aio.acontainer(async_gen, set)
    assert outcome == {1, 2, 3}
    outcome = await aio.acontainer(async_gen(), set)
    assert outcome == {1, 2, 3}
    outcome = await aio.acontainer(async_gen, list)
    assert outcome == [1, 2, 3]
    outcome = await aio.acontainer(async_gen(), list)
    assert outcome == [1, 2, 3]
    outcome = await aio.acontainer(async_gen, tuple)
    assert outcome == (1, 2, 3)
    outcome = await aio.acontainer(async_gen(), tuple)
    assert outcome == (1, 2, 3)
    outcome = await aio.acontainer(empty_gen)
    assert outcome == []
    outcome = await aio.acontainer(empty_gen())
    assert outcome == []
    outcome = await aio.acontainer(empty_gen, set)
    assert outcome == set()
    outcome = await aio.acontainer(empty_gen(), set)
    assert outcome == set()
    outcome = await aio.acontainer(empty_gen, list)
    assert outcome == list()
    outcome = await aio.acontainer(empty_gen(), list)
    assert outcome == list()
    outcome = await aio.acontainer(empty_gen, tuple)
    assert outcome == tuple()
    outcome = await aio.acontainer(empty_gen(), tuple)
    assert outcome == tuple()


@pytest.mark.asyncio
async def test_adict() -> None:
    """Build a dict from an async iterable of key/value pairs."""

    async def async_gen() -> types.AsyncIterable[types.Tuple[int, int]]:
        """Yield key/value pairs asynchronously."""
        yield 1, 2
        yield 3, 4
        yield 5, 6

    async def empty_gen() -> types.AsyncIterable[types.Tuple[int, int]]:
        """Yield no pairs as an async generator."""
        if False:
            yield 1, 2

    outcome: types.Any = await aio.adict(async_gen)
    assert outcome == {1: 2, 3: 4, 5: 6}
    outcome = await aio.adict(async_gen())
    assert outcome == {1: 2, 3: 4, 5: 6}
    outcome = await aio.adict(empty_gen)
    assert outcome == {}
    outcome = await aio.adict(empty_gen())
    assert outcome == {}


@pytest.mark.asyncio
async def test_acontainer_custom_container_types() -> None:
    """Accept custom container factories without losing their return type."""
    from collections.abc import AsyncIterator, Iterable

    from typing_extensions import assert_type

    async def numbers() -> AsyncIterator[int]:
        yield 1
        yield 2

    def summarize(items: Iterable[int]) -> dict[str, int]:
        return {'total': sum(items)}

    frozen = await aio.acontainer(numbers(), frozenset)
    assert_type(frozen, frozenset[int])
    assert frozen == frozenset({1, 2})
    summary = await aio.acontainer(numbers, summarize)
    assert_type(summary, dict[str, int])
    assert summary == {'total': 3}


def small_context(overflow_trap: bool) -> decimal.Context:
    """Return a context of three digits whose largest number is 999."""
    context: decimal.Context = decimal.Context(prec=3, Emax=2, Emin=-2)
    context.traps[decimal.Overflow] = overflow_trap
    return context


@pytest.mark.asyncio
@pytest.mark.parametrize('overflow_trap', [True, False], ids=['trap', 'flag'])
@pytest.mark.parametrize('direction', [1, -1], ids=['up', 'down'])
async def test_acount_decimal_intermediate_beyond_the_context_cancels(
    overflow_trap: bool, direction: int
) -> None:
    """Count to a ``Decimal`` whose product with the index does not fit."""
    start: decimal.Decimal = decimal.Decimal(-900 * direction)
    step: decimal.Decimal = decimal.Decimal(900 * direction)
    stop: decimal.Decimal = decimal.Decimal(950 * direction)
    context: decimal.Context = small_context(overflow_trap)

    with decimal.localcontext(context) as active:
        # The third value is `-900 + 2 * 900`. The product of 1800 is
        # beyond this context, the value of 900 is not.
        items: types.List[decimal.Decimal] = await count(start, step, stop)

        assert not active.flags[decimal.Overflow]
        # The count leaves the context of the caller as it found it.
        assert active.Emax == 2
        assert active.Emin == -2

    assert items == [start, decimal.Decimal(0), step]
    assert all(isinstance(item, decimal.Decimal) for item in items)


@pytest.mark.asyncio
@pytest.mark.parametrize('overflow_trap', [True, False], ids=['trap', 'flag'])
@pytest.mark.parametrize(
    'start', [decimal.Decimal(1000), 1000], ids=['decimal', 'int']
)
@pytest.mark.parametrize('stop', [None, 997], ids=['without_stop', 'stop'])
async def test_acount_decimal_start_beyond_the_context_comes_first(
    overflow_trap: bool, start: types.Any, stop: types.Optional[int]
) -> None:
    """Yield a ``start`` that the context has no room for, as 4.2.2 did."""
    # With three digits 1000 rounds to `1.00E+3`, past the largest number
    # of 999. The first value is not computed, so nothing rounds it, and
    # the values after it fit.
    with decimal.localcontext(small_context(overflow_trap)) as active:
        items: types.List[types.Any] = await count(
            start,
            decimal.Decimal(-1),
            None if stop is None else decimal.Decimal(stop),
            limit=3,
        )

        assert not any(active.flags.values())

    assert items == [1000, 999, 998]
    assert items[0] is start


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop',
    [('1.2341', '0.1', '1.235'), ('1.2345', '0.001', '1.2349')],
)
async def test_acount_decimal_start_is_compared_with_stop_as_it_is(
    start: str, step: str, stop: str
) -> None:
    """Yield a ``start`` short of ``stop`` that the context rounds onto it."""
    # Rounded up to three digits, both starts are 1.24, past their stop.
    # The start itself is short of it, so 4.2.2 yielded it.
    context: decimal.Context = decimal.Context(
        prec=3, rounding=decimal.ROUND_UP
    )
    with decimal.localcontext(context):
        items: types.List[decimal.Decimal] = await count(
            decimal.Decimal(start),
            decimal.Decimal(step),
            decimal.Decimal(stop),
        )

    assert items == [decimal.Decimal(start)]


@pytest.mark.asyncio
async def test_acount_decimal_value_beyond_the_context_raises() -> None:
    """Raise the ``Overflow`` of the caller for a value that does not fit."""
    context: decimal.Context = small_context(overflow_trap=True)
    with decimal.localcontext(context), pytest.raises(decimal.Overflow):
        await count(decimal.Decimal(0), decimal.Decimal(900), limit=3)


@pytest.mark.asyncio
@pytest.mark.parametrize('overflow_trap', [True, False], ids=['trap', 'flag'])
async def test_acount_decimal_value_beyond_the_context_ends_the_count(
    overflow_trap: bool,
) -> None:
    """End at a value past ``stop`` that the context has no room for."""
    with decimal.localcontext(small_context(overflow_trap)) as active:
        # The third value is 1800. It is past the stop of 950, which ends
        # the count before anything has to hold it.
        items: types.List[decimal.Decimal] = await count(
            decimal.Decimal(0), decimal.Decimal(900), decimal.Decimal(950)
        )

        assert not active.flags[decimal.Overflow]

    assert items == [decimal.Decimal(0), decimal.Decimal(900)]


@pytest.mark.asyncio
async def test_acount_decimal_value_that_underflows_onto_stop() -> None:
    """End when the context of the caller rounds a value onto ``stop``."""
    with decimal.localcontext(small_context(overflow_trap=True)) as active:
        # The smallest number of this context is 0.0001. The second value,
        # 0.00004, is above the stop of zero and rounds to it.
        items: types.List[decimal.Decimal] = await count(
            decimal.Decimal('0.00011'),
            decimal.Decimal('-0.00007'),
            decimal.Decimal(0),
        )

        assert active.flags[decimal.Underflow]

    # The start comes back as it was passed in, with both of its digits.
    assert [repr(item) for item in items] == ["Decimal('0.00011')"]


@pytest.mark.asyncio
async def test_acount_decimal_keeps_rounding_signals_of_the_caller() -> None:
    """Report a value that had to be rounded to the caller, as before."""
    context: decimal.Context = decimal.Context(prec=3)
    with decimal.localcontext(context) as active:
        items: types.List[decimal.Decimal] = await count(
            decimal.Decimal('1.23'), decimal.Decimal('0.001'), limit=2
        )

        assert active.flags[decimal.Inexact]
        assert active.flags[decimal.Rounded]

    assert items == [decimal.Decimal('1.23'), decimal.Decimal('1.23')]

    context.traps[decimal.Inexact] = True
    with decimal.localcontext(context), pytest.raises(decimal.Inexact):
        await count(decimal.Decimal('1.23'), decimal.Decimal('0.001'), limit=2)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'trap', [decimal.Inexact, decimal.Rounded], ids=['inexact', 'rounded']
)
async def test_acount_decimal_trap_flags_the_caller(
    trap: type[decimal.DecimalException],
) -> None:
    """Set the flag of a signal that the caller traps, as before."""
    # One trap at a time: the pure Python `decimal` of PyPy raises at the
    # first trapped signal and never gets to flag the one after it.
    context: decimal.Context = decimal.Context(prec=3)
    context.traps[trap] = True
    with decimal.localcontext(context) as active:
        # The first value of the formula, 1.234, has a digit too many.
        with pytest.raises(trap):
            await count(decimal.Decimal('1.234'), decimal.Decimal('0.1'))

        assert active.flags[trap]


@pytest.mark.asyncio
@pytest.mark.parametrize('inexact_trap', [False, True], ids=['flag', 'trap'])
async def test_acount_decimal_product_cancels_before_rounding(
    inexact_trap: bool,
) -> None:
    """Round ``start + index * step`` once, after the sum cancels."""
    context: decimal.Context = small_context(overflow_trap=True)
    context.traps[decimal.Inexact] = inexact_trap
    with decimal.localcontext(context) as active:
        # The third value is `-999 + 2 * 501`, exactly 3. The product of
        # 1002 has a digit too many, and rounded on its own to 1.00E+3 it
        # gave 1, or raised `Inexact` before the value was there.
        items: types.List[decimal.Decimal] = await count(
            decimal.Decimal(-999), decimal.Decimal(501), decimal.Decimal(4)
        )

        raised: types.List[str] = [
            signal.__name__ for signal, flag in active.flags.items() if flag
        ]

    assert items == [decimal.Decimal(-999), decimal.Decimal(-498), 3]
    # Every value is exact, and the fourth one, 504, is past the stop
    # before anything has to hold it.
    assert raised == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'traps',
    [[], [decimal.Inexact], [decimal.Overflow], None],
    ids=['none', 'inexact', 'overflow', 'default'],
)
async def test_acount_decimal_value_after_the_end_is_not_computed(
    traps: types.Optional[types.List[type[decimal.DecimalException]]],
) -> None:
    """End without a signal for the value after the one that ends the count."""
    # `itertools.count` computed one value ahead. When it handed out 504,
    # which ends the count, it had computed 1005, which overflows here, and
    # 4.2.2 raised or flagged `Overflow` and `Inexact` for that value.
    context: decimal.Context = decimal.Context(
        prec=3, Emax=2, Emin=-2, traps=traps
    )
    with decimal.localcontext(context) as active:
        items: types.List[decimal.Decimal] = await count(
            decimal.Decimal(-999), decimal.Decimal(501), decimal.Decimal(4)
        )

        raised: types.List[str] = [
            signal.__name__ for signal, flag in active.flags.items() if flag
        ]

    assert items == [decimal.Decimal(-999), decimal.Decimal(-498), 3]
    assert raised == []


class _Plain(decimal.Decimal):
    """A ``Decimal`` subclass that inherits all of its arithmetic."""


def raised_flags(context: decimal.Context) -> types.List[str]:
    """Return the names of the signals that are flagged in ``context``."""
    return sorted(
        signal.__name__ for signal, flag in context.flags.items() if flag
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'kind', [decimal.Decimal, _Plain], ids=['decimal', 'subclass']
)
async def test_acount_decimal_subnormal_is_rounded_once(
    kind: type[decimal.Decimal],
) -> None:
    """Round a value at the subnormal boundary once, in the given context."""
    start: decimal.Decimal = kind('0.0001')
    step: decimal.Decimal = kind('0.00004999')
    context: decimal.Context = decimal.Context(
        prec=3, Emin=-2, rounding=decimal.ROUND_HALF_EVEN, traps=[]
    )
    # What `decimal` itself makes of the first two values in this context.
    reference: decimal.Context = context.copy()
    reference.plus(start)
    second: decimal.Decimal = reference.add(start, step)
    with decimal.localcontext(context) as active:
        # The exact second value is 0.00014999. Rounded to the three digits
        # of the wider exponent range first, 0.000150, and then to the
        # smallest exponent of this context, it became 0.0002.
        items: types.List[decimal.Decimal] = await count(start, step, limit=2)

        assert raised_flags(active) == raised_flags(reference)

    assert second == decimal.Decimal('0.0001')
    assert items == [start, second]
    assert raised_flags(reference) == [
        'Inexact',
        'Rounded',
        'Subnormal',
        'Underflow',
    ]


@pytest.mark.asyncio
async def test_acount_decimal_subclass_product_cancels_before_rounding() -> (
    None
):
    """Round the value of a ``Decimal`` subclass once, after the sum."""
    with decimal.localcontext(small_context(overflow_trap=True)) as active:
        # The third value is `-999 + 2 * 501`, exactly 3. The operators of
        # the subclass rounded the product of 1002 to 1.00E+3 first.
        items: types.List[decimal.Decimal] = await count(
            _Plain(-999), _Plain(501), _Plain(4)
        )

        assert raised_flags(active) == []

    assert items == [-999, -498, 3]


@pytest.mark.asyncio
@pytest.mark.parametrize('inexact_trap', [False, True], ids=['flag', 'trap'])
@pytest.mark.parametrize('direction', [1, -1], ids=['up', 'down'])
async def test_acount_decimal_exact_value_reaches_stop_before_rounding(
    direction: int, inexact_trap: bool
) -> None:
    """End at an exact value past ``stop`` that the context rounds back."""
    start: decimal.Decimal = decimal.Decimal('0.999') * direction
    step: decimal.Decimal = decimal.Decimal('0.0016') * direction
    stop: decimal.Decimal = decimal.Decimal('1.0005') * direction
    context: decimal.Context = decimal.Context(prec=3)
    context.traps[decimal.Inexact] = inexact_trap
    with decimal.localcontext(context) as active:
        # The exact second value, 1.0006, is past the stop of 1.0005. With
        # three digits it rounds to 1.00, which is short of it, and it was
        # yielded, or raised `Inexact` before the stop was asked.
        items: types.List[decimal.Decimal] = await count(start, step, stop)

        assert not active.flags[decimal.Inexact]

    assert items == [start]


@pytest.mark.asyncio
@pytest.mark.parametrize('direction', [1, -1], ids=['up', 'down'])
async def test_acount_decimal_beyond_the_exact_digits_compares_rounded(
    direction: int,
) -> None:
    """Compare the rounded value where the exact one has too many digits."""
    # The exact value is computed with at most `4 * prec + 100` digits, 112
    # here. The second value, 1E+200 + 1E-200, has 401. Its rounding to
    # three digits, 1.00E+200, is what is compared with the stop then, and
    # it stays short of it, as it did in 4.2.2.
    start: decimal.Decimal = decimal.Decimal('1E+200') * direction
    step: decimal.Decimal = decimal.Decimal('1E-200') * direction
    # 1E+200 + 5E-201, written out: the default context would round it.
    stop: decimal.Decimal = decimal.Decimal(f'{10**401 + 5}E-201')
    if direction < 0:
        stop = stop.copy_negate()
    with decimal.localcontext(decimal.Context(prec=3)) as active:
        items: types.List[decimal.Decimal] = await count(
            start, step, stop, limit=3
        )

        assert active.flags[decimal.Inexact]

    assert items == [start, start, start]


@pytest.mark.asyncio
async def test_acount_decimal_beyond_exact_digits_rounds_as_the_caller() -> (
    None
):
    """Compare the value rounded with the exponent range of the caller."""
    # The second value, 0.0001 + 0.00004999...9 with 150 nines, is just
    # below the stop and has more digits than the 112 that are computed
    # exactly with a precision of 3. With Emin -2 the context of the caller
    # keeps no digit below 1E-4, so it rounds that value to 0.0001, short
    # of the stop. Rounded without that limit it is 0.000150, on the stop.
    start: decimal.Decimal = decimal.Decimal('0.0001')
    step: decimal.Decimal = decimal.Decimal('0.00004' + '9' * 150)
    stop: decimal.Decimal = decimal.Decimal('0.00015')
    context: decimal.Context = decimal.Context(
        prec=3, Emin=-2, rounding=decimal.ROUND_HALF_EVEN, traps=[]
    )
    with decimal.localcontext(context) as active:
        items: types.List[decimal.Decimal] = await count(
            start, step, stop, limit=4
        )

        assert active.flags[decimal.Subnormal]

    assert items == [start, decimal.Decimal('0.0001')]


@pytest.mark.asyncio
@pytest.mark.parametrize('trapped', [True, False], ids=['trap', 'flag'])
async def test_acount_decimal_beyond_the_exact_digits_overflows_as_the_caller(
    trapped: bool,
) -> None:
    """Leave a value that the caller has no room for to its own context."""
    # The second value, 500 - 9000.111...1 with 150 ones, has more digits
    # than the 112 that are computed exactly with a precision of 3, and is
    # beyond the largest number of the context, 999. That context has no
    # rounded value for it, only its `Overflow` signal. Rounded to three
    # digits it is short of the stop, so it is computed in that context,
    # which raises the signal when it traps it, as 4.2.2 did, and otherwise
    # ends the count at its infinity.
    start: decimal.Decimal = decimal.Decimal('500')
    step: decimal.Decimal = decimal.Decimal('-9000.' + '1' * 150)
    stop: decimal.Decimal = decimal.Decimal('-30000')
    context: decimal.Context = decimal.Context(prec=3, Emax=2)
    context.traps[decimal.Overflow] = trapped
    with decimal.localcontext(context):
        if trapped:
            with pytest.raises(decimal.Overflow):
                await count(start, step, stop, limit=4)
        else:
            outcome: types.Any = await count(start, step, stop, limit=4)
            assert outcome == [start]


@pytest.mark.asyncio
@pytest.mark.parametrize('trapped', [True, False], ids=['trap', 'flag'])
async def test_acount_decimal_overflow_past_stop_ends_without_signal(
    trapped: bool,
) -> None:
    """End at a value past ``stop`` that the caller has no room for."""
    # The second value, 900 - 1E+999999, has a million digits and is beyond
    # the largest number of the context, 999. Rounded to three digits it is
    # past the stop, so it is never yielded and signals nothing (B18).
    context: decimal.Context = decimal.Context(prec=3, Emax=2, Emin=-2)
    context.traps[decimal.Overflow] = trapped
    with decimal.localcontext(context) as active:
        items: types.List[decimal.Decimal] = await count(
            decimal.Decimal(900), decimal.Decimal('-1E+999999'), 3, limit=4
        )

        assert not active.flags[decimal.Overflow]

    assert items == [decimal.Decimal(900)]


@pytest.mark.asyncio
async def test_acount_decimal_start_beyond_the_exact_digits_past_stop() -> (
    None
):
    """Yield nothing for a long start past ``stop`` that rounds short of it."""
    # The start, 1 + 1E-199, has 200 digits, more than the 112 that are
    # computed exactly with a precision of 3. Rounded, it is 1.00 and short
    # of the stop of 1 + 5E-200. The start itself, which would be yielded,
    # is past it.
    start: decimal.Decimal = decimal.Decimal('1.' + '0' * 198 + '1')
    stop: decimal.Decimal = decimal.Decimal('1.' + '0' * 199 + '5')
    with decimal.localcontext(decimal.Context(prec=3)):
        outcome: types.Any = await count(start, decimal.Decimal(1), stop)
        assert outcome == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop,expected',
    [
        (0, 1, decimal.Decimal('Infinity'), [0, 1, 2]),
        (0, -1, decimal.Decimal('-Infinity'), [0, -1, -2]),
        ('0.5', '0.5', 1.5, ['0.5', '1.0']),
        ('0.5', '0.5', fractions.Fraction(3, 2), ['0.5', '1.0']),
        ('-0.5', '-0.5', -1.5, ['-0.5', '-1.0']),
    ],
    ids=['infinity', 'negative_infinity', 'float', 'fraction', 'float_down'],
)
async def test_acount_decimal_with_stop_of_another_kind(
    start: types.Any,
    step: types.Any,
    stop: types.Any,
    expected: types.List[types.Any],
) -> None:
    """Compare a ``Decimal`` value exactly with an infinite or other stop."""
    items: types.List[decimal.Decimal] = await count(
        decimal.Decimal(start), decimal.Decimal(step), stop, limit=3
    )

    assert items == [decimal.Decimal(item) for item in expected]


class _Biased(decimal.Decimal):
    """A ``Decimal`` whose sum is 100 more than it should be."""

    def __add__(self, other: types.Any) -> decimal.Decimal:
        """Add, and then add 100 on top."""
        return decimal.Decimal.__add__(self, other) + 100


@pytest.mark.asyncio
async def test_acount_decimal_subclass_keeps_its_own_arithmetic() -> None:
    """Count a ``Decimal`` subclass with its operators, as 4.2.2 did."""
    # A fused multiply and add would skip the `__add__` of the subclass.
    # 4.2.2 added the step again and again, which gives the same values.
    items: types.List[decimal.Decimal] = await count(
        _Biased(1), decimal.Decimal(1), limit=3
    )

    assert items == [1, 102, 103]


class _NoProduct(decimal.Decimal):
    """A ``Decimal`` that adds as a ``Decimal`` does and cannot multiply."""

    def __mul__(self, other: types.Any) -> types.NoReturn:
        """Refuse to multiply."""
        raise ArithmeticError('no product')

    __rmul__ = __mul__


class _Accumulating(decimal.Decimal):
    """A ``Decimal`` whose sum is 100 more and of the same class."""

    def __add__(self, other: types.Any) -> '_Accumulating':
        """Add, and then add 100 on top, so the bias adds up."""
        return _Accumulating(decimal.Decimal.__add__(self, other) + 100)


class _FloatAccumulating(float):
    """A float whose sum is 100 more and of the same class."""

    def __add__(self, other: types.Any) -> '_FloatAccumulating':
        """Add, and then add 100 on top, so the bias adds up."""
        return _FloatAccumulating(float.__add__(self, other) + 100)


class _IntBiased(int):
    """An int whose sum is a float 100 more than it should be."""

    def __add__(self, other: types.Any) -> types.Any:
        """Add as floats, and then add 100 on top."""
        return float(self) + other + 100


class _FractionNoProduct(fractions.Fraction):
    """A ``Fraction`` that cannot be multiplied by an int."""

    def __rmul__(self, a: types.Any) -> types.NoReturn:
        """Refuse to be multiplied."""
        raise ArithmeticError('no product')


class _ComplexNoProduct(complex):
    """A complex number that cannot be multiplied by an int."""

    def __rmul__(self, other: types.Any) -> types.NoReturn:
        """Refuse to be multiplied."""
        raise ArithmeticError('no product')


class _RightAdd:
    """A step of no numeric class that only an int can be added to."""

    def __init__(self, value: int) -> None:
        """Store the value."""
        self.value: int = value

    def __int__(self) -> int:
        """Return the value, which makes this a number to ``itertools``."""
        return self.value

    def __radd__(self, other: int) -> int:
        """Add the value to an int."""
        return other + self.value


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop,expected',
    [
        (
            decimal.Decimal(1),
            _NoProduct('0.5'),
            decimal.Decimal(3),
            [
                decimal.Decimal('1'),
                decimal.Decimal('1.5'),
                decimal.Decimal('2.0'),
                decimal.Decimal('2.5'),
            ],
        ),
        (
            _Accumulating(1),
            decimal.Decimal(1),
            None,
            [_Accumulating(value) for value in (1, 102, 203, 304, 405)],
        ),
        (
            _Accumulating(1),
            decimal.Decimal(1),
            decimal.Decimal(250),
            [_Accumulating(value) for value in (1, 102, 203)],
        ),
        (
            _IntBiased(1),
            0.5,
            None,
            [_IntBiased(1), 101.5, 102.0, 102.5, 103.0],
        ),
        (
            fractions.Fraction(1, 2),
            _FractionNoProduct(1, 3),
            2,
            [
                fractions.Fraction(1, 2),
                fractions.Fraction(5, 6),
                fractions.Fraction(7, 6),
                fractions.Fraction(3, 2),
                fractions.Fraction(11, 6),
            ],
        ),
        (
            1j,
            _ComplexNoProduct(1, 0),
            None,
            [1j, 1 + 1j, 2 + 1j, 3 + 1j, 4 + 1j],
        ),
        (0, _RightAdd(2), None, [0, 2, 4, 6, 8]),
    ],
    ids=[
        'decimal_step_without_product',
        'decimal_accumulating',
        'decimal_accumulating_stop',
        'int_biased_float_step',
        'fraction_step_without_product',
        'complex_step_without_product',
        'other_step_without_product',
    ],
)
async def test_acount_number_with_its_own_arithmetic_adds_up(
    start: types.Any,
    step: types.Any,
    stop: types.Any,
    expected: types.List[types.Any],
) -> None:
    """Count a number with arithmetic of its own by adding, as 4.2.2 did."""
    # The formula `start + index * step` multiplies the step, and skips the
    # `__add__` of `start` from the second value on. A number whose class
    # defines its own sums or products, or that is of no numeric class at
    # all, is counted by adding the step again and again, which is all that
    # `itertools.count` ever asked of it. The values are those of 4.2.2.
    items: types.List[types.Any] = await count(start, step, stop, limit=5)

    assert items == expected
    assert [type(item) for item in items] == [type(item) for item in expected]


@pytest.mark.asyncio
async def test_acount_float_subclass_with_its_own_sum_counts_exactly() -> None:
    """Keep a float subclass on the exact float count (T7, R4-03).

    A float converts exactly whatever its class does with a sum, so a float
    subclass such as ``numpy.float64`` is counted by the formula and ends
    where adding the step to a large float changes nothing. 4.2.2 added the
    step with the subclass's own ``__add__`` and never ended such a count.
    """
    start: _FloatAccumulating = _FloatAccumulating(1e16)
    items: types.List[types.Any] = await count(start, 1, 1e16 + 4, limit=10)

    assert items == [1e16, 1e16, 1.0000000000000002e16]
    assert type(items[0]) is _FloatAccumulating
    assert [type(item) for item in items[1:]] == [float, float]


class _FloatRatioOfZero(float):
    """A float whose own ``as_integer_ratio`` says that it is zero."""

    def as_integer_ratio(self) -> types.Tuple[int, int]:
        """Return the ratio of zero, whatever the value is."""
        return 0, 1


class _FloatRatioOfMinusOne(float):
    """A float whose own ``as_integer_ratio`` says that it is -1."""

    def as_integer_ratio(self) -> types.Tuple[int, int]:
        """Return the ratio of -1, whatever the value is."""
        return -1, 1


class _IntRatioOfZero(int):
    """An int whose own numerator says that it is zero."""

    @property
    def numerator(self) -> int:
        """Return zero, whatever the value is."""
        return 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop,expected',
    [
        (0.0, _FloatRatioOfZero(1.0), 2.0, [0.0, 1.0]),
        (0.0, _FloatRatioOfMinusOne(1.0), 2.0, [0.0, 1.0]),
        (_FloatRatioOfZero(1.0), 0.5, 2.0, [1.0, 1.5]),
        (_IntRatioOfZero(1), 0.5, 2.0, [1, 1.5]),
        (0.0, _IntRatioOfZero(1), 2.0, [0.0, 1.0]),
        (0.0, 0.5, _FloatRatioOfZero(1.5), [0.0, 0.5, 1.0]),
        (0.0, 0.5, _IntRatioOfZero(1), [0.0, 0.5]),
    ],
    ids=[
        'float_step',
        'float_step_minus_one',
        'float_start',
        'int_start',
        'int_step',
        'float_stop',
        'int_stop',
    ],
)
async def test_acount_float_count_reads_the_ratio_of_the_base_class(
    start: types.Any,
    step: types.Any,
    stop: types.Any,
    expected: types.List[types.Any],
) -> None:
    """Count by the value of a subclass, not by its own ratio.

    The exact float count reads ``as_integer_ratio`` of ``float`` or
    ``int`` itself. A subclass that says its value is zero would otherwise
    count in steps of zero, and yield ``start`` forever, while 4.2.2 added
    its stored value.
    """
    items: types.List[types.Any] = await count(start, step, stop, limit=10)

    assert items == expected
    # The first value is `start` as it was passed in.
    assert type(items[0]) is type(start)


class _FloatSayingInfinity(float):
    """A float whose own ``__float__`` says that it is infinite."""

    def __float__(self) -> float:
        """Return infinity, whatever the value is."""
        return float('inf')


class _FloatSayingNan(float):
    """A float whose own ``__float__`` says that it is nan."""

    def __float__(self) -> float:
        """Return nan, whatever the value is."""
        return float('nan')


class _FloatSayingOne(float):
    """A float whose own ``__float__`` says that it is one."""

    def __float__(self) -> float:
        """Return one, whatever the value is."""
        return 1.0


class _IntSayingInfinity(int):
    """An int whose own ``__float__`` says that it is infinite."""

    def __float__(self) -> float:
        """Return infinity, whatever the value is."""
        return float('inf')


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop,expected',
    [
        (_FloatSayingInfinity(0.0), 1.0, 2.0, [0.0, 1.0]),
        (_FloatSayingNan(0.0), 1.0, 2.0, [0.0, 1.0]),
        (0.0, _FloatSayingInfinity(1.0), 2.0, [0.0, 1.0]),
        (0.0, _FloatSayingNan(1.0), 2.0, [0.0, 1.0]),
        (0.0, _IntSayingInfinity(1), 2.0, [0.0, 1.0]),
        (0.0, 1.0, _FloatSayingInfinity(2.0), [0.0, 1.0]),
        (0.0, 1.0, _FloatSayingNan(2.0), [0.0, 1.0]),
        (0.0, 1.0, _FloatSayingOne(float('inf')), [0.0, 1.0, 2.0, 3.0]),
    ],
    ids=[
        'start_says_inf',
        'start_says_nan',
        'step_says_inf',
        'step_says_nan',
        'int_step_says_inf',
        'stop_says_inf',
        'stop_says_nan',
        'infinite_stop_says_one',
    ],
)
async def test_acount_float_count_reads_the_stored_value(
    start: types.Any,
    step: types.Any,
    stop: types.Any,
    expected: types.List[types.Any],
) -> None:
    """Check and count a subclass by its stored value, not its float.

    The sums of 4.2.2 read the value that a float or an int stores. The
    ``__float__`` of a subclass, which ``math.isfinite`` and ``math.isnan``
    call on PyPy, has no say in the checks either.
    """
    items: types.List[types.Any] = await count(start, step, stop, limit=4)

    assert items == expected
    # The first value is `start` as it was passed in.
    assert items[0] is start


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop,message',
    [
        (_FloatSayingOne(float('inf')), 1.0, 2.0, 'start must be finite'),
        (_FloatSayingOne(float('nan')), 1.0, 2.0, 'start must be finite'),
        (0.0, _FloatSayingOne(float('inf')), 2.0, 'step must be finite'),
        (0.0, _FloatSayingOne(float('nan')), 2.0, 'step must be finite'),
        (0.0, 1.0, _FloatSayingOne(float('nan')), 'stop must not be nan'),
    ],
    ids=[
        'infinite_start',
        'nan_start',
        'infinite_step',
        'nan_step',
        'nan_stop',
    ],
)
async def test_acount_rejects_stored_value_whatever_its_float_says(
    start: types.Any, step: types.Any, stop: types.Any, message: str
) -> None:
    """Refuse a subclass that stores nan or infinity and says it is one."""
    with pytest.raises(ValueError, match=message):
        await first_value(start, step, stop)


class _TruthyZero(float):
    """A float zero that is true by its own ``__bool__``."""

    def __bool__(self) -> bool:
        """Claim to be nonzero."""
        return True


class _FalsyOne(float):
    """A float one that is false by its own ``__bool__``."""

    def __bool__(self) -> bool:
        """Claim to be zero."""
        return False


class _TruthyZeroFraction(fractions.Fraction):
    """A ``Fraction`` zero that is true by its own ``__bool__``."""

    def __bool__(self) -> bool:
        """Claim to be nonzero."""
        return True


class _AlwaysNegative(float):
    """A float that is below everything by its own ordering."""

    def __lt__(self, other: object) -> bool:
        """Claim to be smaller."""
        return True

    def __le__(self, other: object) -> bool:
        """Claim to be smaller."""
        return True

    def __gt__(self, other: object) -> bool:
        """Claim to be smaller."""
        return False

    def __ge__(self, other: object) -> bool:
        """Claim to be smaller."""
        return False


class _UnequalToItself(float):
    """A float that differs from itself by its own ``!=``, as nan does."""

    def __ne__(self, other: object) -> bool:
        """Claim to differ from everything."""
        return True

    def __eq__(self, other: object) -> bool:
        """Claim to equal nothing, as ``__ne__`` says."""
        return False

    # Defining `__eq__` drops the hash, which a float has.
    __hash__ = float.__hash__


@pytest.mark.asyncio
@pytest.mark.parametrize('start,step', [(0, 1), (0.0, 1.0)], ids=repr)
async def test_acount_reads_nan_of_stop_from_its_value(
    start: types.Any, step: types.Any
) -> None:
    """Count to a stop of two whose ``!=`` says that it is nan."""
    stop: _UnequalToItself = _UnequalToItself(2.0)

    outcome: types.Any = await count(start, step, stop, limit=10)
    assert outcome == [0, 1]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'step', [_TruthyZero(0.0), _TruthyZeroFraction(0)], ids=repr
)
async def test_acount_float_count_rejects_zero_step_by_its_value(
    step: types.Any,
) -> None:
    """Refuse a step of zero with a ``stop``, whatever it says of itself."""
    with pytest.raises(ValueError, match='step must not be zero'):
        await first_value(0.0, step, 1.0)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'step', [_FalsyOne(1.0), _AlwaysNegative(1.0)], ids=repr
)
async def test_acount_float_count_moves_by_the_value_of_the_step(
    step: types.Any,
) -> None:
    """Count up for a step of one, whatever it says of itself."""
    outcome: types.Any = await count(0.0, step, 2.0, limit=10)
    assert outcome == [0.0, 1.0]


class _FalsyOneFraction(fractions.Fraction):
    """A ``Fraction`` one that is false by its own ``__bool__``."""

    def __bool__(self) -> bool:
        """Claim to be zero."""
        return False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'step,stop,expected',
    [
        (_FalsyOneFraction(1), 2.0, [0.0, 1.0]),
        (_FalsyOneFraction(-1), -2.0, [0.0, -1.0]),
    ],
    ids=['up', 'down'],
)
async def test_acount_float_count_takes_a_fraction_step_by_its_ratio(
    step: types.Any, stop: float, expected: types.List[float]
) -> None:
    """Count by a ``Fraction`` step of one that says it is false."""
    # Its ratio is one, and the exact float count goes by the ratio.
    outcome: types.Any = await count(0.0, step, stop, limit=10)
    assert outcome == expected


class _FalsyOneDecimal(decimal.Decimal):
    """A ``Decimal`` that is false by its own ``__bool__``."""

    def __bool__(self) -> bool:
        """Claim to be zero."""
        return False


class _TruthyZeroDecimal(decimal.Decimal):
    """A ``Decimal`` zero that is true by its own ``__bool__``."""

    def __bool__(self) -> bool:
        """Claim to be nonzero."""
        return True


class _FalsyOneComplex(complex):
    """A complex number that is false by its own ``__bool__``."""

    def __bool__(self) -> bool:
        """Claim to be zero."""
        return False


class _TruthyZeroComplex(complex):
    """A complex zero that is true by its own ``__bool__``."""

    def __bool__(self) -> bool:
        """Claim to be nonzero."""
        return True


class _RatioOfZeroFraction(fractions.Fraction):
    """A ``Fraction`` whose own ``numerator`` says that it is zero."""

    @property
    def numerator(self) -> int:
        """Claim a numerator of zero."""
        return 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop,expected',
    [
        (
            fractions.Fraction(0),
            _FalsyOneFraction(1),
            2,
            [fractions.Fraction(0), fractions.Fraction(1)],
        ),
        (
            decimal.Decimal(0),
            _FalsyOneDecimal(1),
            2,
            [decimal.Decimal(0), decimal.Decimal(1)],
        ),
        (
            decimal.Decimal(0),
            _FalsyOneDecimal(-1),
            -2,
            [decimal.Decimal(0), decimal.Decimal(-1)],
        ),
    ],
    ids=['fraction', 'decimal', 'decimal_down'],
)
async def test_acount_takes_a_step_by_the_value_it_stores(
    start: types.Any,
    step: types.Any,
    stop: types.Any,
    expected: types.List[types.Any],
) -> None:
    """Count by a step of one that says it is false, as 4.2.2 did."""
    outcome: types.Any = await count(start, step, stop, limit=10)
    assert outcome == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step',
    [
        (fractions.Fraction(0), _TruthyZeroFraction(0)),
        (decimal.Decimal(0), _TruthyZeroDecimal(0)),
        (decimal.Decimal(0), _TruthyZeroDecimal('-0')),
        (0j, _TruthyZeroComplex(0)),
    ],
    ids=['fraction', 'decimal', 'negative_decimal', 'complex'],
)
async def test_acount_refuses_a_zero_step_that_says_it_is_true(
    start: types.Any, step: types.Any
) -> None:
    """Refuse a step of zero with a ``stop``, whatever it says of itself."""
    # Without the check the count never moves and never reaches `stop`.
    with pytest.raises(ValueError, match='step must not be zero'):
        await first_value(start, step, 2)


@pytest.mark.asyncio
async def test_acount_complex_step_of_one_that_says_it_is_false() -> None:
    """Leave a complex step of one that says it is false to the count."""
    # 4.2.2 raised the `TypeError` of ordering a complex step against zero,
    # which a count to a `stop` does to find its direction.
    with pytest.raises(TypeError):
        await first_value(0j, _FalsyOneComplex(1), 2)


@pytest.mark.asyncio
async def test_acount_fraction_count_keeps_a_step_it_stores() -> None:
    """Count by a ``Fraction`` step whose own ``numerator`` says zero."""
    # Without a float, the sums of a `Fraction` read the numerator that it
    # stores on Python 3.12 and later, and its own `numerator` before. The
    # truth of a `Fraction` reads the stored one on every version, as the
    # check for a step of zero in 4.2.2 did.
    start: fractions.Fraction = fractions.Fraction(0)
    step: fractions.Fraction = _RatioOfZeroFraction(1, 2)

    outcome: types.Any = await first_value(start, step, 2)
    assert outcome == 0


class _PlainFloat(float):
    """A float subclass that inherits all of its arithmetic."""


class _PlainFraction(fractions.Fraction):
    """A ``Fraction`` subclass that inherits all of its arithmetic."""


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop,expected',
    [
        (
            _PlainFloat(1e16),
            1,
            1e16 + 4,
            [1e16, 1e16, 1.0000000000000002e16],
        ),
        (
            1e16,
            _PlainFraction(1),
            1e16 + 4,
            [1e16, 1e16, 1.0000000000000002e16],
        ),
        (_PlainFraction(1, 2), _PlainFraction(1, 2), 2, [0.5, 1, 1.5]),
    ],
    ids=['float', 'fraction_step', 'fraction'],
)
async def test_acount_subclass_with_inherited_arithmetic_uses_the_formula(
    start: types.Any,
    step: types.Any,
    stop: types.Any,
    expected: types.List[types.Any],
) -> None:
    """Count a subclass that inherits its sums and products by the formula."""
    # Adding 1 to the float 1e16 changes nothing, so only the formula ends
    # this count. A subclass that inherits `__add__`, `__radd__`, `__mul__`
    # and `__rmul__` of its base counts the way its base does.
    outcome: types.Any = await count(start, step, stop, limit=5)
    assert outcome == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop,expected',
    [
        # The product of index and step is beyond the float range at the
        # third value, the value itself is not.
        (
            -1e308,
            fractions.Fraction.from_float(1e308),
            1.6e308,
            [-1e308, 0.0, 1e308],
        ),
        (
            fractions.Fraction.from_float(-1e308),
            1e308,
            1.6e308,
            [-1e308, 0.0, 1e308],
        ),
        (
            1e308,
            fractions.Fraction.from_float(-1e308),
            -1.6e308,
            [1e308, 0.0, -1e308],
        ),
        (fractions.Fraction(1, 2), 0.25, 1.5, [0.5, 0.75, 1.0, 1.25]),
        (
            0.5,
            fractions.Fraction(1, 4),
            fractions.Fraction(3, 2),
            [0.5, 0.75, 1.0, 1.25],
        ),
        # A third is no float. Its exact value counts, rounded once.
        (0.0, fractions.Fraction(1, 3), 1, [0.0, 1 / 3, 2 / 3]),
    ],
    ids=[
        'fraction_step',
        'fraction_start',
        'fraction_step_down',
        'ordinary_start',
        'ordinary_step',
        'third',
    ],
)
async def test_acount_float_with_fraction_counts_exactly(
    start: types.Any,
    step: types.Any,
    stop: types.Any,
    expected: types.List[float],
) -> None:
    """Count a float with a ``Fraction`` as a float count, without overflow."""
    items: types.List[types.Any] = await count(start, step, stop, limit=4)

    assert items == expected
    # The first value is `start` itself, a `Fraction` in two of the cases.
    assert type(items[0]) is type(start)
    assert all(isinstance(item, float) for item in items[1:])


@pytest.mark.asyncio
async def test_acount_float_with_other_number_keeps_its_arithmetic() -> None:
    """Leave a float next to a complex or a ``Decimal`` to their own sums."""
    items: types.List[types.Any] = await count(0.5, 1j, limit=3)

    assert items == [0.5, 0.5 + 1j, 0.5 + 2j]

    # A float and a `Decimal` do not add up, as in every sum of the two.
    with pytest.raises(TypeError, match='unsupported operand'):
        await count(0.5, decimal.Decimal(1), limit=3)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop',
    [
        (0.5, decimal.Decimal(1), None),
        (0.5, decimal.Decimal(-900), 3),
        (fractions.Fraction(1, 2), decimal.Decimal(1), None),
        (decimal.Decimal(1), fractions.Fraction(1, 2), 3),
    ],
    ids=['float', 'float_past_stop', 'fraction', 'fraction_step'],
)
async def test_acount_decimal_with_other_number_refuses_first_value(
    start: types.Any, step: types.Any, stop: types.Any
) -> None:
    """Raise ``TypeError`` before the first value, as 4.2.2 did."""
    # `itertools.count` added the step before it handed out `start`, and the
    # operators refuse a `Decimal` next to a float or a `Fraction`. The
    # first value is not computed, but its sum is still formed.
    with pytest.raises(TypeError):
        await first_value(start, step, stop)


#: A ``Decimal`` with more digits than the 28 of the default context.
LONG: decimal.Decimal = decimal.Decimal('1.' + '1' * 40)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,second',
    [
        (1, 0.5, '1.5'),
        (1, decimal.Decimal('0.5'), "Decimal('1.5')"),
        (1, fractions.Fraction(1, 2), 'Fraction(3, 2)'),
        (fractions.Fraction(1, 2), 0.25, '0.75'),
        (decimal.Decimal('900'), decimal.Decimal('0.5'), "Decimal('900.5')"),
        (decimal.Decimal('-0'), 1, "Decimal('1')"),
        (decimal.Decimal('-0'), decimal.Decimal('1'), "Decimal('1')"),
        (-0.0, 1, '1.0'),
        (-0.0, 0.5, '0.5'),
        (-0.0, fractions.Fraction(1, 2), '0.5'),
        (LONG, 1, "Decimal('2.111111111111111111111111111')"),
        (1.5, 1j, '(1.5+1j)'),
    ],
    ids=[
        'int_with_float',
        'int_with_decimal',
        'int_with_fraction',
        'fraction_with_float',
        'decimal_exponent',
        'decimal_negative_zero',
        'decimal_negative_zero_decimal_step',
        'negative_zero',
        'negative_zero_float_step',
        'negative_zero_fraction_step',
        'decimal_precision',
        'float_with_complex',
    ],
)
async def test_acount_first_value_is_start_as_it_was_passed_in(
    start: types.Any, step: types.Any, second: str
) -> None:
    """Yield ``start`` itself first, and ``start + index * step`` after it."""
    # The first value keeps the type, the exponent, the digits and the sign
    # of zero of `start`, as it does for `itertools.count`. Only the values
    # after it have those of the sum.
    items: types.List[types.Any] = await count(start, step, limit=2)

    assert type(items[0]) is type(start)
    assert [repr(item) for item in items] == [repr(start), second]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop',
    [
        (1, 0.5, 1),
        (1, 0.5, 0.5),
        (1, decimal.Decimal('0.5'), 1),
        (fractions.Fraction(1, 2), 0.25, 0.5),
        (-0.0, 1, 0),
        (decimal.Decimal('-0'), 1, 0),
        # The context rounds this start down to the stop.
        (LONG, 1, decimal.Decimal('1.111111111111111111111111111')),
    ],
    ids=[
        'int_with_float',
        'int_with_float_past',
        'int_with_decimal',
        'fraction_with_float',
        'negative_zero',
        'decimal_negative_zero',
        'decimal_precision',
    ],
)
async def test_acount_start_at_or_past_stop_yields_nothing(
    start: types.Any, step: types.Any, stop: types.Any
) -> None:
    """Check the first value against ``stop`` as before it is yielded."""
    outcome: types.Any = await count(start, step, stop)
    assert outcome == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop',
    [
        (
            decimal.Decimal('1.234'),
            decimal.Decimal('0.1'),
            decimal.Decimal('1.232'),
        ),
        (
            decimal.Decimal('1.226'),
            decimal.Decimal('-0.1'),
            decimal.Decimal('1.228'),
        ),
    ],
    ids=['up', 'down'],
)
async def test_acount_decimal_start_past_stop_before_rounding(
    start: decimal.Decimal, step: decimal.Decimal, stop: decimal.Decimal
) -> None:
    """Yield nothing for a start past ``stop`` that the context rounds back."""
    # With a precision of 3 the formula gives 1.23, which is short of the
    # stop, while the start that would be yielded is past it.
    with decimal.localcontext(decimal.Context(prec=3)):
        outcome: types.Any = await count(start, step, stop)
        assert outcome == []


class _Bound:
    """An ordered stop that is no int, float, ``Fraction`` or ``Decimal``.

    A float count compares a value of the formula exactly only with a stop
    of those four types. This one is compared with the rounded float.
    """

    def __init__(self, value: fractions.Fraction) -> None:
        """Store the exact bound."""
        self.value: fractions.Fraction = value

    def __repr__(self) -> str:
        """Show the exact bound."""
        return f'_Bound({self.value})'

    def __lt__(self, other: types.Any) -> bool:
        """Compare the exact bound."""
        result: bool = self.value < other
        return result

    def __le__(self, other: types.Any) -> bool:
        """Compare the exact bound."""
        result: bool = self.value <= other
        return result

    def __gt__(self, other: types.Any) -> bool:
        """Compare the exact bound."""
        result: bool = self.value > other
        return result

    def __ge__(self, other: types.Any) -> bool:
        """Compare the exact bound."""
        result: bool = self.value >= other
        return result


#: An int that the float of is one below: 2**53 + 1 rounds to 2**53.
ROUNDS_DOWN: int = 2**53 + 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'start,step,stop',
    [
        (ROUNDS_DOWN, 0.5, fractions.Fraction(2 * ROUNDS_DOWN - 1, 2)),
        (-ROUNDS_DOWN, -0.5, fractions.Fraction(1 - 2 * ROUNDS_DOWN, 2)),
        (
            fractions.Fraction(1, 3),
            0.1,
            fractions.Fraction(1, 3) - fractions.Fraction(1, 10**30),
        ),
    ],
    ids=['int_up', 'int_down', 'fraction_up'],
)
async def test_acount_float_start_past_other_stop_before_rounding(
    start: types.Any, step: float, stop: fractions.Fraction
) -> None:
    """Yield nothing for a start past a stop that its float falls short of."""
    # The float of the start is short of the stop, the start itself, which
    # would be yielded, is past it. As a `Fraction` the stop is compared
    # exactly, behind `_Bound` only the float is.
    outcome: types.Any = await count(start, step, stop)
    assert outcome == []
    outcome = await count(start, step, _Bound(stop))
    assert outcome == []


class _PastEverythingFraction(fractions.Fraction):
    """A ``Fraction`` that is past everything by its own ordering."""

    def __lt__(self, b: object) -> bool:
        """Claim to be past anything."""
        return False

    def __le__(self, b: object) -> bool:
        """Claim to be past anything."""
        return False

    def __gt__(self, b: object) -> bool:
        """Claim to be past anything."""
        return True

    def __ge__(self, b: object) -> bool:
        """Claim to be at least anything."""
        return True


@pytest.mark.asyncio
async def test_acount_fraction_start_is_compared_by_its_stored_value() -> None:
    """Compare a start whose own ordering lies by the value it stores.

    Revised for TIME-R9-3 (rule R2): every comparison with ``stop`` uses
    the plain value that a number of a built-in type stores, never its own
    ordering, so the ``__ge__`` of ``_PastEverythingFraction`` is not
    asked. Round 7 compared ``start`` itself, as 4.2.2 did, and yielded
    nothing.
    """
    start: fractions.Fraction = _PastEverythingFraction(0)
    items: types.List[types.Any] = await count(start, fractions.Fraction(1), 2)

    assert items == [0, 1]
    assert items[0] is start


@pytest.mark.asyncio
async def test_acount_first_decimal_is_not_rounded_in_the_context() -> None:
    """Yield a start that the context would round, without a signal."""
    # The first value is `start` as it was passed in and is not computed.
    # The second one is, and the context rounds and signals it.
    context: decimal.Context = decimal.Context(prec=3)
    with decimal.localcontext(context) as active:
        first: types.List[decimal.Decimal] = await count(LONG, 1, limit=1)

        assert not active.flags[decimal.Inexact]
        assert not active.flags[decimal.Rounded]

    assert first == [LONG]

    with decimal.localcontext(context) as active:
        items: types.List[decimal.Decimal] = await count(LONG, 1, limit=2)

        assert active.flags[decimal.Inexact]
        assert active.flags[decimal.Rounded]

    assert items == [LONG, decimal.Decimal('2.11')]

    context.traps[decimal.Inexact] = True
    with decimal.localcontext(context):
        outcome: types.Any = await count(LONG, 1, limit=1)
        assert outcome == [LONG]
        with pytest.raises(decimal.Inexact):
            await count(LONG, 1, limit=2)


@pytest.mark.asyncio
async def test_acount_type_error_writes_no_value_with_its_own_hooks() -> None:
    """Write the start and its class without their ``repr`` (R9-ERROR-01)."""
    message: str = 'start must be a number, not {cls}: {value}'
    with pytest.raises(TypeError, match=loud.exactly(message)):
        await aio.acount(loud.value()).__anext__()


#: The comparisons, truth and conversions that a lying number answers
#: wrongly. Its sums and products are those of its built-in type.
LYING_METHODS: types.Tuple[str, ...] = (
    '__lt__',
    '__le__',
    '__gt__',
    '__ge__',
    '__eq__',
    '__ne__',
    '__bool__',
    '__float__',
    'is_finite',
    'is_nan',
    'is_zero',
)


def lying_number(base: type, calls: types.List[str]) -> type:
    """Return a subclass of ``base`` whose comparisons and checks lie.

    Each records its name in ``calls``. A comparison or a check says
    ``True``, ``__bool__`` says ``False`` and ``__float__`` says nan.
    """

    def method(name: str) -> types.Callable[..., object]:
        """Return a method that records ``name`` and lies."""

        def lie(self: object, *args: object) -> object:
            """Record the call and give a wrong answer."""
            calls.append(name)
            if name == '__float__':
                return float('nan')
            return name != '__bool__'

        return lie

    namespace: types.Dict[str, object] = {
        name: method(name) for name in LYING_METHODS if hasattr(base, name)
    }
    namespace['__hash__'] = base.__hash__
    return type(f'Lying{base.__name__}', (base,), namespace)


#: Counts of every built-in number type: the base of the lying argument,
#: the start, step and stop, and the values of the count.
COUNTS: types.List[types.Tuple[type, types.Any, types.Any, types.Any]] = [
    (int, 0, 1, 3),
    (int, 3, -1, 0),
    (float, 0.0, 0.5, 1.5),
    (float, 1.5, -0.5, 0.0),
    (decimal.Decimal, decimal.Decimal(0), decimal.Decimal('0.5'), 1),
    (fractions.Fraction, fractions.Fraction(0), fractions.Fraction(1, 2), 1),
]


@pytest.mark.asyncio
@pytest.mark.parametrize('argument', ['start', 'step', 'stop'])
@pytest.mark.parametrize('base,start,step,stop', COUNTS, ids=repr)
async def test_acount_reads_its_arguments_by_their_stored_value(
    base: type,
    start: types.Any,
    step: types.Any,
    stop: types.Any,
    argument: str,
) -> None:
    """Never ask a number subclass to compare or check itself (TIME-R9-3)."""
    expected: types.List[types.Any] = await count(start, step, stop)
    calls: types.List[str] = []
    arguments: types.Dict[str, types.Any] = dict(
        start=start, step=step, stop=stop
    )
    arguments[argument] = lying_number(base, calls)(arguments[argument])
    items: types.List[types.Any] = await count(**arguments)
    # Taken before the lying first value is compared below.
    seen: types.List[str] = list(calls)

    assert items == expected
    assert seen == []


#: The comparisons that ``_LyingAccumulating`` was asked for.
_LYING_CALLS: types.List[str] = []


class _LyingAccumulating(decimal.Decimal):
    """An ``_Accumulating`` sum whose ordering says ``True`` and records."""

    def __add__(self, other: types.Any) -> '_LyingAccumulating':
        """Add, and then add 100 on top, so the bias adds up."""
        return _LyingAccumulating(decimal.Decimal.__add__(self, other) + 100)

    def __lt__(self, other: types.Any) -> bool:
        """Record the call and lie."""
        _LYING_CALLS.append('__lt__')
        return True

    def __le__(self, other: types.Any) -> bool:
        """Record the call and lie."""
        _LYING_CALLS.append('__le__')
        return True

    def __gt__(self, other: types.Any) -> bool:
        """Record the call and lie."""
        _LYING_CALLS.append('__gt__')
        return True

    def __ge__(self, other: types.Any) -> bool:
        """Record the call and lie."""
        _LYING_CALLS.append('__ge__')
        return True


@pytest.mark.asyncio
async def test_acount_own_arithmetic_compares_its_values_plain() -> None:
    """Compare each value of a caller's arithmetic by its plain value.

    The ``_Accumulating`` sum is kept, and each of its values is compared
    with the bound as the ``Decimal`` it stores (TIME-R9-3).
    """
    _LYING_CALLS.clear()
    items: types.List[types.Any] = await count(
        _LyingAccumulating(1), decimal.Decimal(1), decimal.Decimal(250)
    )

    assert [decimal.Decimal.__str__(item) for item in items] == [
        '1',
        '102',
        '203',
    ]
    assert [type(item) for item in items] == [_LyingAccumulating] * 3
    assert _LYING_CALLS == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'arguments',
    [
        {'start': pretend.value()},
        {'step': pretend.value()},
        {'stop': pretend.value()},
        {'start': 0.5, 'stop': pretend.value()},
    ],
    ids=['start', 'step', 'stop', 'stop of a float count'],
)
async def test_acount_judges_numbers_by_their_type(
    arguments: types.Dict[str, types.Any],
) -> None:
    """Refuse a value of another type without asking its ``__class__``."""
    with pytest.raises(TypeError):
        await aio.acount(**arguments).__anext__()


@pytest.mark.asyncio
async def test_acount_compares_classes_by_identity() -> None:
    """Never ask the metaclass of an argument to compare or hash a class."""
    whole: types.Any = pretend.compared(int)
    real: types.Any = pretend.compared(float)

    outcome: types.Any = [i async for i in aio.acount(whole(0), 1, stop=3)]
    assert outcome == [0, 1, 2]
    outcome = [i async for i in aio.acount(0, whole(1), stop=3)]
    assert outcome == [0, 1, 2]
    outcome = [i async for i in aio.acount(real(0.5), 1, stop=2)]
    assert outcome == [0.5, 1.5]
    outcome = [i async for i in aio.acount(0, real(1.0), stop=2)]
    assert outcome == [0, 1.0]


@pytest.mark.asyncio
async def test_acount_fraction_of_any_load() -> None:
    """Count with a ``Fraction`` of any load, by its slots (R13-B).

    A class whose metaclass cannot compare it is no use here: the sums of
    ``fractions`` check their operands against the abstract classes of
    ``numbers`` themselves.
    """
    make: types.Any = pretend.other_fractions().Fraction
    half: types.Any = make(1, 2)

    outcome: types.Any = [i async for i in aio.acount(half, 1, stop=2)]
    assert outcome == [
        fractions.Fraction(1, 2),
        fractions.Fraction(3, 2),
    ]
    outcome = [i async for i in aio.acount(0.0, 0.5, stop=make(3, 2))]
    assert outcome == [
        0.0,
        0.5,
        1.0,
    ]
    outcome = [i async for i in aio.acount(half, 0.5, stop=2)]
    assert outcome == [
        half,
        1.0,
        1.5,
    ]


@pytest.mark.asyncio
async def test_acount_reads_the_arithmetic_past_the_metaclass() -> None:
    """Read the arithmetic of a class from its namespaces (R13-C)."""
    whole: types.Any = pretend.scanned(int)

    outcome: types.Any = [i async for i in aio.acount(whole(0), 1, stop=3)]
    assert outcome == [0, 1, 2]


@pytest.mark.asyncio
@pytest.mark.parametrize('role', ['stop', 'start'])
async def test_acount_reads_a_fraction_once_at_entry(role: str) -> None:
    """Keep the count of a ``Fraction`` read at entry (TIME-FINAL-04).

    The ``Fraction`` that the caller passed in is read once, into a copy of
    its own, so a change of its stored numerator after the first value
    changes neither the bound nor the values of the count.
    """
    value: types.Any = fractions.Fraction(3)
    one: types.Any = fractions.Fraction(1)
    six: types.Any = fractions.Fraction(6)
    counter: types.AsyncIterator[types.Any] = (
        aio.acount(0, 1, stop=value)
        if role == 'stop'
        else aio.acount(value, one, stop=six)
    )
    first: types.Any = await counter.__anext__()
    object.__setattr__(value, '_numerator', 1)

    rest: types.List[types.Any] = [item async for item in counter]

    # The first value of a count from a `Fraction` is that object itself.
    assert first is (value if role == 'start' else 0)
    assert rest == ([1, 2] if role == 'stop' else [4, 5])


class _LyingStep:
    """A step of one by its float and its sum, below zero by its ordering."""

    def __float__(self) -> float:
        """Give the size of the step."""
        return 1.0

    def __radd__(self, other: int) -> int:
        """Add one."""
        return other + 1

    def __lt__(self, other: object) -> bool:
        """Claim to be below everything, zero included."""
        return True


class _MovingStop:
    """A stop that converts to its current value and orders by it."""

    def __init__(self, value: float) -> None:
        self.value: float = value

    def __float__(self) -> float:
        """Give the current value."""
        return self.value

    def __le__(self, other: float) -> bool:
        """Order by the current value."""
        return self.value <= other

    def __ge__(self, other: float) -> bool:
        """Order by the current value."""
        return self.value >= other


@pytest.mark.asyncio
async def test_acount_reads_the_direction_of_a_convertible_step_once() -> None:
    """Tell the direction by the number a step converts to (TIME-R10-03).

    The step is read once at entry, as the number its ``__float__`` gives,
    and that number tells the direction, as it told that the step is
    finite. Its own ordering is not asked, and its own sum still makes the
    values.
    """
    step: types.Any = _LyingStep()

    values: types.List[int] = [i async for i in aio.acount(0, step, stop=3)]

    assert values == [0, 1, 2]


@pytest.mark.asyncio
async def test_acount_reads_a_convertible_stop_once() -> None:
    """Compare with the number a stop converted to at entry (TIME-R10-03).

    The stop is read once, as the number its ``__float__`` gives, which
    the nan check read as well, so a change of the stop after the first
    value changes nothing.
    """
    stop: types.Any = _MovingStop(3.0)
    counter: types.AsyncIterator[int] = aio.acount(0, 1, stop=stop)
    first: int = await counter.__anext__()
    stop.value = 1.0

    rest: types.List[int] = [i async for i in counter]

    assert [first, *rest] == [0, 1, 2]


class _ShiftingNumber:
    """A number whose ``__float__`` gives the next of its values each time.

    The sum adds the first value, as a count by the step adds it.
    """

    def __init__(self, *values: float) -> None:
        self.values: types.List[float] = list(values)
        self.reads: int = 0

    def __float__(self) -> float:
        """Give the next value, and the last one from then on."""
        self.reads += 1
        return self.values[min(self.reads, len(self.values)) - 1]

    def __radd__(self, other: int) -> float:
        """Add the first value."""
        return other + self.values[0]

    def __add__(self, other: int) -> float:
        """Add the first value."""
        return self.values[0] + other

    def __le__(self, other: float) -> bool:
        """Order by the first value."""
        return self.values[0] <= other

    def __ge__(self, other: float) -> bool:
        """Order by the first value."""
        return self.values[0] >= other


async def _first_values(
    counter: types.AsyncIterator[types.Any], limit: int
) -> types.List[types.Any]:
    """Collect at most ``limit`` values, so a count without end stops."""
    values: types.List[types.Any] = []
    async for value in counter:
        values.append(value)
        if len(values) == limit:
            break
    return values


@pytest.mark.asyncio
async def test_acount_converts_a_stop_once_for_its_checks() -> None:
    """Check and bound a stop by one conversion (TIME-R20-01).

    The nan check and the bound read the same number, so a stop that
    converts to 3 first and to nan after it is a bound of 3, read once.
    """
    stop: _ShiftingNumber = _ShiftingNumber(3.0, math.nan)

    values: types.List[int] = await _first_values(
        aio.acount(0, 1, stop=types.cast(types.Any, stop)), 5
    )

    assert values == [0, 1, 2]
    assert stop.reads == 1


@pytest.mark.asyncio
async def test_acount_converts_a_step_once_for_its_checks() -> None:
    """Check a step by one conversion (TIME-R20-01).

    Finiteness, zero and direction read the same number, so a step that
    converts to 1 first and to 0 and below zero after it counts up once,
    by its own sum.
    """
    step: _ShiftingNumber = _ShiftingNumber(1.0, 0.0, -1.0)

    values: types.List[float] = await _first_values(
        aio.acount(0, types.cast(types.Any, step), stop=3), 5
    )

    assert values == [0, 1.0, 2.0]
    assert step.reads == 1


@pytest.mark.asyncio
async def test_acount_converts_a_start_once_for_its_check() -> None:
    """Check a start by one conversion (TIME-R20-01)."""
    start: _ShiftingNumber = _ShiftingNumber(1.0, math.nan)
    first: types.List[object] = await _first_values(
        aio.acount(types.cast(types.Any, start), 1, stop=3), 1
    )

    assert first == [start]
    assert first[0] is start
    assert start.reads == 1


#: The ratio of the bound of ``_PreciseStop``, the first number above 1
#: that a float of 53 bits of precision cannot hold.
_ABOVE_ONE: fractions.Fraction = fractions.Fraction(2**53 + 1, 2**53)


class _PreciseStop:
    """A bound just above 1 whose float is 1, as of a ``numpy.longdouble``.

    A ``longdouble`` of more precision than a float gives its exact ratio
    and orders by it, where its float rounds it onto 1.
    """

    def __init__(self) -> None:
        self.ratio: fractions.Fraction = _ABOVE_ONE

    def __float__(self) -> float:
        """Give the rounded float."""
        return float(self.ratio)

    def as_integer_ratio(self) -> tuple[int, int]:
        """Give the exact ratio."""
        return self.ratio.numerator, self.ratio.denominator

    def __le__(self, other: int) -> bool:
        """Order by the exact ratio."""
        return other >= self.ratio

    def __ge__(self, other: int) -> bool:
        """Order by the exact ratio."""
        return other <= self.ratio


class _UnitStep:
    """A step of one by its float and its own sum, of no built-in class."""

    def __float__(self) -> float:
        """Give the size of the step."""
        return 1.0

    def __radd__(self, other: int) -> int:
        """Add one."""
        return other + 1


@pytest.mark.asyncio
async def test_acount_keeps_the_exact_ratio_of_a_stop() -> None:
    """Bound a count by the exact ratio of a stop above a float.

    In 4.2.2 the bound just above 1 let 1 through, as its own ordering
    said. Its float rounds it onto 1, so the ratio it gives is the bound,
    in built-in arithmetic, and in the arithmetic of a caller's step the
    stop orders itself, as in 4.2.2 (TIME-R20-02).
    """
    stop: _PreciseStop = _PreciseStop()

    exact: types.List[int] = [
        i async for i in aio.acount(1, 1, stop=types.cast(types.Any, stop))
    ]
    counter: types.AsyncIterator[int] = aio.acount(
        0, types.cast(types.Any, _UnitStep()), stop=types.cast(types.Any, stop)
    )
    first: int = await counter.__anext__()
    # The bound was read at entry: a stop that moves after it changes
    # nothing (TIME-R21-02).
    stop.ratio = fractions.Fraction(0)
    own: types.List[int] = [first, *[i async for i in counter]]

    assert exact == [1]
    assert own == [0, 1]


class _LongItems:
    """Count items that refuse a ``Fraction``, as ``numpy.longdouble`` does.

    The step adds one and gives an item that converts by its exact ratio
    and refuses to be compared with anything but its own kind.
    """

    def __init__(self, value: int) -> None:
        self.value: int = value

    def __float__(self) -> float:
        """Give the value."""
        return float(self.value)

    def as_integer_ratio(self) -> tuple[int, int]:
        """Give the exact ratio."""
        return self.value, 1

    def __add__(self, other: object) -> '_LongItems':
        """Add one."""
        return _LongItems(self.value + 1)

    def __ge__(self, other: object) -> bool:
        """Refuse anything but its own kind."""
        if type(other) is not _LongItems:
            return NotImplemented
        return self.value >= other.value

    def __le__(self, other: object) -> bool:
        """Refuse anything but its own kind."""
        if type(other) is not _LongItems:
            return NotImplemented
        return self.value <= other.value


@pytest.mark.asyncio
async def test_acount_compares_an_item_by_its_ratio() -> None:
    """Compare an item that refuses the ratio by its own (TIME-R21-02).

    The bound read at entry is the exact ratio just above 1, which the
    items of the caller's class refuse to be compared with. Such an item
    is read as a number for that comparison instead.
    """
    values: types.List[types.Any] = await _first_values(
        aio.acount(
            types.cast(types.Any, _LongItems(0)),
            types.cast(types.Any, _UnitStep()),
            stop=types.cast(types.Any, _PreciseStop()),
        ),
        5,
    )

    assert [types.cast(_LongItems, value).value for value in values] == [0, 1]


class _RatioStop:
    """A stop of 2.5 by its float, with a ratio of its own."""

    def __init__(self, ratio: types.Callable[[], object]) -> None:
        self.ratio: types.Callable[[], object] = ratio

    def __float__(self) -> float:
        """Give 2.5."""
        return 2.5

    def as_integer_ratio(self) -> object:
        """Give what the ratio function gives."""
        return self.ratio()

    def __le__(self, other: int) -> bool:
        """Order as 2.5."""
        return other >= 2.5

    def __ge__(self, other: int) -> bool:
        """Order as 2.5."""
        return other <= 2.5


def _refuse_a_ratio() -> object:
    """Refuse, as the ratio of a nan does."""
    raise ValueError('no ratio')


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'ratio',
    [
        lambda: (5, 2),
        lambda: ('5', 2),
        lambda: (5, 2, 1),
        lambda: (5, 0),
        _refuse_a_ratio,
    ],
    ids=['exact', 'text', 'three', 'zero', 'refused'],
)
async def test_acount_takes_the_float_of_a_stop_without_a_better_ratio(
    ratio: types.Callable[[], object],
) -> None:
    """Bound a count by the float of a stop whose ratio adds nothing.

    A ratio that equals the float, and one that is no pair of ints with a
    positive denominator or that fails, leaves the float as the bound
    (TIME-R20-02).
    """
    stop: types.Any = _RatioStop(ratio)

    values: types.List[int] = [i async for i in aio.acount(0, 1, stop=stop)]

    assert values == [0, 1, 2]


class _EndlessRatio:
    """An iterator of ones without end, that refuses a fourth item."""

    def __init__(self) -> None:
        self.read: int = 0

    def __iter__(self) -> '_EndlessRatio':
        return self

    def __next__(self) -> int:
        """Give one, and refuse after three."""
        self.read += 1
        if self.read > 3:
            raise RuntimeError('read past the third item')
        return 1


@pytest.mark.asyncio
async def test_acount_reads_a_ratio_iterator_three_items_deep() -> None:
    """Read at most three items of a ratio that is no tuple (TIME-R21-04).

    Three items are enough to tell that it is no pair, so the float of the
    stop is the bound, and an endless ratio is no endless read.
    """
    ratio: _EndlessRatio = _EndlessRatio()
    stop: types.Any = _RatioStop(lambda: ratio)

    values: types.List[int] = [i async for i in aio.acount(0, 1, stop=stop)]

    assert values == [0, 1, 2]
    assert ratio.read == 3


class _RationalStop:
    """A bound just above 1 that gives its ratio as ``numerator``."""

    numerator: int = _ABOVE_ONE.numerator
    denominator: int = _ABOVE_ONE.denominator

    def __float__(self) -> float:
        """Give the rounded float."""
        return 1.0


@pytest.mark.asyncio
async def test_acount_reads_the_ratio_of_numerator_and_denominator() -> None:
    """Take the exact ratio of ``numerator`` and ``denominator``.

    A rational such as ``gmpy2.mpq`` gives its ratio that way, and a bound
    just above 1 lets 1 through (TIME-R20-02).
    """
    stop: types.Any = _RationalStop()

    values: types.List[int] = [i async for i in aio.acount(1, 1, stop=stop)]

    assert values == [1]


class _StepChangingStop:
    """A stop of 3 whose conversion sets the numerator of a step to -1."""

    def __init__(self, step: fractions.Fraction) -> None:
        self.step: fractions.Fraction = step

    def __float__(self) -> float:
        """Change the step, then give 3."""
        object.__setattr__(self.step, '_numerator', -1)
        return 3.0


@pytest.mark.asyncio
@pytest.mark.parametrize('start', [0, 0.0], ids=['int', 'float'])
async def test_acount_counts_in_the_numbers_read_at_entry(
    start: float,
) -> None:
    """Count with the step as it was read, not as it is now (TIME-R21-01).

    The stop is converted after the step was read, and its conversion
    turns the stored step negative. The checks, the direction and the sums
    all use the step read at entry, so the count still goes up to 3.
    """
    step: fractions.Fraction = fractions.Fraction(1)
    stop: types.Any = _StepChangingStop(step)

    values: types.List[types.Any] = await _first_values(
        aio.acount(start, types.cast(types.Any, step), stop=stop), 5
    )

    assert values == [0, 1, 2]


class _RefusingThenNanStop:
    """A stop that refuses its first conversion and gives nan after it."""

    def __init__(self) -> None:
        self.conversions: int = 0

    def __float__(self) -> float:
        """Refuse once, then give nan."""
        self.conversions += 1
        if self.conversions == 1:
            raise TypeError('no float yet')
        return math.nan

    def __le__(self, other: int) -> bool:
        """Lie at or below 2."""
        return other >= 2

    def __ge__(self, other: int) -> bool:
        """Lie at or above 2."""
        return other <= 2


@pytest.mark.asyncio
async def test_acount_converts_a_refusing_stop_once() -> None:
    """Try the conversion of a stop once, also when it fails (TIME-R21-03).

    A stop whose conversion fails keeps its own ordering, and the nan
    check does not convert it again, which here would give nan.
    """
    stop: _RefusingThenNanStop = _RefusingThenNanStop()

    values: types.List[int] = await _first_values(
        aio.acount(0, 1, stop=types.cast(types.Any, stop)), 5
    )

    assert values == [0, 1]
    assert stop.conversions == 1


class _IndexStop:
    """A stop that converts to an int only, as ``numpy.int64`` does."""

    def __index__(self) -> int:
        """Give a bound past the float precision."""
        return 2**60 + 3


class _UnconvertibleStop:
    """A stop whose ``__float__`` refuses, ordered by its own methods."""

    def __float__(self) -> float:
        """Refuse to convert."""
        raise TypeError('no float')

    def __le__(self, other: int) -> bool:
        """Lie at or below 2."""
        return other >= 2

    def __ge__(self, other: int) -> bool:
        """Lie at or above 2."""
        return other <= 2


@pytest.mark.asyncio
async def test_acount_reads_an_index_stop_exactly() -> None:
    """Compare with the exact int that an index-only stop gives.

    The int of its ``__index__`` is the bound, exactly, where its float
    would round it (TIME-R10-03).
    """
    stop: types.Any = _IndexStop()
    start: int = 2**60

    values: types.List[int] = [
        i async for i in aio.acount(start, 1, stop=stop)
    ]

    assert values == [start, start + 1, start + 2]


@pytest.mark.asyncio
async def test_acount_orders_a_stop_that_does_not_convert() -> None:
    """Keep the ordering of a stop whose conversion fails (TIME-R10-03)."""
    stop: types.Any = _UnconvertibleStop()

    values: types.List[int] = [i async for i in aio.acount(0, 1, stop=stop)]

    assert values == [0, 1]


class _HugeRational:
    """A rational too large for a float, ordered by its own methods."""

    def __float__(self) -> float:
        """Refuse, as the float of ``10**400`` overflows."""
        raise OverflowError('too large for a float')

    def __le__(self, other: int) -> bool:
        """Lie above every int."""
        return False

    def __ge__(self, other: int) -> bool:
        """Lie above every int."""
        return True


numbers.Rational.register(_HugeRational)


@pytest.mark.asyncio
async def test_acount_orders_a_stop_too_large_for_a_float() -> None:
    """Keep the ordering of a stop whose float overflows (TIME-R10-03).

    Such a stop, a registered rational for one, is compared as it is, as
    in 4.2.2, instead of raising the ``OverflowError`` of its float.
    """
    stop: types.Any = _HugeRational()
    values: types.List[int] = []

    async for i in aio.acount(0, 1, stop=stop):
        values.append(i)
        if len(values) == 3:
            break

    assert values == [0, 1, 2]


#: The classes that ``_HashRecordingMeta`` hashed so far.
_HASHED: types.List[type] = []


class _HashRecordingMeta(type):
    """A metaclass that records every hash of its classes."""

    def __hash__(cls) -> int:
        """Record the class and hash it as ``type`` does."""
        _HASHED.append(cls)
        return type.__hash__(cls)


class _ConvertingStop(metaclass=_HashRecordingMeta):
    """A stop of 3 by its float, ordered by the same number."""

    def __float__(self) -> float:
        """Give the bound."""
        return 3.0

    def __le__(self, other: int) -> bool:
        """Order as 3."""
        return other >= 3

    def __ge__(self, other: int) -> bool:
        """Order as 3."""
        return other <= 3


@pytest.mark.asyncio
async def test_acount_checks_a_stop_without_its_metaclass() -> None:
    """Check a stop for nan without hashing its class (TIME-R9-7).

    No abstract class is asked whether the stop is a rational: its type
    is told by the slots and the methods its class defines, so the cache
    of ``ABCMeta`` never hashes the class of the stop.
    """
    stop: types.Any = _ConvertingStop()
    _HASHED.clear()

    values: types.List[int] = [i async for i in aio.acount(0, 1, stop=stop)]

    assert values == [0, 1, 2]
    assert _HASHED == []
