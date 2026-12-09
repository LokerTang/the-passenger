"""更新脚本生成：锁住两个踩过的坑。

1. 安装包顶层是 `ThePassenger/`，必须准确移到安装目录，不能多套一层；
2. 启动器不能再用 cmd 批处理（会弹黑框并卡住），必须是隐藏窗口的 PowerShell。
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

import app.services.update_service as us
from app.core.config import Settings
from app.services.update_service import UpdateService

DATA = Path(__file__).resolve().parents[1] / "data"


def test_apply_script_is_hidden_and_moves_dir(tmp_path: Path, monkeypatch):
    settings = Settings(data_dir=DATA)
    svc = UpdateService(settings, "0.2.8")
    svc.dir = tmp_path / "updates"
    svc.dir.mkdir()

    zip_path = tmp_path / "pkg.zip"
    with zipfile.ZipFile(zip_path, "w") as z:
        z.writestr("ThePassenger/ThePassenger.exe", b"fake")
    svc._state = {"status": "ready", "path": str(zip_path)}

    # 假装是冻结后的 exe
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "install" / "ThePassenger.exe"))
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
    # 移目录而不是原地重命名（曾经因为同名而报「源路径和目标路径必须不同」）
    assert "Move-Item -LiteralPath $src -Destination $install" in text
    # 按 PID 等进程退出，比按镜像名可靠
    assert "Wait-Process -Id" in text
    # 不再使用批处理
    assert "apply_update.bat" not in text
    # 解压到暂存目录再替换：失败不影响现有安装
    assert "_update_new" in text and "_update_old" in text
    # 启动器：隐藏窗口，不弹黑框
    assert captured["args"][0] == "powershell"
    assert "-WindowStyle" in captured["args"] and "Hidden" in captured["args"]
    assert captured["flags"] & 0x08000000  # CREATE_NO_WINDOW
