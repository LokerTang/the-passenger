"""只给 integration/ 目录下的用例打 `integration` 标记（理由见 unit/conftest.py）。"""

from __future__ import annotations

from pathlib import Path

HERE = Path(__file__).resolve().parent


def pytest_collection_modifyitems(items):
    import pytest

    for item in items:
        if HERE in Path(str(getattr(item, "path", item.fspath))).resolve().parents:
            item.add_marker(pytest.mark.integration)
