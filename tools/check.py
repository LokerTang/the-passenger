"""一条命令跑完该跑的检查。改完任何数据层代码，先跑这个。

用法：
  python tools/check.py                 # 默认：后端单元测试 + 前端数据层测试（约 15 秒）
  python tools/check.py --full          # 再加集成测试 + 静态包体检（提交前/发版前）
  python tools/check.py --full --blackbox
                                        # 发版前：再加黑盒体检（真构建 + 无头浏览器）、
                                        # 网页 PWA 跨域下载 E2E 与桌面 exe 启动冒烟
                                        # （约 1 分钟；见 docs/黑盒测试.md）
  python tools/check.py --backend       # 只跑后端
  python tools/check.py --frontend      # 只跑前端
  python tools/check.py --full --db "$LOCALAPPDATA/ThePassenger/passenger.db"
                                        # 额外把静态包与线上缓存逐站比对

为什么要有这个入口：以前每轮排查都是手写一堆一次性脚本（查单调性、查缓存键、
查代表站），跑完就丢，下次遇到同样问题再写一遍。这些口径现在都在
backend/tests/unit 里；这条命令把它们和前端测试串成一次执行。

退出码：0 全绿；1 有失败。CI 与 git hook 都可以直接接。
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
IS_WIN = os.name == "nt"


class Step:
    def __init__(self, name: str, cmd: list[str], cwd: Path | None = None, skip: str | None = None):
        self.name = name
        self.cmd = cmd
        self.cwd = cwd or ROOT
        self.skip = skip
        self.seconds = 0.0
        self.returncode = 0
        self.output = ""


def _run(step: Step) -> None:
    started = time.perf_counter()
    # 每次给 pytest 一个全新的临时根。
    #
    # 它的默认行为是「保留最近 3 次运行，第 4 次开始时把最老那次的目录整个删掉」——
    # 一次集成测试的临时目录上百个文件，在 WorkBuddy 沙箱里批量删除会被拦，
    # 于是集成测试稳定出现假失败（0.3.3 与 0.4.0 两次发版都是被这个卡住的）。
    # 换一个空的临时根，就没有「老目录」可删，行为也就确定了：正常环境里跑完即清，
    # 清不掉（被拦）也不影响结果 —— 反正只是临时目录。
    tmproot = Path(tempfile.mkdtemp(prefix="tp-pytest-"))
    env = dict(os.environ, PYTEST_DEBUG_TEMPROOT=str(tmproot))
    try:
        proc = subprocess.run(
            step.cmd,
            cwd=str(step.cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        step.output = (proc.stdout or "") + (proc.stderr or "")
        step.returncode = proc.returncode
    except FileNotFoundError as exc:
        step.output = f"命令不存在：{exc}"
        step.returncode = 127
    finally:
        shutil.rmtree(tmproot, ignore_errors=True)
    step.seconds = time.perf_counter() - started


def _tail(text: str, lines: int = 12) -> str:
    rows = [r for r in text.strip().splitlines() if r.strip()]
    return "\n".join(rows[-lines:])


def main() -> int:
    ap = argparse.ArgumentParser(description="跑后端单元测试 / 前端数据层测试")
    ap.add_argument("--full", action="store_true", help="加上集成测试与静态包体检")
    ap.add_argument(
        "--blackbox",
        action="store_true",
        help="单测后用真构建 + 无头浏览器跑一遍黑盒体检（隐含 --full）",
    )
    ap.add_argument("--backend", action="store_true", help="只跑后端")
    ap.add_argument("--frontend", action="store_true", help="只跑前端")
    ap.add_argument("--db", default="", help="静态包体检时比对的后端缓存库")
    args = ap.parse_args()

    only_backend = args.backend and not args.frontend
    only_frontend = args.frontend and not args.backend
    if args.blackbox:
        args.full = True

    steps: list[Step] = []

    if not only_frontend:
        steps.append(
            Step(
                "后端单元测试",
                [PY, "-m", "pytest", "backend/tests/unit", "-q"],
            )
        )
    if args.full and not only_frontend:
        steps.append(Step("后端集成测试", [PY, "-m", "pytest", "backend/tests/integration", "-q"]))

    frontend = ROOT / "frontend"
    npm = shutil.which("npm")
    node_missing = shutil.which("node") is None or npm is None or not (frontend / "node_modules").exists()
    if not only_backend:
        steps.append(
            Step(
                "前端数据层测试",
                # Windows 上 npm 是 npm.CMD，必须用 which 解析出的完整路径，
                # 直接传 "npm" 会 FileNotFoundError（且很容易被当成"环境没装"）
                [npm or "npm", "run", "test:data"],
                cwd=frontend,
                skip="没装 node / node_modules（先在 frontend 里 npm install）" if node_missing else None,
            )
        )

    if args.full and not only_frontend:
        audit_cmd = [PY, "tools/audit_static.py"]
        if args.db:
            audit_cmd += ["--db", args.db]
        steps.append(
            Step(
                "静态包体检",
                audit_cmd,
                skip="静态数据未导出（export_static.py 产物）"
                if not (frontend / "public" / "static-data" / "index.json").exists()
                else None,
            )
        )

    if args.blackbox:
        node = shutil.which("node")
        steps.append(
            Step(
                "黑盒体检",
                [node or "node", "tools/blackbox_check.mjs"],
                skip="没装 node（黑盒体检需要 node + Edge）" if node is None else None,
            )
        )
        steps.append(
            Step(
                "网页 PWA 跨域下载 E2E",
                [node or "node", "tools/e2e_pwa_download.mjs"],
                skip=(
                    "没装 node（需要 node + Edge + 联网访问 Gitee API）"
                    if node is None
                    else None
                ),
            )
        )
        has_release_zip = any((ROOT / "release").glob("ThePassenger-v*-win64.zip"))
        smoke_skip = None
        if not IS_WIN:
            smoke_skip = "桌面 exe 启动冒烟只在 Windows 上运行"
        elif not has_release_zip:
            smoke_skip = "release/ 下没有 ThePassenger-v*-win64.zip（先构建或跑 make_release）"
        steps.append(
            Step(
                "桌面 exe 启动冒烟",
                [PY, "tools/desktop_smoke.py"],
                skip=smoke_skip,
            )
        )

    print("=" * 62)
    failures = 0
    for step in steps:
        if step.skip:
            print(f"[跳过] {step.name} —— {step.skip}")
            continue
        _run(step)
        mark = "通过" if step.returncode == 0 else "失败"
        print(f"[{mark}] {step.name}  {step.seconds:.1f}s")
        if step.returncode != 0:
            failures += 1
            print(_tail(step.output, 20))
            print("-" * 62)

    total = sum(s.seconds for s in steps if not s.skip)
    print("=" * 62)
    if failures:
        print(f"{failures} 项失败，总耗时 {total:.1f}s")
        return 1
    print(f"全部通过，总耗时 {total:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
