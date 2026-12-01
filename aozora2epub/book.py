# Aozora2Epub (Python port)
# Original Perl version: Copyright (c) 2024- Yoshimasa Ueno
#   https://github.com/saltyduck/Aozora2Epub
# 2026-12: Rewritten in Python from the Perl version, with modifications.
#   See README.md ("Perl 版からの主な変更点") for the list of changes.
# This file is free software; you can redistribute it and/or modify it under
# the same terms as Perl 5 itself (GPL-1.0-or-later OR Artistic-1.0-Perl). See LICENSE.
"""青空文庫の本（または合本）を表すクラス。"""
from __future__ import annotations

import re
import urllib.parse
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

from bs4 import Tag

from .fetch import Fetcher, FetchError
from .xhtml import AozoraDocument, Node, is_header, nodes_to_html, parse

AOZORA_CARDS_URL = "https://www.aozora.gr.jp/cards/"
AOZORA_GAIJI_URL = "https://www.aozora.gr.jp/gaiji/"

# 取得に失敗した画像の代わりに入れる 1x1 透明 PNG
_PLACEHOLDER_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5f0000000049454e44ae426082"
)


class SourceError(ValueError):
    """本の指定が解釈できない。"""


@dataclass
class BookFile:
    """EPUB 内の 1 つの XHTML ファイル。"""

    name: str
    nodes: list[Node]

    def as_html(self) -> str:
        return nodes_to_html(self.nodes)


@dataclass
class TocEntry:
    level: int
    id: str
    title: str
    file: str
    children: list["TocEntry"] = field(default_factory=list)


def normalize_source(source: str) -> str:
    """ユーザーが指定した本の指定を、URL・ローカルパス・XHTML 文字列のいずれかにする。

    受け付ける形式:
      * 図書カード URL   https://www.aozora.gr.jp/cards/000879/card127.html
      * XHTML の URL     https://www.aozora.gr.jp/cards/000879/files/127_15260.html
      * 上記の先頭 https://www.aozora.gr.jp/cards/ を省略した形 (000879/card127.html)
      * ローカルの XHTML ファイル
    """
    s = source.strip()
    if re.match(r"https?://", s):
        return s
    if "<" in s:
        return s  # XHTML 文字列
    if Path(s).is_file():
        return s
    t = s.lstrip("/")
    t = re.sub(r"^cards/", "", t)
    if re.fullmatch(r"\d+/(card\d+|files/\d+_\d+)\.html", t):
        return AOZORA_CARDS_URL + t
    raise SourceError(
        f"本の指定を解釈できません: {source}\n"
        "  図書カードのURL（例: https://www.aozora.gr.jp/cards/000879/card127.html）か\n"
        "  XHTMLのURL（例: 000879/files/127_15260.html）を指定してください。"
    )


def _join(base: str, rel: str) -> str:
    if re.match(r"https?://", base):
        return urllib.parse.urljoin(base, rel)
    return str(Path(base).parent / urllib.parse.unquote(rel))


