"""离线压缩本地缓存库（VACUUM）：仅用户明确执行时运行，绝不放在启动/定时路径。

删行后 SQLite 会把空闲页留给后续写入复用，所以文件不一定立刻变小；想真正缩小
文件时，先退出桌面端并暂停抓取任务，再运行本工具（默认先备份）。

用法：
  python tools/compact_db.py                 # 预览
  python tools/compact_db.py --yes           # 执行 VACUUM（先备份到 backups/）
  python tools/compact_db.py --db path --no-backup --yes
"""
from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def main(argv: list[str] | None = None) -> int:
    from app.core.script_settings import script_settings

    defaults = script_settings()
    ap = argparse.ArgumentParser(description="离线 VACUUM 压缩本地缓存库（需退出桌面、暂停抓取）")
    ap.add_argument("--db", default=str(defaults.db_path), help="数据库路径")
    ap.add_argument("--yes", action="store_true", help="确认执行 VACUUM")
    ap.add_argument("--no-backup", action="store_true", help="跳过压缩前备份（不推荐）")
    args = ap.parse_args(argv)

    db = Path(args.db)
    if not db.exists():
        print(f"✘ 数据库不存在：{db}")
        return 2
    before = db.stat().st_size / 1024 / 1024
    print(f"数据库：{db}\n当前体积：{before:.1f} MB")
    if not args.yes:
        print("预览模式：加 --yes 才会执行 VACUUM。请先退出桌面端并暂停每小时抓取任务。")
        return 0

    if not args.no_backup:
        backups = ROOT / "backups"
        backups.mkdir(parents=True, exist_ok=True)
        bak = backups / f"passenger-before-compact-{time.strftime('%Y%m%d%H%M%S')}.db"
        try:
            src = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
            dst = sqlite3.connect(str(bak))
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
            print(f"已备份：{bak}（{bak.stat().st_size / 1024 / 1024:.1f} MB）")
        except Exception as exc:  # noqa: BLE001
            print(f"✘ 备份失败，已中止（避免无备份压缩）：{exc}")
            return 1

    try:
        conn = sqlite3.connect(str(db), timeout=2, isolation_level=None)
        conn.execute("PRAGMA busy_timeout=2000")
        t0 = time.time()
        conn.execute("VACUUM")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.close()
    except sqlite3.OperationalError as exc:
        print(f"✘ VACUUM 失败（{exc}）。请先退出桌面端并暂停抓取任务后再试。")
        return 1
    after = db.stat().st_size / 1024 / 1024
    print(f"✔ 完成：{before:.1f} MB → {after:.1f} MB（{time.time() - t0:.1f}s）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
