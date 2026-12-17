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
