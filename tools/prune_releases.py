"""清理历史 Release 附件，控制 Gitee 1GB 配额与 GitHub 仓库体积（默认双平台）。

保留策略（两个平台各自独立计算，默认都只留最新 3 套）：
  · 应用版本 Release（tag 以 `v` 开头）：只保留最新 `--keep` 套（默认 3）的附件，
    更早版本的 zip / apk / 二维码等附件删除；
  · 离线数据 Release（tag 以 `data-` 开头且不是固定清单 `data-manifest`）：
    只保留最新 `--keep-data` 份（默认 3）的 mobile-data.json，更早的删除；
  · 桌面快照 Release（tag 以 `snapshot-` 开头且不是固定清单 `snapshot-manifest`）：
    只保留最新 `--keep-snapshot` 份（默认 3）的 snapshot.db.gz，更早的删除；
  · 固定清单 Release `data-manifest` / `snapshot-manifest` 与其他未知 tag 一律不动；
  · **全量母本/备份永不清理**：tag 或附件名含 `full` / `backup` / `全量` 的（例如
    `snapshot-full-*` 里的全量 `passenger.db` 备份）不计入保留份数、也不会被删；
  · **Release 说明、tag、源码归档都保留**：老版本页面还在、说明还在，只是下载按钮没了；
  · 当前 `version.json` / `mobile-data/manifest.json` 指向的最新附件永远在保留窗口内。

用法：
  python tools/prune_releases.py                      # 预览两个平台会删什么（默认不动手）
  python tools/prune_releases.py --apply              # 真删，各自只留最新 3 套
  python tools/prune_releases.py --keep 3 --keep-data 3 --apply
  python tools/prune_releases.py --host gitee --apply

令牌从环境变量读：GITEE_TOKEN、GITHUB_TOKEN（或 GH_TOKEN）。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import make_release as mr  # noqa: E402

KEEP_DEFAULT = 3
KEEP_DATA_DEFAULT = 3
KEEP_SNAPSHOT_DEFAULT = 3
PROTECTED_TAGS = {mr.DATA_MANIFEST_TAG, mr.SNAPSHOT_MANIFEST_TAG}
# 全量母本 / 长期备份（例如 GitHub 空间里的全量库）不参与「只留最新 3 份」的清理
FULL_KEEP_MARKERS = ("full", "backup", "全量")


def _keep_forever(tag: str, name: str = "") -> bool:
    """固定清单、全量母本与备份附件永不清理。"""
    if tag in PROTECTED_TAGS:
        return True
    hay = f"{tag} {name}".lower()
    return any(marker in hay for marker in FULL_KEEP_MARKERS)


# ------------------------------------------------------------------ #
# 纯逻辑：按保留策略算出待删附件（便于单测）
# ------------------------------------------------------------------ #
def plan_prune(
    host: str,
    releases: list[dict],
    keep: int = KEEP_DEFAULT,
    keep_data: int = KEEP_DATA_DEFAULT,
    keep_snapshot: int = KEEP_SNAPSHOT_DEFAULT,
) -> list[dict]:
    """返回待删除附件列表：[{host, tag, release_id, asset_id, name, size}]。

    releases 需已归一化为 [{id, tag_name, created_at, assets:[{id,name,size}]}]。
    """
    ordered = sorted(
        releases,
        key=lambda r: (str(r.get("created_at") or ""), str(r.get("tag_name") or "")),
        reverse=True,
    )
    out: list[dict] = []
    app_kept = 0
    data_kept = 0
    snapshot_kept = 0
    for rel in ordered:
        tag = str(rel.get("tag_name") or "")
        assets = rel.get("assets") or []
        if not assets or _keep_forever(tag):
            continue
        if tag.startswith("v"):
            if app_kept < keep:
                app_kept += 1
                continue
        elif tag.startswith("data-"):
            if data_kept < keep_data:
                data_kept += 1
                continue
        elif tag.startswith("snapshot-"):
            if snapshot_kept < keep_snapshot:
                snapshot_kept += 1
                continue
        else:
            continue
        for asset in assets:
            name = str(asset.get("name") or "")
            if not asset.get("id") or _keep_forever(tag, name):
                continue
            out.append(
                {
                    "host": host,
                    "tag": tag,
                    "release_id": rel.get("id"),
                    "asset_id": asset.get("id"),
                    "name": asset.get("name", ""),
                    "size": int(asset.get("size") or 0),
                }
            )
    return out


# ------------------------------------------------------------------ #
# 平台接口
# ------------------------------------------------------------------ #
def _fetch_json(host: str, path: str, token: str, params: dict | None = None):
    import httpx

    params = dict(params or {})
    if host == "github":
        url = f"{mr.GH_API}/repos/{mr.GH_REPO}{path}"
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "ThePassenger-prune",
        }
    else:
        url = f"{mr.GITEE_API}/repos/{mr.GITEE_REPO}{path}"
        params["access_token"] = token
        headers = {"User-Agent": "ThePassenger-prune"}
    with httpx.Client(timeout=30.0, follow_redirects=True, headers=headers) as cli:
        resp = cli.get(url, params=params)
    if resp.status_code != 200:
        raise RuntimeError(f"读取 {host} 列表失败：HTTP {resp.status_code} {resp.text[:200]}")
    data = resp.json()
    return data if isinstance(data, list) else []


def list_releases(host: str, token: str) -> list[dict]:
    """列出全部 Release 并归一化附件（Gitee 的附件需另查 attach_files 才带 id/size）。"""
    raw: list[dict] = []
    for page in range(1, 11):
        chunk = _fetch_json(host, "/releases", token, params={"per_page": 100, "page": page})
        raw.extend(chunk)
        if len(chunk) < 100:
            break

    out: list[dict] = []
    for rel in raw:
        assets: list[dict] = []
        if host == "github":
            for a in rel.get("assets") or []:
                if a.get("id"):
                    assets.append(
                        {"id": a.get("id"), "name": a.get("name", ""), "size": a.get("size", 0)}
                    )
        else:
            files = _fetch_json(host, f"/releases/{rel.get('id')}/attach_files", token)
            for f in files:
                if f.get("id"):
                    assets.append(
                        {"id": f.get("id"), "name": f.get("name", ""), "size": f.get("size", 0)}
                    )
        out.append(
            {
                "id": rel.get("id"),
                "tag_name": rel.get("tag_name") or rel.get("tag") or "",
                "created_at": rel.get("created_at") or "",
                "assets": assets,
            }
        )
    return out


def delete_asset(host: str, item: dict, token: str) -> tuple[bool, str]:
    import httpx

    if host == "github":
        url = f"{mr.GH_API}/repos/{mr.GH_REPO}/releases/assets/{item['asset_id']}"
        headers = {"Authorization": f"Bearer {token}", "User-Agent": "ThePassenger-prune"}
        with httpx.Client(timeout=30.0, follow_redirects=True, headers=headers) as cli:
            resp = cli.delete(url)
    else:
        url = (
            f"{mr.GITEE_API}/repos/{mr.GITEE_REPO}/releases/{item['release_id']}"
            f"/attach_files/{item['asset_id']}"
        )
        with httpx.Client(timeout=30.0, follow_redirects=True) as cli:
            resp = cli.delete(url, params={"access_token": token})
    ok = resp.status_code in (200, 204, 404)
    return ok, "" if ok else f"HTTP {resp.status_code} {resp.text[:160]}"


def prune_hosts(
    hosts: tuple[str, ...] | list[str],
    keep: int = KEEP_DEFAULT,
    keep_data: int = KEEP_DATA_DEFAULT,
    keep_snapshot: int = KEEP_SNAPSHOT_DEFAULT,
    apply: bool = False,
    tokens: dict[str, str] | None = None,
) -> list[dict]:
    """按保留策略清理给定平台的附件；apply=False 只返回计划不删除。"""
    plans: list[dict] = []
    for host in hosts:
        token = (tokens or {}).get(host) or mr.token_from_env(host)
        if not token:
            raise RuntimeError(f"缺少 {host} 令牌（{mr.token_help(host)}）")
        releases = list_releases(host, token)
        plans.extend(
            plan_prune(host, releases, keep=keep, keep_data=keep_data, keep_snapshot=keep_snapshot)
        )
    if not apply:
        return plans
    for item in plans:
        host = item["host"]
        token = (tokens or {}).get(host) or mr.token_from_env(host)
        ok, err = delete_asset(host, item, token)
        item["deleted"] = ok
        if not ok:
            item["error"] = err
    return plans


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="清理历史 Release 附件（默认双平台；保留最新 N 套）")
    ap.add_argument(
        "--host",
        choices=mr.HOST_CHOICES,
        default=mr.DEFAULT_HOST_ARG,
        help="清理目标：both（默认）/ gitee / github",
    )
    ap.add_argument(
        "--keep", type=int, default=KEEP_DEFAULT, help="应用版本 Release 保留几套安装包（默认 3）"
    )
    ap.add_argument(
        "--keep-data",
        type=int,
        default=KEEP_DATA_DEFAULT,
        help="离线数据 Release 保留最近几份数据包（默认 3）",
    )
    ap.add_argument(
        "--keep-snapshot",
        type=int,
        default=KEEP_SNAPSHOT_DEFAULT,
        help="桌面快照 Release 保留最近几份 snapshot.db.gz（默认 3）",
    )
    ap.add_argument("--apply", action="store_true", help="真的删除（默认只预览）")
    ap.add_argument("--token", default="", help="Gitee 令牌（可选；默认读 GITEE_TOKEN）")
    args = ap.parse_args(argv)

    hosts = mr.resolve_hosts(args.host)
    tokens: dict[str, str] = {}
    for h in hosts:
        tok = (args.token if h == "gitee" and args.token else "") or mr.token_from_env(h)
        if not tok:
            raise SystemExit(mr.token_help(h))
        tokens[h] = tok

    try:
        plan = prune_hosts(
            hosts,
            keep=args.keep,
            keep_data=args.keep_data,
            keep_snapshot=args.keep_snapshot,
            apply=False,
            tokens=tokens,
        )
    except RuntimeError as exc:
        raise SystemExit(str(exc))

    if not plan:
        print("没有需要清理的附件")
        return 0

    by_host: dict[str, list[dict]] = {}
    for item in plan:
        by_host.setdefault(item["host"], []).append(item)
    total = sum(item["size"] for item in plan)
    print(f"待删除 {len(plan)} 个附件，预计释放 {total / 1048576:.1f} MB：")
    for host, items in by_host.items():
        print(
            f"[{mr.host_label(host)}] {len(items)} 个，"
            f"{sum(i['size'] for i in items) / 1048576:.1f} MB"
        )
        for it in items:
            print(f"  {it['tag']:<16}{it['size'] / 1048576:>7.1f} MB  {it['name']}")

    if not args.apply:
        print("\n预览模式，没有删除。确认无误后加 --apply")
        return 0

    results = prune_hosts(
        hosts,
        keep=args.keep,
        keep_data=args.keep_data,
        keep_snapshot=args.keep_snapshot,
        apply=True,
        tokens=tokens,
    )
    failed = [r for r in results if not r.get("deleted")]
    for r in results:
        mark = "✔" if r.get("deleted") else "✘"
        suffix = "" if r.get("deleted") else f"  {r.get('error', '')}"
        print(f"  {mark} [{r['host']}] {r['tag']}  {r['name']}{suffix}")
    print(f"\n完成：删除 {len(results) - len(failed)} 个，失败 {len(failed)} 个")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
