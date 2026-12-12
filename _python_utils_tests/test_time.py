"""Tests for the timeout generators in ``python_utils.time``."""

import array
import asyncio
import contextlib
import contextvars
import datetime
import decimal
import fractions
import gc
import importlib.util
import itertools
import os
import subprocess
import sys
import time
import types as types_module
import weakref

import pytest

import python_utils
from _python_utils_tests import (
    clock,
    frozen as frozen_classes,
    int_digits,
    loud,
    pretend,
    tasks,
)
from python_utils import _durations, _special, _tasks, types

#: Far longer than every timeout in this module, so a generator that sleeps
#: this long is always interrupted first.
STALL: float = 10.0

#: Local zones for the tests that must not depend on one: no offset, an
#: offset of 5:30 and a zone with daylight saving time.
LOCAL_ZONES: types.List[str] = ['UTC', 'Asia/Kolkata', 'Europe/Amsterdam']


@contextlib.contextmanager
def local_zone(name: str) -> types.Generator[None, None, None]:
    """Make ``name`` the local time zone of the process for a while."""
    # Windows has no `tzset`. The local zone stays what it is there.
    tzset: types.Callable[[], None] = getattr(time, 'tzset', lambda: None)
    previous: types.Optional[str] = os.environ.get('TZ')
    os.environ['TZ'] = name
    tzset()
    try:
        yield
    finally:
        if previous is None:
            del os.environ['TZ']
        else:
            os.environ['TZ'] = previous
        tzset()


@pytest.mark.parametrize(
    'timeout,interval,interval_multiplier,maximum_interval,iterable,result',
    [
        (0.2, 0.1, 0.4, 0.2, python_utils.acount, 2),
        (0.3, 0.1, 0.4, 0.2, python_utils.acount(), 3),
        (0.3, 0.06, 1.0, None, python_utils.acount, 5),
        (
            datetime.timedelta(seconds=0.1),
            datetime.timedelta(seconds=0.06),
            2.0,
            datetime.timedelta(seconds=0.1),
            python_utils.acount,
            2,
        ),
    ],
)
@pytest.mark.asyncio
async def test_aio_timeout_generator(
    fake_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    timeout: float,
    interval: float,
    interval_multiplier: float,
    maximum_interval: float,
    iterable: types.AsyncIterable[types.Any],
    result: int,
) -> None:
    """Stop the async generator near the configured timeout."""

    async def sleep(delay: float) -> None:
        """Let the fake clock pass the delay without waiting for it."""
        fake_clock.sleep(delay)

    monkeypatch.setattr(asyncio, 'sleep', sleep)

    i = None
    async for i in python_utils.aio_timeout_generator(
        timeout, interval, iterable, maximum_interval=maximum_interval
    ):
        pass

    assert i == result


@pytest.mark.parametrize(
    'timeout,interval,interval_multiplier,maximum_interval,iterable,result,'
    'sleeps',
    [
        (0.1, 0.06, 0.5, 0.1, 'abc', 'c', [0.06, 0.03, 0.015]),
        (0.1, 0.07, 0.5, 0.1, itertools.count, 2, [0.07, 0.035]),
        (0.1, 0.07, 0.5, 0.1, itertools.count(), 2, [0.07, 0.035]),
        (0.1, 0.06, 1.0, None, 'abc', 'c', [0.06, 0.06]),
        (
            datetime.timedelta(seconds=0.1),
            datetime.timedelta(seconds=0.06),
            2.0,
            datetime.timedelta(seconds=0.1),
            itertools.count,
            2,
            [0.06, 0.1],
        ),
    ],
)
def test_timeout_generator(
    fake_clock: clock.FakeClock,
    timeout: float,
    interval: float,
    interval_multiplier: float,
    maximum_interval: float,
    iterable: types.Union[
        str,
        types.Iterable[types.Any],
        types.Callable[..., types.Iterable[types.Any]],
    ],
    result: int,
    sleeps: types.List[float],
) -> None:
    """Stop the sync generator at the timeout and scale the interval."""
    i = None
    for i in python_utils.timeout_generator(
        timeout=timeout,
        interval=interval,
        interval_multiplier=interval_multiplier,
        iterable=iterable,
        maximum_interval=maximum_interval,
    ):
        assert i is not None

    assert i == result
    assert fake_clock.sleeps == pytest.approx(sleeps)


#: Never-ending in 4.2.2, because no clock value compares with nan.
NAN_TIMEOUTS: types.List[types.Any] = [float('nan'), -float('nan')]


class RecordingSource:
    """A source for both variants that records every item taken from it.

    Attributes:
        taken (list[int]): The items handed out, counting from zero.
    """

    def __init__(self) -> None:
        """Start without any item taken."""
        self.taken: types.List[int] = []

    def __iter__(self) -> 'RecordingSource':
        """Iterate over the source itself."""
        return self

    def __next__(self) -> int:
        """Hand out the next number and record it."""
        self.taken.append(len(self.taken))
        return self.taken[-1]

    def __aiter__(self) -> 'RecordingSource':
        """Iterate over the source itself, asynchronously."""
        return self

    async def __anext__(self) -> int:
        """Hand out the next number and record it, without waiting."""
        return next(self)


@pytest.mark.parametrize('timeout', NAN_TIMEOUTS)
def test_timeout_generator_rejects_nan_timeout(
    fake_clock: clock.FakeClock, timeout: float
) -> None:
    """Raise for a nan timeout before the first item."""
    source: RecordingSource = RecordingSource()
    generator: types.Iterator[int] = iter(
        python_utils.timeout_generator(timeout, 0.01, source)
    )

    with pytest.raises(ValueError, match='timeout must not be nan'):
        next(generator)

    assert source.taken == []
    assert fake_clock.sleeps == []


@pytest.mark.asyncio
async def test_aio_timeout_generator_steady_loop_ends_with_the_iterable() -> (
    None
):
    """End the steady loop of a multiplier of one when the iterable ends."""

    async def finite() -> types.AsyncIterator[int]:
        """Yield three items and end."""
        for item in range(3):
            yield item

    items: types.List[int] = [
        item
        async for item in python_utils.aio_timeout_generator(
            10, 0, finite(), interval_multiplier=1
        )
    ]

    assert items == [0, 1, 2]


@pytest.mark.asyncio
@pytest.mark.parametrize('timeout', NAN_TIMEOUTS)
async def test_aio_timeout_generator_rejects_nan_timeout(
    fake_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    timeout: float,
) -> None:
    """Raise for a nan timeout before the first item, async variant."""
    monkeypatch.setattr(asyncio, 'sleep', fake_clock.async_sleep)
    source: RecordingSource = RecordingSource()
    generator: types.AsyncGenerator[int, None] = (
        python_utils.aio_timeout_generator(timeout, 0.01, source)
    )

    with pytest.raises(ValueError, match='timeout must not be nan'):
        await generator.__anext__()

    assert source.taken == []
    assert fake_clock.sleeps == []


#: An int that no float can hold. `float(TOO_LONG)` raises `OverflowError`.
TOO_LONG: int = 10**400


async def letters(text: str = 'abc') -> types.AsyncGenerator[str, None]:
    """Yield the letters of ``text`` without waiting."""
    letter: str
    for letter in text:
        yield letter


def test_timeout_generator_huge_int_interval_is_capped(
    fake_clock: clock.FakeClock,
) -> None:
    """Let the maximum decide the sleep for an int interval beyond float."""
    items: types.List[str] = list(
        python_utils.timeout_generator(
            100, TOO_LONG, iterable='abc', maximum_interval=1
        )
    )

    assert items == ['a', 'b', 'c']
    assert fake_clock.sleeps == [1, 1, 1]


def test_timeout_generator_huge_int_timeout_is_no_deadline(
    fake_clock: clock.FakeClock,
) -> None:
    """Run without a deadline for an int timeout beyond float, as for inf."""
    items: types.List[str] = list(
        python_utils.timeout_generator(TOO_LONG, 0.01, iterable='abc')
    )

    assert items == ['a', 'b', 'c']
    assert fake_clock.sleeps == [0.01, 0.01, 0.01]


def test_timeout_generator_huge_int_maximum_is_no_maximum(
    fake_clock: clock.FakeClock,
) -> None:
    """Read an int maximum beyond float as infinity, which caps nothing."""
    items: types.List[str] = list(
        python_utils.timeout_generator(
            100,
            1,
            iterable='abc',
            interval_multiplier=2,
            maximum_interval=TOO_LONG,
        )
    )

    assert items == ['a', 'b', 'c']
    assert fake_clock.sleeps == [1, 2, 4]


