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
import decimal
import sys
import time
import typing

import python_utils
from python_utils import _aliases, _durations, _special

#: Element type of the iterables being batched.
_T = typing.TypeVar('_T')

#: The methods through which `int()` converts a number.
_INT_METHODS: tuple[str, ...] = ('__int__', '__index__', '__trunc__')


def _wrong_batch_size_type(batch_size: typing.Any) -> TypeError:
    """Build the error for a batch size that is not a real number."""
    return TypeError(
        'batch_size must be an integer of at least 1, not '
        f'{_special.describe_class(batch_size)}: '
        f'{_special.describe(batch_size)}'
    )


def _has_int_method(value: object) -> bool:
    """Tell whether ``int()`` finds a method to convert the value with."""
    return any(hasattr(type(value), method) for method in _INT_METHODS)


def _check_batch_size_type(batch_size: typing.Any) -> typing.Any:
    """Raise ``TypeError`` for a batch size that is not a real number.

    Nothing is converted here. `int()` decides what a number is, by the
    methods it calls, and text is refused although `int()` reads it.

    Returns:
        The number to convert: the size itself, or the real part of a
        complex size without an imaginary part.

    Raises:
        TypeError: If the size is not a number, or has an imaginary part.
    """
    number: typing.Any = batch_size
    if isinstance(batch_size, complex) and not batch_size.imag:
        # `2 + 0j` equals 2 and always batched by two. `int()` refuses it.
        number = batch_size.real
    if isinstance(
        number, (str, bytes, bytearray, complex)
    ) or not _has_int_method(number):
        raise _wrong_batch_size_type(batch_size)
    return number


def _decimal_to_size(number: decimal.Decimal) -> int | None:
    """Return the int of at least 1 that a ``Decimal`` equals, if any.

    A ``Decimal`` can be compact and huge: the int of ``1e999999999`` has
    a billion digits. Its value is settled by asking and comparing, and
    only a whole number that a batch can be as long as is converted. The
    conversion is that of ``Decimal`` itself, which reads the stored
    value: ``int()`` would ask a subclass for its own ``__int__``.
    """
    if not number.is_finite() or number < 1:
        return None
    if number != number.to_integral_value():
        return None
    if number > sys.maxsize:
        # No batch is ever that long. The longest length there is batches
        # the same way.
        return sys.maxsize
    return decimal.Decimal.__int__(number)


def _number_to_int(number: typing.Any) -> int:
    """Convert a checked size with ``int()``, a ``Fraction`` by its value.

    ``int()`` asks a subclass of ``Fraction`` for its own ``__int__``, or
    ``__trunc__`` on Python 3.10, which can say something else than the
    value that the length checks of 4.2.2 compared with.
    ``Fraction.__trunc__`` reads the stored numerator and denominator on
    every supported version.
    """
    import fractions

    if isinstance(number, fractions.Fraction):
        return fractions.Fraction.__trunc__(number)
    return int(number)


def _batch_size_to_int(batch_size: typing.Any) -> int | None:
    """Return the int of at least 1 that a batch size equals, if any.

    Returns:
        None for a size that equals no such int: one with a fraction, one
        below 1, nan and the infinities.

    Raises:
        TypeError: If the size is not a number, or has an imaginary part.
    """
    # An int or a float of a subclass is read by the value it stores, the
    # one its length checks compared with in 4.2.2, not by its own
    # `__int__`.
    number: typing.Any = _special.stored_number(
        _check_batch_size_type(batch_size)
    )
    if isinstance(number, decimal.Decimal):
        return _decimal_to_size(number)
    size: int
    try:
        size = _number_to_int(number)
    except TypeError:
        raise _wrong_batch_size_type(batch_size) from None
    except (ValueError, OverflowError):
        # nan and the infinities.
        return None
    return size if size == batch_size and size >= 1 else None


def _checked_batch_size(batch_size: typing.Any) -> int:
    """Return the batch size as an int, or raise when it is not one.

    A batch is full when its length equals the size, so the size has to
    equal an integer of at least 1. ``2``, ``True``, ``2.0``,
    ``Decimal(2)`` and ``2 + 0j`` do. A size such as ``2.5`` or infinity
    never equals a length, and the batch would grow until the source ends.

    Raises:
        TypeError: If the size is not a number, or has an imaginary part.
        ValueError: If the size does not equal an integer of at least 1.
    """
    size: int | None = _batch_size_to_int(batch_size)
    if size is None:
        raise ValueError(
            'batch_size must be an integer of at least 1: '
            f'{_special.describe(batch_size)}'
        )
    return size


