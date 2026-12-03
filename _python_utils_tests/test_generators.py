"""Tests for the batching helpers in ``python_utils.generators``."""

import asyncio
import datetime
import decimal
import fractions
import gc
import os
import subprocess
import sys
import typing
from types import SimpleNamespace

import pytest

import python_utils
from _python_utils_tests import int_digits, loud, pretend, tasks
from python_utils import _tasks, types


@pytest.mark.asyncio
async def test_abatcher() -> None:
    """Group an async count into fixed-size batches."""
    async for batch in python_utils.abatcher(python_utils.acount(stop=9), 3):
        assert len(batch) == 3

    async for batch in python_utils.abatcher(python_utils.acount(stop=2), 3):
        assert len(batch) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('arrival_times', 'expected'),
    [
        (
            (0, 8, 16, 24, 32, 40, 48, 56, 64, 72),
            [[0, 1, 2], [3, 4], [5, 6], [7, 8], [9]],
        ),
        (
            (0, 10, 11, 21, 22, 32, 33, 43, 44, 54),
            [[0, 1, 2], [3, 4], [5, 6], [7, 8], [9]],
        ),
    ],
)
async def test_abatcher_timed(
    monkeypatch: pytest.MonkeyPatch,
    arrival_times: tuple[int, ...],
    expected: list[list[int]],
) -> None:
    """Group async items into batches by time interval."""
    now: float = 0.0
    monkeypatch.setattr(
        python_utils.generators,
        'time',
        SimpleNamespace(perf_counter=lambda: now),
    )

    async def generator() -> types.AsyncIterator[int]:
        nonlocal now
        item: int
        arrival: int
        for item, arrival in enumerate(arrival_times):
            now = float(arrival)
            yield item

    batches: types.List[types.List[int]] = []
    async for batch in python_utils.abatcher(generator(), interval=10):
        batches.append(batch)

    assert batches == expected
    assert len(batches) == 5


@pytest.mark.asyncio
async def test_abatcher_timed_with_timeout() -> None:
    """Respect timeouts and propagate errors while batching."""

    async def generator() -> types.AsyncIterator[int]:
        """Yield items with sleeps to exercise batch timeouts."""
        # Test if the timeout is respected
        yield 0
        yield 1
        await asyncio.sleep(0.11)

        # Test if the timeout is respected
        yield 2
        yield 3
        await asyncio.sleep(0.11)

        # Test if exceptions are handled correctly
        await asyncio.wait_for(asyncio.sleep(1), timeout=0.05)

        # Test if StopAsyncIteration is handled correctly
        yield 4

    batcher = python_utils.abatcher(generator(), interval=0.1)
    outcome: types.Any = await batcher.__anext__()
    assert outcome == [0, 1]
    outcome = await batcher.__anext__()
    assert outcome == [2, 3]

    with pytest.raises(asyncio.TimeoutError):
        await batcher.__anext__()

    with pytest.raises(StopAsyncIteration):
        await batcher.__anext__()


@pytest.mark.asyncio
@pytest.mark.parametrize('batch_size', [None, 0, -1, 3])
@pytest.mark.parametrize('interval', [10, datetime.timedelta(seconds=10)])
@pytest.mark.parametrize('arrival', [8.0, 10.0])
async def test_abatcher_partial_batch_keeps_deadline(
    monkeypatch: pytest.MonkeyPatch,
    batch_size: int | None,
    interval: int | datetime.timedelta,
    arrival: float,
) -> None:
    """Flush a partial batch at its deadline, including an exact arrival."""
    now: float = 0.0
    monkeypatch.setattr(
        python_utils.generators,
        'time',
        SimpleNamespace(perf_counter=lambda: now),
    )
    original_wait = asyncio.wait

    async def wait(
        pending: set[asyncio.Future[int]],
        *,
        timeout: float,
        return_when: str,
    ) -> tuple[set[asyncio.Future[int]], set[asyncio.Future[int]]]:
        """Run ready items, or let the requested timeout elapse."""
        nonlocal now
        done, remaining = await original_wait(
            pending, timeout=0, return_when=return_when
        )
        if not done:
            now += timeout
        return done, remaining

    monkeypatch.setattr(asyncio, 'wait', wait)

    async def generator() -> types.AsyncGenerator[int, None]:
        """Yield twice on the fake clock, then leave one item pending."""
        nonlocal now
        yield 0
        now = arrival
        yield 1
        await asyncio.Event().wait()

    batcher = python_utils.abatcher(
        generator(), batch_size=batch_size, interval=interval
    )
    try:
        first = await batcher.__anext__()
        assert first == [0, 1]
        assert now == 10.0
    finally:
        await batcher.aclose()


async def blocked_generator(
    started: asyncio.Event, closed: types.List[str]
) -> types.AsyncIterator[int]:
    """Yield one item and then wait for an event that never comes."""
    try:
        yield 0
        started.set()
        await asyncio.Event().wait()
    finally:
        closed.append('closed')


@pytest.mark.asyncio
async def test_abatcher_cancels_pending_item_on_close() -> None:
    """Cancel the pending source item when the consumer stops early."""
    closed: types.List[str] = []
    before: types.Set[asyncio.Task[types.Any]] = asyncio.all_tasks()

    # The source never yields a second item, so the interval always ends
    # while that item is still pending. Sleep accuracy does not matter.
    batcher: types.AsyncGenerator[types.List[int], None] = (
        python_utils.abatcher(
            blocked_generator(asyncio.Event(), closed), interval=0.01
        )
    )
    first: types.List[int] = await batcher.__anext__()
    await batcher.aclose()

    assert first == [0]
    assert asyncio.all_tasks() == before
    assert closed == ['closed']


@pytest.mark.asyncio
async def test_abatcher_cancels_pending_item_on_cancellation() -> None:
    """Cancel the pending source item when the consumer is cancelled."""
    started: asyncio.Event = asyncio.Event()
    closed: types.List[str] = []
    before: types.Set[asyncio.Task[types.Any]] = asyncio.all_tasks()

    batcher: types.AsyncGenerator[types.List[int], None] = (
        python_utils.abatcher(blocked_generator(started, closed), batch_size=2)
    )
    consumer: asyncio.Task[types.List[int]] = asyncio.create_task(
        batcher.__anext__()
    )
    await started.wait()
    consumer.cancel()
    with pytest.raises(asyncio.CancelledError):
        await consumer

    assert asyncio.all_tasks() == before
    assert closed == ['closed']


