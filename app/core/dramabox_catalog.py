"""DramaBox titles (search, trending, must-sees, newest) from dramabox.com itself.

Only titles come from here. Episodes and streams are read from dramaboxdb.com by
``web_media``, so a change to these pages never breaks pasted links.
"""
import json
import re
import threading
import time
import urllib.error
from urllib.parse import urlencode

from app.core.web_media import _NEXT_DATA_SCRIPT_RE, fetch_text

SITE = "https://www.dramabox.com"
MODES = {
    "trending": "/more/trending",
    "must-sees": "/more/must-sees",
    "hidden-gems": "/more/hidden-gems",
    "latest": "/browse/0",  # every genre, newest first
}
# Codes are the site's own path prefixes; English has none.
LANGUAGES = (
    ("en", "English"),
    ("in", "Bahasa Indonesia"),
    ("th", "ไทย"),
    ("vi", "Tiếng Việt"),
    ("tl", "Filipino"),
    ("zh", "繁體中文"),
    ("zhHans", "简体中文"),
    ("ja", "日本語"),
    ("ko", "한국어"),
    ("es", "Español"),
    ("fr", "Français"),
    ("pt", "Português"),
    ("de", "Deutsch"),
    ("it", "Italiano"),
    ("pl", "Polski"),
    ("tr", "Türkçe"),
    ("ar", "العربية"),
)
DEFAULT_LANGUAGE = "en"

CACHE_SECONDS = 300
_BOOK_ID_RE = re.compile(r"[0-9]{1,20}")
_CHANGED = "DramaBox changed its site, so this list cannot be read."
_cache = {}
_cache_lock = threading.Lock()


class CatalogError(Exception):
    """The catalog could not be read; the message is fit to show the user."""


def series_url(book_id):
    return f"https://www.dramaboxdb.com/movie/{book_id}"


def clear_cache():
    with _cache_lock:
        _cache.clear()


def _text(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _number(value):
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _tags(row):
    tags = row.get("tags")
    if not isinstance(tags, list):
        kinds = row.get("bookTypeTwo")  # search results: {"256": "Destiny"}
        tags = list(kinds.values()) if isinstance(kinds, dict) else []
    return [_text(tag) for tag in tags if _text(tag)]


def parse_page(page_html):
    """Return ``{"titles", "page", "pages", "total"}`` from a DramaBox list page."""
    match = _NEXT_DATA_SCRIPT_RE.search(page_html or "")
    try:
        props = json.loads(match.group(1))["props"]["pageProps"]
        more = props.get("moreData")
        rows = more["items"] if isinstance(more, dict) else props["bookList"]
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise CatalogError(_CHANGED) from exc
    if not isinstance(rows, list):
        raise CatalogError(_CHANGED)
    titles, seen = [], set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        book_id = _text(row.get("bookId"))
        name = _text(row.get("bookName"))
        if not name or not _BOOK_ID_RE.fullmatch(book_id) or book_id in seen:
            continue
        seen.add(book_id)
        titles.append({
            "id": book_id,
            "name": name,
            "url": series_url(book_id),
            "summary": _text(row.get("introduction")),
            "tags": _tags(row),
            "episodes": _number(row.get("chapterCount") or row.get("totalChapterNum")),
        })
    return {
        "titles": titles,
        "page": _number(props.get("pageNo")) or 1,
        "pages": _number(props.get("pages") or props.get("totalPage")),
        "total": _number(props.get("totalNum")),
    }


def _fetch(path, lang, *, opener=None, timeout=20):
    prefix = f"/{lang}" if lang in dict(LANGUAGES) and lang != DEFAULT_LANGUAGE else ""
    url = f"{SITE}{prefix}{path}"
    if opener is None:
        with _cache_lock:
            hit = _cache.get(url)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
    try:
        page_html, _final = fetch_text(url, timeout=timeout, opener=opener)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise CatalogError(
                "Too many DramaBox searches. Wait a minute and try again."
            ) from exc
        raise CatalogError(f"DramaBox is unavailable (HTTP {exc.code}).") from exc
    except OSError as exc:
        raise CatalogError("Could not reach DramaBox. Check your connection.") from exc
    result = parse_page(page_html)
    if opener is None:
        with _cache_lock:
            _cache[url] = (time.monotonic(), result)
    return result


def search(query, lang=DEFAULT_LANGUAGE, page=1, *, opener=None, timeout=20):
    params = urlencode({"searchValue": _text(query), "page": page})
    return _fetch(f"/search?{params}", lang, opener=opener, timeout=timeout)


def browse(mode="trending", lang=DEFAULT_LANGUAGE, page=1, *, opener=None, timeout=20):
    return _fetch(f"{MODES[mode]}/{page}", lang, opener=opener, timeout=timeout)