def _abatcher_batch_size(
    batch_size: typing.Any, has_interval: bool
) -> typing.Any:
    """Check the batch size of ``abatcher``, which may have an interval.

    Args:
        batch_size: The size as it was passed in.
        has_interval: Whether the interval, after it was checked and
            converted, is a real one and not zero.

    Returns:
        The size as an int. With an interval, None stays None and a size
        below 1 is returned as it is: both mean that there is no size
        limit, and a size of 0 keeps yielding an empty batch for an idle
        interval.

    Raises:
        TypeError: If the size is not a number, or has an imaginary part.
        ValueError: If the size does not equal an integer of at least 1,
            or if there is neither a size nor an interval.
    """
    number: typing.Any = batch_size
    if batch_size is not None:
        # The type of a size that was passed in is checked before anything
        # reads it as a missing one: `''` and `[]` are as false as None.
        # A complex size without an imaginary part comes back as its real
        # part, which is the one that compares with 1.
        number = _check_batch_size_type(batch_size)
    if has_interval:
        if batch_size is None:
            return None
        unlimited: bool
        try:
            # A nan is asked for first: comparing a `Decimal` nan raises
            # `decimal.InvalidOperation` in the default context. The size
            # is compared and not converted: below 1 it is never used as
            # a number of items.
            unlimited = not _special.is_nan(number) and number < 1
        except TypeError:
            unlimited = False
        if unlimited:
            # Returned as it was passed in: an empty batch has the length
            # 0, which equals a size of `0j` as it equals 0.
            return batch_size
    elif not batch_size:
        # Not an `assert`: `python -O` drops those, and the call then ran
        # as one batch without any limit.
        raise ValueError('Must specify either batch_size or interval')
    return _checked_batch_size(batch_size)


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
        raise ValueError(
            f'interval must not be negative: {_special.describe(interval)}'
        )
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
            batch. Defaults to None. It has to equal an integer of at least
            1: 2, True, 2.0 and Decimal(2) are accepted and converted to
            int. With an interval, None or a value below 1 means no size
            limit.
        interval (typing.Optional[_aliases.delta_type], optional): The time
            interval to wait before yielding a batch. Defaults to None.
            None, 0 and timedelta(0) mean that there is no interval. Any
            other type than a timedelta, an int or a float raises
            TypeError, also a value as false as '' or Decimal(0). A
            negative or nan interval raises ValueError when iteration
            begins, before any source item is consumed. An
            infinite interval, or an int that is too large for a float such
            as `10**400`, never ends: the batches are flushed by their size
            and at the end of the source.

    Yields:
        collections.abc.AsyncGenerator[list[_T], None]: A generator that yields
        batches of items.

    Raises:
        ValueError: If neither a batch_size nor an interval is given, or if
            the batch_size does not equal an integer of at least 1, such as
            2.5, infinity or, without an interval, a size below 1.
        TypeError: If the batch_size is not a number, or if the interval
            is not a timedelta, an int or a float.

    Both are raised when iteration begins, before any source item is
    consumed.
    """
    batch: list[_T] = []

    # If interval is specified, use it to determine when to yield the batch
    # Alternatively set a really long timeout to keep the code simpler
    # Every interval that was passed in is checked, also one that is as
    # false as zero: `''` and `[]` are no interval of zero seconds. Only
    # the converted seconds tell whether there is an interval.
    interval_s: float = 0.0
    if interval is not None:
        interval_s = _interval_to_seconds(interval)
    has_interval: bool = interval_s != 0
    if not has_interval:
        # Set the timeout to 10 years
        interval_s = 60 * 60 * 24 * 365 * 10.0

    size: int | None = _abatcher_batch_size(batch_size, has_interval)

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
                    interval_s, next_yield if has_interval and batch else None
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

            if size is not None and len(batch) == size:
                yield batch
                batch = []
                # A full batch starts a new interval as well. Otherwise the
                # next item is flushed on its own once the old one ran out.
                next_yield = time.perf_counter() + interval_s

            # A wait that ends without an item ran out of the deadline, so the
            # batch is due. An item that arrives at the deadline joins it.
            if (
                has_interval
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
            to 10. It has to equal an integer of at least 1: 2, True, 2.0
            and Decimal(2) are accepted and converted to int.

    Yields:
        collections.abc.Generator[list[_T], None, None]: A generator that
            yields batches of items.

    Raises:
        ValueError: If batch_size does not equal an integer of at least 1,
            such as 0, 2.5 or infinity.
        TypeError: If batch_size is not a number.

    Both are raised when iteration begins, before any source item is
    consumed.

    >>> list(batcher(range(5), 2))
    [[0, 1], [2, 3], [4]]
    >>> list(batcher(range(5), 2.5))
    Traceback (most recent call last):
        ...
    ValueError: batch_size must be an integer of at least 1: 2.5
    """
    size: int = _checked_batch_size(batch_size)

    batch: list[_T] = []
    for item in iterable:
        batch.append(item)
        if len(batch) == size:
            yield batch
            batch = []

    if batch:
        yield batch
