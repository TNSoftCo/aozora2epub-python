# Aozora2Epub (Python port)
# Original Perl version: Copyright (c) 2024- Yoshimasa Ueno
#   https://github.com/saltyduck/Aozora2Epub
# 2026-12: Rewritten in Python from the Perl version, with modifications.
#   See README.md ("Perl 版からの主な変更点") for the list of changes.
# This file is free software; you can redistribute it and/or modify it under
# the same terms as Perl 5 itself (GPL-1.0-or-later OR Artistic-1.0-Perl). See LICENSE.
"""EPUB 3 ファイルの書き出し。"""
from __future__ import annotations

import time
import zipfile
from html import escape
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .book import Book, TocEntry

GENERATOR = "aozora2epub"

_MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
}


def _e(s: str | None) -> str:
    return escape(s or "", quote=True)


def media_type(path: str) -> str:
    return _MEDIA_TYPES.get(Path(path).suffix.lower(), "application/octet-stream")


def _xhtml(title: str, body: str, *, head: str = "", css: str | None = "../styles/style.css",
           body_type: str = "bodymatter") -> str:
    link = f'\n  <link rel="stylesheet" type="text/css" href="{css}" />' if css else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="ja" xml:lang="ja">
<head>
  <meta charset="utf-8" />
  <meta name="generator" content="{GENERATOR}" />
  <title>{_e(title)}</title>{link}{head}
