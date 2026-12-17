"""构建/维护脚本专用的 Settings 装配。

脚本不一定跑在桌面 GUI 里：用户在设置页把数据目录改到别处后，
config.json 里记着新路径，而脚本直接 `Settings()` 只拿到默认目录 ——
于是定时任务/手动导出读写的是另一份旧库，界面怎么都不变。
统一走这里：先读 config.json 的数据目录，再应用调用方显式覆盖的参数。
"""

from __future__ import annotations

from typing import Any

from app.core import appconfig
from app.core.config import Settings


def script_settings(**overrides: Any) -> Settings:
    """构造脚本用 Settings：config.json 提供数据目录，显式参数优先级最高。

    先构造（校验 overrides）→ apply_to_settings 覆盖 user_data_dir/db_path/offline →
    再把 overrides 写回，保证例如「build_snapshot 必须联网」不会被 config 的 offline 抹掉。
    """
    settings = Settings(**overrides)
    appconfig.apply_to_settings(settings)
    for key, value in overrides.items():
        setattr(settings, key, value)
    return settings
