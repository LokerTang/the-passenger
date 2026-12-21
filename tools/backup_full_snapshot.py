"""冷备全量母本：把原始抓取库导出成「未裁字段」的完整快照并 gzip 到本地 backups/。

瘦身快照只用于分发（Payload 里只保留解析器 SCHEMA 引用的字段，0 号 secret 等被置空）。
它们是单向裁剪，不能从瘦身包恢复出被裁字段。真正的全量母本来自抓取库本机
（默认 `%LOCALAPPDATA%\\ThePassenger\\passenger.db`，或 config.json 里配置的位置）。

本工具会：
  1. 检查源库是否仍是含未裁字段的全量库（防止把已经瘦身的 snapshot.db 当母本）；
  2. 用 SQLite backup 导出完整副本（含全部日期、全部原始字段），再 gzip + 写 .sha256；
  3. 放到 `backups/snapshot-full-<时间>.db.gz`（已在 .gitignore，不入库、不上传 Gitee）。

建议在发版前/调图周期后跑一次，把 backups 目录同步到私有对象存储或另一台机器；
不需要每次都传 Release（Gitee 附件配额留给分发件）。详见 README「算法亮点」与发布说明。

用法：
  python tools/backup_full_snapshot.py
  python tools/backup_full_snapshot.py --db "D:/data/passenger.db" --out D:/backups
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.script_settings import script_settings  # noqa: E402
from app.repos.cache_repo import CacheRepo  # noqa: E402

DEFAULT_OUT = ROOT / "backups"


def source_keeps_payload_fields(db_path: Path) -> bool:
    """抽几条非空 OD，确认 0 号 secret 字段仍在（未被瘦身置空）。"""
    con = sqlite3.connect(str(db_path))
    try:
        rows = con.execute(
            "SELECT payload FROM od_cache WHERE LENGTH(payload) > 2 "
            "ORDER BY fetched_at DESC LIMIT 50"
        ).fetchall()
    finally:
        con.close()
    if not rows:
        return True  # 空库没什么可判定的，导出仍是无损的
    for (raw,) in rows:
        try:
            items = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, str) and item.split("|", 1)[0]:
                return True
    return False


def create_backup(db_path: Path, out_dir: Path = DEFAULT_OUT, level: int = 6) -> tuple[Path, str, int]:
    """导出全量母本并压缩；返回 (gz 路径, sha256, gz 字节数)。"""
    if not db_path.exists():
        raise SystemExit(f"源库不存在：{db_path}")
    if not source_keeps_payload_fields(db_path):
        raise SystemExit(
            f"{db_path} 看起来已是瘦身快照（payload 的 secret 等字段已置空），"
            "请用抓取库 passenger.db 做全量母本备份"
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d%H%M%S")
    target = out_dir / f"snapshot-full-{stamp}.db.gz"
    with tempfile.TemporaryDirectory(prefix="tp-full-backup-") as tmp:
        full = Path(tmp) / "snapshot-full.db"
        cache = CacheRepo(db_path)
        try:
            cache.export_snapshot(full, slim=False)
        finally:
            cache.close()
        with full.open("rb") as fi, gzip.open(target, "wb", compresslevel=level) as fo:
            shutil.copyfileobj(fi, fo, 1 << 20)
        raw_size = full.stat().st_size
    digest = hashlib.sha256()
    size = 0
    with target.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
            size += len(chunk)
    sha = digest.hexdigest()
    target.with_name(target.name + ".sha256").write_text(f"{sha}  {target.name}\n", encoding="utf-8")
    print(f"✔ 全量母本已备份：{target}（原始 {raw_size / 1048576:.1f} MB → 压缩 {size / 1048576:.1f} MB）")
    print(f"  sha256 {sha}")
    print("  提示：backups/ 不入库；请同步到私有存储/另一台机器，Gitee 只发瘦身分发件。")
    return target, sha, size


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="冷备全量母本快照（未裁字段，gzip 到 backups/）")
    ap.add_argument("--db", default="", help="源抓取库路径（默认 script_settings().db_path）")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="备份输出目录（默认 backups/）")
    ap.add_argument("--level", type=int, default=6, help="gzip 压缩级别 1-9（默认 6）")
    args = ap.parse_args(argv)
    src = Path(args.db) if args.db else Path(script_settings().db_path)
    if not src.is_absolute():
        src = ROOT / src
    create_backup(src, Path(args.out), max(1, min(9, args.level)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