class Book:
    """青空文庫の本。

    >>> book = Book("000879/card127.html")          # 羅生門
    >>> book.save(formats=["epub", "azw3"])          # doctest: +SKIP

    合本:

    >>> book = Book(title="芥川竜之介作品集")
    >>> book.append("000879/card179.html")           # doctest: +SKIP
    >>> book.append("000879/card127.html")           # doctest: +SKIP
    """

    def __init__(
        self,
        source: str | None = None,
        *,
        title: str | None = None,
        author: str | None = None,
        fetch_assets: bool = True,
        use_cache: bool = True,
        log: Callable[[str], None] | None = None,
        fetcher: Fetcher | None = None,
    ):
        self.log = log or (lambda msg: None)
        self.fetcher = fetcher or Fetcher(use_cache=use_cache, log=self.log)
        self.fetch_assets = fetch_assets
        self.files: list[BookFile] = []
        self.title = title
        self.author = author
        self.bib_info: str | None = ""
        self.notation_notes = ""
        self.assets: dict[str, bytes] = {}  # EPUB 内パス (gaiji/..., images/...) → 内容
        self.sources: list[str] = []
        self._sym = 0
        self._file_no = 0
        self._toc: list[TocEntry] | None = None
        if source:
            self.append(source, title="")

    # ------------------------------------------------------------------
    def gensym(self) -> str:
        self._sym += 1
        return f"g{self._sym:06d}"

    def _new_file(self, nodes: list[Node]) -> BookFile:
        self._file_no += 1
        return BookFile(f"p{self._file_no:04d}", nodes)

    @property
    def identifier(self) -> str:
        """同じ本からは同じ ID を作る（Kindle 等で再変換したとき上書きされるように）。"""
        key = "aozora2epub:" + "|".join(self.sources) + "|" + (self.title or "")
        return str(uuid.uuid5(uuid.NAMESPACE_URL, key))

    # ------------------------------------------------------------------
    def _load(self, source: str) -> tuple[str, str | None]:
        """(XHTML, 画像の基準 URL/パス) を返す。"""
        src = normalize_source(source)
        if "<" in src and not re.match(r"https?://", src):
            return f'<div class="main_text">{src}</div>', None
        if re.search(r"/card\d+\.html$", src) and re.match(r"https?://", src):
            self.log(f"図書カードを読み込み中: {src}")
            card = self.fetcher.get_text(src)
            xhtml_url = _find_xhtml_link(card)
            if not xhtml_url:
                raise SourceError(f"図書カードに XHTML 版へのリンクが見つかりません: {src}")
            src = urllib.parse.urljoin(src, xhtml_url)
        self.log(f"本文を読み込み中: {src}")
        self.sources.append(src)
        return self.fetcher.get_text(src), src

    def _fetch_asset(self, url: str, dest: str) -> None:
        if dest in self.assets:
            return
        try:
            data, _ = self.fetcher.get_bytes(url)
        except FetchError as e:
            self.log(f"  警告: 画像を取得できませんでした ({e})")
            data = _PLACEHOLDER_PNG
        self.assets[dest] = data

    def append(
        self,
        source: str,
        *,
        title: str | None = None,
        use_subtitle: bool = False,
        title_level: int = 2,
        title_html: str | None = None,
    ) -> "Book":
        """本の内容を追加する（合本の作成）。

        title       章タイトル。省略時は追加する本のタイトル。"" なら見出しを付けない。
        use_subtitle  章タイトルにサブタイトルを使う。
        title_level 章タイトルの見出しレベル (1〜6)。
        title_html  章タイトルの代わりに先頭へ挿入する XHTML。
        """
        markup, base = self._load(source)
        doc = AozoraDocument.from_html(markup, self.gensym)

        if self.fetch_assets:
            for path in doc.gaiji:
                self._fetch_asset(AOZORA_GAIJI_URL + path, "gaiji/" + path)
            if base:
                for src, local in doc.figures:
                    self._fetch_asset(_join(base, src), "images/" + local)

        files = [self._new_file(nodes) for nodes in doc.split()]

        part_title: str | None = None
        if title_html is not None:
            head = AozoraDocument.from_html(f'<div class="main_text">{title_html}</div>', self.gensym)
            if not files:
                files.append(self._new_file([]))
            files[0].nodes[:0] = head.contents
        else:
            if title is None:
                part_title = (doc.subtitle if use_subtitle else None) or doc.title
            elif title != "":
                part_title = title
            if files and part_title:
                level = min(max(int(title_level or 2), 1), 6)
                h = parse("").new_tag(f"h{level}", id=self.gensym())
                h.string = part_title
                files[0].nodes.insert(0, h)

        self.files.extend(files)
        self._toc = None
        if not self.title:
            self.title = doc.title
        if not self.author:
            self.author = doc.author
        self._add_note("bib", part_title, doc.bib_info)
        self._add_note("n-notes", part_title, doc.notation_notes)
        return self

    def add_tobira(self, title: str) -> "Book":
        """中扉（独立したページの大見出し）を追加する。"""
        import html as _html
        return self.append(f'<h1 class="tobira">{_html.escape(title)}</h1>')

    def _add_note(self, kind: str, part_title: str | None, text: str) -> None:
        if not text:
            return
        import html as _html
        head = f'<h5 class="{kind}">{_html.escape(part_title)}</h5>' if part_title else ""
        if kind == "bib":
            if self.bib_info is None:
                return
            sep = "<br/>" if self.bib_info else ""
            self.bib_info += sep + head + text
        else:
            sep = "<br/>" if self.notation_notes else ""
            self.notation_notes += sep + head + text

    # ------------------------------------------------------------------
    def toc(self) -> list[TocEntry]:
        if self._toc is None:
            self._toc = _make_toc(self.files)
        return self._toc

    def as_html(self) -> str:
        return "".join(f.as_html() for f in self.files)

    # ------------------------------------------------------------------
    def to_epub(self, output: str | Path | None = None, *, cover: str | Path | bytes | None = None) -> Path:
        """EPUB を書き出してそのパスを返す。"""
        from .epub import write_epub
        path = Path(output) if output else Path(safe_filename(self.title or "book") + ".epub")
        write_epub(self, path, cover=cover)
        return path

    def save(
        self,
        output: str | Path | None = None,
        *,
        formats: Sequence[str] = ("epub", "azw3"),
        outdir: str | Path | None = None,
        cover: str | Path | bytes | None = None,
        auto_cover: bool = True,
        ebook_convert: str | None = None,
        font: str | None = None,
    ) -> list[Path]:
        """EPUB と Kindle 形式をまとめて書き出す。書き出したファイルのリストを返す。

        formats     "epub", "azw3", "mobi" から選ぶ（既定は EPUB と AZW3）。
        cover       表紙画像 (JPEG/PNG)。省略時は auto_cover=True なら自動生成する。
        """
        from .convert import export
        return export(
            self, output=output, formats=formats, outdir=outdir, cover=cover,
            auto_cover=auto_cover, ebook_convert=ebook_convert, font=font, log=self.log,
        )


