from __future__ import annotations

import asyncio

import pytest

from api_ingest.framework.concurrency import RateLimiter, SingleFlight


async def test_rate_limiter_spaces_calls() -> None:
    limiter = RateLimiter(rate_per_second=50)  # one slot every 20 ms
    loop = asyncio.get_running_loop()
    started = loop.time()
    await asyncio.gather(*(limiter.acquire() for _ in range(5)))
    assert loop.time() - started >= 0.075  # slots at 0, 20, 40, 60, 80 ms


def test_rate_limiter_rejects_non_positive_rate() -> None:
    with pytest.raises(ValueError, match="positive"):
        RateLimiter(0)


async def test_single_flight_collapses_concurrent_calls() -> None:
    flight = SingleFlight()
    calls = 0

    async def work() -> int:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return 42

    results = await asyncio.gather(*(flight.do("k", work) for _ in range(10)))
    assert results == [42] * 10
    assert calls == 1
    assert flight.inflight == 0


async def test_single_flight_runs_again_after_completion() -> None:
    flight = SingleFlight()
    calls = 0

    async def work() -> int:
        nonlocal calls
        calls += 1
        return calls

    assert await flight.do("k", work) == 1
    assert await flight.do("k", work) == 2


async def test_single_flight_shares_exceptions() -> None:
    flight = SingleFlight()

    async def fail() -> None:
        await asyncio.sleep(0.01)
        raise RuntimeError("upstream down")

    results = await asyncio.gather(*(flight.do("k", fail) for _ in range(3)), return_exceptions=True)
    assert all(isinstance(r, RuntimeError) for r in results)


async def test_cancelled_waiter_does_not_cancel_shared_work() -> None:
    flight = SingleFlight()
    release = asyncio.Event()

    async def work() -> str:
        await release.wait()
        return "done"

    first = asyncio.create_task(flight.do("k", work))
    second = asyncio.create_task(flight.do("k", work))
    await asyncio.sleep(0)
    first.cancel()
    release.set()
    assert await second == "done"
    with pytest.raises(asyncio.CancelledError):
        await first


async def test_failure_with_no_waiters_left_is_not_reported_as_unretrieved() -> None:
    flight = SingleFlight()
    release = asyncio.Event()

    async def fail() -> None:
        await release.wait()
        raise RuntimeError("nobody is listening")

    waiter = asyncio.create_task(flight.do("k", fail))
    await asyncio.sleep(0)
    waiter.cancel()
    release.set()
    for _ in range(5):  # let the shared task finish and its done-callback run
        await asyncio.sleep(0)
    assert flight.inflight == 0
