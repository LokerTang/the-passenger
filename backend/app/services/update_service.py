"""在线更新：检查 → 下载 → 重启应用。

设计取舍：
  * 清单放在仓库里的 version.json（raw 地址可直读），不用打 API、不受限流影响
  * 下载后必须校验 SHA256，避免拿到半个文件或者被替换过的包
  * 替换文件不能在主进程里做（exe 自己被锁着），交给一个独立脚本：
    等主进程退出 → 解压覆盖 → 重新拉起
  * 不做静默后台更新：用户点了才动，且明确告知"会重启"
"""

from __future__ import annotations

import hashlib
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path

import httpx

from app.core.config import Settings
from app.core.errors import AppError

log = logging.getLogger(__name__)

DEFAULT_MANIFEST = "https://gitee.com/loker2077/the-passenger/raw/main/version.json"
# 清单镜像：Gitee raw 优先（国内），失败再回退 CDN / GitHub raw
DEFAULT_MANIFEST_MIRRORS = (
    "https://cdn.jsdelivr.net/gh/LokerTang/the-passenger@main/version.json",
    "https://raw.githubusercontent.com/LokerTang/the-passenger/main/version.json",
)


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

    def manifest_urls(self) -> list[str]:
        """清单候选：默认 Gitee 主 + CDN/GitHub 备；显式配置了自定义地址则只用它。"""
        if self.settings.update_manifest_url:
            return [self.settings.update_manifest_url]
        return [DEFAULT_MANIFEST, *DEFAULT_MANIFEST_MIRRORS]

    async def check(self) -> dict:
        if self.settings.offline:
            return {"ok": False, "current": self.current, "message": "离线模式下不检查更新"}
        if not self.settings.auto_update:
            return {"ok": False, "current": self.current, "message": "已关闭更新提示"}
        meta: dict | None = None
        errors: list[str] = []
        async with httpx.AsyncClient(timeout=6.0, follow_redirects=True) as cli:
            for url in self.manifest_urls():
                try:
                    resp = await cli.get(url, headers={"User-Agent": "ThePassenger-updater"})
                    resp.raise_for_status()
                    data = resp.json()
                    if not isinstance(data, dict) or not str(data.get("version", "")).strip():
                        raise ValueError("清单缺少 version")
                    meta = data
                    break
                except Exception as exc:  # noqa: BLE001 单个源失败就换下一个
                    errors.append(f"{url}: {exc}")
        if meta is None:
            log.info("检查更新失败（所有清单源均不可用）：%s", "；".join(errors))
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
        # 主源 + 镜像：失败（网络/HTTP/校验不过）就换下一个，全部失败才报错
        urls = [u for u in [url, *(pkg.get("mirrors") or [])] if isinstance(u, str) and u]
        if not urls:
            with self._lock:
                self._state.update(status="failed", error="清单里没有下载地址")
            return

        errors: list[str] = []
        for attempt, candidate in enumerate(urls):
            tmp.unlink(missing_ok=True)
            with self._lock:
                self._state.update(status="downloading", progress=0.0, error="")
            try:
                digest = hashlib.sha256()
                total = int(pkg.get("size") or 0)
                done = 0
                with httpx.Client(timeout=30.0, follow_redirects=True) as cli:
                    with cli.stream(
                        "GET", candidate, headers={"User-Agent": "ThePassenger-updater"}
                    ) as resp:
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
                    raise UpdateError(
                        f"校验不通过（期望 {sha256[:8]}…，实际 {got[:8]}…）"
                    )
                tmp.replace(target)
                with self._lock:
                    self._state.update(status="ready", progress=1.0, path=str(target))
                log.info("更新包已下载：%s（%s）", target, "主源" if attempt == 0 else "镜像")
                return
            except Exception as exc:  # noqa: BLE001
                tmp.unlink(missing_ok=True)
                errors.append(f"{candidate}: {exc}")
                log.warning("下载更新失败（源 %s）：%s", candidate, exc)

        with self._lock:
            self._state.update(status="failed", error="；".join(errors)[-300:])
        log.warning("所有下载源均失败：%s", "；".join(errors))

    # ---------------------------------------------------------------- #
    def apply(self) -> dict:
        """写一个 PowerShell 更新脚本并脱离启动，随后本进程退出。

        踩过的坑（都在这里一次性解决）：
          * 安装包 zip 顶层带 `ThePassenger/`，直接解压到安装目录会多套一层，
            新 exe 落在 `...\\ThePassenger\\ThePassenger\\`，等于没更新；
          * 用 cmd 批处理会弹黑框且容易卡住（`timeout` 在无控制台时行为异常），
            改成 PowerShell + CREATE_NO_WINDOW，全程无窗口；
          * 失败时只写日志没有任何提示，用户只会看到「什么都没有发生」，
            现在失败会弹窗告知，并尽量回滚；
          * 以前把整个安装目录改名换掉再删备份 —— 用户把 exe 放在桌面等混有
            个人文件的目录时，更新会把个人文件一起挪走并在成功后删掉。
            现在只替换应用自己的条目（exe + `_internal/`），目录本身不改名，
            其它文件一概不碰。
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

        body = build_apply_script(
            install_dir=install_dir,
            zip_path=Path(zip_path),
            exe_name=exe.name,
            log_path=log_path,
            pid=os.getpid(),
        )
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
            cwd=str(install_dir),
        )
        # 给前端留时间收到响应，然后退出让脚本接手
        threading.Timer(1.5, lambda: os._exit(0)).start()
        return {"ok": True, "restarting": True}


def build_apply_script(
    *,
    install_dir: Path,
    zip_path: Path,
    exe_name: str,
    log_path: Path,
    pid: int,
    launch_probe: bool = True,
    silent_ui: bool = False,
) -> str:
    """生成替换脚本。

    独立成函数是为了能在临时目录里真跑一遍（`launch_probe=False, silent_ui=True`
    时不启动新 exe、不弹窗），验证「个人文件不受影响、旧应用条目被替换」。
    """
    # 路径可能含空格或中文：PowerShell 里用单引号，内部单引号翻倍转义
    def q(value: Path | str) -> str:
        return "'" + str(value).replace("'", "''") + "'"

    ui_flag = "$true" if silent_ui else "$false"
    probe_flag = "$true" if launch_probe else "$false"

    return f"""$ErrorActionPreference = 'Stop'
