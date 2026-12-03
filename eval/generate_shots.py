"""將 eval/dataset.json 的 40 筆虛構對話與 2 筆 Demo 對話渲染成 PNG 截圖。

執行：python eval/generate_shots.py
輸出：
- eval/screenshots/*.png（40 張測試截圖）
- eval/demo_shots/*.png（2 張現場 Demo 上傳用截圖）
"""
from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT_DIR = Path(__file__).resolve().parent.parent
DATASET_PATH = ROOT_DIR / "eval" / "dataset.json"
OUT_TEST_DIR = ROOT_DIR / "eval" / "screenshots"
OUT_DEMO_DIR = ROOT_DIR / "eval" / "demo_shots"

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msjh.ttc",
    r"C:\Windows\Fonts\NotoSansTC-VF.ttf",
    r"C:\Windows\Fonts\mingliu.ttc",
    r"C:\Windows\Fonts\kaiu.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
]


def _pick_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in FONT_CANDIDATES:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> list[str]:
    lines: list[str] = []
    cur = ""
    for ch in text:
        if ch == "\n":
            lines.append(cur)
            cur = ""
            continue
        candidate = cur + ch
        bbox = draw.textbbox((0, 0), candidate, font=font)
        if cur and (bbox[2] - bbox[0]) > max_width:
            lines.append(cur)
            cur = ch
        else:
            cur = candidate
    if cur:
        lines.append(cur)
    return lines or [""]


def render_chat_image(title: str, messages: list[list[str]], out_path: Path) -> None:
    """仿 LINE 風格渲染單張虛構對話截圖。"""
    width = 720
    font_title = _pick_font(28)
    font_sender = _pick_font(20)
    font_msg = _pick_font(25)
    font_foot = _pick_font(18)

    dummy = Image.new("RGB", (width, 100))
    d_dummy = ImageDraw.Draw(dummy)
    line_h = 34
    blocks = []
    total_h = 126

    for side, sender, text in messages:
        lines = _wrap_text(d_dummy, text, font_msg, 430)
        line_widths = [d_dummy.textbbox((0, 0), ln, font=font_msg)[2] for ln in lines]
        bw = max(line_widths or [40]) + 36
        bh = len(lines) * line_h + 22
        blocks.append((side, sender, lines, bw, bh))
        total_h += bh + 22 + (28 if sender else 0)
    total_h += 56

    img = Image.new("RGB", (width, total_h), "#e3e8ee")
    draw = ImageDraw.Draw(img)

    # 頂部標題列
    draw.rectangle([0, 0, width, 92], fill="#24303d")
    draw.text((28, 30), title, fill="#ffffff", font=font_title)

    y = 122
    for side, sender, lines, bw, bh in blocks:
        is_left = side == "L"
        if is_left:
            cy = y + (28 if sender else 0) + 24
            draw.ellipse([26, cy - 22, 70, cy + 22], fill="#b9c2cc")
        if sender:
            draw.text((88, y), sender, fill="#5b6672", font=font_sender)
            y += 28
        bx = 88 if is_left else width - 28 - bw
        fill_col = "#ffffff" if is_left else "#9ee27a"
        draw.rounded_rectangle([bx, y, bx + bw, y + bh], radius=18, fill=fill_col)
        for idx, line in enumerate(lines):
            draw.text((bx + 18, y + 11 + idx * line_h), line, fill="#111214", font=font_msg)
        y += bh + 22

    draw.text((28, total_h - 38), "模擬測試用虛構對話（不含任何真實個資）", fill="#7a8490", font=font_foot)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PNG")


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser(description="把測試集對話渲染成 PNG 截圖")
    ap.add_argument("--dataset", default=str(DATASET_PATH))
    ap.add_argument("--out", default=str(OUT_TEST_DIR))
    args = ap.parse_args()
    out_dir = Path(args.out)
    data = json.loads(Path(args.dataset).read_text(encoding="utf-8"))
    for case in data["cases"]:
        out = out_dir / f"{case['id']}.png"
        render_chat_image(case["title"], case["messages"], out)

    for demo in data.get("demo_cases", []):
        out = OUT_DEMO_DIR / f"{demo['id']}.png"
        render_chat_image(demo["title"], demo["messages"], out)

    print(f"已產生 {len(data['cases'])} 張測試截圖 -> {out_dir}")
    print(f"已產生 {len(data.get('demo_cases', []))} 張 Demo 截圖 -> {OUT_DEMO_DIR}")


if __name__ == "__main__":
    main()
