"""首次运行快照下载：清单多源、主源失败换镜像、校验不过不落库、成功导入后可跳过。

用本地 HTTP 服务真走 httpx 的流式下载/重定向路径（不连外网），覆盖真实 gzip 解压与 SQLite 导入。
"""
from __future__ import annotations

import gzip
import hashlib
import json
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import app.services.snapshot_service as ss
from app.core.config import Settings
from app.repos.cache_repo import CacheRepo
from app.services.snapshot_service import SnapshotService

DATA = Path(__file__).resolve().parents[2] / "data"


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):  # noqa: D401
        return


@pytest.fixture()
def srv(tmp_path: Path):
    root = tmp_path / "www"
    root.mkdir()
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_QuietHandler, directory=str(root)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield root, base
    finally:
        server.shutdown()
        server.server_close()


def _make_snapshot(tmp_path: Path) -> tuple[Path, str, int, int]:
    src = CacheRepo(tmp_path / "seed.db")
    src.put_od("AAA", "BBB", "2026-12-21", ["train-row"])
    snap = tmp_path / "seed-snap.db"
    src.export_snapshot(snap, slim=False)
    src.close()
    raw = snap.read_bytes()
    return snap, hashlib.sha256(raw).hexdigest(), len(raw), 0


def _write_manifest(www: Path, name: str, payload: dict) -> Path:
    p = www / name
    p.write_text(json.dumps(payload), encoding="utf-8")
    return p


def _gz(src: Path, dst: Path) -> tuple[str, int]:
    with src.open("rb") as fi, gzip.open(dst, "wb", compresslevel=6) as fo:
        fo.write(fi.read())
    raw = dst.read_bytes()
    return hashlib.sha256(raw).hexdigest(), len(raw)


def _setup(tmp_path: Path, www: Path, base: str, *, mirrors=(), wrong_sha=False):
    snap, _sha, _n, _ = _make_snapshot(tmp_path)
    gz = www / "snapshot.db.gz"
    gz_sha, gz_size = _gz(snap, gz)
    manifest = {
        "schema": 1,
        "data_version": "202612211200",
        "generated_at": "2026-12-21 12:00",
        "url": f"{base}/snapshot.db.gz",
        "sha256": ("0" * 64) if wrong_sha else gz_sha,
        "size": gz_size,
        "raw_size": snap.stat().st_size,
    }
    if mirrors:
        manifest["mirrors"] = [f"{base}/{m}" for m in mirrors]
    _write_manifest(www, "manifest.json", manifest)
    settings = Settings(
        data_dir=DATA,
        user_data_dir=tmp_path / "userdata",
        snapshot_manifest_url=f"{base}/manifest.json",
    )
    return settings, manifest


def _service(tmp_path: Path, settings: Settings):
    cache = CacheRepo(tmp_path / "local.db")
    svc = SnapshotService(settings, cache)
    svc.dir.mkdir(parents=True, exist_ok=True)
    return svc, cache


def test_first_run_downloads_verifies_imports_and_cleans_up(tmp_path: Path, srv):
    www, base = srv
    settings, manifest = _setup(tmp_path, www, base)
    svc, cache = _service(tmp_path, settings)

    assert not svc.has_local_snapshot()
    svc._run()
    st = svc.status()
    assert st["state"] == "ready" and st["progress"] == 1.0, st
    assert st["data_version"] == "202612211200"
    assert st["source"] == f"{base}/snapshot.db.gz"
    assert st["imported"] == 1
    assert svc.has_local_snapshot(), "导入后应写入 snapshot_stamp，下次启动不再下载"
    got = cache.get_od("AAA", "BBB", "2026-12-21")
    assert got and got[0] == ["train-row"]
    leftover = [p.name for p in svc.dir.iterdir() if p.name.startswith("snapshot.")]
    assert leftover == [], f"下载/解压临时文件应清理：{leftover}"

    # 有标记后自动启动直接跳过、不联网
    assert svc.start() is False
    assert svc.retry() is False

    # 新实例（模拟重启）同样识别已导入标记
    cache2 = CacheRepo(tmp_path / "local.db")
    svc2 = SnapshotService(settings, cache2)
    assert svc2.has_local_snapshot() is True
    assert svc2.status()["state"] == "ready", "重启后有快照标记应直接视为 ready"
    assert svc2.start() is False
    cache2.close()
    cache.close()


def test_primary_asset_fails_falls_back_to_mirror(tmp_path: Path, srv):
    www, base = srv
    settings, _ = _setup(tmp_path, www, base, mirrors=("backup/snapshot.db.gz",))
    # 把 manifest 主地址指向不存在的路径，镜像指向真实文件
    mpath = www / "manifest.json"
    m = json.loads(mpath.read_text(encoding="utf-8"))
    m["url"] = f"{base}/missing/snapshot.db.gz"
    mpath.write_text(json.dumps(m), encoding="utf-8")
    backup = www / "backup"
    backup.mkdir()
    (www / "snapshot.db.gz").replace(backup / "snapshot.db.gz")

    svc, cache = _service(tmp_path, settings)
    svc._run()
    st = svc.status()
    assert st["state"] == "ready", st
    assert st["source"].endswith("/backup/snapshot.db.gz")
    assert cache.get_od("AAA", "BBB", "2026-12-21") is not None
    cache.close()


def test_manifest_falls_back_when_primary_manifest_unreachable(tmp_path: Path, srv, monkeypatch):
    www, base = srv
    settings, _ = _setup(tmp_path, www, base)
    settings = settings.model_copy(update={"snapshot_manifest_url": ""})
    monkeypatch.setattr(
        ss,
        "DEFAULT_SNAPSHOT_MANIFESTS",
        (f"{base}/no-such-manifest.json", f"{base}/manifest.json"),
    )
    svc, cache = _service(tmp_path, settings)
    assert svc.manifest_urls()[0].endswith("no-such-manifest.json")
    svc._run()
    assert svc.status()["state"] == "ready"
    cache.close()


