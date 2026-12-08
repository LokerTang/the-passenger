"""用户级配置：一个固定在系统目录的小 JSON，只管"数据放哪、要不要更新、离线与否"。

为什么配置和数据分开存：
  数据目录是用户可改的，配置本身必须待在稳定位置，否则用户改完目录，
  下次连"配置"都找不到了。所以配置固定在 %LOCALAPPDATA%\\ThePassenger\\config.json，
  用户挪走的只是数据库那一坨，这里永远只有几 KB。
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path

log = logging.getLogger(__name__)

_lock = threading.Lock()

DEFAULTS: dict = {
    "schema": 1,
    "data_dir": "",           # 空 = 用默认 %LOCALAPPDATA%\ThePassenger
    "auto_update": True,      # 是否接收更新提示
    "offline": False,         # 离线模式：完全不联网，只用本地快照
}


def config_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return Path(base) / "ThePassenger"


def config_path() -> Path:
    return config_dir() / "config.json"


def default_data_dir() -> Path:
    return config_dir()


def load() -> dict:
    with _lock:
        path = config_path()
        if not path.exists():
            return dict(DEFAULTS)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return dict(DEFAULTS)
        merged = dict(DEFAULTS)
        merged.update({k: v for k, v in data.items() if k in DEFAULTS})
        return merged


def save(data: dict) -> None:
    with _lock:
        path = config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)


def apply_to_settings(settings) -> None:
    """把 config.json 里的值写到 Settings（幂等，可多次调用）。"""
    cfg = load()
    data_dir = cfg.get("data_dir") or ""
    if data_dir:
        settings.user_data_dir = Path(data_dir)
        settings.db_path = Path(data_dir) / "passenger.db"
    settings.auto_update = bool(cfg.get("auto_update", True))
    # 环境变量 TP_OFFLINE 是操作者显式指定的（验证、截图、离线演示），优先级高于
    # config.json。之前这里无条件覆盖，导致 TP_OFFLINE=1 被 config.json 的
    # offline:false 抹掉，所谓"离线验证"其实仍在联网打 12306。
    if os.environ.get("TP_OFFLINE") is None:
        settings.offline = bool(cfg.get("offline", False))
