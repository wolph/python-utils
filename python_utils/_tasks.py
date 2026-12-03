"""Tasks that async cleanup cancels, and the bounded wait for them.

Cleanup cancels the tasks it owns and waits for them at most
``CANCEL_TIMEOUT`` seconds. A task that delays or ignores its cancellation
longer stays referenced in ``ABANDONED`` until it ends, and its outcome is
retrieved then, so the event loop never warns that an exception was never
retrieved.
"""

import asyncio
import collections.abc
import typing

from python_utils import _special

#: The longest time, in seconds, that cleanup waits for a task it cancelled.
#: A source that delays or ignores its cancellation longer is left running:
#: its task stays referenced in ``ABANDONED`` and its outcome is retrieved
#: when it ends. A module constant, so a test can shorten it.
CANCEL_TIMEOUT: float = 5.0

#: The tasks that cleanup stopped waiting for, each kept until it ends,
#: under its ``id``: a Future of the caller need not be hashable
#: (TIME-R10-02). The event loop holds only a weak reference to a task.
ABANDONED: dict[int, asyncio.Future[typing.Any]] = {}


def report_outcome(future: asyncio.Future[typing.Any], message: str) -> None:
    """Retrieve the outcome of a cancelled request and report an error.

    The outcome is told by the state of the future itself: an item that
    the source returned is no failure, also when it is an exception object,
    and neither is a cancellation. A generator that returns when it is
    cancelled ends its item with ``StopAsyncIteration``, which is no
    failure either. Any other error that the source raised is reported to
    the event loop under ``message``, because raising it from cleanup would
    replace the cancellation or the exit of the consumer.
    """
    if future.cancelled():
        return
    error: BaseException | None = future.exception()
    if error is None or _special.is_a(error, StopAsyncIteration):
        return
    future.get_loop().call_exception_handler(
        {'message': message, 'exception': error}
    )


def _abandon(future: asyncio.Future[typing.Any], message: str) -> None:
    """Keep a future that cleanup stopped waiting for until it ends.

    Its outcome is retrieved and reported by ``report_outcome`` then, so
    the event loop never warns that its exception was never retrieved.
    """
    ABANDONED[id(future)] = future

    def ended(done: asyncio.Future[typing.Any]) -> None:
        """Let go of the future and retrieve its outcome."""
        ABANDONED.pop(id(done), None)
        report_outcome(done, message)

    future.add_done_callback(ended)


async def wait_at_most(
    futures: collections.abc.Collection[asyncio.Future[typing.Any]],
    timeout: float,
) -> None:
    """Wait until every future is done, or ``timeout`` seconds have passed.

    Built on done callbacks and a timer, so the wait neither cancels the
    futures nor retrieves their outcome, and cancelling the waiting task
    ends only the wait.
    """
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    waiter: asyncio.Future[None] = loop.create_future()

    def wake() -> None:
        """End the wait, once."""
        if not waiter.done():
            waiter.set_result(None)

    def finished(_: asyncio.Future[typing.Any]) -> None:
        """End the wait when the last future is done."""
        if all(future.done() for future in futures):
            wake()

    future: asyncio.Future[typing.Any]
    for future in futures:
        future.add_done_callback(finished)
    timer: asyncio.TimerHandle = loop.call_later(timeout, wake)
    try:
        if not all(future.done() for future in futures):
            await waiter
    finally:
        timer.cancel()
        for future in futures:
            future.remove_done_callback(finished)


async def cancel_within(
    futures: collections.abc.Collection[asyncio.Future[typing.Any]],
    message: str,
) -> set[asyncio.Future[typing.Any]]:
    """Cancel futures and wait for them, at most ``CANCEL_TIMEOUT`` seconds.

    Waiting lets the cancellation reach the source. A future that is not
    done when the time is up stays referenced until it ends, and its
    outcome is then retrieved and reported under ``message``. When the wait
    itself is cancelled, the futures that are done are retrieved and
    reported that way too, the others are kept the same way, and the
    cancellation is raised.

    Returns:
        The futures that were done in time. Their outcome is for the
        caller to retrieve.
    """
    return set(await _cancel_all(futures, message))


async def cancel_one(future: asyncio.Future[typing.Any], message: str) -> bool:
    """Cancel one future and wait for it, as ``cancel_within`` does.

    The future is never hashed, so a Future of a class that cannot be
    hashed is cancelled and waited for as well (TIME-R10-02).

    Returns:
        Whether the future was done in time. Its outcome is for the caller
        to retrieve then.
    """
    finished: list[asyncio.Future[typing.Any]] = await _cancel_all(
        (future,), message
    )
    return bool(finished)


async def _cancel_all(
    futures: collections.abc.Collection[asyncio.Future[typing.Any]],
    message: str,
) -> list[asyncio.Future[typing.Any]]:
    """Cancel futures and wait for them, without hashing any of them.

    Returns:
        The futures that were done in time, in the order of ``futures``.
    """
    future: asyncio.Future[typing.Any]
    for future in futures:
        future.cancel()
    try:
        await wait_at_most(futures, CANCEL_TIMEOUT)
    except BaseException:
        for future in futures:
            if future.done():
                report_outcome(future, message)
            else:
                _abandon(future, message)
        raise
    finished: list[asyncio.Future[typing.Any]] = []
    for future in futures:
        if future.done():
            finished.append(future)
        else:
            _abandon(future, message)
    return finished