</head>
<body epub:type="{body_type}">
{body}
</body>
</html>
"""


def _detect_cover(cover: str | Path | bytes) -> tuple[bytes, str]:
    data = cover if isinstance(cover, bytes) else Path(cover).read_bytes()
    if data[:3] == b"\xff\xd8\xff":
        return data, "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return data, "png"
    raise ValueError("表紙画像は JPEG か PNG にしてください")


def _nav_ol(entries: list["TocEntry"], indent: str = "      ") -> str:
    out = []
    for s in entries:
        li = f'{indent}<li><a href="text/{s.file}.xhtml#{_e(s.id)}">{_e(s.title)}</a>'
        if s.children:
            li += f"\n{indent}  <ol>\n{_nav_ol(s.children, indent + '    ')}\n{indent}  </ol>\n{indent}"
        out.append(li + "</li>")
    return "\n".join(out)


def _ncx_points(entries: list["TocEntry"], counter: list[int], indent: str = "    ") -> str:
    out = []
    for s in entries:
        counter[0] += 1
        n = counter[0]
        child = ""
        if s.children:
            child = "\n" + _ncx_points(s.children, counter, indent + "  ")
        out.append(
            f'{indent}<navPoint id="navPoint-{n}" playOrder="{n}">\n'
            f"{indent}  <navLabel><text>{_e(s.title)}</text></navLabel>\n"
            f'{indent}  <content src="text/{s.file}.xhtml#{_e(s.id)}" />{child}\n'
            f"{indent}</navPoint>"
        )
    return "\n".join(out)


def _toc_divs(entries: list["TocEntry"], depth: int = 1) -> str:
    out = []
    for s in entries:
        out.append(f'  <div class="level{min(depth, 3)}"><a href="text/{s.file}.xhtml#{_e(s.id)}">{_e(s.title)}</a></div>')
        if s.children:
            out.append(_toc_divs(s.children, depth + 1))
    return "\n".join(out)


def build_epub_files(book: "Book", cover: str | Path | bytes | None = None) -> dict[str, bytes]:
    """EPUB に格納するファイル（パス → 内容）を作る。mimetype を除く。"""
    title = book.title or "無題"
    author = book.author or ""
    toc = book.toc()
    has_sections = bool(toc)
    has_okuzuke = bool(book.bib_info)
    files = book.files or []
    modified = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    uid = book.identifier
    first_page = f"text/{files[0].name}.xhtml" if files else "text/title_page.xhtml"

    out: dict[str, str | bytes] = {}
    out["META-INF/container.xml"] = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="EPUB/content.opf" media-type="application/oebps-package+xml" />
  </rootfiles>
</container>
"""
    out["META-INF/com.apple.ibooks.display-options.xml"] = """<?xml version="1.0" encoding="UTF-8"?>
<display_options>
  <platform name="*">
    <option name="specified-fonts">true</option>
  </platform>
</display_options>
"""
    out["EPUB/styles/style.css"] = resources.files(__package__).joinpath("data/style.css").read_bytes()

    # ---- 表紙 --------------------------------------------------------
    cover_href = None
    if cover is not None:
        data, ext = _detect_cover(cover)
        cover_href = f"cover.{ext}"
        out[f"EPUB/{cover_href}"] = data
        out["EPUB/text/cover_page.xhtml"] = _xhtml(
            title,
            f'<section epub:type="cover" class="coverpage">\n'
            f'  <div id="cover"><img src="../{cover_href}" alt="{_e(title)}" /></div>\n</section>',
            head="\n  <style>\n    html, body { margin: 0; padding: 0; }\n"
                 "    #cover { width: 100%; height: 100%; text-align: center; }\n"
                 "    #cover img { max-width: 100%; max-height: 100%; }\n  </style>",
            css=None, body_type="frontmatter",
        )

    # ---- 扉 ----------------------------------------------------------
    out["EPUB/text/title_page.xhtml"] = _xhtml(
        title,
        f"""<section epub:type="titlepage" class="titlepage">
  <div id="aozora">青空文庫</div>
  <h1 class="title">{_e(title)}</h1>
  <p class="author">{_e(author)}</p>
</section>""",
        head="""
  <style>
    .title { margin-top: 3em; text-align: center; }
    .author { margin-top: 4em; text-align: center; }
    #aozora { margin-bottom: 5em; width: 100%; text-align: center; font-size: 0.8em; }
  </style>""",
        body_type="frontmatter",
    )

    # ---- 目次ページ ---------------------------------------------------
    if has_sections:
        out["EPUB/toc.xhtml"] = _xhtml(
            "目次",
            "  <h1>目次</h1>\n" + _toc_divs(toc),
            head="""
  <style>
    h1 { font-size: 1.25em; }
    div.level1 { margin-top: 2em; }
    div.level2 { margin-top: 4em; }
    div.level3 { margin-top: 6em; }
  </style>""",
            css="styles/style.css",
        )

    # ---- 本文 --------------------------------------------------------
    for f in files:
        out[f"EPUB/text/{f.name}.xhtml"] = _xhtml(
            f.name,
            f'<section id="start" class="level1 unnumbered">\n{f.as_html()}\n</section>',
        )

    # ---- 奥付 --------------------------------------------------------
    if has_okuzuke:
        out["EPUB/text/okuzuke.xhtml"] = _xhtml(
            "奥付",
            f'<section class="level1 unnumbered">\n<div class="okuzuke">\n{book.bib_info}\n</div>\n</section>',
            head="""
  <style>
    div.okuzuke { font-size: 0.7em; }
    h5 { font-size: 1em; margin: 1.75em 0 0.5em 0; padding: 0; }
  </style>""",
            body_type="backmatter",
        )

    # ---- 画像 --------------------------------------------------------
    for path, data in book.assets.items():
        out[f"EPUB/{path}"] = data

    # ---- nav.xhtml ---------------------------------------------------
    nav_items = []
    if has_sections:
        nav_items.append('      <li><a href="toc.xhtml">目次</a></li>')
        nav_items.append(_nav_ol(toc))
    else:
        nav_items.append(f'      <li><a href="{first_page}">本文</a></li>')
    if has_okuzuke:
        nav_items.append('      <li><a href="text/okuzuke.xhtml">奥付</a></li>')
    landmarks = ['    <li><a epub:type="titlepage" href="text/title_page.xhtml">扉</a></li>']
    if cover_href:
        landmarks.insert(0, '    <li><a epub:type="cover" href="text/cover_page.xhtml">表紙</a></li>')
    if has_sections:
        landmarks.append('    <li><a epub:type="toc" href="toc.xhtml">目次</a></li>')
    landmarks.append(f'    <li><a epub:type="bodymatter" href="{first_page}">本文</a></li>')
    out["EPUB/nav.xhtml"] = _xhtml(
        title,
        f"""  <nav epub:type="toc" role="doc-toc" id="toc">
    <h1>{_e(title)}</h1>
    <ol>
{chr(10).join(nav_items)}
    </ol>
  </nav>
  <nav epub:type="landmarks" id="landmarks" hidden="hidden">
    <ol>
{chr(10).join(landmarks)}
    </ol>
  </nav>""",
        css=None, body_type="frontmatter",
    )

    # ---- toc.ncx (EPUB2 / Kindle 互換用) ------------------------------
    counter = [0]
    pts = []

    def simple_point(label: str, src: str) -> str:
        counter[0] += 1
        n = counter[0]
        return (f'    <navPoint id="navPoint-{n}" playOrder="{n}">\n'
                f"      <navLabel><text>{_e(label)}</text></navLabel>\n"
                f'      <content src="{src}" />\n    </navPoint>')

    pts.append(simple_point("扉", "text/title_page.xhtml"))
    if has_sections:
        pts.append(simple_point("目次", "toc.xhtml"))
        pts.append(_ncx_points(toc, counter))
    else:
        pts.append(simple_point("本文", first_page))
    if has_okuzuke:
        pts.append(simple_point("奥付", "text/okuzuke.xhtml"))
    depth = _depth(toc) or 1
    out["EPUB/toc.ncx"] = f"""<?xml version="1.0" encoding="UTF-8"?>
<ncx version="2005-1" xmlns="http://www.daisy.org/z3986/2005/ncx/" xml:lang="ja">
  <head>
    <meta name="dtb:uid" content="urn:uuid:{uid}" />
    <meta name="dtb:depth" content="{depth}" />
    <meta name="dtb:totalPageCount" content="0" />
    <meta name="dtb:maxPageNumber" content="0" />
  </head>
  <docTitle><text>{_e(title)}</text></docTitle>
  <docAuthor><text>{_e(author)}</text></docAuthor>
  <navMap>
{chr(10).join(pts)}
  </navMap>
</ncx>
"""

    # ---- content.opf -------------------------------------------------
    manifest = [
        '    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml" />',
        '    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav" />',
        '    <item id="stylesheet1" href="styles/style.css" media-type="text/css" />',
        '    <item id="title_page" href="text/title_page.xhtml" media-type="application/xhtml+xml" />',
    ]
    spine = []
    meta_cover = ""
    if cover_href:
        manifest.insert(0, f'    <item id="cover" href="{cover_href}" media-type="{media_type(cover_href)}" properties="cover-image" />')
        manifest.append('    <item id="cover_page" href="text/cover_page.xhtml" media-type="application/xhtml+xml" />')
        spine.append('    <itemref idref="cover_page" linear="yes" />')
        meta_cover = '\n    <meta name="cover" content="cover" />'
    spine.append('    <itemref idref="title_page" linear="yes" />')
    if has_sections:
        manifest.append('    <item id="toc" href="toc.xhtml" media-type="application/xhtml+xml" />')
        spine.append('    <itemref idref="toc" />')
    for f in files:
        manifest.append(f'    <item id="{f.name}" href="text/{f.name}.xhtml" media-type="application/xhtml+xml" />')
        spine.append(f'    <itemref idref="{f.name}" />')
    if has_okuzuke:
        manifest.append('    <item id="okuzuke" href="text/okuzuke.xhtml" media-type="application/xhtml+xml" />')
        spine.append('    <itemref idref="okuzuke" />')
    for i, path in enumerate(book.assets, 1):
        manifest.append(f'    <item id="asset{i:05d}" href="{_e(path)}" media-type="{media_type(path)}" />')

    guide = ['    <reference type="title-page" title="扉" href="text/title_page.xhtml" />']
    if cover_href:
        guide.insert(0, '    <reference type="cover" title="表紙" href="text/cover_page.xhtml" />')
    if has_sections:
        guide.append('    <reference type="toc" title="目次" href="toc.xhtml" />')
    guide.append(f'    <reference type="text" title="本文" href="{first_page}" />')

    out["EPUB/content.opf"] = f"""<?xml version="1.0" encoding="UTF-8"?>
<package version="3.0" xmlns="http://www.idpf.org/2007/opf" xml:lang="ja" unique-identifier="BookId" prefix="ibooks: http://vocabulary.itunes.apple.com/rdf/ibooks/vocabulary-extensions-1.0/">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:identifier id="BookId">urn:uuid:{uid}</dc:identifier>
    <dc:title id="title">{_e(title)}</dc:title>
    <dc:creator id="creator">{_e(author)}</dc:creator>
    <meta refines="#creator" property="role" scheme="marc:relators">aut</meta>
    <dc:language>ja</dc:language>
    <dc:publisher>青空文庫</dc:publisher>
    <meta property="dcterms:modified">{modified}</meta>
    <meta name="primary-writing-mode" content="vertical-rl" />
    <meta property="ibooks:specified-fonts">true</meta>
    <meta property="schema:accessMode">textual</meta>
    <meta property="schema:accessModeSufficient">textual</meta>
    <meta property="schema:accessibilityFeature">alternativeText</meta>
    <meta property="schema:accessibilityFeature">readingOrder</meta>
    <meta property="schema:accessibilityFeature">structuralNavigation</meta>
    <meta property="schema:accessibilityFeature">tableOfContents</meta>
    <meta property="schema:accessibilityHazard">none</meta>
    <meta property="schema:accessibilitySummary">青空文庫の作品を縦書きの EPUB に変換したものです。</meta>{meta_cover}
  </metadata>
  <manifest>
{chr(10).join(manifest)}
  </manifest>
  <spine toc="ncx" page-progression-direction="rtl">
{chr(10).join(spine)}
  </spine>
  <guide>
{chr(10).join(guide)}
  </guide>
</package>
"""
    return {k: (v.encode("utf-8") if isinstance(v, str) else v) for k, v in out.items()}


def _depth(entries: list["TocEntry"]) -> int:
    if not entries:
        return 0
    return 1 + max(_depth(e.children) for e in entries)


def write_epub(book: "Book", path: str | Path, cover: str | Path | bytes | None = None) -> Path:
    path = Path(path)
    files = build_epub_files(book, cover)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    with zipfile.ZipFile(tmp, "w") as z:
        # mimetype は先頭に無圧縮で格納する（EPUB の仕様）
        z.writestr(zipfile.ZipInfo("mimetype"), b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
        for name, data in files.items():
            z.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)
    tmp.replace(path)
    return path
