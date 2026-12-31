"""一次性同步三处版本号：version.json / backend __version__ / Android gradle。

用法：
  python tools/bump_version.py 0.7.1
  python tools/bump_version.py 0.7.1 --released-at 2026-12-31

规则（`backend/tests/unit/test_contracts.py` 会强制校验）：
  · version.json 的 version / page / package 名称与地址；
  · backend/app/__init__.py 的 __version__；
  · frontend/android/app/build.gradle 的 versionName 与 versionCode
    （versionCode = major*10000 + minor*100 + patch*10）。

注意：version.json 里的 `package.size/sha256` 与 `android.size/sha256` 是上一套
构建产物的值，**发版时由 `make_release.py` 用真实 zip/APK 重写**。只跑本脚本
不要把 version.json 单独提交/推送（否则客户端会看到新版本号却指向旧包）。
正常发版请直接用 `tools/release_all.py <版本>` 串完整流程。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION_JSON = ROOT / "version.json"
INIT_PY = ROOT / "backend" / "app" / "__init__.py"
GRADLE = ROOT / "frontend" / "android" / "app" / "build.gradle"

GITEE = "https://gitee.com/loker2077/the-passenger"
GITHUB = "https://github.com/LokerTang/the-passenger"


def android_version_code(version: str) -> int:
    """与 gradle versionCode 同口径：major*10000 + minor*100 + patch*10。"""
    major, minor, patch = (int(x) for x in version.split("."))
    return major * 10000 + minor * 100 + patch * 10


def normalize(version: str) -> str:
    version = version.strip().lstrip("v")
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError(f"版本号必须是 x.y.z：{version!r}")
    return version


def _replace_once(pattern: str, repl: str, text: str, label: str) -> str:
    new, count = re.subn(pattern, repl, text, count=1)
    if count != 1:
        raise ValueError(f"没有找到要替换的 {label}（pattern={pattern!r}）")
    return new


def bump(version: str, released_at: str | None = None) -> dict:
    """把三处版本号与 version.json 的版本相关字段同步到 `version`。返回更新摘要。"""
    version = normalize(version)
    code = android_version_code(version)
    day = released_at or time.strftime("%Y-%m-%d")
    tag = f"v{version}"

    init_text = INIT_PY.read_text(encoding="utf-8")
    init_text = _replace_once(
        r'__version__ = "[^"]*"', f'__version__ = "{version}"', init_text, "__version__"
    )
    INIT_PY.write_text(init_text, encoding="utf-8")

    gradle_text = GRADLE.read_text(encoding="utf-8")
    gradle_text = _replace_once(r"versionCode \d+", f"versionCode {code}", gradle_text, "versionCode")
    gradle_text = _replace_once(
        r'versionName "[^"]*"', f'versionName "{version}"', gradle_text, "versionName"
    )
    GRADLE.write_text(gradle_text, encoding="utf-8")

    meta = json.loads(VERSION_JSON.read_text(encoding="utf-8"))
    meta["version"] = version
    meta["released_at"] = day
    meta["page"] = f"{GITEE}/releases/tag/{tag}"
    meta["page_mirrors"] = [f"{GITHUB}/releases/tag/{tag}"]
    pkg = meta.setdefault("package", {})
    pkg["name"] = f"ThePassenger-v{version}-win64.zip"
    pkg["url"] = f"{GITEE}/releases/download/{tag}/{pkg['name']}"
    pkg["mirrors"] = [f"{GITHUB}/releases/download/{tag}/{pkg['name']}"]

    android = meta.get("android")
    if isinstance(android, dict):
        # size/sha256 保留上一版占位，等 make_release --apk 构建后重写
        android["version"] = version
        android["version_code"] = code
        android["name"] = f"ThePassenger-v{version}-android.apk"
        android["url"] = f"{GITEE}/releases/download/{tag}/{android['name']}"
        android["mirrors"] = [f"{GITHUB}/releases/download/{tag}/{android['name']}"]

    VERSION_JSON.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return {"version": version, "version_code": code, "released_at": day}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="同步三处版本号（version.json / __init__.py / build.gradle）")
    ap.add_argument("version", help="新版本号，例如 0.7.1（不要带 v）")
    ap.add_argument("--released-at", default="", help="发布日期 YYYY-MM-DD，默认今天")
    args = ap.parse_args(argv)
    try:
        info = bump(args.version, args.released_at or None)
    except ValueError as exc:
        print(f"✘ {exc}", file=sys.stderr)
        return 1
    print(f"✔ 版本号已同步为 {info['version']}（versionCode {info['version_code']}）")
    print("  · version.json")
    print("  · backend/app/__init__.py")
    print("  · frontend/android/app/build.gradle")
    print("  ⚠ version.json 的 package/android size·sha256 仍是上一版占位，发版请用 tools/release_all.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
