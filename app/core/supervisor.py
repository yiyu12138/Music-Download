"""受监督的后台循环：单轮异常不退出、心跳持久化、watchdog 自动重启。"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from app.core.db import Database

logger = logging.getLogger(__name__)


@dataclass
class LoopState:
    name: str
    factory: Callable[[], Awaitable[None]]
    interval: float
    task: asyncio.Task | None = None
    last_run: float = 0
    last_success: float = 0
    last_error: str = ""
    consecutive_failures: int = 0
    restarts: int = 0
    started_at: float = field(default_factory=time.time)


class Supervisor:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._loops: dict[str, LoopState] = {}
        self._closing = False
        self._watchdog: asyncio.Task | None = None

    def register(self, name: str, factory: Callable[[], Awaitable[None]], interval: float) -> None:
        self._loops[name] = LoopState(name=name, factory=factory, interval=max(1.0, interval))

    def start_all(self) -> None:
        for state in self._loops.values():
            self._start(state)
        self._watchdog = asyncio.create_task(self._watchdog_loop(), name="supervisor.watchdog")

    def _start(self, state: LoopState) -> None:
        state.task = asyncio.create_task(self._run(state), name=f"loop.{state.name}")

    async def _run(self, state: LoopState) -> None:
        while not self._closing:
            state.last_run = time.time()
            try:
                await state.factory()
                state.last_success = time.time()
                state.consecutive_failures = 0
                state.last_error = ""
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                state.consecutive_failures += 1
                state.last_error = f"{type(exc).__name__}: {exc}"[:500]
                logger.exception("后台循环 %s 单轮失败（连续 %s 次）", state.name, state.consecutive_failures)
                await self._persist(state)
            else:
                await self._persist(state)
            try:
                await asyncio.sleep(state.interval)
            except asyncio.CancelledError:
                raise

    async def _persist(self, state: LoopState) -> None:
        try:
            await self.db.set_state(
                f"supervisor.{state.name}",
                {
                    "running": bool(state.task and not state.task.done()),
                    "last_run": state.last_run,
                    "last_success": state.last_success,
                    "last_error": state.last_error,
                    "consecutive_failures": state.consecutive_failures,
                    "restarts": state.restarts,
                    "interval": state.interval,
                    "started_at": state.started_at,
                },
            )
        except Exception:
            logger.debug("写入循环心跳失败", exc_info=True)

    async def _watchdog_loop(self) -> None:
        while not self._closing:
            await asyncio.sleep(30)
            if self._closing:
                return
            for state in self._loops.values():
                if state.task and not state.task.done():
                    continue
                if state.task and state.task.cancelled():
                    continue
                exc = None
                if state.task:
                    try:
                        exc = state.task.exception()
                    except (asyncio.CancelledError, Exception):
                        exc = None
                logger.error("后台循环 %s 已退出，watchdog 重启；异常=%s", state.name, exc)
                state.restarts += 1
                self._start(state)
                await self._persist(state)

    def check_now(self, name: str) -> None:
        """给需要立即执行的循环一个唤醒入口（由循环实现自行轮询）。"""
        state = self._loops.get(name)
        if state and state.task and not state.task.done():
            # 目前监控服务通过自己的 wake event 处理；这里保留接口
            pass

    def snapshot(self) -> dict:
        now = time.time()
        return {
            name: {
                "running": bool(s.task and not s.task.done()),
                "last_run": s.last_run,
                "last_success": s.last_success,
                "last_error": s.last_error,
                "consecutive_failures": s.consecutive_failures,
                "restarts": s.restarts,
                "interval": s.interval,
                "stale_seconds": int(now - s.last_success) if s.last_success else None,
            }
            for name, s in self._loops.items()
        }

    async def stop(self) -> None:
        self._closing = True
        if self._watchdog:
            self._watchdog.cancel()
        tasks = [s.task for s in self._loops.values() if s.task]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
