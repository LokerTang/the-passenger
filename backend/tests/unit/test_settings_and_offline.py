"""用户配置与离线模式的测试。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.core import appconfig
from app.services.reach_service import OfflineMiss


def test_config_defaults_and_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(appconfig, "config_path", lambda: tmp_path / "config.json")
    monkeypatch.setattr(appconfig, "config_dir", lambda: tmp_path)

    assert appconfig.load()["data_dir"] == ""
    appconfig.save({"schema": 1, "data_dir": str(tmp_path / "mydata"), "auto_update": False, "offline": True})
    cfg = appconfig.load()
    assert cfg["data_dir"].endswith("mydata")
    assert cfg["auto_update"] is False
    assert cfg["offline"] is True


def test_config_ignores_unknown_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(appconfig, "config_path", lambda: tmp_path / "c.json")
    (tmp_path / "c.json").write_text('{"hacker": 1, "offline": true}', encoding="utf-8")
    cfg = appconfig.load()
    assert "hacker" not in cfg
    assert cfg["offline"] is True


def test_apply_to_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(appconfig, "config_path", lambda: tmp_path / "cfg.json")
    monkeypatch.setattr(appconfig, "config_dir", lambda: tmp_path)

    from app.core.config import Settings

    appconfig.save({"schema": 1, "data_dir": str(tmp_path / "d"), "auto_update": False, "offline": True})
    settings = Settings()
    appconfig.apply_to_settings(settings)
    assert str(settings.user_data_dir) == str(tmp_path / "d")
    assert settings.auto_update is False
    assert settings.offline is True


def test_offline_miss_raised_without_network(tmp_path: Path):
    from app.core.config import Settings
    from app.crawler.client import TwelveClient
    from app.repos.cache_repo import CacheRepo
    from app.repos.station_repo import get_station_repo
    from app.services.reach_service import ReachService

    settings = Settings(offline=True, rate_per_sec=10.0, data_dir=Path(__file__).resolve().parents[2] / "data")
    repo = get_station_repo(settings.data_dir)
    cache = CacheRepo(tmp_path / "o.db")
    service = ReachService(settings, repo, cache, TwelveClient(settings))

    with pytest.raises(OfflineMiss):
        asyncio.run(service._get_od("IOQ", "IZQ", "2099-01-01"))  # 缓存肯定没有，离线必须拒绝联网
    cache.close()
