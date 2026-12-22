"""可达性查询接口：POST 建任务 -> SSE 订阅进度 / GET 拉结果。"""

from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.core.errors import AppError, NotFound
from app.crawler.parser import DEFAULT_TRAIN_TYPES
from app.services.task_hub import TaskHub, sse_frame

router = APIRouter(prefix="/api", tags=["reach"])

# 首次启动快照还在下载/导入时，查询先等它就绪（最多这么多秒），
# 否则空库状态下会走整城探测+抓取（实测 2~4 分钟且容易触发 12306 风控）。
SNAPSHOT_WAIT_SECONDS = 25.0
_SNAPSHOT_ACTIVE = ("checking", "downloading", "importing")


class SnapshotPreparing(AppError):
    code = "snapshot_preparing"
    http_status = 503
    user_message = "首次启动正在准备离线数据，请稍等几秒后再查询"


async def wait_for_snapshot_ready(request: Request, timeout: float = SNAPSHOT_WAIT_SECONDS) -> None:
    """本地还没有快照且正在后台准备时，等它导入完成；等待超时给出友好提示。"""
    svc = getattr(request.app.state, "snapshot_service", None)
    if svc is None:
        return
    try:
        st = svc.status()
    except Exception:  # noqa: BLE001
        return
    if st.get("has_snapshot") or st.get("state") not in _SNAPSHOT_ACTIVE:
        return
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        try:
            st = svc.status()
        except Exception:  # noqa: BLE001
            return
        if st.get("has_snapshot") or st.get("state") not in _SNAPSHOT_ACTIVE:
            return
        if time.monotonic() >= deadline:
            raise SnapshotPreparing()
        await asyncio.sleep(0.25)


class ReachRequest(BaseModel):
    origin: str = Field(min_length=1, max_length=20, description="出发城市，如 深圳")
    max_minutes: int = Field(default=180, ge=30, le=720)
    date: str | None = Field(default=None, description="YYYY-MM-DD，留空为明天")
    train_types: list[str] = Field(default_factory=lambda: list(DEFAULT_TRAIN_TYPES))
    force_refresh: bool = False


def _hub(request: Request) -> TaskHub:
    return request.app.state.hub


def _service(request: Request):
    return request.app.state.reach_service


@router.post("/reach")
async def create_reach(req: ReachRequest, request: Request) -> dict:
    hub = _hub(request)
    service = _service(request)
    await wait_for_snapshot_ready(request)

    state = hub.create(
        lambda task: service.search(
            origin=req.origin,
            max_minutes=req.max_minutes,
            date=req.date,
            train_types=req.train_types,
            force_refresh=req.force_refresh,
            emit=task.emit,
        )
    )
    return {"task_id": state.id, "status": state.status}


@router.get("/reach/{task_id}")
async def get_reach(task_id: str, request: Request) -> dict:
    state = _hub(request).get(task_id)
    if state is None:
        raise NotFound("任务不存在或已过期")
    return state.summarize()


@router.get("/reach/{task_id}/stream")
async def stream_reach(task_id: str, request: Request) -> StreamingResponse:
    state = _hub(request).get(task_id)
    if state is None:
        raise NotFound("任务不存在或已过期")

    queue: asyncio.Queue = asyncio.Queue()
    backlog = list(state.events)
    state.subscribers.append(queue)

    async def gen():
        try:
            for event in backlog:
                yield sse_frame(event)
            if state.status != "running":
                payload = {
                    "phase": state.status,
                    "result": state.result,
                    "error": state.error,
                }
                yield sse_frame(payload)
                return
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                yield sse_frame(event)
                if event.get("phase") in ("done", "failed"):
                    yield sse_frame({"phase": state.status, "result": state.result, "error": state.error})
                    return
        finally:
            if queue in state.subscribers:
                state.subscribers.remove(queue)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@router.post("/reach/sync")
async def reach_sync(req: ReachRequest, request: Request) -> dict:
    """同步查询（供脚本 / 冷启动构建使用，不走任务队列）。"""
    service = _service(request)
    await wait_for_snapshot_ready(request)

    async def _noop(_event: dict) -> None:
        return None

    return await service.search(
        origin=req.origin,
        max_minutes=req.max_minutes,
        date=req.date,
        train_types=req.train_types,
        force_refresh=req.force_refresh,
        emit=_noop,
    )
