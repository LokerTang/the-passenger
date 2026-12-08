"""运行形态信息：前端启动时据此决定功能显隐。

前端原来只有打开设置面板才知道是否离线，导致「天气」这类必须联网的功能
无法在渲染前正确决定按钮是否存在。
"""

from __future__ import annotations

from fastapi import APIRouter, Request

router = APIRouter(prefix="/api", tags=["runtime"])


@router.get("/runtime")
async def runtime(request: Request) -> dict:
    settings = request.app.state.settings
    svc = getattr(request.app.state, "settings_service", None)
    return {
        "offline": bool(settings.offline),
        # 天气必须联网；离线模式直接判定不可用，前端据此隐藏按钮
        "weather_available": not bool(settings.offline),
        "version": getattr(svc, "app_version", "unknown"),
    }
