"""进度心跳：请求卡住时也要给前端反馈，否则进度条僵在 80~90% 像卡死。"""
from __future__ import annotations

import asyncio
from pathlib import Path

from app.core.config import Settings
from app.crawler.client import TwelveClient
from app.repos.cache_repo import CacheRepo
from app.repos.station_repo import get_station_repo
from app.services.reach_service import ReachService

DATA = Path(__file__).resolve().parents[1] / "data"


def _service(tmp_path: Path) -> ReachService:
    settings = Settings(rate_per_sec=10.0, max_concurrency=1, data_dir=DATA)
    repo = get_station_repo(settings.data_dir)
    return ReachService(settings, repo, CacheRepo(tmp_path / "hb.db"), TwelveClient(settings))


def test_heartbeat_fires_when_request_stalls(tmp_path: Path):
    svc = _service(tmp_path)
    city = svc.repo.resolve_city("深圳")
    origin = svc.repo.get("IOQ")
    dest = svc.repo.get("BXP")
    assert city and origin and dest

    pairs = [(origin, dest, 1000.0), (origin, dest, 1200.0)]
    events: list[dict] = []

    async def emit(e: dict) -> None:
        events.append(e)

    async def slow_od(*_args, **_kwargs):
        await asyncio.sleep(2.9)  # 超过心跳 2.5s 的探测间隔
        return ([], None, False)

    svc._get_od = slow_od  # type: ignore[assignment]
    asyncio.run(svc._fetch_all(city, pairs, "2026-12-10", ["G"], 300, len(pairs), emit))

    phases = [e["phase"] for e in events]
    assert "tick" in phases, f"没有心跳事件，实际发出：{phases}"
    tick = next(e for e in events if e["phase"] == "tick")
    # 没在主动休息时，也要说明是在等上游，而不是让进度条悄悄停住
    assert "等待" in tick["message"] or "休息" in tick["message"]
    assert tick["total"] == len(pairs)
    svc.cache.close()
