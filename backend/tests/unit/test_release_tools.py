"""发版辅助脚本的纯逻辑：版本号三处同步、static-data 回填。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def _tools_module(name: str):
    tools = str(ROOT / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    return __import__(name)


def test_bump_version_syncs_three_places(tmp_path: Path, monkeypatch):
    bump = _tools_module("bump_version")
    init = tmp_path / "__init__.py"
    init.write_text('"""x"""\n\n__version__ = "0.7.0"\n', encoding="utf-8")
    gradle = tmp_path / "build.gradle"
    gradle.write_text(
        'android {\n  defaultConfig {\n    versionCode 700\n    versionName "0.7.0"\n  }\n}\n',
        encoding="utf-8",
    )
    vjson = tmp_path / "version.json"
    vjson.write_text(
        json.dumps(
            {
                "version": "0.7.0",
                "released_at": "2026-12-25",
                "page": "https://gitee.com/loker2077/the-passenger/releases/tag/v0.7.0",
                "package": {
                    "name": "ThePassenger-v0.7.0-win64.zip",
                    "url": "https://gitee.com/loker2077/the-passenger/releases/download/v0.7.0/ThePassenger-v0.7.0-win64.zip",
                    "size": 123,
                    "sha256": "a" * 64,
                },
                "android": {
                    "version": "0.7.0",
                    "version_code": 700,
                    "name": "ThePassenger-v0.7.0-android.apk",
                    "url": "https://gitee.com/loker2077/the-passenger/releases/download/v0.7.0/ThePassenger-v0.7.0-android.apk",
                    "size": 456,
                    "sha256": "b" * 64,
                    "mirrors": ["https://github.com/LokerTang/the-passenger/releases/download/v0.7.0/ThePassenger-v0.7.0-android.apk"],
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(bump, "INIT_PY", init)
    monkeypatch.setattr(bump, "GRADLE", gradle)
    monkeypatch.setattr(bump, "VERSION_JSON", vjson)

    info = bump.bump("0.7.1", "2026-12-31")
    assert info == {"version": "0.7.1", "version_code": 710, "released_at": "2026-12-31"}
    assert '__version__ = "0.7.1"' in init.read_text(encoding="utf-8")
    g = gradle.read_text(encoding="utf-8")
    assert "versionCode 710" in g and 'versionName "0.7.1"' in g
    meta = json.loads(vjson.read_text(encoding="utf-8"))
    assert meta["version"] == "0.7.1"
    assert meta["page"].endswith("/releases/tag/v0.7.1")
    assert meta["package"]["name"] == "ThePassenger-v0.7.1-win64.zip"
    assert meta["android"]["version"] == "0.7.1"
    assert meta["android"]["version_code"] == 710
    assert meta["android"]["url"].endswith("/v0.7.1/ThePassenger-v0.7.1-android.apk")
    assert meta["android"]["mirrors"][0].startswith("https://github.com/LokerTang/")
    # 旧的 size/sha256 留作占位，发版时由 make_release 用新包重写
    assert meta["android"]["size"] == 456 and meta["package"]["sha256"] == "a" * 64

    # 非法版本号不能悄悄写坏文件
    try:
        bump.bump("0.7")
    except ValueError:
        pass
    else:  # pragma: no cover
        raise AssertionError("非法版本号应抛 ValueError")


def test_materialize_static_data_replaces_old_files(tmp_path: Path):
    sync = _tools_module("static_sync")
    out = tmp_path / "frontend" / "public" / "static-data"
    out.mkdir(parents=True)
    (out / "旧城市.json").write_text("{}", encoding="utf-8")
    bundle = {
        "index": {
            "schema": 3,
            "data_version": "202612310936",
            "cities": [{"city": "深圳", "points": 2, "hours": [1]}],
        },
        "cities": {"深圳": {"1": {"points": [{"name": "A"}, {"name": "B"}]}}},
    }
    bundle_path = tmp_path / "bundle.json"
    bundle_path.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")

    summary = sync.materialize_static_data(tmp_path, bundle_path)
    assert summary == {"data_version": "202612310936", "city_count": 1, "points": 2}
    assert not (out / "旧城市.json").exists(), "旧静态文件必须清掉，避免未发布数据混入构建"
    assert json.loads((out / "index.json").read_text(encoding="utf-8"))["data_version"] == "202612310936"
    city = json.loads((out / "深圳.json").read_text(encoding="utf-8"))
    assert len(city["1"]["points"]) == 2
