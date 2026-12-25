"""桌面启动器：自动清除浏览器下载文件的 Zone.Identifier（Mark of the Web）。

v0.6.4 实测：从浏览器下载 Gitee zip 解压后，Windows 给每个文件打上 Internet 区域标记，
.NET Framework 拒绝加载带标记路径下的 Python.Runtime.dll，pywebview 报
`Failed to resolve Python.Runtime.Loader.Initialize ...` 并退回默认浏览器打开。
"""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _load_launcher():
    spec = importlib.util.spec_from_file_location(
        "desktop_launcher_test", ROOT / "desktop" / "launcher.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.skipif(sys.platform != "win32", reason="Zone.Identifier 是 Windows NTFS 特性")
def test_unblock_bundled_files_removes_zone_identifier(tmp_path: Path, monkeypatch):
    launcher = _load_launcher()
    app_dir = tmp_path / "ThePassenger"
    app_dir.mkdir()
    exe = app_dir / "ThePassenger.exe"
    exe.write_bytes(b"exe")
    dll = app_dir / "_internal" / "pythonnet" / "runtime" / "Python.Runtime.dll"
    dll.parent.mkdir(parents=True)
    dll.write_bytes(b"dll")
    with open(f"{dll}:Zone.Identifier", "w", encoding="utf-8") as fh:
        fh.write("[ZoneTransfer]\r\nZoneId=3\r\n")
    assert os.path.exists(f"{dll}:Zone.Identifier")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    removed = launcher._unblock_bundled_files()
    assert removed == 1
    assert not os.path.exists(f"{dll}:Zone.Identifier"), "启动阶段必须清掉网络来源标记"
    assert dll.read_bytes() == b"dll", "只能删 ADS，不能动文件内容"
