"""生成一张「发给朋友」的分享卡（二维码 + 三步说明）。

为什么需要：分享链接带着 `?sharecode=`，二十多个字符，群里念不出来、手打容易错。
一张二维码比一串链接好用得多 —— 微信里长按识别就能打开，截图发群也清楚。

用法：
  python tools/make_share_card.py                       # 用默认链接
  python tools/make_share_card.py --url "https://…/?sharecode=…"
  python tools/make_share_card.py --out docs/share-card.png

产物：
  docs/share-card.png   900×1200 竖版，微信里直接发
  docs/qr-link.png      600×600 纯二维码，用于别处贴图

注意：**链接变了要重跑**（换域名、重新发布都算）。图里没有印长链接 ——
印出来既难看又容易抄错，二维码本身携带全部信息。
"""

from __future__ import annotations

import argparse
from pathlib import Path

import qrcode
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
FONT_REG = "C:/Windows/Fonts/msyh.ttc"
FONT_BOLD = "C:/Windows/Fonts/msyhbd.ttc"

PAPER = (238, 236, 229)
INK = (21, 28, 25)
MUTED = (107, 114, 106)
ACCENT = (161, 59, 35)
CONTROL = (39, 71, 60)
LINE = (219, 215, 202)


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_BOLD if bold else FONT_REG, size)


def make_qr(url: str, box: int) -> Image.Image:
    qr = qrcode.QRCode(version=None, box_size=10, border=0, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color=INK, back_color="white").convert("RGB")
    return img.resize((box, box), Image.LANCZOS)


def rounded(im: Image.Image, radius: int) -> Image.Image:
    mask = Image.new("L", im.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, im.size[0] - 1, im.size[1] - 1), radius, fill=255)
    out = Image.new("RGB", im.size, PAPER)
    out.paste(im, (0, 0), mask)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--url",
        default="https://rail-weekend-trip.app.workbuddy.host/?sharecode=6JPC4PQOCU",
        help="分享链接（必须带 sharecode，否则打开是 403）",
    )
    ap.add_argument("--out", default=str(ROOT / "docs" / "share-card.png"))
    args = ap.parse_args()

    W, H = 900, 1200
    card = Image.new("RGB", (W, H), PAPER)
    d = ImageDraw.Draw(card)

    # 顶部：图标 + 名字 + 一句话
    icon = Image.open(ROOT / "frontend" / "public" / "icons" / "icon-192.png").convert("RGB")
    icon = rounded(icon.resize((96, 96), Image.LANCZOS), 22)
    card.paste(icon, (60, 64))
    # 图标自带奶油底（#f6f1e7），比卡片底色亮一点，不描边会像一块没对齐的白斑
    d.rounded_rectangle((60, 64, 155, 159), 22, outline=LINE, width=1)
    d.text((180, 62), "高铁旅人", font=font(42, True), fill=INK)
    d.text((180, 120), "选一个出发城市，看这个周末能去哪儿", font=font(23), fill=MUTED)
    d.line((60, 196, W - 60, 196), fill=LINE, width=1)

    # 二维码：白底 + 细描边，四周留出安静区
    qr_box = 520
    qr = make_qr(args.url, qr_box)
    plate = 24
    px = (W - qr_box - plate * 2) // 2
    py = 236
    d.rounded_rectangle(
        (px, py, px + qr_box + plate * 2, py + qr_box + plate * 2), 14, fill="white", outline=LINE, width=2
    )
    card.paste(qr, (px + plate, py + plate))

    d.text((W // 2, py + qr_box + plate * 2 + 34), "扫码打开 · 链接里已带分享码", font=font(21), fill=MUTED, anchor="ma")

    # 三步：iOS 必须是「在浏览器中打开」，微信内置浏览器加不到桌面
    steps = [
        ("1", "微信里点右上角 …，选「在浏览器中打开」"),
        ("2", "Safari 底部点分享 ↑，选「添加到主屏幕」"),
        ("3", "之后从图标进，全屏运行，断网也能查"),
    ]
    y = 880
    for num, text in steps:
        d.ellipse((60, y + 2, 96, y + 38), fill=CONTROL)
        d.text((78, y + 20), num, font=font(21, True), fill=(244, 241, 232), anchor="mm")
        d.text((116, y + 8), text, font=font(23), fill=INK)
        y += 62

    d.text((60, H - 70), "APK 与桌面版：gitee.com/loker2077/the-passenger/releases", font=font(18), fill=MUTED)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    card.save(out, optimize=True)
    make_qr(args.url, 600).save(out.with_name("qr-link.png"), optimize=True)
    print(f"✔ {out}  {card.size[0]}×{card.size[1]}")
    print(f"✔ {out.with_name('qr-link.png')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
