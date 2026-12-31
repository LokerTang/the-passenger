"""桌面 exe 启动冒烟：把打包好的 Windows 安装解压到隔离目录，起 `--serve` 验证能秒开。

守的问题：v0.6.3 / v0.6.4 连续两次「用户下载解压后桌面端打不开」——
一次是大库启动维护卡住服务就绪，一次是浏览器下载标记导致原生窗口失败退回浏览器。
单元测试与网页黑盒都碰不到打包后的 exe，这里用真产物做冒烟：

  1. 取 `release/ThePassenger-v*-win64.zip`（默认最新一份；`--build` 可现场用当前代码打一份）
  2. 解压到临时目录；`LOCALAPPDATA` 指向隔离目录（不动真实用户数据，也不下载离线快照）
  3. 启动 `ThePassenger.exe --serve --port <随机>`，轮询 `/api/health`
  4. 校验 `/api/ready` 车站数 > 0、`/api/runtime` 版本与包名一致
  5. 结束进程并清理临时目录

用法：
  python tools/desktop_smoke.py                          # 冒烟最新 release zip
  python tools/desktop_smoke.py --zip release/xxx.zip
  python tools/desktop_smoke.py --build                  # 先用当前代码 make_release 构建再冒烟
  python tools/desktop_smoke.py --timeout 30 --keep      # 保留临时目录排查

退出码：0 通过；1 启动/接口断言失败；3 没找到 zip 或非 Windows（跳过）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def get_json(url: str, timeout: float = 1.5) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            if r.status == 200:
                return json.loads(r.read().decode("utf-8"))
    except Exception:  # noqa: BLE001
        return None
    return None


def latest_zip() -> Path | None:
    zips = list((ROOT / "release").glob("ThePassenger-v*-win64.zip"))
    if not zips:
        return None
    return max(zips, key=lambda p: p.stat().st_mtime)


def version_from_zip(zip_path: Path) -> str:
    m = re.search(r"ThePassenger-v([\d.]+)-win64\.zip$", zip_path.name)
    return m.group(1) if m else ""


def tail(path: Path, lines: int = 12) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        return "\n".join(text[-lines:])
    except OSError:
        return ""


def smoke(zip_path: Path, timeout: float, keep: bool) -> int:
    expected = version_from_zip(zip_path)
    tmp = Path(tempfile.mkdtemp(prefix="tp-smoke-"))
    proc: subprocess.Popen | None = None
    try:
        app_dir = tmp / "app"
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(app_dir)
        exes = list(app_dir.rglob("ThePassenger.exe"))
        if not exes:
            print(f"✘ 压缩包里没有 ThePassenger.exe：{zip_path}")
            return 1
        exe = exes[0]
        home = tmp / "home"
        (home / "ThePassenger").mkdir(parents=True, exist_ok=True)
        port = free_port()
        out_log = tmp / "stdout.log"
        env = {
            **os.environ,
            "LOCALAPPDATA": str(home),
            "TP_SNAPSHOT_AUTO_DOWNLOAD": "0",
        }
        print(f"冒烟：{zip_path.name} → {exe}")
        print(f"隔离 home：{home}；端口 {port}；期望版本 {expected or '未知'}")
        t0 = time.time()
        with out_log.open("w", encoding="utf-8", errors="replace") as fo:
            proc = subprocess.Popen(
                [str(exe), "--serve", "--port", str(port)],
                env=env,
                stdout=fo,
                stderr=subprocess.STDOUT,
                cwd=str(home),
            )
            ready = False
            while time.time() - t0 < timeout:
                if proc.poll() is not None:
                    break
                if get_json(f"http://127.0.0.1:{port}/api/health", 1.0):
                    ready = True
                    break
                time.sleep(0.25)
            elapsed = time.time() - t0
            if not ready:
                code = proc.poll()
                print(f"✘ 启动失败：{elapsed:.1f}s 内 /api/health 未就绪（进程退出码={code}）")
                log = home / "ThePassenger" / "console.log"
                if log.exists():
                    print("--- console.log ---")
                    print(tail(log))
                if out_log.exists():
                    print("--- stdout ---")
                    print(tail(out_log))
                return 1

            health = get_json(f"http://127.0.0.1:{port}/api/health")
            ready_info = get_json(f"http://127.0.0.1:{port}/api/ready") or {}
            runtime = get_json(f"http://127.0.0.1:{port}/api/runtime") or {}
            stations = int(ready_info.get("stations") or 0)
            version = str(runtime.get("version") or "")
            print(f"  ✔ /api/health 就绪 {elapsed:.2f}s：{health}")
            print(f"  · /api/ready stations={stations}")
            print(f"  · /api/runtime version={version}")
            ok = True
            if health != {"status": "ok"}:
                print(f"  ✘ /api/health 返回异常：{health}")
                ok = False
            if stations <= 0:
                print("  ✘ 车站数据集没加载（stations=0）")
                ok = False
            if expected and version != expected:
                print(f"  ✘ 运行版本 {version} 与包名版本 {expected} 不一致")
                ok = False
            if not ok:
                return 1
            print(f"✓ 桌面 exe 启动冒烟通过（{elapsed:.2f}s）")
            return 0
    finally:
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
        if not keep:
            time.sleep(0.3)
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            print(f"临时目录保留：{tmp}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="桌面 exe 启动冒烟（解压 release zip → --serve → 校验接口）")
    ap.add_argument("--zip", type=Path, help="要冒烟的 zip，默认 release/ 下最新 ThePassenger-v*-win64.zip")
    ap.add_argument("--build", action="store_true", help="先用当前代码 make_release 构建 zip（较慢）")
    ap.add_argument("--timeout", type=float, default=25.0, help="等待 /api/health 秒数（默认 25）")
    ap.add_argument("--keep", action="store_true", help="保留临时解压目录供排查")
    args = ap.parse_args(argv)

    if os.name != "nt":
        print("跳过：桌面 exe 冒烟只在 Windows 上运行")
        return 3

    if args.build:
        version = json.loads((ROOT / "version.json").read_text(encoding="utf-8"))["version"]
        print(f"用当前代码构建 {version} …")
        r = subprocess.run([PY, "tools/make_release.py", version], cwd=str(ROOT))
        if r.returncode != 0:
            print("✘ make_release 构建失败")
            return 1

    zip_path = args.zip
    if zip_path is not None and not zip_path.is_absolute():
        zip_path = ROOT / zip_path
    if zip_path is None:
        zip_path = latest_zip()
    if zip_path is None or not zip_path.exists():
        print("跳过：release/ 下没有 ThePassenger-v*-win64.zip（先构建一份，或加 --build）")
        return 3
    return smoke(zip_path, args.timeout, args.keep)


if __name__ == "__main__":
    raise SystemExit(main())
