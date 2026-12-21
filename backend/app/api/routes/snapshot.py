"""桌面端首次运行快照准备状态：查询进度 / 失败后重试下载。"""

from __future__ import annotations

from fastapi import APIRouter, Request

router = APIRouter(prefix="/api/snapshot", tags=["snapshot"])


@router.get("/status")
async def status(request: Request) -> dict:
    svc = getattr(request.app.state, "snapshot_service", None)
    if svc is None:
        return {
            "state": "idle",
            "progress": 0.0,
            "error": "",
            "has_snapshot": True,
            "needed": False,
        }
    return svc.status()


@router.post("/retry")
async def retry(request: Request) -> dict:
    svc = getattr(request.app.state, "snapshot_service", None)
    if svc is None:
        return {"ok": False, "started": False, "error": "当前环境不支持离线快照下载"}
    started = svc.retry()
    return {"ok": True, "started": started, "status": svc.status()}
