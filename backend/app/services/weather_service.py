"""天气查询：批量取县市气温与晴雨。

数据源 Open-Meteo：免密钥、支持逗号分隔批量查询（实测 300 点一次返回 6.6 秒），
免费额度面向非商业用途，**要求署名**「Weather data by Open-Meteo.com」。

设计取舍：
  * 用后端代理而非前端直连——统一缓存、域名不写死、第三方不可达时可统一降级
  * 缓存 30 分钟：天气变化没那么快，而用户会反复开关遮罩看同一批县市
  * 坐标取整到 2 位小数（~1km）做缓存键，让邻近站点共享同一份结果
  * 任何异常都返回空列表而不是抛错——天气是锦上添花，不能影响主流程
"""

from __future__ import annotations

import asyncio
import logging
import math
import time

import httpx

from app.core.errors import BadRequest

log = logging.getLogger(__name__)

API = "https://api.open-meteo.com/v1/forecast"
TTL_SECONDS = 30 * 60
MAX_POINTS = 300
BATCH = 200
SOURCE = "Weather data by Open-Meteo.com"

# WMO 天气码 → (中文, 图标, 类别)。类别用于上色：sun/cloud/rain/snow/fog/thunder
WMO: dict[int, tuple[str, str, str]] = {
    0: ("晴", "☀️", "sun"),
    1: ("晴间多云", "🌤️", "sun"),
    2: ("多云", "⛅", "cloud"),
    3: ("阴", "☁️", "cloud"),
    45: ("雾", "🌫️", "fog"),
    48: ("雾凇", "🌫️", "fog"),
    51: ("小毛雨", "🌦️", "rain"),
    53: ("毛雨", "🌦️", "rain"),
    55: ("大毛雨", "🌧️", "rain"),
    56: ("冻毛雨", "🌧️", "rain"),
    57: ("强冻毛雨", "🌧️", "rain"),
    61: ("小雨", "🌦️", "rain"),
    63: ("中雨", "🌧️", "rain"),
    65: ("大雨", "🌧️", "rain"),
    66: ("冻雨", "🌧️", "rain"),
    67: ("强冻雨", "🌧️", "rain"),
    71: ("小雪", "🌨️", "snow"),
    73: ("中雪", "🌨️", "snow"),
    75: ("大雪", "❄️", "snow"),
    77: ("雪粒", "🌨️", "snow"),
    80: ("阵雨", "🌦️", "rain"),
    81: ("强阵雨", "🌧️", "rain"),
    82: ("暴雨", "🌧️", "rain"),
    85: ("阵雪", "🌨️", "snow"),
    86: ("强阵雪", "❄️", "snow"),
    95: ("雷阵雨", "⛈️", "thunder"),
    96: ("雷阵雨伴冰雹", "⛈️", "thunder"),
    99: ("强雷暴伴冰雹", "⛈️", "thunder"),
}


def describe(code: int | None) -> tuple[str, str, str]:
    """未知码兜底成「未知」，而不是让前端显示空白。"""
    if code is None:
        return "未知", "❔", "cloud"
    return WMO.get(int(code), ("未知", "❔", "cloud"))


def _num(v) -> float | None:
    """数值兜底：第三方偶尔给 null/字符串/NaN，一律过滤，绝不把脏值传给前端。"""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    if not math.isfinite(f):
        return None
    return round(f, 1)


def _key(lng: float, lat: float) -> str:
    return f"{round(lng, 2)},{round(lat, 2)}"


class WeatherService:
    def __init__(self, settings):
        self.settings = settings
        self._cache: dict[str, tuple[float, dict]] = {}
        self._lock = asyncio.Lock()

    # ---------------------------------------------------------------- #
    async def fetch(self, points: list[tuple[float, float]]) -> dict:
        """points 为 [(lng, lat)]，返回 {points:[...], source, cached_hits}。"""
        if self.settings.offline:
            raise BadRequest("离线模式下不提供天气")
        if not points:
            raise BadRequest("缺少坐标")
        if len(points) > MAX_POINTS:
            raise BadRequest(f"一次最多查询 {MAX_POINTS} 个点")

        now = time.time()
        result: dict[str, dict] = {}
        missing: list[tuple[float, float]] = []

        async with self._lock:
            for lng, lat in points:
                hit = self._cache.get(_key(lng, lat))
                if hit and now - hit[0] < TTL_SECONDS:
                    result[_key(lng, lat)] = hit[1]
                else:
                    missing.append((lng, lat))

        if missing:
            fetched = await self._request(missing)
            async with self._lock:
                for k, v in fetched.items():
                    self._cache[k] = (now, v)
                    result[k] = v

        out = []
        for lng, lat in points:
            v = result.get(_key(lng, lat))
            if v:
                out.append({**v, "lng": lng, "lat": lat})
        return {
            "points": out,
            "source": SOURCE,
            "cached_hits": len(points) - len(missing),
        }

    # ---------------------------------------------------------------- #
    async def _request(self, points: list[tuple[float, float]]) -> dict[str, dict]:
        """分批请求；任何一批失败都只丢那一批，不影响其余。"""
        out: dict[str, dict] = {}
        for start in range(0, len(points), BATCH):
            chunk = points[start : start + BATCH]
            lats = ",".join(f"{lat:.2f}" for _, lat in chunk)
            lngs = ",".join(f"{lng:.2f}" for lng, _ in chunk)
            params = {
                "latitude": lats,
                "longitude": lngs,
                "current": (
                    "temperature_2m,weather_code,is_day,"
                    "apparent_temperature,relative_humidity_2m,wind_speed_10m"
                ),
                "timezone": "Asia/Shanghai",
            }
            try:
                async with httpx.AsyncClient(timeout=15) as client:
                    r = await client.get(API, params=params)
                    r.raise_for_status()
                    data = r.json()
            except Exception as exc:  # noqa: BLE001
                # 兼容性优先：天气挂了也不该让用户看到报错弹窗
                log.warning("天气请求失败：%s", exc)
                continue

            rows = data if isinstance(data, list) else [data]
            for (lng, lat), row in zip(chunk, rows):
                cur = (row or {}).get("current") or {}
                code = cur.get("weather_code")
                text, icon, kind = describe(code)
                temp = cur.get("temperature_2m")
                out[_key(lng, lat)] = {
                    "temp": round(float(temp), 1) if isinstance(temp, (int, float)) else None,
                    "code": code,
                    "text": text,
                    "icon": icon,
                    "kind": kind,
                    "is_day": bool(cur.get("is_day", 1)),
                    "feels": _num(cur.get("apparent_temperature")),
                    "humidity": _num(cur.get("relative_humidity_2m")),
                    "wind": _num(cur.get("wind_speed_10m")),
                }
        return out

    def stats(self) -> dict:
        return {"cached": len(self._cache), "ttl_seconds": TTL_SECONDS, "source": SOURCE}
