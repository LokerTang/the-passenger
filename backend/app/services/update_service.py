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
        """写一个 PowerShell 更新脚本并脱离启动，随后本进程退出。

        踩过的坑（都在这里一次性解决）：
          * 安装包 zip 顶层带 `ThePassenger/`，直接解压到安装目录会多套一层，
            新 exe 落在 `...\\ThePassenger\\ThePassenger\\`，等于没更新；
          * 用 cmd 批处理会弹黑框且容易卡住（`timeout` 在无控制台时行为异常），
            改成 PowerShell + CREATE_NO_WINDOW，全程无窗口；
          * 失败时只写日志没有任何提示，用户只会看到「什么都没有发生」，
            现在失败会弹窗告知，并尽量回滚。
        """
        if not getattr(sys, "frozen", False):
            raise UpdateError("开发模式下不支持自动替换，请直接下载新版本")

        with self._lock:
            zip_path = self._state.get("path", "")
        if not zip_path or not Path(zip_path).exists():
            raise UpdateError("更新包尚未下载完成")

        exe = Path(sys.executable).resolve()
        install_dir = exe.parent
        script = Path(self.dir) / "apply_update.ps1"
        log_path = Path(settings_log_dir()) / "update.log"

        # 路径可能含空格或中文：PowerShell 里用单引号，内部单引号翻倍转义
        def q(value: Path | str) -> str:
            return "'" + str(value).replace("'", "''") + "'"

        body = f"""$ErrorActionPreference = 'Stop'
$log = {q(log_path)}
function Log($msg) {{
    "$((Get-Date).ToString('yyyy-MM-dd HH:mm:ss'))  $msg" | Out-File -FilePath $log -Append -Encoding utf8
}}
function Fail($msg) {{
    Log "失败：$msg"
    try {{
        Add-Type -AssemblyName System.Windows.Forms
        [System.Windows.Forms.MessageBox]::Show(
            "自动更新没能完成：`n$msg`n`n日志：$log`n请手动下载新版本解压覆盖。",
            "高铁旅人 · 更新失败", 'OK', 'Warning') | Out-Null
    }} catch {{ }}
    exit 1
}}
function Clean($path) {{
    # 清理失败绝不能影响更新结果：装好了就该正常启动
    try {{ if (Test-Path $path) {{ Remove-Item $path -Recurse -Force -ErrorAction Stop }} }}
    catch {{ Log "清理失败（忽略）：$path - $($_.Exception.Message)" }}
}}

$install = {q(install_dir)}
$zip = {q(zip_path)}
$exeName = {q(exe.name)}
$parent = Split-Path -Parent $install
$staging = Join-Path $parent '_update_new'
$backup = Join-Path $parent '_update_old'

Log "更新开始：pid={os.getpid()} install=$install"

# 1) 等旧进程彻底退出（按 PID，比按镜像名可靠）
try {{
    Wait-Process -Id {os.getpid()} -Timeout 60 -ErrorAction SilentlyContinue
}} catch {{ }}
Start-Sleep -Milliseconds 500
Log "旧进程已退出"

# 2) 解压到暂存目录：这一步失败不影响现有安装
Clean $staging
try {{
    Expand-Archive -LiteralPath $zip -DestinationPath $staging -Force
}} catch {{
    Fail "解压失败：$($_.Exception.Message)"
}}
$src = $staging
if (Test-Path (Join-Path $staging 'ThePassenger')) {{ $src = Join-Path $staging 'ThePassenger' }}
if (-not (Test-Path (Join-Path $src $exeName))) {{ Fail "更新包里找不到 $exeName" }}
Log "解压完成：$src"

# 3) 目录交换：要么整体换成功，要么保持原样（逐文件覆盖会留下半新半旧）
Clean $backup
try {{
    Rename-Item -LiteralPath $install -NewName (Split-Path -Leaf $backup) -ErrorAction Stop
    try {{
        Move-Item -LiteralPath $src -Destination $install -ErrorAction Stop
    }} catch {{
        Move-Item -LiteralPath $backup -Destination $install -ErrorAction Stop
        Fail "替换安装目录失败：$($_.Exception.Message)"
    }}
}} catch {{
    Fail "重命名安装目录失败（可能仍有文件被占用）：$($_.Exception.Message)"
}}
Log "目录已替换"

# 4) 启动新版本
#    实测：刚交换完目录就启动，进程会以 exit=5(拒绝访问) 立刻退出——
#    新解压出来的文件仍被系统占用（杀软扫描 / 索引器 / 残留的 WebView2 进程）。
#    这个占用窗口在本机测试时能持续十几秒，所以不能"试一次就放弃"：
#    每 4 秒探测一次、最多 60 秒，期间交替用资源管理器与 Start-Process 拉起。
#    资源管理器排在前面，因为它总是在交互桌面里创建进程。
$exePath = Join-Path $install $exeName
$procName = [System.IO.Path]::GetFileNameWithoutExtension($exeName)
$ok = $false

function Alive() {{
    return [bool](Get-Process -Name $procName -ErrorAction SilentlyContinue)
}}

for ($i = 1; $i -le 15; $i++) {{
    Start-Sleep -Seconds 4
    if (Alive) {{ $ok = $true; Log "新版本已运行（第 $i 次探测）"; break }}
    try {{
        if ($i % 2 -eq 1) {{
            Start-Process -FilePath (Join-Path $env:WINDIR 'explorer.exe') -ArgumentList "`"$exePath`""
            Log "第 $i 次：请求资源管理器启动"
        }} else {{
            Start-Process -FilePath $exePath -WorkingDirectory $install | Out-Null
            Log "第 $i 次：Start-Process 启动"
        }}
    }} catch {{
        Log "第 $i 次启动请求失败：$($_.Exception.Message)"
    }}
}}
if (-not $ok) {{
    Log "更新已完成，但新版本没能自动启动"
    try {{
        Add-Type -AssemblyName System.Windows.Forms
        [System.Windows.Forms.MessageBox]::Show(
            "更新已装好，但新版本没能自动启动。`n请手动打开：`n$exePath",
            "高铁旅人 · 更新完成", 'OK', 'Information') | Out-Null
    }} catch {{ }}
}}

# 5) 清理：备份、暂存、更新包、自身
Start-Sleep -Seconds 2
Clean $backup
Clean $staging
Clean $zip
Log "更新完成"
try {{ Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction Stop }} catch {{ }}
"""
        script.write_text(body, encoding="utf-8-sig")

        # CREATE_NO_WINDOW：不弹黑框；新进程组避免被父进程信号带走
        no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        subprocess.Popen(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-WindowStyle",
                "Hidden",
                "-File",
                str(script),
            ],
            creationflags=no_window | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            close_fds=True,
            cwd=str(install_dir.parent),
        )
        # 给前端留时间收到响应，然后退出让脚本接手
        threading.Timer(1.5, lambda: os._exit(0)).start()
        return {"ok": True, "restarting": True}


def settings_log_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = Path(base) / "ThePassenger"
    path.mkdir(parents=True, exist_ok=True)
    return str(path)