@pytest.mark.asyncio
async def test_abatcher_reports_source_error_during_cancellation() -> None:
    """Report an error that the source raises while it is cancelled."""
    reported: types.List[types.Dict[str, types.Any]] = []
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda _, context: reported.append(context))

    async def generator() -> types.AsyncGenerator[int, None]:
        """Yield one item, then fail while the next one is cancelled."""
        yield 0
        try:
            await asyncio.Event().wait()
        finally:
            raise RuntimeError('closing failed')

    batcher: types.AsyncGenerator[types.List[int], None] = (
        python_utils.abatcher(generator(), interval=0.01)
    )
    try:
        first: types.List[int] = await batcher.__anext__()
        await batcher.aclose()
    finally:
        loop.set_exception_handler(None)

    assert first == [0]
    assert [str(context['exception']) for context in reported] == [
        'closing failed'
    ]


@pytest.mark.asyncio
async def test_abatcher_accepts_source_that_ends_on_cancellation() -> None:
    """Report nothing for a source that just stops when it is cancelled."""
    reported: types.List[types.Dict[str, types.Any]] = []
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda _, context: reported.append(context))

    async def generator() -> types.AsyncGenerator[int, None]:
        """Yield one item, then end as soon as the wait is cancelled."""
        yield 0
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return

    batcher: types.AsyncGenerator[types.List[int], None] = (
        python_utils.abatcher(generator(), interval=0.01)
    )
    try:
        first: types.List[int] = await batcher.__anext__()
        await batcher.aclose()
    finally:
        loop.set_exception_handler(None)

    assert first == [0]
    assert reported == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'raised,expected',
    [(False, []), (True, ['an error'])],
    ids=['returned', 'raised'],
)
async def test_abatcher_tells_a_returned_exception_from_a_raised_one(
    raised: bool, expected: types.List[str]
) -> None:
    """Report only an error that the source raised (R9C-R5-01).

    A source that returns an exception object as its item while it is
    cancelled hands over an item, which is no failure. One that raises the
    same exception failed, and that is reported to the event loop.
    """
    reported: types.List[types.Dict[str, types.Any]] = []
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda _, context: reported.append(context))

    async def generator() -> types.AsyncGenerator[object, None]:
        """Yield one item, then hand over an error when cancelled."""
        yield 0
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            if raised:
                raise ValueError('an error') from None
            yield ValueError('an error')

    batcher: types.AsyncGenerator[types.List[object], None] = (
        python_utils.abatcher(generator(), interval=0.01)
    )
    try:
        first: types.List[object] = await batcher.__anext__()
        await batcher.aclose()
    finally:
        loop.set_exception_handler(None)

    assert first == [0]
    assert [str(context['exception']) for context in reported] == expected


class _Stubborn:
    """A source that ignores its cancellation until it is released.

    The first item comes at once. The request for the second one catches
    every cancellation and waits again, until ``release`` is set, and then
    raises ``RuntimeError('late failure')``.
    """

    def __init__(self) -> None:
        """Start with one item to give and nothing released."""
        self.release: asyncio.Event = asyncio.Event()
        self.holding: asyncio.Event = asyncio.Event()
        self.cancellations: int = 0
        self.given: int = 0

    def __aiter__(self) -> '_Stubborn':
        """Iterate over the source itself."""
        return self

    async def _wait_for_release(self) -> None:
        """Wait for the release, and count a cancellation instead of it."""
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            self.cancellations += 1

    async def __anext__(self) -> int:
        """Give the first item, then hold on to the second one."""
        if not self.given:
            self.given += 1
            return 0
        self.holding.set()
        while not self.release.is_set():
            await self._wait_for_release()
        raise RuntimeError('late failure')


async def _report_late_failure(
    source: _Stubborn, reported: types.List[types.Dict[str, types.Any]]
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


@pytest.mark.asyncio
async def test_abatcher_close_waits_a_bounded_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Return from ``aclose()`` for a source that ignores cancellation.

    The request stays referenced and its error is reported once the
    source ends after all (R9-ASYNC-01).
    """
    monkeypatch.setattr(_tasks, 'CANCEL_TIMEOUT', 0.01)
    reported: types.List[types.Dict[str, types.Any]] = []
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda _, context: reported.append(context))
    source: _Stubborn = _Stubborn()
    batcher: types.AsyncGenerator[types.List[int], None] = (
        python_utils.abatcher(source, interval=0.01)
    )
    try:
        first: types.List[int] = await batcher.__anext__()
        # Bounded by the test as well, without cancelling: the old cleanup
        # never returned, and `wait_for` waits for a cancellation to end.
        closing: asyncio.Task[None] = asyncio.create_task(batcher.aclose())
        done, _ = await asyncio.wait({closing}, timeout=1)
        assert done == {closing}
        closing.result()
        assert first == [0]
        assert source.cancellations == 1
        await _report_late_failure(source, reported)
    finally:
        source.release.set()
        loop.set_exception_handler(None)


@pytest.mark.asyncio
async def test_abatcher_cancellation_waits_a_bounded_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancel a consumer whose source ignores cancellation (R9-ASYNC-01)."""
    monkeypatch.setattr(_tasks, 'CANCEL_TIMEOUT', 0.01)
    reported: types.List[types.Dict[str, types.Any]] = []
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda _, context: reported.append(context))
    source: _Stubborn = _Stubborn()
    batcher: types.AsyncGenerator[types.List[int], None] = (
        python_utils.abatcher(source, batch_size=2)
    )
    consumer: asyncio.Task[types.List[int]] = asyncio.create_task(
        batcher.__anext__()
    )
    try:
        # Bounded: a consumer that fails before the source holds fails
        # the test within a second instead of hanging (TIME-FINAL-09).
        await tasks.wait_until_started(source.holding, consumer)
        consumer.cancel()
        # Bounded by the test as well: the old cleanup never returned.
        done, _ = await asyncio.wait({consumer}, timeout=1)
        assert done == {consumer}
        assert consumer.cancelled()
        assert source.cancellations == 1
        await _report_late_failure(source, reported)
    finally:
        source.release.set()
        loop.set_exception_handler(None)


#: An int that no float can hold. `float(TOO_LONG)` raises `OverflowError`.
TOO_LONG: int = 10**400


def record_wait_timeouts(
    monkeypatch: pytest.MonkeyPatch,
) -> types.List[types.Optional[float]]:
    """Record the timeout of every ``asyncio.wait`` call from here on."""
    timeouts: types.List[types.Optional[float]] = []
    original_wait = asyncio.wait

    async def wait(
        pending: set[asyncio.Future[int]],
        *,
        timeout: types.Optional[float],
        return_when: str,
    ) -> tuple[set[asyncio.Future[int]], set[asyncio.Future[int]]]:
        """Note the timeout and wait as usual."""
        timeouts.append(timeout)
        return await original_wait(
            pending, timeout=timeout, return_when=return_when
        )

    monkeypatch.setattr(asyncio, 'wait', wait)
    return timeouts


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'interval',
    [TOO_LONG, float('inf'), datetime.timedelta.max],
    ids=['too_long', 'inf', 'timedelta_max'],
)
async def test_abatcher_infinite_interval_batches_by_size(
    monkeypatch: pytest.MonkeyPatch, interval: types.delta_type
) -> None:
    """Batch by size alone and flush the rest when the source ends."""
    timeouts: types.List[types.Optional[float]] = record_wait_timeouts(
        monkeypatch
    )

    batches: types.List[types.List[int]] = [
        batch
        async for batch in python_utils.abatcher(
            FutureIterator(5), 2, interval=interval
        )
    ]

    assert batches == [[0, 1], [2, 3], [4]]
    # An interval that never ends takes the wait without a timeout. The
    # largest timedelta is a finite interval and keeps its timeout.
    if isinstance(interval, datetime.timedelta):
        assert None not in timeouts
    else:
        assert set(timeouts) == {None}


