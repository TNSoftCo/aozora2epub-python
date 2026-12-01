# Aozora2Epub (Python port)
# Original Perl version: Copyright (c) 2024- Yoshimasa Ueno
#   https://github.com/saltyduck/Aozora2Epub
# 2026-12: Rewritten in Python from the Perl version, with modifications.
#   See README.md ("Perl 版からの主な変更点") for the list of changes.
# This file is free software; you can redistribute it and/or modify it under
# the same terms as Perl 5 itself (GPL-1.0-or-later OR Artistic-1.0-Perl). See LICENSE.
"""コマンドライン・インタフェース。

    aozora2epub 000879/card127.html                     # 羅生門.epub と 羅生門.azw3
    aozora2epub -t "芥川竜之介作品集" 000879/card179.html 000879/card127.html
    aozora2epub -l 作品集.txt                            # 合本レシピファイルから作成
    aozora2epub                                          # 対話モード
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from .book import Book, SourceError
from .convert import ALL_FORMATS, ConvertError, find_ebook_convert, parse_formats
from .fetch import FetchError, cache_dir, clear_cache

DEFAULT_FORMATS = "epub,azw3"

EPILOG = """\
作品の指定方法:
  図書カードのURL   https://www.aozora.gr.jp/cards/000879/card127.html
  XHTMLのURL        https://www.aozora.gr.jp/cards/000879/files/127_15260.html
  省略形            000879/card127.html  （先頭の https://www.aozora.gr.jp/cards/ を省略）
  ローカルファイル  ダウンロード済みの XHTML ファイル
  作品を複数指定すると合本になります。

使用例:
  aozora2epub 000879/card127.html
  aozora2epub -t "芥川竜之介作品集" 000879/card179.html 000879/card127.html
  aozora2epub -f epub 000879/card127.html          EPUB だけ出力
  aozora2epub -d 出力先 -c 表紙.jpg 000879/card127.html
  aozora2epub -l 作品集.txt                         合本レシピファイルから作成
  aozora2epub                                       対話モードで起動

合本レシピファイル（-l、または .txt を aozora2epub.bat にドラッグ＆ドロップ）の書式:
  # 「#」以降はコメント
  タイトル: 芥川竜之介作品集        ← 本のタイトル（省略可）
  著者: 芥川竜之介                  ← 著者（省略可）
  表紙: cover.jpg                   ← 表紙画像（省略可）
  形式: epub,azw3                   ← 出力形式（省略可）
  出力先: D:\\Books               ← 出力先フォルダ（省略時はレシピと同じフォルダ）
  サブタイトル: はい                ← 章タイトルに各作品のサブタイトルを使う
  * 第一部                          ← 「*」で始まる行は中扉
  000879/card179.html               ← 作品（章タイトルは作品名）
  000879/card127.html | 羅生門      ← 「|」の後に章タイトルを指定
  000879/card127.html |             ← 章タイトルなし
  000879/card127.html | あとがき | 1  ← 3 つ目は見出しレベル（1 で中扉と同じ階層）
