"""一条命令发数据版本：离线数据包 + 桌面快照 + 用新数据重建 PWA。

用法：
  python tools/publish_data.py --notes "v0.7.0 离线数据：35 城 / 9834 站"
  python tools/publish_data.py --from-next --notes "..."      # 把 release/mobile-data-next.json 提升为正式包
  python tools/publish_data.py --skip-snapshot --no-push      # 只发移动数据（本地演练）
  python tools/publish_data.py --notes "..." --host gitee     # 应急单平台

流程（数据包与桌面快照各走原来的两个脚本，这里负责串顺序与收尾）：
  1. 可选 `--from-next`：把 `release/mobile-data-next.json` 复制为 `release/mobile-data.json`
  2. `publish_mobile_data.py`：双源上传数据包、写 `mobile-data/manifest.json`、更新 Gitee
     带 CORS 的 `data-manifest`、提交并推送
  3. `publish_desktop_snapshot.py`：导出 slim 快照、压 gzip、双源上传、更新
     `snapshot-manifest`、提交并推送
  4. 用**刚发布的**整包装一个临时 public 目录（不动工作目录的 static-data），重建
     移动包 `frontend/dist`（否则 PWA 内置的可能还是未发布的新数据 / 旧版本）

最后一步 PWA 部署仍是人工：用 `workbuddy_sites_deploy` 部署 `frontend/dist`，
再跑 `node tools/pwa_check.mjs --url "..."`。脚本会打印提示。

本脚本不会改 APP 版本号；应用版本发版请用 `tools/release_all.py`。
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from static_sync import (  # noqa: E402
    build_mobile_dist,
    cleanup_publish_public,
    prepare_publish_public,
)


def run(cmd: list[str], label: str = "") -> None:
    print(f"\n$ {label or ' '.join(cmd)}")
    subprocess.run(cmd, cwd=str(ROOT), check=True)


def app_version() -> str:
    try:
        return str(json.loads((ROOT / "version.json").read_text(encoding="utf-8"))["version"])
    except Exception:  # noqa: BLE001
        return "0.0.0"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="一条命令发数据版本（离线数据 + 桌面快照 + 重建 PWA）")
    ap.add_argument("--notes", default="", help="更新说明（手机端更新抽屉与 Release 正文）")
    ap.add_argument("--host", default="both", choices=["both", "gitee", "github"])
    ap.add_argument("--from-next", action="store_true", help="先把 release/mobile-data-next.json 复制成 release/mobile-data.json")
    ap.add_argument("--bundle", default="release/mobile-data.json", help="整包路径（默认 release/mobile-data.json）")
    ap.add_argument("--snapshot-db", default="backend/data/snapshot.db", help="桌面快照源库")
    ap.add_argument("--skip-mobile", action="store_true", help="跳过移动离线数据包")
    ap.add_argument("--skip-snapshot", action="store_true", help="跳过桌面离线快照")
    ap.add_argument("--skip-pwa-build", action="store_true", help="不重建 PWA 产物")
    ap.add_argument("--no-push", action="store_true", help="只写本地清单/不提交推送（演练）")
    args = ap.parse_args(argv)

    bundle = Path(args.bundle)
    if not bundle.is_absolute():
        bundle = ROOT / bundle

    # 1) 提升 next
    if args.from_next:
        src = ROOT / "release" / "mobile-data-next.json"
        if not src.exists():
            raise SystemExit(f"找不到 {src}（定时任务还没导出新数据？）")
        if bundle.resolve() == (ROOT / "release" / "mobile-data.json").resolve():
            shutil.copyfile(src, bundle)
            print(f"✔ 已把 {src.name} 复制为 {bundle.relative_to(ROOT)}")

    if not bundle.exists():
        raise SystemExit(f"整包不存在：{bundle}（先 export_static.py --bundle {bundle}）")

    meta = json.loads(bundle.read_text(encoding="utf-8"))
    data_version = str(meta.get("data_version") or "")
    if not data_version:
        raise SystemExit("整包缺少 data_version")
    print(
        f"数据版本 {data_version} / {meta.get('city_count')} 城 / {meta.get('points')} 点 "
        f"（APP 版本保持 {app_version()}）"
    )

    # 2) 移动离线数据包
    if not args.skip_mobile:
        cmd = [
            PY, "tools/publish_mobile_data.py",
            "--bundle", str(bundle),
            "--notes", args.notes,
            "--host", args.host,
        ]
        if args.no_push:
            cmd.append("--no-push")
        run(cmd, label="publish_mobile_data.py")
    else:
        print("\n=== 跳过移动离线数据包（--skip-mobile） ===")

    # 3) 桌面快照
    if not args.skip_snapshot:
        snap_db = Path(args.snapshot_db)
        if not snap_db.is_absolute():
            snap_db = ROOT / snap_db
        if not snap_db.exists():
            raise SystemExit(f"快照库不存在：{snap_db}")
        cmd = [
            PY, "tools/publish_desktop_snapshot.py",
            "--db", str(snap_db),
            "--notes", args.notes,
            "--host", args.host,
        ]
        if args.no_push:
            cmd.append("--no-push")
        run(cmd, label="publish_desktop_snapshot.py")
    else:
        print("\n=== 跳过桌面离线快照（--skip-snapshot） ===")

    # 4) 用刚发布的整包重建 PWA
    if not args.skip_pwa_build:
        stage, summary = prepare_publish_public(ROOT, bundle)
        print(
            f"\n✔ 构建用 static-data 已对齐已发布数据 {summary['data_version']}"
            f"（{summary['city_count']} 城 / {summary['points']} 点，只写临时 public 目录，"
            "不动 frontend/public/static-data）"
        )
        try:
            dist = build_mobile_dist(ROOT, app_version(), public_dir=stage)
        finally:
            cleanup_publish_public(ROOT, stage)
        print(f"✔ 移动包已构建：{dist}")
        print("\n下一步（人工）：")
        print("  1. 用 workbuddy_sites_deploy 部署 frontend/dist（domainPrefix=rail-weekend-trip，language=static）")
        print('  2. node tools/pwa_check.mjs --url "https://rail-weekend-trip.app.workbuddy.host/?sharecode=6JPC4PQOCU"')
        print("  3. 可选：刷新 jsDelivr 清单缓存 https://purge.jsdelivr.net/gh/LokerTang/the-passenger@main/mobile-data/manifest.json")
        print("  4. 更新 README 的当前数据口径并提交（如尚未）")
    else:
        print("\n=== 跳过 PWA 构建（--skip-pwa-build） ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
