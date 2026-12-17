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
    svc = _svc(request)
    result = svc.update(payload)
    if result.get("restart_required"):
        # 迁移后 CacheRepo 已切到新库：查询服务与路由层都改拿新连接，
        # 否则重启前再查询会用到已关闭的旧库连接。
        request.app.state.cache = svc.cache
        request.app.state.reach_service.cache = svc.cache
        request.app.state.update_service.dir = svc.settings.user_data_dir / "updates"
    return result


@router.post("/restart")
async def restart(request: Request) -> dict:
    return _svc(request).restart()


@router.post("/clear-cache")
async def clear_cache(req: ClearCacheReq, request: Request) -> dict:
    return _svc(request).clear_cache(req.scope)


@router.post("/diagnostics")
async def diagnostics(request: Request) -> dict:
    return _svc(request).export_diagnostics()
