# Aozora2Epub (Python port)
# Original Perl version: Copyright (c) 2024- Yoshimasa Ueno
#   https://github.com/saltyduck/Aozora2Epub
# 2026-12: Rewritten in Python from the Perl version, with modifications.
#   See README.md ("Perl 版からの主な変更点") for the list of changes.
# This file is free software; you can redistribute it and/or modify it under
# the same terms as Perl 5 itself (GPL-1.0-or-later OR Artistic-1.0-Perl). See LICENSE.
"""青空文庫 XHTML の解析と、EPUB 用への整形。"""
from __future__ import annotations

import html
import posixpath
import re
from dataclasses import dataclass, field
from typing import Callable, Iterable

from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from bs4.element import PageElement

from .gaiji import char_from_note, conv_gaiji_title_author, kindle_jis2chr

Node = PageElement  # Tag または NavigableString


def _parser() -> str:
    try:
        import lxml  # noqa: F401
        return "lxml"
    except ImportError:
        return "html.parser"


def parse(markup: str) -> BeautifulSoup:
    return BeautifulSoup(markup, _parser())


def classes(tag: Tag) -> str:
    c = tag.get("class") or []
    return " ".join(c) if isinstance(c, list) else str(c)


def node_to_html(node: Node) -> str:
    """ノードを XHTML として妥当な文字列にする。"""
    if isinstance(node, Tag):
        return node.decode(formatter="minimal")
    if isinstance(node, Comment) or not isinstance(node, NavigableString):
        return ""
    if type(node) is not NavigableString:  # Doctype, CData, ProcessingInstruction など
        return ""
    return html.escape(str(node), quote=False)


def nodes_to_html(nodes: Iterable[Node]) -> str:
    return "".join(node_to_html(n) for n in nodes)


def is_empty(node: Node) -> bool:
    """空白文字だけのテキスト、または <br/>。"""
    if isinstance(node, Tag):
        return node.name == "br"
    return isinstance(node, NavigableString) and str(node).strip() == ""


def is_header(node: Node, levels: str = "123456") -> bool:
    return isinstance(node, Tag) and re.fullmatch(f"h[{levels}]", node.name or "") is not None


def _is_chuuki(node: Node) -> bool:
    return isinstance(node, Tag) and node.name == "span" and "notes" in classes(node)


def _is_pagebreak(node: Node) -> bool:
    return _is_chuuki(node) and re.search(r"＃改丁|＃改ページ", node.get_text()) is not None


def _is_center_chuuki(node: Node) -> bool:
    return _is_chuuki(node) and "＃ページの左右中央" in node.get_text()


_GAIJI_IMG_RE = re.compile(r"/(gaiji/\d-\d+/(\d)-(\d\d)-(\d\d)\.png)$")


def safe_asset_path(src: str) -> str:
    """画像の src を EPUB 内で安全な相対パスにする（../ などを除去）。"""
    p = posixpath.normpath(src.replace("\\", "/"))
    p = re.sub(r"^(\.\./|\./|/)+", "", p)
    p = p.replace("..", "_")
    return p or "image"


@dataclass
class AozoraDocument:
    """1 冊分の青空文庫 XHTML を解析した結果。"""

    title: str | None = None
    subtitle: str | None = None
    author: str | None = None
    contents: list[Node] = field(default_factory=list)
    bib_info: str = ""
    notation_notes: str = ""
    gaiji: list[str] = field(default_factory=list)  # 例: "1-90/1-90-61.png"
    figures: list[tuple[str, str]] = field(default_factory=list)  # (元の src, EPUB 内パス)

    # ------------------------------------------------------------------
    @classmethod
    def from_html(cls, markup: str, gensym: Callable[[], str]) -> "AozoraDocument":
        doc = cls()
        soup = parse(markup)

        def text_of(sel: str) -> str | None:
            t = soup.select_one(sel)
            return t.get_text().strip() if t else None

        doc.title = conv_gaiji_title_author(text_of("h1.title"))
        doc.subtitle = conv_gaiji_title_author(text_of("h2.subtitle"))
        doc.author = conv_gaiji_title_author(text_of("h2.author"))

        bib = soup.select_one("div.bibliographical_information")
        if bib is not None:
            doc.bib_info = _process_bibinfo(bib)
        nn = soup.select_one("body > div.notation_notes")
        if nn is not None:
            doc.notation_notes = node_to_html(nn)

        main = soup.select_one("div.main_text")
        if main is None:
            body = soup.body or soup
            main = body
        for c in main.find_all(string=lambda s: isinstance(s, Comment)):
            c.extract()

        # 画像（外字画像と挿絵）
        for img in main.find_all("img"):
            _process_img(soup, img, doc)
        main.smooth()

        # 縦書き用にスタイルを読み替える
        for div in main.find_all("div", style=lambda s: s and "width" in s):
            div["style"] = re.sub(r"(?<![-\w])width:", "height:", div["style"])

        for level in range(1, 6):
            for h in main.find_all(f"h{level}"):
                _process_header(h, main, gensym)

        for div in main.find_all("div", style=lambda s: s and "margin" in s):
            st = div["style"].replace("margin-left", "margin-top").replace("margin-right", "margin-bottom")
            div["style"] = st

        # ［＃「…」、U+XXXX…］ などの外字注記を文字に置き換える
        for span in main.select("span.notes"):
            _process_gaiji_note(span)
        main.smooth()

        contents = [c.extract() for c in list(main.contents)]
        while contents and is_empty(contents[0]):
            contents.pop(0)
        doc.contents = contents
        return doc

    # ------------------------------------------------------------------
    def split(self) -> list[list[Node]]:
        """改ページ注記や大見出し・中見出し（h1〜h3）の位置でファイルを分割する。"""
        files: list[list[Node]] = []
        cur: list[Node] = []
        contents = list(self.contents)
        while contents:
            c = contents.pop(0)
            if not isinstance(c, Tag):
                cur.append(c)
                continue
            if _is_pagebreak(c):
                if cur:
                    files.append(cur)
                cur = []
                continue
            if is_header(c, "123"):
                # 見出し直前の <br/> や空白は新しいファイルの先頭に移す
                newcur: list[Node] = []
                while cur and (is_empty(cur[-1]) or _is_center_chuuki(cur[-1])):
                    last = cur.pop()
                    if not _is_center_chuuki(last):
                        newcur.append(last)
                if cur:
                    files.append(cur)
                newcur.append(c)
                # 連続する見出しでは区切らない
                while contents:
                    c1 = contents.pop(0)
                    if not isinstance(c1, Tag):
                        newcur.append(c1)
                        if is_empty(c1):  # 見出し間の改行だけのテキストは読み飛ばす
                            continue
                        break
                    if _is_pagebreak(c1):
                        if newcur:
                            files.append(newcur)
                        newcur = []
                        break
                    newcur.append(c1)
                    if not (is_empty(c1) or is_header(c1, "123")):
                        break
                cur = newcur
                continue
            cur.append(c)
        if cur:
            files.append(cur)
        return files


