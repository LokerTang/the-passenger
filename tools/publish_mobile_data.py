"""发布移动端离线数据包：上传整包到 Release（默认 GitHub，`--host gitee` 走旧通道）并更新清单。

为什么数据包不放 git 而放 Release：
  · 整包 3MB+，每次更新都进 git 历史会把仓库吹起来；
  · 放 Release 附件随版本长期保留，不占 git 体积。

为什么清单放 git raw：
  几百字节，路径固定，客户端只需要一个稳定入口；改一次提交一次，可追溯。

用法：
  python backend/scripts/export_static.py --bundle release/mobile-data.json
  python tools/publish_mobile_data.py --notes "新增 深圳/北京"
  python tools/publish_mobile_data.py --upload-only     # 附件已传好，只更新清单
  python tools/publish_mobile_data.py --host gitee ...  # 旧 Gitee 通道

上传需要 GitHub 令牌，从环境变量读（优先级 GITHUB_TOKEN，其次 GH_TOKEN）：
  export GITHUB_TOKEN=github_pat_xxxx   # 或 ghp_xxx
Gitee 通道仍读 GITEE_TOKEN。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from make_release import (  # noqa: E402
    DEFAULT_HOST,
    ensure_release,
    release_asset_url,
    sha256_of,
    target_remote,
    token_from_env,
    token_help,
    upload_asset,
    verify_asset,
)

MANIFEST_PATH = ROOT / "mobile-data" / "manifest.json"


def git(*args: str) -> None:
    subprocess.run(["git", *args], cwd=str(ROOT), check=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", default=str(ROOT / "release" / "mobile-data.json"))
    ap.add_argument("--notes", default="", help="更新说明，展示在手机端的更新抽屉里")
    ap.add_argument("--min-app-version", default="0.3.1", help="低于该版本的应用不接收这份数据")
    ap.add_argument("--upload-only", action="store_true", help="跳过附件上传，只重写清单并推送")
    ap.add_argument("--no-push", action="store_true", help="只写本地清单，不提交推送")
    ap.add_argument(
        "--host",
        choices=("github", "gitee"),
        default=DEFAULT_HOST,
        help="Release 发布目标（默认 github；gitee 为旧通道）",
    )
    args = ap.parse_args()

    token = token_from_env(args.host)
    if not token:
        raise SystemExit(token_help(args.host))

    bundle = Path(args.bundle)
    if not bundle.is_absolute():
        bundle = ROOT / bundle
    if not bundle.exists():
        raise SystemExit(f"整包不存在：{bundle}（先跑 export_static.py --bundle）")

    meta = json.loads(bundle.read_text(encoding="utf-8"))
    version = str(meta.get("data_version") or "")
    if not version:
        raise SystemExit("整包缺少 data_version")
    schema = int(meta.get("schema") or 0)
    if schema <= 0:
        raise SystemExit("整包缺少 schema")

    digest, size = sha256_of(bundle)
    tag = f"data-{version}"
    url = release_asset_url(tag, bundle.name, args.host)
    print(f"整包 {bundle.name}  {size / 1048576:.2f} MB  sha256 {digest[:12]}…")
    print(f"版本 {version} / {meta.get('city_count')} 城 / {meta.get('points')} 点 / schema {schema}")

    if not args.upload_only:
        body = (
            f"### 离线数据 {version}\n\n"
            f"- 生成时间：{meta.get('generated_at')}\n"
            f"- 覆盖：{meta.get('city_count')} 城 / {meta.get('points')} 站\n"
            f"- 大小：{size / 1048576:.2f} MB\n"
            f"- sha256：`{digest}`\n\n"
            "这是手机端「离线数据」里点更新下载的数据包，不是应用安装包。\n"
        )
        if args.notes:
            body += f"\n{args.notes}\n"
        release = ensure_release(tag, f"离线数据 {tag}", body, token, args.host)
        # octet-stream：避免 Capacitor 按 content-type 把 JSON 自动 parse 成对象，
        # 客户端要靠原始字节校验 sha256
        asset = upload_asset(release, bundle, token, "application/octet-stream", args.host)
        if not verify_asset(asset, size, token, args.host, url):
            raise SystemExit(f"数据包资产核验失败，先别推清单：{url}")
        print(f"  ✔ 附件可下载  {url}")

    manifest = {
        "schema": schema,
        "data_version": version,
        "generated_at": meta.get("generated_at") or time.strftime("%Y-%m-%d %H:%M"),
        "city_count": int(meta.get("city_count") or 0),
        "points": int(meta.get("points") or 0),
        "bundle_url": url,
        "sha256": digest,
        "size": size,
        "min_app_version": args.min_app_version,
        "notes": args.notes,
    }
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"  ✔ 清单已写入 {MANIFEST_PATH.relative_to(ROOT)}")

    if args.no_push:
        print("  · 已跳过提交（--no-push）")
        return 0

    git("add", str(MANIFEST_PATH.relative_to(ROOT)))
    # 没有变化（同版本重复跑）时 commit 会失败，这不是错误
    diff = subprocess.run(
        ["git", "diff", "--cached", "--quiet"], cwd=str(ROOT)
    ).returncode
    if diff != 0:
        git("commit", "-m", f"data: 离线数据 {version}（{meta.get('city_count')} 城）")
    remote = target_remote(args.host)
    git("push", remote, "main")
    print(f"  ✔ 清单已推送到 {remote}，客户端下次检查即可看到 {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
