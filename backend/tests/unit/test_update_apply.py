"""更新脚本：锁住踩过的坑与「不误伤个人文件」的替换边界。

1. 安装包顶层是 `ThePassenger/`，必须准确取到里面的 exe + `_internal`；
2. 启动器不能再用 cmd 批处理（会弹黑框并卡住），必须是隐藏窗口的 PowerShell；
3. 绝不能把整个安装目录改名/删除：用户可能把 exe 放在桌面等混有个人文件的
   目录，旧实现成功后 `Clean $backup` 会连个人文件一起删掉。现在只替换
   exe 与 `_internal`，目录里其它文件原样保留。
"""
from __future__ import annotations

import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

import app.services.update_service as us
from app.core.config import Settings
from app.services.update_service import UpdateService, build_apply_script

DATA = Path(__file__).resolve().parents[2] / "data"


def _fake_package(out: Path, exe: bytes, internal_file: str, internal_bytes: bytes) -> Path:
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("ThePassenger/ThePassenger.exe", exe)
        z.writestr(f"ThePassenger/_internal/{internal_file}", internal_bytes)
    return out


def _fake_install(root: Path) -> Path:
    install = root / "我 的 安装 目录"
    install.mkdir(parents=True)
    (install / "ThePassenger.exe").write_bytes(b"old-exe")
    (install / "_internal").mkdir()
    (install / "_internal" / "old.dll").write_bytes(b"old-dll")
    return install


def test_apply_script_is_hidden_and_replaces_entries_only(tmp_path: Path, monkeypatch):
    settings = Settings(data_dir=DATA)
    svc = UpdateService(settings, "0.2.8")
    svc.dir = tmp_path / "updates"
    svc.dir.mkdir()

    install = _fake_install(tmp_path)
    zip_path = _fake_package(tmp_path / "pkg.zip", b"new", "new.dll", b"new")

    svc._state = {"status": "ready", "path": str(zip_path)}

    # 假装是冻结后的 exe
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(install / "ThePassenger.exe"))
    monkeypatch.setattr(us, "settings_log_dir", lambda: str(tmp_path))

    captured: dict = {}
    monkeypatch.setattr(
        us.subprocess, "Popen", lambda *a, **k: captured.update(args=a[0], flags=k.get("creationflags"))
    )

    class _Timer:
        def __init__(self, *a, **k):
            pass

        def start(self):
            pass

    monkeypatch.setattr(us.threading, "Timer", _Timer)

    assert svc.apply()["restarting"] is True

    text = (svc.dir / "apply_update.ps1").read_text(encoding="utf-8-sig")
    # 只替换两个应用条目，绝不把安装目录整体改名
    assert "Rename-Item" not in text, "更新脚本不能整目录改名（会连个人文件一起挪走/删掉）"
    assert "MoveRetry $installExe" in text and "MoveRetry $installInternal" in text
    # 预检布局，结构不对啥都不动
    assert "缺少 _internal" in text
    # 按 PID 等进程退出，比按镜像名可靠
    assert "Wait-Process -Id" in text
    # 不再使用批处理
    assert "apply_update.bat" not in text
    # 暂存与备份都在安装目录内，不依赖父目录可写
    assert "$stage = Join-Path $install '_update_stage'" in text
    assert "$old = Join-Path $install '_update_old'" in text
    # 启动器：隐藏窗口，不弹黑框
    assert captured["args"][0] == "powershell"
    assert "-WindowStyle" in captured["args"] and "Hidden" in captured["args"]
    assert captured["flags"] & 0x08000000  # CREATE_NO_WINDOW


@pytest.mark.skipif(sys.platform != "win32", reason="更新脚本只在 Windows 上执行")
def test_apply_script_keeps_personal_files_in_install_dir(tmp_path: Path):
    """真跑一遍 PowerShell：安装目录里混有个人文件时，只换 exe 与 _internal。"""
    install = _fake_install(tmp_path)
    personal = install / "我的报销单.txt"
    personal.write_text("个人文件-不要动", encoding="utf-8")
    personal_dir = install / "照片"
    personal_dir.mkdir()
    (personal_dir / "a.txt").write_text("keep", encoding="utf-8")

    zip_path = _fake_package(tmp_path / "pkg.zip", b"new-exe", "new.dll", b"new-dll")
    log_path = tmp_path / "update.log"
    script = tmp_path / "apply_update.ps1"
    script.write_text(
        build_apply_script(
            install_dir=install,
            zip_path=zip_path,
            exe_name="ThePassenger.exe",
            log_path=log_path,
            pid=999999,  # 不存在的 PID，Wait-Process 立即结束
            launch_probe=False,
            silent_ui=True,
        ),
        encoding="utf-8-sig",
    )

    r = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        capture_output=True,
        timeout=60,
    )
    assert r.returncode == 0, f"脚本失败：{r.stderr.decode('utf-8', 'replace')}\n{log_path.read_text(encoding='utf-8', errors='replace') if log_path.exists() else ''}"

    # 应用条目已替换
    assert (install / "ThePassenger.exe").read_bytes() == b"new-exe"
    assert (install / "_internal" / "new.dll").read_bytes() == b"new-dll"
    assert not (install / "_internal" / "old.dll").exists()
    # 目录里的个人文件与子目录毫发无损
    assert personal.read_text(encoding="utf-8") == "个人文件-不要动"
    assert (personal_dir / "a.txt").read_text(encoding="utf-8") == "keep"
    # 临时目录、旧备份、更新包、脚本自身都清干净
    assert not (install / "_update_old").exists()
    assert not (install / "_update_stage").exists()
    assert not zip_path.exists()
    assert not script.exists()
    assert "更新完成" in log_path.read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform != "win32", reason="更新脚本只在 Windows 上执行")
def test_apply_script_refuses_non_app_directory(tmp_path: Path):
    """目录结构不像本应用（缺 _internal）时直接失败，绝不改动里面的任何东西。"""
    install = tmp_path / "某个普通目录"
    install.mkdir()
    (install / "ThePassenger.exe").write_bytes(b"old-exe")
    personal = install / "重要.txt"
    personal.write_text("keep", encoding="utf-8")
    zip_path = _fake_package(tmp_path / "pkg.zip", b"new", "new.dll", b"new")
    log_path = tmp_path / "update.log"
    script = tmp_path / "apply_update.ps1"
    script.write_text(
        build_apply_script(
            install_dir=install,
            zip_path=zip_path,
            exe_name="ThePassenger.exe",
            log_path=log_path,
            pid=999999,
            launch_probe=False,
            silent_ui=True,
        ),
        encoding="utf-8-sig",
    )

    r = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        capture_output=True,
        timeout=60,
    )
    assert r.returncode != 0, "结构不对必须失败退出"
    assert (install / "ThePassenger.exe").read_bytes() == b"old-exe"
    assert personal.read_text(encoding="utf-8") == "keep"
    assert not (install / "_update_stage").exists()
    assert "缺少 _internal" in log_path.read_text(encoding="utf-8")
