"""Bounded waits for the tests that run a consumer next to its source."""

import asyncio

import pytest

from python_utils import types

#: How long a test waits for a source to start, in seconds. A source starts
#: within a few turns of the event loop, so this only bounds a failure.
START_BOUND: float = 1.0


async def wait_until_started(
    started: asyncio.Event, consumer: 'asyncio.Future[types.Any]'
) -> None:
    """
    Wait a short while until ``started`` is set or ``consumer`` is done.

    A consumer that ends first raises its own exception here, or fails the
    test when it returned a value instead. When neither happens within
    ``START_BOUND`` seconds, the test fails as well.
    """
    waiting: asyncio.Future[types.Any] = asyncio.ensure_future(started.wait())
    done: types.Set[asyncio.Future[types.Any]] = set()
    try:
        done, _ = await asyncio.wait(
            {consumer, waiting},
            timeout=START_BOUND,
            return_when=asyncio.FIRST_COMPLETED,
        )
    finally:
        await finish(waiting)

    if consumer in done:
        result: types.Any = consumer.result()
        pytest.fail(
            f'the consumer returned {result!r} before the source began'
        )
    if waiting not in done:
        pytest.fail(f'the source did not begin within {START_BOUND} seconds')


async def finish(*tasks: 'asyncio.Future[types.Any]') -> None:
    """
    Cancel every task that is still running and wait until all have ended.

    Their results and exceptions are collected, so the exception of a task
    that the test did not await is never reported as unretrieved.
    """
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
