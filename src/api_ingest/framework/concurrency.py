"""Small asyncio primitives used by the HTTP client and the module executor."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any


class RateLimiter:
    """Spaces calls evenly at ``rate`` per second (a leaky bucket without bursts).

    Third-party APIs publish limits per second or minute. Pacing requests keeps us under them,
    instead of tripping 429s and then backing off.
    """

    def __init__(self, rate_per_second: float) -> None:
        if rate_per_second <= 0:
            raise ValueError("rate_per_second must be positive")
        self._interval = 1.0 / rate_per_second
        self._next_slot = 0.0
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        loop = asyncio.get_running_loop()
        async with self._lock:
            now = loop.time()
            slot = max(now, self._next_slot)
            self._next_slot = slot + self._interval
        if (delay := slot - now) > 0:
            await asyncio.sleep(delay)


class SingleFlight:
    """Collapses concurrent calls that share a key into one execution.

    When a popular result expires from the cache, N simultaneous requests would otherwise each call the
    third party (a "cache stampede"). With single-flight, one call goes out and every waiter shares its
    result or exception.

    The work runs in its own task, so a waiter that is cancelled (for example, its client disconnected)
    does not cancel the work for the others.
    """

    def __init__(self) -> None:
        self._inflight: dict[str, asyncio.Task[Any]] = {}

    @property
    def inflight(self) -> int:
        return len(self._inflight)

    async def do[T](self, key: str, fn: Callable[[], Awaitable[T]]) -> T:
        task: asyncio.Task[T] | None = self._inflight.get(key)
        if task is None:
            task = asyncio.ensure_future(fn())
            self._inflight[key] = task
            task.add_done_callback(lambda t: self._finished(key, t))
        return await asyncio.shield(task)

    def _finished(self, key: str, task: asyncio.Task[Any]) -> None:
        if self._inflight.get(key) is task:
            del self._inflight[key]
        # Mark the exception as retrieved, so it isn't reported as "never retrieved" when every waiter
        # was cancelled.
        if not task.cancelled():
            task.exception()
