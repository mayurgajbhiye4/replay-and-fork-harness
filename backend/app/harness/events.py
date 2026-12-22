from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any


class RunEventBus:
    """In-memory asyncio.Queue pub/sub for live Server-Sent Events (SSE)."""

    def __init__(self) -> None:
        self._subscribers: dict[str, list[asyncio.Queue[dict[str, Any]]]] = defaultdict(list)

    async def publish(self, run_id: str, event_type: str, payload: dict[str, Any]) -> None:
        queues = list(self._subscribers.get(run_id, ()))
        if not queues:
            return
        message = {"event": event_type, "data": payload}
        for queue in queues:
            await queue.put(message)

    @asynccontextmanager
    async def subscribe(self, run_id: str) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._subscribers[run_id].append(queue)
        try:
            yield queue
        finally:
            subs = self._subscribers.get(run_id)
            if subs and queue in subs:
                subs.remove(queue)
            if subs == []:
                self._subscribers.pop(run_id, None)


event_bus = RunEventBus()
