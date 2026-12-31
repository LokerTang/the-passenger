"""集中配置：全部来自环境变量，启动时校验，缺失/非法直接 fail-fast。"""

from __future__ import annotations

import os
import sys
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def app_root() -> Path:
    """打包成 exe 后资源根目录是 _MEIPASS，开发态是 backend/。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[2]


def user_data_dir() -> Path:
    """可写的用户数据目录（SQLite、缓存、日志）。"""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = Path(base) / "ThePassenger"
    path.mkdir(parents=True, exist_ok=True)
    return path


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TP_", env_file=".env", extra="ignore")

    # 服务
    host: str = "127.0.0.1"
    port: int = 0  # 0 = 自动挑选空闲端口
    log_level: str = "INFO"

    # 抓取节流（核心安全参数，宁慢勿封）
    rate_per_sec: float = Field(default=0.8, ge=0.1, le=10.0)
    max_concurrency: int = Field(default=2, ge=1, le=8)
    request_timeout: float = Field(default=18.0, ge=5.0, le=60.0)
    max_retries: int = Field(default=3, ge=0, le=6)
    cooldown_seconds: int = Field(default=1800, ge=60)
    # 占空比：每 burst_size 次请求主动休息 pause_seconds 秒
    burst_size: int = Field(default=25, ge=5, le=500)
    pause_seconds: int = Field(default=25, ge=0, le=300)
    # 命中拦截后先长睡重试，连续 block_retries 次才熔断
    block_retries: int = Field(default=1, ge=0, le=3)
    block_cooldown_seconds: int = Field(default=30, ge=10, le=900)
    # 单次运行最多发多少个请求（0 = 不限）。冷启动构建用它做"跑一轮歇一会儿"的节拍器
    max_requests_per_run: int = Field(default=0, ge=0, le=100000)

    # 查询
    # 单次查询最多发多少条线路请求（按距离由近到远取），是"首次查询耗时"的硬上限
    max_pairs: int = Field(default=400, ge=40, le=2000)
    distance_factor: float = Field(default=1.3, ge=1.0, le=2.0)
    avg_speed_kmh: float = Field(default=210.0, ge=120.0, le=400.0)
    cache_ttl_minutes: int = Field(default=120, ge=5, le=1440)
    # 时刻表跨日复用窗口：时刻表大体稳定，没必要每天把整城重抓一遍。
    # 但原值 30 天太宽 —— 默认查询日期是「明天」，30 天窗口意味着用户查到的
    # 可能是上个月的时刻表（实测导出 reference_date 停在 12-07、而当天是 12-14）。
    # 收到 7 天：既保住「不天天重抓」的省请求，又不至于把调图/临客/停运藏起来。
    cache_reuse_days: int = Field(default=7, ge=0, le=120)
    # 低产方向剪枝：查过但确认「没有直达车」的空响应，复用窗口放长到这么多天，
    # 不用每 3–7 天把同一批空方向重抓一遍（快照库实测 29.9% 线路是空响应）。
    # 只在 cache_reuse_days 找不到任何数据后作为第二层兜底；窗口内若出现更近的
    # 非空结果仍优先使用，过期后照常重抓验证。0 = 不延长。
    empty_reuse_days: int = Field(default=14, ge=0, le=120)
    # 空响应复用 TTL 阶梯：首次确认只复用 4 天、第二次 7 天、连续三次及以上才到
    # empty_reuse_days（14 天），避免新出现空结果的方向被一口气藏 14 天。
    empty_reuse_first_days: int = Field(default=4, ge=0, le=120)
    empty_reuse_second_days: int = Field(default=7, ge=0, le=120)
    # 低产方向复验：超过 empty_probe_days 未确认的空方向，每轮最多抽
    # empty_probe_budget 条（按上次抓取最旧优先）重新联网，用来发现新开直达车。
    empty_probe_days: int = Field(default=7, ge=0, le=120)
    empty_probe_budget: int = Field(default=3, ge=0, le=50)
    # 交互查询的旧缓存兜底（仅桌面/在线查询；快照构建与导出显式设为 0，仍会重抓）：
    # 7 天内找不到缓存时，同一对线路只要在这么多天内查过就复用最新一条（标记参考日期），
    # 而不是为了 20~200 对旧线路现场整城联网 —— 实测新装桌面查深圳「明天」会触发
    # 46 对现场抓取、约 2~4 分钟并容易撞 12306 风控；远期日期（元旦等）更会 200+ 全冷抓。
    stale_fallback_days: int = Field(default=45, ge=0, le=365)
    # 本地库清理（v0.7.1 起改为「按代清理」）：不按系统日期删，只在同组出现更新
    # 数据时删旧代；从未更新过的老数据永远保留。详见 docs/本地缓存清理-详细设计.md。
    cache_gc_enabled: bool = True
    od_keep_generations: int = Field(default=1, ge=0, le=5)
    reach_keep_generations: int = Field(default=1, ge=0, le=5)
    gc_batch_size: int = Field(default=500, ge=50, le=5000)
    # 旧字段保留仅为兼容（已不参与自动清理；purge_expired / enforce_size_limit 也不再由启动流程调用）
    cache_retain_days: int = Field(default=21, ge=1, le=365)
    cache_max_mb: int = Field(default=1024, ge=50, le=8000)
    # 支持的查询时长上限：界面只到 5 小时，后端不再接受更长的请求（也少跑数据）
    max_minutes_limit: int = Field(default=300, ge=60, le=720)

    # 路径
    data_dir: Path = Field(default_factory=lambda: app_root() / "data")
    db_path: Path = Field(default_factory=lambda: user_data_dir() / "passenger.db")
    user_data_dir: Path = Field(default_factory=user_data_dir)
    # 更新清单（仓库里的 version.json，raw 地址可直读）
    update_manifest_url: str = Field(default="")
    # 首次运行离线快照清单（默认多源：Gitee 固定 Release 附件 / GitHub / raw 兜底）
    snapshot_manifest_url: str = Field(default="")
    # 首次运行或本地还没导入过快照时，后台自动下载（自动化/测试可设 TP_SNAPSHOT_AUTO_DOWNLOAD=0）
    snapshot_auto_download: bool = True
    # 用户开关（运行时由 appconfig.json 覆盖）
    auto_update: bool = True
    offline: bool = False

    @field_validator("log_level")
    @classmethod
    def _upper(cls, v: str) -> str:
        v = v.upper()
        if v not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
            raise ValueError("log_level 必须是 DEBUG/INFO/WARNING/ERROR")
        return v

    @field_validator("data_dir")
    @classmethod
    def _data_dir_exists(cls, v: Path) -> Path:
        if not (v / "stations.csv").exists():
            raise ValueError(
                f"缺少车站数据集：{v / 'stations.csv'}。"
                "请先运行 backend/scripts/build_station_dataset.py"
            )
        return v


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
