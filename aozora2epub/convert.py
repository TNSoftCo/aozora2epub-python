# Aozora2Epub (Python port)
# Original Perl version: Copyright (c) 2024- Yoshimasa Ueno
#   https://github.com/saltyduck/Aozora2Epub
# 2026-12: Rewritten in Python from the Perl version, with modifications.
#   See README.md ("Perl 版からの主な変更点") for the list of changes.
# This file is free software; you can redistribute it and/or modify it under
# the same terms as Perl 5 itself (GPL-1.0-or-later OR Artistic-1.0-Perl). See LICENSE.
"""EPUB と Kindle 形式（AZW3 / MOBI）の書き出し。

Kindle 形式への変換には Calibre 付属の ``ebook-convert`` を使う。
見つからない場合は環境変数 ``AOZORA2EPUB_EBOOK_CONVERT`` か
``--ebook-convert`` オプションで実行ファイルの場所を指定できる。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Sequence

if TYPE_CHECKING:
    from .book import Book

EPUB_FORMAT = "epub"
KINDLE_FORMATS = ("azw3", "mobi")
ALL_FORMATS = (EPUB_FORMAT,) + KINDLE_FORMATS


class ConvertError(RuntimeError):
    pass


def find_ebook_convert(explicit: str | None = None) -> str | None:
    cands: list[str] = []
    if explicit:
        cands.append(explicit)
    if os.environ.get("AOZORA2EPUB_EBOOK_CONVERT"):
        cands.append(os.environ["AOZORA2EPUB_EBOOK_CONVERT"])
    found = shutil.which("ebook-convert")
    if found:
        cands.append(found)
    if sys.platform == "win32":
        for env in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "LOCALAPPDATA"):
            base = os.environ.get(env)
            if base:
                cands.append(str(Path(base) / "Calibre2" / "ebook-convert.exe"))
        cands.append(str(Path.home() / "Calibre Portable" / "Calibre" / "ebook-convert.exe"))
    elif sys.platform == "darwin":
        cands.append("/Applications/calibre.app/Contents/MacOS/ebook-convert")
        cands.append(str(Path.home() / "Applications/calibre.app/Contents/MacOS/ebook-convert"))
    else:
        cands += ["/usr/bin/ebook-convert", "/opt/calibre/ebook-convert"]
    for c in cands:
        if c and Path(c).is_file():
            return c
    return None


CALIBRE_HELP = (
    "Kindle 形式への変換には Calibre (無料) が必要です。\n"
    "  https://calibre-ebook.com/ja/download からインストールしてください。\n"
    "  インストール済みなら --ebook-convert で ebook-convert の場所を指定できます。\n"
    "  ※ 最近の Kindle は「Send to Kindle」で EPUB をそのまま送ることもできます。"
)


def epub_to_kindle(epub: str | Path, output: str | Path, ebook_convert: str | None = None,
                   log=None) -> Path:
    """Calibre の ebook-convert で EPUB を AZW3 / MOBI に変換する。"""
    exe = find_ebook_convert(ebook_convert)
    if not exe:
        raise ConvertError(CALIBRE_HELP)
    output = Path(output)
    fmt = output.suffix.lower().lstrip(".")
    if fmt not in KINDLE_FORMATS:
        raise ConvertError(f"未対応の Kindle 形式です: {output.suffix}")
    cmd = [exe, str(epub), str(output)]
    if fmt == "mobi":
        # 旧 MOBI は縦書きに対応しないため、KF8 を同梱した形式で出力する
        cmd += ["--mobi-file-type", "both"]
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", **kwargs)
    except OSError as e:
        raise ConvertError(f"ebook-convert を実行できません: {e}") from e
    if r.returncode != 0 or not output.exists():
        tail = "\n".join((r.stderr or r.stdout or "").strip().splitlines()[-15:])
        raise ConvertError(f"Kindle 形式への変換に失敗しました ({exe})\n{tail}")
    return output


def parse_formats(spec: str | Sequence[str]) -> list[str]:
    items = spec.split(",") if isinstance(spec, str) else list(spec)
    result: list[str] = []
    for it in items:
        f = it.strip().lower().lstrip(".")
        if not f:
            continue
        if f in ("kindle", "azw"):
            f = "azw3"
        if f == "all":
            for a in ALL_FORMATS:
                if a not in result:
                    result.append(a)
            continue
        if f not in ALL_FORMATS:
            raise ValueError(f"未対応の出力形式です: {it}（指定できるのは {', '.join(ALL_FORMATS)}）")
        if f not in result:
            result.append(f)
    if not result:
        raise ValueError("出力形式が指定されていません")
    return result


def output_base(book: "Book", output: str | Path | None, outdir: str | Path | None) -> Path:
    """拡張子を除いた出力パスを決める。"""
    from .book import safe_filename

    if output:
        p = Path(output)
        if p.suffix.lower().lstrip(".") in ALL_FORMATS:
            p = p.with_suffix("")
    else:
        p = Path(safe_filename(book.title or "book"))
    if outdir and not p.is_absolute():
        p = Path(outdir) / p
    return p


def export(
    book: "Book",
    *,
    output: str | Path | None = None,
    formats: str | Sequence[str] = ("epub", "azw3"),
    outdir: str | Path | None = None,
    cover: str | Path | bytes | None = None,
    auto_cover: bool = True,
    ebook_convert: str | None = None,
    font: str | None = None,
    log=None,
) -> list[Path]:
    """本を指定の形式で書き出す。書き出したファイルのリストを返す。

    Kindle 形式への変換に失敗した場合は ConvertError を送出する
    （EPUB はそれまでに書き出し済み）。
    """
    from .epub import write_epub

    log = log or (lambda msg: None)
    fmts = parse_formats(formats)
    base = output_base(book, output, outdir)

    if cover is None and auto_cover:
        from .cover import make_cover
        cover = make_cover(book.title or "無題", book.author, font)
        if cover is None:
            log("  （Pillow か日本語フォントが無いため表紙の自動生成をスキップしました）")

    written: list[Path] = []
    kindle = [f for f in fmts if f in KINDLE_FORMATS]
    tmpdir = None
    try:
        if EPUB_FORMAT in fmts:
            epub_path = base.with_name(base.name + ".epub")
            log(f"EPUB を書き出し中: {epub_path}")
            write_epub(book, epub_path, cover=cover)
            written.append(epub_path)
        else:
            tmpdir = tempfile.mkdtemp(prefix="aozora2epub-")
            epub_path = Path(tmpdir) / "book.epub"
            write_epub(book, epub_path, cover=cover)

        for fmt in kindle:
            out = base.with_name(base.name + "." + fmt)
            log(f"Kindle 形式 ({fmt.upper()}) に変換中: {out}")
            out.parent.mkdir(parents=True, exist_ok=True)
            epub_to_kindle(epub_path, out, ebook_convert, log)
            written.append(out)
    finally:
        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)
    return written
