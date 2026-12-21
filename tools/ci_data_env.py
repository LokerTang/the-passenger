"""CI 数据层准备：下载桌面快照并解压成默认数据目录的 passenger.db。

为什么要下载而不是把 snapshot.db 入库：快照 ~5MB（slim gzip），
放仓库每次构建都会膨胀；放 Release 附件按双源发布，CI 直接复用同一份
`desktop-snapshot/manifest.json`（先主源 Gitee，失败回退 mirrors），校验 sha256。

之后 CI 即可跑：
  python backend/scripts/export_static.py --bundle release/mobile-data.json
  npm run test:data  /  python tools/audit_static.py
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import shutil
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_DEFAULT = ROOT / "desktop-snapshot" / "manifest.json"
UA = "ThePassenger-ci/1.0"


def local_data_dir() -> Path:
    """与 app.core.config.user_data_dir 同口径（跨平台一致）。"""
    import os

    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = Path(base) / "ThePassenger"
    path.mkdir(parents=True, exist_ok=True)
    return path


def urls_from_manifest(manifest: dict) -> list[str]:
    urls = [str(manifest.get("url") or "").strip()]
    urls += [str(u).strip() for u in (manifest.get("mirrors") or [])]
    return [u for u in urls if u]


def fetch_first(urls: list[str], dest: Path, timeout: float = 60.0) -> str:
    last: Exception | None = None
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r, dest.open("wb") as fh:
                shutil.copyfileobj(r, fh, 1 << 20)
            return url
        except Exception as exc:  # noqa: BLE001 换下一个镜像
            last = exc
            print(f"  ✗ {url}: {exc}")
    raise SystemExit(f"所有快照源都下载失败：{last}")


def verify_file(path: Path, expected_sha: str, expected_size: int | None = None) -> str:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
            size += len(chunk)
    got = digest.hexdigest()
    if expected_sha and got != expected_sha.lower():
        raise SystemExit(f"快照 sha256 不匹配：期望 {expected_sha[:12]}… 实际 {got[:12]}…")
    if expected_size is not None and size != expected_size:
        raise SystemExit(f"快照大小不匹配：期望 {expected_size} 实际 {size}")
    return got


def extract_gz(gz_path: Path, target: Path) -> int:
    """流式解压到临时文件再原子替换，避免半文件被后续脚本读到。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    try:
        with gzip.open(gz_path, "rb") as fi, tmp.open("wb") as fo:
            shutil.copyfileobj(fi, fo, 1 << 20)
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)
    return target.stat().st_size


def prepare(manifest_path: Path, out: Path | None = None) -> Path:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    urls = urls_from_manifest(manifest)
    if not urls:
        raise SystemExit(f"{manifest_path} 里没有可用下载地址")
    # 用 <目标>.download 临时文件
    dest = out or (local_data_dir() / "passenger.db")
    tmp_gz = dest.with_suffix(".db.gz.download")
    tmp_gz.parent.mkdir(parents=True, exist_ok=True)
    try:
        used = fetch_first(urls, tmp_gz)
        print(f"✔ 已下载快照：{used}")
        verify_file(tmp_gz, str(manifest.get("sha256") or ""), manifest.get("size"))
        print(f"✔ sha256 校验通过（{tmp_gz.stat().st_size / 1048576:.2f} MB）")
        raw = extract_gz(tmp_gz, dest)
        print(f"✔ 已解压到 {dest}（{raw / 1048576:.1f} MB，数据版本 {manifest.get('data_version')}）")
    finally:
        tmp_gz.unlink(missing_ok=True)
    return dest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="CI：下载并解压桌面快照到默认数据目录")
    ap.add_argument("--manifest", type=Path, default=MANIFEST_DEFAULT)
    ap.add_argument("--out", type=Path, default=None, help="覆盖输出数据库路径（默认与桌面端一致）")
    args = ap.parse_args(argv)
    prepare(args.manifest, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
