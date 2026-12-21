"""天气服务：WMO 映射、缓存、离线与异常降级。

不联网——把 _request 替换成假实现，保证测试快且稳定。
"""
from __future__ import annotations

import asyncio

import pytest

from app.core.config import Settings
from app.core.errors import BadRequest
from app.services.weather_service import MAX_POINTS, WeatherService, describe


def _svc(offline: bool = False) -> WeatherService:
    s = Settings()
    s.offline = offline
    return WeatherService(s)


def test_describe_covers_common_codes():
    assert describe(0)[2] == "sun"
    assert describe(3)[2] == "cloud"
    assert describe(63)[2] == "rain"
    assert describe(75)[2] == "snow"
    assert describe(95)[2] == "thunder"
    # 未知码不能炸，也不能返回空白
    text, icon, kind = describe(12345)
    assert text and icon and kind


def test_offline_rejected():
    svc = _svc(offline=True)
    with pytest.raises(BadRequest):
        asyncio.run(svc.fetch([(117.0, 36.0)]))


def test_too_many_points_rejected():
    svc = _svc()
    with pytest.raises(BadRequest):
        asyncio.run(svc.fetch([(117.0, 36.0)] * (MAX_POINTS + 1)))


def test_cache_avoids_second_request():
    svc = _svc()
    calls = {"n": 0}

    async def fake(points):
        calls["n"] += 1
        return {
            f"{round(lng, 2)},{round(lat, 2)}": {
                "temp": 5.0,
                "code": 0,
                "text": "晴",
                "icon": "☀️",
                "kind": "sun",
                "is_day": True,
            }
            for lng, lat in points
        }

    svc._request = fake  # type: ignore[assignment]
    pts = [(117.0, 36.0), (117.001, 36.001)]  # 取整后同键，只应请求一次
    r1 = asyncio.run(svc.fetch(pts))
    assert len(r1["points"]) == 2
    assert calls["n"] == 1
    r2 = asyncio.run(svc.fetch(pts))
    assert r2["cached_hits"] == 2
    assert calls["n"] == 1


def test_request_failure_degrades_to_empty(monkeypatch: pytest.MonkeyPatch):
    """上游失败（连不上/5xx/坏 JSON）要降级成空结果，不能把异常冒给查询主流程。"""
    from app.services import weather_service as ws

    class BoomClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, *a, **k):
            raise RuntimeError("network down")

    monkeypatch.setattr(ws.httpx, "AsyncClient", BoomClient)
    svc = _svc()
    out = asyncio.run(svc.fetch([(117.0, 36.0)]))
    assert out["points"] == []
    assert out["source"] == ws.SOURCE
    assert svc._cache == {}, "失败结果不应写进缓存"


def test_num_never_returns_nan():
    """上游偶发 null/字符串，绝不能变成 NaN 传给前端（曾导致 tooltip 显示 NaN）。"""
    from app.services.weather_service import _num

    assert _num(2.34) == 2.3
    assert _num(None) is None
    assert _num("12") is None
    assert _num(True) is None
    assert _num(float("nan")) is None
    assert _num(float("inf")) is None


def test_parse_days_maps_date_to_weather():
    """daily 并列数组 → {date: 简要天气}；无效值不崩、缺列不越界。"""
    from app.services.weather_service import _parse_days

    days = _parse_days(
        {
            "daily": {
                "time": ["2026-12-21", "2026-12-22"],
                "weather_code": [0, 63],
                "temperature_2m_max": [18.4, 12.26],
                "temperature_2m_min": [9.0, None],
                "precipitation_probability_max": [0, 80],
            }
        }
    )
    assert days["2026-12-21"]["kind"] == "sun" and days["2026-12-21"]["tmax"] == 18.4
    assert days["2026-12-22"]["kind"] == "rain" and days["2026-12-22"]["rain"] == 80
    assert days["2026-12-22"]["tmin"] is None
    assert _parse_days({}) == {}

    # 数组长度不齐时只读存在的，不抛 IndexError
    partial = _parse_days({"daily": {"time": ["2026-12-21"], "weather_code": []}})
    assert partial["2026-12-21"]["kind"] == "cloud"


def test_stale_cache_fallback_when_upstream_fails():
    """上游失败时回落到 30 分钟 TTL 之外的旧缓存（标 stale），而不是返回空。"""
    svc = _svc()
    old = {
        "temp": 6.0,
        "code": 0,
        "text": "晴",
        "icon": "☀️",
        "kind": "sun",
        "is_day": True,
        "days": {"2026-12-22": {"code": 0, "text": "晴", "icon": "☀️", "kind": "sun"}},
    }
    svc._cache["117.0,36.0"] = (0.0, old)  # 很久以前抓的

    async def fail(_points):
        return {}

    svc._request = fail  # type: ignore[assignment]
    out = asyncio.run(svc.fetch([(117.0, 36.0)]))
    assert len(out["points"]) == 1
    p = out["points"][0]
    assert p["stale"] is True and p["temp"] == 6.0
    assert p["days"]["2026-12-22"]["kind"] == "sun", "预报随旧缓存一起保留"


def test_parse_days_in_request_includes_daily_params():
    """_request 必须带上 daily 与 forecast_days，否则周末天气拿不到。"""
    from app.services import weather_service as ws

    seen: dict = {}

    class FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return [
                {
                    "current": {"temperature_2m": 10, "weather_code": 0, "is_day": 1},
                    "daily": {
                        "time": ["2026-12-22"],
                        "weather_code": [1],
                        "temperature_2m_max": [15],
                        "temperature_2m_min": [5],
                        "precipitation_probability_max": [10],
                    },
                }
            ]

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, params=None, **k):
            seen.update(params or {})
            return FakeResp()

    orig = ws.httpx.AsyncClient
    ws.httpx.AsyncClient = FakeClient  # type: ignore[assignment]
    try:
        svc = _svc()
        out = asyncio.run(svc.fetch([(117.0, 36.0)]))
    finally:
        ws.httpx.AsyncClient = orig  # type: ignore[assignment]
    assert "daily" in seen and "forecast_days" in seen
    assert out["points"][0]["days"]["2026-12-22"]["tmax"] == 15
