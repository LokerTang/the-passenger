"""桌面端更新：清单多源回退 + 安装包主源失败/校验不过时换镜像。"""
from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

import pytest

import app.services.update_service as us
from app.core.config import Settings
from app.services.update_service import UpdateService

DATA = Path(__file__).resolve().parents[2] / "data"


def _svc(tmp_path: Path, **overrides) -> UpdateService:
    settings = Settings(data_dir=DATA, **overrides)
    svc = UpdateService(settings, "0.4.3")
    svc.dir = tmp_path / "updates"
    svc.dir.mkdir(parents=True, exist_ok=True)
    return svc


def _fake_async_client(routes: dict, calls: list[str]):
    class Resp:
        def __init__(self, data):
            self._data = data

        def raise_for_status(self):
            return None

        def json(self):
            return self._data

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, headers=None, **kw):
            calls.append(url)
            outcome = routes.get(url)
            if outcome is None or isinstance(outcome, Exception):
                raise outcome or RuntimeError("blocked")
            return Resp(outcome)

    return Client


def test_default_manifest_prefers_gitee_and_has_mirrors():
    assert us.DEFAULT_MANIFEST.startswith("https://gitee.com/loker2077/the-passenger/raw/")
    assert any("cdn.jsdelivr.net" in u for u in us.DEFAULT_MANIFEST_MIRRORS)
    assert any("raw.githubusercontent.com" in u for u in us.DEFAULT_MANIFEST_MIRRORS)
    settings = Settings(data_dir=DATA)
    urls = UpdateService(settings, "0.4.3").manifest_urls()
    assert urls[0] == us.DEFAULT_MANIFEST and len(urls) >= 2


def test_check_falls_back_to_mirror_when_primary_blocked(tmp_path: Path, monkeypatch):
    svc = _svc(tmp_path)
    pkg = {
        "name": "ThePassenger-v0.4.4-win64.zip",
        "url": "https://gitee.example/pkg.zip",
        "mirrors": ["https://github.example/pkg.zip"],
        "size": 3,
        "sha256": "x" * 64,
    }
    routes = {
        us.DEFAULT_MANIFEST: RuntimeError("gitee blocked"),
        us.DEFAULT_MANIFEST_MIRRORS[0]: {"version": "0.4.4", "package": pkg, "page": "https://gitee.example"},
    }
    calls: list[str] = []
    monkeypatch.setattr(us.httpx, "AsyncClient", _fake_async_client(routes, calls))

    res = asyncio.run(svc.check())
    assert res["ok"] is True and res["has_update"] is True and res["latest"] == "0.4.4"
    assert calls[0] == us.DEFAULT_MANIFEST and calls[1] == us.DEFAULT_MANIFEST_MIRRORS[0]
    assert res["package"]["url"].startswith("https://gitee.example/")
    assert res["package"]["mirrors"] == ["https://github.example/pkg.zip"]


def test_check_all_sources_fail_returns_friendly_message(tmp_path: Path, monkeypatch):
    svc = _svc(tmp_path)
    calls: list[str] = []
    routes = {u: RuntimeError("blocked") for u in svc.manifest_urls()}
    monkeypatch.setattr(us.httpx, "AsyncClient", _fake_async_client(routes, calls))
    res = asyncio.run(svc.check())
    assert res["ok"] is False and "无法检查" in res["message"]
    assert calls == svc.manifest_urls()


def test_check_empty_version_falls_back(tmp_path: Path, monkeypatch):
    svc = _svc(tmp_path)
    calls: list[str] = []
    routes = {
        svc.manifest_urls()[0]: {"version": "  "},
        svc.manifest_urls()[1]: {"version": "0.4.4", "package": {"url": "https://gitee.example/p.zip"}},
    }
    monkeypatch.setattr(us.httpx, "AsyncClient", _fake_async_client(routes, calls))
    res = asyncio.run(svc.check())
    assert res["ok"] is True and res["latest"] == "0.4.4"
    assert len(calls) >= 2


def _fake_download_client(routes: dict, calls: list[str]):
    class Stream:
        def __init__(self, outcome):
            self._status, self._body = outcome

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def raise_for_status(self):
            if self._status >= 400:
                raise RuntimeError(f"HTTP {self._status}")

        @property
        def headers(self):
            return {"content-length": str(len(self._body))}

        def iter_bytes(self, n=65536):
            for i in range(0, len(self._body), n):
                yield self._body[i : i + n]

    class Client:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, method, url, headers=None, **kw):
            calls.append(url)
            outcome = routes.get(url)
            if outcome is None or isinstance(outcome, Exception):
                raise outcome or RuntimeError("blocked")
            return Stream(outcome)

    return Client


GOOD = b"new-zip-content"
GOOD_SHA = hashlib.sha256(GOOD).hexdigest()


def _pkg() -> dict:
    return {
        "name": "ThePassenger-v0.4.4-win64.zip",
        "url": "https://gitee.example/pkg.zip",
        "mirrors": ["https://github.example/pkg.zip"],
        "size": len(GOOD),
        "sha256": GOOD_SHA,
    }


def test_download_falls_back_to_mirror_on_http_error(tmp_path: Path, monkeypatch):
    svc = _svc(tmp_path)
    calls: list[str] = []
    routes = {
        "https://gitee.example/pkg.zip": (503, b"busy"),
        "https://github.example/pkg.zip": (200, GOOD),
    }
    monkeypatch.setattr(us.httpx, "Client", _fake_download_client(routes, calls))
    svc._download(_pkg())
    st = svc.state()
    assert st["status"] == "ready" and st["progress"] == 1.0
    assert calls == ["https://gitee.example/pkg.zip", "https://github.example/pkg.zip"]
    assert Path(st["path"]).read_bytes() == GOOD
    assert not (svc.dir / "ThePassenger-v0.4.4-win64.zip.part").exists()


def test_download_falls_back_to_mirror_on_checksum_mismatch(tmp_path: Path, monkeypatch):
    svc = _svc(tmp_path)
    calls: list[str] = []
    routes = {
        "https://gitee.example/pkg.zip": (200, b"corrupted-bytes"),
        "https://github.example/pkg.zip": (200, GOOD),
    }
    monkeypatch.setattr(us.httpx, "Client", _fake_download_client(routes, calls))
    svc._download(_pkg())
    st = svc.state()
    assert st["status"] == "ready", st
    assert len(calls) == 2
    assert Path(st["path"]).read_bytes() == GOOD


def test_download_all_sources_bad_reports_error_and_keeps_no_partial(tmp_path: Path, monkeypatch):
    svc = _svc(tmp_path)
    calls: list[str] = []
    routes = {
        "https://gitee.example/pkg.zip": (200, b"corrupted"),
        "https://github.example/pkg.zip": (404, b""),
    }
    monkeypatch.setattr(us.httpx, "Client", _fake_download_client(routes, calls))
    svc._download(_pkg())
    st = svc.state()
    assert st["status"] == "failed" and "校验" in st["error"]
    assert calls == ["https://gitee.example/pkg.zip", "https://github.example/pkg.zip"]
    assert not (svc.dir / "ThePassenger-v0.4.4-win64.zip").exists()
    assert not (svc.dir / "ThePassenger-v0.4.4-win64.zip.part").exists()
