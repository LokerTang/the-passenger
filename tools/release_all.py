"""一条命令发应用版本：同步版本号 → 体检 → 打 APK → 双源 Release → 重建 PWA。

用法：
  python tools/release_all.py 0.7.1 --notes docs/release-notes-0.7.1.md
  python tools/release_all.py 0.7.1 --skip-check --skip-apk        # 只发桌面 Release
  python tools/release_all.py 0.7.1 --allow-dirty                  # 跳过工作区干净检查
  python tools/release_all.py 0.7.1 --check-blackbox               # 体检带黑盒（更慢）

它替你把原来容易漏的顺序串起来：
  1. `bump_version` 同步三处版本号（version.json / __init__.py / build.gradle）
  2. `tools/check.py --full`（可选 `--check-blackbox`）
  3. Android：`npm run sync:android` + gradlew assembleDebug → 复制 APK 到 release/
  4. `make_release.py --publish`：构建桌面 zip、双源上传、写 version.json、提交 tag、推 main
  5. 用**已发布**的 `release/mobile-data.json` 搭临时 public 目录（**不改**工作目录的
     static-data）重建移动包 `frontend/dist`；APK 那步也用同一个临时目录
     （`make_release` 会把 dist 换成桌面包，所以这一步必须在它之后）

最后一步 PWA 部署（`workbuddy_sites_deploy` 是会话工具，无法从脚本调用）仍需人工触发，
脚本会打印目录与验收命令。发版前请先把功能代码与发行说明 commit 好，工作区保持干净
（脚本默认会拦 dirty，`--allow-dirty` 可跳过）。

环境变量：GITEE_TOKEN / GITHUB_TOKEN（透传给 make_release）。
Android 构建默认用 D:\\tools\\jdk21\\jdk-21.0.2 与 D:\\tools\\android-sdk（本机路径），
已设置 JAVA_HOME / ANDROID_SDK_ROOT 时以环境变量为准。
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
FRONTEND = ROOT / "frontend"

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bump_version  # noqa: E402
from static_sync import (  # noqa: E402
    build_mobile_dist,
    cleanup_publish_public,
    prepare_publish_public,
)

# 定时任务产物经常改而未提交，不算「脏工作区」
DIRTY_ALLOW = {
    "docs/数据覆盖.md",
    "docs/数据覆盖-流水.md",
}


def run(cmd: list[str], cwd: Path = ROOT, env: dict | None = None, label: str = "") -> None:
    exe = cmd[0]
    if os.name == "nt" and not exe.lower().endswith((".exe", ".cmd", ".bat")):
        exe = shutil.which(f"{exe}.cmd") or shutil.which(exe) or exe
    full = [exe, *cmd[1:]]
    print(f"\n$ {label or ' '.join(cmd)}")
    subprocess.run(full, cwd=str(cwd), env=({**os.environ, **env} if env else None), check=True)


def dirty_files() -> list[str]:
    out = subprocess.run(
        ["git", "status", "--porcelain"], cwd=str(ROOT), capture_output=True, text=True
    ).stdout
    rows: list[str] = []
    for line in out.splitlines():
        if not line.strip():
            continue
        path = line[3:].strip().strip('"')
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        if path in DIRTY_ALLOW or path.startswith("release/"):
            continue
        rows.append(line.rstrip())
    return rows


def android_env() -> dict:
    env: dict[str, str] = {}
    # 会话里可能继承了 Java 8（android_env 曾只在缺失时设置，结果 gradle 报
    # 「requires at least JVM runtime version 11」）。本机固定用 jdk21 覆盖。
    jdk = Path(r"D:\tools\jdk21\jdk-21.0.2")
    if jdk.exists():
        env["JAVA_HOME"] = str(jdk)
    sdk = Path(r"D:\tools\android-sdk")
    if sdk.exists() and not os.environ.get("ANDROID_SDK_ROOT"):
        env["ANDROID_SDK_ROOT"] = str(sdk)
    return env


def build_apk(version: str, public_dir: Path | None = None) -> Path:
    env = {"APP_VERSION": version}
    if public_dir is not None:
        env["TP_PUBLIC_DIR"] = str(Path(public_dir).resolve())
    run(["npm", "run", "sync:android"], cwd=FRONTEND, env=env, label="构建移动包并同步 Android")
    android = FRONTEND / "android"
    gradlew = android / ("gradlew.bat" if os.name == "nt" else "gradlew")
    if not gradlew.exists():
        raise SystemExit(f"找不到 gradlew：{gradlew}")
    env = android_env()
    if env:
        print(f"  Android 工具链：{env}")
    run([str(gradlew), "assembleDebug"], cwd=android, env=env, label="gradlew assembleDebug")
    apk = android / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"
    if not apk.exists():
        raise SystemExit(f"APK 未生成：{apk}")
    target = ROOT / "release" / f"ThePassenger-v{version}-android.apk"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(apk, target)
    print(f"  ✔ APK 已复制 {target.relative_to(ROOT)}（{target.stat().st_size} B）")
    return target


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="一条命令发应用版本（桌面 + Android + 重建 PWA）")
    ap.add_argument("version", help="版本号，例如 0.7.1")
    ap.add_argument("--notes", type=Path, help="Release 说明 Markdown，默认 docs/release-notes-<版本>.md")
    ap.add_argument("--host", default="both", choices=["both", "gitee", "github"])
    ap.add_argument("--skip-check", action="store_true", help="跳过 check.py --full")
    ap.add_argument("--check-blackbox", action="store_true", help="体检带上黑盒（--full --blackbox）")
    ap.add_argument("--skip-apk", action="store_true", help="不构建/上传 APK（只发桌面 zip）")
    ap.add_argument("--skip-pwa-build", action="store_true", help="只发应用，不重建 PWA（应急）")
    ap.add_argument("--allow-dirty", action="store_true", help="工作区有未提交改动也继续")
    args = ap.parse_args(argv)

    version = args.version.strip().lstrip("v")
    try:
        argc = bump_version.normalize(version)
    except ValueError as exc:
        print(f"✘ {exc}", file=sys.stderr)
        return 2

    dirty = dirty_files()
    if dirty and not args.allow_dirty:
        print("✘ 工作区有未提交改动，发版 tag 会漏掉它们。先 commit（或 --allow-dirty）：")
        for row in dirty[:20]:
            print("  " + row)
        return 2

    notes = args.notes or (ROOT / "docs" / f"release-notes-{argc}.md")
    if not notes.is_absolute():
        notes = ROOT / notes
    if not notes.exists():
        print(f"⚠ 没有找到发行说明 {notes}（将使用 make_release 默认正文）")
        notes = None

    # 1) 版本号
    print(f"\n=== 1/5 同步版本号 → {argc} ===")
    info = bump_version.bump(argc)
    print(f"  ✔ versionCode {info['version_code']}")

    # 2) 体检
    if not args.skip_check:
        print("\n=== 2/5 发版前体检 ===")
        cmd = ["tools/check.py", "--full"] + (["--blackbox"] if args.check_blackbox else [])
        run([PY, *cmd], label="check.py " + " ".join(cmd[1:]))
    else:
        print("\n=== 2/5 体检跳过（--skip-check） ===")

    # 发布构建用的临时 public 目录：static-data 用「已发布整包」，APK 与 PWA 构建都用它。
    # 不再回填 frontend/public/static-data —— 那会把调度器 build_queue.freshness()
    # 依赖的工作目录打回旧包，造成「看着滞后、库里缓存却是新的」→ 连续 0 请求空转。
    bundle = ROOT / "release" / "mobile-data.json"
    publish_public: Path | None = None
    if not args.skip_apk or not args.skip_pwa_build:
        if bundle.exists():
            publish_public, summary = prepare_publish_public(ROOT, bundle)
            print(
                f"\n  ✔ 构建用 static-data 已对齐已发布数据 {summary['data_version']}"
                f"（{summary['city_count']} 城 / {summary['points']} 点，只写临时 public 目录）"
            )
        else:
            print("\n  ⚠ 缺 release/mobile-data.json，构建沿用现有 static-data")

    try:
        # 3) APK
        apk: Path | None = None
        if not args.skip_apk:
            print("\n=== 3/5 构建 Android APK ===")
            apk = build_apk(argc, public_dir=publish_public)
        else:
            print("\n=== 3/5 APK 跳过（--skip-apk） ===")

        # 4) 桌面 Release（内部会 vite build 把 dist 换成桌面包）
        print("\n=== 4/5 构建桌面包并双源发布 ===")
        cmd = [PY, "tools/make_release.py", argc, "--publish", "--host", args.host]
        if apk is not None:
            cmd += ["--apk", str(apk)]
        if notes is not None:
            cmd += ["--notes", str(notes)]
        run(cmd, label="make_release.py " + argc + " --publish")

        # 5) 重建 PWA（dist 此刻是桌面包，必须重打移动包）
        if not args.skip_pwa_build:
            print("\n=== 5/5 用已发布数据重建 PWA ===")
            dist = build_mobile_dist(ROOT, argc, public_dir=publish_public)
            meta = dist / "build-meta.json"
            print(f"  ✔ 移动包已构建：{dist}")
            if meta.exists():
                print("  build-meta：" + meta.read_text(encoding="utf-8").strip())
            print("\n下一步（人工）：")
            print("  1. 用 workbuddy_sites_deploy 部署 frontend/dist（domainPrefix=rail-weekend-trip，language=static）")
            print('  2. node tools/pwa_check.mjs --url "https://rail-weekend-trip.app.workbuddy.host/?sharecode=6JPC4PQOCU"')
            print("  3. git status 确认工作区只剩未提交的文档/产物，双端 main 一致")
        else:
            print("\n=== 5/5 PWA 构建跳过（--skip-pwa-build） ===")

        print(f"\n✔ 应用版本 v{argc} 已发布；PWA 还需按上面提示部署并验收。")
        return 0
    finally:
        cleanup_publish_public(ROOT, publish_public)


if __name__ == "__main__":
    raise SystemExit(main())
