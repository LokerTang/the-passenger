"""跨文件契约：版本号、数据结构版本、发布清单必须互相对得上。

这一类 bug 的共同点是**不报错、只是悄悄不一致**：APK 里的数据和远程清单
不是同一代、导出脚本升了 schema 但前端没跟、版本号改了却漏了 gradle。
历史上已经踩过两次（schema 2→3 没升前端常量、0.3.1 发行说明写了不存在的更新）。

这些断言只看文件，不跑构建，几毫秒完成，但能在提交前把"发不出去"的问题挡住。
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / "backend"
STATIC_DIR = ROOT / "frontend" / "public" / "static-data"
BUNDLE = ROOT / "release" / "mobile-data.json"


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _export_module():
    """导入导出脚本，只为读它的 SCHEMA / 字段清单常量。"""
    scripts = BACKEND / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    spec = importlib.util.spec_from_file_location("export_static_contract", scripts / "export_static.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _frontend_schema() -> int:
    source = (ROOT / "frontend" / "src" / "dataUpdate.ts").read_text(encoding="utf-8")
    hit = re.search(r"export const SUPPORTED_SCHEMA = (\d+)", source)
    assert hit, "前端没有 SUPPORTED_SCHEMA 常量"
    return int(hit.group(1))


def test_export_schema_matches_frontend():
    """导出脚本与前端必须认同一个数据结构版本。

    两边不一致的后果：新 APK 拉到旧结构的包直接拒收（提示"格式不匹配"），
    或者旧 APK 拉到新包、解析不出省份导致分组全变「其他」。
    """
    export_schema = _export_module().SCHEMA
    assert export_schema == _frontend_schema(), (
        f"导出 SCHEMA={export_schema} 与前端 SUPPORTED_SCHEMA={_frontend_schema()} 不一致"
    )


def test_data_manifest_matches_schema():
    manifest = _read_json(ROOT / "mobile-data" / "manifest.json")
    assert manifest["schema"] == _frontend_schema()
    assert manifest["bundle_url"].endswith(".json")
    assert manifest["sha256"] and len(manifest["sha256"]) == 64
    assert manifest["size"] > 0


def test_manifest_requires_no_future_app():
    """数据包的 min_app_version 不能高于当前版本，否则所有用户都装不上。"""
    version = _read_json(ROOT / "version.json")["version"]
    manifest = _read_json(ROOT / "mobile-data" / "manifest.json")

    def parts(v: str) -> tuple[int, ...]:
        return tuple(int(x) for x in v.split("."))

    assert parts(manifest["min_app_version"]) <= parts(version), (
        f"清单要求 app>={manifest['min_app_version']}，当前只有 {version}"
    )


def test_app_version_is_consistent():
    """三处版本号：version.json、后端 __version__、Android build.gradle。"""
    version = _read_json(ROOT / "version.json")["version"]
    source = (BACKEND / "app" / "__init__.py").read_text(encoding="utf-8")
    backend_version = re.search(r'__version__ = "([\d.]+)"', source)
    assert backend_version, "后端没有 __version__"

    gradle = (ROOT / "frontend" / "android" / "app" / "build.gradle").read_text(encoding="utf-8")
    name = re.search(r'versionName "([\d.]+)"', gradle)
    code = re.search(r"versionCode (\d+)", gradle)
    assert name and code, "build.gradle 缺少 versionCode / versionName"

    assert backend_version.group(1) == version, "后端版本号与 version.json 不一致"
    assert name.group(1) == version, "Android versionName 与 version.json 不一致"


def test_android_version_code_formula():
    """versionCode 必须随版本单调递增，否则设备不认新包（会拒绝安装升级）。

    约定：major*10000 + minor*100 + patch*10。这条约定写在这里，
    是为了让"改了版本号但忘了 gradle"变成一个失败的测试，而不是一次装不上。
    """
    version = _read_json(ROOT / "version.json")["version"]
    gradle = (ROOT / "frontend" / "android" / "app" / "build.gradle").read_text(encoding="utf-8")
    code = int(re.search(r"versionCode (\d+)", gradle).group(1))

    major, minor, patch = (int(x) for x in version.split("."))
    expected = major * 10000 + minor * 100 + patch * 10
    assert code == expected, f"versionCode={code}，按 {version} 应为 {expected}"


def test_version_json_android_update_manifest():
    """version.json 必须带 android 块，手机端应用内更新靠它发现并下载新 APK。"""
    meta = _read_json(ROOT / "version.json")
    version = meta["version"]
    android = meta.get("android")
    assert android, "version.json 缺少 android 字段（手机端无法应用内更新）"
    gradle = (ROOT / "frontend" / "android" / "app" / "build.gradle").read_text(encoding="utf-8")
    code = int(re.search(r"versionCode (\d+)", gradle).group(1))
    assert android["version"] == version, "android.version 与 version.json 不一致"
    assert android["version_code"] == code, "android.version_code 与 gradle versionCode 不一致"
    assert android["name"] == f"ThePassenger-v{version}-android.apk"
    assert android["url"].startswith("https://gitee.com/loker2077/the-passenger/releases/download/v")
    assert android["url"].endswith(f"/ThePassenger-v{version}-android.apk")
    assert isinstance(android.get("size"), int) and android["size"] > 0
    assert isinstance(android.get("sha256"), str) and len(android["sha256"]) == 64
    mirrors = android.get("mirrors") or []
    assert any("github.com/LokerTang/the-passenger/releases/download/" in u for u in mirrors)


@pytest.mark.skipif(not STATIC_DIR.exists(), reason="静态数据未导出（export_static.py 产物，不入库）")
def test_static_dir_contract():
    index = _read_json(STATIC_DIR / "index.json")

    assert index["schema"] == _frontend_schema(), "静态包的 schema 与前端不一致"
    assert index["data_version"], "缺少 data_version，客户端无法比较新旧"

    for city in index["cities"]:
        assert city["hours"], f"{city['city']} 没有档位"
        assert set(city["hours"]) <= {1, 2, 3, 4, 5}
        # 省→市分组与拼音搜索依赖这三个字段，缺一个就会退化成「其他」/搜不到
        for key in ("province", "pinyin", "py_initials"):
            assert city.get(key), f"{city['city']} 缺少 {key}"

    total = sum(city["points"] for city in index["cities"])
    assert total > 0
    counted = 0
    for city in index["cities"]:
        doc = _read_json(STATIC_DIR / f"{city['city']}.json")
        for hour in city["hours"]:
            counted += len(doc[str(hour)]["points"])
    assert counted == total, f"index 声明 {total} 个点，实际 {counted} 个"


@pytest.mark.skipif(not BUNDLE.exists(), reason="整包未生成（export_static.py --bundle 产物）")
def test_bundle_matches_manifest():
    """整包与已发布的清单必须是同一次导出，否则手机更新的内容对不上哈希。"""
    manifest = _read_json(ROOT / "mobile-data" / "manifest.json")
    raw = BUNDLE.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    bundle = json.loads(raw.decode("utf-8"))

    assert bundle["schema"] == manifest["schema"]
    assert bundle["data_version"] == manifest["data_version"], (
        "整包与清单版本不一致 —— 先 publish_mobile_data.py 再打 APK"
    )
    assert digest == manifest["sha256"], "整包哈希与清单不一致"
    assert len(raw) == manifest["size"]
    assert len(bundle["cities"]) == manifest["city_count"]


@pytest.mark.skipif(not STATIC_DIR.exists(), reason="静态数据未导出")
def test_home_cities_have_static_data():
    """首页默认城市与快捷城市必须在静态包里。

    0.3.0 的事故就是这样发生的：默认出发地是深圳、快捷城市第一也是深圳，
    而导出队列里恰好没有深圳和北京 —— 应用一装好，默认状态就查不到任何东西。
    这条断言直接盯住"首页能点的城市"和"包里有的城市"两个集合。
    """
    source = (ROOT / "frontend" / "src" / "App.vue").read_text(encoding="utf-8")
    # 默认出发地可能随查询状态机搬到 composables 里
    query_src = (ROOT / "frontend" / "src" / "composables" / "useReachQuery.ts").read_text(
        encoding="utf-8"
    )
    quick = re.search(r"const QUICK = \[([^\]]+)\]", source)
    mobile_src = (
        ROOT / "frontend" / "src" / "components" / "mobile" / "MobileHome.vue"
    ).read_text(encoding="utf-8")
    mobile_quick = re.search(r"const QUICK = \[([^\]]+)\]", mobile_src)
    default = re.search(r"const origin = ref\('([^']+)'\)", source) or re.search(
        r"const origin = ref\('([^']+)'\)", query_src
    )
    assert quick and mobile_quick and default, "找不到 QUICK / 默认出发地"

    desktop_cities = set(re.findall(r"'([^']+)'", quick.group(1)))
    mobile_cities = set(re.findall(r"'([^']+)'", mobile_quick.group(1)))
    assert desktop_cities == mobile_cities, "桌面与移动端快捷城市应保持同一组"
    # 快捷城市两行展示：10 个（5 列 × 2 行），新增邵阳/常州/西安/青岛
    assert len(desktop_cities) == 10, f"快捷城市应为 10 个，实际 {len(desktop_cities)}"
    assert {"邵阳", "常州", "西安", "青岛"} <= desktop_cities

    required = {default.group(1)} | desktop_cities
    index = _read_json(STATIC_DIR / "index.json")
    available = {c["city"] for c in index["cities"]}

    missing = required - available
    assert not missing, f"首页会点到的城市没有离线数据（打开即查不到）：{sorted(missing)}"


def test_tier_hours_match_frontend():
    """后端派生档位必须与前端提供的 1–5 小时档一致，且不超过查询时长上限。

    v16 只扫最高档、其余档位由 `TIER_HOURS` 派生：少一档前端切过去就没数据；
    最高档超过 max_minutes_limit 会被请求校验直接拒绝。
    """
    from app.core.config import Settings
    from app.services import reach_service as rs

    assert rs.TIER_HOURS == (1, 2, 3, 4, 5)
    source = (ROOT / "frontend" / "src" / "components" / "mobile" / "MobileHome.vue").read_text(
        encoding="utf-8"
    )
    hit = re.search(r'v-for="h in \[([^\]]+)\]"', source)
    assert hit, "MobileHome.vue 找不到档位选项"
    frontend_hours = tuple(int(x.strip()) for x in hit.group(1).split(","))
    assert frontend_hours == rs.TIER_HOURS, f"前后端档位不一致：{frontend_hours} vs {rs.TIER_HOURS}"
    assert max(rs.TIER_HOURS) * 60 <= Settings().max_minutes_limit, "最高扫描档位超过时长上限"


def _theme_blocks() -> tuple[set[str], set[str]]:
    css = (ROOT / "frontend" / "src" / "styles.css").read_text(encoding="utf-8")
    light = re.search(r":root\s*\{(.*?)\n\}", css, re.S)
    dark = re.search(r":root\[data-theme='dark'\]\s*\{(.*?)\n\}", css, re.S)
    assert light and dark, "styles.css 缺少 :root 或 :root[data-theme='dark']"
    names = lambda block: set(re.findall(r"(--[\w-]+)\s*:", block.group(1)))  # noqa: E731
    return names(light), names(dark)


def test_dark_theme_covers_every_color_token():
    """深色主题必须覆盖日常主题的全部颜色令牌。

    漏一个的后果不会报错：那块地方在深色下会悄悄用浅色值，比如整页变深之后
    卡片还是米白，或者按钮糊在背景里 —— 只有人肉眼能发现。这条断言把它挡在提交前。
    结构类令牌（圆角、字体）两套共用，不必重复声明。
    """
    light, dark = _theme_blocks()
    shared = {"--radius", "--radius-sm", "--serif", "--sans"}
    missing = (light - shared) - dark
    assert not missing, f"深色主题缺少这些令牌：{sorted(missing)}"
