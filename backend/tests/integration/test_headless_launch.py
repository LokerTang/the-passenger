"""无控制台启动的回归测试。

PyInstaller 用 console=False 打包后，双击启动时 sys.stdout / sys.stderr 是 None。
uvicorn 默认的 logging 配置会调用 sys.stdout.isatty()，直接抛
AttributeError: 'NoneType' object has no attribute 'isatty'，程序当场退出。
这条测试锁住"兜底 + 不配 uvicorn 日志"这两件事。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import uvicorn

from app.core.logging import ensure_console_streams, setup_logging


@pytest.fixture(autouse=True)
def isolated_log_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """把日志目录指到临时路径，别把测试日志写进用户真实的 console.log。"""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))


def test_streams_are_restored_without_console(monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)

    ensure_console_streams()

    assert sys.stdout is not None
    assert sys.stderr is not None
    assert sys.stdout.isatty() in (True, False)  # 关键：能调，不再是 None


def test_setup_logging_survives_without_console(monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)

    setup_logging("INFO")  # 不应该抛异常

    import logging

    logging.getLogger("test").info("这行只写日志文件，不影响测试")


def test_uvicorn_config_without_its_own_logging():
    """必须显式传 log_config=None，否则 uvicorn 会自己去 dictConfig。"""
    cfg = uvicorn.Config(object(), host="127.0.0.1", port=0, log_config=None, access_log=False)
    assert cfg.log_config is None
