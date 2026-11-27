"""
This module provides generator utilities for batching items from
iterables and async iterables.

Functions:
    abatcher(generator, batch_size=None, interval=None):
        Asyncio generator wrapper that returns items with a given batch
        size or interval (whichever is reached first).

    batcher(iterable, batch_size=10):
        Generator wrapper that returns items with a given batch size.
"""

import asyncio
import collections.abc
import time
import typing
import warnings

import python_utils
from python_utils import _aliases, _durations

#: Element type of the iterables being batched.
_T = typing.TypeVar('_T')


def _warn_nonpositive_batch_size(
    batch_size: int | None, interval: _aliases.delta_type | None = None
) -> None:
    """Warn for a size below 1 that is used without an interval.

    The size itself is left alone, so 4.x keeps its results: with an
    interval, a size of 0 still yields an empty batch for an idle interval.
    """
    try:
        nonpositive: bool = batch_size is not None and batch_size < 1
    except TypeError:
        # A size that does not compare with 1 never matched a batch length
        # either, so it keeps its 4.x result.
        return
    if nonpositive and not interval:
        warnings.warn(
            'batch_size must be greater than zero; sizes below 1 are '
            'deprecated and will raise ValueError in python-utils 5.0',
            DeprecationWarning,
            stacklevel=3,
        )


async def _cancel(pending: set[asyncio.Future[_T]]) -> None:
    """Cancel the items that are still on their way and wait for them.

    Args:
        pending: The unfinished futures to cancel. An empty set is fine.
    """
    if not pending:
        # Nothing is on its way. This also covers a batcher that is closed
        # by the garbage collector after its event loop is gone.
        return

    for future in pending:
        future.cancel()

    # Waiting lets the cancellation reach the generator. A cancelled item is
    # of no use to anyone. An error that the generator raises while it is
    # being cancelled is reported to the event loop, because raising it here
    # would replace the cancellation of the consumer.
    outcomes: list[_T | BaseException] = await asyncio.gather(
        *pending, return_exceptions=True
    )
    for outcome in outcomes:
        # A generator that returns when it is cancelled ends its item with
        # `StopAsyncIteration`, which is no failure.
        if isinstance(outcome, Exception) and not isinstance(
            outcome, StopAsyncIteration
        ):
            asyncio.get_running_loop().call_exception_handler(
                {
                    'message': 'abatcher source failed while being cancelled',
                    'exception': outcome,
                }
            )


def _interval_to_seconds(interval: _aliases.delta_type) -> float:
    """Convert the interval of ``abatcher`` to seconds.

    Raises:
        ValueError: If the interval is negative or nan. A wait with such a
            timeout returns at once, so every item would leave on its own.
    """
    interval_s: float = _durations.to_seconds(
        python_utils.delta_to_seconds(interval), 'interval'
    )
    if interval_s < 0:
        raise ValueError(f'interval must not be negative: {interval!r}')
    return interval_s


def _wait_timeout(interval_s: float, deadline: float | None) -> float | None:
    """Return how long the next wait for an item may take.

    Args:
        interval_s: The interval in seconds.
        deadline: When the current batch is due, None without such a batch.

    Returns:
        The timeout in seconds. None for an infinite interval, which never
        ends: the wait gets no timer at all, and only the size and the end
        of the source flush a batch.
    """
    if interval_s == _durations.INFINITY:
        return None
    if deadline is None:
        return interval_s
    return max(0.0, deadline - time.perf_counter())


