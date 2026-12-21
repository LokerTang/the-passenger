"""发布桌面端首次运行快照：snapshot.db → gzip → 双源 Release 附件 + 固定清单。

桌面安装包不再内置 snapshot.db（之前 99MB 里约 73MB 是它）。首次启动若本地还没有快照标记，
`SnapshotService` 会按清单从 Gitee 主源 / GitHub 镜像下载 `snapshot.db.gz`（约 63MB），
校验 sha256 后解压并导入本地 OD 缓存；与移动端离线数据同一套「清单 + Release 附件 + 校验」形式。

发布内容：
  · 每个平台一个数据 Release `snapshot-<版本>`，附件 `snapshot.db.gz`（不是应用安装包）；
  · 两个平台的固定 Release `snapshot-manifest` 下覆盖上传 `manifest.json`（客户端无需等
    git push / CDN 缓存即可读到最新清单）；
  · 仓库里写入 `desktop-snapshot/manifest.json` 并提交（供 jsDelivr / raw 兜底与追溯）；
  · 发版后自动清理旧附件（每个平台只留最新 3 份快照）。

用法：
  python tools/publish_desktop_snapshot.py                      # 用 backend/data/snapshot.db
  python tools/publish_desktop_snapshot.py --notes "覆盖 29 城 / 7779 站"
  python tools/publish_desktop_snapshot.py --no-push            # 只上传，不提交推送仓库
  python tools/publish_desktop_snapshot.py --host gitee         # 应急只发 Gitee

令牌从环境变量读：GITEE_TOKEN、GITHUB_TOKEN（或 GH_TOKEN）；默认双发两个都要。
"""

from __future__ import annotations

import argparse
import gzip
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "backend"))

from app.crawler.parser import EXPECTED_FIELDS  # noqa: E402
from app.repos.cache_repo import (  # noqa: E402
    SLIM_FORMAT_VERSION,
    SLIM_KEEP_FIELDS,
    CacheRepo,
)

from make_release import (  # noqa: E402
    DEFAULT_HOST_ARG,
    HOST_CHOICES,
    PRIMARY_HOST,
    SNAPSHOT_MANIFEST_TAG,
    ensure_release,
    host_label,
    push_main,
    release_asset_url,
    resolve_hosts,
    sha256_of,
    token_from_env,
    token_help,
    upload_asset,
    verify_asset,
)

ASSET_NAME = "snapshot.db.gz"
MANIFEST_ASSET = "manifest.json"
MANIFEST_PATH = ROOT / "desktop-snapshot" / "manifest.json"


def default_app_version() -> str:
    try:
        data = json.loads((ROOT / "version.json").read_text(encoding="utf-8"))
        return str(data.get("version") or "0.4.3")
    except Exception:  # noqa: BLE001
        return "0.4.3"


def gzip_file(src: Path, dst: Path, level: int = 6) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with src.open("rb") as fi, gzip.open(dst, "wb", compresslevel=level) as fo:
        shutil.copyfileobj(fi, fo, 1 << 20)


def build_snapshot_manifest(
    *,
    db_path: Path,
    digest: str,
    size: int,
    version: str,
    generated_at: str,
    tag: str,
    hosts: tuple[str, ...] | list[str],
    min_app_version: str,
    notes: str = "",
    raw_size: int | None = None,
    slim: bool = True,
) -> dict:
    """构造 desktop-snapshot/manifest.json：url 用主源（Gitee），其余进 mirrors。

    slim_* 字段是格式说明：客户端忽略即可；排障/未来升级时可确认这份快照是否裁过字段。
    """
    targets = list(hosts) or [PRIMARY_HOST]
    primary = targets[0]
    manifest = {
        "schema": 1,
        "data_version": version,
        "generated_at": generated_at,
        "url": release_asset_url(tag, ASSET_NAME, primary),
        "sha256": digest,
        "size": size,
        "raw_size": raw_size if raw_size is not None else (db_path.stat().st_size if db_path.exists() else 0),
        "slim": bool(slim),
        "slim_version": SLIM_FORMAT_VERSION if slim else 0,
        "kept_fields": len(SLIM_KEEP_FIELDS) if slim else EXPECTED_FIELDS,
        "min_app_version": min_app_version,
        "notes": notes,
    }
    mirrors = [release_asset_url(tag, ASSET_NAME, h) for h in targets[1:] if h != primary]
    if mirrors:
        manifest["mirrors"] = mirrors
    return manifest


