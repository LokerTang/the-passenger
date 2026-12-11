"""清理 Gitee Release 的历史安装包，腾出附件配额。

仓库附件配额只有 1 GB，而每个 Windows 包 36～98 MB —— 十几版就把配额吃满，
新版本会在上传时被拦（报「文件大小已超出仓库附件配额：1 GB」）。0.4.0 就是
这么被卡住的。

清的是二进制附件（win64.zip / android.apk），**Release 说明、tag、源代码归档都留着**：
老版本页面还在、笔记还在，只是下载按钮没了 —— 想要旧版的人本来就该用最新版。

用法：
  python tools/prune_releases.py                    # 只看会删什么（默认不动手）
  python tools/prune_releases.py --keep 3 --apply    # 真删，只留最近 3 套安装包
  python tools/prune_releases.py --keep 3 --apply --token xxx

刻意不动的：`mobile-data.json`（离线数据包，老客户端靠它更新数据）。
"""

from __future__ import annotations

import argparse
import json
import os
import urllib.error
import urllib.request

REPO = "loker2077/the-passenger"
API = "https://gitee.com/api/v5"


def call(method: str, path: str, token: str):
    req = urllib.request.Request(f"{API}/repos/{REPO}{path}", method=method)
    req.add_header("User-Agent", "ThePassenger-prune")
    sep = "&" if "?" in path else "?"
    req.full_url = f"{req.full_url}{sep}access_token={token}"
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read().decode("utf-8")
            return r.status, (json.loads(body) if body.strip() else None)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:300]


def is_package(name: str) -> bool:
    return name.endswith("-win64.zip") or name.endswith("-android.apk")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", type=int, default=3, help="保留最近几套安装包（默认 3）")
    ap.add_argument("--apply", action="store_true", help="真的删除（默认只预览）")
    ap.add_argument("--token", default=os.environ.get("GITEE_TOKEN", "").strip())
    args = ap.parse_args()

    if not args.token:
        raise SystemExit("需要 GITEE_TOKEN（勾 projects 权限）")

    status, rels = call("GET", "/releases?per_page=100", args.token)
    if status != 200 or not isinstance(rels, list):
        raise SystemExit(f"读取 Release 失败：HTTP {status} {rels}")

    # 按创建时间排，新的在前；只有带安装包的版本参与「保留 N 套」的计数
    rels = sorted(rels, key=lambda r: r.get("created_at") or "", reverse=True)

    plan: list[tuple[str, int, int, str, int]] = []  # tag, release_id, file_id, name, size
    kept: list[str] = []
    for r in rels:
        st, files = call("GET", f"/releases/{r['id']}/attach_files", args.token)
        if st != 200 or not isinstance(files, list):
            raise SystemExit(f"读取 {r['tag_name']} 附件失败：HTTP {st} {files}")
        pkgs = [f for f in files if is_package(f.get("name", ""))]
        if not pkgs:
            continue
        if len(kept) < args.keep:
            kept.append(r["tag_name"])
            continue
        for f in pkgs:
            plan.append((r["tag_name"], r["id"], f["id"], f["name"], f.get("size", 0)))

    print(f"保留（最近 {args.keep} 套）：{', '.join(kept) or '无'}")
    if not plan:
        print("没有需要清理的安装包")
        return 0
    freed = sum(p[4] for p in plan)
    print(f"待删除 {len(plan)} 个安装包，释放 {freed / 1048576:.1f} MB：")
    for tag, _, _, name, size in plan:
        print(f"  {tag:<14}{size / 1048576:>7.1f} MB  {name}")

    if not args.apply:
        print("\n预览模式，没有删除。确认无误后加 --apply")
        return 0

    print()
    failed = 0
    for tag, rid, fid, name, _ in plan:
        st, body = call("DELETE", f"/releases/{rid}/attach_files/{fid}", args.token)
        ok = st in (200, 204)
        print(f"  {'✔' if ok else '✘'} {tag:<14}{name}" + ("" if ok else f"  HTTP {st} {body}"))
        failed += 0 if ok else 1

    print(f"\n完成：删除 {len(plan) - failed} 个，失败 {failed} 个")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
