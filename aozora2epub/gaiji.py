# Aozora2Epub (Python port)
# Original Perl version: Copyright (c) 2024- Yoshimasa Ueno
#   https://github.com/saltyduck/Aozora2Epub
# 2026-12: Rewritten in Python from the Perl version, with modifications.
#   See README.md ("Perl 版からの主な変更点") for the list of changes.
# This file is free software; you can redistribute it and/or modify it under
# the same terms as Perl 5 itself (GPL-1.0-or-later OR Artistic-1.0-Perl). See LICENSE.
"""外字（JIS X 0213 / Unicode 注記）を通常の文字へ置き換えるためのユーティリティ。

Kindle のフォントで正しく表示できない文字は置き換えずに None を返し、
画像外字のまま残す。
"""
from __future__ import annotations

import re

# Kindle のフォントで表示が崩れる JIS X 0213 の面区点
_KINDLE_BROKEN_JIS = {
    (1, 6, 88),   # 半濁点付きカタカナ「フ」: Kindle では 2 文字に見えてしまう
    (1, 90, 61),
    (2, 15, 73),
}

# Kindle のフォントで表示が崩れる Unicode コードポイント
_KINDLE_BROKEN_UNICODE = {0x2152, 0x2189, 0x26BD, 0x26BE, 0x3244}

# U+FFFF を超える範囲で Kindle のフォントが持っている文字
_KINDLE_OK_OVER_FFFF = {
    0x20D58, 0x20E97, 0x20ED7, 0x210E4, 0x2124F, 0x2296B,
    0x22D07, 0x22E42, 0x22FEB, 0x233FE, 0x23CBE, 0x249AD,
    0x24E04, 0x24FF2, 0x2546E, 0x2567F, 0x259CC, 0x2688A,
    0x279B4, 0x280E9, 0x28E17, 0x29170, 0x2A2B2,
}


def jisx0213_to_char(men: int, ku: int, ten: int) -> str | None:
    """JIS X 0213 の面区点を Unicode 文字列に変換する。変換できなければ None。"""
    try:
        raw = bytes([ku + 0xA0, ten + 0xA0])
    except ValueError:
        return None
    if men == 2:
        raw = b"\x8f" + raw
    try:
        return raw.decode("euc_jis_2004")
    except UnicodeDecodeError:
        return None


def kindle_jis2chr(men: int, ku: int, ten: int) -> str | None:
    if (men, ku, ten) in _KINDLE_BROKEN_JIS:
        return None
    return jisx0213_to_char(men, ku, ten)


def kindle_unicode_hex2chr(unicode_hex: str) -> str | None:
    try:
        code = int(unicode_hex, 16)
    except ValueError:
        return None
    if code in _KINDLE_BROKEN_UNICODE:
        return None
    if code > 0xFFFF and code not in _KINDLE_OK_OVER_FFFF:
        return None
    try:
        return chr(code)
    except ValueError:
        return None


def char_from_note(desc: str) -> str | None:
    """注記の説明部分（「U+4CC7、217-9」「第3水準1-87-62」など）から文字を得る。"""
    m = re.search(r"U\+([A-Fa-f0-9]+)", desc)
    if m:
        return kindle_unicode_hex2chr(m.group(1))
    m = re.search(r"第\d水準(\d)-(\d+)-(\d+)", desc)
    if m:
        return kindle_jis2chr(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return None


_TITLE_GAIJI_RE = re.compile(
    r".［＃[^、］]*、(?:U\+([A-Fa-f0-9]+)|.*?(\d)-(\d+)-(\d+)).*?］", re.S
)


def conv_gaiji_title_author(s: str | None) -> str | None:
    """タイトル・著者名に含まれる「※［＃…］」形式の外字注記を文字に置き換える。"""
    if not s:
        return s

    def repl(m: re.Match) -> str:
        if m.group(1):
            ch = kindle_unicode_hex2chr(m.group(1))
        elif m.group(2):
            ch = kindle_jis2chr(int(m.group(2)), int(m.group(3)), int(m.group(4)))
        else:
            ch = None
        return ch or m.group(0)

    return _TITLE_GAIJI_RE.sub(repl, s)
