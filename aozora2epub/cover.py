# Aozora2Epub (Python port)
# Original Perl version: Copyright (c) 2024- Yoshimasa Ueno
#   https://github.com/saltyduck/Aozora2Epub
# 2026-12: Rewritten in Python from the Perl version, with modifications.
#   See README.md ("Perl 版からの主な変更点") for the list of changes.
# This file is free software; you can redistribute it and/or modify it under
# the same terms as Perl 5 itself (GPL-1.0-or-later OR Artistic-1.0-Perl). See LICENSE.
"""表紙画像の自動生成（Pillow が必要）。

縦書きでタイトルと著者名を描いたシンプルな表紙を JPEG で作る。
Pillow や日本語フォントが見つからなければ None を返す。
"""
from __future__ import annotations

import hashlib
import io
import os
import sys
from pathlib import Path

WIDTH, HEIGHT = 1600, 2560

_FONT_CANDIDATES = [
    # Windows
    r"C:\Windows\Fonts\yumin.ttf",
    r"C:\Windows\Fonts\YuMincho.ttc",
    r"C:\Windows\Fonts\BIZ-UDMinchoM.ttc",
    r"C:\Windows\Fonts\msmincho.ttc",
    r"C:\Windows\Fonts\YuGothM.ttc",
    r"C:\Windows\Fonts\meiryo.ttc",
    r"C:\Windows\Fonts\msgothic.ttc",
    # macOS
    "/System/Library/Fonts/ヒラギノ明朝 ProN.ttc",
    "/System/Library/Fonts/Hiragino Mincho ProN.ttc",
    "/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc",
    # Linux
    "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSerifCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/fonts-japanese-mincho.ttf",
    "/usr/share/fonts/OTF/ipaexm.ttf",
]

# 縦書きで 90 度回転させて描く文字
_ROTATE = set("ー－―‐…‥〜～（）「」『』〔〕［］【】〈〉《》｛｝()[]{}<>-=＝→←")
# 縦書きで右上に寄せる小書き文字・句読点
_SMALL = set("、。，．ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮヵヶ")

# 落ち着いた配色（背景, 文字, アクセント）
_PALETTES = [
    ((242, 236, 222), (40, 38, 34), (150, 40, 40)),
    ((30, 46, 64), (240, 236, 226), (196, 160, 90)),
    ((228, 233, 226), (36, 48, 40), (70, 110, 80)),
    ((60, 30, 34), (244, 236, 224), (210, 170, 110)),
    ((236, 228, 238), (44, 36, 52), (110, 70, 120)),
]


def find_font(explicit: str | None = None) -> str | None:
    cands = [explicit] if explicit else []
    env = os.environ.get("AOZORA2EPUB_FONT")
    if env:
        cands.append(env)
    cands += _FONT_CANDIDATES
    for c in cands:
        if c and Path(c).is_file():
            return c
    return None


def _columns(text: str, per_col: int, max_cols: int) -> list[str]:
    text = text.replace("\u3000", " ").strip()
    words = text.split(" ")
    cols: list[str] = []
    for w in words:
        while w:
            cols.append(w[:per_col])
            w = w[per_col:]
    if len(cols) > max_cols:
        cols = cols[:max_cols]
        cols[-1] = cols[-1][:-1] + "…"
    return cols


def _draw_vertical(img, draw, text_cols: list[str], font, x_right: int, y_top: int, size: int,
                   color, gap: float = 1.5):
    from PIL import Image, ImageDraw

    x = x_right
    for col in text_cols:
        y = y_top
        for ch in col:
            if ch in _ROTATE:
                tmp = Image.new("RGBA", (size * 2, size * 2), (0, 0, 0, 0))
                ImageDraw.Draw(tmp).text((size, size), ch, font=font, fill=color, anchor="mm")
                tmp = tmp.rotate(-90)
                img.paste(tmp, (x - size, y + size // 2 - size), tmp)
            elif ch in _SMALL:
                draw.text((x + size * 0.15, y + size * 0.35), ch, font=font, fill=color, anchor="mm")
            else:
                draw.text((x, y + size // 2), ch, font=font, fill=color, anchor="mm")
            y += size
        x -= int(size * gap)
    return x


def make_cover(title: str, author: str | None = None, font_path: str | None = None) -> bytes | None:
    """表紙の JPEG バイト列を返す。作れなければ None。"""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None
    font_file = find_font(font_path)
    if not font_file:
        return None

    seed = int(hashlib.md5((title + (author or "")).encode("utf-8")).hexdigest(), 16)
    bg, fg, accent = _PALETTES[seed % len(_PALETTES)]

    img = Image.new("RGB", (WIDTH, HEIGHT), bg)
    draw = ImageDraw.Draw(img)

    # 枠
    m = 70
    draw.rectangle([m, m, WIDTH - m, HEIGHT - m], outline=accent, width=6)
    draw.rectangle([m + 22, m + 22, WIDTH - m - 22, HEIGHT - m - 22], outline=accent, width=2)

    # タイトル（縦書き・右側）
    title = title or "無題"
    area_h = HEIGHT - 2 * 260
    n = len(title.replace(" ", "").replace("\u3000", ""))
    size = 220 if n <= 5 else 170 if n <= 8 else 140 if n <= 12 else 115
    per_col = max(1, area_h // size)
    cols = _columns(title, per_col, 4)
    try:
        tfont = ImageFont.truetype(font_file, size)
    except OSError:
        return None
    x_right = WIDTH - 330
    x_after = _draw_vertical(img, draw, cols, tfont, x_right, 260, size, fg)

    # 区切り線
    line_x = min(x_after + size // 2, WIDTH - 560)
    draw.line([(line_x, 300), (line_x, HEIGHT - 300)], fill=accent, width=3)

    # 著者（縦書き・左寄り下）
    if author:
        asize = 90
        afont = ImageFont.truetype(font_file, asize)
        acols = _columns(author, (HEIGHT - 900) // asize, 2)
        alen = max(len(c) for c in acols)
        _draw_vertical(img, draw, acols, afont, line_x - 150, HEIGHT - 300 - alen * asize, asize, fg)

    # 青空文庫
    sfont = ImageFont.truetype(font_file, 56)
    draw.text((330, HEIGHT - 190), "青空文庫", font=sfont, fill=accent, anchor="mm")

    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return buf.getvalue()


if __name__ == "__main__":  # 動作確認用: python -m aozora2epub.cover タイトル 著者 out.jpg
    data = make_cover(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
    if data is None:
        sys.exit("Pillow または日本語フォントが見つかりません")
    Path(sys.argv[3] if len(sys.argv) > 3 else "cover.jpg").write_bytes(data)