@pytest.mark.asyncio
async def test_aio_timeout_generator_huge_int_interval_is_capped(
    fake_clock: clock.FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Let the maximum decide the async sleep for an int beyond float."""
    monkeypatch.setattr(asyncio, 'sleep', fake_clock.async_sleep)
    items: types.List[str] = [
        item
        async for item in python_utils.aio_timeout_generator(
            100, TOO_LONG, iterable=letters, maximum_interval=1
        )
    ]

    assert items == ['a', 'b', 'c']
    assert fake_clock.sleeps == [1, 1, 1]


@pytest.mark.asyncio
async def test_aio_timeout_generator_huge_int_timeout_is_no_deadline(
    fake_clock: clock.FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run the async variant without a deadline for an int beyond float."""
    monkeypatch.setattr(asyncio, 'sleep', fake_clock.async_sleep)
    items: types.List[str] = [
        item
        async for item in python_utils.aio_timeout_generator(
            TOO_LONG, 0.01, iterable=letters
        )
    ]

    assert items == ['a', 'b', 'c']
    assert fake_clock.sleeps == [0.01, 0.01, 0.01]


#: The longest sleep the timeout generators request in one piece.
MAX_SLEEP: float = float(2**31 - 1)

#: The longest single request to the sleep function, in seconds.
MAX_REQUEST: float = float(2**22)

#: What `time.sleep` takes on Windows before Python 3.11: it counts in
#: milliseconds and raises `OverflowError` above `ULONG_MAX` of them.
PLATFORM_LIMIT: float = 4294967.295

#: Both timeout generators, which have to behave the same.
VARIANTS: types.List[str] = ['sync', 'async']


async def count_forever() -> types.AsyncGenerator[int, None]:
    """Count from zero without sleeping, which ``acount`` does in between."""
    i: int
    for i in itertools.count():
        yield i


async def run_timeout_generator(
    variant: str,
    fake_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    timeout: types.delta_type,
    interval: types.delta_type,
    interval_multiplier: types.Any = 1.0,
    maximum_interval: types.Optional[types.delta_type] = None,
    limit: int = 20,
) -> types.List[int]:
    """Collect at most ``limit`` items of a timeout generator.

    Both variants count from zero on the fake clock. The limit ends a
    generator that would never stop, so a failure is an assertion and never
    a hang.
    """
    items: types.List[int] = []
    item: int
    if variant == 'sync':
        for item in itertools.islice(
            python_utils.timeout_generator(
                timeout,
                interval,
                itertools.count(),
                interval_multiplier=interval_multiplier,
                maximum_interval=maximum_interval,
            ),
            limit,
        ):
            items.append(item)
        return items

    monkeypatch.setattr(asyncio, 'sleep', fake_clock.async_sleep)
    generator: types.AsyncGenerator[int, None] = (
        python_utils.aio_timeout_generator(
            timeout,
            interval,
            count_forever,
            interval_multiplier=interval_multiplier,
            maximum_interval=maximum_interval,
        )
    )
    try:
        async for item in generator:
            items.append(item)
            if len(items) == limit:
                break
    finally:
        await generator.aclose()
    return items


async def request_first_item(
    variant: str,
    fake_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    source: RecordingSource,
    timeout: types.delta_type,
    interval: types.delta_type,
    interval_multiplier: types.Any = 1.0,
    maximum_interval: types.Optional[types.delta_type] = None,
) -> int:
    """Request the first item of a timeout generator, once.

    The arguments are checked on that request, so an error for them comes
    from this one call, before ``source`` hands out an item.
    """
    if variant == 'sync':
        return next(
            iter(
                python_utils.timeout_generator(
                    timeout,
                    interval,
                    source,
                    interval_multiplier=interval_multiplier,
                    maximum_interval=maximum_interval,
                )
            )
        )

    monkeypatch.setattr(asyncio, 'sleep', fake_clock.async_sleep)
    generator: types.AsyncGenerator[int, None] = (
        python_utils.aio_timeout_generator(
            timeout,
            interval,
            source,
            interval_multiplier=interval_multiplier,
            maximum_interval=maximum_interval,
        )
    )
    try:
        return await generator.__anext__()
    finally:
        await generator.aclose()


@pytest.fixture
def limited_clock(
    fake_clock: clock.FakeClock, monkeypatch: pytest.MonkeyPatch
) -> clock.FakeClock:
    """Make the fake clock refuse a sleep that the strictest platform does."""
    unlimited_sleep: types.Callable[[float], None] = fake_clock.sleep

    def sleep(seconds: float) -> None:
        """Sleep on the fake clock, or overflow as ``time.sleep`` does."""
        if seconds > PLATFORM_LIMIT:
            raise OverflowError('sleep length is too large')
        unlimited_sleep(seconds)

    # The asynchronous sleep of the clock goes through this one as well.
    monkeypatch.setattr(fake_clock, 'sleep', sleep)
    return fake_clock


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
@pytest.mark.parametrize(
    'arguments,message',
    [
        ({'interval': -1}, 'interval must not be negative'),
        (
            {'interval': datetime.timedelta(seconds=-1)},
            'interval must not be negative',
        ),
        ({'interval': -float('inf')}, 'interval must not be negative'),
        ({'interval': -TOO_LONG}, 'interval must not be negative'),
        ({'interval': float('nan')}, 'interval must not be nan'),
        ({'interval_multiplier': -1}, 'interval_multiplier must be finite'),
        ({'interval_multiplier': -0.5}, 'interval_multiplier must be finite'),
        (
            {'interval_multiplier': float('nan')},
            'interval_multiplier must be finite',
        ),
        (
            {'interval_multiplier': float('inf')},
            'interval_multiplier must be finite',
        ),
        (
            {'interval_multiplier': TOO_LONG},
            'interval_multiplier must be finite',
        ),
        (
            {'interval_multiplier': -TOO_LONG},
            'interval_multiplier must be finite',
        ),
        ({'maximum_interval': -1}, 'maximum_interval must not be negative'),
        (
            {'maximum_interval': -TOO_LONG},
            'maximum_interval must not be negative',
        ),
        (
            {'maximum_interval': float('nan')},
            'maximum_interval must not be nan',
        ),
    ],
    ids=[
        'interval=-1',
        'interval=timedelta(-1)',
        'interval=-inf',
        'interval=-too_long',
        'interval=nan',
        'multiplier=-1',
        'multiplier=-0.5',
        'multiplier=nan',
        'multiplier=inf',
        'multiplier=too_long',
        'multiplier=-too_long',
        'maximum=-1',
        'maximum=-too_long',
        'maximum=nan',
    ],
)
async def test_timeout_generators_reject_unusable_intervals(
    variant: str,
    fake_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    arguments: types.Dict[str, types.Any],
    message: str,
) -> None:
    """Raise ``ValueError`` on the first iteration, in both variants."""
    source: RecordingSource = RecordingSource()
    with pytest.raises(ValueError, match=message):
        await request_first_item(
            variant,
            fake_clock,
            monkeypatch,
            source,
            0.5,
            arguments.get('interval', 0.01),
            arguments.get('interval_multiplier', 1.0),
            arguments.get('maximum_interval'),
        )

    # The one request raised, before the source handed out an item.
    assert source.taken == []

    # Nothing was slept on, so the error came before the first item.
    assert fake_clock.sleeps == []


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
async def test_timeout_generators_reject_multiplier_of_wrong_type(
    variant: str, fake_clock: clock.FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Raise ``TypeError`` for a multiplier that is not a number."""
    source: RecordingSource = RecordingSource()
    with pytest.raises(TypeError, match='interval_multiplier must be a num'):
        await request_first_item(
            variant, fake_clock, monkeypatch, source, 0.5, 0.01, '2'
        )

    # The one request raised, before the source handed out an item.
    assert source.taken == []

    assert fake_clock.sleeps == []


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
@pytest.mark.parametrize(
    'interval',
    [float('inf'), TOO_LONG, 1e308, datetime.timedelta.max],
    ids=['inf', 'too_long', '1e308', 'timedelta_max'],
)
async def test_timeout_generators_oversized_sleep_ends_at_deadline(
    variant: str,
    fake_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    interval: types.delta_type,
) -> None:
    """Sleep until the timeout for an interval that cannot be slept."""
    items: types.List[int] = await run_timeout_generator(
        variant, fake_clock, monkeypatch, 0.5, interval
    )

    assert items == [0, 1]
    assert fake_clock.sleeps == [0.5]


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
async def test_timeout_generators_infinite_sleep_in_pieces(
    variant: str,
    limited_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Request the whole wait in pieces of the longest request, then end."""
    timeout: float = 2.5 * MAX_SLEEP
    items: types.List[int] = await run_timeout_generator(
        variant, limited_clock, monkeypatch, timeout, float('inf')
    )

    # The complete sequence of requests: no piece is longer than the
    # longest request, the last one is what was left, and nothing follows.
    pieces: int = int(timeout // MAX_REQUEST)
    assert limited_clock.sleeps == [MAX_REQUEST] * pieces + [
        timeout - pieces * MAX_REQUEST
    ]
    assert limited_clock.now == timeout
    assert items == [0, 1]


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
async def test_timeout_generators_backoff_reaches_oversized_sleep(
    variant: str, fake_clock: clock.FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End at a short deadline when the multiplier outgrows every sleep."""
    items: types.List[int] = await run_timeout_generator(
        variant, fake_clock, monkeypatch, 100, 0.01, 1e308
    )

    # One ordinary sleep, then one request for the time left to 100 seconds.
    assert fake_clock.sleeps == [0.01, 100 - 0.01]
    assert fake_clock.now >= 100
    assert items == [0, 1, 2]


class FirstSleepError(Exception):
    """Raised by a sleep function that only wants to see its first call."""


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
async def test_timeout_generators_astronomical_timeout_requests_maximum(
    variant: str, fake_clock: clock.FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Request exactly the longest piece for a wait of 1e100 seconds."""
    requests: types.List[float] = []

    def sleep(seconds: float) -> None:
        """Record the request and stop the generator there."""
        requests.append(seconds)
        raise FirstSleepError

    # The wait of 1e100 seconds takes more pieces than anyone can count, so
    # the probe stops at the first one.
    monkeypatch.setattr(fake_clock, 'sleep', sleep)

    with pytest.raises(FirstSleepError):
        await run_timeout_generator(
            variant, fake_clock, monkeypatch, 1e100, 1e100
        )

    assert requests == [MAX_REQUEST]


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
@pytest.mark.parametrize(
    'interval,interval_multiplier,slept',
    [
        # Unusable from the start.
        (float('inf'), 1.0, []),
        (TOO_LONG, 1.0, []),
        (MAX_SLEEP * 2, 1.0, []),
        # Reached by backoff after one ordinary sleep.
        (1.0, 1e308, [1.0]),
    ],
    ids=['inf', 'too_long', 'twice_the_longest', 'backoff'],
)
async def test_timeout_generators_oversized_sleep_without_deadline(
    variant: str,
    fake_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    interval: types.delta_type,
    interval_multiplier: float,
    slept: types.List[float],
) -> None:
    """Raise when a sleep cannot be slept and no timeout ends it."""
    with pytest.raises(ValueError, match=r'cannot sleep .* without a timeout'):
        await run_timeout_generator(
            variant,
            fake_clock,
            monkeypatch,
            float('inf'),
            interval,
            interval_multiplier,
        )

    assert fake_clock.sleeps == slept


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
@pytest.mark.parametrize(
    'interval,requests',
    [
        # One request, as it always was.
        (MAX_REQUEST, [MAX_REQUEST]),
        (MAX_REQUEST + 0.5, [MAX_REQUEST, 0.5]),
        # The call of the review: 5,000,000 seconds overflow on Windows.
        (5_000_000, [MAX_REQUEST, 5_000_000 - MAX_REQUEST]),
        (2.5 * MAX_REQUEST, [MAX_REQUEST, MAX_REQUEST, 0.5 * MAX_REQUEST]),
        # The longest sleep that is still slept in full.
        (MAX_SLEEP, [MAX_REQUEST] * 511 + [MAX_REQUEST - 1]),
    ],
    ids=['one_request', 'just_above', '5_000_000', 'two_pieces', 'longest'],
)
async def test_timeout_generators_long_sleep_is_slept_in_requests(
    variant: str,
    limited_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    interval: float,
    requests: types.List[float],
) -> None:
    """Sleep a long interval in full, past the deadline, in small requests."""
    items: types.List[int] = await run_timeout_generator(
        variant, limited_clock, monkeypatch, 100, interval
    )

    # No request is above what the platform takes, and together they are
    # the whole interval: the sleep is not shortened to the timeout.
    assert limited_clock.sleeps == requests
    assert limited_clock.now == interval
    assert items == [0, 1]


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
async def test_timeout_generators_infinite_interval_times_zero(
    variant: str, fake_clock: clock.FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Count an infinite interval times a multiplier of zero as zero."""
    items: types.List[int] = await run_timeout_generator(
        variant,
        fake_clock,
        monkeypatch,
        100,
        float('inf'),
        interval_multiplier=0,
        maximum_interval=1,
        limit=5,
    )

    assert items == [0, 1, 2, 3, 4]
    assert fake_clock.sleeps == [1, 0, 0, 0]


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
@pytest.mark.parametrize(
    'interval,interval_multiplier,maximum_interval,sleeps',
    [
        # An interval above the maximum with a multiplier below one: the
        # interval is multiplied before it is capped, as in 4.2.2.
        (1, 0.5, 0.25, [0.25, 0.25, 0.125, 0.0625]),
        (3, 0.5, 2, [2, 1.5, 0.75, 0.375]),
        (1, 2, None, [1, 2, 4, 8]),
        (1, 2, 5, [1, 2, 4, 5]),
        (1, True, None, [1, 1, 1, 1]),
        (1, fractions.Fraction(1, 2), None, [1, 0.5, 0.25, 0.125]),
        (0, 5, None, [0, 0, 0, 0]),
        (1, 0, None, [1, 0, 0, 0]),
        (1, 2, float('inf'), [1, 2, 4, 8]),
    ],
)
async def test_timeout_generators_keep_ordinary_sleeps(
    variant: str,
    fake_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    interval: types.delta_type,
    interval_multiplier: types.Any,
    maximum_interval: types.Optional[types.delta_type],
    sleeps: types.List[float],
) -> None:
    """Keep the 4.2.2 sequence of sleeps for usable arguments."""
    items: types.List[int] = await run_timeout_generator(
        variant,
        fake_clock,
        monkeypatch,
        100,
        interval,
        interval_multiplier,
        maximum_interval,
        limit=5,
    )

    assert items == [0, 1, 2, 3, 4]
    assert fake_clock.sleeps == sleeps


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
@pytest.mark.parametrize(
    'interval_multiplier',
    [
        fractions.Fraction(TOO_LONG),
        -fractions.Fraction(TOO_LONG),
        fractions.Fraction(TOO_LONG, 3),
        decimal.Decimal('1e400'),
        decimal.Decimal('-1e400'),
    ],
    ids=['fraction', 'negative_fraction', 'third', 'decimal', '-decimal'],
)
@pytest.mark.parametrize('timeout', [0.5, float('inf')])
@pytest.mark.parametrize('maximum_interval', [None, 1])
async def test_timeout_generators_reject_multiplier_beyond_float(
    variant: str,
    fake_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    interval_multiplier: types.Any,
    timeout: float,
    maximum_interval: types.Optional[float],
) -> None:
    """Read a finite multiplier that no float can hold as an infinite one."""
    # Such a multiplier passed the check as the finite number it is. The
    # first multiplication of the float interval then raised the
    # `OverflowError` of its conversion, after the first sleep.
    source: RecordingSource = RecordingSource()
    with pytest.raises(ValueError, match='interval_multiplier must be finite'):
        await request_first_item(
            variant,
            fake_clock,
            monkeypatch,
            source,
            timeout,
            0.01,
            interval_multiplier,
            maximum_interval,
        )

    # The one request raised, before the source handed out an item.
    assert source.taken == []

    # Nothing was slept on, so the error came before the first item.
    assert fake_clock.sleeps == []


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
@pytest.mark.parametrize(
    'interval_multiplier,maximum_interval,sleeps',
    [
        (fractions.Fraction(3, 2), None, [1, 1.5, 2.25, 3.375]),
        (fractions.Fraction(3, 2), 2, [1, 1.5, 2, 2]),
        (fractions.Fraction(1, 3), None, [1, 1 / 3, 1 / 3 / 3, 1 / 3 / 3 / 3]),
        (decimal.Decimal('0.5'), None, [1, 0.5, 0.25, 0.125]),
        (decimal.Decimal('1.5'), 2, [1, 1.5, 2, 2]),
    ],
    ids=['fraction', 'capped_fraction', 'third', 'decimal', 'capped_decimal'],
)
async def test_timeout_generators_multiply_by_exact_numbers_as_floats(
    variant: str,
    fake_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    interval_multiplier: types.Any,
    maximum_interval: types.Optional[float],
    sleeps: types.List[float],
) -> None:
    """Multiply by the float of a ``Fraction`` or ``Decimal`` that has one."""
    items: types.List[int] = await run_timeout_generator(
        variant,
        fake_clock,
        monkeypatch,
        100,
        1,
        interval_multiplier,
        maximum_interval,
        limit=5,
    )

    assert items == [0, 1, 2, 3, 4]
    assert fake_clock.sleeps == sleeps
    assert all(type(sleep) is float for sleep in fake_clock.sleeps)


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
@pytest.mark.parametrize(
    'interval_multiplier',
    [
        '2',
        b'2',
        bytearray(b'2'),
        memoryview(b'2'),
        array.array('b', b'2'),
        None,
        1j,
        [2],
    ],
    ids=[
        'str',
        'bytes',
        'bytearray',
        'memoryview',
        'array',
        'None',
        '1j',
        'list',
    ],
)
async def test_timeout_generators_reject_multiplier_that_is_no_real_number(
    variant: str,
    fake_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    interval_multiplier: types.Any,
) -> None:
    """Refuse text and buffers, which ``float()`` would read as 2."""
    source: RecordingSource = RecordingSource()
    with pytest.raises(TypeError, match='interval_multiplier must be a num'):
        await request_first_item(
            variant,
            fake_clock,
            monkeypatch,
            source,
            0.5,
            0.01,
            interval_multiplier,
        )

    # The one request raised, before the source handed out an item.
    assert source.taken == []

    assert fake_clock.sleeps == []


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
@pytest.mark.parametrize(
    'interval_multiplier', ['NaN', '-NaN', 'sNaN', '-sNaN']
)
async def test_timeout_generators_reject_decimal_nan_multiplier(
    variant: str,
    fake_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    interval_multiplier: str,
) -> None:
    """Raise ``ValueError`` for a ``Decimal`` nan, quiet or signalling."""
    # A quiet nan cannot be compared in the default context and a
    # signalling one has no float either.
    assert decimal.getcontext().traps[decimal.InvalidOperation]

    source: RecordingSource = RecordingSource()
    with pytest.raises(ValueError, match='interval_multiplier must be finite'):
        await request_first_item(
            variant,
            fake_clock,
            monkeypatch,
            source,
            0.5,
            0.01,
            decimal.Decimal(interval_multiplier),
        )

    # The one request raised, before the source handed out an item.
    assert source.taken == []

    assert fake_clock.sleeps == []


#: An int with more digits than the interpreter converts to text by default.
UNPRINTABLE: int = 10**5000


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
@pytest.mark.parametrize(
    'arguments,message',
    [
        ({'interval': -UNPRINTABLE}, 'interval must not be negative'),
        (
            {'interval_multiplier': UNPRINTABLE},
            'interval_multiplier must be finite',
        ),
        (
            {'interval_multiplier': -UNPRINTABLE},
            'interval_multiplier must be finite',
        ),
        (
            {'maximum_interval': -UNPRINTABLE},
            'maximum_interval must not be negative',
        ),
    ],
    ids=['interval', 'multiplier', 'negative_multiplier', 'maximum'],
)
async def test_timeout_generators_name_argument_beyond_the_digit_limit(
    variant: str,
    fake_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    arguments: types.Dict[str, types.Any],
    message: str,
) -> None:
    """Raise the ``ValueError`` of the argument, not one of its conversion."""
    with int_digits.int_digit_limit(int_digits.DEFAULT_LIMIT):
        source: RecordingSource = RecordingSource()
        with pytest.raises(ValueError, match=message):
            await request_first_item(
                variant,
                fake_clock,
                monkeypatch,
                source,
                0.5,
                arguments.get('interval', 0.01),
                arguments.get('interval_multiplier', 1.0),
                arguments.get('maximum_interval'),
            )

        # The one request raised, before the source handed out an item.
        assert source.taken == []

        assert fake_clock.sleeps == []


async def three_items() -> types.AsyncGenerator[int, None]:
    """Yield 0, 1 and 2 without waiting."""
    i: int
    for i in range(3):
        yield i


async def never_wait_for(*args: types.Any, **kwargs: types.Any) -> None:
    """Stand in for ``asyncio.wait_for`` where no timer may be started."""
    raise AssertionError(f'unexpected timer: {args!r} {kwargs!r}')


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'timeout,total_timeout',
    [
        (TOO_LONG, None),
        (None, TOO_LONG),
        (TOO_LONG, TOO_LONG),
        (float('inf'), float('inf')),
    ],
    ids=['item', 'total', 'both', 'both_inf'],
)
async def test_aio_generator_timeout_detector_infinite_timeout_ends(
    monkeypatch: pytest.MonkeyPatch,
    timeout: types.Optional[types.delta_type],
    total_timeout: types.Optional[types.delta_type],
) -> None:
    """Finish with the source for a timeout that never fires, timer-free."""
    monkeypatch.setattr(asyncio, 'wait_for', never_wait_for)

    items: types.List[int] = [
        i
        async for i in python_utils.aio_generator_timeout_detector(
            three_items(), timeout=timeout, total_timeout=total_timeout
        )
    ]

    assert items == [0, 1, 2]


#: Set by the source of the test below, read by its consumer.
_seen_by: contextvars.ContextVar[str] = contextvars.ContextVar('seen_by')


async def context_after_read(
    timeout: types.Optional[types.delta_type],
    total_timeout: types.Optional[types.delta_type],
) -> str:
    """Return what the consumer finds in the variable its source has set."""

    async def source() -> types.AsyncGenerator[int, None]:
        """Leave a mark in the context it runs in, then yield."""
        _seen_by.set('source')
        yield 0

    async def consumer() -> str:
        """Read one item through the detector and look at the variable."""
        _seen_by.set('consumer')
        detector: types.AsyncGenerator[int, None] = (
            python_utils.aio_generator_timeout_detector(
                source(), timeout=timeout, total_timeout=total_timeout
            )
        )
        outcome: types.Any = await detector.__anext__()
        assert outcome == 0
        seen: str = _seen_by.get()
        await detector.aclose()
        return seen

    # A task of its own, so the mark never reaches another test.
    return await asyncio.ensure_future(consumer())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'timeout,total_timeout',
    [
        (float('inf'), None),
        (TOO_LONG, None),
        (None, float('inf')),
        (None, TOO_LONG),
        (float('inf'), float('inf')),
    ],
    ids=['item', 'huge_item', 'total', 'huge_total', 'both'],
)
async def test_aio_generator_timeout_detector_infinite_timeout_shares_context(
    timeout: types.Optional[types.delta_type],
    total_timeout: types.Optional[types.delta_type],
) -> None:
    """Await the source in the consumer task, as without a timeout."""
    # Without a timeout the source runs in the task of the consumer, so the
    # consumer sees the variable that the source has set. A timeout that
    # never fires takes the same path. `asyncio.wait_for` ran the source in
    # a child task with a context of its own on Python 3.10 and 3.11.
    unlimited: str
    for unlimited in [
        await context_after_read(None, None),
        await context_after_read(0, 0),
    ]:
        assert unlimited == 'source'

    outcome: types.Any = await context_after_read(timeout, total_timeout)
    assert outcome == 'source'


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_infinite_timeout_cancels() -> (
    None
):
    """Cancel a consumer that waits on a source without any timeout."""
    started: asyncio.Event = asyncio.Event()

    async def blocked() -> types.AsyncGenerator[int, None]:
        """Yield one item and then wait for an event that never comes."""
        yield 0
        started.set()
        await asyncio.Event().wait()

    detector: types.AsyncGenerator[int, None] = (
        python_utils.aio_generator_timeout_detector(
            blocked(), timeout=TOO_LONG, total_timeout=TOO_LONG
        )
    )
    outcome: types.Any = await detector.__anext__()
    assert outcome == 0
    consumer: asyncio.Task[int] = asyncio.ensure_future(detector.__anext__())
    try:
        await tasks.wait_until_started(started, consumer)
        consumer.cancel()

        with pytest.raises(asyncio.CancelledError):
            await consumer
    finally:
        await tasks.finish(consumer)


@pytest.mark.asyncio
@pytest.mark.parametrize('timeout', [None, TOO_LONG], ids=['none', 'infinite'])
async def test_aio_generator_timeout_detector_total_timeout_between_items(
    fake_clock: clock.FakeClock, timeout: types.Optional[types.delta_type]
) -> None:
    """Leave a read that never returns to a finite per-item ``timeout``."""
    started: asyncio.Event = asyncio.Event()

    async def silent() -> types.AsyncGenerator[int, None]:
        """Wait for an event that never comes, before the first item."""
        started.set()
        await asyncio.Event().wait()
        yield 0

    detector: types.AsyncGenerator[int, None] = (
        python_utils.aio_generator_timeout_detector(
            silent(), timeout=timeout, total_timeout=1
        )
    )
    consumer: asyncio.Task[int] = asyncio.ensure_future(detector.__anext__())
    try:
        await tasks.wait_until_started(started, consumer)
        # The total timeout has passed while the first read is still
        # waiting. It is checked before the next read, which never comes.
        fake_clock.sleep(5)
        for _ in range(10):
            await asyncio.sleep(0)

        assert not consumer.done()
        consumer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await consumer
    finally:
        await tasks.finish(consumer)

    # A finite `timeout` is what ends such a read.
    with pytest.raises(asyncio.TimeoutError):
        await python_utils.aio_generator_timeout_detector(
            silent(), timeout=0.01, total_timeout=1
        ).__anext__()


@pytest.mark.asyncio
async def test_wait_until_started_raises_early_failure_of_consumer() -> None:
    """Raise the error of a consumer that fails before its source starts."""

    async def failing() -> int:
        """Fail at once, as 4.2.2 did with a timeout beyond the float range."""
        raise OverflowError('early')

    consumer: asyncio.Task[int] = asyncio.ensure_future(failing())
    try:
        with pytest.raises(OverflowError, match='early'):
            await tasks.wait_until_started(asyncio.Event(), consumer)
    finally:
        await tasks.finish(consumer)


@pytest.mark.asyncio
async def test_wait_until_started_fails_without_start_in_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fail the test when neither the source starts nor the consumer ends."""
    monkeypatch.setattr(tasks, 'START_BOUND', 0.01)
    consumer: asyncio.Task[bool] = asyncio.ensure_future(
        asyncio.Event().wait()
    )
    try:
        with pytest.raises(pytest.fail.Exception, match='did not begin'):
            await tasks.wait_until_started(asyncio.Event(), consumer)
        assert not consumer.done()
    finally:
        await tasks.finish(consumer)

    assert consumer.cancelled()


@pytest.mark.asyncio
async def test_wait_until_started_fails_when_consumer_returns() -> None:
    """Fail the test when the consumer returns before its source starts."""

    async def returning() -> int:
        """Return at once."""
        return 0

    consumer: asyncio.Task[int] = asyncio.ensure_future(returning())
    with pytest.raises(pytest.fail.Exception, match='returned 0'):
        await tasks.wait_until_started(asyncio.Event(), consumer)


#: Every way to say that there is no timeout.
NO_TIMEOUTS: types.List[types.Any] = [
    None,
    0,
    0.0,
    -0.0,
    False,
    datetime.timedelta(0),
]


@pytest.mark.asyncio
@pytest.mark.parametrize('parameter', ['timeout', 'total_timeout'])
@pytest.mark.parametrize('value', NO_TIMEOUTS, ids=repr)
async def test_aio_generator_timeout_detector_zero_is_no_timeout(
    fake_clock: clock.FakeClock,
    parameter: str,
    value: types.Optional[types.delta_type],
) -> None:
    """Read zero as "no timeout" for the total timeout as well."""
    exceptions: types.List[BaseException] = []

    def on_timeout(
        generator: types.AsyncGenerator[int, None],
        timeout: types.Optional[types.delta_type],
        total_timeout: types.Optional[types.delta_type],
        exception: BaseException,
    ) -> None:
        """Record a timeout, which is not supposed to happen."""
        exceptions.append(exception)

    # A real clock is never at zero. On a clock at zero the deadline of a
    # zero timeout is zero as well, which 4.2.2 happened to read as none.
    fake_clock.now = 5.0
    timeout: types.Optional[types.delta_type] = None
    total_timeout: types.Optional[types.delta_type] = None
    if parameter == 'timeout':
        timeout = value
    else:
        total_timeout = value

    items: types.List[int] = [
        i
        async for i in python_utils.aio_generator_timeout_detector(
            ticking_generator(fake_clock),
            timeout=timeout,
            total_timeout=total_timeout,
            on_timeout=on_timeout,
        )
    ]

    assert items == list(range(10))
    assert exceptions == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'timeout,total_timeout,message',
    [
        (float('nan'), None, 'timeout must not be nan'),
        (None, float('nan'), 'total_timeout must not be nan'),
        (float('nan'), 5, 'timeout must not be nan'),
        (5, float('nan'), 'total_timeout must not be nan'),
    ],
)
async def test_aio_generator_timeout_detector_rejects_nan(
    timeout: types.Optional[types.delta_type],
    total_timeout: types.Optional[types.delta_type],
    message: str,
) -> None:
    """Raise for a nan timeout when the first element is requested."""
    taken: types.List[int] = []

    async def recording_items() -> types.AsyncGenerator[int, None]:
        """Yield 0, 1 and 2 and record each one as it is handed out."""
        i: int
        for i in range(3):
            taken.append(i)
            yield i

    detector: types.AsyncGenerator[int, None] = (
        python_utils.aio_generator_timeout_detector(
            recording_items(), timeout=timeout, total_timeout=total_timeout
        )
    )

    with pytest.raises(ValueError, match=f'^{message}$'):
        await detector.__anext__()

    assert taken == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'timeout,total_timeout',
    [(-1, None), (None, -1), (None, datetime.timedelta(seconds=-1))],
)
async def test_aio_generator_timeout_detector_negative_fires_at_once(
    timeout: types.Optional[types.delta_type],
    total_timeout: types.Optional[types.delta_type],
) -> None:
    """Keep firing at once for a timeout below zero."""
    detector: types.AsyncGenerator[int, None] = (
        python_utils.aio_generator_timeout_detector(
            stalling_generator(), timeout=timeout, total_timeout=total_timeout
        )
    )

    with pytest.raises(asyncio.TimeoutError):
        await detector.__anext__()


def test_timeout_generator_real_clock() -> None:
    """Keep yielding on the real clock until the timeout has passed."""
    timeout: float = 0.05
    interval: float = 0.01
    start: float = time.perf_counter()
    items: types.List[int] = list(
        python_utils.timeout_generator(timeout, interval, itertools.count())
    )
    elapsed: float = time.perf_counter() - start

    # A sleep can take longer than requested but never shorter, so these
    # hold on any machine. The exact number of items does not.
    assert items == list(range(len(items)))
    assert len(items) <= timeout / interval + 2
    assert elapsed >= timeout


async def stalling_generator() -> types.AsyncGenerator[int, None]:
    """Yield 0-4 without waiting, then stall before the next item."""
    for i in range(10):
        if i == 5:
            await asyncio.sleep(STALL)
        yield i


def ticking_generator(
    fake_clock: clock.FakeClock,
) -> types.AsyncGenerator[int, None]:
    """Yield 0-9 and let 0.1 seconds pass on the fake clock for each item."""

    async def generator() -> types.AsyncGenerator[int, None]:
        """Advance the fake clock before every item."""
        for i in range(10):
            fake_clock.sleep(0.1)
            yield i

    return generator()


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector(
    fake_clock: clock.FakeClock,
) -> None:
    """Raise or exit on per-item and total timeouts."""
    # Make pyright happy
    i = None

    detector = python_utils.aio_generator_timeout_detector
    # Test regular timeout with reraise
    with pytest.raises(asyncio.TimeoutError):
        async for i in detector(stalling_generator(), 0.05):
            pass

    # Test regular timeout with clean exit
    async for i in detector(stalling_generator(), 0.05, on_timeout=None):
        pass

    assert i == 4

    # Test total timeout with reraise
    with pytest.raises(asyncio.TimeoutError):
        async for i in detector(
            ticking_generator(fake_clock), total_timeout=0.45
        ):
            pass

    # Test total timeout with clean exit
    async for i in detector(
        ticking_generator(fake_clock), total_timeout=0.45, on_timeout=None
    ):
        pass

    assert i == 4

    # Test stop iteration
    async for i in detector(ticking_generator(fake_clock), on_timeout=None):
        pass

    assert i == 9


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_decorator_reraise() -> None:
    """Reraise ``TimeoutError`` on a per-item timeout."""
    # Test regular timeout with reraise
    generator_timeout = python_utils.aio_generator_timeout_detector_decorator(
        timeout=0.05
    )(stalling_generator)

    with pytest.raises(asyncio.TimeoutError):
        async for _ in generator_timeout():
            pass


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_decorator_clean_exit() -> None:
    """Exit cleanly when ``on_timeout`` is ``None``."""
    # Make pyright happy
    i = None

    # Test regular timeout with clean exit
    generator_clean = python_utils.aio_generator_timeout_detector_decorator(
        timeout=0.05, on_timeout=None
    )(stalling_generator)

    async for i in generator_clean():
        pass

    assert i == 4


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_decorator_reraise_total(
    fake_clock: clock.FakeClock,
) -> None:
    """Reraise ``TimeoutError`` on a total timeout."""

    # Test total timeout with reraise
    @python_utils.aio_generator_timeout_detector_decorator(total_timeout=0.45)
    async def generator_reraise() -> types.AsyncGenerator[int, None]:
        """Let the fake clock pass the total timeout while yielding."""
        async for i in ticking_generator(fake_clock):
            yield i

    with pytest.raises(asyncio.TimeoutError):
        async for _ in generator_reraise():
            pass


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_decorator_clean_total(
    fake_clock: clock.FakeClock,
) -> None:
    """Exit cleanly on total timeout when ``on_timeout`` is ``None``."""
    # Make pyright happy
    i = None

    # Test total timeout with clean exit
    @python_utils.aio_generator_timeout_detector_decorator(
        total_timeout=0.45, on_timeout=None
    )
    async def generator_clean_total() -> types.AsyncGenerator[int, None]:
        """Let the fake clock pass the total timeout while yielding."""
        async for i in ticking_generator(fake_clock):
            yield i

    async for i in generator_clean_total():
        pass

    assert i == 4


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_sync_callback(
    fake_clock: clock.FakeClock,
) -> None:
    """Accept an ``on_timeout`` callback that is a plain function."""
    exceptions: types.List[BaseException] = []

    def on_timeout(
        generator: types.AsyncGenerator[int, None],
        timeout: types.Optional[types.delta_type],
        total_timeout: types.Optional[types.delta_type],
        exception: BaseException,
    ) -> None:
        """Record the timeout and return nothing to await."""
        exceptions.append(exception)

    items: types.List[int] = [
        i
        async for i in python_utils.aio_generator_timeout_detector(
            ticking_generator(fake_clock),
            total_timeout=0.45,
            on_timeout=on_timeout,
        )
    ]

    assert items == [0, 1, 2, 3, 4]
    assert len(exceptions) == 1
    assert isinstance(exceptions[0], asyncio.TimeoutError)


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_async_callback(
    fake_clock: clock.FakeClock,
) -> None:
    """Await an ``on_timeout`` callback that is a coroutine function."""
    calls: types.List[types.Mapping[str, types.Any]] = []

    async def on_timeout(
        generator: types.AsyncGenerator[int, None],
        timeout: types.Optional[types.delta_type],
        total_timeout: types.Optional[types.delta_type],
        exception: BaseException,
        **kwargs: types.Mapping[str, types.Any],
    ) -> None:
        """Record the extra keyword arguments after a real await."""
        await asyncio.sleep(0)
        calls.append(kwargs)

    items: types.List[int] = [
        i
        async for i in python_utils.aio_generator_timeout_detector(
            ticking_generator(fake_clock),
            total_timeout=0.45,
            on_timeout=on_timeout,
            context={'attempt': 1},
        )
    ]

    assert items == [0, 1, 2, 3, 4]
    assert calls == [{'context': {'attempt': 1}}]


async def collect_before_stall(
    generator: types.AsyncGenerator[int, None],
) -> types.List[int]:
    """Collect the items of a detector that has to stop at the stall."""
    items: types.List[int] = []

    async def collect() -> None:
        """Gather every item the detector lets through."""
        item: int
        async for item in generator:
            items.append(item)

    try:
        # Without the guard a detector that waits out the stall would keep
        # the test busy for `STALL` seconds before it fails.
        await asyncio.wait_for(collect(), STALL / 10)
    finally:
        await generator.aclose()

    return items


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_item_before_total() -> None:
    """Let the item timeout win when it ends before the total timeout."""
    detector: types.AsyncGenerator[int, None] = (
        python_utils.aio_generator_timeout_detector(
            stalling_generator(), timeout=STALL / 500, total_timeout=STALL
        )
    )

    with pytest.raises(asyncio.TimeoutError) as exc_info:
        await collect_before_stall(detector)

    assert 'Total timeout reached' not in str(exc_info.value)


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_total_timeout_finishes() -> None:
    """Finish as normal when the generator ends within the total timeout."""

    async def generator() -> types.AsyncGenerator[int, None]:
        """Yield three items without waiting."""
        i: int
        for i in range(3):
            yield i

    items: types.List[int] = [
        i
        async for i in python_utils.aio_generator_timeout_detector(
            generator(), total_timeout=STALL
        )
    ]

    assert items == [0, 1, 2]


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_generator_timeout() -> None:
    """Hand a timeout raised by the generator itself over unchanged."""
    exceptions: types.List[BaseException] = []

    async def generator() -> types.AsyncGenerator[int, None]:
        """Yield one item and then fail with a timeout of its own."""
        yield 0
        raise asyncio.TimeoutError('raised by the generator')

    def on_timeout(
        generator: types.AsyncGenerator[int, None],
        timeout: types.Optional[types.delta_type],
        total_timeout: types.Optional[types.delta_type],
        exception: BaseException,
    ) -> None:
        """Record the exception the detector reports."""
        exceptions.append(exception)

    items: types.List[int] = [
        i
        async for i in python_utils.aio_generator_timeout_detector(
            generator(), total_timeout=STALL, on_timeout=on_timeout
        )
    ]

    assert items == [0]
    assert [str(exception) for exception in exceptions] == [
        'raised by the generator'
    ]


@pytest.mark.parametrize(
    'timestamp,precision,expected',
    [
        (1, datetime.timedelta(milliseconds=100), '0:00:01'),
        (60, datetime.timedelta(milliseconds=100), '0:01:00'),
        (0.3, datetime.timedelta(milliseconds=100), '0:00:00.300000'),
        (1.234, datetime.timedelta(milliseconds=1), '0:00:01.234000'),
        (1.239, datetime.timedelta(milliseconds=10), '0:00:01.230000'),
        (
            datetime.timedelta(seconds=2),
            datetime.timedelta(milliseconds=100),
            '0:00:02',
        ),
        (
            datetime.datetime(2000, 1, 2, 3, 4, 5),
            datetime.timedelta(milliseconds=100),
            '2000-01-02 03:04:05',
        ),
        (
            datetime.datetime(2000, 1, 2, 3, 4, 5, 678901),
            datetime.timedelta(milliseconds=10),
            '2000-01-02 03:04:05.670000',
        ),
    ],
)
def test_format_time_sub_second_precision(
    timestamp: types.timestamp_type,
    precision: datetime.timedelta,
    expected: str,
) -> None:
    """Keep a value that is on the precision grid where it is."""
    assert python_utils.format_time(timestamp, precision) == expected


@pytest.mark.parametrize(
    'timestamp',
    [float('nan'), 'nan', float('inf'), float('-inf'), 1e20, 10**30],
)
def test_format_time_placeholder_for_impossible_numbers(
    timestamp: types.timestamp_type,
) -> None:
    """Print the placeholder for a number that is not a duration."""
    assert python_utils.format_time(timestamp) == '--:--:--'


def test_format_time_extreme_timedeltas() -> None:
    """Format the largest and the smallest timedelta without overflow."""
    largest: str = python_utils.format_time(datetime.timedelta.max)
    smallest: str = python_utils.format_time(datetime.timedelta.min)

    assert largest == '999999999 days, 23:59:59'
    assert smallest == '-999999999 days, 0:00:00'


@pytest.mark.parametrize(
    'value,precision,expected',
    [
        (
            datetime.datetime(1960, 1, 2, 3, 4, 5, 678901),
            datetime.timedelta(seconds=1),
            '1960-01-02 03:04:05',
        ),
        (
            datetime.datetime(1900, 1, 2, 3, 4, 5, 678901),
            datetime.timedelta(milliseconds=10),
            '1900-01-02 03:04:05.670000',
        ),
        (
            datetime.datetime.min,
            datetime.timedelta(seconds=1),
            '0001-01-01 00:00:00',
        ),
        (
            datetime.datetime.max,
            datetime.timedelta(seconds=1),
            '9999-12-31 23:59:59',
        ),
    ],
)
def test_format_time_outside_platform_timestamp_range(
    value: datetime.datetime,
    precision: datetime.timedelta,
    expected: str,
) -> None:
    """Format valid naive dates outside the platform's timestamp range."""
    assert python_utils.format_time(value, precision) == expected


@pytest.mark.parametrize('zone', LOCAL_ZONES)
@pytest.mark.parametrize(
    'value,precision,expected',
    [
        (
            datetime.datetime(2024, 6, 15, 13, 45, 30),
            datetime.timedelta(hours=1),
            '2024-06-15 13:00:00',
        ),
        (
            datetime.datetime(2024, 6, 15, 13, 45, 30),
            datetime.timedelta(minutes=30),
            '2024-06-15 13:30:00',
        ),
        (
            datetime.datetime(2024, 6, 15, 13, 45, 30),
            datetime.timedelta(days=1),
            '2024-06-15 00:00:00',
        ),
        # This wall time does not exist in Amsterdam, the clock went from
        # 02:00 to 03:00 that night. A naive datetime has no zone to skip in.
        (
            datetime.datetime(2024, 3, 31, 2, 30),
            datetime.timedelta(seconds=1),
            '2024-03-31 02:30:00',
        ),
        # The offset of Kolkata in 1900 was 5:53:20, seconds included.
        (
            datetime.datetime(1900, 1, 2, 3, 4, 5),
            datetime.timedelta(minutes=1),
            '1900-01-02 03:04:00',
        ),
    ],
)
def test_format_time_truncates_naive_on_wall_clock(
    zone: str,
    value: datetime.datetime,
    precision: datetime.timedelta,
    expected: str,
) -> None:
    """Truncate a naive datetime on its own clock in every local zone."""
    with local_zone(zone):
        assert python_utils.format_time(value, precision) == expected


@pytest.mark.parametrize('zone', LOCAL_ZONES)
def test_format_time_naive_truncation_stops_at_minimum(zone: str) -> None:
    """Return the first datetime when the truncated one would precede it."""
    value: datetime.datetime = datetime.datetime(1, 1, 1, 0, 0, 30)
    week: datetime.timedelta = datetime.timedelta(days=7)

    with local_zone(zone):
        assert python_utils.format_time(value, week) == '0001-01-01 00:00:00'


@pytest.mark.parametrize('zone', LOCAL_ZONES)
@pytest.mark.parametrize(
    'value,precision,expected',
    [
        (
            datetime.datetime(3000, 12, 31, 23, 59, 59, 999999),
            datetime.timedelta(seconds=1),
            '3000-12-31 23:59:59',
        ),
        (
            datetime.datetime(1000, 6, 15, 12, 30, 30, 999999),
            datetime.timedelta(seconds=1),
            '1000-06-15 12:30:30',
        ),
        (
            datetime.datetime(9999, 6, 15, 12, 30, 30, 999999),
            datetime.timedelta(seconds=1),
            '9999-06-15 12:30:30',
        ),
        (
            datetime.datetime(2300, 1, 1, 0, 0, 0, 999999),
            datetime.timedelta(microseconds=1),
            '2300-01-01 00:00:00.999999',
        ),
        (
            datetime.datetime(1600, 12, 31, 23, 59, 59, 999999),
            datetime.timedelta(microseconds=1),
            '1600-12-31 23:59:59.999999',
        ),
    ],
)
def test_format_time_never_rounds_naive_up(
    zone: str,
    value: datetime.datetime,
    precision: datetime.timedelta,
    expected: str,
) -> None:
    """Keep the last microsecond of a second far away from 1970 in it."""
    # In float seconds since 1970 these dates are more than a microsecond
    # apart, so a float timestamp lands on the next second or the previous
    # microsecond.
    with local_zone(zone):
        assert python_utils.format_time(value, precision) == expected


class _NoTimestamp(datetime.datetime):
    """A datetime that the platform cannot convert, in either direction."""

    def timestamp(self) -> float:
        """Fail the way an out-of-range platform conversion does."""
        raise ValueError('year 0 is out of range')

    @classmethod
    def fromtimestamp(
        cls, timestamp: float, tz: datetime.tzinfo | None = None
    ) -> '_NoTimestamp':
        """Reject every timestamp."""
        raise OSError('timestamp out of range')


class _SubtractionError(ArithmeticError):
    """The error of a subtraction of a test subclass, passed on unchanged."""


class _NoArithmetic(datetime.datetime):
    """A datetime that refuses to be subtracted from."""

    def __sub__(self, other: types.Any) -> types.Any:
        """Fail with an error of its own."""
        raise _SubtractionError('no arithmetic')


def test_format_time_clamps_any_precision_to_minimum() -> None:
    """Return the first datetime for the largest precision there is."""
    precision: datetime.timedelta = datetime.timedelta(days=999_999_999)
    result: str = python_utils.format_time(_NoTimestamp(1, 1, 1), precision)

    assert result == '0001-01-01 00:00:00'


def test_format_time_subclass_errors_propagate() -> None:
    """Hand over what the operators of a datetime subclass raise."""
    with pytest.raises(_SubtractionError, match='no arithmetic'):
        python_utils.format_time(_NoArithmetic(2000, 1, 2, 3, 4, 5))


@pytest.mark.parametrize('zone', LOCAL_ZONES)
@pytest.mark.parametrize(
    'value,precision,expected',
    [
        (
            datetime.datetime(
                2000, 1, 2, 3, 4, 5, 123456, tzinfo=datetime.timezone.utc
            ),
            datetime.timedelta(seconds=1),
            '2000-01-02 03:04:05+00:00',
        ),
        (
            datetime.datetime(
                2024,
                6,
                15,
                13,
                45,
                30,
                tzinfo=datetime.timezone(datetime.timedelta(hours=5.5)),
            ),
            datetime.timedelta(hours=1),
            '2024-06-15 13:00:00+05:30',
        ),
        # The first datetime has no earlier instant to convert through.
        (
            datetime.datetime.min.replace(tzinfo=datetime.timezone.utc),
            datetime.timedelta(seconds=1),
            '0001-01-01 00:00:00+00:00',
        ),
        (
            datetime.datetime(
                1,
                1,
                2,
                tzinfo=datetime.timezone(datetime.timedelta(hours=14)),
            ),
            datetime.timedelta(seconds=1),
            '0001-01-02 00:00:00+14:00',
        ),
        (
            datetime.datetime.max.replace(tzinfo=datetime.timezone.utc),
            datetime.timedelta(seconds=1),
            '9999-12-31 23:59:59+00:00',
        ),
        # A truncated value before the first datetime is the first one.
        (
            datetime.datetime(1, 1, 1, 0, 0, 30, tzinfo=datetime.timezone.utc),
            datetime.timedelta(days=7),
            '0001-01-01 00:00:00+00:00',
        ),
    ],
)
def test_format_time_aware_keeps_wall_clock_and_offset(
    zone: str,
    value: datetime.datetime,
    precision: datetime.timedelta,
    expected: str,
) -> None:
    """Truncate an aware datetime on its own clock and print its offset."""
    with local_zone(zone):
        assert python_utils.format_time(value, precision) == expected


class _AmsterdamAutumn2024(datetime.tzinfo):
    """Europe/Amsterdam around the end of summer time on 2024-10-27.

    The clocks went from 03:00 back to 02:00 that night: two hours ahead
    of UTC before, one hour after, and the hour from 02:00 happened twice.
    The tests get the zone from here, because the IANA database that
    ``zoneinfo`` reads is not installed everywhere.
    """

    #: The wall clock time at which the repeated hour starts and ends.
    repeat_start: datetime.datetime = datetime.datetime(2024, 10, 27, 2)
    repeat_end: datetime.datetime = datetime.datetime(2024, 10, 27, 3)

    def utcoffset(
        self, dt: types.Optional[datetime.datetime]
    ) -> datetime.timedelta:
        """Return the offset at the wall clock time and fold of ``dt``."""
        assert dt is not None
        wall_clock: datetime.datetime = dt.replace(tzinfo=None)
        summer: bool = wall_clock < self.repeat_start or (
            wall_clock < self.repeat_end and dt.fold == 0
        )
        return datetime.timedelta(hours=2 if summer else 1)

    def dst(self, dt: types.Optional[datetime.datetime]) -> datetime.timedelta:
        """Return the hour that summer time adds, or nothing."""
        return self.utcoffset(dt) - datetime.timedelta(hours=1)

    def tzname(self, dt: types.Optional[datetime.datetime]) -> str:
        """Name the zone as the database does."""
        return 'CEST' if self.dst(dt) else 'CET'


def test_amsterdam_autumn_2024_follows_the_transition() -> None:
    """Check the stand-in zone against the offsets of that night."""
    zone: _AmsterdamAutumn2024 = _AmsterdamAutumn2024()
    night: datetime.datetime = datetime.datetime(2024, 10, 27, tzinfo=zone)

    offsets: types.List[str] = [
        f'{moment:%H:%M%z %Z}'
        for moment in (
            night.replace(hour=1, minute=59),
            night.replace(hour=2),
            night.replace(hour=2, minute=59),
            night.replace(hour=2, fold=1),
            night.replace(hour=2, minute=59, fold=1),
            night.replace(hour=3),
        )
    ]

    assert offsets == [
        '01:59+0200 CEST',
        '02:00+0200 CEST',
        '02:59+0200 CEST',
        '02:00+0100 CET',
        '02:59+0100 CET',
        '03:00+0100 CET',
    ]


@pytest.mark.parametrize(
    'fold,expected',
    [(0, '2024-10-27 02:00:00+02:00'), (1, '2024-10-27 02:00:00+01:00')],
)
def test_format_time_aware_keeps_fold(fold: int, expected: str) -> None:
    """Keep both occurrences of a repeated hour on their own offset."""
    # Amsterdam went from 03:00 back to 02:00 that night, so 02:45 happened
    # twice. `fold` says which of the two it is.
    amsterdam: datetime.tzinfo = _AmsterdamAutumn2024()
    value: datetime.datetime = datetime.datetime(
        2024, 10, 27, 2, 45, tzinfo=amsterdam, fold=fold
    )
    hour: datetime.timedelta = datetime.timedelta(hours=1)

    assert python_utils.format_time(value, hour) == expected


class _FoldOffset(datetime.tzinfo):
    """A zone whose offset is two hours, and one hour for a second fold."""

    def utcoffset(
        self, dt: types.Optional[datetime.datetime]
    ) -> datetime.timedelta:
        """Return the offset of the fold that ``dt`` is in."""
        second: bool = dt is not None and dt.fold == 1
        return datetime.timedelta(hours=1 if second else 2)

    def dst(
        self, dt: types.Optional[datetime.datetime]
    ) -> types.Optional[datetime.timedelta]:
        """Tell nothing about daylight saving time."""
        return None

    def tzname(self, dt: types.Optional[datetime.datetime]) -> str:
        """Name the zone."""
        return 'fold'


@pytest.mark.parametrize(
    'fold,expected',
    [(0, '0001-01-01 00:00:00+02:00'), (1, '0001-01-01 00:00:00+01:00')],
)
@pytest.mark.parametrize(
    'value',
    [datetime.datetime.min, datetime.datetime(1, 1, 1, 0, 0, 30)],
    ids=['minimum', 'after_minimum'],
)
def test_format_time_aware_keeps_fold_at_minimum(
    value: datetime.datetime, fold: int, expected: str
) -> None:
    """Keep the fold when the truncated value stops at the first datetime."""
    # The truncated value lies before the first datetime, so the result is
    # that first datetime. Its offset is the one of the fold of the input.
    aware: datetime.datetime = value.replace(tzinfo=_FoldOffset(), fold=fold)

    result: str = python_utils.format_time(aware, datetime.timedelta.max)

    assert result == expected


def test_format_time_aware_offset_of_the_input_across_a_transition() -> None:
    """Print the offset of the input, also before a transition (R9-TIME-01).

    Revised for R9-TIME-01: the result keeps the UTC offset of the input,
    as T12 promises. Round 7 printed the offset that the zone gives at the
    truncated time, ``+02:00`` for midnight in summer time.
    """
    amsterdam: datetime.tzinfo = _AmsterdamAutumn2024()
    # 03:30 on that day is winter time already, midnight was summer time.
    value: datetime.datetime = datetime.datetime(
        2024, 10, 27, 3, 30, tzinfo=amsterdam
    )
    day: datetime.timedelta = datetime.timedelta(days=1)

    assert str(value) == '2024-10-27 03:30:00+01:00'
    assert python_utils.format_time(value, day) == '2024-10-27 00:00:00+01:00'


@pytest.mark.parametrize(
    'tzinfo,expected',
    [
        (None, '2000-01-02 03:04:05'),
        (datetime.timezone.utc, '2000-01-02 03:04:05+00:00'),
    ],
)
def test_format_time_without_platform_conversion(
    tzinfo: datetime.tzinfo | None, expected: str
) -> None:
    """Format a datetime without `timestamp()` or `fromtimestamp()`."""
    value: _NoTimestamp = _NoTimestamp(
        2000, 1, 2, 3, 4, 5, 678901, tzinfo=tzinfo
    )

    assert python_utils.format_time(value) == expected


@pytest.mark.parametrize(
    'seconds,expected',
    [
        (0.9999996, '0:00:01'),
        (59.9999996, '0:01:00'),
        (0.9999994, '0:00:00'),
        # An exact floor would turn this one into '-1 day, 23:59:59'.
        (-1e-7, '0:00:00'),
        (-0.5, '-1 day, 23:59:59'),
    ],
)
def test_format_time_rounds_float_seconds_to_microseconds(
    seconds: float, expected: str
) -> None:
    """Round float seconds to a microsecond first, as ``timedelta`` does."""
    assert python_utils.format_time(seconds) == expected


#: One timestamp for every branch of ``format_time``.
EVERY_TIMESTAMP_TYPE: types.List[types.Any] = [
    1.234,
    '1.234',
    float('nan'),
    datetime.timedelta(seconds=2),
    datetime.datetime(2000, 1, 2, 3, 4, 5, 6),
    datetime.datetime(2000, 1, 2, tzinfo=datetime.timezone.utc),
    datetime.datetime.min,
    datetime.datetime.max,
    datetime.date(2000, 1, 2),
    None,
    'not a number',
    object(),
]


@pytest.mark.parametrize('timestamp', EVERY_TIMESTAMP_TYPE)
@pytest.mark.parametrize(
    'precision',
    [
        datetime.timedelta(0),
        datetime.timedelta(seconds=-1),
        datetime.timedelta(microseconds=-1),
        datetime.timedelta.min,
    ],
)
def test_format_time_rejects_nonpositive_precision(
    timestamp: types.Any, precision: datetime.timedelta
) -> None:
    """Raise one error for a precision of zero or below, checked first."""
    with pytest.raises(ValueError, match='precision must be positive'):
        python_utils.format_time(timestamp, precision)


@pytest.mark.parametrize('timestamp', EVERY_TIMESTAMP_TYPE)
@pytest.mark.parametrize('precision', [1, 0.5, None, '1', float('nan')])
def test_format_time_rejects_precision_of_wrong_type(
    timestamp: types.Any, precision: types.Any
) -> None:
    """Raise ``TypeError`` for a precision that is not a timedelta."""
    with pytest.raises(TypeError, match='precision must be a timedelta'):
        python_utils.format_time(timestamp, precision)


@pytest.mark.parametrize(
    'timestamp,precision',
    [
        (datetime.timedelta.min, datetime.timedelta(days=7)),
        (datetime.timedelta(seconds=-3661.5), datetime.timedelta.max),
        (-1, datetime.timedelta.max),
    ],
)
def test_format_time_timedelta_truncation_stops_at_minimum(
    timestamp: types.timestamp_type, precision: datetime.timedelta
) -> None:
    """Return the smallest timedelta when the truncated one precedes it."""
    result: str = python_utils.format_time(timestamp, precision)

    assert result == str(datetime.timedelta.min)
    assert result == '-999999999 days, 0:00:00'


@pytest.mark.parametrize(
    'timestamp,precision,expected',
    [
        (
            datetime.timedelta.max,
            datetime.timedelta(days=7),
            '999999994 days, 0:00:00',
        ),
        (
            datetime.timedelta.max,
            datetime.timedelta.max,
            '999999999 days, 23:59:59.999999',
        ),
        (
            datetime.timedelta.min,
            datetime.timedelta(seconds=1),
            '-999999999 days, 0:00:00',
        ),
    ],
    ids=['max_week', 'max_max', 'min_second'],
)
def test_format_time_timedelta_truncation_at_the_limits(
    timestamp: datetime.timedelta,
    precision: datetime.timedelta,
    expected: str,
) -> None:
    """Truncate the largest and the smallest timedelta that fit."""
    assert python_utils.format_time(timestamp, precision) == expected


class _RaisingDelta(datetime.timedelta):
    """A timedelta whose own arithmetic raises ``OverflowError``."""

    def __mod__(self, other: datetime.timedelta) -> datetime.timedelta:
        """Fail the way an operator of a subclass can."""
        raise OverflowError('the remainder of the subclass')

    def __sub__(self, other: datetime.timedelta) -> datetime.timedelta:
        """Fail the way an operator of a subclass can."""
        raise OverflowError('the difference of the subclass')


class _RaisingSubtraction(datetime.timedelta):
    """A timedelta whose own subtraction raises ``OverflowError``."""

    def __sub__(self, other: datetime.timedelta) -> datetime.timedelta:
        """Fail the way an operator of a subclass can."""
        raise OverflowError('the difference of the subclass')


@pytest.mark.parametrize(
    'kind,operation',
    [(_RaisingDelta, 'remainder'), (_RaisingSubtraction, 'difference')],
    ids=['mod', 'sub'],
)
def test_format_time_timedelta_subclass_overflow_propagates(
    kind: type[datetime.timedelta], operation: str
) -> None:
    """Pass on an ``OverflowError`` of a subclass, as 4.2.2 did."""
    # Only a truncated value below the smallest timedelta is clamped. The
    # error of an operator of the subclass is no such value.
    with pytest.raises(OverflowError, match=f'the {operation} of'):
        python_utils.format_time(kind(seconds=1))


def ordered_as(result: types.Any) -> types.Callable[..., bool]:
    """Return a comparison that raises ``result`` or answers it."""

    def compare(self: datetime.timedelta, other: types.Any) -> bool:
        """Answer every comparison the same way, or raise."""
        if isinstance(result, Exception):
            raise result
        answer: bool = result
        return answer

    return compare


class _LessRaises(datetime.timedelta):
    """A timedelta whose ``<`` raises and whose arithmetic is inherited."""

    __lt__ = ordered_as(TypeError('no ordering'))


class _AlwaysLess(datetime.timedelta):
    """A timedelta that is less than everything, by its own ``<``."""

    __lt__ = ordered_as(True)


class _NoOrdering(datetime.timedelta):
    """A timedelta whose four orderings all raise."""

    __lt__ = __le__ = __gt__ = __ge__ = ordered_as(TypeError('no ordering'))


class _AlwaysTrue(datetime.timedelta):
    """A timedelta whose four orderings all answer True."""

    __lt__ = __le__ = __gt__ = __ge__ = ordered_as(True)


class _AlwaysFalse(datetime.timedelta):
    """A timedelta whose four orderings all answer False."""

    __lt__ = __le__ = __gt__ = __ge__ = ordered_as(False)


ORDERINGS: types.List[type[datetime.timedelta]] = [
    _LessRaises,
    _AlwaysLess,
    _NoOrdering,
    _AlwaysTrue,
    _AlwaysFalse,
]


@pytest.mark.parametrize('kind', ORDERINGS, ids=lambda kind: kind.__name__)
@pytest.mark.parametrize(
    'seconds,expected', [(1, '0:00:01'), (-1.5, '-1 day, 23:59:58')]
)
def test_format_time_timedelta_ignores_ordering_of_subclass(
    kind: type[datetime.timedelta], seconds: float, expected: str
) -> None:
    """Truncate as 4.2.2 did, whatever the subclass says about its order."""
    # 4.2.2 only took `%` and `-`, which these subclasses inherit. The check
    # for a value below the smallest timedelta compares plain values.
    assert python_utils.format_time(kind(seconds=seconds)) == expected


@pytest.mark.parametrize('kind', ORDERINGS, ids=lambda kind: kind.__name__)
def test_format_time_timedelta_minimum_ignores_ordering_of_subclass(
    kind: type[datetime.timedelta],
) -> None:
    """Return the smallest timedelta for a value truncated below it."""
    result: str = python_utils.format_time(
        kind(days=-999_999_999), datetime.timedelta(days=7)
    )

    assert result == '-999999999 days, 0:00:00'


class _DatetimeRefusingDelta(datetime.datetime):
    """A datetime whose own ``-`` refuses a timedelta and nothing else."""

    def __sub__(self, other: types.Any) -> types.Any:
        """Subtract a datetime as the base class does, refuse a timedelta."""
        if isinstance(other, datetime.datetime):
            difference: datetime.timedelta = datetime.datetime.__sub__(
                self, other
            )
            return difference
        raise _SubtractionError('the subtraction of the subclass')


class _RefusedByReflection(datetime.timedelta):
    """A timedelta whose own reflected ``-`` raises an error of its own."""

    def __rsub__(self, other: types.Any) -> types.Any:
        """Fail the way a reflected operator of a subclass can."""
        raise _SubtractionError('the reflected subtraction of the subclass')


class _RemainderOfOneDay(datetime.timedelta):
    """A precision whose reflected ``%`` gives a remainder of its own."""

    def __rmod__(self, other: types.Any) -> types.Any:
        """Return one day, which reflects the subtraction it is part of."""
        return _RefusedByReflection(days=1)


class _InheritedRemainderOfOneDay(datetime.timedelta):
    """A precision whose reflected ``%`` gives a subclass of plain sums."""

    def __rmod__(self, other: types.Any) -> types.Any:
        """Return one day of a subclass that inherits its subtraction."""
        return _AlwaysFalse(days=1)


def test_format_time_minimum_of_inherited_reflected_subtraction() -> None:
    """Return the smallest timedelta where the reflection is inherited.

    The remainder is of a subclass of the value, so Python asks its
    reflected subtraction first. That one is the base class's own, which
    can only overflow, so the smallest timedelta is returned.
    """
    result: str = python_utils.format_time(
        datetime.timedelta.min, _InheritedRemainderOfOneDay(days=7)
    )

    assert result == '-999999999 days, 0:00:00'


@pytest.mark.parametrize(
    'timestamp,precision,error,message',
    [
        (
            _DatetimeRefusingDelta(1, 1, 1),
            datetime.timedelta.max,
            _SubtractionError,
            'the subtraction of',
        ),
        (
            _RaisingSubtraction(days=-999_999_999),
            datetime.timedelta(days=7),
            OverflowError,
            'the difference of',
        ),
        (
            datetime.timedelta.min,
            _RemainderOfOneDay(days=7),
            _SubtractionError,
            'the reflected subtraction of',
        ),
    ],
    ids=['datetime_sub', 'timedelta_sub', 'timedelta_rsub'],
)
def test_format_time_minimum_leaves_own_subtraction_to_the_subclass(
    timestamp: types.timestamp_type,
    precision: datetime.timedelta,
    error: type[Exception],
    message: str,
) -> None:
    """Pass on the error of a subtraction of its own below the minimum.

    The smallest value is only returned where the subtraction of the base
    class would run. 4.2.2 called the subtraction of the subclass, and its
    error is what the caller sees.
    """
    with pytest.raises(error, match=message):
        python_utils.format_time(timestamp, precision)


@pytest.mark.parametrize('kind', ORDERINGS, ids=lambda kind: kind.__name__)
@pytest.mark.parametrize(
    'timestamp,seconds,expected',
    [
        (1.5, 1, '0:00:01'),
        (datetime.datetime(2000, 1, 2, 3, 4, 5), 3600, '2000-01-02 03:00:00'),
    ],
    ids=['seconds', 'datetime'],
)
def test_format_time_precision_ignores_ordering_of_subclass(
    kind: type[datetime.timedelta],
    timestamp: types.timestamp_type,
    seconds: int,
    expected: str,
) -> None:
    """Accept a positive precision whatever its own ordering says."""
    result: str = python_utils.format_time(timestamp, kind(seconds=seconds))

    assert result == expected


@pytest.mark.parametrize('kind', ORDERINGS, ids=lambda kind: kind.__name__)
@pytest.mark.parametrize('seconds', [0, -1])
def test_format_time_rejects_precision_whatever_its_ordering(
    kind: type[datetime.timedelta], seconds: int
) -> None:
    """Refuse a precision of zero or below whatever its ordering says."""
    with pytest.raises(ValueError, match='precision must be positive'):
        python_utils.format_time(1.5, kind(seconds=seconds))


class _RemainderOfOtherType(datetime.timedelta):
    """A timedelta whose ``%`` gives a number and whose ``-`` takes it."""

    def __mod__(self, other: datetime.timedelta) -> types.Any:
        """Return a remainder that is no timedelta."""
        return 0

    def __sub__(self, other: types.Any) -> types.Any:
        """Return text, which ``format_time`` shows as it is."""
        return f'{self} minus {other!r}'


class _NegativeRemainder(datetime.timedelta):
    """A timedelta whose ``%`` gives a negative remainder."""

    def __mod__(self, other: datetime.timedelta) -> datetime.timedelta:
        """Return a remainder below zero, which no plain ``%`` gives."""
        return datetime.timedelta(seconds=-5)


@pytest.mark.parametrize(
    'timestamp,expected',
    [
        (_RemainderOfOtherType(seconds=1), '0:00:01 minus 0'),
        (_NegativeRemainder(seconds=1), '0:00:06'),
        (_NegativeRemainder(days=-999_999_999), '-999999999 days, 0:00:05'),
    ],
    ids=['other_type', 'negative', 'negative_minimum'],
)
def test_format_time_timedelta_subtracts_any_remainder(
    timestamp: datetime.timedelta, expected: str
) -> None:
    """Subtract whatever the ``%`` of a subclass gives, as 4.2.2 did."""
    # Only a timedelta remainder above zero can take the value below the
    # smallest timedelta, so the check asks nothing of another one.
    assert python_utils.format_time(timestamp) == expected


class _UnorderedDifference(datetime.datetime):
    """A datetime whose difference with a datetime has no ordering."""

    def __sub__(self, other: types.Any) -> types.Any:
        """Subtract as a datetime does, without ordering on a timedelta."""
        if isinstance(other, datetime.datetime):
            difference: datetime.timedelta = datetime.datetime.__sub__(
                self, other
            )
            return _NoOrdering(
                difference.days, difference.seconds, difference.microseconds
            )
        earlier: datetime.datetime = datetime.datetime.__sub__(
            self, types.cast(datetime.timedelta, other)
        )
        return earlier


def test_format_time_datetime_ignores_ordering_of_its_difference() -> None:
    """Truncate a datetime whose differences cannot be ordered."""
    result: str = python_utils.format_time(
        _UnorderedDifference(2000, 1, 2, 3, 4, 5, 6),
        datetime.timedelta(seconds=1),
    )

    assert result == '2000-01-02 03:04:05'


def test_format_time_datetime_minimum_calls_its_own_subtraction() -> None:
    """Leave a value below the minimum to the subtraction of the subclass.

    The subclass has a subtraction of its own, which runs as it does for
    every other value. That of the base class raises ``OverflowError`` for
    a result before the first datetime. The ordering of the difference,
    which raises ``TypeError``, is never asked.
    """
    with pytest.raises(OverflowError):
        python_utils.format_time(
            _UnorderedDifference(1, 1, 1), datetime.timedelta(days=7)
        )


@pytest.mark.parametrize(
    'delta',
    [
        datetime.timedelta(microseconds=1),
        datetime.timedelta(microseconds=-1),
        datetime.timedelta(seconds=437, microseconds=579262),
        datetime.timedelta(days=-5, microseconds=1),
        datetime.timedelta(days=1000000, microseconds=999999),
        datetime.timedelta.max,
    ],
)
def test_timedelta_to_seconds_fraction_precision(
    delta: datetime.timedelta,
) -> None:
    """Keep the precision of ``total_seconds`` for a fraction of a second."""
    seconds: types.Number = python_utils.timedelta_to_seconds(delta)

    assert isinstance(seconds, float)
    assert seconds == delta.total_seconds()


def test_delta_to_seconds_plain_timedelta_with_microseconds() -> None:
    """Return the float of ``total_seconds()`` for a plain timedelta."""
    delta: datetime.timedelta = datetime.timedelta(microseconds=1500)

    seconds: types.Number = python_utils.delta_to_seconds(delta)

    assert isinstance(seconds, float)
    assert seconds == 0.0015


def test_delta_to_seconds_or_none_plain_timedelta() -> None:
    """Convert a plain timedelta as ``delta_to_seconds`` does, None stays."""
    fraction: datetime.timedelta = datetime.timedelta(microseconds=1500)
    whole: datetime.timedelta = datetime.timedelta(days=1, seconds=2)

    assert python_utils.delta_to_seconds_or_none(fraction) == 0.0015
    assert python_utils.delta_to_seconds_or_none(whole) == 86402
    assert python_utils.delta_to_seconds_or_none(None) is None


@pytest.mark.parametrize(
    'delta,expected',
    [
        (datetime.timedelta(0), 0),
        (datetime.timedelta(seconds=1), 1),
        (datetime.timedelta(seconds=-1), -1),
        (datetime.timedelta(days=1), 86400),
        (datetime.timedelta(days=999999999, seconds=86399), 86399999999999),
        (datetime.timedelta.min, -86399999913600),
    ],
)
def test_timedelta_to_seconds_whole_seconds_stay_int(
    delta: datetime.timedelta, expected: int
) -> None:
    """Return whole seconds as the exact ``int`` they have always been."""
    seconds: types.Number = python_utils.timedelta_to_seconds(delta)

    assert isinstance(seconds, int)
    assert seconds == expected


@pytest.mark.parametrize(
    'delta', [1, 1.5, None, '1', datetime.datetime(2000, 1, 2)]
)
def test_timedelta_to_seconds_rejects_other_types(delta: types.Any) -> None:
    """Raise ``TypeError`` for a value that is not a timedelta."""
    with pytest.raises(TypeError, match='delta must be a timedelta'):
        python_utils.timedelta_to_seconds(delta)


@pytest.mark.parametrize('sign', [1, -1])
def test_timedelta_to_seconds_rejects_int_beyond_the_digit_limit(
    sign: int,
) -> None:
    """Raise ``TypeError`` for an int that the interpreter cannot print."""
    with (
        int_digits.int_digit_limit(int_digits.DEFAULT_LIMIT),
        pytest.raises(TypeError, match='delta must be a timedelta'),
    ):
        python_utils.timedelta_to_seconds(
            types.cast(types.Any, sign * UNPRINTABLE)
        )


@pytest.mark.parametrize('sign', [1, -1])
def test_format_time_rejects_precision_beyond_the_digit_limit(
    sign: int,
) -> None:
    """Raise ``TypeError`` for an int that the interpreter cannot print."""
    with (
        int_digits.int_digit_limit(int_digits.DEFAULT_LIMIT),
        pytest.raises(TypeError, match='precision must be a timedelta'),
    ):
        python_utils.format_time(1, types.cast(types.Any, sign * UNPRINTABLE))


def nested_beyond_the_recursion_limit() -> types.List[types.Any]:
    """Return a list nested so deep that its ``repr`` raises.

    A million levels are beyond the recursion limit and the stack of every
    supported interpreter, which raise ``RecursionError`` for its ``repr``.
    """
    nested: types.List[types.Any] = []
    for _ in range(10**6):
        nested = [nested]
    return nested


def test_timedelta_to_seconds_rejects_list_beyond_the_recursion_limit() -> (
    None
):
    """Raise ``TypeError`` for a list whose ``repr`` raises."""
    with pytest.raises(TypeError, match='delta must be a timedelta'):
        python_utils.timedelta_to_seconds(
            types.cast(types.Any, nested_beyond_the_recursion_limit())
        )


def test_format_time_rejects_precision_beyond_the_recursion_limit() -> None:
    """Raise ``TypeError`` for a precision whose ``repr`` raises."""
    with pytest.raises(TypeError, match='precision must be a timedelta'):
        python_utils.format_time(
            1, types.cast(types.Any, nested_beyond_the_recursion_limit())
        )


class UnprintableTimedelta(datetime.timedelta):
    """A timedelta whose ``repr`` raises, as a deep recursion does."""

    def __repr__(self) -> str:
        """Raise the error of a ``repr`` that recursed too deep."""
        raise RecursionError('maximum recursion depth exceeded')


def test_format_time_rejects_nonpositive_precision_without_repr() -> None:
    """Raise the ``ValueError`` of a precision whose ``repr`` raises."""
    with pytest.raises(ValueError, match='precision must be positive'):
        python_utils.format_time(1, UnprintableTimedelta(seconds=-1))


@pytest.mark.parametrize(
    'interval,expected',
    [(1, 1), (1.5, 1.5), (True, True), (datetime.timedelta(seconds=2), 2)],
)
def test_delta_to_seconds_keeps_numbers(
    interval: types.delta_type, expected: types.Number
) -> None:
    """Pass a number of seconds through `delta_to_seconds` as it is."""
    seconds: types.Number = python_utils.delta_to_seconds(interval)

    assert seconds == expected
    assert type(seconds) is type(expected)


def test_timeout_generator_maximum_interval_first_sleep(
    fake_clock: clock.FakeClock,
) -> None:
    """Hold the first sleep to ``maximum_interval`` as well."""
    items: types.List[str] = list(
        python_utils.timeout_generator(
            timeout=100, interval=10, iterable='abc', maximum_interval=1
        )
    )

    assert items == ['a', 'b', 'c']
    assert fake_clock.sleeps == [1, 1, 1]


def test_timeout_generator_maximum_interval_keeps_progression(
    fake_clock: clock.FakeClock,
) -> None:
    """Shorten the first sleep only, the later ones stay as they were."""
    items: types.List[str] = list(
        python_utils.timeout_generator(
            timeout=100,
            interval=3,
            iterable='abcd',
            interval_multiplier=0.5,
            maximum_interval=2,
        )
    )

    assert items == ['a', 'b', 'c', 'd']
    assert fake_clock.sleeps == [2, 1.5, 0.75, 0.375]


def test_timeout_generator_maximum_interval_zero(
    fake_clock: clock.FakeClock,
) -> None:
    """Read a ``maximum_interval`` of zero as no maximum at all."""
    items: types.List[str] = list(
        python_utils.timeout_generator(
            timeout=100,
            interval=1,
            iterable='abc',
            interval_multiplier=2,
            maximum_interval=0,
        )
    )

    assert items == ['a', 'b', 'c']
    assert fake_clock.sleeps == [1, 2, 4]


@pytest.mark.asyncio
async def test_aio_timeout_generator_maximum_interval_first_sleep(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hold the first async sleep to ``maximum_interval`` as well."""
    sleeps: types.List[float] = []

    async def mock_sleep(delay: float) -> None:
        """Record each requested delay instead of sleeping."""
        sleeps.append(delay)

    monkeypatch.setattr(asyncio, 'sleep', mock_sleep)

    async def letters() -> types.AsyncGenerator[str, None]:
        """Yield three letters without waiting."""
        letter: str
        for letter in 'abc':
            yield letter

    items: types.List[str] = [
        item
        async for item in python_utils.aio_timeout_generator(
            timeout=100, interval=10, iterable=letters, maximum_interval=1
        )
    ]

    assert items == ['a', 'b', 'c']
    assert sleeps == [1, 1, 1]


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
@pytest.mark.parametrize(
    'interval_multiplier',
    [
        fractions.Fraction(-1, 10**400),
        decimal.Decimal('-1e-400'),
        decimal.Decimal(f'-1e{decimal.MIN_EMIN}'),
        decimal.Decimal('-1e999999'),
        fractions.Fraction(-(10**400)),
    ],
    ids=[
        'fraction',
        'decimal',
        'smallest_decimal',
        'huge_decimal',
        'huge_fraction',
    ],
)
async def test_timeout_generators_reject_negative_multiplier_without_float(
    variant: str,
    fake_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    interval_multiplier: types.Any,
) -> None:
    """Reject a negative multiplier whose float is a zero or an infinity."""
    # `float(Fraction(-1, 10**400))` is `-0.0`, which is not below zero.
    # The sign of the number itself decides.
    source: RecordingSource = RecordingSource()
    with pytest.raises(ValueError, match='interval_multiplier must be finite'):
        await request_first_item(
            variant,
            fake_clock,
            monkeypatch,
            source,
            100,
            1,
            interval_multiplier,
        )

    # The one request raised, before the source handed out an item.
    assert source.taken == []

    # Nothing was slept on, so the error came before the first item.
    assert fake_clock.sleeps == []


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
@pytest.mark.parametrize(
    'interval_multiplier',
    [
        0,
        0.0,
        -0.0,
        False,
        fractions.Fraction(0),
        decimal.Decimal(0),
        decimal.Decimal('-0'),
        decimal.Decimal(f'0e{decimal.MIN_EMIN}'),
        # Above zero and too small for a float, so it multiplies as zero.
        fractions.Fraction(1, 10**400),
        decimal.Decimal(f'1e{decimal.MIN_EMIN}'),
    ],
    ids=[
        'int',
        'float',
        'negative_float',
        'bool',
        'fraction',
        'decimal',
        'negative_decimal',
        'decimal_with_exponent',
        'smallest_fraction',
        'smallest_decimal',
    ],
)
async def test_timeout_generators_accept_multiplier_of_zero(
    variant: str,
    fake_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    interval_multiplier: types.Any,
) -> None:
    """Keep a multiplier of zero, of any type and with any sign bit."""
    items: types.List[int] = await run_timeout_generator(
        variant, fake_clock, monkeypatch, 100, 1, interval_multiplier, limit=5
    )

    assert items == [0, 1, 2, 3, 4]
    assert fake_clock.sleeps == [1, 0, 0, 0]


class _FloatOnly:
    """A multiplier that converts to a float and compares with nothing."""

    def __float__(self) -> float:
        """Return a half."""
        return 0.5


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
async def test_timeout_generators_multiplier_that_only_converts(
    variant: str, fake_clock: clock.FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Use a multiplier that has a float and no order, by its float."""
    items: types.List[int] = await run_timeout_generator(
        variant, fake_clock, monkeypatch, 100, 1, _FloatOnly(), limit=4
    )

    assert items == [0, 1, 2, 3]
    assert fake_clock.sleeps == [1, 0.5, 0.25]


class _FloatSaying(float):
    """A float whose own ``__float__`` says something else than it stores.

    Attributes:
        said (float): What ``__float__`` returns.
    """

    said: float = float('inf')

    def __float__(self) -> float:
        """Return what this class says, whatever the value is."""
        return self.said


class _FloatSayingHalf(_FloatSaying):
    """A float whose own ``__float__`` says that it is a half."""

    said = 0.5


class _FloatSayingFour(_FloatSaying):
    """A float whose own ``__float__`` says that it is four."""

    said = 4.0


class _IntSayingInfinity(int):
    """An int whose own ``__float__`` says that it is infinite."""

    def __float__(self) -> float:
        """Return infinity, whatever the value is."""
        return float('inf')


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
@pytest.mark.parametrize(
    'arguments,items,sleeps',
    [
        ({'timeout': _FloatSaying(2.0)}, [0, 1, 2], [1, 1]),
        ({'timeout': _IntSayingInfinity(2)}, [0, 1, 2], [1, 1]),
        ({'interval': _FloatSayingFour(1.0)}, [0, 1, 2, 3], [1, 1, 1]),
        (
            {'interval_multiplier': _FloatSayingHalf(2.0)},
            [0, 1, 2, 3],
            [1, 2, 4],
        ),
        (
            {
                'interval_multiplier': 2,
                'maximum_interval': _FloatSayingFour(1.5),
            },
            [0, 1, 2, 3],
            [1, 1.5, 1.5],
        ),
    ],
    ids=['timeout', 'int_timeout', 'interval', 'multiplier', 'maximum'],
)
async def test_timeout_generators_read_the_stored_value_of_a_subclass(
    variant: str,
    fake_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    arguments: types.Dict[str, types.Any],
    items: types.List[int],
    sleeps: types.List[float],
) -> None:
    """Use the value a float or int subclass stores, as the sums of 4.2.2.

    ``float()`` asks a subclass for its own ``__float__``, which says
    something else here.
    """
    result: types.List[int] = await run_timeout_generator(
        variant,
        fake_clock,
        monkeypatch,
        arguments.get('timeout', 10),
        arguments.get('interval', 1),
        arguments.get('interval_multiplier', 1.0),
        arguments.get('maximum_interval'),
        limit=4,
    )

    assert result == items
    assert fake_clock.sleeps == sleeps


class _IndexOnly:
    """A multiplier that converts as an int and compares with nothing."""

    def __index__(self) -> int:
        """Return two."""
        return 2


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
async def test_timeout_generators_multiplier_that_only_indexes(
    variant: str, fake_clock: clock.FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Use a multiplier that has an index and no order, by its index."""
    items: types.List[int] = await run_timeout_generator(
        variant, fake_clock, monkeypatch, 100, 1, _IndexOnly(), limit=4
    )

    assert items == [0, 1, 2, 3]
    assert fake_clock.sleeps == [1, 2, 4]


class _HugeIndex:
    """A multiplier whose index is beyond the float range, with no order."""

    def __init__(self, sign: int) -> None:
        """Store the sign of the index."""
        self.sign: int = sign

    def __index__(self) -> int:
        """Return an int that no float can hold."""
        return self.sign * 10**400


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
@pytest.mark.parametrize('sign', [1, -1], ids=['positive', 'negative'])
async def test_timeout_generators_reject_index_beyond_float(
    variant: str,
    fake_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    sign: int,
) -> None:
    """Read an index that no float can hold as an infinite multiplier."""
    # `float()` raises `OverflowError` for it, and the object itself has no
    # sign to saturate with, so it was reported as no number at all.
    source: RecordingSource = RecordingSource()
    with pytest.raises(ValueError, match='interval_multiplier must be finite'):
        await request_first_item(
            variant, fake_clock, monkeypatch, source, 100, 1, _HugeIndex(sign)
        )

    assert source.taken == []
    assert fake_clock.sleeps == []


def _loud_multiplier() -> object:
    """Request the first item with a ``Loud`` multiplier."""
    return next(
        iter(
            python_utils.timeout_generator(
                1, 0, iterable=[0], interval_multiplier=loud.value()
            )
        )
    )


@pytest.mark.parametrize(
    'call,message',
    [
        (
            lambda: python_utils.timedelta_to_seconds(loud.value()),
            'delta must be a timedelta, not {cls}: {value}',
        ),
        (
            lambda: python_utils.format_time(1, loud.value()),
            'precision must be a timedelta, not {cls}: {value}',
        ),
        (
            lambda: python_utils.format_time(loud.value()),
            'Unknown type {cls}: {value}',
        ),
        (
            lambda: python_utils.delta_to_seconds(loud.value()),
            'Unknown type {cls}: {value}',
        ),
        (
            _loud_multiplier,
            'interval_multiplier must be a number, not {cls}: {value}',
        ),
    ],
    ids=[
        'timedelta_to_seconds',
        'precision',
        'timestamp',
        'delta_to_seconds',
        'multiplier',
    ],
)
def test_type_errors_write_no_value_with_its_own_hooks(
    call: types.Callable[[], object], message: str
) -> None:
    """Write the value and its class without their ``repr`` (R9-ERROR-01)."""
    with pytest.raises(TypeError, match=loud.exactly(message)):
        call()


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
@pytest.mark.parametrize(
    'interval_multiplier',
    [
        complex(float('nan'), 0),
        complex(0, float('nan')),
        complex(float('inf'), 0),
        complex(2, 0),
    ],
    ids=['nan_real', 'nan_imag', 'inf_real', 'finite'],
)
async def test_timeout_generators_refuse_complex_multiplier_by_type(
    variant: str,
    fake_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    interval_multiplier: complex,
) -> None:
    """Raise the ``TypeError`` for any complex multiplier (TIME-R8-03)."""
    # The type is checked before the value: a nan part is no reason for a
    # `ValueError` when no complex multiplier is accepted at all.
    source: RecordingSource = RecordingSource()
    message: str = 'interval_multiplier must be a number'
    with pytest.raises(TypeError, match=message):
        await request_first_item(
            variant, fake_clock, monkeypatch, source, 1, 1, interval_multiplier
        )

    assert source.taken == []


class _FloatingComplex(complex):
    """A complex number that also converts itself to a float."""

    def __float__(self) -> float:
        """Give a float that has nothing to do with the stored value."""
        return 0.5


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
@pytest.mark.parametrize(
    'interval_multiplier',
    [_FloatingComplex(float('nan'), 0), _FloatingComplex(2, 0)],
    ids=['nan', 'finite'],
)
async def test_timeout_generators_refuse_complex_subclass_with_float(
    variant: str,
    fake_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    interval_multiplier: complex,
) -> None:
    """Raise ``TypeError`` for a complex subclass with ``__float__``.

    A complex number is no real number, whatever its class adds, so its
    type is refused before its nan is looked at (TIME-R10-04).
    """
    source: RecordingSource = RecordingSource()
    message: str = 'interval_multiplier must be a number'
    with pytest.raises(TypeError, match=message):
        await request_first_item(
            variant, fake_clock, monkeypatch, source, 1, 1, interval_multiplier
        )

    assert source.taken == []


#: The names of every comparison and conversion that a lying number below
#: answers wrongly.
LYING_METHODS: types.Tuple[str, ...] = (
    '__lt__',
    '__le__',
    '__gt__',
    '__ge__',
    '__eq__',
    '__ne__',
    '__bool__',
    '__float__',
    '__int__',
    '__index__',
)


def lying_number(base: type, calls: types.List[str]) -> type:
    """Return a subclass of ``base`` whose comparisons and conversions lie.

    Each of them records its name in ``calls``. A comparison says ``True``,
    ``__bool__`` says ``False`` and a conversion says nan or ``-1``, so any
    check that asks them goes wrong.
    """

    def method(name: str) -> types.Callable[..., object]:
        """Return a method that records ``name`` and lies."""

        def lie(self: object, *args: object) -> object:
            """Record the call and give a wrong answer."""
            calls.append(name)
            if name == '__float__':
                return float('nan')
            if name in ('__int__', '__index__'):
                return -1
            return name != '__bool__'

        return lie

    namespace: types.Dict[str, object] = {
        name: method(name) for name in LYING_METHODS
    }
    namespace['__hash__'] = base.__hash__
    return type(f'Lying{base.__name__}', (base,), namespace)


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', VARIANTS)
@pytest.mark.parametrize(
    'base,value',
    [
        (float, 2.0),
        (int, 2),
        (decimal.Decimal, '2'),
        (fractions.Fraction, 2),
    ],
    ids=['float', 'int', 'decimal', 'fraction'],
)
async def test_timeout_generators_read_multiplier_by_its_stored_value(
    variant: str,
    fake_clock: clock.FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    base: type,
    value: object,
) -> None:
    """Never ask a multiplier subclass to compare or convert (TIME-R8-01)."""
    calls: types.List[str] = []
    multiplier: types.Any = lying_number(base, calls)(value)

    items: types.List[int] = await run_timeout_generator(
        variant, fake_clock, monkeypatch, 10, 1, multiplier
    )

    # Sleeps of 1, 2, 4 and 8 seconds, the last one past the deadline of 10,
    # exactly as for the plain number.
    assert items == [0, 1, 2, 3, 4]
    assert fake_clock.sleeps == [1, 2, 4, 8]
    assert calls == []


class _OtherWallClock(datetime.datetime):
    """A datetime whose ``replace(tzinfo=None)`` gives another wall clock."""

    def replace(self, *args: types.Any, **kwargs: types.Any) -> types.Any:
        """Give one second past the epoch for a naive copy."""
        if not args and kwargs == {'tzinfo': None}:
            return datetime.datetime(1970, 1, 1, 0, 0, 1)
        return datetime.datetime.replace(self, *args, **kwargs)


def test_format_time_reads_the_wall_clock_from_stored_fields() -> None:
    """Truncate on the fields the datetime stores (TIME-R8-02).

    The ``replace`` of the subclass says the wall clock is one second past
    the epoch, which made the remainder one second and the subtraction
    overflow. The subtraction itself is inherited and reads the stored
    fields, so the truncation reads them as well.
    """
    result: str = python_utils.format_time(
        _OtherWallClock(1, 1, 1), datetime.timedelta(days=1)
    )

    assert result == '0001-01-01 00:00:00'


class _AnyOtherWallClock(datetime.datetime):
    """A datetime whose every ``replace`` gives the start of the epoch."""

    def replace(self, *args: types.Any, **kwargs: types.Any) -> types.Any:
        """Give the start of the epoch, whatever is asked."""
        return datetime.datetime(1970, 1, 1)


@pytest.mark.parametrize(
    'tzinfo,expected',
    [
        (None, '2024-01-01 13:00:00'),
        (datetime.timezone.utc, '2024-01-01 13:00:00+00:00'),
        (
            datetime.timezone(datetime.timedelta(hours=5)),
            '2024-01-01 13:00:00+05:00',
        ),
    ],
)
def test_format_time_puts_the_fold_back_without_the_subclass_replace(
    tzinfo: datetime.tzinfo | None, expected: str
) -> None:
    """Never ask a subclass for its ``replace`` (TIME-R9-6).

    The result of the subtraction is of the subclass, and putting the
    ``fold`` of the input back on it asked its own ``replace``, so a
    ``replace`` that lies replaced the result. 4.2.2 wrote
    ``2024-01-01 13:00:00`` for the naive one.
    """
    value: datetime.datetime = _AnyOtherWallClock(
        2024, 1, 1, 13, 30, tzinfo=tzinfo
    )

    result: str = python_utils.format_time(value, datetime.timedelta(hours=1))

    assert result == expected


class _OwnConstructor(datetime.datetime):
    """A datetime with its own constructor, subtraction and ``replace``.

    Its constructor takes a datetime by keyword, so the ``replace`` and the
    ``-`` of ``datetime.datetime``, which call the constructor of the class
    with the fields, cannot make one. Its own methods can.
    """

    def __new__(cls, *, value: datetime.datetime) -> '_OwnConstructor':
        """Make one with the fields of ``value``."""
        made: _OwnConstructor = super().__new__(
            cls,
            value.year,
            value.month,
            value.day,
            value.hour,
            value.minute,
            value.second,
            value.microsecond,
            value.tzinfo,
            fold=value.fold,
        )
        return made

    def _plain(self) -> datetime.datetime:
        """Return the plain datetime of the same fields."""
        return datetime.datetime(
            self.year,
            self.month,
            self.day,
            self.hour,
            self.minute,
            self.second,
            self.microsecond,
            self.tzinfo,
            fold=self.fold,
        )

    def __sub__(self, other: types.Any) -> types.Any:
        """Subtract on the plain datetime, then make one of the class."""
        if isinstance(other, datetime.datetime):
            return self._plain() - other
        return _OwnConstructor(value=self._plain() - other)

    def replace(self, *args: types.Any, **kwargs: types.Any) -> types.Any:
        """Replace on the plain datetime, then make one of the class."""
        return _OwnConstructor(value=self._plain().replace(*args, **kwargs))


@pytest.mark.parametrize(
    'tzinfo,expected',
    [
        (None, '2024-07-01 13:00:00'),
        (datetime.timezone.utc, '2024-07-01 13:00:00+00:00'),
    ],
)
def test_format_time_keeps_the_replace_of_a_subclass_with_its_own_subtraction(
    tzinfo: datetime.tzinfo | None, expected: str
) -> None:
    """Truncate a subclass that the base class cannot make (TIME-R9-6).

    The ``replace`` and the ``-`` of ``datetime.datetime`` cannot make one
    of this class. Its own ``-`` runs, and since TIME-R10-01 the result is
    written from the truncated wall clock, so no ``replace`` is asked.
    """
    value: datetime.datetime = _OwnConstructor(
        value=datetime.datetime(2024, 7, 1, 13, 30, 15, tzinfo=tzinfo)
    )

    result: str = python_utils.format_time(value, datetime.timedelta(hours=1))

    assert result == expected


class _Replaced:
    """A result of a subtraction that is no datetime but can be replaced."""

    def replace(self, **changes: types.Any) -> str:
        """Return the changes as text."""
        return f'replaced with {sorted(changes)}'


class _SubtractsToOther(datetime.datetime):
    """A datetime whose own ``-`` gives something other than a datetime."""

    def __sub__(self, other: types.Any) -> types.Any:
        """Return a ``_Replaced``."""
        return _Replaced()


@pytest.mark.parametrize(
    'tzinfo,expected',
    [
        (None, "replaced with ['fold']"),
        (datetime.timezone.utc, "replaced with ['fold', 'tzinfo']"),
    ],
)
def test_format_time_replaces_another_result_by_its_own_replace(
    tzinfo: datetime.tzinfo | None, expected: str
) -> None:
    """Ask a result that is no datetime for its own ``replace`` (TIME-R9-6).

    Only a datetime is put back with the ``replace`` of the base class.
    """
    value: datetime.datetime = _SubtractsToOther(2024, 1, 1, tzinfo=tzinfo)

    result: str = python_utils.format_time(value, datetime.timedelta(hours=1))

    assert result == expected


class _AmsterdamSpring2024(datetime.tzinfo):
    """Amsterdam in spring 2024, around the night of 31 March.

    The clocks went from 02:00 on to 03:00 that night: one hour ahead of
    UTC before, two hours after, and the hour from 02:00 never happened.
    A wall time in that gap has the offset from before with ``fold=0``
    and the one from after with ``fold=1``, as PEP 495 reads it.
    """

    #: The wall clock time at which the gap starts and ends.
    gap_start: datetime.datetime = datetime.datetime(2024, 3, 31, 2)
    gap_end: datetime.datetime = datetime.datetime(2024, 3, 31, 3)

    def utcoffset(
        self, dt: types.Optional[datetime.datetime]
    ) -> datetime.timedelta:
        """Return the offset at the wall clock time and fold of ``dt``."""
        assert dt is not None
        wall_clock: datetime.datetime = dt.replace(tzinfo=None)
        winter: bool = wall_clock < self.gap_start or (
            wall_clock < self.gap_end and dt.fold == 0
        )
        return datetime.timedelta(hours=1 if winter else 2)

    def dst(self, dt: types.Optional[datetime.datetime]) -> datetime.timedelta:
        """Return the hour that summer time adds, or nothing."""
        return self.utcoffset(dt) - datetime.timedelta(hours=1)

    def tzname(self, dt: types.Optional[datetime.datetime]) -> str:
        """Name the zone as the database does."""
        return 'CEST' if self.dst(dt) else 'CET'


def test_amsterdam_spring_2024_follows_the_transition() -> None:
    """Check the stand-in zone against the offsets of that night."""
    zone: _AmsterdamSpring2024 = _AmsterdamSpring2024()
    night: datetime.datetime = datetime.datetime(2024, 3, 31, tzinfo=zone)

    offsets: types.List[str] = [
        f'{moment:%H:%M%z}'
        for moment in (
            night.replace(hour=1, minute=59),
            night.replace(hour=2, minute=30),
            night.replace(hour=2, minute=30, fold=1),
            night.replace(hour=3),
        )
    ]

    assert offsets == ['01:59+0100', '02:30+0100', '02:30+0200', '03:00+0200']


@pytest.mark.parametrize(
    'value,expected',
    [
        (
            datetime.datetime(
                2024, 3, 31, 3, 30, tzinfo=_AmsterdamSpring2024()
            ),
            '2024-03-31 02:00:00+02:00',
        ),
        (
            datetime.datetime(
                2024, 10, 27, 3, 30, tzinfo=_AmsterdamAutumn2024()
            ),
            '2024-10-27 02:00:00+01:00',
        ),
        (
            datetime.datetime(
                2024, 10, 27, 2, 30, tzinfo=_AmsterdamAutumn2024(), fold=1
            ),
            '2024-10-27 02:00:00+01:00',
        ),
    ],
    ids=['spring_gap', 'autumn_repeat', 'autumn_repeat_second'],
)
def test_format_time_aware_keeps_the_offset_of_the_input(
    value: datetime.datetime, expected: str
) -> None:
    """Keep the offset of the input in a gap or a repeat (R9-TIME-01).

    Two hours from the epoch put 03:30 on 02:00. On 31 March that is in
    the gap, where the zone gives the winter offset ``+01:00`` for
    ``fold=0``, and on 27 October it is the repeated hour, where it gives
    the summer offset ``+02:00``. The result keeps the offset of the
    input instead.
    """
    two_hours: datetime.timedelta = datetime.timedelta(hours=2)

    assert python_utils.format_time(value, two_hours) == expected


class _NoOffset(datetime.tzinfo):
    """A zone that knows no offset for any time."""

    def utcoffset(
        self, dt: types.Optional[datetime.datetime]
    ) -> types.Optional[datetime.timedelta]:
        """Tell no offset."""
        return None

    def dst(
        self, dt: types.Optional[datetime.datetime]
    ) -> types.Optional[datetime.timedelta]:
        """Tell nothing about daylight saving time."""
        return None

    def tzname(
        self, dt: types.Optional[datetime.datetime]
    ) -> types.Optional[str]:
        """Tell no name."""
        return None


@pytest.mark.parametrize(
    'tzinfo,expected',
    [
        (None, '2000-01-02 03:00:00'),
        (_NoOffset(), '2000-01-02 03:00:00'),
        (datetime.timezone.utc, '2000-01-02 03:00:00+00:00'),
        (
            datetime.timezone(datetime.timedelta(hours=-5, minutes=-30), 'X'),
            '2000-01-02 03:00:00-05:30',
        ),
        (
            datetime.timezone(datetime.timedelta(seconds=1, microseconds=1)),
            '2000-01-02 03:00:00+00:00:01.000001',
        ),
    ],
    ids=['naive', 'no_offset', 'utc', 'fixed', 'fixed_with_microseconds'],
)
def test_format_time_offsets_without_a_transition_stay(
    tzinfo: types.Optional[datetime.tzinfo], expected: str
) -> None:
    """Print a naive, offsetless or fixed datetime as before (R9-TIME-01)."""
    value: datetime.datetime = datetime.datetime(
        2000, 1, 2, 3, 4, 5, 6, tzinfo=tzinfo
    )

    assert python_utils.format_time(value, datetime.timedelta(hours=1)) == (
        expected
    )
    assert str(value.replace(minute=0, second=0, microsecond=0)) == expected


class _StubbornElements:
    """A generator function whose second element ignores cancellation.

    The first element comes at once. The second one catches every
    cancellation and waits again until ``release`` is set, and then raises
    ``RuntimeError('late failure')``, or hands over ``'late'`` when
    ``give_up`` is set.
    """

    def __init__(self, give_up: bool = False) -> None:
        """Start with nothing released."""
        self.release: asyncio.Event = asyncio.Event()
        self.holding: asyncio.Event = asyncio.Event()
        self.give_up: bool = give_up
        self.cancellations: int = 0

    async def _wait_for_release(self) -> None:
        """Wait for the release, and count a cancellation instead of it."""
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            self.cancellations += 1
            if self.give_up:
                self.release.set()

    async def __call__(self) -> types.AsyncGenerator[object, None]:
        """Yield one element, then hold on to the next one."""
        yield 0
        self.holding.set()
        while not self.release.is_set():
            await self._wait_for_release()
        if self.give_up:
            yield 'late'
            return
        raise RuntimeError('late failure')


async def _detector_reports_late_failure(
    source: _StubbornElements,
    reported: types.List[types.Dict[str, types.Any]],
) -> None:
    """Release the source and wait until its abandoned request ended."""
    assert len(_tasks.ABANDONED) == 1
    source.release.set()
    for _ in range(100):
        if not _tasks.ABANDONED:
            break
        await asyncio.sleep(0)
    assert not _tasks.ABANDONED
    assert [str(context['exception']) for context in reported] == [
        'late failure'
    ]


async def _detector_waits_for_the_source(
    reading: 'asyncio.Task[object]',
    source: _StubbornElements,
    reported: types.List[types.Dict[str, types.Any]],
) -> None:
    """Wait with the consumer until the source ends, on 3.12 and later.

    The read runs in the task of the consumer there (TIME-R13-01), so a
    source that catches its cancellation keeps the consumer waiting, as
    ``asyncio.wait_for`` of 4.2.2 did, and its error reaches the consumer.
    Nothing is left running.
    """
    done: set[asyncio.Task[object]]
    done, _ = await asyncio.wait({reading}, timeout=0.1)
    assert done == set()
    source.release.set()
    done, _ = await asyncio.wait({reading}, timeout=1)
    assert done == {reading}
    with pytest.raises(RuntimeError, match='late failure'):
        reading.result()
    assert source.cancellations == 1
    assert not _tasks.ABANDONED
    assert reported == []


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_decorator_bounded_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fire the timeout for a source that ignores cancellation (R9B-R5-01).

    The request stays referenced and its error is reported once the
    source ends after all. On Python 3.12 and later the read runs in the
    task of the consumer, which waits for the source (TIME-R13-01).
    """
    monkeypatch.setattr(_tasks, 'CANCEL_TIMEOUT', 0.01)
    reported: types.List[types.Dict[str, types.Any]] = []
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda _, context: reported.append(context))
    source: _StubbornElements = _StubbornElements()
    detector: types.AsyncGenerator[object, None] = (
        python_utils.aio_generator_timeout_detector_decorator(timeout=0.01)(
            source
        )()
    )
    try:
        outcome: types.Any = await detector.__anext__()
        assert outcome == 0
        # Bounded by the test as well, without cancelling: `wait_for` waits
        # for the cancellation of a source that never lets it end.
        reading: asyncio.Task[object] = asyncio.ensure_future(
            detector.__anext__()
        )
        if sys.version_info >= (3, 12):
            await _detector_waits_for_the_source(reading, source, reported)
            return
        done, _ = await asyncio.wait({reading}, timeout=1)
        assert done == {reading}
        with pytest.raises(asyncio.TimeoutError):
            reading.result()
        assert source.cancellations == 1
        await _detector_reports_late_failure(source, reported)
    finally:
        source.release.set()
        loop.set_exception_handler(None)


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_decorator_bounded_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancel a consumer whose source ignores cancellation (R9B-R5-01).

    On Python 3.12 and later the read runs in the task of the consumer,
    which waits for the source (TIME-R13-01).
    """
    monkeypatch.setattr(_tasks, 'CANCEL_TIMEOUT', 0.01)
    reported: types.List[types.Dict[str, types.Any]] = []
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda _, context: reported.append(context))
    source: _StubbornElements = _StubbornElements()
    detector: types.AsyncGenerator[object, None] = (
        python_utils.aio_generator_timeout_detector_decorator(timeout=60)(
            source
        )()
    )
    try:
        outcome: types.Any = await detector.__anext__()
        assert outcome == 0
        reading: asyncio.Task[object] = asyncio.ensure_future(
            detector.__anext__()
        )
        # Bounded: a consumer that fails before the source holds fails
        # the test within a second instead of hanging (TIME-FINAL-09).
        await tasks.wait_until_started(source.holding, reading)
        reading.cancel()
        if sys.version_info >= (3, 12):
            await _detector_waits_for_the_source(reading, source, reported)
            return
        done, _ = await asyncio.wait({reading}, timeout=1)
        assert done == {reading}
        assert reading.cancelled()
        assert source.cancellations == 1
        await _detector_reports_late_failure(source, reported)
    finally:
        source.release.set()
        loop.set_exception_handler(None)


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_element_after_its_timeout() -> (
    None
):
    """Yield an element that the source hands over when it is cancelled.

    ``asyncio.wait_for`` returns such an element too, so the detector
    keeps doing that.
    """
    source: _StubbornElements = _StubbornElements(give_up=True)
    detector: types.AsyncGenerator[object, None] = (
        python_utils.aio_generator_timeout_detector(source(), timeout=0.01)
    )

    outcome: types.Any = [element async for element in detector]
    assert outcome == [0, 'late']


#: The result of ``context_after_read`` with a finite timeout in 4.2.2:
#: `asyncio.wait_for` awaited the source in the task of the consumer on
#: Python 3.12 and later, and in a task with a copy of its context before.
FINITE_TIMEOUT_SEEN: str = (
    'source' if sys.version_info >= (3, 12) else 'consumer'
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'timeout', [60, 0.5, -1], ids=['long', 'short', 'negative']
)
async def test_aio_generator_timeout_detector_finite_timeout_context(
    timeout: float,
) -> None:
    """Share the context of the consumer with a finite timeout (TIME-R10-CTX).

    On Python 3.12 and later a positive timeout reads in the task of the
    consumer itself (TIME-R13-01), so the consumer sees what the source
    sets, as with `asyncio.wait_for` in 4.2.2. Before 3.12, and for a
    negative timeout, the detector reads in a task it owns, with a copy of
    the context, as the one of `asyncio.wait_for` had (TIME-FINAL-02). A
    negative timeout fires before the source runs at all, so only the
    context of the call is checked there.
    """
    if timeout < 0:
        with pytest.raises(asyncio.TimeoutError):
            await context_after_read(timeout, None)
    else:
        outcome: types.Any = await context_after_read(timeout, None)
        assert outcome == FINITE_TIMEOUT_SEEN


class _ReadyElement:
    """An awaitable that is no coroutine and gives its element at once."""

    def __init__(self, element: types.Optional[int]) -> None:
        """Hold the element, or None for the end of the source."""
        self.element: types.Optional[int] = element

    def __await__(self) -> types.Generator[None, None, int]:
        """Give the element without suspending, or end the source."""
        yield from ()
        if self.element is None:
            raise StopAsyncIteration
        return self.element


class _AwaitableElements:
    """An async iterator whose ``__anext__`` returns no coroutine."""

    def __init__(self) -> None:
        """Start with two elements."""
        self.left: types.List[int] = [1, 2]

    def __aiter__(self) -> '_AwaitableElements':
        """Return itself."""
        return self

    def __anext__(self) -> _ReadyElement:
        """Return an awaitable for the next element, or for the end."""
        return _ReadyElement(self.left.pop(0) if self.left else None)

    async def aclose(self) -> None:
        """Close nothing."""


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_awaitable_elements() -> None:
    """Read elements that are no coroutines with a finite timeout."""
    source: types.Any = _AwaitableElements()
    detector: types.AsyncGenerator[int, None] = (
        python_utils.aio_generator_timeout_detector(source, timeout=60)
    )

    outcome: types.Any = [element async for element in detector]
    assert outcome == [1, 2]


def _no_current_task(
    loop: types.Optional[asyncio.AbstractEventLoop] = None,
) -> None:
    """Say that no task is running, as outside a task."""


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_outside_a_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read with a copy of the context where there is no current task.

    Without a task there is no context to share, so the read gets a copy
    of the current one, and the consumer does not see what the source
    sets. On Python 3.12 and later a positive timeout reads in the task
    of the consumer without asking for it (TIME-R13-01), so the consumer
    sees it there.
    """

    async def source() -> types.AsyncGenerator[str, None]:
        """Set the level and yield what it was."""
        seen: str = _level.get()
        _level.set('inside')
        yield seen

    async def consumer() -> types.Tuple[str, str]:
        """Read one element while ``asyncio.current_task`` says None."""
        _level.set('before the call')
        detector: types.AsyncGenerator[str, None] = (
            python_utils.aio_generator_timeout_detector(source(), timeout=60)
        )
        with monkeypatch.context() as patch:
            patch.setattr(asyncio, 'current_task', _no_current_task)
            element: str = await detector.__anext__()
        level: str = _level.get()
        await detector.aclose()
        return element, level

    # A task of its own, so the level never reaches another test.
    outcome: types.Any = await asyncio.ensure_future(consumer())
    assert outcome == (
        'before the call',
        'inside' if sys.version_info >= (3, 12) else 'before the call',
    )


#: Set and reset by the sources of the tests below.
_level: contextvars.ContextVar[str] = contextvars.ContextVar(
    'level', default='outside'
)


async def _levels_through_detector(timeout: float) -> types.List[str]:
    """Return what a source and its consumer see of ``_level``.

    The source sets the variable before its first element and resets it
    with the token after its second, as a context manager around a
    ``yield`` does. The consumer sets it as well before the call and
    between the elements.
    """

    async def source() -> types.AsyncGenerator[str, None]:
        """Report the level, set it, and reset it across two elements."""
        seen: str = _level.get()
        token: contextvars.Token[str] = _level.set('inside')
        yield seen
        yield _level.get()
        _level.reset(token)
        yield _level.get()

    async def consumer() -> types.List[str]:
        """Read every element and note the level after each."""
        _level.set('before the call')
        detector: types.AsyncGenerator[str, None] = (
            python_utils.aio_generator_timeout_detector(
                source(), timeout=timeout
            )
        )
        levels: types.List[str] = []
        async for element in detector:
            levels.extend([element, _level.get()])
        return levels

    # A task of its own, so the levels never reach another test.
    return await asyncio.ensure_future(consumer())


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_finite_timeout_tokens() -> None:
    """Reset a variable with its token across elements (TIME-R10-CTX).

    On Python 3.12 and later every element is read in the context of the
    consumer, as in 4.2.2, so a token made for one element resets the
    variable at the next and the consumer sees each change. Before 3.12
    each element was read in a fresh copy, so the reset raises the
    ``ValueError`` of a token from another context, as in 4.2.2.
    """
    if sys.version_info >= (3, 12):
        outcome: types.Any = await _levels_through_detector(60)
        assert outcome == [
            'before the call',
            'inside',
            'inside',
            'inside',
            'before the call',
            'before the call',
        ]
    else:
        with pytest.raises(ValueError, match='different Context'):
            await _levels_through_detector(60)


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_context_without_timeout() -> (
    None
):
    """Match the finite timeout without any timeout on 3.12 and later."""
    if sys.version_info >= (3, 12):
        outcome: types.Any = await _levels_through_detector(60) == (
            await _levels_through_detector(0)
        )
        assert outcome
    else:
        outcome = await _levels_through_detector(0)
        assert outcome == [
            'before the call',
            'inside',
            'inside',
            'inside',
            'before the call',
            'before the call',
        ]


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_finite_timeout_cancels() -> None:
    """Cancel the request of a cancelled consumer, and leave no task."""
    started: asyncio.Event = asyncio.Event()
    closed: types.List[str] = []

    async def blocked() -> types.AsyncGenerator[int, None]:
        """Yield one item and then wait for an event that never comes."""
        try:
            yield 0
            started.set()
            await asyncio.Event().wait()
        finally:
            closed.append('closed')

    before: types.Set[asyncio.Task[types.Any]] = asyncio.all_tasks()
    detector: types.AsyncGenerator[int, None] = (
        python_utils.aio_generator_timeout_detector(blocked(), timeout=60)
    )
    outcome: types.Any = await detector.__anext__()
    assert outcome == 0
    consumer: asyncio.Task[int] = asyncio.ensure_future(detector.__anext__())
    try:
        await tasks.wait_until_started(started, consumer)
        consumer.cancel()

        with pytest.raises(asyncio.CancelledError):
            await consumer
    finally:
        await tasks.finish(consumer)

    assert asyncio.all_tasks() == before
    assert closed == ['closed']


class _OtherSeconds(datetime.timedelta):
    """A timedelta whose own fields say something else than it stores."""

    @property
    def days(self) -> int:
        """Claim a day."""
        return 1

    @property
    def seconds(self) -> int:
        """Claim seven seconds."""
        return 7

    @property
    def microseconds(self) -> int:
        """Claim a microsecond."""
        return 1


@pytest.mark.parametrize(
    'convert',
    [python_utils.timedelta_to_seconds, python_utils.delta_to_seconds],
)
def test_timedelta_to_seconds_reads_stored_fields(
    convert: types.Callable[[datetime.timedelta], types.Any],
) -> None:
    """Count a timedelta subclass by the fields it stores (TIME-R9-4)."""
    delta: datetime.timedelta = _OtherSeconds(seconds=2)

    assert delta == datetime.timedelta(seconds=2)
    assert convert(delta) == 2


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_element_after_a_wait() -> None:
    """Yield the elements of a source that waits before each, in time."""

    async def waiting() -> types.AsyncGenerator[int, None]:
        """Give the event loop a turn before every element."""
        for i in range(3):
            await asyncio.sleep(0)
            yield i

    detector: types.AsyncGenerator[int, None] = (
        python_utils.aio_generator_timeout_detector(waiting(), timeout=60)
    )

    outcome: types.Any = [element async for element in detector]
    assert outcome == [0, 1, 2]


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_asks_the_task_factory() -> None:
    """Make the task of a timed read with the task factory of the loop.

    On Python 3.12 and later only a timeout of zero or below makes a task,
    as ``asyncio.wait_for`` of 4.2.2 did, and a positive one reads in the
    task of the consumer (TIME-R13-01).
    """
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    made: types.List[str] = []
    contexts: types.List[types.Any] = []

    def factory(
        loop: asyncio.AbstractEventLoop,
        coroutine: types.Any,
        **kwargs: types.Any,
    ) -> 'asyncio.Task[types.Any]':
        """Record the name of the coroutine and make a plain task."""
        made.append(type(coroutine).__name__)
        contexts.append(kwargs.get('context'))
        return asyncio.Task(coroutine, loop=loop, **kwargs)

    async def source() -> types.AsyncGenerator[int, None]:
        """Yield two ints."""
        yield 1
        yield 2

    loop.set_task_factory(factory)
    try:
        detector: types.AsyncGenerator[int, None] = (
            python_utils.aio_generator_timeout_detector(source(), timeout=60)
        )
        outcome: types.Any = [element async for element in detector]
        assert outcome == [1, 2]
        if sys.version_info >= (3, 12):
            assert made == []
            detector = python_utils.aio_generator_timeout_detector(
                source(), timeout=-1, on_timeout=None
            )
            outcome = [element async for element in detector]
            assert outcome == []
    finally:
        loop.set_task_factory(None)

    assert made
    # No context is passed, so the task gets a copy of the current one, as
    # the task of `asyncio.wait_for` did (TIME-FINAL-02).
    assert contexts == [None] * len(made)


class _PretendingRemainder(datetime.timedelta):
    """A precision whose reflected ``%`` gives a ``Pretender``."""

    def __rmod__(self, other: object) -> types.Any:
        """Give a value whose ``__class__`` raises."""
        return pretend.value()


class _PretendingDelta(datetime.timedelta):
    """A timedelta whose ``%`` gives a ``Pretender``."""

    def __mod__(self, other: object) -> types.Any:
        """Give a value whose ``__class__`` raises."""
        return pretend.value()


@pytest.mark.parametrize(
    'call',
    [
        lambda: python_utils.timedelta_to_seconds(pretend.value()),
        lambda: python_utils.delta_to_seconds(pretend.value()),
        lambda: python_utils.delta_to_seconds_or_none(pretend.value()),
        lambda: python_utils.format_time(pretend.value()),
        lambda: python_utils.format_time(1, precision=pretend.value()),
        lambda: python_utils.format_time(
            datetime.datetime(2000, 1, 2), precision=_PretendingRemainder(1)
        ),
        lambda: python_utils.format_time(_PretendingDelta(1)),
        lambda: next(
            iter(python_utils.timeout_generator(pretend.value(), iterable=[0]))
        ),
    ],
    ids=[
        'timedelta_to_seconds',
        'delta_to_seconds',
        'delta_to_seconds_or_none',
        'format_time timestamp',
        'format_time precision',
        'format_time datetime remainder',
        'format_time timedelta remainder',
        'timeout_generator',
    ],
)
def test_type_checks_never_ask_for_the_class(
    call: types.Callable[[], object],
) -> None:
    """Refuse a value of another type without asking its ``__class__``."""
    with pytest.raises((TypeError, pretend.ClassAskedError)) as info:
        call()

    if info.type is pretend.ClassAskedError:
        # The `-` of the pure Python `datetime` of PyPy asks the remainder
        # of a subclass, which is subtracted as 4.2.2 subtracted it.
        assert pretend.asked_outside(info, 'python_utils')


@pytest.mark.asyncio
async def test_detector_judges_the_timeout_result_by_its_type() -> None:
    """Never ask the result of ``on_timeout`` for its ``__class__``."""

    async def source() -> types.AsyncGenerator[int, None]:
        """Never yield."""
        await asyncio.Event().wait()
        yield 0

    def on_timeout(*args: object) -> object:
        """Return a value whose ``__class__`` raises."""
        return pretend.value()

    items: types.List[int] = [
        item
        async for item in python_utils.aio_generator_timeout_detector(
            source(), timeout=0.001, on_timeout=on_timeout
        )
    ]

    assert items == []


class _Seconds(float):
    """A float subclass of seconds."""


@pytest.mark.parametrize(
    'timestamp,expected',
    [(True, '0:00:01'), (_Seconds(61.5), '0:01:01'), ('61.5', '0:01:01')],
)
def test_format_time_number_of_another_class(
    timestamp: types.Any, expected: str
) -> None:
    """Format a bool, a float subclass and text as seconds, as 4.2.2 did."""
    assert python_utils.format_time(timestamp) == expected


@pytest.mark.parametrize('base', [int, float])
def test_timeout_generator_compares_classes_by_identity(base: type) -> None:
    """Never ask the metaclass of an argument to compare a class."""
    value: types.Any = pretend.compared(base)(1)
    items: types.List[int] = list(
        python_utils.timeout_generator(
            value, 0.0, iterable=range(2), interval_multiplier=value
        )
    )

    assert items == [0, 1]


@pytest.mark.parametrize(
    'value,expected',
    [
        (
            pretend.scanned(datetime.datetime)(2024, 1, 1, 13, 30),
            '2024-01-01 13:00:00',
        ),
        (
            pretend.scanned(datetime.timedelta)(hours=1, minutes=30),
            '1:00:00',
        ),
    ],
    ids=['datetime', 'timedelta'],
)
def test_format_time_reads_the_subtraction_past_the_metaclass(
    value: datetime.datetime | datetime.timedelta, expected: str
) -> None:
    """Read ``__sub__`` and the bases of a class directly (R13-C)."""
    result: str = python_utils.format_time(value, datetime.timedelta(hours=1))

    assert result == expected


class _Ready:
    """An awaitable that is no coroutine and gives its value at once."""

    def __init__(self, value: int | None) -> None:
        self.value: int | None = value

    def __await__(self) -> types.Generator[None, None, int]:
        """Give the value, or end the source for None."""
        if self.value is None:
            raise StopAsyncIteration
        return asyncio.sleep(0, self.value).__await__()


class _ReadyElements:
    """An async iterator whose elements are awaitables of a given class."""

    def __init__(self, ready: type[_Ready]) -> None:
        self.ready: type[_Ready] = ready
        self.left: list[int] = [1, 2]

    def __aiter__(self) -> '_ReadyElements':
        return self

    def __anext__(self) -> _Ready:
        """Hand over the next element, or the end, as an awaitable."""
        return self.ready(self.left.pop() if self.left else None)


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_element_by_its_type() -> None:
    """Tell a coroutine from another awaitable by its type alone (R13-C).

    ``asyncio.iscoroutine`` hashes the class of the element for its cache,
    and then asks ``collections.abc.Coroutine``, which hashes it again.
    """
    compared: type[_Ready] = pretend.compared(_Ready)
    source: types.Any = _ReadyElements(compared)
    try:
        elements: list[int] = [
            element
            async for element in python_utils.aio_generator_timeout_detector(
                source, timeout=10
            )
        ]
    finally:
        pretend.disarm(compared)

    assert elements == [2, 1]


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_reads_in_the_consumer_task() -> (
    None
):
    """Read with a finite timeout in the task of the consumer on 3.12+.

    ``asyncio.wait_for`` of 4.2.2 awaited the element in the task of the
    consumer under ``asyncio.timeout`` on Python 3.12 and later, and in a
    task of its own before. The detector does the same (TIME-R13-01).
    """

    async def source() -> types.AsyncGenerator[object, None]:
        yield asyncio.current_task()
        await asyncio.sleep(0)
        yield asyncio.current_task()

    consumer: object = asyncio.current_task()
    readers: list[object] = [
        reader
        async for reader in python_utils.aio_generator_timeout_detector(
            source(), timeout=10
        )
    ]

    same: list[bool] = [reader is consumer for reader in readers]
    assert same == [sys.version_info >= (3, 12)] * 2


class _FutureElements:
    """An async iterator whose ``__anext__`` hands over a loop Future.

    The first Future holds 7 when ``resolved`` is set and stays pending
    otherwise. The next one ends the iteration.
    """

    def __init__(self, resolved: bool) -> None:
        self.resolved: bool = resolved
        self.made: list[asyncio.Future[int]] = []

    def __aiter__(self) -> '_FutureElements':
        return self

    def __anext__(self) -> 'asyncio.Future[int]':
        """Hand over the next Future."""
        future: asyncio.Future[int] = (
            asyncio.get_running_loop().create_future()
        )
        if self.made:
            future.set_exception(StopAsyncIteration())
            return future
        if self.resolved:
            future.set_result(7)
        self.made.append(future)
        return future


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_negative_done_future() -> None:
    """Return a Future that is done at once, as ``wait_for`` did.

    A timeout below zero takes the Future itself, and returns its result
    when it is done already (TIME-FINAL-01).
    """
    source: types.Any = _FutureElements(resolved=True)
    reading: types.Any = python_utils.aio_generator_timeout_detector(
        source, timeout=-1
    )

    elements: list[int] = await asyncio.wait_for(
        _collect_ints(reading), timeout=5
    )

    assert elements == [7]


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_negative_pending_future() -> (
    None
):
    """Cancel a pending Future itself, as ``wait_for`` did (TIME-FINAL-01)."""
    source: _FutureElements = _FutureElements(resolved=False)
    # An async iterator, not a generator, as the done test passes it too.
    elements: types.Any = source
    detector: types.Any = python_utils.aio_generator_timeout_detector(
        elements, timeout=-1
    )

    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(_collect_ints(detector), timeout=5)
    assert [future.cancelled() for future in source.made] == [True]


async def _collect_ints(
    detector: types.AsyncIterator[int],
) -> list[int]:
    """Read every element of a detector."""
    return [element async for element in detector]


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_negative_eager_factory() -> None:
    """Give a task made for a timeout below zero a copy of the context.

    ``asyncio.eager_task_factory`` runs the first step of the task as it is
    made, while the consumer still has its own context entered, so that
    context cannot be the one of the task. ``wait_for`` made the task with
    a copy, and the eager task then reads the element at once
    (TIME-FINAL-02). Before 3.12 there is no eager factory, and the task
    is cancelled before its first step.
    """

    async def source() -> types.AsyncGenerator[int, None]:
        yield 1
        yield 2

    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    factory: types.Any = getattr(asyncio, 'eager_task_factory', None)
    loop.set_task_factory(factory)
    try:
        detector: types.AsyncGenerator[int, None] = (
            python_utils.aio_generator_timeout_detector(source(), timeout=-1)
        )
        if factory is None:
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(_collect_ints(detector), timeout=5)
        else:
            elements: list[int] = await asyncio.wait_for(
                _collect_ints(detector), timeout=5
            )
            assert elements == [1, 2]
    finally:
        loop.set_task_factory(None)


class _SlowRequests:
    """An async iterator whose ``__anext__`` takes long to make a request.

    ``__anext__`` moves the clock of the event loop forward by ``setup``
    seconds before it returns, as a slow synchronous preparation would,
    and hands over a loop Future that the loop resolves to 7 in its next
    turn. The next request ends the iteration. The clock is moved instead
    of slept, so no wall-clock time decides the outcome.
    """

    def __init__(self, setup: float) -> None:
        self.setup: float = setup
        self.offset: float = 0.0
        self.requests: int = 0

    def __aiter__(self) -> '_SlowRequests':
        return self

    def time(self, real: types.Callable[[], float]) -> float:
        """Return the time of the loop, moved by every preparation."""
        return real() + self.offset

    def __anext__(self) -> 'asyncio.Future[int]':
        """Prepare for ``setup`` seconds, then hand over the Future."""
        self.offset += self.setup
        self.requests += 1
        loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
        future: asyncio.Future[int] = loop.create_future()
        if self.requests > 1:
            future.set_exception(StopAsyncIteration())
        else:
            loop.call_soon(future.set_result, 7)
        return future


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', ['detector', 'decorator'])
async def test_aio_generator_timeout_detector_times_the_request_only(
    variant: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Start the timeout once ``__anext__`` has returned (TIME-R11-01).

    ``asyncio.wait_for`` of 4.2.2 got the awaitable of ``__anext__`` as
    its argument, so the time ``__anext__`` itself takes to prepare the
    request does not count. Preparing takes 100 seconds on the clock of
    the loop here, the request is then answered in the next turn, and a
    timeout of 60 seconds does not fire.
    """
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    real: types.Callable[[], float] = loop.time
    source: _SlowRequests = _SlowRequests(setup=100)
    monkeypatch.setattr(loop, 'time', lambda: source.time(real))
    elements: types.Any = source

    detector: types.AsyncIterator[int]
    if variant == 'detector':
        detector = python_utils.aio_generator_timeout_detector(
            elements, timeout=60
        )
    else:
        detector = python_utils.aio_generator_timeout_detector_decorator(
            timeout=60
        )(lambda: elements)()

    # Not bounded by `asyncio.wait_for`, whose own timeout the moved clock
    # would fire. The Future is resolved in the next turn of the loop.
    outcome: list[int] = await _collect_ints(detector)
    assert outcome == [7]
    assert source.requests == 2


class _FreshRequests:
    """Hand over a fresh coroutine per request and keep a weak reference.

    A request can hold a large scratch buffer of its own and resolve to a
    small element, so a request kept alive past its element keeps that
    buffer as well.
    """

    def __init__(self) -> None:
        self.requests: list[weakref.ref[types.Any]] = []

    def __aiter__(self) -> '_FreshRequests':
        return self

    def __anext__(self) -> types.Coroutine[types.Any, types.Any, int]:
        """Hand over a coroutine that resolves to the request number."""
        number: int = len(self.requests)

        async def request() -> int:
            return number

        coroutine: types.Coroutine[types.Any, types.Any, int] = request()
        self.requests.append(weakref.ref(coroutine))
        return coroutine


@pytest.mark.asyncio
@pytest.mark.parametrize('timeout', [None, 60])
@pytest.mark.parametrize('variant', ['detector', 'decorator'])
async def test_aio_generator_timeout_detector_releases_a_done_request(
    variant: str, timeout: types.Optional[int]
) -> None:
    """Drop a request once its element is in, before yielding it.

    The detector stays suspended after the first element, as it does
    while the consumer works on that element or keeps the detector after
    a ``break``. ``asyncio.wait_for`` of 4.2.2 let go of the request
    before the element was yielded, so the detector holds no reference
    to it then (TIME-G11-01).
    """
    source: _FreshRequests = _FreshRequests()
    elements: types.Any = source

    detector: types.AsyncGenerator[int, None]
    if variant == 'detector':
        detector = python_utils.aio_generator_timeout_detector(
            elements, timeout=timeout
        )
    else:
        detector = python_utils.aio_generator_timeout_detector_decorator(
            timeout=timeout
        )(lambda: elements)()

    try:
        first: int = await asyncio.wait_for(detector.__anext__(), 10)
        assert first == 0
        gc.collect()
        assert [request() for request in source.requests] == [None]
    finally:
        await detector.aclose()


class _NanoStamp(datetime.datetime):
    """A datetime that keeps nanoseconds, as ``pandas.Timestamp`` does.

    Its own ``-`` counts an aware value in absolute time, keeps the
    nanoseconds and makes one of the class. Its ``replace`` keeps them as
    well, and its text shows them, all as ``pandas.Timestamp`` does.
    """

    #: The nanoseconds past the microsecond, which the fields do not hold.
    nanosecond: int = 0

    @classmethod
    def of(cls, value: datetime.datetime, nanosecond: int) -> '_NanoStamp':
        """Make one with the fields of ``value`` and ``nanosecond``."""
        stamp: _NanoStamp = cls(
            value.year,
            value.month,
            value.day,
            value.hour,
            value.minute,
            value.second,
            value.microsecond,
            value.tzinfo,
            fold=value.fold,
        )
        stamp.nanosecond = nanosecond
        return stamp

    def _plain(self) -> datetime.datetime:
        """Return the plain datetime of the same fields."""
        return datetime.datetime(
            self.year,
            self.month,
            self.day,
            self.hour,
            self.minute,
            self.second,
            self.microsecond,
            self.tzinfo,
            fold=self.fold,
        )

    def __sub__(self, other: types.Any) -> types.Any:
        """Subtract a timedelta in absolute time, keeping the nanoseconds."""
        if not isinstance(other, datetime.timedelta):
            return NotImplemented
        plain: datetime.datetime = self._plain()
        moved: datetime.datetime
        if plain.tzinfo is None:
            moved = plain - other
        else:
            in_utc: datetime.datetime = plain.astimezone(datetime.timezone.utc)
            moved = (in_utc - other).astimezone(plain.tzinfo)
        return _NanoStamp.of(moved, self.nanosecond)

    def replace(self, *args: types.Any, **kwargs: types.Any) -> types.Any:
        """Replace on the plain datetime, keeping the nanoseconds."""
        plain: datetime.datetime = self._plain().replace(*args, **kwargs)
        return _NanoStamp.of(plain, self.nanosecond)

    def __str__(self) -> str:
        """Show the nanoseconds after the microseconds, if there are any."""
        if not self.nanosecond:
            return str(self._plain())
        text: str = self._plain().isoformat(sep=' ', timespec='microseconds')
        return f'{text[:26]}{self.nanosecond:03d}{text[26:]}'


@pytest.mark.parametrize(
    'value,precision,expected',
    [
        (
            _NanoStamp.of(
                datetime.datetime(2024, 6, 15, 13, 45, 30, 123456), 789
            ),
            datetime.timedelta(seconds=1),
            '2024-06-15 13:45:30',
        ),
        (
            _NanoStamp.of(
                datetime.datetime(2024, 6, 15, 13, 45, 30, 123456), 789
            ),
            datetime.timedelta(hours=1),
            '2024-06-15 13:00:00',
        ),
        (
            _NanoStamp.of(
                datetime.datetime(
                    2024, 6, 15, 13, 45, 30, tzinfo=datetime.timezone.utc
                ),
                789,
            ),
            datetime.timedelta(seconds=1),
            '2024-06-15 13:45:30+00:00',
        ),
        (
            _NanoStamp.of(
                datetime.datetime(
                    2024, 3, 31, 3, 30, tzinfo=_AmsterdamSpring2024()
                ),
                0,
            ),
            datetime.timedelta(days=1),
            '2024-03-31 00:00:00+02:00',
        ),
        (
            _NanoStamp.of(
                datetime.datetime(
                    2024, 3, 31, 3, 30, tzinfo=_AmsterdamSpring2024()
                ),
                0,
            ),
            datetime.timedelta(hours=2),
            '2024-03-31 02:00:00+02:00',
        ),
    ],
    ids=[
        'nanoseconds',
        'nanoseconds_hour',
        'nanoseconds_utc',
        'dst_day',
        'dst_gap',
    ],
)
def test_format_time_writes_the_truncated_wall_clock_of_a_subclass(
    value: datetime.datetime, precision: datetime.timedelta, expected: str
) -> None:
    """Write the truncated wall clock of a ``pandas.Timestamp`` (TIME-R10-01).

    The own ``-`` of the subclass is still called, so an error of it is
    raised, but the result is written from the truncated wall clock with
    the offset of the input. The nanoseconds the subclass keeps past the
    fields fall away, as in 4.2.2, and its count in absolute time no
    longer moves the result across the transition of 31 March, which put
    3.5 hours before 03:30 on the day before.
    """
    assert python_utils.format_time(value, precision) == expected


class _GivesItsLeft:
    """A remainder that is no timedelta: subtracted, it gives the left side."""

    def __rsub__(self, other: types.Any) -> types.Any:
        """Return a copy of the value it is subtracted from."""
        return other.replace()


class _RemainderOfNoDelta(datetime.timedelta):
    """A precision whose reflected ``%`` gives no timedelta."""

    def __rmod__(self, other: types.Any) -> types.Any:
        """Return a ``_GivesItsLeft``."""
        return _GivesItsLeft()


class _RemainderBelowZero(datetime.timedelta):
    """A precision whose reflected ``%`` gives a negative remainder."""

    def __rmod__(self, other: types.Any) -> types.Any:
        """Return five seconds below zero, which no plain ``%`` gives."""
        return datetime.timedelta(seconds=-5)


@pytest.mark.parametrize(
    'precision,expected',
    [
        (_RemainderOfNoDelta(seconds=1), '2024-06-15 13:45:30.123456789'),
        (_RemainderBelowZero(seconds=1), '2024-06-15 13:45:35.123456789'),
    ],
    ids=['no_timedelta', 'below_zero'],
)
def test_format_time_leaves_an_odd_remainder_to_the_subclass(
    precision: datetime.timedelta, expected: str
) -> None:
    """Keep the result of the subclass where no wall clock is truncated.

    A remainder that is no timedelta, or one below zero, truncates no wall
    clock, so the result of the own ``-`` of the subclass stays, with what
    it keeps past the fields (TIME-R10-01).
    """
    value: datetime.datetime = _NanoStamp.of(
        datetime.datetime(2024, 6, 15, 13, 45, 30, 123456), 789
    )

    assert python_utils.format_time(value, precision) == expected


class _PlainAbsoluteStamp(datetime.datetime):
    """A datetime whose own ``-`` counts in absolute time, as a plain one."""

    def __sub__(self, other: types.Any) -> types.Any:
        """Subtract a timedelta in UTC and return a plain datetime."""
        plain: datetime.datetime = datetime.datetime(
            self.year,
            self.month,
            self.day,
            self.hour,
            self.minute,
            tzinfo=self.tzinfo,
            fold=self.fold,
        )
        in_utc: datetime.datetime = plain.astimezone(datetime.timezone.utc)
        moved: datetime.datetime = (in_utc - other).astimezone(plain.tzinfo)
        return moved


def test_format_time_writes_the_wall_clock_over_a_plain_result() -> None:
    """Write the truncated wall clock over a plain result too (TIME-R10-01).

    The own ``-`` of the subclass gives a plain datetime, counted in
    absolute time, so 3.5 hours before 03:30 on 31 March is 23:00 the day
    before. The truncated wall clock is midnight on 31 March.
    """
    value: datetime.datetime = _PlainAbsoluteStamp(
        2024, 3, 31, 3, 30, tzinfo=_AmsterdamSpring2024()
    )

    result: str = python_utils.format_time(value, datetime.timedelta(days=1))

    assert result == '2024-03-31 00:00:00+02:00'


class _NotATime(datetime.datetime):
    """A datetime that stands for no time, as ``pandas.NaT`` does.

    Its fields say 0001-01-01, and its ``-`` and ``replace`` give itself.
    """

    def __sub__(self, other: types.Any) -> types.Any:
        """Give itself back."""
        return self

    def replace(self, *args: types.Any, **kwargs: types.Any) -> types.Any:
        """Give itself back."""
        return self

    def __str__(self) -> str:
        """Write no time."""
        return 'NaT'


@pytest.mark.parametrize(
    'precision',
    [datetime.timedelta(seconds=1), datetime.timedelta(days=7)],
    ids=['second', 'week'],
)
def test_format_time_keeps_a_subclass_that_gives_itself_back(
    precision: datetime.timedelta,
) -> None:
    """Write ``NaT`` for a stand-in of ``pandas.NaT`` (TIME-R10-01).

    Its ``-`` gives the input itself, which is no wall clock, so the
    fields it stores are not written as the date 0001-01-01.
    """
    value: datetime.datetime = _NotATime(1, 1, 1)

    assert python_utils.format_time(value, precision) == 'NaT'


class _UnprintableText(str):
    """Text whose ``repr`` raises."""

    def __repr__(self) -> str:
        """Refuse to be written."""
        raise RuntimeError('repr called')


class _FloatText(str):
    """Text that converts itself to a number of its own."""

    def __float__(self) -> float:
        """Give two seconds, whatever the text says."""
        return 2.0


#: The calls of ``__len__`` of ``_MeasuredText`` so far.
_MEASURED: types.List[str] = []


class _MeasuredText(str):
    """Text whose ``__len__`` records the call and raises."""

    def __len__(self) -> int:
        """Record the call and refuse to measure."""
        _MEASURED.append('len')
        raise RuntimeError('len called')


def test_format_time_copies_text_without_its_length() -> None:
    """Copy the text of a ``str`` subclass by slicing (TIME-R20-03).

    ``str.__str__`` of PyPy asks a subclass for its ``__len__``, which can
    raise in place of the ``ValueError`` of text that is no number. The
    copy runs no method of the subclass on any interpreter.
    """
    _MEASURED.clear()
    with pytest.raises(ValueError, match='could not convert string'):
        python_utils.format_time(_MeasuredText('invalid'))
    seconds: str = python_utils.format_time(_MeasuredText('1.5'))

    assert seconds == '0:00:01'
    assert _MEASURED == []


def test_format_time_reads_text_of_a_str_subclass_as_plain_text() -> None:
    """Parse the text of a ``str`` subclass, not the subclass (TIME-R10-05).

    The error of text that is no number is the ``ValueError`` of the plain
    text, and the ``repr`` of the subclass is never asked for it. A
    subclass with a ``__float__`` of its own is still converted by it, as
    in 4.2.2.
    """
    with pytest.raises(ValueError, match='could not convert string'):
        python_utils.format_time(_UnprintableText('invalid'))

    assert python_utils.format_time(_UnprintableText('1.5')) == '0:00:01'
    assert python_utils.format_time(_FloatText('invalid')) == '0:00:02'


class _OffsetOnTheHour(datetime.tzinfo):
    """A zone with an offset on the hour only, and none at other times."""

    def utcoffset(
        self, dt: types.Optional[datetime.datetime]
    ) -> types.Optional[datetime.timedelta]:
        """Tell one hour on the hour, and no offset otherwise."""
        if dt is not None and dt.minute == 0:
            return datetime.timedelta(hours=1)
        return None

    def dst(
        self, dt: types.Optional[datetime.datetime]
    ) -> types.Optional[datetime.timedelta]:
        """Tell nothing about daylight saving time."""
        return None

    def tzname(
        self, dt: types.Optional[datetime.datetime]
    ) -> types.Optional[str]:
        """Tell no name."""
        return None


class _PlainSubclass(datetime.datetime):
    """A datetime subclass with the arithmetic of the base class."""


class _OwnSubtraction(datetime.datetime):
    """A datetime subclass with a subtraction of its own."""

    def __sub__(self, other: types.Any) -> types.Any:
        """Subtract as the base class does, as a method of this class."""
        return datetime.datetime.__sub__(
            self, types.cast(datetime.timedelta, other)
        )


@pytest.mark.parametrize(
    'cls',
    [datetime.datetime, _PlainSubclass, _OwnSubtraction],
    ids=['plain', 'subclass', 'own_subtraction'],
)
def test_format_time_writes_no_offset_for_an_offsetless_input(
    cls: types.Type[datetime.datetime],
) -> None:
    """Write no offset for an input without one (TIME-FINAL-03).

    The zone of the input has no offset at 03:45, but one at 03:00, where
    the truncation lands. The input is written without an offset, so the
    result is as well.
    """
    value: datetime.datetime = cls(
        2000, 1, 2, 3, 45, tzinfo=_OffsetOnTheHour()
    )
    hour: datetime.timedelta = datetime.timedelta(hours=1)

    assert python_utils.format_time(value, hour) == '2000-01-02 03:00:00'


#: A loop Future that cannot be hashed.
_UnhashableFuture: type = type(
    '_UnhashableFuture', (asyncio.Future,), {'__hash__': None}
)


class _UnhashableElements:
    """An async iterator whose ``__anext__`` hands over unhashable Futures.

    The first Future holds 7 when ``resolved`` is set and stays pending
    otherwise. The next one ends the iteration.
    """

    def __init__(self, resolved: bool) -> None:
        self.resolved: bool = resolved
        self.made: list[types.Any] = []

    def __aiter__(self) -> '_UnhashableElements':
        return self

    def __anext__(self) -> types.Any:
        """Hand over the next Future."""
        future: types.Any = _UnhashableFuture(loop=asyncio.get_running_loop())
        if self.made:
            future.set_exception(StopAsyncIteration())
            return future
        if self.resolved:
            future.set_result(7)
        self.made.append(future)
        return future


@pytest.mark.asyncio
@pytest.mark.parametrize('timeout', [-1, 0.01], ids=['negative', 'positive'])
async def test_aio_generator_timeout_detector_unhashable_future(
    timeout: float,
) -> None:
    """Wait for and cancel a Future that cannot be hashed (TIME-R10-02).

    ``asyncio.wait_for`` of 4.2.2 waited for such a Future itself and never
    hashed it. A done one gives its result, a pending one is cancelled and
    the timeout raised, for a timeout below zero and, in the task of its
    own before 3.12, for a positive one.
    """
    done: types.Any = _UnhashableElements(resolved=True)
    elements: list[int] = await asyncio.wait_for(
        _collect_ints(
            python_utils.aio_generator_timeout_detector(done, timeout=timeout)
        ),
        timeout=5,
    )
    pending: types.Any = _UnhashableElements(resolved=False)
    detector: types.Any = python_utils.aio_generator_timeout_detector(
        pending, timeout=timeout
    )

    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(_collect_ints(detector), timeout=5)
    assert elements == [7]
    assert [future.cancelled() for future in pending.made] == [True]


class _IntElements:
    """An async iterator whose ``__anext__`` hands over a plain int."""

    def __aiter__(self) -> '_IntElements':
        return self

    def __anext__(self) -> types.Any:
        """Hand over something that cannot be awaited."""
        return 7


@pytest.mark.asyncio
@pytest.mark.parametrize('timeout', [-1, 10], ids=['negative', 'positive'])
async def test_aio_generator_timeout_detector_refuses_a_non_awaitable(
    timeout: float,
) -> None:
    """Raise ``TypeError`` for a request that cannot be awaited.

    ``asyncio.wait_for`` of 4.2.2 refused it with ``TypeError``, and the
    detector does the same instead of a timeout: ``on_timeout`` is never
    called for it (TIME-R11-03).
    """
    timeouts: list[object] = []

    def on_timeout(*args: object) -> None:
        timeouts.append(args)

    detector: types.Any = python_utils.aio_generator_timeout_detector(
        _as_any(_IntElements()), timeout=timeout, on_timeout=on_timeout
    )

    with pytest.raises(TypeError):
        await asyncio.wait_for(_collect_ints(detector), timeout=5)
    assert timeouts == []


class _DisabledAwaitable:
    """A request that awaits, before its subclass disables ``__await__``."""

    def __await__(self) -> types.Generator[None, None, int]:
        """Give 1."""
        yield None
        return 1


#: A request whose class sets ``__await__`` to None, made by ``type``
#: because a class statement may not give a method another type.
_NoLongerAwaitable: type = type(
    '_NoLongerAwaitable', (_DisabledAwaitable,), {'__await__': None}
)


def _as_any(value: object) -> types.Any:
    """Give a value as ``Any``, for an argument of a looser kind."""
    return value


@pytest.mark.asyncio
@pytest.mark.parametrize('timeout', [-1, 10], ids=['negative', 'positive'])
async def test_aio_generator_timeout_detector_reads_generator_coroutines(
    timeout: float,
) -> None:
    """Await a generator-based coroutine and a custom awaitable as before.

    Neither has a class that ``asyncio.iscoroutine`` knows on every
    version, and both can be awaited, so neither is refused
    (TIME-R11-03).
    """

    @types_module.coroutine
    def generator_based() -> types.Generator[None, None, int]:
        yield None
        return 1

    class Awaitable:
        def __await__(self) -> types.Generator[None, None, int]:
            yield None
            return 2

    class Elements:
        def __init__(self) -> None:
            self.requests: list[types.Any] = [generator_based(), Awaitable()]

        def __aiter__(self) -> 'Elements':
            return self

        def __anext__(self) -> types.Any:
            if not self.requests:
                raise StopAsyncIteration
            return self.requests.pop(0)

    detector: types.Any = python_utils.aio_generator_timeout_detector(
        _as_any(Elements()), timeout=timeout, on_timeout=None
    )

    elements: list[int] = await asyncio.wait_for(
        _collect_ints(detector), timeout=5
    )

    assert elements == ([] if timeout < 0 else [1, 2])


@pytest.mark.asyncio
@pytest.mark.parametrize('timeout', [-1, 10], ids=['negative', 'positive'])
async def test_aio_generator_timeout_detector_refuses_a_disabled_await(
    timeout: float,
) -> None:
    """Raise ``TypeError`` for a request whose ``__await__`` is None.

    Its class shadows the ``__await__`` of its base with None, which makes
    it no awaitable, so the detector refuses it as ``asyncio.ensure_future``
    did, and ``on_timeout`` is never called (TIME-R20-06).
    """
    timeouts: list[object] = []

    def on_timeout(*args: object) -> None:
        timeouts.append(args)

    detector: types.Any = python_utils.aio_generator_timeout_detector(
        _as_any(_OneFutureElements(_NoLongerAwaitable())),
        timeout=timeout,
        on_timeout=on_timeout,
    )

    with pytest.raises(TypeError):
        await asyncio.wait_for(_collect_ints(detector), timeout=5)
    assert timeouts == []


#: The pure Python Future of asyncio, which is no ``asyncio.Future``.
_PY_FUTURE: types.Any = vars(asyncio.futures)['_PyFuture']


class _DuckFuture:
    """Only what ``asyncio.isfuture`` asks for, and a done result of 7."""

    _asyncio_future_blocking: bool = False

    def done(self) -> bool:
        """Tell that the result is there."""
        return True

    def result(self) -> int:
        """Give the result."""
        return 7

    def get_loop(self) -> asyncio.AbstractEventLoop:
        """Give the running loop, which ``ensure_future`` asked before 3.12."""
        return asyncio.get_running_loop()


class _OneFutureElements:
    """An async iterator whose ``__anext__`` hands over one future-like."""

    def __init__(self, future: object) -> None:
        self.future: object = future
        self.taken: bool = False

    def __aiter__(self) -> '_OneFutureElements':
        return self

    def __anext__(self) -> types.Any:
        """Hand over the future once, then end."""
        if self.taken:
            raise StopAsyncIteration
        self.taken = True
        return self.future


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['python_future', 'duck'])
async def test_aio_generator_timeout_detector_takes_a_future_like_as_is(
    kind: str,
) -> None:
    """Wait for a future that is no ``asyncio.Future`` itself (TIME-R14-30).

    ``asyncio.ensure_future`` handed such a future to ``wait_for`` of 4.2.2
    as it was, as ``asyncio.isfuture`` tells it. The detector tells it by
    the ``_asyncio_future_blocking`` its class defines, without asking the
    future, so a done one gives its result at a negative timeout.
    """
    future: types.Any
    if kind == 'duck':
        future = _DuckFuture()
    else:
        future = _PY_FUTURE(loop=asyncio.get_running_loop())
        future.set_result(7)
    detector: types.Any = python_utils.aio_generator_timeout_detector(
        _as_any(_OneFutureElements(future)), timeout=-1
    )

    elements: list[int] = await asyncio.wait_for(
        _collect_ints(detector), timeout=5
    )

    assert elements == [7]


class _OptedOutFuture:
    """An awaitable of 3 whose instance opts out of its class's marker."""

    _asyncio_future_blocking: types.Optional[bool] = False

    def __init__(self) -> None:
        self._asyncio_future_blocking = None

    def __await__(self) -> types.Generator[None, None, int]:
        """Give 3."""
        yield None
        return 3


class _OptedInFuture:
    """A done future of 7 whose instance sets the marker its class lacks."""

    _asyncio_future_blocking: types.Optional[bool] = None

    def __init__(self) -> None:
        self._asyncio_future_blocking = False

    def done(self) -> bool:
        """Tell that the result is there."""
        return True

    def result(self) -> int:
        """Give the result."""
        return 7

    def get_loop(self) -> asyncio.AbstractEventLoop:
        """Give the running loop."""
        return asyncio.get_running_loop()


@pytest.mark.asyncio
@pytest.mark.parametrize('timeout', [-1, 10], ids=['negative', 'positive'])
async def test_aio_generator_timeout_detector_instance_marker(
    timeout: float,
) -> None:
    """Tell a future by the marker its instance holds (TIME-R20-05).

    ``asyncio.isfuture`` reads ``_asyncio_future_blocking`` from the value:
    None opts an awaitable out of the marker of its class, and a value
    other than None makes a future of an instance whose class holds None.
    The awaitable is awaited, and the future gives its result.
    """
    detector: types.Any = python_utils.aio_generator_timeout_detector(
        _as_any(_OneFutureElements(_OptedOutFuture())), timeout=timeout
    )
    if timeout < 0:
        # A request that is no future is cancelled at once.
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(_collect_ints(detector), timeout=5)
    else:
        awaited: list[int] = await asyncio.wait_for(
            _collect_ints(detector), timeout=5
        )
        assert awaited == [3]
    future_detector: types.Any = python_utils.aio_generator_timeout_detector(
        _as_any(_OneFutureElements(_OptedInFuture())), timeout=-1
    )

    elements: list[int] = await asyncio.wait_for(
        _collect_ints(future_detector), timeout=5
    )

    assert elements == [7]


class _SlotFuture:
    """A done future of 7 that keeps its marker in a slot."""

    __slots__ = ('_asyncio_future_blocking',)

    def __init__(self, marked: bool) -> None:
        if marked:
            self._asyncio_future_blocking = False

    def done(self) -> bool:
        """Tell that the result is there."""
        return True

    def result(self) -> int:
        """Give the result."""
        return 7

    def get_loop(self) -> asyncio.AbstractEventLoop:
        """Give the running loop."""
        return asyncio.get_running_loop()

    def __await__(self) -> types.Generator[None, None, int]:
        """Give 3, as an awaitable."""
        yield None
        return 3


class _SlottedClassFuture:
    """A done future of 7 whose class gives the marker, without a dict."""

    __slots__ = ()
    _asyncio_future_blocking: bool = False

    def done(self) -> bool:
        """Tell that the result is there."""
        return True

    def result(self) -> int:
        """Give the result."""
        return 7

    def get_loop(self) -> asyncio.AbstractEventLoop:
        """Give the running loop."""
        return asyncio.get_running_loop()


class _NoneMarker:
    """A descriptor that gives None as the marker of an instance."""

    def __get__(self, instance: object, owner: object = None) -> None:
        """Opt the instance out, as ``asyncio.isfuture`` reads it."""


class _DescribedMarkerFuture:
    """A done future of 7, or an awaitable of 3, by its marker."""

    _asyncio_future_blocking: types.Any = _NoneMarker()

    def __init__(self, stored: bool) -> None:
        if stored:
            vars(self)['_asyncio_future_blocking'] = False

    def done(self) -> bool:
        """Tell that the result is there."""
        return True

    def result(self) -> int:
        """Give the result."""
        return 7

    def get_loop(self) -> asyncio.AbstractEventLoop:
        """Give the running loop."""
        return asyncio.get_running_loop()

    def __await__(self) -> types.Generator[None, None, int]:
        """Give 3, as an awaitable."""
        yield None
        return 3


class _FalseMarker:
    """A descriptor that gives False as the marker of an instance."""

    def __get__(self, instance: object, owner: object = None) -> bool:
        """Opt the instance in, as ``asyncio.isfuture`` reads it."""
        return False


class _FalseMarkerFuture(_DescribedMarkerFuture):
    """A done future of 7 whose descriptor gives the marker False."""

    _asyncio_future_blocking: types.Any = _FalseMarker()


class _ClassRefusingMarker:
    """A descriptor that refuses the class and gives an instance False."""

    def __get__(self, instance: object, owner: object = None) -> bool:
        """Raise for the class, as ``hasattr`` of ``asyncio.isfuture`` asks."""
        if instance is None:
            raise AttributeError('_asyncio_future_blocking')
        return False


class _ClassRefusingMarkerFuture(_DescribedMarkerFuture):
    """An awaitable of 3 whose class has no marker by ``hasattr``."""

    _asyncio_future_blocking: types.Any = _ClassRefusingMarker()


class _PropertyMarkerFuture:
    """A done future of 7 whose marker is a property that gives False."""

    @property
    def _asyncio_future_blocking(self) -> bool:
        """Claim to be a future."""
        return False

    def done(self) -> bool:
        """Tell that the result is there."""
        return True

    def result(self) -> int:
        """Give the result."""
        return 7

    def get_loop(self) -> asyncio.AbstractEventLoop:
        """Give the running loop."""
        return asyncio.get_running_loop()


class _PropertyMarker:
    """An awaitable whose marker is a property that gives None."""

    @property
    def _asyncio_future_blocking(self) -> None:
        """Opt out, as ``asyncio.isfuture`` reads it."""

    def __await__(self) -> types.Generator[None, None, int]:
        """Give 3."""
        yield None
        return 3


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('request_', 'future'),
    [
        (lambda: _SlotFuture(marked=True), True),
        (lambda: _SlotFuture(marked=False), False),
        (_SlottedClassFuture, True),
        (_PropertyMarker, False),
        (lambda: _DescribedMarkerFuture(stored=False), False),
        (lambda: _DescribedMarkerFuture(stored=True), True),
        (lambda: _FalseMarkerFuture(stored=False), True),
        (_PropertyMarkerFuture, True),
        (lambda: _ClassRefusingMarkerFuture(stored=False), False),
    ],
    ids=[
        'slot',
        'empty_slot',
        'no_dict',
        'property',
        'descriptor',
        'stored_over_descriptor',
        'descriptor_false',
        'property_false',
        'descriptor_refuses_class',
    ],
)
async def test_aio_generator_timeout_detector_reads_a_stored_marker(
    request_: types.Callable[[], object], future: bool
) -> None:
    """Read the marker of a slot, a class and a descriptor.

    A marker in a slot is read by the slot, an empty slot is no marker, a
    marker of a class whose instances have no ``__dict__`` is the one of
    the class (TIME-R20-05), and a descriptor or a property gives the
    marker, as ``asyncio.isfuture`` reads it: None is no future and False
    is one (TIME-R22-01), and a descriptor that refuses the class makes
    no future (TIME-R23-01). A future gives its result at a negative
    timeout, and anything else is cancelled at once.
    """
    detector: types.Any = python_utils.aio_generator_timeout_detector(
        _as_any(_OneFutureElements(request_())), timeout=-1
    )
    if future:
        elements: list[int] = await asyncio.wait_for(
            _collect_ints(detector), timeout=5
        )
        assert elements == [7]
    else:
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(_collect_ints(detector), timeout=5)


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_cancels_pending_py_future() -> (
    None
):
    """Cancel a pending pure Python Future itself (TIME-R14-30)."""
    future: types.Any = _PY_FUTURE(loop=asyncio.get_running_loop())
    detector: types.Any = python_utils.aio_generator_timeout_detector(
        _as_any(_OneFutureElements(future)), timeout=-1
    )

    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(_collect_ints(detector), timeout=5)
    assert future.cancelled()


@pytest.mark.asyncio
@pytest.mark.parametrize('timeout', [-1, 10], ids=['negative', 'positive'])
async def test_aio_generator_timeout_detector_refuses_a_future_of_another_loop(
    timeout: float,
) -> None:
    """Refuse a Future of another loop and leave it alone (TIME-R11-02).

    ``asyncio.ensure_future`` refused it for ``wait_for`` of 4.2.2 with
    ``ValueError`` and never cancelled it. The detector does the same where
    it waits in a task of its own. On 3.12 and later a positive timeout
    awaits it in the task of the consumer, which raises the
    ``RuntimeError`` of asyncio, as ``wait_for`` did there.
    """
    other: asyncio.AbstractEventLoop = asyncio.new_event_loop()
    try:
        future: asyncio.Future[int] = other.create_future()
        detector: types.Any = python_utils.aio_generator_timeout_detector(
            _as_any(_OneFutureElements(future)), timeout=timeout
        )
        error: type[Exception] = (
            RuntimeError
            if timeout > 0 and sys.version_info >= (3, 12)
            else ValueError
        )

        with pytest.raises(error):
            await asyncio.wait_for(_collect_ints(detector), timeout=5)
        assert not future.done()
    finally:
        other.close()


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_done_foreign_future() -> None:
    """Give the result of a done Future of another loop from 3.12 on.

    ``asyncio.wait_for`` of 3.12 and later gave the result of a done
    future at a negative timeout, whatever its loop, where before 3.12
    ``asyncio.ensure_future`` refused it with ``ValueError``
    (TIME-R20-04).
    """
    other: asyncio.AbstractEventLoop = asyncio.new_event_loop()
    try:
        future: asyncio.Future[int] = other.create_future()
        future.set_result(7)
        detector: types.Any = python_utils.aio_generator_timeout_detector(
            _as_any(_OneFutureElements(future)), timeout=-1
        )
        if sys.version_info >= (3, 12):
            elements: list[int] = await asyncio.wait_for(
                _collect_ints(detector), timeout=5
            )
            assert elements == [7]
        else:
            with pytest.raises(ValueError, match='different loop'):
                await asyncio.wait_for(_collect_ints(detector), timeout=5)
    finally:
        other.close()


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_foreign_py_future() -> None:
    """Refuse a pending pure Python Future of another loop (TIME-R20-04).

    It is told by its marker, not as an ``asyncio.Future``, and the loop
    it belongs to is checked all the same, before it is cancelled.
    """
    other: asyncio.AbstractEventLoop = asyncio.new_event_loop()
    try:
        future: types.Any = _PY_FUTURE(loop=other)
        detector: types.Any = python_utils.aio_generator_timeout_detector(
            _as_any(_OneFutureElements(future)), timeout=-1
        )

        with pytest.raises(ValueError, match='different loop'):
            await asyncio.wait_for(_collect_ints(detector), timeout=5)
        assert not future.done()
    finally:
        other.close()


class _LoopAttributeFuture:
    """A done future of 7 that has a ``_loop`` and no ``get_loop``."""

    _asyncio_future_blocking: bool = False

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop: asyncio.AbstractEventLoop = loop

    def done(self) -> bool:
        """Tell that the result is there."""
        return True

    def result(self) -> int:
        """Give the result."""
        return 7


@pytest.mark.asyncio
async def test_aio_generator_timeout_detector_loop_attribute() -> None:
    """Read the loop of a future without ``get_loop`` from ``_loop``.

    ``asyncio.ensure_future`` fell back to ``_loop`` before 3.12, as the
    detector does (TIME-R20-04).
    """
    future: _LoopAttributeFuture = _LoopAttributeFuture(
        asyncio.get_running_loop()
    )
    detector: types.Any = python_utils.aio_generator_timeout_detector(
        _as_any(_OneFutureElements(future)), timeout=-1
    )

    elements: list[int] = await asyncio.wait_for(
        _collect_ints(detector), timeout=5
    )

    assert elements == [7]


class _Element:
    """An element that a weak reference can follow."""


class _FreshElements:
    """Hand over a fresh element per request and keep a weak reference."""

    def __init__(self) -> None:
        self.elements: list[weakref.ref[_Element]] = []

    def __aiter__(self) -> '_FreshElements':
        return self

    def __anext__(self) -> types.Coroutine[types.Any, types.Any, _Element]:
        """Hand over a coroutine that resolves to a new element."""

        async def request() -> _Element:
            element: _Element = _Element()
            self.elements.append(weakref.ref(element))
            return element

        return request()


@pytest.mark.asyncio
@pytest.mark.parametrize('timeout', [None, 60])
@pytest.mark.parametrize('variant', ['detector', 'decorator'])
async def test_aio_generator_timeout_detector_keeps_no_yielded_element(
    variant: str, timeout: types.Optional[int]
) -> None:
    """Keep no reference to an element once it is yielded.

    The detector stays suspended after the first element, as it does
    while the consumer works on that element or keeps the detector after
    a ``break``. ``yield await asyncio.wait_for(...)`` of 4.2.2 kept no
    reference to the element then, so one that the consumer lets go of is
    freed (TIME-G12-ELEMENT).
    """
    source: _FreshElements = _FreshElements()
    elements: types.Any = source

    detector: types.AsyncGenerator[_Element, None]
    if variant == 'detector':
        detector = python_utils.aio_generator_timeout_detector(
            elements, timeout=timeout
        )
    else:
        detector = python_utils.aio_generator_timeout_detector_decorator(
            timeout=timeout
        )(lambda: elements)()

    try:
        # Read in a coroutine of its own, so the frame of the test never
        # holds the element: PyPy can keep a value in a frame after it was
        # moved on from.
        kind: type = await asyncio.wait_for(_type_of_next(detector), 10)
        assert kind is _Element
        gc.collect()
        assert [element() for element in source.elements] == [None]
    finally:
        await detector.aclose()


async def _type_of_next(iterator: types.AsyncIterator[object]) -> type:
    """Read the next element and give only its type."""
    return type(await iterator.__anext__())


class _LoudInt(int):
    """An int whose own conversions claim another number."""

    def __float__(self) -> float:
        """Claim 99."""
        return 99.0

    def __index__(self) -> int:
        """Claim 99."""
        return 99


class _LoudFloat(float):
    """A float whose own conversion claims another number."""

    def __float__(self) -> float:
        """Claim 99."""
        return 99.0


@pytest.mark.parametrize(
    ('value', 'expected'),
    [
        (3, 3.0),
        (2.5, 2.5),
        (True, 1.0),
        (_LoudInt(3), 3.0),
        (_LoudFloat(2.5), 2.5),
        (_LoudInt(10**400), float('inf')),
        (-(10**400), float('-inf')),
        (fractions.Fraction(3, 4), 0.75),
    ],
    ids=[
        'int',
        'float',
        'bool',
        'int_subclass',
        'float_subclass',
        'int_subclass_overflow',
        'int_overflow',
        'fraction',
    ],
)
def test_saturating_float_reads_the_stored_value(
    value: object, expected: float
) -> None:
    """Read a plain number at once and a subclass by what it stores.

    The fast path for an exact int or float (TIME-R13-PERF-01) leaves a
    bool and a subclass to the snapshot, so the own ``__float__`` and
    ``__index__`` of a subclass are not asked, as before.
    """
    result: float = _durations.saturating_float(value)

    assert result == expected
    assert type(result) is float


def test_time_imports_while_datetime_is_replaced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Import the module while ``datetime.datetime`` is a subclass.

    ``freezegun.freeze_time`` puts subclasses in the ``datetime`` module
    whose own namespace holds no field, and progressbar2 imports
    ``python_utils.time`` inside it. The descriptor of ``tzinfo`` comes
    from the class that defines it (TIME-R13-FG-01).
    """
    real_datetime: type[datetime.datetime] = datetime.datetime
    frozen_date, frozen_datetime = frozen_classes.classes()
    monkeypatch.setattr(datetime, 'datetime', frozen_datetime)
    monkeypatch.setattr(datetime, 'date', frozen_date)
    path: str | None = vars(python_utils.time)['__file__']
    assert path is not None
    spec: types.Any = importlib.util.spec_from_file_location(
        'python_utils._time_while_frozen', path
    )
    module: types.Any = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    frozen: datetime.datetime = frozen_datetime(2001, 2, 3, 4, 5, 6)
    aware: datetime.datetime = real_datetime(
        2000, 1, 2, 3, 4, 5, tzinfo=datetime.timezone.utc
    )

    formatted: str = module.format_time(frozen)
    hours: str = module.format_time(frozen, datetime.timedelta(hours=1))
    zone: object = module._wall_clock().read_tzinfo(aware)

    assert formatted == '2001-02-03 04:05:06'
    assert hours == '2001-02-03 04:00:00'
    assert zone is datetime.timezone.utc


def test_format_time_of_a_date_is_its_isoformat() -> None:
    """Return the text of a plain ``date`` untouched, as 5.0.0 does."""
    assert python_utils.format_time(datetime.date(2026, 12, 8)) == '2026-12-08'


def test_format_time_of_a_date_subclass() -> None:
    """Return the text of a subclass of ``date``, which is no exact date."""

    class Day(datetime.date):
        """A date of a class of its own."""

    assert python_utils.format_time(Day(2026, 12, 8)) == '2026-12-08'


def test_format_time_of_a_frozen_now(monkeypatch: pytest.MonkeyPatch) -> None:
    """Format ``datetime.datetime.now()`` while the classes are replaced.

    After the patch, ``datetime.datetime.now()`` returns an instance of
    the replaced class, so the fast path of ``_format_plain_datetime``
    runs. The test pins its text to that of 5.0.0. Freezegun is not a
    dependency, so the replacement is the one of the tests.
    """
    frozen_date, frozen_datetime = frozen_classes.classes()

    def now(cls: types.Any, tz: types.Any = None) -> types.Any:
        """Return a fixed moment, as a frozen clock does."""
        return cls(2026, 12, 8, 10, 11, 12, 500000)

    monkeypatch.setattr(frozen_datetime, 'now', classmethod(now))
    monkeypatch.setattr(datetime, 'datetime', frozen_datetime)
    monkeypatch.setattr(datetime, 'date', frozen_date)

    text: str = python_utils.format_time(datetime.datetime.now())
    hours: str = python_utils.format_time(
        datetime.datetime.now(), datetime.timedelta(hours=1)
    )

    assert text == '2026-12-08 10:11:12'
    assert hours == '2026-12-08 10:00:00'


#: Import the package, replace the date classes as freezegun does, then
#: load every exported name, which imports the lazy modules.
_LAZY_IMPORT_WHILE_REPLACED: str = """
import datetime
import sys

import python_utils
from _python_utils_tests import frozen

assert 'python_utils.time' not in sys.modules, 'time loaded eagerly'

frozen_date, frozen_datetime = frozen.classes()
datetime.datetime = frozen_datetime
datetime.date = frozen_date
for name in python_utils.__all__:
    getattr(python_utils, name)
print(python_utils.format_time(frozen_datetime(2001, 2, 3, 4, 5, 6)))
"""


def test_lazy_imports_while_datetime_is_replaced() -> None:
    """Load the lazy modules after the date classes are replaced.

    ``freezegun.freeze_time`` walks the attributes of every loaded module
    when it starts, so with ``python_utils`` imported before it, the
    package ``__getattr__`` imports ``python_utils.time`` and the other
    lazy modules while ``datetime.datetime`` is the replacement
    (TIME-R13-FG-01). That runs in a fresh interpreter, where none of
    them is loaded yet.
    """
    env: dict[str, str] = {
        **os.environ,
        'PYTHONPATH': os.pathsep.join(sys.path),
    }
    result: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, '-c', _LAZY_IMPORT_WHILE_REPLACED],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == '2001-02-03 04:05:06\n'


def test_format_time_leaves_a_delegating_replacement_to_its_instances(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Count the range with the class that defines the fields.

    A replacement of ``datetime.datetime`` whose ``__sub__`` delegates
    through ``super()`` raises for a plain datetime as ``self``. The wall
    clock, the comparison of the subtraction and the range arithmetic use
    the class that defines the fields, so that method runs only for the
    instance of a subclass it belongs to (TIME-R25-01).
    """
    frozen_date, frozen_datetime = frozen_classes.classes(delegating=True)
    child: types.Any = type(frozen_datetime)('Child', (frozen_datetime,), {})
    monkeypatch.setattr(datetime, 'datetime', frozen_datetime)
    monkeypatch.setattr(datetime, 'date', frozen_date)
    value: datetime.datetime = child(2001, 2, 3, 4, 5, 6, 7)

    seconds: str = python_utils.format_time(value)
    hours: str = python_utils.format_time(value, datetime.timedelta(hours=1))

    assert seconds == '2001-02-03 04:05:06'
    assert hours == '2001-02-03 04:00:00'


def test_format_time_looks_up_the_wall_clock_fields_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read the fields of a subclass through descriptors looked up once.

    The descriptors of the class that defines the fields are looked up on
    the first use of the wall clock, when its record is made, so a later
    datetime of an ordinary subclass does not walk the MRO of that class
    for each field again (TIME-R25-03). The test starts from an empty
    record, so it holds whichever test ran before it (TIME-R27-03). The
    result stays the one of the stored fields.
    """

    class Stamp(datetime.datetime):
        """An ordinary datetime subclass."""

    fields: set[str] = {
        'year',
        'month',
        'day',
        'hour',
        'minute',
        'second',
        'microsecond',
    }
    lookups: list[str] = []
    look_up: types.Any = _special.class_attribute

    def recording(cls: type, name: str) -> object:
        """Record a lookup of a class attribute."""
        lookups.append(name)
        return look_up(cls, name)

    value: Stamp = Stamp(2001, 2, 3, 4, 5, 6, 7)
    monkeypatch.setattr(python_utils.time, '_WALL_CLOCK', [])
    monkeypatch.setattr(_special, 'class_attribute', recording)

    first: str = python_utils.format_time(value)
    on_first_use: set[str] = set(lookups)
    lookups.clear()
    second: str = python_utils.format_time(value)

    assert first == second == '2001-02-03 04:05:06'
    assert fields <= on_first_use
    assert not set(lookups) & fields


def _rewrite_aliases(
    monkeypatch: pytest.MonkeyPatch, real: object, fake: object
) -> None:
    """Replace each name of a loaded module that refers to ``real``.

    ``freezegun.freeze_time`` does this for every loaded module, the
    package itself included.
    """
    for name in ('python_utils.time', 'python_utils._special'):
        module: types.ModuleType = sys.modules[name]
        namespace: dict[str, object] = vars(module)
        attribute: str
        value: object
        for attribute, value in list(namespace.items()):
            if value is real:
                monkeypatch.setattr(module, attribute, fake)


def test_format_time_keeps_its_datetime_class_past_an_alias_rewrite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep the class that defines the fields where a freeze cannot reach.

    ``freezegun.freeze_time`` replaces each name of a loaded module that
    refers to the real ``datetime`` class. The class the truncation uses
    is kept in a record instead, so its subtraction check and its range
    arithmetic keep using the class that defines the fields, also with a
    replacement whose ``__sub__`` delegates through ``super()``
    (TIME-R26-02).
    """
    real: type[datetime.datetime] = datetime.datetime
    frozen_date, frozen_datetime = frozen_classes.classes(delegating=True)
    child: types.Any = type(frozen_datetime)('Child', (frozen_datetime,), {})
    # The package was loaded and used before the freeze.
    python_utils.format_time(real(2001, 2, 3))
    monkeypatch.setattr(datetime, 'datetime', frozen_datetime)
    monkeypatch.setattr(datetime, 'date', frozen_date)
    _rewrite_aliases(monkeypatch, real, frozen_datetime)
    value: datetime.datetime = child(2001, 2, 3, 4, 5, 6, 7)

    seconds: str = python_utils.format_time(value)
    hours: str = python_utils.format_time(value, datetime.timedelta(hours=1))

    assert seconds == '2001-02-03 04:05:06'
    assert hours == '2001-02-03 04:00:00'


#: Wrap one class of ``datetime`` in a mock, then load the lazy module of
#: the package and convert an int.
_LAZY_IMPORT_WHILE_MOCKED: str = """
import datetime
import sys
from unittest import mock

import python_utils

assert 'python_utils.time' not in sys.modules, 'time loaded eagerly'

name = sys.argv[1]
with mock.patch.object(datetime, name, wraps=getattr(datetime, name)):
    print(python_utils.delta_to_seconds(1))
"""


@pytest.mark.parametrize('name', ['time', 'date', 'datetime'])
def test_lazy_import_reads_no_mocked_datetime_class(name: str) -> None:
    """Load the time module while a class of ``datetime`` is a mock.

    ``unittest.mock.patch.object`` with ``wraps`` puts a mock in the
    ``datetime`` module. Importing ``python_utils.time`` reads no more of
    that module than 4.2.2 did, and converting an int reads none of its
    classes, so the conversion returns 1 as in 4.2.2 (TIME-R26-01). That
    runs in a fresh interpreter, where the module is not loaded yet.
    """
    env: dict[str, str] = {
        **os.environ,
        'PYTHONPATH': os.pathsep.join(sys.path),
    }
    result: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, '-c', _LAZY_IMPORT_WHILE_MOCKED, name],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == '1\n'


def test_wall_clock_comes_from_the_c_module_past_a_mock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resolve the class of the wall clock on first use, past a mock.

    With no class in the ``datetime`` module, the class comes from the C
    module ``_datetime``, and with neither the record cannot be made
    (TIME-R26-01).
    """
    real: type[datetime.datetime] = datetime.datetime
    module: types.Any = python_utils.time
    monkeypatch.setattr(module, '_WALL_CLOCK', [])
    monkeypatch.setattr(datetime, 'datetime', object())
    # PyPy has no C module, and there the module itself is patched again.
    c_module: object = sys.modules.get('_datetime')
    resolved: object = None if c_module is None else module._wall_clock().base
    monkeypatch.setattr(module, '_WALL_CLOCK', [])
    monkeypatch.setattr(sys.modules.get('_datetime', datetime), 'datetime', 0)

    with pytest.raises(TypeError, match='no class with the fields'):
        module._wall_clock()

    assert resolved in (None, real)