def safe_filename(name: str, max_len: int = 120) -> str:
    """Windows でも使えるファイル名にする。"""
    table = str.maketrans({'\\': '＼', '/': '／', ':': '：', '*': '＊', '?': '？',
                           '"': '”', '<': '＜', '>': '＞', '|': '｜'})
    name = re.sub(r"[\x00-\x1f]", "", name.translate(table)).strip().rstrip(".")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", name):
        name = "_" + name
    return name[:max_len] or "book"


def _find_xhtml_link(card_html: str) -> str | None:
    soup = parse(card_html)
    for a in soup.find_all("a", href=True):
        if a.get_text().strip() == "いますぐXHTML版で読む":
            return a["href"]
    for a in soup.find_all("a", href=True):
        if re.search(r"files/\d+_\d+\.html$", a["href"]):
            return a["href"]
    return None


def _make_toc(files: list[BookFile]) -> list[TocEntry]:
    items: list[tuple[Tag, str]] = [
        (n, f.name) for f in files for n in f.nodes if is_header(n, "123456789")
    ]
    pos = 0

    def walk(level: int) -> list[TocEntry]:
        nonlocal pos
        cur: list[TocEntry] = []
        while pos < len(items):
            e, fname = items[pos]
            lev = int(e.name[1])
            if lev > level:
                children = walk(lev)
                if cur and cur[-1].level < lev:
                    cur[-1].children.extend(children)
                else:
                    cur.extend(children)
                continue
            if lev < level:
                return cur
            pos += 1
            title = re.sub(r"\s+", " ", e.get_text()).strip()
            cur.append(TocEntry(lev, e.get("id", ""), title, fname))
        return cur

    return walk(1)
