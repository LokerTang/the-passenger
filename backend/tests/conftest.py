"""测试根 conftest：路径装配 + 全局约定。

目录约定（2026-12 起）：
  unit/         纯逻辑与仓储层，毫秒级，零网络零子进程 —— 改完代码先跑这一层
  integration/  起进程、读真实数据、跑整条搜索链路 —— 提交前跑
  fixtures/     线上真实响应的样本，解析器回归用

pip 安装的包不走这里；`app` 来自 backend/，`helpers` 来自 backend/tests/。
"""

from __future__ import annotations

import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent
BACKEND = TESTS.parent

# 让 `import app...`（backend 根）和 `from helpers import ...`（tests 根）
# 在 unit/ 与 integration/ 里都能工作，不依赖 pytest 的 rootdir 推断。
for path in (BACKEND, TESTS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

FIXTURES = TESTS / "fixtures"