def publish_manifest_asset(manifest_path: Path, token: str, host: str) -> str:
    """把最新 manifest.json 覆盖上传到固定 Release，保证无需 git push 也能立刻读到。"""
    body = (
        "此 Release 只保存最新的桌面离线快照清单 `manifest.json`（指向 snapshot-<版本> "
        "Release 里的 snapshot.db.gz）。桌面端首次启动自动读取，不用手动下载这里的文件。"
    )
    release = ensure_release(
        SNAPSHOT_MANIFEST_TAG, "桌面离线快照清单（最新）", body, token, host
    )
    asset = upload_asset(
        release, manifest_path, token, "application/json", host, force_replace=True
    )
    url = release_asset_url(SNAPSHOT_MANIFEST_TAG, MANIFEST_ASSET, host)
    if not verify_asset(asset, manifest_path.stat().st_size, token, host, url):
        raise SystemExit(f"{host_label(host)} 固定快照清单附件核验失败：{url}")
    print(f"  ✔ 固定快照清单（{host_label(host)}）  {url}")
    return url


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="发布桌面端首次运行快照（双源：Gitee 主 + GitHub 备）")
    ap.add_argument("--db", default=str(ROOT / "backend" / "data" / "snapshot.db"))
    ap.add_argument("--version", default="", help="数据版本号，默认当前时间 YYYYMMDDHHMM")
    ap.add_argument("--notes", default="", help="更新说明")
    ap.add_argument("--min-app-version", default="", help="低于该版本的应用不接收这份快照")
    ap.add_argument(
        "--host",
        choices=HOST_CHOICES,
        default=DEFAULT_HOST_ARG,
        help="发布目标：both（默认，Gitee 主 + GitHub 备）/ gitee / github",
    )
    ap.add_argument("--no-push", action="store_true", help="只上传附件与固定清单，不提交推送仓库")
    ap.add_argument(
        "--no-slim",
        action="store_true",
        help="不裁字段直接压原库（仅调试；发布默认先导出 slim 副本再压）",
    )
    args = ap.parse_args(argv)

    db_path = Path(args.db)
    if not db_path.is_absolute():
        db_path = ROOT / db_path
    if not db_path.exists():
        raise SystemExit(f"快照不存在：{db_path}（先跑 build_snapshot.py / build_queue.py）")

    hosts = resolve_hosts(args.host)
    tokens: dict[str, str] = {}
    for h in hosts:
        token = token_from_env(h)
        if not token:
            raise SystemExit(token_help(h))
        tokens[h] = token

    version = (args.version or time.strftime("%Y%m%d%H%M")).strip()
    generated_at = time.strftime("%Y-%m-%d %H:%M")
    tag = f"snapshot-{version}"
    min_app = args.min_app_version or default_app_version()

    with tempfile.TemporaryDirectory(prefix="tp-snapshot-") as tmp:
        gz_path = Path(tmp) / ASSET_NAME
        source = db_path
        if not args.no_slim:
            # 发布版一律先导出 slim 副本：剔除解析器不用的字段（secret 等占 payload
            # 约 60%），线路一条不丢；实测 gzip 从 ~63MB 降到几 MB。源库保持不动。
            slim_db = Path(tmp) / "snapshot.db"
            print(f"导出瘦身快照 {db_path.name}（{db_path.stat().st_size / 1048576:.1f} MB）…")
            src = CacheRepo(db_path)
            try:
                src.export_snapshot(slim_db, slim=True)
            finally:
                src.close()
            source = slim_db
            print(f"  slim 副本 {slim_db.stat().st_size / 1048576:.1f} MB")
        print(f"压缩 {source.name}（{source.stat().st_size / 1048576:.1f} MB）…")
        gzip_file(source, gz_path)
        digest, size = sha256_of(gz_path)
        print(f"✔ {ASSET_NAME}  {size / 1048576:.2f} MB  sha256 {digest[:12]}…")
        source_slim_bytes = source.stat().st_size

        body = (
            f"### 桌面离线快照 {version}\n\n"
            f"- 生成时间：{generated_at}\n"
            f"- 原始大小：{source.stat().st_size / 1048576:.1f} MB\n"
            f"- 压缩大小：{size / 1048576:.2f} MB\n"
            f"- sha256：`{digest}`\n\n"
            "这是桌面版首次启动时后台下载的离线查询快照（`snapshot.db.gz`），不是应用安装包。\n"
        )
        if args.notes:
            body += f"\n{args.notes}\n"

        for h in hosts:
            token = tokens[h]
            print(f"→ {host_label(h)} Release（{tag}）")
            release = ensure_release(tag, f"桌面离线快照 {tag}", body, token, h)
            asset = upload_asset(release, gz_path, token, "application/gzip", h)
            url = release_asset_url(tag, ASSET_NAME, h)
            if not verify_asset(asset, size, token, h, url):
                raise SystemExit(f"{host_label(h)} 快照附件核验失败：{url}")
            print(f"  ✔ 快照附件  {url}")

    manifest = build_snapshot_manifest(
        db_path=db_path,
        digest=digest,
        size=size,
        raw_size=source_slim_bytes,
        version=version,
        generated_at=generated_at,
        tag=tag,
        hosts=hosts,
        min_app_version=min_app,
        notes=args.notes,
        slim=not args.no_slim,
    )
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"  ✔ 清单已写入 {MANIFEST_PATH.relative_to(ROOT)}")
    print(f"  ✔ 主下载地址（{host_label(hosts[0])}）  {manifest['url']}")
    for u in manifest.get("mirrors", []):
        print(f"  ✔ 备用下载地址  {u}")

    for h in hosts:
        print(f"→ {host_label(h)} 固定清单 Release（{SNAPSHOT_MANIFEST_TAG}）")
        publish_manifest_asset(MANIFEST_PATH, tokens[h], h)

    if args.no_push:
        print("  · 已跳过提交与推送（--no-push）")
        return 0

    subprocess.run(["git", "add", str(MANIFEST_PATH.relative_to(ROOT))], cwd=str(ROOT), check=True)
    diff = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=str(ROOT)).returncode
    if diff != 0:
        subprocess.run(
            ["git", "commit", "-m", f"data: 桌面离线快照 {version}（{size / 1048576:.1f} MB）"],
            cwd=str(ROOT),
            check=True,
        )
    push_main(hosts)
    print(f"  ✔ 快照清单已推送到 {', '.join(hosts)}")

    try:
        import prune_releases

        prune_releases.prune_hosts(
            hosts, keep=3, keep_data=3, keep_snapshot=3, apply=True
        )
    except Exception as exc:  # noqa: BLE001
        print(f"  ⚠ 旧快照清理失败（不影响本次发布，可手动跑 tools/prune_releases.py）：{exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
