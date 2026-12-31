"""打发布包：构建前端与 exe → 压 zip → 生成 version.json（含 SHA256）→（可选）发 Release。

默认**双源发布**：Gitee 为主（国内直连），GitHub 为镜像/备份。
  · version.json 的 page / package.url 写 Gitee（老客户端无需升级也会走 Gitee）；
    page_mirrors / package.mirrors 放 GitHub（新客户端失败时回退）。
  · 两个平台都上传附件并核验通过后，才推 main 让新版本生效。

用法：
  python tools/make_release.py 0.4.4              # 只构建，产物留在本地
  python tools/make_release.py 0.4.4 --upload     # 构建 + 提交打 tag + 双平台建 Release 传附件（不推 main）
  python tools/make_release.py 0.4.4 --publish    # 一条命令发完：提交、打 tag、上传、验证、推 main
  python tools/make_release.py 0.4.4 --upload --skip-build   # 重试用：复用已有的 zip
  python tools/make_release.py 0.4.4 --host gitee --publish   # 只发 Gitee（应急单发）
  python tools/make_release.py 0.4.4 --host github --publish  # 只发 GitHub

上传需要两个令牌，从环境变量读：
  export GITHUB_TOKEN=github_pat_xxxx    # fine-grained 需给本仓库 Contents: Read and write
  或 export GITHUB_TOKEN=ghp_xxxx        # classic 需 repo 权限
  export GITEE_TOKEN=xxxx                # Gitee 令牌（勾 projects）
GitHub Release 正文不放网页版 PWA 地址链接，改用二维码（自动上传 docs/qr-link.png，
正文里贴 release 附件地址 .../releases/download/v<版本>/qr-link.png）。

产物：
  release/ThePassenger-v0.4.x-win64.zip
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
from static_sync import discard_dir  # noqa: E402
PY = ROOT / ".venv" / "Scripts" / "python.exe"

GITEE_REPO = "loker2077/the-passenger"
GITEE_API = "https://gitee.com/api/v5"
GH_REPO = "LokerTang/the-passenger"
GH_API = "https://api.github.com"
GH_UPLOADS = "https://uploads.github.com"
# 主源 Gitee（国内可达），镜像 GitHub。单发时用 --host gitee/github。
PRIMARY_HOST = "gitee"
MIRROR_HOST = "github"
DEFAULT_HOSTS = (PRIMARY_HOST, MIRROR_HOST)
DEFAULT_HOST = PRIMARY_HOST
DEFAULT_HOST_ARG = "both"
HOST_CHOICES = ("both", "gitee", "github")
# 固定 tag 的「最新离线数据清单」Release（Gitee 附件带 ACAO:*，网页 PWA 靠它读清单）
DATA_MANIFEST_TAG = "data-manifest"
# 固定 tag 的「桌面首次运行快照清单」Release（桌面客户端靠它发现最新 snapshot.db.gz）
SNAPSHOT_MANIFEST_TAG = "snapshot-manifest"
# Gitee 单附件上限按 100 MB 十进制保守拦截（实测 100 MiB 左右；宁早拦截）
GITEE_ASSET_LIMIT = 100_000_000
GITEE_ASSET_WARN = 95_000_000
# GitHub Release 正文不放网页版 PWA 地址链接，改为贴二维码；上传时自动作为附件带上
PWA_QR = ROOT / "docs" / "qr-link.png"


def resolve_hosts(value: str = DEFAULT_HOST_ARG) -> tuple[str, ...]:
    """把 CLI 的 --host 解析成有序发布目标：both → (gitee, github)。"""
    if value == "both":
        return DEFAULT_HOSTS
    if value in ("gitee", "github"):
        return (value,)
    raise SystemExit(f"未知发布目标：{value!r}（可选：{', '.join(HOST_CHOICES)}）")


def host_label(host: str) -> str:
    return "GitHub" if host == "github" else "Gitee"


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
    # 先清掉旧 dist 再构建：vite 自己清目录走 Node 的 rmSync，dist 里文件数超过
    # 50（含静态数据城市文件）会被沙箱的批量删除保护拦下。删不掉就改名挪开。
    discard_dir(ROOT / "frontend" / "dist", ROOT)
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


# ------------------------------------------------------------------ #
# 下载地址（按发布目标）
# ------------------------------------------------------------------ #
def release_tag_url(tag: str, host: str = DEFAULT_HOST) -> str:
    if host == "github":
        return f"https://github.com/{GH_REPO}/releases/tag/{tag}"
    return f"https://gitee.com/{GITEE_REPO}/releases/tag/{tag}"


def release_asset_url(tag: str, name: str, host: str = DEFAULT_HOST) -> str:
    if host == "github":
        return f"https://github.com/{GH_REPO}/releases/download/{tag}/{name}"
    return f"https://gitee.com/{GITEE_REPO}/releases/download/{tag}/{name}"


def target_remote(host: str = DEFAULT_HOST) -> str:
    """git push 用的 remote 名：GitHub 默认 `github`，旧 Gitee 通道仍是 `origin`。"""
    return "github" if host == "github" else "origin"


def token_from_env(host: str = DEFAULT_HOST) -> str:
    if host == "github":
        return (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    return os.environ.get("GITEE_TOKEN", "").strip()


def token_help(host: str = DEFAULT_HOST) -> str:
    if host == "github":
        return (
            "没有 GITHUB_TOKEN（或 GH_TOKEN）。请用本仓库有写权限的 GitHub 令牌：\n"
            "  export GITHUB_TOKEN=github_pat_xxx   # fine-grained: Contents 读写\n"
            "  或 export GITHUB_TOKEN=ghp_xxx       # classic: repo"
        )
    return (
        "没有 GITEE_TOKEN。先在 https://gitee.com/profile/personal_access_tokens/new "
        "建一个勾 projects 的令牌，然后 export GITEE_TOKEN=xxx 再跑"
    )


def android_version_code(version: str) -> int:
    """与 gradle versionCode 同口径：major*10000 + minor*100 + patch*10。"""
    major, minor, patch = (int(x) for x in version.split("."))
    return major * 10000 + minor * 100 + patch * 10


def write_manifest(
    version: str,
    zip_path: Path,
    digest: str,
    size: int,
    host: str = PRIMARY_HOST,
    hosts: tuple[str, ...] | list[str] | None = None,
    apk_path: Path | None = None,
) -> dict:
    """写 version.json：主 URL 用 hosts[0]（默认 Gitee，老客户端直接可用），
    其余主机写进 mirrors（新客户端失败时回退）。向后兼容旧版单字段格式。

    传了 apk_path 时附带 `android` 块（版本号 / versionCode / 大小 / sha256 /
    主备下载地址），Android 客户端据此在应用内检查并下载新 APK。
    """
    targets = list(hosts) if hosts else [host]
    primary = targets[0]
    mirrors = [h for h in targets[1:] if h != primary]
    tag = f"v{version}"
    meta = {
        "version": version,
        "released_at": time.strftime("%Y-%m-%d"),
        "notes": [],
        "page": release_tag_url(tag, primary),
        "package": {
            "name": zip_path.name,
            "url": release_asset_url(tag, zip_path.name, primary),
            "size": size,
            "sha256": digest,
        },
    }
    if mirrors:
        meta["page_mirrors"] = [release_tag_url(tag, h) for h in mirrors]
        meta["package"]["mirrors"] = [release_asset_url(tag, zip_path.name, h) for h in mirrors]
    if apk_path is not None:
        apk_digest, apk_size = sha256_of(apk_path)
        android = {
            "version": version,
            "version_code": android_version_code(version),
            "name": apk_path.name,
            "url": release_asset_url(tag, apk_path.name, primary),
            "size": apk_size,
            "sha256": apk_digest,
        }
        if mirrors:
            android["mirrors"] = [release_asset_url(tag, apk_path.name, h) for h in mirrors]
        meta["android"] = android
    (ROOT / "version.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return meta


# ------------------------------------------------------------------ #
# HTTP 客户端与 API（GitHub 默认 / Gitee 旧通道）
# ------------------------------------------------------------------ #
def _client():
    import httpx

    # 上传 95MB zip 会给足写超时；读超时同样放宽，避免卡在大包上
    return httpx.Client(
        timeout=httpx.Timeout(30.0, connect=30.0, read=600.0, write=900.0),
        follow_redirects=True,
        headers={"User-Agent": "ThePassenger-release"},
    )


def _gh_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "ThePassenger-release",
    }


def _gh_request(method: str, url: str, token: str, **kw):
    headers = {**_gh_headers(token), **(kw.pop("headers", {}) or {})}
    with _client() as cli:
        return cli.request(method, url, headers=headers, **kw)


def _gh_api(method: str, path: str, token: str, **kw):
    return _gh_request(method, f"{GH_API}{path}", token, **kw)


# ---- Gitee 旧接口 -------------------------------------------------- #
def _api(method: str, path: str, token: str, **kw):
    params = dict(kw.pop("params", {}))
    params["access_token"] = token
    with _client() as cli:
        return cli.request(method, f"{GITEE_API}/repos/{GITEE_REPO}{path}", params=params, **kw)


def _gitee_find_release(tag: str, token: str) -> dict | None:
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


def _gitee_attach_files(release_id: int | str, token: str) -> list[dict]:
    """列出 Release 附件（带 id）。仅 `/releases/tags/{tag}` 的 assets 有时缺 id。"""
    resp = _api("GET", f"/releases/{release_id}/attach_files", token)
    if resp.status_code != 200:
        return []
    try:
        data = resp.json()
    except Exception:  # noqa: BLE001
        return []
    return data if isinstance(data, list) else []


def gitee_attach_files(release_id: int | str, token: str) -> list[dict]:
    """公开包装：列出 Gitee Release 附件（含附件 id，用于拼跨域 API 下载地址）。"""
    return _gitee_attach_files(release_id, token)


def gitee_api_asset_download_url(release_id: int | str, asset_id: int | str) -> str:
    """Gitee API v5 附件下载地址：302 与最终响应都带 ACAO:*，网页 PWA 可跨域下载。

    普通 Release 下载地址（gitee.com/.../releases/download/...）经过 gitee.com 的 302
    跳转链没有 CORS 头，浏览器 fetch 会被拦；API 下载接口没有这个问题。
    """
    return (
        f"{GITEE_API}/repos/{GITEE_REPO}/releases/{release_id}"
        f"/attach_files/{asset_id}/download"
    )


def _gitee_delete_asset(release_id: int, asset_id: int, token: str) -> None:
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


def _gitee_ensure_release(tag: str, name: str, body: str, token: str) -> dict:
    existing = _gitee_find_release(tag, token)
    if existing:
        print(f"  Release {tag} 已存在（id {existing.get('id')}），复用并替换附件")
        return existing

    payload = {
        "tag_name": tag,
        "name": name,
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


def _gitee_upload_asset(
    release: dict,
    file_path: Path,
    token: str,
    content_type: str,
    force_replace: bool = False,
) -> dict:
    release_id = release["id"]
    local_size = file_path.stat().st_size
    if local_size > GITEE_ASSET_LIMIT:
        raise SystemExit(
            f"{file_path.name} 大小 {local_size / 1048576:.1f} MB 超过 Gitee 单附件上限 "
            f"100 MB，拒绝上传（请先缩减安装包体积，如裁剪 snapshot.db 的未用字段）"
        )
    if local_size > GITEE_ASSET_WARN:
        print(
            f"  ⚠ {file_path.name} {local_size / 1048576:.1f} MB 已接近 Gitee 单附件 100 MB 上限，"
            "发完请关注下次体积"
        )

    # release.assets 来自 /releases/tags/{tag}，有时只有 name+url 没有 id；
    # 需要替换/删除时必须查 /attach_files 拿 id，否则会留下同名重复附件。
    existing = [
        a for a in (release.get("assets") or [])
        if a.get("name") == file_path.name
    ]
    if not existing or any(not a.get("id") for a in existing):
        listed = [a for a in _gitee_attach_files(release_id, token) if a.get("name") == file_path.name]
        if listed:
            existing = listed

    for asset in existing:
        got = asset.get("size")
        if got is None:
            got = remote_size(asset.get("browser_download_url") or asset.get("url") or "")
        if not force_replace and got == local_size:
            print(f"  附件已存在且大小一致（{got} 字节），跳过上传")
            return asset
        if asset.get("id"):
            _gitee_delete_asset(release_id, asset["id"], token)
            print(f"  已删除同名旧附件 {asset.get('name')}（{got} 字节）")
        else:
            if force_replace:
                raise SystemExit(
                    f"同名附件 {asset.get('name')} 存在但拿不到 id，无法安全覆盖，先别继续"
                )
            print(
                f"  同名附件存在但大小不同（远端 {got}，本地 {local_size}），Gitee 未返回附件 id，"
                f"继续上传会在网页上留下一个重复文件，传完去 Release 页手动删掉旧的即可"
            )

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
    return data


# ---- 统一入口（按 host 分发） --------------------------------------- #
def find_release(tag: str, token: str, host: str = DEFAULT_HOST) -> dict | None:
    if host == "github":
        resp = _gh_api("GET", f"/repos/{GH_REPO}/releases/tags/{tag}", token)
        if resp.status_code == 200:
            return resp.json()
        if resp.status_code == 404:
            return None
        print(f"  查询 Release 失败：HTTP {resp.status_code} {resp.text[:200]}")
        return None
    return _gitee_find_release(tag, token)


def ensure_release(
    tag: str,
    name: str,
    body: str,
    token: str,
    host: str = DEFAULT_HOST,
    target_commitish: str = "main",
) -> dict:
    if host == "gitee":
        return _gitee_ensure_release(tag, name, body, token)

    existing = find_release(tag, token, host)
    if existing:
        print(f"  Release {tag} 已存在（id {existing.get('id')}），复用并替换附件")
        return existing

    payload = {
        "tag_name": tag,
        "target_commitish": target_commitish,
        "name": name,
        "body": body,
        "draft": False,
        "prerelease": False,
    }
    resp = _gh_api("POST", f"/repos/{GH_REPO}/releases", token, json=payload)
    if resp.status_code not in (200, 201):
        raise SystemExit(f"创建 Release 失败：HTTP {resp.status_code} {resp.text[:300]}")
    data = resp.json()
    print(f"  已创建 Release {tag}（id {data.get('id')}）")
    return data


def upload_asset(
    release: dict,
    file_path: Path,
    token: str,
    content_type: str = "application/zip",
    host: str = DEFAULT_HOST,
    force_replace: bool = False,
) -> dict:
    if host == "gitee":
        return _gitee_upload_asset(release, file_path, token, content_type, force_replace)

    release_id = release["id"]
    local_size = file_path.stat().st_size

    # 同名附件：大小一致直接复用；不同（或强制覆盖）则先删掉再传
    for asset in release.get("assets") or []:
        if asset.get("name") != file_path.name:
            continue
        if (
            not force_replace
            and asset.get("size") == local_size
            and asset.get("state", "uploaded") == "uploaded"
        ):
            print(f"  附件已存在且大小一致（{local_size} 字节），跳过上传")
            return asset
        asset_id = asset.get("id")
        if asset_id:
            resp = _gh_api("DELETE", f"/repos/{GH_REPO}/releases/assets/{asset_id}", token)
            if resp.status_code not in (200, 204, 404):
                raise SystemExit(f"删除同名旧附件失败：HTTP {resp.status_code} {resp.text[:200]}")
            print(f"  已删除同名旧附件 {asset.get('name')}（{asset.get('size')} 字节）")

    print(f"  正在上传 {file_path.name}（{local_size / 1048576:.1f} MB）…")
    resp = _gh_request(
        "POST",
        f"{GH_UPLOADS}/repos/{GH_REPO}/releases/{release_id}/assets",
        token,
        params={"name": file_path.name},
        content=file_path.read_bytes(),
        headers={"Content-Type": content_type},
    )
    if resp.status_code not in (200, 201):
        raise SystemExit(f"上传附件失败：HTTP {resp.status_code} {resp.text[:300]}")
    data = resp.json()
    got = data.get("size")
    print(f"  已上传 {data.get('name')}  {got} 字节  state={data.get('state')}")
    if got != local_size:
        raise SystemExit(f"服务端记录大小 {got} 与本地 {local_size} 不一致，先别推 main")
    return data


def verify_asset(
    asset: dict,
    expected_size: int,
    token: str,
    host: str = DEFAULT_HOST,
    url: str = "",
) -> bool:
    if host == "gitee":
        return bool(url) and verify_download(url)
    asset_id = asset.get("id")
    if not asset_id:
        print("  资产缺少 id，无法核验")
        return False
    resp = _gh_api("GET", f"/repos/{GH_REPO}/releases/assets/{asset_id}", token)
    if resp.status_code != 200:
        print(f"  核验资产失败：HTTP {resp.status_code} {resp.text[:200]}")
        return False
    data = resp.json()
    ok = data.get("state") == "uploaded" and data.get("size") == expected_size
    mark = "✔" if ok else "✘"
    print(f"  {mark} 资产已就绪  {data.get('browser_download_url')}")
    return ok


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


def remote_has_tag(version: str, remote: str) -> bool:
    remote_out = (
        git("ls-remote", "--tags", remote, f"refs/tags/v{version}", check=False, capture=True).stdout
        or ""
    ).strip()
    return bool(remote_out)


def tag_exists(version: str, remote: str = "origin") -> bool:
    local = (git("tag", "--list", f"v{version}", check=False, capture=True).stdout or "").strip()
    if local:
        return True
    return remote_has_tag(version, remote)


def commit_and_push_tag(
    version: str, host: str | tuple[str, ...] | list[str] = DEFAULT_HOSTS
) -> None:
    """提交 version.json 并把 tag 推到各目标 remote（main 不推，客户端还看不到）。"""
    hosts = [host] if isinstance(host, str) else list(host)
    # gradle 的 versionName/versionCode 也随版本一起提交（release_all/bump_version 会改它）
    gradle = ROOT / "frontend" / "android" / "app" / "build.gradle"
    paths = ["version.json", "backend/app/__init__.py"]
    if gradle.exists():
        paths.append(str(gradle.relative_to(ROOT)))
    git("add", *paths)
    # 幂等：--skip-build 重跑时可能没有任何变更，git commit 会以 1 退出。
    # diff --cached --quiet：返回 0 表示无差异，1 表示有差异。
    has_staged = git("diff", "--cached", "--quiet", check=False, capture=True).returncode != 0
    if has_staged:
        git("commit", "-m", f"release: v{version}")
    else:
        print("  version.json / __init__.py 无变更，跳过提交")

    local = (git("tag", "--list", f"v{version}", check=False, capture=True).stdout or "").strip()
    for h in hosts:
        remote = target_remote(h)
        # 幂等：tag 可能在之前一次失败的发布里建过了
        if remote_has_tag(version, remote):
            print(f"  tag v{version} 已存在于 {remote}，跳过打 tag")
            continue
        if not local:
            git("tag", "-a", f"v{version}", "-m", f"v{version}")
            local = f"v{version}"
        git("push", remote, f"v{version}")
        print(f"  已提交并推送 tag v{version} 到 {remote}（main 未推，客户端还看不到）")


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


def render_release_body(body: str, tag: str, host: str) -> str:
    """Release 正文里的二维码相对引用（`src="qr-link.png"`）换成该平台的附件绝对地址。

    GitHub/Gitee 的 Release 页面不会把相对路径解析到附件，必须写绝对 URL；
    正文本身仍保持仓库里的相对写法（发到两个平台各自替换，互不串地址）。
    """
    if 'src="qr-link.png"' in body:
        url = release_asset_url(tag, "qr-link.png", host)
        body = body.replace('src="qr-link.png"', f'src="{url}"')
    return body


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="打发布包并（可选）发到 Release（默认双源：Gitee 主 + GitHub 备）"
    )
    ap.add_argument("version", help="版本号，例如 0.4.4")
    ap.add_argument("--upload", action="store_true", help="构建后建 Release 并上传附件（不推 main）")
    ap.add_argument("--publish", action="store_true", help="一条命令发完：上传 + 提交 + 打 tag + 推 main")
    ap.add_argument("--skip-build", action="store_true", help="复用已有 zip 与 version.json，不重新构建")
    ap.add_argument("--notes", type=Path, help="用该文件的 Markdown 内容作为 Release 说明")
    ap.add_argument("--apk", type=Path, help="可选：同时上传 Android APK 作为第二个附件")
    ap.add_argument(
        "--host",
        choices=HOST_CHOICES,
        default=DEFAULT_HOST_ARG,
        help="发布目标：both（默认，Gitee 主 + GitHub 备）/ gitee / github（应急单发）",
    )
    return ap


def push_main(hosts: tuple[str, ...] | list[str]) -> None:
    """把 main 推到各 remote（version.json 在这里生效）。

    先推镜像 GitHub、最后推主源 Gitee：Gitee 一更新客户端就能读到；
    镜像推送失败只告警不阻塞主源（新客户端会回退到能用的源）。
    """
    ordered = [h for h in hosts if h != PRIMARY_HOST] + [h for h in hosts if h == PRIMARY_HOST]
    failed_mirrors: list[str] = []
    for h in ordered:
        remote = target_remote(h)
        try:
            git("push", remote, "main")
            print(f"  ✔ 已推送 main 到 {remote}（{host_label(h)}）")
        except subprocess.CalledProcessError:
            if h == PRIMARY_HOST:
                raise
            failed_mirrors.append(h)
            print(f"  ⚠ 推送 main 到 {remote} 失败（{host_label(h)}），主源已生效，稍后可重试 git push {remote} main")
    if failed_mirrors:
        print(f"  ⚠ 镜像推送未完成：{', '.join(failed_mirrors)}")


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)

    version = args.version.lstrip("v")
    hosts = resolve_hosts(args.host)
    primary = hosts[0]
    remotes = [target_remote(h) for h in hosts]
    zip_path = ROOT / "release" / f"ThePassenger-v{version}-win64.zip"

    if args.apk is not None:
        args.apk = args.apk if args.apk.is_absolute() else (ROOT / args.apk)
        if not args.apk.exists():
            raise SystemExit(f"APK 不存在：{args.apk}")

    if (args.upload or args.publish) and not args.skip_build:
        for h, remote in zip(hosts, remotes):
            if tag_exists(version, remote):
                raise SystemExit(f"tag v{version} 已存在于 {host_label(h)}，换个版本号再发（不覆盖已发布版本）")

    # 1) 构建
    if args.skip_build:
        if not zip_path.exists():
            raise SystemExit(f"--skip-build 需要已存在的 {zip_path}")
        print(f"跳过构建，复用 {zip_path.name}")
        digest, size = sha256_of(zip_path)
        write_manifest(version, zip_path, digest, size, hosts=hosts, apk_path=args.apk)
    else:
        zip_path = build(version)
        digest, size = sha256_of(zip_path)
        write_manifest(version, zip_path, digest, size, hosts=hosts, apk_path=args.apk)

    print()
    print(f"✔ {zip_path}  {size / 1024 / 1024:.1f} MB")
    print(f"✔ sha256 {digest}")
    apk_size = 0
    if args.apk is not None:
        _apk_digest, apk_size = sha256_of(args.apk)
        print(f"✔ {args.apk}  {apk_size / 1024 / 1024:.1f} MB")
        print(f"✔ apk sha256 {_apk_digest}")
    print("✔ version.json 已更新")

    tag = f"v{version}"
    primary_url = release_asset_url(tag, zip_path.name, primary)

    if not (args.upload or args.publish):
        print()
        print("下一步（想一条命令做完就加 --publish）：")
        print("  1. 双平台建 Release 并上传 zip" if len(hosts) > 1 else "  1. 建 Release 并上传 zip")
        print("  2. 确认下载地址可访问：" + primary_url)
        print("  3. 最后再 git commit && git push（顺序反了会让用户点更新撞 404）")
        return

    # 先把所有目标的令牌检查完，避免传了一半才发现缺另一个平台的令牌
    tokens: dict[str, str] = {}
    for h in hosts:
        token = token_from_env(h)
        if not token:
            raise SystemExit(token_help(h))
        tokens[h] = token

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
    commit_and_push_tag(version, hosts)

    # 3) 逐个平台建 Release + 传附件 + 验下载；任一失败都不推 main
    urls: dict[str, str] = {}
    for h in hosts:
        token = tokens[h]
        print()
        print(f"→ 发布 {host_label(h)} Release（{tag}）")
        release = ensure_release(tag, tag, render_release_body(body, tag, h), token, h)
        asset = upload_asset(release, zip_path, token, "application/zip", h)
        url = release_asset_url(tag, zip_path.name, h)
        if not verify_asset(asset, size, token, h, url):
            raise SystemExit(f"{host_label(h)} zip 资产核验失败，先别推 main：{url}")
        print(f"  ✔ zip 下载地址  {url}")
        urls[h] = url

        if args.apk:
            apk_asset = upload_asset(
                release, args.apk, token, "application/vnd.android.package-archive", h
            )
            apk_url = release_asset_url(tag, args.apk.name, h)
            if not verify_asset(apk_asset, apk_size, token, h, apk_url):
                raise SystemExit(f"{host_label(h)} APK 资产核验失败，先别推 main：{apk_url}")
            print(f"  ✔ APK 下载地址  {apk_url}")

        if PWA_QR.exists():
            qr_asset = upload_asset(release, PWA_QR, token, "image/png", h)
            qr_url = release_asset_url(tag, PWA_QR.name, h)
            if not verify_asset(qr_asset, PWA_QR.stat().st_size, token, h, qr_url):
                raise SystemExit(f"{host_label(h)} 二维码资产核验失败，先别推 main：{qr_url}")
            print(f"  ✔ 网页版二维码  {qr_url}")

    # 4) 最后才推 main，让 version.json 生效
    if args.publish:
        push_main(hosts)
        # 保留策略：安装包只留最近 3 套，离线数据包只留最近 3 份（best-effort，失败不阻塞发版）
        # 全量母本/备份（full/backup）由 prune_releases 豁免，单平台也执行清理。
        try:
            import prune_releases

            prune_releases.prune_hosts(hosts, keep=3, keep_data=3, apply=True)
        except Exception as exc:  # noqa: BLE001
            print(f"  ⚠ 旧附件清理失败（不影响本次发布，可手动跑 tools/prune_releases.py）：{exc}")
    else:
        remotes_hint = " ".join(remotes)
        print()
        print(f"提交与 tag 已推送到 {', '.join(remotes)}，附件已就位。确认无误后只剩最后一脚：")
        if len(hosts) > 1:
            print(f"  git push github main && git push origin main   # 推完 version.json 才生效")
        else:
            print(
                f"  git push {remotes[0]} main      # 推完 version.json 才生效，老客户端才会看到新版本"
            )


if __name__ == "__main__":
    main()
