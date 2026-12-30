"""发布移动端离线数据包：双源上传整包到 Release（Gitee 主 + GitHub 备）并更新清单。

为什么数据包不放 git 而放 Release：
  · 整包 3MB+，每次更新都进 git 历史会把仓库吹起来；
  · 放 Release 附件随版本长期保留，不占 git 体积。

为什么清单放 git raw：
  几百字节，路径固定，客户端只需要一个稳定入口；改一次提交一次，可追溯。
  另外会在 Gitee 的固定 Release `data-manifest` 上覆盖上传一份 manifest.json：
  Gitee Release 附件（foruda.gitee.com）带 `Access-Control-Allow-Origin: *`，
  网页 PWA 靠它读最新清单（Gitee raw 没有 CORS，浏览器读不了）。

双源与向后兼容：
  · manifest 的 `bundle_url` 写 Gitee 主地址（老客户端只认这个字段，自动走 Gitee）；
  · `bundle_mirrors` 写 GitHub 备地址（新客户端下载失败/校验不过时换源）。

用法：
  python backend/scripts/export_static.py --bundle release/mobile-data.json
  python tools/publish_mobile_data.py --notes "新增 深圳/北京"
  python tools/publish_mobile_data.py --upload-only     # 附件已传好，只更新清单
  python tools/publish_mobile_data.py --host gitee ...  # 只发 Gitee（应急单发）

上传令牌从环境变量读：
  GITHUB_TOKEN（或 GH_TOKEN）与 GITEE_TOKEN；默认双发时两个都要。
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
    DATA_MANIFEST_TAG,
    DEFAULT_HOST_ARG,
    HOST_CHOICES,
    PRIMARY_HOST,
    ensure_release,
    host_label,
    push_main,
    find_release,
    gitee_api_asset_download_url,
    gitee_attach_files,
    release_asset_url,
    resolve_hosts,
    sha256_of,
    token_from_env,
    token_help,
    upload_asset,
    verify_asset,
)

MANIFEST_PATH = ROOT / "mobile-data" / "manifest.json"


def git(*args: str) -> None:
    subprocess.run(["git", *args], cwd=str(ROOT), check=True)


def build_manifest(
    *,
    schema: int,
    version: str,
    generated_at: str,
    city_count: int,
    points: int,
    tag: str,
    bundle_name: str,
    digest: str,
    size: int,
    hosts: tuple[str, ...] | list[str],
    min_app_version: str = "0.3.1",
    notes: str = "",
    gitee_api_url: str | None = None,
) -> dict:
    """构造 mobile-data/manifest.json：bundle_url 用主源（Gitee），其余进 bundle_mirrors。

    gitee_api_url 是 Gitee API v5 的附件下载地址（带 CORS 头），排在 bundle_mirrors
    最前面：网页 PWA 的普通 fetch 可以走它，老客户端也能自动回退到它。
    """
    targets = list(hosts) or [PRIMARY_HOST]
    primary = targets[0]
    manifest = {
        "schema": schema,
        "data_version": version,
        "generated_at": generated_at,
        "city_count": city_count,
        "points": points,
        "bundle_url": release_asset_url(tag, bundle_name, primary),
        "sha256": digest,
        "size": size,
        "min_app_version": min_app_version,
        "notes": notes,
    }
    mirrors: list[str] = []
    if gitee_api_url:
        mirrors.append(gitee_api_url)
    mirrors.extend(release_asset_url(tag, bundle_name, h) for h in targets[1:] if h != primary)
    # 去重保序
    mirrors = list(dict.fromkeys(mirrors))
    if mirrors:
        manifest["bundle_mirrors"] = mirrors
    return manifest


def find_gitee_api_url(tag: str, asset_name: str, token: str) -> str | None:
    """查询 Gitee Release 附件 id 并拼出带 CORS 的 API 下载地址。"""
    release = find_release(tag, token, "gitee")
    if not release:
        return None
    release_id = release.get("id")
    if release_id is None:
        return None
    asset_id = next(
        (
            a.get("id")
            for a in (release.get("assets") or [])
            if a.get("name") == asset_name and a.get("id")
        ),
        None,
    )
    if asset_id is None:
        asset_id = next(
            (
                a.get("id")
                for a in gitee_attach_files(release_id, token)
                if a.get("name") == asset_name and a.get("id")
            ),
            None,
        )
    if asset_id is None:
        return None
    return gitee_api_asset_download_url(release_id, asset_id)


def publish_cors_manifest(token: str) -> str:
    """把最新 manifest.json 覆盖上传到 Gitee 固定的 data-manifest Release（带 CORS）。

    网页 PWA 通过 `https://gitee.com/<repo>/releases/download/data-manifest/manifest.json`
    读取清单。必须 force_replace：同名文件大小可能恰好一致，不能按大小判断内容相同。
    """
    body = (
        "此 Release 只保存最新的 `manifest.json`，供网页 PWA 读取（Gitee Release 附件带 CORS，"
        "raw 链接没有）。每次发布离线数据时自动覆盖，不需要手动下这里的文件。"
    )
    release = ensure_release(DATA_MANIFEST_TAG, "离线数据清单（最新）", body, token, "gitee")
    asset = upload_asset(
        release, MANIFEST_PATH, token, "application/json", "gitee", force_replace=True
    )
    url = release_asset_url(DATA_MANIFEST_TAG, MANIFEST_PATH.name, "gitee")
    size = MANIFEST_PATH.stat().st_size
    if not verify_asset(asset, size, token, "gitee", url):
        raise SystemExit(f"固定清单附件核验失败：{url}")
    print(f"  ✔ 网页 PWA 清单（CORS）  {url}")
    return url


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", default=str(ROOT / "release" / "mobile-data.json"))
    ap.add_argument("--notes", default="", help="更新说明，展示在手机端的更新抽屉里")
    ap.add_argument("--min-app-version", default="0.3.1", help="低于该版本的应用不接收这份数据")
    ap.add_argument("--upload-only", action="store_true", help="跳过附件上传，只重写清单并推送")
    ap.add_argument("--no-push", action="store_true", help="只写本地清单，不提交推送")
    ap.add_argument(
        "--host",
        choices=HOST_CHOICES,
        default=DEFAULT_HOST_ARG,
        help="发布目标：both（默认，Gitee 主 + GitHub 备）/ gitee / github（应急单发）",
    )
    args = ap.parse_args()

    hosts = resolve_hosts(args.host)
    tokens: dict[str, str] = {}
    for h in hosts:
        token = token_from_env(h)
        if not token:
            raise SystemExit(token_help(h))
        tokens[h] = token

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
    primary = hosts[0]
    print(f"整包 {bundle.name}  {size / 1048576:.2f} MB  sha256 {digest[:12]}…")
    print(f"版本 {version} / {meta.get('city_count')} 城 / {meta.get('points')} 点 / schema {schema}")

    gitee_api_url: str | None = None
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
        for h in hosts:
            token = tokens[h]
            print(f"→ {host_label(h)} Release（{tag}）")
            release = ensure_release(tag, f"离线数据 {tag}", body, token, h)
            # octet-stream：避免 Capacitor 按 content-type 把 JSON 自动 parse 成对象，
            # 客户端要靠原始字节校验 sha256
            asset = upload_asset(release, bundle, token, "application/octet-stream", h)
            url = release_asset_url(tag, bundle.name, h)
            if not verify_asset(asset, size, token, h, url):
                raise SystemExit(f"{host_label(h)} 数据包资产核验失败，先别推清单：{url}")
            print(f"  ✔ 附件可下载  {url}")
            if h == "gitee":
                rid = release.get("id")
                aid = asset.get("id")
                if aid is None and rid is not None:
                    aid = next(
                        (
                            a.get("id")
                            for a in gitee_attach_files(rid, token)
                            if a.get("name") == bundle.name and a.get("id")
                        ),
                        None,
                    )
                if rid is not None and aid is not None:
                    gitee_api_url = gitee_api_asset_download_url(rid, aid)
                    print(f"  ✔ 浏览器跨域地址  {gitee_api_url}")
                else:
                    print("  ⚠ 未取得 Gitee 附件 id，清单暂不放浏览器跨域地址")

    if gitee_api_url is None and "gitee" in hosts:
        gitee_api_url = find_gitee_api_url(tag, bundle.name, tokens["gitee"])
        if gitee_api_url:
            print(f"  ✔ 浏览器跨域地址（复用已有附件）  {gitee_api_url}")
        else:
            print("  ⚠ 未找到 Gitee 附件 id，清单暂不放浏览器跨域地址")

    manifest = build_manifest(
        schema=schema,
        version=version,
        generated_at=meta.get("generated_at") or time.strftime("%Y-%m-%d %H:%M"),
        city_count=int(meta.get("city_count") or 0),
        points=int(meta.get("points") or 0),
        tag=tag,
        bundle_name=bundle.name,
        digest=digest,
        size=size,
        hosts=hosts,
        min_app_version=args.min_app_version,
        notes=args.notes,
        gitee_api_url=gitee_api_url,
    )
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"  ✔ 清单已写入 {MANIFEST_PATH.relative_to(ROOT)}")
    print(f"  ✔ 主下载地址（{host_label(primary)}）  {manifest['bundle_url']}")
    for u in manifest.get("bundle_mirrors", []):
        print(f"  ✔ 备用下载地址  {u}")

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
    push_main(hosts)
    print(f"  ✔ 清单已推送到 {', '.join(hosts)}，客户端下次检查即可看到 {version}")

    if "gitee" in hosts:
        # 网页 PWA 用带 CORS 的固定地址读最新清单
        publish_cors_manifest(tokens["gitee"])

    # 发布新数据包后始终按保留策略清理（单平台也清），旧数据包只留最近 3 份；
    # 全量母本/备份（tag 或文件名含 full/backup）由 prune_releases 豁免，永远不动。
    try:
        import prune_releases

        prune_releases.prune_hosts(hosts, keep=3, keep_data=3, apply=True)
    except Exception as exc:  # noqa: BLE001
        print(f"  ⚠ 旧数据包清理失败（不影响本次发布，可手动跑 tools/prune_releases.py）：{exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
