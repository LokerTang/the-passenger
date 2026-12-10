"""打发布包：构建前端与 exe → 压 zip → 生成 version.json（含 SHA256）→（可选）发 Release。

用法：
  python tools/make_release.py 0.2.6              # 只构建，产物留在本地
  python tools/make_release.py 0.2.6 --upload     # 构建 + 提交打 tag + 建 Release 上传附件（不推 main）
  python tools/make_release.py 0.2.6 --publish    # 一条命令发完：提交、打 tag、上传、验证、推 main

  python tools/make_release.py 0.2.6 --upload --skip-build   # 重试用：复用已有的 zip

上传需要 Gitee 令牌，从环境变量读：
  export GITEE_TOKEN=xxxx        # 权限勾 projects 即可
  https://gitee.com/profile/personal_access_tokens/new

产物：
  release/ThePassenger-v0.2.x-win64.zip
  version.json（提交进仓库，客户端靠它判断有没有新版本）

为什么 --publish 的顺序是「先传附件、最后推 main」：
  version.json 一旦推到 main，老客户端立刻就能读到新版本号。
  如果这时 Release 附件还没传好，用户点「更新」就是 404。tag 不会触发更新提示，
  只有 main 上的 version.json 会 —— 所以先把 tag 和附件都就位、下载地址验通了，才推 main。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
REPO = "loker2077/the-passenger"
API = "https://gitee.com/api/v5"


# ------------------------------------------------------------------ #
# 构建
# ------------------------------------------------------------------ #
def run(cmd: list[str], cwd: Path, env: dict | None = None) -> None:
    # Windows 上 npx 是 npx.cmd，直接调会报「找不到指定的文件」
    exe = cmd[0]
    if sys.platform == "win32" and not exe.lower().endswith((".exe", ".cmd", ".bat")):
        exe = shutil.which(f"{exe}.cmd") or shutil.which(exe) or exe
    cmd = [exe, *cmd[1:]]
    print("$", " ".join(cmd[-3:]))
    subprocess.run(cmd, cwd=str(cwd), check=True, env=({**os.environ, **env} if env else None))


def sha256_of(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest(), path.stat().st_size


def build(version: str) -> Path:
    # 1) 版本号写进代码，窗口标题和 /api/update/check 都用它
    init = ROOT / "backend" / "app" / "__init__.py"
    text = init.read_text(encoding="utf-8")
    lines = [ln for ln in text.splitlines() if not ln.startswith("__version__")]
    lines.append(f'__version__ = "{version}"')
    init.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # 2) 构建
    # 版本必须「构建时就注入」：清单 version.json 是构建完才写的，
    # 若前端只读文件，包内会残留上一版版本号（0.2.7 就踩过）。
    run(["npx", "vite", "build"], ROOT / "frontend", env={"APP_VERSION": version})
    # 每个版本单独一个子目录：直接 rmtree 整个 release_out 在 Windows 上常被
    # 杀软/索引器锁住而报「访问被拒绝」，按版本隔离就只需删自己那一份。
    out = ROOT / "release_out" / f"v{version}"
    if out.exists():
        shutil.rmtree(out)
    run(
        [str(PY), "-m", "PyInstaller", "desktop/the-passenger.spec", "--noconfirm",
         "--distpath", str(out), "--workpath", str(ROOT / "build_release")],
        ROOT,
    )

    # 3) 打包
    zip_path = ROOT / "release" / f"ThePassenger-v{version}-win64.zip"
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    if zip_path.exists():
        zip_path.unlink()
    shutil.make_archive(str(zip_path.with_suffix("")), "zip", str(out), "ThePassenger")
    return zip_path


def write_manifest(version: str, zip_path: Path, digest: str, size: int) -> dict:
    meta = {
        "version": version,
        "released_at": time.strftime("%Y-%m-%d"),
        "notes": [],
        "page": f"https://gitee.com/{REPO}/releases/tag/v{version}",
        "package": {
            "name": zip_path.name,
            "url": f"https://gitee.com/{REPO}/releases/download/v{version}/{zip_path.name}",
            "size": size,
            "sha256": digest,
        },
    }
    (ROOT / "version.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return meta


# ------------------------------------------------------------------ #
# Gitee API
# ------------------------------------------------------------------ #
def _client():
    import httpx

    # 上传 47MB 会给足写超时；读超时同样放宽，避免卡在大包上
    return httpx.Client(
        timeout=httpx.Timeout(30.0, read=600.0, write=600.0),
        follow_redirects=True,
        headers={"User-Agent": "ThePassenger-release"},
    )


def _api(method: str, path: str, token: str, **kw):
    url = f"{API}/repos/{REPO}{path}"
    params = dict(kw.pop("params", {}))
    params["access_token"] = token
    with _client() as cli:
        return cli.request(method, url, params=params, **kw)


def find_release(tag: str, token: str) -> dict | None:
    """Gitee 查不到时返回 HTTP 200 + body 为 null，不能只看状态码。"""
    resp = _api("GET", f"/releases/tags/{tag}", token)
    if resp.status_code != 200:
        print(f"  查询 Release 失败：HTTP {resp.status_code} {resp.text[:200]}")
        return None
    try:
        data = resp.json()
    except Exception:  # noqa: BLE001
        return None
    return data or None


def delete_asset(release_id: int, asset_id: int, token: str) -> None:
    resp = _api("DELETE", f"/releases/{release_id}/attach_files/{asset_id}", token)
    if resp.status_code not in (200, 204, 404):
        print(f"  删除旧附件失败：HTTP {resp.status_code} {resp.text[:160]}")


def remote_size(url: str) -> int | None:
    with _client() as cli:
        try:
            resp = cli.head(url, timeout=30.0)
            length = resp.headers.get("content-length", "")
            return int(length) if resp.status_code == 200 and length.isdigit() else None
        except Exception:  # noqa: BLE001
            return None


def ensure_release(version: str, body: str, token: str) -> dict:
    tag = f"v{version}"
    existing = find_release(tag, token)
    if existing:
        print(f"  Release {tag} 已存在（id {existing.get('id')}），复用并替换附件")
        return existing

    payload = {
        "tag_name": tag,
        "name": f"v{version}",
        "body": body,
        "prerelease": False,
        "target_commitish": "main",
    }
    resp = _api(
        "POST",
        "/releases",
        token,
        content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    if resp.status_code not in (200, 201):
        raise SystemExit(f"创建 Release 失败：HTTP {resp.status_code} {resp.text[:300]}")
    data = resp.json()
    print(f"  已创建 Release {tag}（id {data.get('id')}）")
    return data


def upload_asset(release: dict, file_path: Path, token: str, content_type: str = "application/zip") -> None:
    release_id = release["id"]
    local_size = file_path.stat().st_size

    # Gitee 的 assets 只给 name + url，没有 id，删不掉同名旧附件；
    # 所以按「大小一致就当已传好」处理，重试不会产生重复文件。
    for asset in release.get("assets") or []:
        if asset.get("name") != file_path.name:
            continue
        got = remote_size(asset.get("browser_download_url") or "")
        if got == local_size:
            print(f"  附件已存在且大小一致（{got} 字节），跳过上传")
            return
        if asset.get("id"):
            delete_asset(release_id, asset["id"], token)
            print("  已删除同名旧附件")
            break
        print(f"  同名附件存在但大小不同（远端 {got}，本地 {local_size}），Gitee 未返回附件 id，"
              f"继续上传会在网页上留下一个重复文件，传完去 Release 页手动删掉旧的即可")

    with open(file_path, "rb") as fh:
        resp = _api(
            "POST",
            f"/releases/{release_id}/attach_files",
            token,
            files={"file": (file_path.name, fh, content_type)},
        )
    if resp.status_code not in (200, 201):
        raise SystemExit(f"上传附件失败：HTTP {resp.status_code} {resp.text[:300]}")
    data = resp.json()
    got = data.get("size")
    print(f"  已上传 {data.get('name')}  {got} 字节")
    if got is not None and got != local_size:
        raise SystemExit(f"服务端记录大小 {got} 与本地 {local_size} 不一致，先别推 main")


def verify_download(url: str) -> bool:
    """HEAD 拿到 200 就够；有的 CDN 不吃 HEAD，退化成取前 1KB。"""
    with _client() as cli:
        try:
            resp = cli.head(url, timeout=60.0)
            if resp.status_code == 200:
                return True
        except Exception:  # noqa: BLE001
            pass
        try:
            with cli.stream("GET", url, timeout=60.0) as resp:
                if resp.status_code != 200:
                    return False
                for _ in resp.iter_bytes(1024):
                    break
                return True
        except Exception as exc:  # noqa: BLE001
            print(f"  下载验证异常：{exc}")
            return False


# ------------------------------------------------------------------ #
# git
# ------------------------------------------------------------------ #
def git(*args: str, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    return subprocess.run(
        ["git", *args],
        cwd=str(ROOT),
        check=check,
        env=env,
        capture_output=capture,
        text=capture,
    )


def tag_exists(version: str) -> bool:
    local = (git("tag", "--list", f"v{version}", check=False, capture=True).stdout or "").strip()
    if local:
        return True
    remote = (
        git("ls-remote", "--tags", "origin", f"refs/tags/v{version}", check=False, capture=True).stdout or ""
    ).strip()
    return bool(remote)


def commit_and_push_tag(version: str) -> None:
    git("add", "version.json", "backend/app/__init__.py")
    # 幂等：--skip-build 重跑时可能没有任何变更，git commit 会以 1 退出。
    # diff --cached --quiet：返回 0 表示无差异，1 表示有差异。
    has_staged = git("diff", "--cached", "--quiet", check=False, capture=True).returncode != 0
    if has_staged:
        git("commit", "-m", f"release: v{version}")
    else:
        print("  version.json / __init__.py 无变更，跳过提交")
    # 幂等：tag 可能在之前一次失败的发布里建过了
    if not tag_exists(version):
        git("tag", "-a", f"v{version}", "-m", f"v{version}")
        git("push", "origin", f"v{version}")
        print(f"  已提交并推送 tag v{version}（main 未推，客户端还看不到）")
    else:
        print(f"  tag v{version} 已存在，跳过打 tag")


# ------------------------------------------------------------------ #
def default_body(version: str, zip_path: Path, digest: str, size: int, apk: Path | None = None) -> str:
    apk_line = (
        f"- Android：`{apk.name}`（{apk.stat().st_size / 1048576:.1f} MB）\n" if apk else ""
    )
    return (
        f"### v{version}\n\n"
        f"- Windows 完整包：`{zip_path.name}`（{size / 1048576:.1f} MB）\n"
        f"{apk_line}"
        f"- sha256：`{digest}`\n\n"
        f"下载解压后运行 `ThePassenger.exe`。数据目录在 `%LOCALAPPDATA%\\ThePassenger`，"
        f"覆盖安装不丢历史数据。\n\n"
        f"老版本启动时会自动提示更新，确认后自动下载并替换。\n"
    )


def main() -> None:
    ap = argparse.ArgumentParser(description="打发布包并（可选）发到 Gitee Release")
    ap.add_argument("version", help="版本号，例如 0.2.6")
    ap.add_argument("--upload", action="store_true", help="构建后建 Release 并上传附件（不推 main）")
    ap.add_argument("--publish", action="store_true", help="一条命令发完：上传 + 提交 + 打 tag + 推 main")
    ap.add_argument("--skip-build", action="store_true", help="复用已有 zip 与 version.json，不重新构建")
    ap.add_argument("--notes", type=Path, help="用该文件的 Markdown 内容作为 Release 说明")
    ap.add_argument("--apk", type=Path, help="可选：同时上传 Android APK 作为第二个附件")
    args = ap.parse_args()

    version = args.version.lstrip("v")
    zip_path = ROOT / "release" / f"ThePassenger-v{version}-win64.zip"

    if args.apk is not None:
        args.apk = args.apk if args.apk.is_absolute() else (ROOT / args.apk)
        if not args.apk.exists():
            raise SystemExit(f"APK 不存在：{args.apk}")

    if (args.upload or args.publish) and not args.skip_build and tag_exists(version):
        raise SystemExit(f"tag v{version} 已存在，换个版本号再发（不覆盖已发布版本）")

    # 1) 构建
    if args.skip_build:
        if not zip_path.exists():
            raise SystemExit(f"--skip-build 需要已存在的 {zip_path}")
        print(f"跳过构建，复用 {zip_path.name}")
        digest, size = sha256_of(zip_path)
        write_manifest(version, zip_path, digest, size)
    else:
        zip_path = build(version)
        digest, size = sha256_of(zip_path)
        write_manifest(version, zip_path, digest, size)

    print()
    print(f"✔ {zip_path}  {size / 1024 / 1024:.1f} MB")
    print(f"✔ sha256 {digest}")
    if args.apk is not None:
        apk_digest, apk_size = sha256_of(args.apk)
        print(f"✔ {args.apk}  {apk_size / 1024 / 1024:.1f} MB")
        print(f"✔ apk sha256 {apk_digest}")
    print("✔ version.json 已更新")

    url = f"https://gitee.com/{REPO}/releases/download/v{version}/{zip_path.name}"

    if not (args.upload or args.publish):
        print()
        print("下一步（想一条命令做完就加 --publish）：")
        print("  1. 建 Release 并上传 zip")
        print("  2. 确认下载地址可访问：" + url)
        print("  3. 最后再 git commit && git push（顺序反了会让用户点更新撞 404）")
        return

    token = os.environ.get("GITEE_TOKEN", "").strip()
    if not token:
        raise SystemExit(
            "没有 GITEE_TOKEN。先在 https://gitee.com/profile/personal_access_tokens/new "
            "建一个勾 projects 的令牌，然后 export GITEE_TOKEN=xxx 再跑"
        )

    body = (
        args.notes.read_text(encoding="utf-8")
        if args.notes
        else default_body(version, zip_path, digest, size, args.apk)
    )

    # 2) 先把提交和 tag 推上去（tag 不触发更新提示，main 才是开关）
    # 注意：--skip-build 也必须执行！它会 git add version.json 并提交。
    # 之前写成 `if not args.skip_build`，导致 --skip-build + --publish 时
    # 新 version.json（新 sha256）从未提交，最后推上去的是旧清单，
    # 客户端下载新包后 sha256 校验失败——发布出过这个问题。
    commit_and_push_tag(version)

    # 3) 建 Release + 传附件 + 验下载
    print()
    print("→ 发布 Gitee Release")
    release = ensure_release(version, body, token)
    upload_asset(release, zip_path, token)
    if args.apk:
        upload_asset(release, args.apk, token, "application/vnd.android.package-archive")
        apk_url = f"https://gitee.com/{REPO}/releases/download/v{version}/{args.apk.name}"
        if not verify_download(apk_url):
            raise SystemExit(f"APK 下载地址验不通，先别推 main：{apk_url}")
        print(f"  ✔ APK 下载地址已可访问  {apk_url}")

    if not verify_download(url):
        raise SystemExit(f"下载地址验不通，先别推 main：{url}")
    print(f"  ✔ 下载地址已可访问  {url}")

    # 4) 最后才推 main，让 version.json 生效
    if args.publish:
        git("push", "origin", "main")
        print("  ✔ 已推送 main，version.json 生效，老客户端会看到新版本")
    else:
        print()
        print("提交与 tag 已推送，附件已就位。确认无误后只剩最后一脚：")
        print("  git push origin main      # 推完 version.json 才生效，老客户端才会看到新版本")


if __name__ == "__main__":
    main()
