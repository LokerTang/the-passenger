"""用户设置接口。"""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/settings", tags=["settings"])


def _svc(request: Request):
    return request.app.state.settings_service


class SettingsUpdate(BaseModel):
    data_dir: str | None = Field(default=None, description="新的数据目录（绝对路径）")
    auto_update: bool | None = None
    offline: bool | None = None


class ClearCacheReq(BaseModel):
    scope: str = Field(default="results", description="results=只清结果缓存；all=连原始数据一起清")


@router.get("")
async def get_settings(request: Request) -> dict:
    return _svc(request).current()


@router.post("")
async def update_settings(req: SettingsUpdate, request: Request) -> dict:
    payload = {k: v for k, v in req.model_dump().items() if v is not None}
    return _svc(request).update(payload)


@router.post("/restart")
async def restart(request: Request) -> dict:
    return _svc(request).restart()


@router.post("/clear-cache")
async def clear_cache(req: ClearCacheReq, request: Request) -> dict:
    return _svc(request).clear_cache(req.scope)


@router.post("/diagnostics")
async def diagnostics(request: Request) -> dict:
    return _svc(request).export_diagnostics()