@pytest.mark.asyncio
async def test_abatcher_infinite_interval_without_size(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Collect everything in one batch when nothing limits it."""
    timeouts: types.List[types.Optional[float]] = record_wait_timeouts(
        monkeypatch
    )

    batches: types.List[types.List[int]] = [
        batch
        async for batch in python_utils.abatcher(
            FutureIterator(5), interval=TOO_LONG
        )
    ]

    assert batches == [[0, 1, 2, 3, 4]]
    assert set(timeouts) == {None}


@pytest.mark.asyncio
async def test_abatcher_infinite_interval_cancellation() -> None:
    """Cancel the pending source item during a wait without a timeout."""
    started: asyncio.Event = asyncio.Event()
    closed: types.List[str] = []
    before: types.Set[asyncio.Task[types.Any]] = asyncio.all_tasks()

    batcher: types.AsyncGenerator[types.List[int], None] = (
        python_utils.abatcher(
            blocked_generator(started, closed), interval=TOO_LONG
        )
    )
    consumer: asyncio.Task[types.List[int]] = asyncio.create_task(
        batcher.__anext__()
    )
    try:
        # A batcher that fails on its interval ends the consumer here, and
        # the source never starts.
        await tasks.wait_until_started(started, consumer)
        assert not consumer.done()
        consumer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await consumer
    finally:
        await tasks.finish(consumer)

    assert asyncio.all_tasks() == before
    assert closed == ['closed']


@pytest.mark.asyncio
@pytest.mark.parametrize('batch_size', [None, 2])
@pytest.mark.parametrize(
    'interval,message',
    [
        (-1, 'interval must not be negative'),
        (-0.001, 'interval must not be negative'),
        (datetime.timedelta(seconds=-1), 'interval must not be negative'),
        (datetime.timedelta.min, 'interval must not be negative'),
        (-float('inf'), 'interval must not be negative'),
        (-TOO_LONG, 'interval must not be negative'),
        (float('nan'), 'interval must not be nan'),
    ],
    ids=[
        '-1',
        '-0.001',
        'timedelta(-1)',
        'timedelta.min',
        '-inf',
        '-too_long',
        'nan',
    ],
)
async def test_abatcher_rejects_negative_and_nan_interval(
    batch_size: types.Optional[int],
    interval: types.delta_type,
    message: str,
) -> None:
    """Raise for an interval that would let every item leave on its own."""
    source: FutureIterator = FutureIterator(5)
    batcher: types.AsyncGenerator[types.List[int], None] = (
        python_utils.abatcher(source, batch_size, interval)
    )

    with pytest.raises(ValueError, match=message):
        await batcher.__anext__()

    assert source.current == 0


@pytest.mark.asyncio
@pytest.mark.parametrize('interval', [None, 0, 0.0, datetime.timedelta(0)])
async def test_abatcher_zero_interval_is_no_interval(
    interval: types.Optional[types.delta_type],
) -> None:
    """Keep reading an interval of zero as none at all."""
    batches: types.List[types.List[int]] = [
        batch
        async for batch in python_utils.abatcher(
            FutureIterator(5), 2, interval
        )
    ]

    assert batches == [[0, 1], [2, 3], [4]]


@pytest.mark.asyncio
@pytest.mark.parametrize('interval', [False, -0.0], ids=repr)
async def test_abatcher_other_zero_interval_is_no_interval(
    interval: types.delta_type,
) -> None:
    """Read every int or float zero as no interval, as 4.2.2 did."""
    batches: types.List[types.List[int]] = [
        batch
        async for batch in python_utils.abatcher(
            FutureIterator(5), 2, interval
        )
    ]

    assert batches == [[0, 1], [2, 3], [4]]


#: Intervals that are as false as zero, and of a type no interval has.
FALSE_INTERVALS: list[typing.Any] = [
    '',
    b'',
    [],
    (),
    {},
    set(),
    decimal.Decimal(0),
    fractions.Fraction(0),
    0j,
]


@pytest.mark.asyncio
@pytest.mark.parametrize('interval', FALSE_INTERVALS, ids=repr)
@pytest.mark.parametrize('batch_size', [2, None, 'x'])
async def test_abatcher_rejects_false_interval_of_wrong_type(
    interval: typing.Any, batch_size: typing.Any
) -> None:
    """Raise ``TypeError`` for a false interval of a wrong type."""
    # Such an interval is as false as zero, but it was passed in, so its
    # type is checked as that of any other interval, and before the size.
    source = FutureIterator(5)
    batcher = python_utils.abatcher(source, batch_size, interval)
    with pytest.raises(TypeError, match='Unknown type'):
        await batcher.__anext__()

    assert source.current == 0


def test_abatcher_collected_after_its_loop_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Clean up without an event loop when nothing is on its way."""
    unraisable: types.List[types.Any] = []
    monkeypatch.setattr(sys, 'unraisablehook', unraisable.append)

    async def generator() -> types.AsyncGenerator[int, None]:
        """Yield four items without waiting."""
        i: int
        for i in range(4):
            yield i

    loop: asyncio.AbstractEventLoop = asyncio.new_event_loop()
    batcher: types.AsyncGenerator[types.List[int], None] = (
        python_utils.abatcher(generator(), batch_size=2)
    )
    try:
        first: types.List[int] = loop.run_until_complete(batcher.__anext__())
    finally:
        loop.close()

    del batcher
    gc.collect()

    assert first == [0, 1]
    assert unraisable == []


@pytest.mark.asyncio
async def test_abatcher_size_flush_restarts_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Restart the interval after a batch that was flushed by its size."""
    now: float = 0.0
    monkeypatch.setattr(
        python_utils.generators,
        'time',
        SimpleNamespace(perf_counter=lambda: now),
    )

    async def generator() -> types.AsyncIterator[int]:
        """Let one item arrive every 4 seconds on the fake clock."""
        nonlocal now
        item: int
        for item in range(12):
            now = 4.0 * (item + 1)
            yield item

    batches: types.List[types.List[int]] = [
        batch
        async for batch in python_utils.abatcher(
            generator(), batch_size=3, interval=10
        )
    ]

    # Three items take 12 seconds, which is past the interval of 10. The size
    # flush takes them and the next item has to start a fresh interval. It
    # may not leave on its own because the old interval ran out.
    assert batches == [[0, 1, 2], [3, 4, 5], [6, 7, 8], [9, 10, 11]]


class FutureIterator:
    """An async iterator that hands out futures instead of coroutines."""

    def __init__(self, stop: int) -> None:
        """Count from zero up to ``stop``, which is excluded."""
        self.current: int = 0
        self.stop: int = stop

    def __aiter__(self) -> 'FutureIterator':
        """Return the iterator itself."""
        return self

    def __anext__(self) -> 'asyncio.Future[int]':
        """Return a finished future with the next number."""
        future: asyncio.Future[int] = (
            asyncio.get_running_loop().create_future()
        )
        if self.current < self.stop:
            future.set_result(self.current)
            self.current += 1
        else:
            future.set_exception(StopAsyncIteration())

        return future


@pytest.mark.asyncio
async def test_abatcher_with_future_returning_iterator() -> None:
    """Batch an iterator whose ``__anext__`` is not a coroutine."""
    batches: types.List[types.List[int]] = [
        batch async for batch in python_utils.abatcher(FutureIterator(5), 2)
    ]

    assert batches == [[0, 1], [2, 3], [4]]


#: Sizes that never equal the length of a batch, or equal one below 1.
UNUSABLE_SIZES: list[typing.Any] = [
    0,
    -1,
    False,
    0.5,
    1.5,
    2.5,
    -2.0,
    2.5 + 0j,
    0j,
    float('inf'),
    -float('inf'),
    float('nan'),
    decimal.Decimal('2.5'),
    decimal.Decimal('NaN'),
    decimal.Decimal('Infinity'),
    fractions.Fraction(5, 2),
]

#: Sizes that are no number at all, or one with an imaginary part.
WRONG_TYPE_SIZES: list[typing.Any] = ['2', b'2', None, 2 + 1j, [2]]

#: Sizes that equal an integer of at least 1, with the batches they give
#: for the numbers 0 to 4.
USABLE_SIZES: list[tuple[typing.Any, list[list[int]]]] = [
    (2, [[0, 1], [2, 3], [4]]),
    (2.0, [[0, 1], [2, 3], [4]]),
    (decimal.Decimal(2), [[0, 1], [2, 3], [4]]),
    (fractions.Fraction(4, 2), [[0, 1], [2, 3], [4]]),
    # A size that does not compare with 1, but equals 2 all the same.
    (2 + 0j, [[0, 1], [2, 3], [4]]),
    (True, [[0], [1], [2], [3], [4]]),
    (1, [[0], [1], [2], [3], [4]]),
    (5, [[0, 1, 2, 3, 4]]),
    (2**63, [[0, 1, 2, 3, 4]]),
    (10**400, [[0, 1, 2, 3, 4]]),
]

#: Short names for the sizes above, the last one has 401 digits.
USABLE_SIZE_IDS: list[str] = [
    '2',
    '2.0',
    'Decimal(2)',
    'Fraction(4, 2)',
    '2 + 0j',
    'True',
    '1',
    '5',
    '2**63',
    '10**400',
]


@pytest.mark.parametrize('batch_size', UNUSABLE_SIZES, ids=repr)
@pytest.mark.parametrize('count', [0, 3])
def test_batcher_rejects_unusable_size(
    batch_size: typing.Any, count: int
) -> None:
    """Raise when iteration begins, before the source is consumed."""
    consumed: list[int] = []

    def source() -> types.Generator[int, None, None]:
        for item in range(count):
            consumed.append(item)
            yield item

    batcher = python_utils.batcher(source(), batch_size)
    assert consumed == []
    with pytest.raises(ValueError, match='batch_size must be an integer'):
        next(batcher)

    assert consumed == []


@pytest.mark.parametrize('batch_size', WRONG_TYPE_SIZES, ids=repr)
def test_batcher_rejects_size_of_wrong_type(batch_size: typing.Any) -> None:
    """Raise ``TypeError`` for a size that is not a real number."""
    source = iter(range(3))
    batcher = python_utils.batcher(source, batch_size)
    with pytest.raises(TypeError, match='batch_size must be an integer'):
        next(batcher)

    outcome: types.Any = list(source)
    assert outcome == [0, 1, 2]


@pytest.mark.parametrize(
    'batch_size,expected', USABLE_SIZES, ids=USABLE_SIZE_IDS
)
def test_batcher_accepts_size_that_equals_an_integer(
    batch_size: typing.Any, expected: list[list[int]]
) -> None:
    """Batch by a size that equals an integer, whatever its type."""
    outcome: types.Any = list(python_utils.batcher(range(5), batch_size))
    assert outcome == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('batch_size', UNUSABLE_SIZES, ids=repr)
@pytest.mark.parametrize('interval', [None, 0])
async def test_abatcher_rejects_unusable_size_without_interval(
    batch_size: typing.Any, interval: int | None
) -> None:
    """Raise when iteration begins, before the source is asked for an item."""
    source = FutureIterator(3)
    batcher = python_utils.abatcher(source, batch_size, interval)
    # A size of zero reads as no size at all, the others as a wrong one.
    with pytest.raises(
        ValueError, match=r'batch_size must be an integer|Must specify either'
    ):
        await batcher.__anext__()

    assert source.current == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'batch_size',
    [
        1.5,
        2.5,
        float('inf'),
        float('nan'),
        decimal.Decimal('2.5'),
        fractions.Fraction(5, 2),
    ],
    ids=repr,
)
async def test_abatcher_rejects_unusable_size_with_interval(
    batch_size: typing.Any,
) -> None:
    """Raise for a size of 1 or more that no batch length ever equals."""
    source = FutureIterator(3)
    batcher = python_utils.abatcher(source, batch_size, 10)
    with pytest.raises(ValueError, match='batch_size must be an integer'):
        await batcher.__anext__()

    assert source.current == 0


@pytest.mark.asyncio
@pytest.mark.parametrize('batch_size', ['2', b'2', 2 + 1j, [2]], ids=repr)
@pytest.mark.parametrize('interval', [None, 10])
async def test_abatcher_rejects_size_of_wrong_type(
    batch_size: typing.Any, interval: int | None
) -> None:
    """Raise ``TypeError`` for a size that is not a real number."""
    source = FutureIterator(3)
    batcher = python_utils.abatcher(source, batch_size, interval)
    with pytest.raises(TypeError, match='batch_size must be an integer'):
        await batcher.__anext__()

    assert source.current == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'batch_size,expected', USABLE_SIZES, ids=USABLE_SIZE_IDS
)
@pytest.mark.parametrize('interval', [None, 10])
async def test_abatcher_accepts_size_that_equals_an_integer(
    batch_size: typing.Any, expected: list[list[int]], interval: int | None
) -> None:
    """Batch by a size that equals an integer, with or without interval."""
    batches: list[list[int]] = [
        batch
        async for batch in python_utils.abatcher(
            FutureIterator(5), batch_size, interval
        )
    ]

    assert batches == expected


class _FloatWithIntOfOne(float):
    """A float whose own ``__int__`` says that it is one."""

    def __int__(self) -> int:
        """Return one, whatever the value is."""
        return 1


class _IntWithIntOfOne(int):
    """An int whose own ``__int__`` and ``__index__`` say that it is one."""

    def __int__(self) -> int:
        """Return one, whatever the value is."""
        return 1

    def __index__(self) -> int:
        """Return one, whatever the value is."""
        return 1


#: Sizes of two whose own conversion to an int says one.
LYING_SIZES: list[typing.Any] = [_FloatWithIntOfOne(2.0), _IntWithIntOfOne(2)]


@pytest.mark.asyncio
@pytest.mark.parametrize('batch_size', LYING_SIZES, ids=['float', 'int'])
@pytest.mark.parametrize('interval', [None, 10])
async def test_batchers_read_the_stored_value_of_a_size(
    batch_size: typing.Any, interval: int | None
) -> None:
    """Batch by the value a size stores, as the length checks of 4.2.2 did.

    ``int()`` asks a subclass for its own ``__int__``, which says something
    else here.
    """
    expected: list[list[int]] = [[0, 1], [2, 3], [4]]
    batches: list[list[int]] = [
        batch
        async for batch in python_utils.abatcher(
            FutureIterator(5), batch_size, interval
        )
    ]

    assert batches == expected
    outcome: types.Any = list(python_utils.batcher(range(5), batch_size))
    assert outcome == expected


class _DecimalWithIntOfOne(decimal.Decimal):
    """A ``Decimal`` whose own ``__int__`` says that it is one."""

    def __int__(self) -> int:
        """Return one, whatever the value is."""
        return 1


@pytest.mark.asyncio
@pytest.mark.parametrize('interval', [None, 10])
async def test_batchers_read_the_stored_value_of_a_decimal_size(
    interval: int | None,
) -> None:
    """Batch by the value a ``Decimal`` size stores, as 4.2.2 did.

    The size is checked by its value, and ``int()`` then asks the subclass
    for its own ``__int__``, which says something else here.
    """
    batch_size: typing.Any = _DecimalWithIntOfOne(2)
    expected: list[list[int]] = [[0, 1], [2, 3], [4]]
    batches: list[list[int]] = [
        batch
        async for batch in python_utils.abatcher(
            FutureIterator(5), batch_size, interval
        )
    ]

    assert batches == expected
    outcome: types.Any = list(python_utils.batcher(range(5), batch_size))
    assert outcome == expected


class _FractionWithIntOfOne(fractions.Fraction):
    """A ``Fraction`` whose own conversions to an int say that it is one."""

    def __int__(self) -> int:
        """Return one, whatever the value is."""
        return 1

    def __trunc__(self) -> int:
        """Return one, whatever the value is, for ``int()`` on Python 3.10."""
        return 1


@pytest.mark.asyncio
@pytest.mark.parametrize('interval', [None, 10])
async def test_batchers_read_the_stored_value_of_a_fraction_size(
    interval: int | None,
) -> None:
    """Batch by the value a ``Fraction`` size stores, as 4.2.2 did.

    ``int()`` asks the subclass for its own conversion, which says one, and
    one is not the size the value equals.
    """
    batch_size: typing.Any = _FractionWithIntOfOne(2)
    expected: list[list[int]] = [[0, 1], [2, 3], [4]]
    batches: list[list[int]] = [
        batch
        async for batch in python_utils.abatcher(
            FutureIterator(5), batch_size, interval
        )
    ]

    assert batches == expected
    outcome: types.Any = list(python_utils.batcher(range(5), batch_size))
    assert outcome == expected


#: An int with more digits than the interpreter converts to text by default.
UNPRINTABLE: int = 10**5000


def test_batcher_accepts_size_beyond_the_digit_limit() -> None:
    """Batch by a size that the interpreter refuses to print."""
    with int_digits.int_digit_limit(int_digits.DEFAULT_LIMIT) as limited:
        assert limited
        outcome: types.Any = list(python_utils.batcher([1], UNPRINTABLE))
        assert outcome == [[1]]


@pytest.mark.asyncio
@pytest.mark.parametrize('interval', [None, 10])
async def test_abatcher_accepts_size_beyond_the_digit_limit(
    interval: int | None,
) -> None:
    """Batch by a size that the interpreter refuses to print."""
    with int_digits.int_digit_limit(int_digits.DEFAULT_LIMIT) as limited:
        assert limited
        batches: list[list[int]] = [
            batch
            async for batch in python_utils.abatcher(
                FutureIterator(1), UNPRINTABLE, interval
            )
        ]

        assert batches == [[0]]


def test_batcher_names_size_beyond_the_digit_limit() -> None:
    """Raise the ``ValueError`` of the size, not one of its conversion."""
    with int_digits.int_digit_limit(int_digits.DEFAULT_LIMIT) as limited:
        assert limited
        batcher = python_utils.batcher([1], -UNPRINTABLE)
        with pytest.raises(ValueError, match='batch_size must be an integer'):
            next(batcher)


@pytest.mark.asyncio
async def test_abatcher_names_size_beyond_the_digit_limit() -> None:
    """Raise the ``ValueError`` of the size, not one of its conversion."""
    with int_digits.int_digit_limit(int_digits.DEFAULT_LIMIT) as limited:
        assert limited
        batcher = python_utils.abatcher(FutureIterator(1), -UNPRINTABLE)
        with pytest.raises(ValueError, match='batch_size must be an integer'):
            await batcher.__anext__()


@pytest.mark.asyncio
async def test_abatcher_names_interval_beyond_the_digit_limit() -> None:
    """Raise the ``ValueError`` of the interval, not one of its conversion."""
    with int_digits.int_digit_limit(int_digits.DEFAULT_LIMIT) as limited:
        assert limited
        batcher = python_utils.abatcher(FutureIterator(1), 2, -UNPRINTABLE)
        with pytest.raises(ValueError, match='interval must not be negative'):
            await batcher.__anext__()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'batch_size,interval',
    [
        (None, None),
        (None, 0),
        (None, 0.0),
        (None, datetime.timedelta(0)),
    ],
)
async def test_abatcher_requires_size_or_interval(
    batch_size: int | None, interval: types.Optional[types.delta_type]
) -> None:
    """Raise ``ValueError`` when nothing says where a batch ends."""
    source: FutureIterator = FutureIterator(3)
    batcher: types.AsyncGenerator[types.List[int], None] = (
        python_utils.abatcher(source, batch_size, interval)
    )

    with pytest.raises(ValueError, match='Must specify either'):
        await batcher.__anext__()

    assert source.current == 0


@pytest.mark.asyncio
@pytest.mark.parametrize('batch_size', ['NaN', '-NaN', 'sNaN', '-sNaN'])
@pytest.mark.parametrize('interval', [None, 10])
async def test_abatcher_rejects_decimal_nan_size(
    batch_size: str, interval: int | None
) -> None:
    """Raise ``ValueError`` for a ``Decimal`` nan, quiet or signalling."""
    # The default context raises `decimal.InvalidOperation` when a nan is
    # compared, which is how a size below 1 is told from the others.
    assert decimal.getcontext().traps[decimal.InvalidOperation]
    source = FutureIterator(3)
    batcher = python_utils.abatcher(
        source, typing.cast(typing.Any, decimal.Decimal(batch_size)), interval
    )

    with pytest.raises(ValueError, match='batch_size must be an integer'):
        await batcher.__anext__()

    assert source.current == 0


@pytest.mark.parametrize('batch_size', ['NaN', '-NaN', 'sNaN', '-sNaN'])
def test_batcher_rejects_decimal_nan_size(batch_size: str) -> None:
    """Raise ``ValueError`` for a ``Decimal`` nan, quiet or signalling."""
    assert decimal.getcontext().traps[decimal.InvalidOperation]
    source = iter(range(3))
    batcher = python_utils.batcher(
        source, typing.cast(typing.Any, decimal.Decimal(batch_size))
    )

    with pytest.raises(ValueError, match='batch_size must be an integer'):
        next(batcher)

    outcome: types.Any = list(source)
    assert outcome == [0, 1, 2]


#: Sizes that are as false as a missing one, and no number.
EMPTY_SIZES: list[typing.Any] = ['', b'', bytearray(), [], (), {}, set()]


@pytest.mark.asyncio
@pytest.mark.parametrize('batch_size', EMPTY_SIZES, ids=repr)
@pytest.mark.parametrize('interval', [None, 0, 10])
async def test_abatcher_rejects_empty_size_of_wrong_type(
    batch_size: typing.Any, interval: int | None
) -> None:
    """Raise ``TypeError`` for a size that is empty and not a number."""
    # An empty text or list is as false as a missing size, but it was
    # passed in, so its type is what is wrong with it.
    source = FutureIterator(3)
    batcher = python_utils.abatcher(source, batch_size, interval)
    with pytest.raises(TypeError, match='batch_size must be an integer'):
        await batcher.__anext__()

    assert source.current == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'batch_size',
    [0, 0.0, -0.0, False, 0j, decimal.Decimal(0), fractions.Fraction(0)],
    ids=repr,
)
@pytest.mark.parametrize('interval', [None, 0])
async def test_abatcher_reads_numeric_zero_as_no_size(
    batch_size: typing.Any, interval: int | None
) -> None:
    """Keep the ``ValueError`` of the missing size for a zero of any type."""
    source = FutureIterator(3)
    batcher = python_utils.abatcher(source, batch_size, interval)
    with pytest.raises(ValueError, match='Must specify either'):
        await batcher.__anext__()

    assert source.current == 0


#: Run by `python -O`, which drops every `assert` of the package.
OPTIMIZED_ABATCHER: str = """
import asyncio
import sys

import python_utils


async def source():
    for item in range(5):
        yield item


async def main():
    assert False, 'asserts are on'
    try:
        print([batch async for batch in python_utils.abatcher(source())])
    except ValueError as error:
        print(f'ValueError: {error}')


sys.flags.optimize or sys.exit('asserts are on')
asyncio.run(main())
"""


def test_abatcher_requires_size_or_interval_without_asserts() -> None:
    """Raise the same ``ValueError`` when ``python -O`` drops asserts."""
    result: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, '-O', '-W', 'ignore', '-c', OPTIMIZED_ABATCHER],
        capture_output=True,
        text=True,
        env={**os.environ, 'PYTHONPATH': os.pathsep.join(sys.path)},
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == (
        'ValueError: Must specify either batch_size or interval'
    )


@pytest.mark.asyncio
@pytest.mark.parametrize('batch_size', [None, 0, -1])
@pytest.mark.parametrize('count', [0, 3])
async def test_abatcher_interval_only_sizes(
    batch_size: int | None, count: int
) -> None:
    """None and nonpositive sizes impose no limit and issue no warning."""
    source = FutureIterator(count)
    result = [
        batch async for batch in python_utils.abatcher(source, batch_size, 10)
    ]
    assert result == ([list(range(count))] if count else [])
    assert source.current == count


def test_batcher_positive_size_is_lazy() -> None:
    """Positive sizes issue no warning and consume only the first batch."""
    source = iter(range(3))
    batcher = python_utils.batcher(source, 1)
    outcome: types.Any = next(batcher)
    assert outcome == [0]
    outcome = list(source)
    assert outcome == [1, 2]


@pytest.mark.asyncio
async def test_abatcher_zero_size_with_interval_yields_empty_batch() -> None:
    """Keep the 4.x empty batch for an idle interval with a size of 0."""

    async def generator() -> types.AsyncGenerator[int, None]:
        """Stay idle forever."""
        await asyncio.Event().wait()
        yield 0  # pragma: no cover

    batcher = python_utils.abatcher(generator(), batch_size=0, interval=0.01)
    try:
        outcome: types.Any = await asyncio.wait_for(batcher.__anext__(), 5)
        assert outcome == []
    finally:
        await batcher.aclose()


class IdleIterator:
    """An async iterator whose next item never arrives."""

    def __aiter__(self) -> 'IdleIterator':
        """Return the iterator itself."""
        return self

    def __anext__(self) -> 'asyncio.Future[int]':
        """Return a future that nothing ever finishes."""
        return asyncio.get_running_loop().create_future()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'batch_size', [0j, complex(-0.0, -0.0), complex(-0.0, 0.0)], ids=repr
)
async def test_abatcher_complex_zero_size_with_interval_yields_empty_batch(
    batch_size: typing.Any,
) -> None:
    """Yield an empty batch for an idle interval with a size of ``0j``."""
    # An empty batch has a length of 0, which equals `0j` as it equals 0.
    batcher = python_utils.abatcher(IdleIterator(), batch_size, 0.01)
    try:
        outcome: types.Any = await asyncio.wait_for(batcher.__anext__(), 5)
        assert outcome == []
    finally:
        await batcher.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'batch_size',
    [complex(-1, 0), complex(0.5, 0), complex(float('-inf'), 0)],
    ids=repr,
)
async def test_abatcher_complex_size_below_one_with_interval_has_no_limit(
    batch_size: typing.Any,
) -> None:
    """Read a complex size below 1 with an interval as no size limit."""
    source = FutureIterator(5)
    batches: types.List[types.List[int]] = [
        batch async for batch in python_utils.abatcher(source, batch_size, 10)
    ]

    assert batches == [[0, 1, 2, 3, 4]]


class _IndexOnly:
    """A number for `int()` that neither compares nor equals one."""

    def __index__(self) -> int:
        """Convert to 2."""
        return 2


@pytest.mark.asyncio
async def test_abatcher_unordered_size_with_interval_is_its_index() -> None:
    """Read a size that cannot be compared with 1 by its index.

    Revised for TIME-R9-2 (rule R2): the size is read once, as the int its
    ``__index__`` gives, and only that int is compared. Before, the object
    itself was compared with its int, which it never equals, and the size
    was refused.
    """
    source = FutureIterator(5)
    size: typing.Any = _IndexOnly()
    batches: types.List[types.List[int]] = [
        batch async for batch in python_utils.abatcher(source, size, 10)
    ]

    assert batches == [[0, 1], [2, 3], [4]]


def test_batcher() -> None:
    """Split an iterable into fixed-size batches."""
    batch = []
    for batch in python_utils.batcher(range(9), 3):
        assert len(batch) == 3

    for batch in python_utils.batcher(range(4), 3):
        assert batch is not None

    assert len(batch) == 1


#: The sizes that ``_NoInt`` was asked to write out as an int.
_INT_CALLS: list[str] = []


class _NoInt(decimal.Decimal):
    """A ``Decimal`` that records being written out as an int."""

    def __int__(self) -> int:
        """Record the call and give 0, where a billion digits would not fit."""
        _INT_CALLS.append(decimal.Decimal.__str__(self))
        return 0


@pytest.fixture
def _no_int_calls() -> types.Iterator[None]:
    """Fail a test that wrote a ``_NoInt`` size out as an int."""
    _INT_CALLS.clear()
    yield
    assert _INT_CALLS == []


#: Sizes below one whose int has up to a billion digits, or is zero.
COMPACT_SIZES_BELOW_ONE: list[str] = [
    '-1e999999999',
    '-1e999999',
    '-12345678901234567890.5',
    '-1',
    '-1e-999999999',
    '0.5',
    '1e-999999999',
]


@pytest.mark.usefixtures('_no_int_calls')
@pytest.mark.asyncio
@pytest.mark.parametrize('batch_size', COMPACT_SIZES_BELOW_ONE)
async def test_abatcher_size_below_one_is_not_converted(
    batch_size: str,
) -> None:
    """Read a ``Decimal`` below one as "no size limit" by comparing it."""
    # With an interval such a size is never used as a number of items, so
    # nothing has to write out `-1e999999999` as an int.
    batches: list[list[int]] = [
        batch
        async for batch in python_utils.abatcher(
            FutureIterator(5),
            typing.cast(typing.Any, _NoInt(batch_size)),
            interval=10,
        )
    ]

    assert batches == [[0, 1, 2, 3, 4]]


#: Whole numbers of at least one that no list is ever as long as.
SIZES_BEYOND_EVERY_LENGTH: list[str] = [
    '1e999999999',
    '1e999999',
    '1e19',
    '12345678901234567890',
    '123456789012345678901234567890.0',
]


@pytest.mark.usefixtures('_no_int_calls')
@pytest.mark.parametrize('batch_size', SIZES_BEYOND_EVERY_LENGTH)
def test_batcher_size_beyond_every_length_is_not_converted(
    batch_size: str,
) -> None:
    """Batch by a huge whole ``Decimal`` without writing it out as an int."""
    # No batch ever gets that long, so everything is one batch, as in
    # 4.2.2. The int of `1e999999999` has a billion digits.
    size: typing.Any = _NoInt(batch_size)

    outcome: types.Any = list(python_utils.batcher(range(5), size))
    assert outcome == [[0, 1, 2, 3, 4]]


@pytest.mark.usefixtures('_no_int_calls')
@pytest.mark.asyncio
@pytest.mark.parametrize('batch_size', SIZES_BEYOND_EVERY_LENGTH)
@pytest.mark.parametrize('interval', [None, 10])
async def test_abatcher_size_beyond_every_length_is_not_converted(
    batch_size: str, interval: int | None
) -> None:
    """Batch by a huge whole ``Decimal`` without writing it out as an int."""
    batches: list[list[int]] = [
        batch
        async for batch in python_utils.abatcher(
            FutureIterator(5),
            typing.cast(typing.Any, _NoInt(batch_size)),
            interval=interval,
        )
    ]

    assert batches == [[0, 1, 2, 3, 4]]


@pytest.mark.usefixtures('_no_int_calls')
@pytest.mark.parametrize(
    'batch_size',
    [
        *COMPACT_SIZES_BELOW_ONE,
        '12345678901234567890.5',
        '1e19',
        '2.5',
        'Infinity',
        '-Infinity',
    ],
)
def test_batcher_rejects_decimal_size_without_converting_it(
    batch_size: str,
) -> None:
    """Raise ``ValueError`` for a ``Decimal`` that is no usable size."""
    if batch_size == '1e19':
        # A whole number is a size. This one has a fraction far behind it.
        batch_size = '10000000000000000000.000000000000000000001'
    source = iter(range(3))
    batcher = python_utils.batcher(
        source, typing.cast(typing.Any, _NoInt(batch_size))
    )

    with pytest.raises(ValueError, match='batch_size must be an integer'):
        next(batcher)

    outcome: types.Any = list(source)
    assert outcome == [0, 1, 2]


@pytest.mark.parametrize(
    'batch_size,lengths',
    [
        ('1', [1, 1, 1, 1, 1]),
        ('2', [2, 2, 1]),
        ('2.0', [2, 2, 1]),
        ('20e-1', [2, 2, 1]),
        ('0.2e1', [2, 2, 1]),
        # More digits than the context below keeps.
        ('12', [5]),
        ('4.00000000000000000000', [4, 1]),
    ],
)
def test_batcher_decimal_size_in_small_context(
    batch_size: str, lengths: list[int]
) -> None:
    """Read a ``Decimal`` size exactly, whatever the decimal context is."""
    context: decimal.Context = decimal.Context(prec=1, Emax=1, Emin=-1)
    context.traps[decimal.Inexact] = True
    context.traps[decimal.Rounded] = True
    size: typing.Any = decimal.Decimal(batch_size)
    with decimal.localcontext(context) as active:
        batches: list[list[int]] = list(python_utils.batcher(range(5), size))

        assert not any(active.flags.values())

    assert [len(batch) for batch in batches] == lengths


class _BrokenInt:
    """A number by its methods, whose ``__int__`` returns no int."""

    def __int__(self) -> int:
        """Return text, which makes ``int()`` raise ``TypeError``."""
        return typing.cast(int, 'two')


def test_batcher_rejects_size_that_int_refuses() -> None:
    """Raise the ``TypeError`` of the size when ``int()`` raises its own."""
    source = iter(range(3))
    batcher = python_utils.batcher(
        source, typing.cast(typing.Any, _BrokenInt())
    )

    with pytest.raises(TypeError, match='batch_size must be an integer'):
        next(batcher)

    outcome: types.Any = list(source)
    assert outcome == [0, 1, 2]


def test_batch_size_type_error_writes_no_value_with_its_own_hooks() -> None:
    """Write the size and its class without their ``repr`` (R9-ERROR-01)."""
    message: str = 'batch_size must be an integer of at least 1, not {cls}: '
    with pytest.raises(TypeError, match=loud.exactly(message + '{value}')):
        next(python_utils.batcher(range(3), loud.value()))


class _LoudList(types.List[int]):
    """An empty list whose ``repr`` raises."""

    def __repr__(self) -> str:
        """Raise instead of writing the list."""
        raise loud.LoudError('repr of the list')


@pytest.mark.asyncio
async def test_abatcher_interval_error_writes_no_list_with_its_repr() -> None:
    """Raise the ``TypeError`` for a list interval (TIME-R8-04)."""
    interval: types.Any = _LoudList()
    source: types.AsyncIterator[int] = python_utils.acount(stop=3)
    batches: types.AsyncGenerator[types.List[int], None] = (
        python_utils.abatcher(source, 2, interval=interval)
    )
    message: str = (
        "Unknown type <class '_python_utils_tests.test_generators._LoudList'>"
        ': []'
    )
    with pytest.raises(TypeError, match=loud.exactly(message)):
        await batches.__anext__()


#: The comparisons, truth and conversions that a lying size answers wrongly.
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
    '__trunc__',
)


def lying_size(base: type, calls: types.List[str]) -> type:
    """Return a subclass of ``base`` whose comparisons and conversions lie.

    Each records its name in ``calls``. A comparison says ``False``,
    ``__bool__`` says ``False`` and a conversion says ``1``.
    """

    def method(name: str) -> types.Callable[..., object]:
        """Return a method that records ``name`` and lies."""

        def lie(self: object, *args: object) -> object:
            """Record the call and give a wrong answer."""
            calls.append(name)
            if name in ('__float__',):
                return 1.0
            if name in ('__int__', '__index__', '__trunc__'):
                return 1
            return False

        return lie

    namespace: types.Dict[str, object] = {
        name: method(name) for name in LYING_METHODS
    }
    namespace['__hash__'] = base.__hash__
    return type(f'Lying{base.__name__}', (base,), namespace)


#: A size of two of every built-in number type, as base and value.
SIZES_OF_TWO: types.List[types.Tuple[type, object]] = [
    (int, 2),
    (float, 2.0),
    (decimal.Decimal, '2'),
    (fractions.Fraction, 2),
    (complex, 2),
]


@pytest.mark.parametrize('base,value', SIZES_OF_TWO, ids=repr)
def test_batcher_reads_a_size_by_its_stored_value(
    base: type, value: object
) -> None:
    """Never ask a size subclass to compare or convert (TIME-R9-2)."""
    calls: types.List[str] = []
    size: types.Any = lying_size(base, calls)(value)

    outcome: types.Any = list(python_utils.batcher(range(5), size))
    assert outcome == [[0, 1], [2, 3], [4]]
    assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize('interval', [None, 10])
@pytest.mark.parametrize('base,value', SIZES_OF_TWO, ids=repr)
async def test_abatcher_reads_a_size_by_its_stored_value(
    base: type, value: object, interval: types.Optional[int]
) -> None:
    """Never ask a size subclass to compare or convert (TIME-R9-2)."""
    calls: types.List[str] = []
    size: types.Any = lying_size(base, calls)(value)
    batches: types.List[types.List[int]] = [
        batch
        async for batch in python_utils.abatcher(
            FutureIterator(5), size, interval
        )
    ]

    assert batches == [[0, 1], [2, 3], [4]]
    assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'base,value',
    [(int, 0), (float, 0.0), (decimal.Decimal, '0'), (fractions.Fraction, 0)],
    ids=repr,
)
async def test_abatcher_reads_a_size_below_one_by_its_stored_value(
    base: type, value: object
) -> None:
    """Read a size of zero subclass as no limit, without its hooks."""
    calls: types.List[str] = []
    size: types.Any = lying_size(base, calls)(value)
    batches: types.List[types.List[int]] = [
        batch
        async for batch in python_utils.abatcher(FutureIterator(5), size, 10)
    ]

    assert batches == [[0, 1, 2, 3, 4]]
    assert calls == []


class _IntOnly:
    """A number for `int()` alone, by `__int__`."""

    def __init__(self, value: float) -> None:
        """Store the value."""
        self.value: float = value

    def __int__(self) -> int:
        """Convert to the int below the value."""
        return int(self.value)

    def __eq__(self, other: object) -> bool:
        """Equal the same number."""
        return self.value == other

    def __hash__(self) -> int:
        """Hash as the value."""
        return hash(self.value)


@pytest.mark.parametrize('value,expected', [(2, [[0, 1], [2]]), (2.5, None)])
def test_batcher_reads_an_int_only_size_once(
    value: float, expected: types.Optional[types.List[types.List[int]]]
) -> None:
    """Take a size that only `int()` reads when it equals that int."""
    size: types.Any = _IntOnly(value)
    if expected is None:
        with pytest.raises(ValueError, match='batch_size must be an integer'):
            list(python_utils.batcher(range(3), size))
    else:
        outcome: types.Any = list(python_utils.batcher(range(3), size))
        assert outcome == expected


def test_batcher_judges_the_size_by_its_type() -> None:
    """Refuse a size of another type without asking its ``__class__``."""
    with pytest.raises(TypeError):
        list(python_utils.batcher(range(3), pretend.value()))


@pytest.mark.asyncio
async def test_abatcher_judges_the_size_by_its_type() -> None:
    """Refuse a size of another type without asking its ``__class__``."""

    async def source() -> types.AsyncGenerator[int, None]:
        """Yield one item."""
        yield 0

    with pytest.raises(TypeError):
        await python_utils.abatcher(source(), pretend.value()).__anext__()


def test_batcher_fraction_size_of_any_load() -> None:
    """Take a ``Fraction`` size of any load, by its slots (R13-B)."""
    size: types.Any = pretend.other_fractions().Fraction(4, 2)
    batches: list[list[int]] = list(
        python_utils.generators.batcher(range(5), size)
    )

    assert batches == [[0, 1], [2, 3], [4]]
