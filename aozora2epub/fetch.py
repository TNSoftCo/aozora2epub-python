# Aozora2Epub (Python port)
# Original Perl version: Copyright (c) 2024- Yoshimasa Ueno
#   https://github.com/saltyduck/Aozora2Epub
# 2026-12: Rewritten in Python from the Perl version, with modifications.
#   See README.md ("Perl 版からの主な変更点") for the list of changes.
# This file is free software; you can redistribute it and/or modify it under
# the same terms as Perl 5 itself (GPL-1.0-or-later OR Artistic-1.0-Perl). See LICENSE.
"""青空文庫からのファイル取得（ディスクキャッシュ付き）。

キャッシュ先は既定で ``~/.aozora2epub/cache``。環境変数 ``AOZORA2EPUB_CACHE``
で変更できる。キャッシュの有効期限は 30 日。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import __version__

CACHE_EXPIRES = 30 * 24 * 60 * 60  # 30 日
USER_AGENT = f"aozora2epub-python/{__version__}"
TIMEOUT = 30
RETRIES = 3


class FetchError(Exception):
    """ファイルの取得に失敗した。"""


def cache_dir() -> Path:
    env = os.environ.get("AOZORA2EPUB_CACHE")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".aozora2epub" / "cache"


def clear_cache() -> Path:
    d = cache_dir()
    if d.exists():
        shutil.rmtree(d)
    return d


class Fetcher:
    """URL またはローカルファイルの内容を取得する。

    ``use_cache=False`` でキャッシュを使わない（取得結果も保存しない）。
    """

    def __init__(self, use_cache: bool = True, log=None):
        self.use_cache = use_cache
        self.log = log or (lambda msg: None)
        self._purged = False

    # ---- キャッシュ -------------------------------------------------
    def _cache_paths(self, url: str) -> tuple[Path, Path]:
        h = hashlib.sha256(url.encode("utf-8")).hexdigest()
        d = cache_dir() / h[:2]
        return d / (h + ".bin"), d / (h + ".json")

    def _purge_expired(self) -> None:
        if self._purged:
            return
        self._purged = True
        root = cache_dir()
        if not root.is_dir():
            return
        now = time.time()
        for meta in root.glob("*/*.json"):
            try:
                if now - meta.stat().st_mtime > CACHE_EXPIRES:
                    meta.with_suffix(".bin").unlink(missing_ok=True)
                    meta.unlink(missing_ok=True)
            except OSError:
                pass

    def _cache_get(self, url: str) -> tuple[bytes, str] | None:
        if not self.use_cache:
            return None
        self._purge_expired()
        body, meta = self._cache_paths(url)
        try:
            if time.time() - meta.stat().st_mtime > CACHE_EXPIRES:
                return None
            info = json.loads(meta.read_text(encoding="utf-8"))
            return body.read_bytes(), info.get("content_type", "")
        except (OSError, ValueError):
            return None

    def _cache_set(self, url: str, data: bytes, content_type: str) -> None:
        if not self.use_cache:
            return
        body, meta = self._cache_paths(url)
        try:
            body.parent.mkdir(parents=True, exist_ok=True)
            body.write_bytes(data)
            meta.write_text(
                json.dumps({"url": url, "content_type": content_type}),
                encoding="utf-8",
            )
        except OSError:
            pass  # キャッシュに書けなくても処理は続ける

    # ---- 取得 -------------------------------------------------------
    def get_bytes(self, url_or_path: str) -> tuple[bytes, str]:
        """(内容, Content-Type) を返す。ローカルファイルなら Content-Type は空。"""
        src = str(url_or_path)
        if not re.match(r"https?://", src):
            try:
                return Path(src).read_bytes(), ""
            except OSError as e:
                raise FetchError(f"ファイルを読めません: {src} ({e.strerror})") from e

        cached = self._cache_get(src)
        if cached is not None:
            return cached

        self.log(f"  ダウンロード: {src}")
        req = urllib.request.Request(src, headers={"User-Agent": USER_AGENT})
        last_err: Exception | None = None
        for attempt in range(RETRIES):
            try:
                with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
                    data = res.read()
                    ctype = res.headers.get("Content-Type", "") or ""
                break
            except urllib.error.HTTPError as e:
                if 400 <= e.code < 500:
                    raise FetchError(f"{src}: HTTP {e.code} {e.reason}") from e
                last_err = e
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last_err = e
            time.sleep(1 + attempt)
        else:
            raise FetchError(f"{src}: 取得に失敗しました ({last_err})")

        self._cache_set(src, data, ctype)
        return data, ctype

    def get_text(self, url_or_path: str) -> str:
        data, ctype = self.get_bytes(url_or_path)
        return decode_html(data, ctype)


_SJIS_ALIASES = {"shift_jis", "shift-jis", "sjis", "x-sjis", "ms_kanji", "csshiftjis", "windows-31j", "cp932"}


def _norm_encoding(enc: str) -> str:
    enc = enc.strip().strip("\"'").lower()
    if enc in _SJIS_ALIASES:
        # 青空文庫の Shift_JIS ファイルには機種依存文字が含まれることがあるので cp932 で読む
        return "cp932"
    if enc in ("euc-jp", "eucjp", "x-euc-jp"):
        return "euc_jis_2004"
    return enc


def decode_html(data: bytes, content_type: str = "") -> str:
    """HTML のバイト列を、HTTP ヘッダ → meta タグ → 推測 の順で文字コード判定して復号する。"""
    # 青空文庫ではファイル内の meta 指定が最も確実なので、それを優先する
    candidates: list[str] = []
    head = data[:4096].decode("ascii", errors="ignore")
    m = re.search(r"""<meta[^>]+charset=["']?([\w-]+)""", head, re.I)
    if m:
        candidates.append(_norm_encoding(m.group(1)))
    m = re.search(r"charset=([^;\s]+)", content_type or "", re.I)
    if m and _norm_encoding(m.group(1)) not in ("iso-8859-1", "latin-1", "us-ascii"):
        candidates.append(_norm_encoding(m.group(1)))
    if data.startswith(b"\xef\xbb\xbf"):
        candidates.insert(0, "utf-8-sig")
    candidates += ["utf-8", "cp932", "euc_jis_2004"]

    for enc in candidates:
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode(candidates[0] if candidates else "utf-8", errors="replace")
