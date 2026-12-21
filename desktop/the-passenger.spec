# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：产出单目录版 ThePassenger.exe。

关键点：
  * 前端构建产物作为 web/ 一起打包，运行时由 FastAPI 直接托管（同源，无 CORS）
  * 车站数据集放 data/，运行时只读
  * 冷启动快照 snapshot.db 不再打进安装包（约 63MB 压缩后数据）：首次启动由
    SnapshotService 按清单联网下载并校验导入，安装包因此从 ~99MB 降到 ~22MB
  * uvicorn 的动态导入需要显式列进 hiddenimports，否则打包后启动即崩
"""

from pathlib import Path

SPECDIR = Path(SPECPATH)  # desktop/
ROOT = SPECDIR.parent
BACKEND = ROOT / "backend"
DATA = BACKEND / "data"
WEB = ROOT / "frontend" / "dist"

datas = [
    (str(DATA / "stations.csv"), "data"),
    (str(DATA / "regions.json"), "data"),
    (str(DATA / "overrides.csv"), "data"),
    (str(WEB), "web"),
]

hiddenimports = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
]

a = Analysis(
    [str(SPECDIR / "launcher.py")],
    pathex=[str(BACKEND)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "PIL", "pytest"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ThePassenger",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(SPECDIR / "icon.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="ThePassenger",
)
