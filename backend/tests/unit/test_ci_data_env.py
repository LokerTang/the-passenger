"""CI 数据层准备脚本：sources 回退、sha256/大小校验、gzip 解压。"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _load():
    spec = importlib.util.spec_from_file_location("ci_data_env", ROOT / "tools" / "ci_data_env.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_urls_from_manifest_primary_then_mirrors():
    mod = _load()
    m = {"url": "https://gitee.example/a.gz", "mirrors": ["https://github.example/a.gz", "", "https://gitee.example/a.gz"]}
    assert mod.urls_from_manifest(m) == [
        "https://gitee.example/a.gz",
        "https://github.example/a.gz",
        "https://gitee.example/a.gz",
    ]


def test_verify_and_extract(tmp_path: Path):
    import gzip
    import hashlib

    mod = _load()
    body = b"sqlite-bytes" * 100
    gz = tmp_path / "s.db.gz"
    with gzip.open(gz, "wb") as fh:
        fh.write(body)
    digest = hashlib.sha256(gz.read_bytes()).hexdigest()

    assert mod.verify_file(gz, digest, gz.stat().st_size) == digest
    with pytest.raises(SystemExit):
        mod.verify_file(gz, "0" * 64, gz.stat().st_size)
    with pytest.raises(SystemExit):
        mod.verify_file(gz, digest, gz.stat().st_size + 1)
    # 清单缺 sha256/size 必须拒绝，而不是跳过校验
    for bad_sha in ("", None, "abc", "z" * 64):
        with pytest.raises(SystemExit):
            mod.verify_file(gz, bad_sha, gz.stat().st_size)  # type: ignore[arg-type]
    for bad_size in (None, 0, -1, True, "10"):
        with pytest.raises(SystemExit):
            mod.verify_file(gz, digest, bad_size)  # type: ignore[arg-type]

    out = tmp_path / "sub" / "passenger.db"
    raw = mod.extract_gz(gz, out)
    assert raw == len(body) and out.read_bytes() == body
    assert not out.with_suffix(".db.tmp").exists()


def test_prepare_falls_back_to_mirror_and_rejects_bad_sha(tmp_path: Path, monkeypatch):
    mod = _load()
    import gzip
    import hashlib

    body = b"sqlite!"
    gz1 = tmp_path / "primary.db.gz"
    with gzip.open(gz1, "wb") as fh:
        fh.write(body)
    sha = hashlib.sha256(gz1.read_bytes()).hexdigest()
    # url1 是 file:// 不存在的文件 → 回退 file://镜像
    manifest = {
        "schema": 1,
        "data_version": "202612211200",
        "url": (tmp_path / "nope.db.gz").as_uri(),
        "mirrors": [gz1.as_uri()],
        "sha256": sha,
        "size": gz1.stat().st_size,
    }
    mpath = tmp_path / "manifest.json"
    mpath.write_text(json.dumps(manifest), encoding="utf-8")
    out = tmp_path / "passenger.db"
    mod.prepare(mpath, out)
    assert out.read_bytes() == body

    bad = dict(manifest, sha256="0" * 64)
    mpath.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(SystemExit):
        mod.prepare(mpath, tmp_path / "bad.db")
    assert not (tmp_path / "bad.db").exists()
    assert not (tmp_path / "bad.db.gz.download").exists()

    # 清单缺字段：在下载之前就拒绝
    for field in ("sha256", "size"):
        missing = dict(manifest)
        missing.pop(field)
        mpath.write_text(json.dumps(missing), encoding="utf-8")
        target = tmp_path / f"missing-{field}.db"
        with pytest.raises(SystemExit):
            mod.prepare(mpath, target)
        assert not target.exists()
