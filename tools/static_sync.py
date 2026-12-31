"""静态数据目录与移动端构建的共用小工具（release_all / publish_data 共用）。

背景：`frontend/public/static-data` 会被每小时定时任务 `export_static.py` 刷新到
**未发布**的新数据版本。直接构建 PWA/APK 会把未发布数据烤进去；所以发布前统一
用已发布的整包 `release/mobile-data.json` 回填 static-data，再构建。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path


def _npm() -> str:
    exe = shutil.which("npm.cmd") or shutil.which("npm")
    if not exe:
        raise RuntimeError("找不到 npm（先安装 Node.js）")
    return exe


def materialize_static_data(root: Path, bundle_path: Path) -> dict:
    """用整包 `bundle_path` 重写 `frontend/public/static-data`，返回覆盖摘要。

    会清掉目录里旧的 `*.json`（含未发布数据），保证构建产物与已发布版本一致。
    """
    bundle_path = Path(bundle_path)
    if not bundle_path.exists():
        raise FileNotFoundError(f"整包不存在：{bundle_path}")
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    out = Path(root) / "frontend" / "public" / "static-data"
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.json"):
        old.unlink()
    (out / "index.json").write_text(
        json.dumps(bundle["index"], ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    for city, payload in bundle["cities"].items():
        (out / f"{city}.json").write_text(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )
    index = bundle["index"]
    return {
        "data_version": index.get("data_version"),
        "city_count": len(bundle["cities"]),
        "points": sum(c.get("points", 0) for c in index.get("cities", [])),
    }


def build_mobile_dist(root: Path, version: str) -> Path:
    """清掉旧 dist 后构建移动静态包（PWA），返回 dist 路径。"""
    root = Path(root)
    frontend = root / "frontend"
    dist = frontend / "dist"
    shutil.rmtree(dist, ignore_errors=True)
    env = {**os.environ, "APP_VERSION": version}
    subprocess.run([_npm(), "run", "build:mobile"], cwd=str(frontend), env=env, check=True)
    return dist
