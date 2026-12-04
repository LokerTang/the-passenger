"""在线更新接口：检查 / 下载 / 重启应用。"""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.services.update_service import UpdateService

router = APIRouter(prefix="/api/update", tags=["update"])


def _svc(request: Request) -> UpdateService:
    return request.app.state.update_service


class DownloadRequest(BaseModel):
    package: dict


@router.get("/check")
async def check(request: Request) -> dict:
    return await _svc(request).check()


@router.get("/state")
async def state(request: Request) -> dict:
    return _svc(request).state()


@router.post("/download")
async def download(req: DownloadRequest, request: Request) -> dict:
    svc = _svc(request)
    svc.download_async(req.package)
    return {"ok": True}


@router.post("/apply")
async def apply(request: Request) -> dict:
    return _svc(request).apply()
