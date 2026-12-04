"""分享图落盘。

为什么图片要绕到后端保存，而不是前端 <a download> 直接下：
  打包后的 WebView2 没有注册下载处理器，`<a download>` 点了没反应（数据 URL 被静默丢弃）。
  后端拿到 base64 解码写入用户"图片"目录，前端再弹提示，用户能看到文件去了哪。
"""

from __future__ import annotations

import base64
import binascii
import os
import subprocess
from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel

from app.core.errors import BadRequest

router = APIRouter(prefix="/api/share", tags=["share"])


def _share_dir() -> Path:
    home = Path.home()
    for cand in ("Pictures", "Downloads"):
        p = home / cand
        if p.exists():
            return p / "高铁旅人"
    return home / "高铁旅人"


class ShareImage(BaseModel):
    image: str
    filename: str = "分享图.png"


@router.post("/image")
async def save_image(payload: ShareImage) -> dict:
    if not payload.image.startswith("data:image/png;base64,"):
        raise BadRequest("只支持 PNG 图片")
    try:
        raw = base64.b64decode(payload.image.split(",", 1)[1], validate=True)
    except (binascii.Error, ValueError):
        raise BadRequest("图片数据损坏")
    if len(raw) > 20 * 1024 * 1024:
        raise BadRequest("图片过大")

    out_dir = _share_dir()
    out_dir.mkdir(parents=True, exist_ok=True)

    # 文件名只取最后一段，去掉可能的路径穿越
    name = Path(payload.filename).name.strip() or "分享图.png"
    if not name.lower().endswith(".png"):
        name += ".png"

    out = out_dir / name
    out.write_bytes(raw)
    return {"ok": True, "path": str(out), "dir": str(out_dir)}


@router.post("/open-folder")
async def open_folder() -> dict:
    out_dir = _share_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        if os.name == "nt":
            os.startfile(str(out_dir))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(out_dir)])
    except OSError:
        raise BadRequest("无法打开文件夹")
    return {"ok": True}
