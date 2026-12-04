"""打发布包：构建前端与 exe → 压 zip → 生成 version.json（含 SHA256）。

用法：
  python tools/make_release.py 0.2.0

产物：
  release/ThePassenger-v0.2.0-win64.zip
  version.json（提交进仓库，客户端靠它判断有没有新版本）
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
REPO = "loker2077/the-passenger"


def run(cmd: list[str], cwd: Path) -> None:
    # Windows 上 npx 是 npx.cmd，直接调会报「找不到指定的文件」
    exe = cmd[0]
    if sys.platform == "win32" and not exe.lower().endswith((".exe", ".cmd", ".bat")):
        exe = shutil.which(f"{exe}.cmd") or shutil.which(exe) or exe
    cmd = [exe, *cmd[1:]]
    print("$", " ".join(cmd[-3:]))
    subprocess.run(cmd, cwd=str(cwd), check=True)


def sha256_of(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest(), path.stat().st_size


def main() -> None:
    if len(sys.argv) < 2:
        print("用法: python tools/make_release.py <版本号>  例如 0.2.0")
        raise SystemExit(2)
    version = sys.argv[1].lstrip("v")

    # 1) 版本号写进代码，窗口标题和 /api/update/check 都用它
    init = ROOT / "backend" / "app" / "__init__.py"
    text = init.read_text(encoding="utf-8")
    lines = [ln for ln in text.splitlines() if not ln.startswith("__version__")]
    lines.append(f'__version__ = "{version}"')
    init.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # 2) 构建
    run(["npx", "vite", "build"], ROOT / "frontend")
    out = ROOT / "release_out"
    if out.exists():
        shutil.rmtree(out)
    run(
        [str(PY), "-m", "PyInstaller", "desktop/the-passenger.spec", "--noconfirm",
         "--distpath", str(out), "--workpath", str(ROOT / "build_release")],
        ROOT,
    )

    # 3) 打包
    name = f"ThePassenger-v{version}-win64"
    zip_path = ROOT / "release" / f"{name}.zip"
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    if zip_path.exists():
        zip_path.unlink()
    shutil.make_archive(str(zip_path.with_suffix("")), "zip", str(out), "ThePassenger")
    digest, size = sha256_of(zip_path)

    # 4) 清单
    meta = {
        "version": version,
        "released_at": time.strftime("%Y-%m-%d"),
        "notes": [],
        "page": f"https://gitee.com/{REPO}/releases/tag/v{version}",
        "package": {
            "name": zip_path.name,
            "url": f"https://gitee.com/{REPO}/releases/download/v{version}/{zip_path.name}",
            "size": size,
            "sha256": digest,
        },
    }
    (ROOT / "version.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print()
    print(f"✔ {zip_path}  {size / 1024 / 1024:.1f} MB")
    print(f"✔ sha256 {digest}")
    print("✔ version.json 已更新")
    print()
    print("下一步：")
    print(f"  1. git commit && git push")
    print(f"  2. 在 Gitee 建 tag v{version} 的 Release，把 zip 拖上去")
    print(f"  3. 确认下载地址可访问：{meta['package']['url']}")


if __name__ == "__main__":
    main()
