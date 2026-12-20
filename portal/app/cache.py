"""A tiny async TTL cache so page refreshes don't hammer CA01 or the Proxmox API."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable


class TtlCache[T]:
    def __init__(self, ttl_seconds: float, clock: Callable[[], float] = time.monotonic):
        self._ttl = ttl_seconds
        self._clock = clock
        self._value: T | None = None
        self._stamp: float | None = None
        self._lock = asyncio.Lock()

    async def get(self, load: Callable[[], Awaitable[T]]) -> T:
        async with self._lock:
            now = self._clock()
            if self._stamp is None or now - self._stamp >= self._ttl:
                self._value = await load()
                self._stamp = now
            return self._value  # type: ignore[return-value]