def test_checksum_mismatch_fails_without_touching_cache(tmp_path: Path, srv):
    www, base = srv
    settings, _ = _setup(tmp_path, www, base, wrong_sha=True)
    svc, cache = _service(tmp_path, settings)
    svc._run()
    st = svc.status()
    assert st["state"] == "failed" and "校验失败" in st["error"], st
    assert cache.get_od("AAA", "BBB", "2026-12-21") is None
    assert not svc.has_local_snapshot()
    leftover = [p.name for p in svc.dir.iterdir() if p.name.startswith("snapshot.")]
    assert leftover == []
    cache.close()


def test_bad_manifest_schema_fails_cleanly(tmp_path: Path, srv):
    www, base = srv
    settings, _ = _setup(tmp_path, www, base)
    mpath = www / "manifest.json"
    m = json.loads(mpath.read_text(encoding="utf-8"))
    m["schema"] = 99
    mpath.write_text(json.dumps(m), encoding="utf-8")
    svc, cache = _service(tmp_path, settings)
    svc._run()
    st = svc.status()
    assert st["state"] == "failed" and "schema" in st["error"]
    assert not svc.has_local_snapshot()
    cache.close()


def test_default_snapshot_manifest_prefers_gitee_fixed_asset():
    first = ss.DEFAULT_SNAPSHOT_MANIFESTS[0]
    assert first.startswith("https://gitee.com/loker2077/the-passenger/releases/download/")
    assert "snapshot-manifest/manifest.json" in first
    assert any("github.com" in u for u in ss.DEFAULT_SNAPSHOT_MANIFESTS)
    assert any("jsdelivr.net" in u for u in ss.DEFAULT_SNAPSHOT_MANIFESTS)


def _publish_second(tmp_path: Path, www: Path, base: str, version: str = "202612211300") -> None:
    src = CacheRepo(tmp_path / "seed2.db")
    src.put_od("CCC", "DDD", "2026-12-22", ["new-row"])
    snap = tmp_path / "seed2-snap.db"
    src.export_snapshot(snap, slim=False)
    src.close()
    gz = www / "snapshot2.db.gz"
    sha, size = _gz(snap, gz)
    mpath = www / "manifest.json"
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    manifest.update(
        data_version=version,
        url=f"{base}/snapshot2.db.gz",
        sha256=sha,
        size=size,
        raw_size=snap.stat().st_size,
    )
    mpath.write_text(json.dumps(manifest), encoding="utf-8")


def test_new_snapshot_version_updates_existing_cache(tmp_path: Path, srv):
    """已导入过旧快照的桌面端，发布新版本后能后台增量更新（旧数据保留）。"""
    www, base = srv
    settings, _ = _setup(tmp_path, www, base)
    svc, cache = _service(tmp_path, settings)
    svc._run()
    assert cache.get_meta("snapshot_version") == "202612211200"
    assert cache.get_od("CCC", "DDD", "2026-12-22") is None

    _publish_second(tmp_path, www, base)
    cache.set_meta("snapshot_checked_at", "1")  # 模拟 12 小时已过
    time.sleep(1.1)  # import_snapshot 的标记精确到秒：两次导入不能落在同一秒
    assert svc.start() is True
    svc._thread.join(timeout=5)
    st = svc.status()
    assert st["state"] == "ready" and st["mode"] == "update", st
    assert cache.get_meta("snapshot_version") == "202612211300"
    assert cache.get_od("CCC", "DDD", "2026-12-22") is not None
    assert cache.get_od("AAA", "BBB", "2026-12-21") is not None, "旧快照已有的数据不能被清掉"
    cache.close()


def test_same_snapshot_version_skips_download_after_ttl(tmp_path: Path, srv, monkeypatch):
    """版本没变时即使过了检查 TTL 也只在清单层比对、不重复下载 5 MB。"""
    www, base = srv
    settings, _ = _setup(tmp_path, www, base)
    svc, cache = _service(tmp_path, settings)
    svc._run()
    called: list[int] = []

    def boom(*_a, **_k):
        called.append(1)
        raise AssertionError("同版本不应重新下载")

    monkeypatch.setattr(svc, "_download_one", boom)
    cache.set_meta("snapshot_checked_at", "1")
    svc._run()
    assert called == []
    assert svc.status()["state"] == "ready"
    cache.close()


def test_failed_update_keeps_existing_snapshot_and_hides_error(tmp_path: Path, srv):
    """更新失败不能把已有快照变成 failed 卡片：继续用旧数据，12 小时后再试。"""
    www, base = srv
    settings, _ = _setup(tmp_path, www, base)
    svc, cache = _service(tmp_path, settings)
    svc._run()
    mpath = www / "manifest.json"
    m = json.loads(mpath.read_text(encoding="utf-8"))
    m["data_version"] = "202612211300"
    m["sha256"] = "0" * 64
    mpath.write_text(json.dumps(m), encoding="utf-8")
    cache.set_meta("snapshot_checked_at", "1")

    svc._run()
    st = svc.status()
    assert st["state"] == "ready" and st["error"] == "", st
    assert st["has_snapshot"] is True
    assert cache.get_od("AAA", "BBB", "2026-12-21") is not None
    assert cache.get_meta("snapshot_version") == "202612211200"
    assert cache.get_meta("snapshot_checked_at") != "1", "失败后也应记检查时间，避免每次启动都重试"
    cache.close()
