"""数据脚本必须跟随用户在设置里改过的数据目录。

脚本直接 `Settings()` 只拿到默认 %LOCALAPPDATA%\\ThePassenger，
用户把数据目录改到别处（config.json 的 data_dir）后，定时任务/手动导出
读写的是另一份旧库，界面怎么都不变。统一走 `script_settings()`。
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from app.core import appconfig
from app.core.script_settings import script_settings

ROOT = Path(__file__).resolve().parents[3]


def _write_config(tmp_path: Path, monkeypatch, **cfg) -> Path:
    cfg_dir = tmp_path / "ThePassenger"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(appconfig, "config_dir", lambda: cfg_dir)
    (cfg_dir / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    return cfg_dir


def test_custom_data_dir_is_used(tmp_path: Path, monkeypatch):
    custom = tmp_path / "自定义 数据目录"
    _write_config(tmp_path, monkeypatch, data_dir=str(custom))
    s = script_settings(rate_per_sec=5.0)
    assert s.user_data_dir == custom
    assert s.db_path == custom / "passenger.db"
    # 调用方显式参数不被 config 影响
    assert s.rate_per_sec == 5.0


def test_explicit_overrides_beat_config_offline(tmp_path: Path, monkeypatch):
    """用户开了离线模式，构建脚本仍必须联网抓取（显式 offline=False 优先）。"""
    custom = tmp_path / "data"
    _write_config(tmp_path, monkeypatch, data_dir=str(custom), offline=True)
    assert script_settings().offline is True
    assert script_settings(offline=False).offline is False


def test_empty_data_dir_falls_back_to_default(tmp_path: Path, monkeypatch):
    _write_config(tmp_path, monkeypatch, data_dir="")
    s = script_settings()
    assert s.db_path.name == "passenger.db"
    assert s.db_path.parent.name == "ThePassenger"


def test_build_queue_coverage_reads_configured_db(tmp_path: Path, monkeypatch):
    """真的把 build_queue 指向配置目录：读到的应是那份空库而不是默认库。"""
    custom = tmp_path / "custom"
    custom.mkdir()
    _write_config(tmp_path, monkeypatch, data_dir=str(custom))

    from app.repos.cache_repo import CacheRepo

    CacheRepo(custom / "passenger.db").close()  # 一份没有任何 OD 的库

    mod_path = ROOT / "backend" / "scripts" / "build_queue.py"
    spec = importlib.util.spec_from_file_location("build_queue_under_test", mod_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.coverage() == {}


@pytest.mark.parametrize(
    "rel",
    [
        "backend/scripts/build_snapshot.py",
        "backend/scripts/build_queue.py",
        "backend/scripts/report_coverage.py",
        "backend/scripts/export_static.py",
        "tools/migrate_dest_keys.py",
        "tools/migrate_od_keys.py",
        "tools/fix_city_rep.py",
    ],
)
def test_scripts_use_script_settings_helper(rel: str):
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert "from app.core.script_settings import script_settings" in src
    assert "Settings(" not in src, f"{rel} 仍直接构造 Settings()，会无视用户数据目录"
