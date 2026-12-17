"""数据目录迁移的测试：搬走数据库，源路径不残留。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core import appconfig
from app.core.config import Settings
from app.repos.cache_repo import CacheRepo
from app.services.settings_service import SettingsService


def _service(
    old_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[SettingsService, CacheRepo]:
    # 必须用 pytest 的 monkeypatch fixture：手动 `pytest.MonkeyPatch()` 不 undo，
    # appconfig 的路径补丁会泄漏给后续测试（实测把 test_script_settings 拖挂）。
    monkeypatch.setattr(appconfig, "config_path", lambda: old_dir / "config.json")
    monkeypatch.setattr(appconfig, "config_dir", lambda: old_dir)

    settings = Settings(user_data_dir=old_dir, db_path=old_dir / "passenger.db")
    cache = CacheRepo(settings.db_path)
    cache.put_od("IOQ", "IZQ", "2026-12-05", ["t1", "t2"])
    cache.put_probe("IOQ", "2026-12-05", True)
    return SettingsService(settings, cache), cache


def test_migrate_moves_db_and_leaves_no_trace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    old = tmp_path / "old"
    new = tmp_path / "new"
    svc, cache = _service(old, monkeypatch)

    svc.update({"data_dir": str(new)})

    # 新路径有数据库，源路径已清空数据库文件（config.json 必须留在固定位置，不算数据痕迹）
    assert (new / "passenger.db").exists()
    assert not (old / "passenger.db").exists()
    assert not (old / "passenger.db-wal").exists()
    assert not (old / "passenger.db-shm").exists()
    assert appconfig.load()["data_dir"] == str(new)
    # 迁移后缓存连接必须重开到新库：前端保存成功后会立刻 GET /api/settings
    assert svc.cache.od_count() == 1
    assert svc.current()["data_dir"] == str(new)
    svc.cache.close()
    cache.close()


def test_migrate_refuses_bad_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    old = tmp_path / "old"
    svc, cache = _service(old, monkeypatch)

    with pytest.raises(Exception):
        svc.update({"data_dir": "relative/path"})
    with pytest.raises(Exception):
        svc.update({"data_dir": "C:\\"})
    cache.close()


def test_toggles_apply_without_migration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    old = tmp_path / "old"
    svc, cache = _service(old, monkeypatch)

    r = svc.update({"offline": True, "auto_update": False})
    assert r["restart_required"] is False
    assert svc.settings.offline is True
    assert svc.settings.auto_update is False
    cache.close()