$log = {q(log_path)}
$silentUi = {ui_flag}
$launchProbe = {probe_flag}
function Log($msg) {{
    "$((Get-Date).ToString('yyyy-MM-dd HH:mm:ss'))  $msg" | Out-File -FilePath $log -Append -Encoding utf8
}}
function ShowUi($title, $msg, $icon) {{
    if ($silentUi) {{ return }}
    try {{
        Add-Type -AssemblyName System.Windows.Forms
        [System.Windows.Forms.MessageBox]::Show($msg, $title, 'OK', $icon) | Out-Null
    }} catch {{ }}
}}
function Fail($msg) {{
    Log "失败：$msg"
    ShowUi "高铁旅人 · 更新失败" "自动更新没能完成：`n$msg`n`n日志：$log`n请手动下载新版本解压覆盖。" 'Warning'
    exit 1
}}
function Clean($path) {{
    # 清理失败绝不能影响更新结果：装好了就该正常启动
    try {{ if (Test-Path -LiteralPath $path) {{ Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction Stop }} }}
    catch {{ Log "清理失败（忽略）：$path - $($_.Exception.Message)" }}
}}
function MoveRetry($from, $to) {{
    # 文件刚被旧进程释放时可能短暂占用，重试几次
    for ($i = 1; $i -le 6; $i++) {{
        try {{ Move-Item -LiteralPath $from -Destination $to -ErrorAction Stop; return }}
        catch {{
            if ($i -eq 6) {{ throw }}
            Start-Sleep -Milliseconds 800
        }}
    }}
}}

$install = {q(install_dir)}
$zip = {q(zip_path)}
$exeName = {q(exe_name)}
$stage = Join-Path $install '_update_stage'
$old = Join-Path $install '_update_old'
$installExe = Join-Path $install $exeName
$installInternal = Join-Path $install '_internal'

