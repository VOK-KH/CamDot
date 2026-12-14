"""Hongguo (红果) titles from the category and ranking pages of hongguoduanju.com.

Only titles come from here; a picked drama goes through the same path as a pasted link.
There is no search: the site refuses automated searches, and this does not work around it.
"""
import json
import re
import threading
import time
import urllib.error

from app.core.dramabox_catalog import CatalogError, _number, _text
from app.core.web_media import fetch_text

SITE = "https://hongguoduanju.com"
MODES = {
    "hot": "/rank/hot-drama",
    "real": "/category/real-drama",
    "comic": "/category/comic-drama",
    "ai": "/category/ai-drama",
}
CACHE_SECONDS = 300
_SERIES_ID_RE = re.compile(r"[0-9]{8,20}")
_ROUTER_DATA_RE = re.compile(r"_ROUTER_DATA\s*=\s*(?=\{)")
_CHANGED = "Hongguo changed its site, so this list cannot be read."
_cache = {}
_cache_lock = threading.Lock()


def series_url(series_id):
    return f"{SITE}/detail?series_id={series_id}"


def clear_cache():
    with _cache_lock:
        _cache.clear()


def _list_data(page_html):
    """The (rows, pagination) a category or ranking page was drawn from."""
    match = _ROUTER_DATA_RE.search(page_html or "")
    if not match:
        raise CatalogError(_CHANGED)
    try:
        data, _end = json.JSONDecoder().raw_decode(page_html, match.end())
        routes = list(data["loaderData"].values())
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise CatalogError(_CHANGED) from exc
    for route in routes:
        if not isinstance(route, dict):
            continue
        content = route.get("content")  # Rankings nest their list one level deeper.
        for holder, key in ((route, "recommendList"), (content, "rankList")):
            if isinstance(holder, dict) and isinstance(holder.get(key), list):
                pagination = holder.get("pagination")
                return holder[key], pagination if isinstance(pagination, dict) else {}
    raise CatalogError(_CHANGED)


def parse_page(page_html):
    """Return ``{"titles", "page", "pages", "total"}`` from a Hongguo list page."""
    rows, pagination = _list_data(page_html)
    titles, seen = [], set()
    for row in rows:
        if not isinstance(row, dict) or row.get("reservationOnly"):
            continue  # Announced, but nothing to watch yet.
        series_id = _text(row.get("series_id") or row.get("seriesId"))
        name = _text(row.get("series_name") or row.get("title"))
        if not name or not _SERIES_ID_RE.fullmatch(series_id) or series_id in seen:
            continue
        seen.add(series_id)
        tags = row.get("tags")
        titles.append({
            "id": series_id,
            "name": name,
            "url": series_url(series_id),
            "summary": _text(row.get("series_intro") or row.get("description")),
            "tags": [_text(tag) for tag in tags if _text(tag)] if isinstance(tags, list) else [],
            "episodes": _number(row.get("episode_cnt") or row.get("episodeCount")),
        })
    return {
        "titles": titles,
        "page": _number(pagination.get("pageNum")) or 1,
        "pages": _number(pagination.get("totalPages")),
        "total": _number(pagination.get("total")),
    }


def browse(mode="hot", page=1, *, opener=None, timeout=20):
    url = f"{SITE}{MODES[mode]}" + (f"?page={int(page)}" if page > 1 else "")
    if opener is None:
        with _cache_lock:
            hit = _cache.get(url)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
    try:
        page_html, _final = fetch_text(url, timeout=timeout, opener=opener)
    except urllib.error.HTTPError as exc:
        raise CatalogError(f"Hongguo is unavailable (HTTP {exc.code}).") from exc
    except OSError as exc:
        raise CatalogError("Could not reach Hongguo. Check your connection.") from exc
    result = parse_page(page_html)
    if opener is None:
        with _cache_lock:
            _cache[url] = (time.monotonic(), result)
    return result
