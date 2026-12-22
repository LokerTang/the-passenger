"""首次启动快照闸门：快照还在下载/导入时，查询先等它就绪再开始整城抓取。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.api.routes.reach import SnapshotPreparing, wait_for_snapshot_ready


class FakeSnapshot:
    def __init__(self, seq: list[dict]):
        self.seq = seq
        self.calls = 0

    def status(self) -> dict:
        self.calls += 1
        return self.seq[min(self.calls - 1, len(self.seq) - 1)]


def _request(svc: FakeSnapshot | None):
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(snapshot_service=svc)))


def test_waits_until_first_run_snapshot_imported():
    svc = FakeSnapshot(
        [
            {"state": "checking", "has_snapshot": False},
            {"state": "downloading", "has_snapshot": False},
            {"state": "importing", "has_snapshot": False},
            {"state": "ready", "has_snapshot": True},
        ]
    )
    asyncio.run(wait_for_snapshot_ready(_request(svc), timeout=2.0))
    assert svc.calls == 4


def test_still_downloading_after_timeout_returns_friendly_error():
    svc = FakeSnapshot([{"state": "downloading", "has_snapshot": False}])
    with pytest.raises(SnapshotPreparing) as ei:
        asyncio.run(wait_for_snapshot_ready(_request(svc), timeout=0.05))
    assert "离线数据" in ei.value.user_message
    assert ei.value.http_status == 503


def test_no_wait_when_snapshot_present_failed_or_missing():
    ok = FakeSnapshot([{"state": "downloading", "has_snapshot": True}])
    asyncio.run(wait_for_snapshot_ready(_request(ok), timeout=2.0))
    assert ok.calls == 1, "已有快照的更新下载不能阻塞查询"

    failed = FakeSnapshot([{"state": "failed", "has_snapshot": False}])
    asyncio.run(wait_for_snapshot_ready(_request(failed), timeout=2.0))
    assert failed.calls == 1, "下载失败就让用户走在线查询，不能卡住"

    gone = FakeSnapshot([{"state": "idle", "has_snapshot": False}])
    asyncio.run(wait_for_snapshot_ready(_request(gone), timeout=2.0))
    assert gone.calls == 1
    asyncio.run(wait_for_snapshot_ready(_request(None), timeout=2.0))