Log "更新开始：pid={pid} install=$install"

# 0) 预检：安装目录必须是本应用的 onedir 布局（exe + _internal）。
#    不满足就什么都不动 —— 宁可更新失败，也不能对别的目录误操作。
if (-not (Test-Path -LiteralPath $installExe)) {{ Fail "安装目录里找不到 $exeName" }}
if (-not (Test-Path -LiteralPath $installInternal)) {{ Fail "安装目录结构不对（缺少 _internal），请把程序放在独立文件夹后再更新" }}

# 1) 等旧进程彻底退出（按 PID，比按镜像名可靠）
try {{
    Wait-Process -Id {pid} -Timeout 60 -ErrorAction SilentlyContinue
}} catch {{ }}
Start-Sleep -Milliseconds 500
Log "旧进程已退出"

# 2) 解压到安装目录内的暂存目录（同盘，不依赖父目录可写；这一步失败不影响现有安装）
Clean $stage
Clean $old
try {{
    Expand-Archive -LiteralPath $zip -DestinationPath $stage -Force
}} catch {{
    Clean $stage
    Fail "解压失败：$($_.Exception.Message)"
}}
$src = $stage
if (Test-Path -LiteralPath (Join-Path $stage 'ThePassenger')) {{ $src = Join-Path $stage 'ThePassenger' }}
$newExe = Join-Path $src $exeName
$newInternal = Join-Path $src '_internal'
if (-not (Test-Path -LiteralPath $newExe)) {{ Clean $stage; Fail "更新包里找不到 $exeName" }}
if (-not (Test-Path -LiteralPath $newInternal)) {{ Clean $stage; Fail "更新包里缺少 _internal 目录" }}
Log "解压完成：$src"

# 3) 只替换 exe 与 _internal：目录本身不改名，个人文件原样留在原地
New-Item -ItemType Directory -Path $old -Force | Out-Null
$backedExe = $false
$backedInternal = $false
$placedExe = $false
$placedInternal = $false
try {{
    MoveRetry $installExe (Join-Path $old $exeName)
    $backedExe = $true
    MoveRetry $installInternal (Join-Path $old '_internal')
    $backedInternal = $true
    MoveRetry $newExe $installExe
    $placedExe = $true
    MoveRetry $newInternal $installInternal
    $placedInternal = $true
    Log "应用文件已替换（exe + _internal）"
}} catch {{
    Log "替换失败，开始回滚：$($_.Exception.Message)"
    if ($placedExe) {{ Clean $installExe }}
    if ($placedInternal) {{ Clean $installInternal }}
    if ($backedExe) {{
        try {{ MoveRetry (Join-Path $old $exeName) $installExe }} catch {{ Log "回滚 exe 失败：$($_.Exception.Message)" }}
    }}
    if ($backedInternal) {{
        try {{ MoveRetry (Join-Path $old '_internal') $installInternal }} catch {{ Log "回滚 _internal 失败：$($_.Exception.Message)" }}
    }}
    Clean $stage
    Fail "替换应用文件失败：$($_.Exception.Message)"
}}

# 4) 启动新版本（仅正式更新）
if ($launchProbe) {{
    # 实测：刚换完文件就启动，进程会以 exit=5(拒绝访问) 立刻退出——
    # 新文件仍被系统占用（杀软扫描 / 索引器 / 残留的 WebView2 进程）。
    # 每 4 秒探测一次、最多 60 秒，期间交替用资源管理器与 Start-Process 拉起。
    $exePath = $installExe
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
        ShowUi "高铁旅人 · 更新完成" "更新已装好，但新版本没能自动启动。`n请手动打开：`n$exePath" 'Information'
    }}
    Start-Sleep -Seconds 2
}}

# 5) 清理：备份只含旧 exe/_internal，暂存只含解压包，个人文件从不在其中
Clean $old
Clean $stage
Clean $zip
Log "更新完成"
try {{ Remove-Item -LiteralPath $PSCommandPath -Force }} catch {{ }}
"""


def settings_log_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = Path(base) / "ThePassenger"
    path.mkdir(parents=True, exist_ok=True)
    return str(path)
