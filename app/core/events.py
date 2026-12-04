"""进程内事件总线（SSE 广播）。"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

logger = logging.getLogger(__name__)


class EventBus:
    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue] = set()
        self._lock = asyncio.Lock()

    async def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=500)
        async with self._lock:
            self._subscribers.add(queue)
        return queue

    async def unsubscribe(self, queue: asyncio.Queue) -> None:
        async with self._lock:
            self._subscribers.discard(queue)

    def publish(self, event: str, data: dict[str, Any]) -> None:
        """同步发布；慢客户端丢最旧事件，绝不阻塞业务。"""
        if not self._subscribers:
            return
        payload = (event, data)
        for queue in list(self._subscribers):
            try:
                if queue.full():
                    try:
                        queue.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                queue.put_nowait(payload)
            except Exception:
                logger.debug("事件投递失败，忽略该订阅者", exc_info=True)


bus = EventBus()


def sse_format(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def sse_stream(queue: asyncio.Queue):
    """FastAPI StreamingResponse 生成器。"""
    yield ": connected\n\n"
    try:
        while True:
            try:
                event, data = await asyncio.wait_for(queue.get(), timeout=20)
            except TimeoutError:
                yield ": ping\n\n"
                continue
            yield sse_format(event, data)
    except asyncio.CancelledError:
        raise
    finally:
        await bus.unsubscribe(queue)