def _process_bibinfo(div: Tag) -> str:
    for hr in div.find_all("hr"):
        hr.decompose()
    nodes = [n for n in div.contents if not isinstance(n, Comment)]
    while nodes and is_empty(nodes[0]):
        nodes.pop(0)
    while nodes and is_empty(nodes[-1]):
        nodes.pop()
    return nodes_to_html(nodes).strip()


def _process_img(soup: BeautifulSoup, img: Tag, doc: AozoraDocument) -> None:
    src = img.get("src") or ""
    m = _GAIJI_IMG_RE.search(src)
    if m:
        ch = kindle_jis2chr(int(m.group(2)), int(m.group(3)), int(m.group(4)))
        if ch:
            img.replace_with(NavigableString(ch))
            return
        img["src"] = "../" + m.group(1)
        path = m.group(1)[len("gaiji/"):]
        if path not in doc.gaiji:
            doc.gaiji.append(path)
        return
    if not src or re.match(r"(https?:|data:)", src):
        return

    # 通常の挿絵
    local = safe_asset_path(src)
    img["src"] = "../images/" + local
    if not img.get("alt"):
        img["alt"] = ""
    if (src, local) not in doc.figures:
        doc.figures.append((src, local))

    # <img/><br/><span class="caption">…</span> を <figure> にまとめる
    def next_elem(node):
        n = node.next_sibling
        skipped = []
        while isinstance(n, NavigableString) and type(n) is NavigableString and not str(n).strip():
            skipped.append(n)
            n = n.next_sibling
        return n, skipped

    br, ws1 = next_elem(img)
    if not (isinstance(br, Tag) and br.name == "br"):
        return
    cap, ws2 = next_elem(br)
    if not (isinstance(cap, Tag) and cap.name == "span" and "caption" in classes(cap)):
        return
    fig = soup.new_tag("figure")
    img.replace_with(fig)
    fig.append(img)
    for n in ws1 + ws2:
        n.extract()
    br.decompose()
    cap.extract()
    cap.name = "figcaption"
    fig.append(cap)


def _process_header(h: Tag, main: Tag, gensym: Callable[[], str]) -> None:
    # <hx><a id="xxx">ttt</a></hx> → <hx id="xxx">ttt</hx>
    a = h.find("a")
    if a is not None:
        if a.get("id"):
            h["id"] = a["id"]
        a.unwrap()
    if not h.get("id"):
        h["id"] = gensym()

    # <div class="jisage_N" style="margin-left: Nem"><hx> → <hx style="text-indent: Nem">
    parent = h.parent
    if (
        isinstance(parent, Tag)
        and parent is not main
        and parent.name == "div"
        and re.search(r"jisage_\d+", classes(parent))
    ):
        indent = (parent.get("style") or "").replace("margin-left:", "text-indent:")
        if h.get("style"):
            indent = (indent + " " + h["style"]).strip()
        if indent:
            h["style"] = indent
        others = [c for c in parent.contents if c is not h and not is_empty(c)]
        if not others:
            parent.replace_with(h.extract())
        else:
            parent.insert_before(h.extract())


def _process_gaiji_note(span: Tag) -> None:
    m = re.search(r"［＃[^］]+?、([^］]+)］", span.get_text())
    if not m:
        return
    ch = char_from_note(m.group(1))
    if not ch:
        return
    # 直前の ※ を文字に置き換える
    left = span.previous_sibling
    if left is None:
        return
    if isinstance(left, NavigableString):
        if type(left) is NavigableString and str(left).endswith("※"):
            left.replace_with(NavigableString(str(left)[:-1] + ch))
            span.decompose()
        return
    if isinstance(left, Tag) and left.name == "ruby":
        rb = left.find("rb")
        if rb is None:
            return
        s = rb.get_text()
        if "※" in s:
            rb.clear()
            rb.append(NavigableString(s.replace("※", ch, 1)))
            span.decompose()
