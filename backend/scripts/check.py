"""一键检查：后端测试 + 前端构建。

CI 与本地都用同一个入口，避免"本地过了、流水线挂了"的两套标准。
不依赖任何 CI 厂商的约定，GitHub Actions / Gitee Go / 本地手动都能直接调。

用法：
  python backend/scripts/check.py              # 只跑后端测试
  python backend/scripts/check.py --frontend   # 再构建前端
  python backend/scripts/check.py --frontend --install   # 前端先 npm ci
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
FRONTEND = ROOT / "frontend"


def run(cmd: list[str], cwd: Path) -> int:
    print(f"\n$ {' '.join(cmd)}  (cwd={cwd})", flush=True)
    proc = subprocess.run(cmd, cwd=str(cwd))
    return proc.returncode


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--frontend", action="store_true", help="同时构建前端")
    ap.add_argument("--install", action="store_true", help="构建前端前先 npm ci")
    args = ap.parse_args()

    failed: list[str] = []

    if run([sys.executable, "-m", "pytest", "-q"], BACKEND) != 0:
        failed.append("backend pytest")

    if args.frontend:
        npm = shutil.which("npm")
        if not npm:
            print("跳过前端：未找到 npm")
        else:
            if args.install and run([npm, "ci", "--no-audit", "--no-fund"], FRONTEND) != 0:
                failed.append("npm ci")
            else:
                if run([npm, "run", "build"], FRONTEND) != 0:
                    failed.append("frontend build")

    print("\n" + "=" * 40)
    if failed:
        print("失败：", ", ".join(failed))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