async def abatcher(
    generator: collections.abc.AsyncGenerator[_T, None]
    | collections.abc.AsyncIterator[_T],
    batch_size: int | None = None,
    interval: _aliases.delta_type | None = None,
) -> collections.abc.AsyncGenerator[list[_T], None]:
    """
    Asyncio generator wrapper that returns items with a given batch size or
    interval (whichever is reached first).

    Stopping early while the next item is still on its way cancels the
    request for it. A source that is an async generator ends at that point.
    A source with nothing on its way stays usable.

    Items arriving within an interval share its deadline. Waiting for the
    next item does not restart the interval of a nonempty batch.

    Args:
        generator: The async generator or iterator to batch.
        batch_size (typing.Optional[int], optional): The number of items per
            batch. Defaults to None. With an interval, None or a value below
            1 means no size limit. Without an interval, sizes below 1 are
            deprecated and will raise ValueError in version 5.0.
        interval (typing.Optional[_aliases.delta_type], optional): The time
            interval to wait before yielding a batch. Defaults to None.
            None, 0 and timedelta(0) mean that there is no interval. A
            negative or nan interval raises ValueError when iteration
            begins, before any source item is consumed. An
            infinite interval, or an int that is too large for a float such
            as `10**400`, never ends: the batches are flushed by their size
            and at the end of the source.

    Yields:
        collections.abc.AsyncGenerator[list[_T], None]: A generator that yields
        batches of items.

    Raises:
        ValueError: If neither a batch_size nor an interval is given. It is
            raised when iteration begins, before any source item is
            consumed.

    Warns:
        DeprecationWarning: If batch_size is below 1 without an interval.
            The existing behavior is preserved until version 5.0.
    """
    _warn_nonpositive_batch_size(batch_size, interval)

    batch: list[_T] = []

    if not (batch_size or interval):
        # Not an `assert`: `python -O` drops those, and the call then ran
        # as one batch without any limit.
        raise ValueError('Must specify either batch_size or interval')

    # If interval is specified, use it to determine when to yield the batch
    # Alternatively set a really long timeout to keep the code simpler
    interval_s: float
    if interval:
        interval_s = _interval_to_seconds(interval)
    else:
        # Set the timeout to 10 years
        interval_s = 60 * 60 * 24 * 365 * 10.0

    next_yield: float = time.perf_counter() + interval_s

    done: set[asyncio.Future[_T]]
    pending: set[asyncio.Future[_T]] = set()

    try:
        while True:
            try:
                if not pending:
                    # Store the task before waiting for it. A cancellation
                    # during the wait still finds it in the `finally` below.
                    # `ensure_future` takes every awaitable, where
                    # `create_task` insists on a coroutine.
                    pending = {asyncio.ensure_future(generator.__anext__())}

                timeout: float | None = _wait_timeout(
                    interval_s, next_yield if interval and batch else None
                )

                done, pending = await asyncio.wait(
                    pending,
                    timeout=timeout,
                    return_when=asyncio.FIRST_COMPLETED,
                )

                if done:
                    batch.extend(result.result() for result in done)

            except StopAsyncIteration:
                if batch:
                    yield batch

                break

            if batch_size is not None and len(batch) == batch_size:
                yield batch
                batch = []
                # A full batch starts a new interval as well. Otherwise the
                # next item is flushed on its own once the old one ran out.
                next_yield = time.perf_counter() + interval_s

            # A wait that ends without an item ran out of the deadline, so the
            # batch is due. An item that arrives at the deadline joins it.
            if (
                interval
                and batch
                and (not done or time.perf_counter() > next_yield)
            ):
                yield batch
                batch = []
                # Always set the next yield time to the current time. If the
                # loop is running slow due to blocking functions we do not
                # want to burst too much
                next_yield = time.perf_counter() + interval_s
    finally:
        # The consumer can stop while the next item is still on its way: an
        # early `break`, `aclose()` or a cancellation. Without this the task
        # keeps running, takes the next item from the generator and nobody
        # ever receives it.
        await _cancel(pending)


def batcher(
    iterable: collections.abc.Iterable[_T],
    batch_size: int = 10,
) -> collections.abc.Generator[list[_T], None, None]:
    """
    Generator wrapper that returns items with a given batch size.

    Args:
        iterable (collections.abc.Iterable[_T]): The iterable to batch.
        batch_size (int, optional): The number of items per batch. Defaults
            to 10. Sizes below 1 are deprecated and will raise ValueError in
            version 5.0. Until then, they yield all items in a single batch,
            or no batches for an empty iterable.

    Yields:
        collections.abc.Generator[list[_T], None, None]: A generator that
            yields batches of items.

    Warns:
        DeprecationWarning: If batch_size is below 1. The warning is issued
            when iteration begins, before consuming any source items.
    """
    _warn_nonpositive_batch_size(batch_size)

    batch: list[_T] = []
    for item in iterable:
        batch.append(item)
        if len(batch) == batch_size:
            yield batch
            batch = []

    if batch:
        yield batch