"""


@dataclass
class RecipeItem:
    kind: str                     # "book"（作品）または "tobira"（中扉）
    value: str                    # 作品の URL など、または中扉のタイトル
    title: str | None = None      # 章タイトル（None: 作品名, "": 見出しなし）
    level: int | None = None      # 章タイトルの見出しレベル


@dataclass
class Recipe:
    title: str | None = None
    author: str | None = None
    cover: str | None = None
    use_subtitle: bool = False
    formats: str | None = None
    outdir: str | None = None
    items: list[RecipeItem] = field(default_factory=list)


_RECIPE_KEYS = {
    "title": "title", "タイトル": "title", "題名": "title", "書名": "title",
    "author": "author", "著者": "author", "作者": "author",
    "cover": "cover", "表紙": "cover",
    "subtitle": "use_subtitle", "サブタイトル": "use_subtitle", "副題": "use_subtitle",
    "format": "formats", "形式": "formats", "出力形式": "formats",
    "folder": "outdir", "outdir": "outdir", "出力先": "outdir", "フォルダ": "outdir",
}
_YES = {"yes", "y", "true", "1", "on", "はい", "使う", "する"}


def _is_url_like(s: str) -> bool:
    return bool(re.match(r"https?://|/?(cards/)?\d+/", s))


def parse_recipe(lines, base_dir: Path | None = None) -> Recipe:
    """合本レシピ（1 行 1 作品）を解析する。"""
    r = Recipe()
    key_re = re.compile(r"^(" + "|".join(map(re.escape, _RECIPE_KEYS)) + r")\s*[:：]\s*(.*)$", re.I)

    def local(path: str) -> str:
        if base_dir and not _is_url_like(path) and not Path(path).is_absolute():
            return str(base_dir / path)
        return path

    for raw in lines:
        line = re.sub(r"(^|\s)[#＃].*$", "", raw.rstrip("\r\n")).strip().lstrip("﻿")
        if not line:
            continue
        m = key_re.match(line)
        if m:
            key = _RECIPE_KEYS.get(m.group(1)) or _RECIPE_KEYS[m.group(1).lower()]
            val = m.group(2).strip().strip('"')
            if key == "use_subtitle":
                r.use_subtitle = val.lower() in _YES
            elif key in ("cover", "outdir"):
                setattr(r, key, local(val) if val else None)
            else:
                setattr(r, key, val or None)
            continue
        if line.startswith(("*", "＊")):
            r.items.append(RecipeItem("tobira", line[1:].strip()))
            continue
        parts = [p.strip() for p in re.split(r"[|｜]", line)]
        src = parts[0].strip('"')
        src = local(src) if (base_dir and not _is_url_like(src) and (base_dir / src).is_file()) else src
        item = RecipeItem("book", src)
        if len(parts) >= 2:
            item.title = parts[1]
        if len(parts) >= 3 and parts[2]:
            lv = parts[2].translate(str.maketrans("１２３４５６", "123456"))
            if not lv.isdigit():
                raise ValueError(f"見出しレベルは 1〜6 の数字で指定してください: {raw.strip()}")
            item.level = int(lv)
        r.items.append(item)
    return r


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="aozora2epub",
        description="青空文庫の作品をダウンロードして EPUB と Kindle (AZW3) に変換します。",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("sources", nargs="*", metavar="作品", help="作品の URL など（複数指定で合本）")
    p.add_argument("-l", "--list", metavar="FILE", help="合本レシピファイル（1 行 1 作品）")
    p.add_argument("-t", "--title", help="タイトル（既定: 作品のタイトル / 合本は最初の作品）")
    p.add_argument("-a", "--author", help="著者（既定: 作品の著者）")
    p.add_argument("-o", "--output", metavar="NAME", help="出力ファイル名（拡張子は省略可。既定: タイトル）")
    p.add_argument("-d", "--outdir", metavar="DIR", help="出力先フォルダ（既定: カレントフォルダ）")
    p.add_argument("-f", "--format", default=None, metavar="FMT",
                   help=f"出力形式をカンマ区切りで指定: {', '.join(ALL_FORMATS)}, all "
                        f"（既定: {DEFAULT_FORMATS}）")
    p.add_argument("-c", "--cover", metavar="IMAGE", help="表紙画像（JPEG / PNG）")
    p.add_argument("--no-auto-cover", action="store_true",
                   help="表紙画像を指定しないとき、表紙を自動生成しない")
    p.add_argument("--font", metavar="FONT", help="表紙の自動生成に使うフォントファイル")
    p.add_argument("--use-subtitle", action="store_true",
                   help="合本の章タイトルに各作品のサブタイトルを使う")
    p.add_argument("--no-okuzuke", action="store_true", help="奥付を含めない")
    p.add_argument("--no-cache", action="store_true", help="ダウンロードのキャッシュを使わない")
    p.add_argument("--clear-cache", action="store_true", help="キャッシュを削除して終了")
    p.add_argument("--ebook-convert", metavar="PATH", help="Calibre の ebook-convert の場所")
    p.add_argument("--check", action="store_true", help="Kindle 変換ツールの有無などを確認して終了")
    p.add_argument("-q", "--quiet", action="store_true", help="進行状況を表示しない")
    p.add_argument("--debug", action="store_true", help="エラー時に詳細を表示する")
    p.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__} (Python)")
    return p


# ----------------------------------------------------------------------
def _ask(prompt: str, default: str | None = None) -> str:
    suffix = f" [{default}]" if default else ""
    try:
        ans = input(f"{prompt}{suffix}: ").strip()
    except EOFError:
        ans = ""
    return ans or (default or "")


def interactive(args: argparse.Namespace) -> Recipe:
    print(f"aozora2epub {__version__} — 青空文庫 → EPUB / Kindle 変換")
    print("作品の図書カードURL（またはXHTMLのURL）を入力してください。")
    print("複数入力すると1冊の合本になります。空行で入力終了。\n")
    lines = []
    while True:
        try:
            s = input(f"作品{len(lines) + 1}> ").strip()
        except EOFError:
            break
        if not s:
            if lines:
                break
            continue
        lines.append(s)
    recipe = parse_recipe(lines)
    if len(recipe.items) > 1 and not args.title:
        t = _ask("合本のタイトル（省略すると最初の作品名）", "")
        if t:
            args.title = t
    if not args.cover:
        c = _ask("表紙画像のパス（省略すると自動生成）", "")
        if c:
            args.cover = c.strip('"')
    if not args.format:
        default = DEFAULT_FORMATS if find_ebook_convert(args.ebook_convert) else "epub"
        args.format = _ask("出力形式 epub / azw3 / mobi（カンマ区切り）", default)
    if not args.outdir:
        args.outdir = _ask("出力先フォルダ", ".").strip('"')
    return recipe


def check_environment(args) -> int:
    print(f"aozora2epub {__version__}  (Python {sys.version.split()[0]})")
    exe = find_ebook_convert(args.ebook_convert)
    print(f"  Calibre ebook-convert : {exe or '見つかりません（Kindle 形式は出力できません）'}")
    try:
        import PIL
        pil = f"あり ({PIL.__version__})"
    except ImportError:
        pil = "なし（表紙の自動生成は行いません。pip install pillow）"
    print(f"  Pillow                : {pil}")
    from .cover import find_font
    print(f"  表紙用フォント        : {find_font(args.font) or '見つかりません'}")
    print(f"  キャッシュ            : {cache_dir()}")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = build_parser()
    args = parser.parse_args(argv)

    if args.clear_cache:
        d = clear_cache()
        print(f"キャッシュを削除しました: {d}")
        return 0
    if args.check:
        return check_environment(args)

    log = (lambda msg: None) if args.quiet else (lambda msg: print(msg, flush=True))
    is_interactive = False

    # bat ファイルへのドラッグ＆ドロップ: .txt を渡されたら合本レシピとして扱う
    if not args.list and len(args.sources) == 1 and args.sources[0].lower().endswith(".txt"):
        args.list = args.sources.pop()

    try:
        if args.list:
            lp = Path(args.list)
            if not lp.is_file():
                raise FileNotFoundError(f"合本レシピファイルが見つかりません: {lp}")
            recipe = parse_recipe(_read_text_file(lp).splitlines(), lp.resolve().parent)
            for s in args.sources:
                recipe.items.append(RecipeItem("book", s))
            if not args.outdir and not recipe.outdir:
                recipe.outdir = str(lp.resolve().parent)  # 既定はレシピと同じフォルダ
            log(f"合本レシピ: {lp}（{len(recipe.items)} 項目）")
        elif args.sources:
            recipe = parse_recipe(args.sources)
        elif not sys.stdin.isatty():
            raw = sys.stdin.buffer.read()
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("cp932", errors="replace")
            recipe = parse_recipe(text.splitlines())
        else:
            is_interactive = True
            recipe = interactive(args)

        if not recipe.items:
            parser.print_usage(sys.stderr)
            print("作品を 1 つ以上指定してください（aozora2epub -h でヘルプ）", file=sys.stderr)
            return 1

        formats = parse_formats(args.format or recipe.formats or DEFAULT_FORMATS)
        rc = run(recipe, args, formats, log)
    except KeyboardInterrupt:
        print("\n中断しました", file=sys.stderr)
        rc = 130
    except (SourceError, FetchError, ConvertError, ValueError, OSError) as e:
        if args.debug:
            raise
        print(f"エラー: {e}", file=sys.stderr)
        rc = 1

    if sys.platform == "win32" and (is_interactive or os.environ.get("AOZORA2EPUB_PAUSE")):
        try:
            input("\nEnter キーで終了します")
        except EOFError:
            pass
    return rc


def _read_text_file(path: Path) -> str:
    """UTF-8（BOM 付きも可）で読み、だめなら Shift_JIS（メモ帳の ANSI 保存）で読む。"""
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp932", errors="replace")


def run(recipe: Recipe, args, formats: list[str], log) -> int:
    from .convert import KINDLE_FORMATS, export

    cover = args.cover or recipe.cover
    if cover and not Path(cover).is_file():
        raise FileNotFoundError(f"表紙画像が見つかりません: {cover}")
    if any(f in KINDLE_FORMATS for f in formats) and not find_ebook_convert(args.ebook_convert):
        from .convert import CALIBRE_HELP
        print("注意: " + CALIBRE_HELP.replace("\n", "\n      "), file=sys.stderr)
        formats = [f for f in formats if f not in KINDLE_FORMATS]
        if not formats:
            return 1
        print("      EPUB のみ出力します。\n", file=sys.stderr)

    book = Book(use_cache=not args.no_cache, log=log)
    items = recipe.items
    single = len(items) == 1 and items[0].kind == "book" and items[0].title is None
    use_subtitle = args.use_subtitle or recipe.use_subtitle
    for it in items:
        if it.kind == "tobira":
            book.add_tobira(it.value)
        elif single:
            book.append(it.value, title="")
        else:
            book.append(it.value, title=it.title, use_subtitle=use_subtitle,
                        title_level=it.level or 2)

    if args.title or recipe.title:
        book.title = args.title or recipe.title
    if args.author or recipe.author:
        book.author = args.author or recipe.author
    if args.no_okuzuke:
        book.bib_info = None

    log(f"タイトル: {book.title}　著者: {book.author or '（不明）'}"
        f"　（{len(book.files)} ファイル, 外字・画像 {len(book.assets)} 件）")

    from .convert import EPUB_FORMAT
    try:
        written = export(
            book, output=args.output, formats=formats, outdir=args.outdir or recipe.outdir, cover=cover,
            auto_cover=not args.no_auto_cover, ebook_convert=args.ebook_convert,
            font=args.font, log=log,
        )
    except ConvertError as e:
        print(f"エラー: {e}", file=sys.stderr)
        if EPUB_FORMAT in formats:
            print("（EPUB は出力済みです）", file=sys.stderr)
        return 2

    print("\n完了しました:")
    for p in written:
        print(f"  {p.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
