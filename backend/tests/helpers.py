"""测试公共设施：数据目录、服务装配、断言助手。

放在 `backend/tests/` 下，由该目录的 conftest.py 加进 sys.path，
`unit/` 与 `integration/` 都能直接 `from helpers import ...`。

为什么要单独一个模块而不是每个测试各写一份：装配 `Settings + StationRepo +
CacheRepo + ReachService` 这四件套的写法已经在 10 多个文件里重复过一遍，
抄错一个默认值（比如忘了 `offline=True`）就会写出一个"看起来在测离线、
其实在联网"的假测试。
"""

from __future__ import annotations

import json
import json
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.crawler.client import TwelveClient
from app.repos.cache_repo import CacheRepo
from app.repos.station_repo import get_station_repo
from app.services.reach_service import ReachService

TESTS = Path(__file__).resolve().parent
BACKEND = TESTS.parent
DATA = BACKEND / "data"
FIXTURES = TESTS / "fixtures"


def load_sample() -> dict:
    """线上真实响应的样本（left_ticket_sample.json），解析器回归用。"""
    return json.loads((FIXTURES / "left_ticket_sample.json").read_text(encoding="utf-8"))


def load_sample() -> dict:
    """线上真实响应的样本（left_ticket_sample.json），解析器回归用。"""
    return json.loads((FIXTURES / "left_ticket_sample.json").read_text(encoding="utf-8"))


def make_settings(**overrides: Any) -> Settings:
    """测试用配置：高速率 + 单并发，真实站点数据。

    速率调高只为让假客户端跑得快；测试永远不会真的发请求（离线或打桩）。
    """
    base: dict[str, Any] = dict(rate_per_sec=10.0, max_concurrency=1, data_dir=DATA)
    base.update(overrides)
    return Settings(**base)


def make_service(
    tmp_path: Path, db_name: str = "test.db", **overrides: Any
) -> tuple[Any, CacheRepo, ReachService]:
    """装配一套「仓储 + 缓存 + 服务」，缓存落在 tmp_path 里，用完即弃。"""
    settings = make_settings(**overrides)
    repo = get_station_repo(settings.data_dir)
    cache = CacheRepo(tmp_path / db_name)
    service = ReachService(settings, repo, cache, TwelveClient(settings))
    return repo, cache, service


async def noop_emit(_event: dict) -> None:
    """丢弃进度事件的 emit 实现。"""
    return None


def station_pairs(service: ReachService, origin_code: str, *dest_codes: str):
    """把编码拼成 `_build_pairs` / `_fetch_all` 需要的线路元组。"""
    origin = service.repo.get(origin_code)
    assert origin is not None, f"找不到出发站 {origin_code}"
    out = []
    for code in dest_codes:
        dest = service.repo.get(code)
        assert dest is not None, f"找不到到达站 {code}"
        out.append((origin, dest, 10.0))
    return out
