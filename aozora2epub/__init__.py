# Aozora2Epub (Python port)
# Original Perl version: Copyright (c) 2024- Yoshimasa Ueno
#   https://github.com/saltyduck/Aozora2Epub
# 2026-12: Rewritten in Python from the Perl version, with modifications.
#   See README.md ("Perl 版からの主な変更点") for the list of changes.
# This file is free software; you can redistribute it and/or modify it under
# the same terms as Perl 5 itself (GPL-1.0-or-later OR Artistic-1.0-Perl). See LICENSE.
"""aozora2epub - 青空文庫の作品を EPUB / Kindle (AZW3) に変換する。

    from aozora2epub import Book

    book = Book("000879/card127.html")        # 羅生門
    book.save()                                # 羅生門.epub と 羅生門.azw3 を出力

    # 合本
    book = Book(title="芥川竜之介作品集")
    book.append("000879/card179.html")        # 藪の中
    book.append("000879/card127.html")        # 羅生門
    book.save(formats=["epub"])
"""

__version__ = "1.0.0"

from .book import Book, SourceError, TocEntry  # noqa: E402
from .convert import ConvertError, epub_to_kindle, export, find_ebook_convert  # noqa: E402
from .fetch import FetchError, clear_cache  # noqa: E402

__all__ = [
    "Book",
    "TocEntry",
    "SourceError",
    "FetchError",
    "ConvertError",
    "export",
    "epub_to_kindle",
    "find_ebook_convert",
    "clear_cache",
    "__version__",
]
