"""在线更新：检查 → 下载 → 重启应用。

设计取舍：
  * 清单放在仓库里的 version.json（raw 地址可直读），不用打 API、不受限流影响
  * 下载后必须校验 SHA256，避免拿到半个文件或者被替换过的包
  * 替换文件不能在主进程里做（exe 自己被锁着），交给一个独立 bat：
    等主进程退出 → 解压覆盖 → 重新拉起
  * 不做静默后台更新：用户点了才动，且明确告知"会重启"
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

from app.core.config import Settings
from app.core.errors import AppError

log = logging.getLogger(__name__)

DEFAULT_MANIFEST = "https://gitee.com/loker2077/the-passenger/raw/main/version.json"


class UpdateError(AppError):
    code = "update_failed"
    http_status = 502
    user_message = "更新失败，请稍后重试或手动下载"


def _parse_version(text: str) -> tuple[int, ...]:
    parts: list[int] = []
    for piece in text.strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


class UpdateService:
    def __init__(self, settings: Settings, current_version: str):
        self.settings = settings
        self.current = current_version
        self.dir = Path(settings.user_data_dir) / "updates"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._state = {"status": "idle", "progress": 0.0, "error": "", "path": ""}
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- #
    def manifest_url(self) -> str:
        return self.settings.update_manifest_url or DEFAULT_MANIFEST

    async def check(self) -> dict:
        if self.settings.offline:
            return {"ok": False, "current": self.current, "message": "离线模式下不检查更新"}
        if not self.settings.auto_update:
            return {"ok": False, "current": self.current, "message": "已关闭更新提示"}
        url = self.manifest_url()
        try:
            async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as cli:
                resp = await cli.get(url, headers={"User-Agent": "ThePassenger-updater"})
                resp.raise_for_status()
                meta = resp.json()
        except Exception as exc:  # noqa: BLE001 网络问题不该打扰用户
            log.info("检查更新失败：%s", exc)
            return {"ok": False, "current": self.current, "message": "暂时无法检查更新"}

        latest = str(meta.get("version", "")).strip()
        has_update = bool(latest) and _parse_version(latest) > _parse_version(self.current)
        return {
            "ok": True,
            "current": self.current,
            "latest": latest,
            "has_update": has_update,
            "released_at": meta.get("released_at", ""),
            "notes": meta.get("notes", []),
            "package": meta.get("package", {}),
            "page": meta.get("page", ""),
        }

    # ---------------------------------------------------------------- #
    def state(self) -> dict:
        with self._lock:
            return dict(self._state)

    def download_async(self, pkg: dict) -> None:
        with self._lock:
            if self._state["status"] == "downloading":
                return
            self._state = {"status": "downloading", "progress": 0.0, "error": "", "path": ""}
        threading.Thread(target=self._download, args=(pkg,), daemon=True).start()

    def _download(self, pkg: dict) -> None:
        url = pkg.get("url", "")
        sha256 = (pkg.get("sha256") or "").lower()
        name = pkg.get("name") or url.rsplit("/", 1)[-1] or "update.zip"
        target = self.dir / name
        tmp = target.with_suffix(".part")
        try:
            if not url:
                raise UpdateError("清单里没有下载地址")
            digest = hashlib.sha256()
            total = int(pkg.get("size") or 0)
            done = 0
            with httpx.Client(timeout=30.0, follow_redirects=True) as cli:
                with cli.stream("GET", url, headers={"User-Agent": "ThePassenger-updater"}) as resp:
                    resp.raise_for_status()
                    total = total or int(resp.headers.get("content-length") or 0)
                    with open(tmp, "wb") as fh:
                        for chunk in resp.iter_bytes(65536):
                            fh.write(chunk)
                            digest.update(chunk)
                            done += len(chunk)
                            if total:
                                with self._lock:
                                    self._state["progress"] = round(done / total, 3)
            got = digest.hexdigest()
            if sha256 and got != sha256:
                raise UpdateError(f"校验不通过（期望 {sha256[:8]}…，实际 {got[:8]}…）")
            tmp.replace(target)
            with self._lock:
                self._state.update(status="ready", progress=1.0, path=str(target))
            log.info("更新包已下载：%s", target)
        except Exception as exc:  # noqa: BLE001
            tmp.unlink(missing_ok=True)
            log.warning("下载更新失败：%s", exc)
            with self._lock:
                self._state.update(status="failed", error=str(exc)[:200])

    # ---------------------------------------------------------------- #
    def apply(self) -> dict:
        """写一个 updater 脚本并脱离启动它，随后本进程退出。"""
        if not getattr(sys, "frozen", False):
            raise UpdateError("开发模式下不支持自动替换，请直接下载新版本")

        with self._lock:
            zip_path = self._state.get("path", "")
        if not zip_path or not Path(zip_path).exists():
            raise UpdateError("更新包尚未下载完成")

        install_dir = Path(sys.executable).resolve().parent
        script = Path(self.dir) / "apply_update.bat"
        log_path = Path(settings_log_dir()) / "update.log"

        body = f"""@echo off
chcp 936 >nul
echo [%date% %time%] 等待主进程退出 >> "{log_path}"
:wait
tasklist /fi "IMAGENAME eq {Path(sys.executable).name}" | find /i "{Path(sys.executable).name}" >nul
if not errorlevel 1 (
  timeout /t 1 >nul
  goto wait
)
echo [%date% %time%] 正在解压 >> "{log_path}"
powershell -NoProfile -Command "Expand-Archive -LiteralPath '{zip_path}' -DestinationPath '{install_dir}' -Force" >> "{log_path}" 2>&1
if errorlevel 1 (
  echo [%date% %time%] 解压失败 >> "{log_path}"
  pause
  exit /b 1
)
echo [%date% %time%] 启动新版本 >> "{log_path}"
start "" "{install_dir / Path(sys.executable).name}"
del "%~f0"
"""
        script.write_text(body, encoding="gbk")
        subprocess.Popen(
            ["cmd", "/c", str(script)],
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            close_fds=True,
            cwd=str(install_dir),
        )
        # 给自己留一点回复响应的时间，然后退出，让 bat 接手
        threading.Timer(1.5, lambda: os._exit(0)).start()
        return {"ok": True, "restarting": True}


def settings_log_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = Path(base) / "ThePassenger"
    path.mkdir(parents=True, exist_ok=True)
    return str(path)
