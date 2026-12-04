"""后台长任务：一次可达性查询 = 一个可订阅的任务。

UI 通过 SSE 订阅进度，也可轮询兜底；任务结果即使无人订阅也会完成并落缓存，
这样用户切走再回来不会白等。
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from app.core.errors import AppError

MAX_KEPT_TASKS = 20


@dataclass
class TaskState:
    id: str
    status: str = "running"  # running | done | failed
    events: list[dict] = field(default_factory=list)
    result: dict | None = None
    error: dict | None = None
    subscribers: list[asyncio.Queue] = field(default_factory=list)
    task: asyncio.Task | None = None
    created_at: float = field(default_factory=time.time)

    async def emit(self, event: dict) -> None:
        self.events.append(event)
        for q in list(self.subscribers):
            q.put_nowait(event)

    def summarize(self) -> dict:
        return {
            "task_id": self.id,
            "status": self.status,
            "events": self.events[-1:] if self.status == "running" else self.events[-2:],
            "result": self.result,
            "error": self.error,
        }


class TaskHub:
    def __init__(self) -> None:
        self._tasks: dict[str, TaskState] = {}

    def get(self, task_id: str) -> TaskState | None:
        return self._tasks.get(task_id)

    def create(self, runner: Callable[[TaskState], Awaitable[dict]]) -> TaskState:
        state = TaskState(id=uuid.uuid4().hex[:12])
        self._tasks[state.id] = state
        self._evict()

        async def _run() -> None:
            try:
                state.result = await runner(state)
                state.status = "done"
            except AppError as exc:
                state.status = "failed"
                state.error = {"code": exc.code, "message": exc.user_message}
            except asyncio.CancelledError:
                state.status = "failed"
                state.error = {"code": "cancelled", "message": "任务已取消"}
                raise
            except Exception as exc:  # noqa: BLE001
                state.status = "failed"
                state.error = {"code": "internal_error", "message": "查询失败，请重试"}
                import logging

                logging.getLogger(__name__).exception("任务异常: %s", exc)
            finally:
                # 终结事件必须把结果/错误一起带上：前端以"收到 result"作为结束依据，
                # 若只发一个空的 done，客户端会提前关闭流，结果就丢了。
                await state.emit(
                    {
                        "phase": state.status,
                        "message": (state.error or {}).get("message", "完成"),
                        "result": state.result,
                        "error": state.error,
                    }
                )

        state.task = asyncio.create_task(_run())
        return state

    def _evict(self) -> None:
        if len(self._tasks) <= MAX_KEPT_TASKS:
            return
        finished = sorted(
            (t for t in self._tasks.values() if t.status != "running"), key=lambda t: t.created_at
        )
        for t in finished[: len(self._tasks) - MAX_KEPT_TASKS]:
            self._tasks.pop(t.id, None)

    async def shutdown(self) -> None:
        for t in self._tasks.values():
            if t.task and not t.task.done():
                t.task.cancel()


def sse_frame(event: dict) -> str:
    import json

    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
