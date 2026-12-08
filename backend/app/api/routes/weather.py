"""天气接口：批量查询县市气温与晴雨。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from app.core.errors import BadRequest
from app.services.weather_service import MAX_POINTS

router = APIRouter(prefix="/api", tags=["weather"])


def _svc(request: Request):
    return request.app.state.weather_service


@router.get("/weather")
async def get_weather(
    request: Request,
    points: str = Query(..., description="lng,lat;lng,lat 形式的坐标串"),
) -> dict:
    """坐标串批量查询。用 GET 便于缓存与调试，参数走 query。"""
    raw = [chunk.strip() for chunk in points.split(";") if chunk.strip()]
    if len(raw) > MAX_POINTS:
        raise BadRequest(f"一次最多查询 {MAX_POINTS} 个点")

    parsed: list[tuple[float, float]] = []
    for item in raw:
        parts = item.split(",")
        if len(parts) != 2:
            raise BadRequest(f"坐标格式错误：{item}")
        try:
            lng, lat = float(parts[0]), float(parts[1])
        except ValueError as exc:
            raise BadRequest(f"坐标不是数字：{item}") from exc
        # 边界校验：避免用户（或前端 bug）把请求打到地球另一侧
        if not (-180 <= lng <= 180 and -90 <= lat <= 90):
            raise BadRequest(f"坐标越界：{item}")
        parsed.append((lng, lat))

    return await _svc(request).fetch(parsed)
