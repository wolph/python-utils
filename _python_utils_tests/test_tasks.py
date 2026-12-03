"""Tests for the bounded cleanup of tasks in ``python_utils._tasks``."""

import asyncio

import pytest

from _python_utils_tests import pretend
from python_utils import _tasks, types


@pytest.mark.asyncio
async def test_cancel_within_reports_a_cancelled_wait() -> None:
    """Retrieve every outcome when the bounded wait itself is cancelled."""
    reported: types.List[types.Dict[str, types.Any]] = []
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda _, context: reported.append(context))
    release: asyncio.Event = asyncio.Event()

    async def stubborn() -> None:
        """Ignore one cancellation, then fail once released."""
        try:
            await release.wait()
        except asyncio.CancelledError:
            await release.wait()
        raise RuntimeError('late failure')

    async def failing() -> None:
        """Fail at once when cancelled."""
        try:
            await asyncio.Event().wait()
        finally:
            raise RuntimeError('early failure')

    futures: types.Set[asyncio.Future[types.Any]] = {
        asyncio.ensure_future(stubborn()),
        asyncio.ensure_future(failing()),
    }
    await asyncio.sleep(0)
    waiting: asyncio.Task[types.Any] = asyncio.create_task(
        _tasks.cancel_within(futures, 'cleanup failed')
    )
    try:
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        assert [str(context['exception']) for context in reported] == [
            'early failure'
        ]
        release.set()
        for _ in range(100):
            if not _tasks.ABANDONED:
                break
            await asyncio.sleep(0)
        assert sorted(str(context['exception']) for context in reported) == [
            'early failure',
            'late failure',
        ]
        assert {context['message'] for context in reported} == {
            'cleanup failed'
        }
    finally:
        release.set()
        loop.set_exception_handler(None)


@pytest.mark.asyncio
async def test_cancel_within_returns_the_futures_done_in_time() -> None:
    """Cancel every future and hand back those that ended in time."""

    async def waiting() -> None:
        """Wait until cancelled."""
        await asyncio.Event().wait()

    futures: types.Set[asyncio.Future[types.Any]] = {
        asyncio.ensure_future(waiting()) for _ in range(3)
    }
    await asyncio.sleep(0)
    finished: types.Set[asyncio.Future[types.Any]]
    finished = await _tasks.cancel_within(futures, 'cleanup failed')

    assert finished == futures
    assert all(future.cancelled() for future in futures)


@pytest.mark.asyncio
async def test_report_outcome_judges_the_error_by_its_type() -> None:
    """Report an error without asking its ``__class__``."""
    reported: types.List[types.Dict[str, types.Any]] = []
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda _, context: reported.append(context))
    future: asyncio.Future[types.Any] = loop.create_future()
    error: BaseException = pretend.error()
    future.set_exception(error)
    pretend.arm(error)

    _tasks.report_outcome(future, 'cleanup failed')

    assert [context['exception'] for context in reported] == [error]
