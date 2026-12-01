# Aozora2Epub (Python port)
# Original Perl version: Copyright (c) 2024- Yoshimasa Ueno
#   https://github.com/saltyduck/Aozora2Epub
# 2026-12: Rewritten in Python from the Perl version, with modifications.
#   See README.md ("Perl 版からの主な変更点") for the list of changes.
# This file is free software; you can redistribute it and/or modify it under
# the same terms as Perl 5 itself (GPL-1.0-or-later OR Artistic-1.0-Perl). See LICENSE.
"""aozora2epub のテスト（Perl 版 t/*.t の移植＋α）。

    python -m unittest discover -s tests
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from aozora2epub import Book  # noqa: E402
from aozora2epub.book import AOZORA_GAIJI_URL, normalize_source, safe_filename  # noqa: E402
from aozora2epub.cli import RecipeItem, parse_recipe  # noqa: E402
from aozora2epub.convert import find_ebook_convert, parse_formats  # noqa: E402
from aozora2epub.fetch import Fetcher  # noqa: E402
from aozora2epub.gaiji import conv_gaiji_title_author  # noqa: E402
from aozora2epub.xhtml import AozoraDocument  # noqa: E402

DATA = Path(__file__).resolve().parent / "data"


class LocalFetcher(Fetcher):
    """外字画像をネットワークではなく tests/data/gaiji から読む。"""

    def get_bytes(self, url_or_path):
        if str(url_or_path).startswith(AOZORA_GAIJI_URL):
            url_or_path = DATA / "gaiji" / str(url_or_path)[len(AOZORA_GAIJI_URL):]
        return super().get_bytes(url_or_path)


def norm(s: str) -> str:
    """空白の有無と <br/> の書き方の違いを無視して比較するための正規化。"""
    s = re.sub(r"\s+", "", s)
    return s.replace("<br/>", "<br>").replace("/>", ">")


def files_html(markup: str) -> list[str]:
    book = Book(markup, fetch_assets=False)
    return [f.as_html() for f in book.files]


def book_html(markup: str) -> str:
    return "".join(files_html(markup))


class TestGaijiReplace(unittest.TestCase):
    cases = [
        ("simple unicode", '※<span class="notes">［＃「てへん＋去」、U+62BE、369-2］</span>', "抾"),
        ("non gaiji note", 'あああ<span class="notes">［＃ あああはママ］</span>',
         'あああ<span class="notes">［＃ あああはママ］</span>'),
        ("within ruby",
         '嘴<ruby><rb>鸚※</rb><rp>（</rp><rt>おうむ</rt><rp>）</rp></ruby><span class="notes">［＃「母＋鳥」、U+4CC7、217-9］</span>のごとく',
         "嘴<ruby><rb>鸚䳇</rb><rp>（</rp><rt>おうむ</rt><rp>）</rp></ruby>のごとく"),
        ("corrupted ruby",
         '嘴<ruby><rb>鸚</rb><rp>（</rp><rt>おうむ</rt><rp>）</rp></ruby><span class="notes">［＃「母＋鳥」、U+4CC7、217-9］</span>のごとく',
         '嘴<ruby><rb>鸚</rb><rp>（</rp><rt>おうむ</rt><rp>）</rp></ruby><span class="notes">［＃「母＋鳥」、U+4CC7、217-9］</span>のごとく'),
        ("within ruby 2",
         '人里に出て<ruby><rb>※腹</rb><rp>（</rp><rt>きょうふく</rt><rp>）</rp></ruby><span class="notes">［＃「木＋号」、U+67B5、532-2］</span>を充たしたい',
         "人里に出て<ruby><rb>枵腹</rb><rp>（</rp><rt>きょうふく</rt><rp>）</rp></ruby>を充たしたい"),
        ("simple jis", '※<span class="notes">［＃「火＋華」、第3水準1-87-62］</span>', "燁"),
        ("simple jis 2", '※<span class="notes">［＃「さんずい＋鼾のへん」、第4水準2-79-37］</span>', "濞"),
        ("corrupted jis", 'ああ<span class="notes">［＃「さんずい＋鼾のへん」、第4水準2-79-37］</span>',
         'ああ<span class="notes">［＃「さんずい＋鼾のへん」、第4水準2-79-37］</span>'),
        ("image gaiji in rb",
         '博物学者は<ruby><rb>※<img src="../../../gaiji/1-91/1-91-65.png" alt="※(「虫＋斯」、第3水準1-91-65)" class="gaiji" /></rb><rp>（</rp><rt>けむし</rt><rp>）</rp></ruby><span class="notes">［＃「虫＋占」、U+86C5、18-5］</span>の変じ',
         "博物学者は<ruby><rb>蛅蟖</rb><rp>（</rp><rt>けむし</rt><rp>）</rp></ruby>の変じ"),
        ("kindle font broken jis", '<img src="../../../gaiji/1-90/1-90-61.png" />',
         '<img src="../gaiji/1-90/1-90-61.png"/>'),
        ("kindle font broken jis 2", '<img src="../../../gaiji/2-15/2-15-73.png" />',
         '<img src="../gaiji/2-15/2-15-73.png"/>'),
        ("kindle font broken jis 3", '<img src="../../../gaiji/1-06/1-06-88.png" />',
         '<img src="../gaiji/1-06/1-06-88.png"/>'),
        ("kindle font broken unicode over 0xffff",
         '※<span class="notes">［＃「あああ」、U+1F130、369-2］</span>',
         '※<span class="notes">［＃「あああ」、U+1F130、369-2］</span>'),
        ("over 0xffff but ok", '※<span class="notes">［＃「あああ」、U+2a2b2、369-2］</span>', "\U0002a2b2"),
    ] + [
        (f"kindle font broken unicode {u}", f'※<span class="notes">［＃「あああ」、U+{u}、369-2］</span>',
         f'※<span class="notes">［＃「あああ」、U+{u}、369-2］</span>')
        for u in ("2152", "2189", "26BD", "26BE", "3244")
    ]

    def test_cases(self):
        for name, html, expected in self.cases:
            with self.subTest(name):
                self.assertEqual(book_html(html), expected)


class TestTitleAuthorGaiji(unittest.TestCase):
    cases = [
        ("大倉※［＃「火＋華」、第3水準1-87-62］子", "大倉燁子"),
        ("※［＃「さんずい＋（壥－土へん－厂）」、第3水準1-87-25］上漁史", "濹上漁史"),
        ("勇士ウ※［＃小書き片仮名ヲ］ルター", "勇士ウ※［＃小書き片仮名ヲ］ルター"),
        ("歌　※［＃ローマ数字1、1-13-21］・※［＃ローマ数字2、1-13-22］", "歌　Ⅰ・Ⅱ"),
        ("（２［＃「２」はローマ数字、1-13-22］）", "（Ⅱ）"),
        ("たま※［＃「ころもへん＋攀」、U+897B］", "たま襻"),
        ("失※［＃「人がしら／二／心」、U+2B779、表紙］術講義", "失※［＃「人がしら／二／心」、U+2B779、表紙］術講義"),
        ("あいうえお", "あいうえお"),
    ]

    def test_cases(self):
        for src, expected in self.cases:
            with self.subTest(src):
                self.assertEqual(conv_gaiji_title_author(src), expected)


class TestOkuzuke(unittest.TestCase):
    def bib(self, html):
        return AozoraDocument.from_html(html, lambda: "g").bib_info

    def test_normal(self):
        html = ('<div class="bibliographical_information">\n<hr>\n<br>\n奥付<br>\n'
                "ボランティアの皆さんです。<br>\n<br>\n<br>\n</div>")
        self.assertEqual(norm(self.bib(html)), norm("奥付<br />ボランティアの皆さんです。"))

    def test_zenkaku_indent(self):
        html = ('<div class="bibliographical_information">\n<hr>\n<br>\n底本\n<br>\n　　　1985<br>\n'
                "ボランティアの皆さんです。<br>\n<br>\n</div>")
        got = self.bib(html)
        self.assertIn("　　　1985", got)
        self.assertTrue(got.startswith("底本"))
        self.assertTrue(got.endswith("ボランティアの皆さんです。"))


class TestSplit(unittest.TestCase):
    def check(self, html, expected):
        self.assertEqual([norm(x) for x in files_html(html)], [norm(x) for x in expected])

    def test_beginning_br(self):
        self.check("<br/><br />あいうえお", ["あいうえお"])

    def test_o_midashi(self):
        self.check('あ<br/>\n<h3 class="o-midashi">\n  <a class="midashi_anchor" id="midashi001">見出し</a>\n</h3>\nあいう',
                   ["あ", '<br /><h3 class="o-midashi" id="midashi001">見出し</h3> あいう'])

    def test_naka_midashi_no_split(self):
        self.check('あ<br/>\n<h4 class="naka-midashi">\n  <a class="midashi_anchor" id="midashi001">見出し</a>\n</h4>\nあいう',
                   ['あ<br /><h4 class="naka-midashi" id="midashi001">見出し</h4> あいう'])

    def test_consecutive_headers(self):
        html = ('<h1 id="h1">header1</h1>\n<h2 id="h11">header1-1</h2>\n<h3 id="h111">header1-1-1</h3>aaa<br />\n'
                '<h2 id="h12">header1-2</h2>\n<h3 id="h121">header1-2-1</h3>bbb<br />')
        self.check(html, [
            '<h1 id="h1">header1</h1><h2 id="h11">header1-1</h2><h3 id="h111">header1-1-1</h3>aaa',
            '<br /><h2 id="h12">header1-2</h2><h3 id="h121">header1-2-1</h3>bbb<br />',
        ])

    def test_dokuritu_tobira(self):
        html = ('あ\n<span class="notes">［＃改丁］</span><br />\n<span class="notes">［＃ページの左右中央］</span><br />\n'
                '<br />\n<br />\n<div class="jisage_7" style="margin-left: 7em"><h3 class="o-midashi">'
                '<a class="midashi_anchor" id="midashi260">昭和十八年</a></h3></div>\n<br />\n<br />\n'
                '<span class="notes">［＃改丁］</span><br />\n<br />いうえ')
        self.check(html, [
            "あ",
            '<br /><br /><br /><br /><h3 class="o-midashi" id="midashi260" style="text-indent: 7em">昭和十八年</h3><br /><br />',
            "<br /><br />いうえ",
        ])

    def test_jisage_header(self):
        html = ('<br />\n<div class="jisage_2" style="margin-left: 2em">\n  <h3 class="o-midashi">'
                '<a class="midashi_anchor" id="midashi560">先生と私</a></h3>\n</div>\n<br />')
        self.check(html, ['<h3 class="o-midashi" id="midashi560" style="text-indent: 2em">先生と私</h3><br />'])

    def test_figure_caption(self):
        got = book_html('<img class="illustration" src="fig4990_07.png" alt="XXX の図" /><br />\n'
                        '<span class="caption">XXX</span><br />')
        self.assertRegex(got, r'^<figure><img [^>]*src="\.\./images/fig4990_07\.png"[^>]*/><figcaption class="caption">XXX</figcaption></figure>')

    def test_vertical_styles(self):
        self.assertEqual(book_html('<div style="margin-left: 3em">あ</div>'), '<div style="margin-top: 3em">あ</div>')
        self.assertEqual(book_html('<div style="margin-right: 3em">あ</div>'), '<div style="margin-bottom: 3em">あ</div>')
        self.assertEqual(book_html('<div style="width: 8em">あ</div>'), '<div style="height: 8em">あ</div>')


class TestToc(unittest.TestCase):
    def test_h3_h4(self):
        html = ('<div class="jisage_4" style="margin-left: 6em"><h3 class="o-midashi"><a class="midashi_anchor" id="m10">いち</a></h3></div>\n'
                '<div class="jisage_6" style="margin-left: 6em"><h4><a class="midashi_anchor" id="m10-1">いちのいち</a></h4></div>\nあいう\n'
                '<div class="jisage_6" style="margin-left: 6em"><h4><a class="midashi_anchor" id="m10-2">いちのに</a></h4></div>\nかきく\n'
                '<div class="jisage_4" style="margin-left: 6em"><h3 class="o-midashi"><a class="midashi_anchor" id="m11">に</a></h3></div>\nえお')
        book = Book(html, fetch_assets=False)
        toc = book.toc()
        self.assertEqual([t.title for t in toc], ["いち", "に"])
        self.assertEqual([t.id for t in toc], ["m10", "m11"])
        self.assertEqual([c.title for c in toc[0].children], ["いちのいち", "いちのに"])
        self.assertEqual(toc[0].file, book.files[0].name)
        self.assertEqual(toc[1].file, book.files[1].name)

    def test_h4_only_same_file(self):
        html = ('<h4><a id="a">いち</a></h4>あいう<h4><a id="b">に</a></h4>えお')
        book = Book(html, fetch_assets=False)
        self.assertEqual([t.title for t in book.toc()], ["いち", "に"])
        self.assertEqual(len(book.files), 1)


class TestGappon(unittest.TestCase):
    def test_append_titles(self):
        book = Book(fetch_assets=False)
        book.add_tobira("第一部")
        book.append(str(DATA / "01" / "files" / "01_000.html"))
        book.append(str(DATA / "02" / "files" / "02_000.html"), title="改題")
        book.append(str(DATA / "03" / "files" / "03_000.html"), title="")
        toc = book.toc()
        self.assertEqual(toc[0].title, "第一部")
        titles = [c.title for c in toc[0].children]
        self.assertEqual(titles[0], "テスト１")
        self.assertIn("改題", titles)
        self.assertEqual(book.title, "テスト１")
        self.assertIn("テスト１", book.bib_info)


class TestHelpers(unittest.TestCase):
    def test_normalize_source(self):
        self.assertEqual(normalize_source("000879/card127.html"),
                         "https://www.aozora.gr.jp/cards/000879/card127.html")
        self.assertEqual(normalize_source("cards/000879/files/127_15260.html"),
                         "https://www.aozora.gr.jp/cards/000879/files/127_15260.html")
        with self.assertRaises(ValueError):
            normalize_source("羅生門")

    def test_safe_filename(self):
        self.assertEqual(safe_filename('何が"問題"か?'), "何が”問題”か？")
        self.assertEqual(safe_filename("a/b:c"), "a／b：c")

    def test_parse_formats(self):
        self.assertEqual(parse_formats("EPUB, kindle"), ["epub", "azw3"])
        self.assertEqual(parse_formats("all"), ["epub", "azw3", "mobi"])
        with self.assertRaises(ValueError):
            parse_formats("pdf")

    def test_recipe(self):
        r = parse_recipe([
            "# 作品集", "title: 作品集", "著者：だれか", "サブタイトル: はい", "形式: epub",
            "* 第一部", "000879/card179.html  # 藪の中", "000879/card127.html | 羅生門",
            "000879/card127.html |", "https://www.aozora.gr.jp/cards/000879/card127.html | あとがき | １",
        ])
        self.assertEqual((r.title, r.author, r.use_subtitle, r.formats), ("作品集", "だれか", True, "epub"))
        self.assertEqual(r.items, [
            RecipeItem("tobira", "第一部"),
            RecipeItem("book", "000879/card179.html"),
            RecipeItem("book", "000879/card127.html", "羅生門"),
            RecipeItem("book", "000879/card127.html", ""),
            RecipeItem("book", "https://www.aozora.gr.jp/cards/000879/card127.html", "あとがき", 1),
        ])
        with self.assertRaises(ValueError):
            parse_recipe(["000879/card127.html | あとがき | 大"])


class TestEpubOutput(unittest.TestCase):
    def test_epub_structure(self):
        book = Book(str(DATA / "01" / "files" / "01_000.html"), fetcher=LocalFetcher(use_cache=False))
        self.assertEqual(book.assets["gaiji/1-90/1-90-61.png"], (DATA / "gaiji/1-90/1-90-61.png").read_bytes())
        with tempfile.TemporaryDirectory() as d:
            path = book.to_epub(Path(d) / "out.epub", cover=DATA / "cover.jpg")
            with zipfile.ZipFile(path) as z:
                first = z.infolist()[0]
                self.assertEqual(first.filename, "mimetype")
                self.assertEqual(first.compress_type, zipfile.ZIP_STORED)
                names = set(z.namelist())
                for n in ("EPUB/content.opf", "EPUB/nav.xhtml", "EPUB/toc.ncx", "EPUB/cover.jpg",
                          "EPUB/text/cover_page.xhtml", "EPUB/images/fig0.png", "EPUB/text/okuzuke.xhtml"):
                    self.assertIn(n, names)
                # すべての XHTML / XML が整形式であること
                import xml.dom.minidom
                for n in names:
                    if n.endswith((".xhtml", ".opf", ".ncx", ".xml")):
                        xml.dom.minidom.parseString(z.read(n))
                opf = z.read("EPUB/content.opf").decode()
                for n in names:
                    if n.startswith("EPUB/") and n not in ("EPUB/content.opf",):
                        self.assertIn(f'href="{n[5:]}"', opf, n)

    @unittest.skipUnless(find_ebook_convert(), "Calibre (ebook-convert) が無い")
    def test_cli_epub_and_azw3(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run(
                [sys.executable, "-m", "aozora2epub", "-q", "-d", d, "-o", "test",
                 str(DATA / "03" / "files" / "03_000.html")],
                cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue((Path(d) / "test.epub").is_file())
            self.assertTrue((Path(d) / "test.azw3").is_file())


if __name__ == "__main__":
    unittest.main()
