"""结构化 JSON 日志：每条日志带 request_id / task_id，便于用户反馈问题时定位。

注意一个 Windows 上很容易踩的坑：PyInstaller 用 `console=False` 打包后，
**双击启动时 sys.stdout / sys.stderr 都是 None**。任何往标准输出写日志的库
（uvicorn 的默认 logging 配置就要调 sys.stdout.isatty()）都会当场崩。
所以这里统一兜底：没有控制台就把日志写到文件。
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from contextvars import ContextVar
from pathlib import Path
from typing import Any

request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")

_SKIP_KEYS = {"password", "token", "cookie", "authorization", "secret"}


def log_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = Path(base) / "ThePassenger"
    path.mkdir(parents=True, exist_ok=True)
    return path


def ensure_console_streams() -> None:
    """无控制台环境下把 stdout/stderr 指到日志文件，避免第三方库 .isatty() 崩掉。"""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        stream = open(log_dir() / "console.log", "a", encoding="utf-8", buffering=1)
    except OSError:
        stream = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = stream  # type: ignore[assignment]
    if sys.stderr is None:
        sys.stderr = stream  # type: ignore[assignment]
    # Python 3.13 起 logging 也会读 sys.__stdout__，一并补上
    if getattr(sys, "__stdout__", None) is None:
        sys.__stdout__ = sys.stdout  # type: ignore[attr-defined]
    if getattr(sys, "__stderr__", None) is None:
        sys.__stderr__ = sys.stderr  # type: ignore[attr-defined]


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(record.created)),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": request_id_ctx.get(),
        }
        extra = getattr(record, "data", None)
        if isinstance(extra, dict):
            payload.update({k: v for k, v in extra.items() if k.lower() not in _SKIP_KEYS})
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(level: str = "INFO") -> None:
    ensure_console_streams()
    root = logging.getLogger()
    root.handlers.clear()
    stream = sys.stderr or sys.stdout
    handler: logging.Handler
    if stream is None:
        handler = logging.FileHandler(log_dir() / "app.log", encoding="utf-8")
    else:
        handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    root.setLevel(level.upper())
    for noisy in ("httpx", "httpcore", "uvicorn.access", "uvicorn.error"):
        logging.getLogger(noisy).setLevel("WARNING")


def log_event(logger: logging.Logger, msg: str, **data: Any) -> None:
    logger.info(msg, extra={"data": data})
