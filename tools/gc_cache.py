"""按代清理本地缓存（不按日期）：同一线路/维度有更新数据才删旧代。

规则见 docs/本地缓存清理-详细设计.md：
  · od_cache：按 (from_code,to_code) 分组，保留最新 `od_keep` 个 fetched_at 代；
    只有一代（无论多老）绝不删除；
  · reach_cache：按 (版本|城市|入口站|分钟|车种) 维度保留最新 `reach_keep` 个
    created_at 代；旧版本/畸形键不碰。
默认只 dry-run 预览；加 --apply 才真正删除。不改文件体积（缩文件用 tools/compact_db.py）。

用法：
  python tools/gc_cache.py                       # 预览（用脚本设置的库）
  python tools/gc_cache.py --apply               # 执行清理
  python tools/gc_cache.py --db path/to.db --apply
  python tools/gc_cache.py --od-keep 2 --reach-keep 1 --apply
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.repos.cache_repo import CacheRepo  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    from app.core.script_settings import script_settings

    defaults = script_settings()
    ap = argparse.ArgumentParser(description="按代清理本地缓存（默认 dry-run）")
    ap.add_argument("--db", default=str(defaults.db_path), help="数据库路径（默认脚本设置里的库）")
    ap.add_argument("--apply", action="store_true", help="真正执行删除（默认只预览）")
    ap.add_argument("--od-keep", type=int, default=defaults.od_keep_generations, help="每条线路保留最新几代 fetched_at")
    ap.add_argument("--reach-keep", type=int, default=defaults.reach_keep_generations, help="每个查询维度保留最新几代 created_at")
    ap.add_argument("--batch", type=int, default=defaults.gc_batch_size, help="每批删除行数")
    args = ap.parse_args(argv)

    db = Path(args.db)
    if not db.exists():
        print(f"✘ 数据库不存在：{db}")
        return 2
    size_before = db.stat().st_size / 1024 / 1024
    cache = CacheRepo(db)
    try:
        res = cache.gc_old_generations(
            od_keep=args.od_keep,
            reach_keep=args.reach_keep,
            batch=args.batch,
            dry_run=not args.apply,
        )
        print(("预览（未删除）" if not args.apply else "已执行清理"))
        print(json.dumps(res, ensure_ascii=False, indent=2))
        if args.apply:
            print(f"库体积：{size_before:.1f} MB（删除后文件暂不缩小，需缩文件请跑 tools/compact_db.py）")
        print("提示：先 --apply 再按需手动 compact；清理只删“已被更新取代”的旧代，不动从未更新的数据。")
    finally:
        cache.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
