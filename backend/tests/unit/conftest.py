"""只给 unit/ 目录下的用例打 `unit` 标记。

注意这个 hook 是**全局**的：收到的 items 包含整个 tests 目录的用例。
必须按路径过滤，否则会把 integration 的用例也标成 unit，
`-m unit` 就不再是"快的那一层"，筛选等于失效（踩过一次）。
"""

from __future__ import annotations

from pathlib import Path

HERE = Path(__file__).resolve().parent


def pytest_collection_modifyitems(items):
    import pytest

    for item in items:
        if HERE in Path(str(getattr(item, "path", item.fspath))).resolve().parents:
            item.add_marker(pytest.mark.unit)
