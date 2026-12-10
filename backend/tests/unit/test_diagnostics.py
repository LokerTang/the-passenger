"""诊断导出与清缓存的回归。"""
from __future__ import annotations

import time
from pathlib import Path

from app.core.config import Settings
from app.repos.cache_repo import CacheRepo
from app.services.settings_service import SettingsService


def _repo(tmp: Path) -> CacheRepo:
    repo = CacheRepo(tmp / "t.db")
    now = int(time.time())
    with repo._lock, repo._conn:
        for i in range(20):
            repo._conn.execute(
                "INSERT INTO od_cache VALUES (?,?,?,?,?)",
                (f"A{i}", "B", "2026-12-08", '{"x":1}', now),
            )
            repo._conn.execute(
                "INSERT INTO reach_cache VALUES (?,?,?)", (f"k{i}", "{}", now)
            )
    return repo


def test_clear_results_keeps_od(tmp_path: Path):
    repo = _repo(tmp_path)
    svc = SettingsService(Settings(), repo, "0.2.7")
    out = svc.clear_cache("results")
    assert out["ok"] and out["deleted"] == 20
    assert repo.stats()["od_cache"] == 20
    assert repo.stats()["reach_cache"] == 0
    repo.close()


def test_clear_all_wipes_everything(tmp_path: Path):
    repo = _repo(tmp_path)
    svc = SettingsService(Settings(), repo, "0.2.7")
    out = svc.clear_cache("all")
    assert out["deleted"] == 40
    assert all(v == 0 for v in repo.stats().values())
    repo.close()


def test_diagnostics_file(tmp_path: Path):
    repo = _repo(tmp_path)
    s = Settings()
    s.user_data_dir = tmp_path
    s.db_path = tmp_path / "t.db"
    svc = SettingsService(s, repo, "0.2.7")
    out = svc.export_diagnostics()
    assert out["ok"]
    f = Path(out["path"])
    assert f.exists() and f.parent == tmp_path
    text = f.read_text(encoding="utf-8")
    assert "诊断信息" in text and "0.2.7" in text
    assert "od_cache: 20" in text
    repo.close()


def test_clear_cache_rejects_bad_scope(tmp_path: Path):
    repo = _repo(tmp_path)
    svc = SettingsService(Settings(), repo, "0.2.7")
    try:
        svc.clear_cache("nope")
        raise AssertionError("应当拒绝非法 scope")
    except Exception as exc:  # noqa: BLE001
        assert "scope" in str(exc)
    repo.close()
