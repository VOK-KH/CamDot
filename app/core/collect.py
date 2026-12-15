"""Collect post URLs and metadata: yt-dlp first for Facebook feeds, then Selenium."""
import csv
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import parse_qs, unquote, urlparse

from app.core.cookies import cookie_header_from_netscape, cookies_from_curl, readable_browser_cookie_spec
from app.core.download import (
    _HTTP_UA,
    _pinterest_pin_duration,
    collapse_text,
    pinterest_pin_id,
    pinterest_resource,
    read_urls,
    reel_id,
)
from app.core.jobs import StopRequested, check_stop
from app.core.platform_icons import platform_from_extractor
from app.core.runtime import collect_csv_path, default_output_root, state_dir
from app.core.scrape import scrape_reel_urls
from app.core.urls import (
    FEED,
    PINTEREST_RESERVED,
    SINGLE,
    TIKTOK_SEC_UID_PREFIX,
    UNSUPPORTED_FEED,
    UNSUPPORTED_FEED_MESSAGES,
    WEB_FALLBACK_ONLY_PLATFORMS,
    classify_source,
    collection_strategy,
    detect_platform,
    instagram_ytdlp_list_url,
    is_bilibili_season_url,
    is_pinterest_related_url,
    is_pinterest_search_url,
    is_scraped_media_url,
    is_tiktok_user_feed,
    normalize_source_url,
    tiktok_drama_ids,
    tiktok_sec_uid,
    tiktok_user_feed,
    tiktok_username,
    wetv_play_ids,
)
from app.core.web_media import extract_web_feed, extract_web_media, fetch_text, fill_instagram_captions

TIKTOK_PROFILE_HELP = (
    "TikTok blocked listing @{name}. Collect one video from that creator first "
    "(CamDot remembers their id), paste tiktokuser:<sec_uid>, or add TikTok "
    "cookies in Settings → Tools and try again."
)

_TIKTOK_SEC_UID_RE = re.compile(
    r'"(?:secUid|sec_uid)"\s*:\s*"(MS4w[^"\\]+)"',
    re.IGNORECASE,
)
_TIKTOK_UNIVERSAL_JSON = (
    '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
)


def cookies_from_browser_value(browser="", profile=""):
    """Return the yt-dlp --cookies-from-browser argument, or empty if unused."""
    browser = (browser or "").strip().lower()
    if not browser or browser in ("none", "off", "-"):
        return ""
    profile = (profile or "").strip()
    return f"{browser}:{profile}" if profile else browser


def webpage_domain(url):
    host = urlparse(url).netloc.lower().split(":")[0]
    return host.removeprefix("www.")


def entry_from_url(url, **extra):
    """Minimal table row from a URL, used after the Facebook scraper."""
    platform = extra.get("platform") or detect_platform(url)
    item = {
        "url": url,
        "id": extra.get("id") or reel_id(url),
        "title": collapse_text(extra.get("title")),
        "description": collapse_text(extra.get("description")),
        "uploader": collapse_text(extra.get("uploader") or extra.get("channel")),
        "duration": extra.get("duration"),
        "platform": platform,
        "extractor_key": extra.get("extractor_key") or extra.get("ie_key") or "",
        "webpage_url_domain": extra.get("webpage_url_domain") or webpage_domain(url),
    }
    if extra.get("duration") in ("", "NA", "None", "none"):
        item["duration"] = None
    if extra.get("series"):
        item["series"] = collapse_text(extra.get("series"))
    if extra.get("series_url"):
        item["series_url"] = collapse_text(extra.get("series_url"))
    if extra.get("series_total"):
        item["series_total"] = int(extra["series_total"])
    return item


def entry_from_info(info, fallback_url=""):
    url = info.get("webpage_url") or info.get("url") or fallback_url
    if url and not str(url).startswith("http"):
        url = fallback_url or url
    return entry_from_url(
        url,
        id=info.get("id"),
        title=info.get("title"),
        description=info.get("description"),
        uploader=info.get("uploader") or info.get("channel"),
        duration=info.get("duration"),
        platform=detect_platform(url) if url else extra_platform(info),
        extractor_key=info.get("extractor_key") or info.get("ie_key") or info.get("extractor"),
        webpage_url_domain=info.get("webpage_url_domain"),
    )


def extra_platform(info):
    matched = platform_from_extractor(
        info.get("extractor_key") or info.get("extractor") or "",
        info.get("webpage_url_domain") or "",
    )
    return matched or "unknown"


def tiktok_cache_path():
    return os.path.join(state_dir(), "tiktok-users.json")


def _read_tiktok_cache(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def cached_tiktok_sec_uid(username, path=None):
    """Return a remembered sec_uid for @username, or empty."""
    if not username:
        return ""
    return _read_tiktok_cache(path or tiktok_cache_path()).get(username.lower(), "")


def tiktok_username_for_sec_uid(sec_uid, path=None):
    """Reverse lookup, so a tiktokuser: source still gets a readable folder."""
    if not sec_uid:
        return ""
    for name, value in _read_tiktok_cache(path or tiktok_cache_path()).items():
        if value == sec_uid:
            return name
    return ""


def _dig_tiktok_sec_uid(obj, username="", depth=0):
    if depth > 24 or obj is None:
        return ""
    if isinstance(obj, dict):
        unique = obj.get("uniqueId") or obj.get("unique_id") or ""
        sec = obj.get("secUid") or obj.get("sec_uid") or obj.get("channel_id") or ""
        sec = str(sec).strip()
        if sec.startswith(TIKTOK_SEC_UID_PREFIX):
            if not username or not unique or str(unique).lower() == username.lower():
                return sec
        for value in obj.values():
            found = _dig_tiktok_sec_uid(value, username, depth + 1)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _dig_tiktok_sec_uid(item, username, depth + 1)
            if found:
                return found
    return ""


def _parse_tiktok_sec_uid_from_html(html, username=""):
    if not html:
        return ""
    marker = _TIKTOK_UNIVERSAL_JSON
    start = html.find(marker)
    if start >= 0:
        start += len(marker)
        end = html.find("</script>", start)
        if end > start:
            try:
                data = json.loads(html[start:end])
                found = _dig_tiktok_sec_uid(data, username)
                if found:
                    return found
            except json.JSONDecodeError:
                pass
    for match in _TIKTOK_SEC_UID_RE.finditer(html):
        sec_uid = match.group(1)
        if sec_uid.startswith(TIKTOK_SEC_UID_PREFIX):
            return sec_uid
    return ""


def _tiktok_user_info(html):
    """``userInfo`` from a TikTok profile's rehydration JSON."""
    if not html:
        return {}
    marker = _TIKTOK_UNIVERSAL_JSON
    start = html.find(marker)
    if start < 0:
        return {}
    start += len(marker)
    end = html.find("</script>", start)
    if end <= start:
        return {}
    try:
        data = json.loads(html[start:end])
    except json.JSONDecodeError:
        return {}
    scope = data.get("__DEFAULT_SCOPE__") if isinstance(data, dict) else None
    detail = scope.get("webapp.user-detail") if isinstance(scope, dict) else None
    info = detail.get("userInfo") if isinstance(detail, dict) else None
    return info if isinstance(info, dict) else {}


def _tiktok_video_count(info):
    for stats in (info.get("stats"), info.get("statsV2")):
        if not isinstance(stats, dict) or stats.get("videoCount") in (None, ""):
            continue
        try:
            return int(stats["videoCount"])
        except (TypeError, ValueError):
            return None
    return None


def _fetch_tiktok_profile_html(username, timeout=20):
    """Profile HTML. Desktop Chrome is challenged; the mobile fingerprint is not."""
    name = (username or "").lstrip("@").strip()
    if not name:
        return ""
    try:
        from curl_cffi import requests as curl_requests
        response = curl_requests.get(
            f"https://www.tiktok.com/@{name}",
            impersonate="chrome131_android",
            headers={"Accept-Language": "en-US,en;q=0.9"},
            timeout=timeout,
        )
    except Exception:
        return ""
    text = response.text or ""
    if response.status_code >= 400 or "UNIVERSAL_DATA" not in text:
        return ""
    return text


def _tiktok_profile_entries(html, username):
    """Video rows from a profile page, or None when the page has no user record.

    Raises ValueError when TikTok loaded the profile and it has no public videos.
    """
    info = _tiktok_user_info(html)
    user = info.get("user") if isinstance(info.get("user"), dict) else {}
    if not user:
        return None
    name = (user.get("uniqueId") or username or "").lstrip("@")
    nickname = collapse_text(user.get("nickname") or name)
    series_url = f"https://www.tiktok.com/@{name}" if name else ""
    items = info.get("itemList") if isinstance(info.get("itemList"), list) else []
    entries = []
    for item in items:
        if not isinstance(item, dict):
            continue
        video_id = str(item.get("id") or "").strip()
        if not video_id.isdigit():
            continue
        author = item.get("author") if isinstance(item.get("author"), dict) else {}
        handle = (author.get("uniqueId") or name or "user").lstrip("@")
        title = collapse_text(item.get("desc") or item.get("title") or "")
        video = item.get("video") if isinstance(item.get("video"), dict) else {}
        duration = None
        if video.get("duration") not in (None, ""):
            try:
                duration = float(video["duration"])
            except (TypeError, ValueError):
                duration = None
        entries.append(entry_from_url(
            f"https://www.tiktok.com/@{handle}/video/{video_id}",
            id=video_id,
            title=title or video_id,
            description=title,
            uploader=collapse_text(author.get("nickname") or nickname or handle),
            duration=duration,
            platform="tiktok",
            series=nickname or handle,
            series_url=series_url,
        ))
    if entries:
        return entries
    count = _tiktok_video_count(info)
    if count == 0:
        label = f"{nickname} (@{name})" if nickname and nickname != name else f"@{name}"
        raise ValueError(
            f"{label} has no public videos to extract. "
            "Short dramas come from an episode link on the Short dramas tab."
        )
    return None


def _collect_tiktok_profile(url, *, log, should_stop, on_entries=None, cache_path=None):
    """List a TikTok profile from the page itself when yt-dlp cannot."""
    name = tiktok_username(url)
    if not name:
        return None
    check_stop(should_stop)
    html = _fetch_tiktok_profile_html(name)
    if not html:
        return None
    sec_uid = _parse_tiktok_sec_uid_from_html(html, name)
    if sec_uid:
        remember_tiktok_user(name, sec_uid, cache_path)
    try:
        entries = _tiktok_profile_entries(html, name)
    except ValueError:
        raise
    if not entries:
        return None
    log(f"Listing @{name} from the profile page.")
    _push_entries(on_entries, entries)
    return entries


def _tiktok_api_json(session, path, query, timeout=20):
    response = session.get(
        "https://www.tiktok.com" + path,
        params=query,
        impersonate="chrome131_android",
        headers={
            "Accept": "application/json",
            "Referer": "https://www.tiktok.com/shortdrama",
        },
        timeout=timeout,
    )
    if response.status_code >= 400 or not (response.text or "").startswith("{"):
        return {}
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _tiktok_drama_session():
    from curl_cffi import requests as curl_requests
    session = curl_requests.Session()
    session.get(
        "https://www.tiktok.com/",
        impersonate="chrome131_android",
        timeout=20,
    )
    return session


def _episode_number(item, fallback):
    info = item.get("dramaInfo") if isinstance(item.get("dramaInfo"), dict) else {}
    video = info.get("DramaVideoData") if isinstance(info.get("DramaVideoData"), dict) else {}
    raw = video.get("EpisodeNumber")
    try:
        number = int(raw)
    except (TypeError, ValueError):
        number = fallback
    return number if number > 0 else fallback


def _collect_tiktok_drama(url, *, log, should_stop, on_entries=None):
    """List every episode of one TikTok short drama."""
    drama_id, _episode = tiktok_drama_ids(url)
    if not drama_id:
        return None
    check_stop(should_stop)
    try:
        session = _tiktok_drama_session()
    except Exception:
        return None
    detail = _tiktok_api_json(
        session, "/api/drama/detail/",
        {"aid": "1988", "dramaID": drama_id, "language": "en"},
    )
    info = detail.get("dramaInfo") if isinstance(detail.get("dramaInfo"), dict) else {}
    drama_name = collapse_text(info.get("dramaName") or drama_id)
    author = info.get("author") if isinstance(info.get("author"), dict) else {}
    user = author.get("user") if isinstance(author.get("user"), dict) else {}
    uploader = collapse_text(user.get("nickname") or user.get("uniqueId") or "")
    description = collapse_text(info.get("description") or "")
    series_url = f"https://www.tiktok.com/shortdrama/episode/{drama_id}"
    try:
        total = int(info.get("numVideos") or 0)
    except (TypeError, ValueError):
        total = 0
    log(f"Listing {drama_name}" + (f" ({total} EP)" if total else "") + "…")

    entries = []
    seen = set()
    cursor = "0"
    for _page in range(80):
        check_stop(should_stop)
        payload = _tiktok_api_json(
            session,
            "/api/drama/episode/item_list/",
            {
                "aid": "1988",
                "dramaID": drama_id,
                "count": "24",
                "cursor": cursor,
                "language": "en",
            },
        )
        items = payload.get("itemList") if isinstance(payload.get("itemList"), list) else []
        added = 0
        for item in items:
            if not isinstance(item, dict):
                continue
            video_id = str(item.get("id") or "").strip()
            if not video_id.isdigit() or video_id in seen:
                continue
            seen.add(video_id)
            added += 1
            number = _episode_number(item, len(entries) + 1)
            video = item.get("video") if isinstance(item.get("video"), dict) else {}
            duration = None
            if video.get("duration") not in (None, ""):
                try:
                    duration = float(video["duration"])
                except (TypeError, ValueError):
                    duration = None
            caption = collapse_text(item.get("desc") or f"Episode {number}")
            title = f"{drama_name} E{number}" if drama_name else caption
            author = item.get("author") if isinstance(item.get("author"), dict) else {}
            handle = (author.get("uniqueId") or user.get("uniqueId") or "user").lstrip("@")
            watch_url = f"https://www.tiktok.com/@{handle}/video/{video_id}"
            _drama_watch_urls.setdefault(drama_id, {})[str(number)] = watch_url
            entries.append(entry_from_url(
                watch_url,
                id=video_id,
                title=title,
                description=description or caption,
                uploader=uploader,
                duration=duration,
                platform="tiktok",
                series=drama_name,
                series_url=series_url,
            ))
        if not items or added == 0 or not payload.get("hasMore"):
            break
        next_cursor = str(payload.get("cursor") or "")
        if not next_cursor or next_cursor == cursor:
            break
        cursor = next_cursor
    if not entries:
        return None
    entries.sort(key=lambda row: _episode_sort_key(row.get("title") or ""))
    _push_entries(on_entries, entries)
    return entries


_drama_watch_urls = {}
_drama_watch_lock = threading.Lock()


def _index_tiktok_drama(drama_id):
    """Map episode number to the TikTok video URL yt-dlp can download."""
    found = {}
    try:
        session = _tiktok_drama_session()
    except Exception:
        return found
    cursor = "0"
    for _page in range(80):
        payload = _tiktok_api_json(
            session,
            "/api/drama/episode/item_list/",
            {
                "aid": "1988",
                "dramaID": drama_id,
                "count": "24",
                "cursor": cursor,
                "language": "en",
            },
        )
        items = payload.get("itemList") if isinstance(payload.get("itemList"), list) else []
        if not items:
            break
        for item in items:
            if not isinstance(item, dict):
                continue
            video_id = str(item.get("id") or "").strip()
            if not video_id.isdigit():
                continue
            number = _episode_number(item, 0)
            if number <= 0:
                continue
            author = item.get("author") if isinstance(item.get("author"), dict) else {}
            handle = str(author.get("uniqueId") or "user").lstrip("@")
            found[str(number)] = f"https://www.tiktok.com/@{handle}/video/{video_id}"
        if not payload.get("hasMore"):
            break
        next_cursor = str(payload.get("cursor") or "")
        if not next_cursor or next_cursor == cursor:
            break
        cursor = next_cursor
    return found


def tiktok_drama_watch_url(url):
    """Video page for a short-drama episode link already stored in the queue."""
    drama_id, episode = tiktok_drama_ids(url)
    if not drama_id or not episode:
        return ""
    with _drama_watch_lock:
        cached = _drama_watch_urls.get(drama_id)
        if cached is None:
            cached = _index_tiktok_drama(drama_id)
            _drama_watch_urls[drama_id] = cached
        return cached.get(str(int(episode)), "")


def _episode_sort_key(title):
    match = re.search(r"\bE(\d+)\s*$", title or "", re.I)
    return int(match.group(1)) if match else 0


def resolve_tiktok_sec_uid(username, *, cookie_header="", timeout=20):
    """Fetch a profile page and read the creator sec_uid when yt-dlp cannot."""
    name = (username or "").lstrip("@").strip()
    if not name:
        return ""
    url = f"https://www.tiktok.com/@{name}"
    headers = {
        "User-Agent": _HTTP_UA,
        "Accept-Language": "en-US,en;q=0.9",
        "Accept": "text/html,application/xhtml+xml",
    }
    if cookie_header:
        headers["Cookie"] = cookie_header
    try:
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            html = response.read().decode("utf-8", errors="replace")
    except (OSError, urllib.error.URLError, TimeoutError, ValueError):
        return ""
    return _parse_tiktok_sec_uid_from_html(html, name)


def remember_tiktok_user(username, sec_uid, path=None):
    """Store @username -> sec_uid so blocked profile pages can be listed later."""
    if not username or not str(sec_uid).startswith(TIKTOK_SEC_UID_PREFIX):
        return False
    path = path or tiktok_cache_path()
    data = _read_tiktok_cache(path)
    if data.get(username.lower()) == sec_uid:
        return False
    data[username.lower()] = sec_uid
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        temp = path + ".tmp"
        with open(temp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(temp, path)
    except OSError:
        return False
    return True


def _remember_from_info(info, cache_path=None):
    if not isinstance(info, dict):
        return
    name = info.get("uploader") or info.get("channel") or ""
    sec_uid = info.get("channel_id") or ""
    if name and sec_uid:
        remember_tiktok_user(str(name).lstrip("@"), str(sec_uid), cache_path)


def write_entries_csv(path, entries):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        for entry in entries:
            writer.writerow([entry["url"]])
    return path


def _ydl_opts(cookies_browser="", quiet=True, cookies_file="", dateafter=""):
    opts = {
        "quiet": quiet,
        "no_warnings": True,
        "skip_download": True,
        "ignoreerrors": True,
        "noplaylist": False,
        "extract_flat": False,
    }
    spec = readable_browser_cookie_spec(cookies_browser or "")
    if spec:
        browser, _, profile = spec.partition(":")
        opts["cookiesfrombrowser"] = (browser, profile or None, None, None)
    if cookies_file:
        opts["cookiefile"] = cookies_file
    if dateafter:
        try:
            from yt_dlp.utils import DateRange
            opts["daterange"] = DateRange(dateafter, "99991231")
        except Exception:
            pass
    return opts


def _extract(ydl_cls, url, opts, should_stop):
    check_stop(should_stop)
    ydl_cls = ydl_cls or _youtube_dl()
    with ydl_cls(opts) as ydl:
        return ydl.extract_info(url, download=False)


class _ErrorLog:
    """Keeps yt-dlp's last error: with ``ignoreerrors`` it returns nothing and says why here."""

    def __init__(self):
        self.last = ""

    def debug(self, _message):
        pass

    info = warning = debug

    def error(self, message):
        text = re.sub(r"\x1b\[[0-9;]*m", "", str(message))
        text = re.sub(r"^ERROR:\s*(?:\[[^\]]+\]\s*(?:[\w-]+:\s*)?)?", "", text)
        self.last = collapse_text(re.split(r"; please report|\(caused by", text)[0])


def _youtube_dl():
    from yt_dlp import YoutubeDL
    return YoutubeDL


# Reading a whole feed means one request per item; TikTok in particular answers
# a burst with a page that has no video data ("universal data for rehydration").
METADATA_ATTEMPTS = 3
RETRY_PAUSE = 1.5


def _extract_detail(ydl_cls, url, opts, should_stop, *, sleep=time.sleep):
    """Extract one item, retrying with a pause when the site throttles us."""
    for attempt in range(1, METADATA_ATTEMPTS + 1):
        check_stop(should_stop)
        try:
            detail = _extract(ydl_cls, url, opts, should_stop)
        except StopRequested:
            raise
        except Exception:
            detail = None
        if detail:
            return detail
        if attempt < METADATA_ATTEMPTS:
            sleep(RETRY_PAUSE * attempt)
    return None


def _has_metadata(item):
    """True when a flat listing entry is already good enough for the table."""
    title = collapse_text(item.get("title"))
    return bool(title and (item.get("uploader") or item.get("channel")))


def _unsmuggle_entry(item):
    """Copy title/id out of a yt-dlp smuggled playlist URL and drop the fragment."""
    url = item.get("webpage_url") or item.get("url") or ""
    if "#__youtubedl_smuggle=" not in str(url):
        return item
    data = {}
    clean = str(url).split("#", 1)[0]
    try:
        from yt_dlp.utils import unsmuggle_url
        clean, data = unsmuggle_url(url, {})
    except Exception:
        try:
            encoded = str(url).split("#__youtubedl_smuggle=", 1)[1]
            data = json.loads(unquote(encoded))
        except (ValueError, IndexError):
            data = {}
    item = dict(item)
    item["url"] = clean
    item["webpage_url"] = clean
    if isinstance(data, dict):
        for key in ("title", "description", "thumbnail", "timestamp", "episode_number"):
            if not item.get(key) and data.get(key) not in (None, ""):
                item[key] = data[key]
    return item


def _with_series_title(item, series):
    series = collapse_text(series)
    if not series:
        return item
    item = dict(item)
    if not item.get("uploader") and not item.get("channel"):
        item["uploader"] = series
    ep = collapse_text(item.get("title"))
    if ep and ep.lower() != series.lower() and re.match(r"^(E|EP)\s*\d+", ep, re.I):
        item["title"] = f"{series} {ep}"
    return item


# bilibili.tv "PV&More" tab: trailers/promos, not numbered episodes.
_BILI_EXTRA_TITLE_RE = re.compile(
    r"^(?:PV|CM|Trailer|Teaser|Preview|Promo)(?:\s*[-\d._]*)?$",
    re.I,
)


def _bilibili_leaf_title(title, series=""):
    title = collapse_text(title)
    series = collapse_text(series)
    if not title:
        return ""
    if series and title.lower().startswith(series.lower()):
        rest = title[len(series):].strip(" -–—:")
        if rest:
            return rest
    return title


def _is_bilibili_extra_item(item, series=""):
    """True for PV/trailer extras listed under a season playlist."""
    leaf = _bilibili_leaf_title(item.get("title"), series)
    if leaf and _BILI_EXTRA_TITLE_RE.match(leaf):
        return True
    return False


def _flatten_entries(info, source_url):
    if not info:
        return []
    series = info.get("title") if info.get("_type") == "playlist" else ""
    if info.get("_type") == "playlist":
        raw = info.get("entries") or []
    else:
        raw = [info]
        series = ""
    drop_extras = (
        bool(series) and detect_platform(source_url or "") == "bilibili"
    )
    found = []
    for item in raw:
        if not item:
            continue
        item = _with_series_title(_unsmuggle_entry(item), series)
        if drop_extras and _is_bilibili_extra_item(item, series):
            continue
        found.append(item)
    return found


def _tiktok_feed_url(url, log, cache_path=None, cookie_header=""):
    """Swap a TikTok profile URL for tiktokuser:<sec_uid> once we know the creator."""
    name = tiktok_username(url)
    if not name:
        return url
    sec_uid = cached_tiktok_sec_uid(name, cache_path)
    if not sec_uid:
        sec_uid = resolve_tiktok_sec_uid(name, cookie_header=cookie_header)
        if sec_uid:
            remember_tiktok_user(name, sec_uid, cache_path)
            log(f"Found creator id for @{name}.")
    if not sec_uid:
        return url
    log(f"Listing @{name} by creator id.")
    return tiktok_user_feed(sec_uid)


def _tiktok_secondary_id_error(exc):
    text = str(exc or "").lower()
    return "secondary user id" in text or "tiktokuser:" in text


def _resolve_tiktok_profile(url, log, cache_path=None, cookie_header=""):
    name = tiktok_username(url)
    if not name:
        return url
    sec_uid = cached_tiktok_sec_uid(name, cache_path)
    if not sec_uid:
        sec_uid = resolve_tiktok_sec_uid(name, cookie_header=cookie_header)
        if sec_uid:
            remember_tiktok_user(name, sec_uid, cache_path)
            log(f"Found creator id for @{name}.")
    if not sec_uid:
        return url
    return tiktok_user_feed(sec_uid)


def _feed_error(url, exc=None, cache_path=None):
    name = tiktok_username(url)
    if not name and is_tiktok_user_feed(url):
        sec_uid = tiktok_sec_uid(url)
        if sec_uid:
            name = tiktok_username_for_sec_uid(sec_uid, cache_path) or ""
    if name:
        return ValueError(TIKTOK_PROFILE_HELP.format(name=name))
    detail = str(exc).strip() if exc else ""
    return ValueError(detail or "No videos found at that URL.")


def _push_entries(on_entries, entries):
    if on_entries and entries:
        on_entries(list(entries))


def _collect_ytdlp(
    url, *, log, should_stop, cookies_browser="", ydl_cls=None, sleep=time.sleep,
    cache_path=None, feed=None, on_entries=None, cookies_file="", dateafter="",
):
    kind = classify_source(url) if feed is None else (FEED if feed else SINGLE)
    after = dateafter if detect_platform(url) == "tiktok" else ""
    opts = _ydl_opts(cookies_browser, cookies_file=cookies_file, dateafter=after)
    cookie_header = cookie_header_from_netscape(cookies_file, "tiktok")
    if kind == FEED:
        profile_url = url
        url = _tiktok_feed_url(url, log, cache_path, cookie_header=cookie_header)
        opts["extract_flat"] = "in_playlist"
        log("Listing videos…")
        try:
            info = _extract(ydl_cls, url, opts, should_stop)
        except StopRequested:
            raise
        except Exception as exc:
            if _tiktok_secondary_id_error(exc):
                retry_url = _resolve_tiktok_profile(
                    url, log, cache_path, cookie_header=cookie_header,
                )
                if retry_url != url:
                    url = retry_url
                    info = _extract(ydl_cls, url, opts, should_stop)
                else:
                    raise _feed_error(url, exc, cache_path) from exc
            else:
                raise _feed_error(url, exc, cache_path) from exc
        if url != profile_url and not (info and _flatten_entries(info, url)):
            # yt-dlp refuses the shorter ids of old accounts; the profile link still works.
            log("The creator id gave nothing; trying the profile link.")
            url = profile_url
            try:
                info = _extract(ydl_cls, url, opts, should_stop)
            except StopRequested:
                raise
            except Exception as exc:
                raise _feed_error(url, exc, cache_path) from exc
        listed = sum(1 for item in (info.get("entries") or []) if item) if info else 0
        raw = _flatten_entries(info, url)
        if not raw:
            raise _feed_error(url, cache_path=cache_path)
        skipped_extras = listed - len(raw) if detect_platform(url) == "bilibili" else 0
        if skipped_extras > 0:
            log(f"Skipped {skipped_extras} PV/extra item(s).")
        for item in raw:
            _remember_from_info(item, cache_path)
        pending = sum(1 for item in raw if not _has_metadata(item))
        log(
            f"Found {len(raw)} item(s). Fetching titles for {pending}…"
            if pending else f"Found {len(raw)} item(s)."
        )
        entries = []
        full_opts = _ydl_opts(cookies_browser, cookies_file=cookies_file, dateafter=after)
        full_opts["extract_flat"] = False
        full_opts["noplaylist"] = True
        done = 0
        for index, item in enumerate(raw, start=1):
            check_stop(should_stop)
            item_url = item.get("webpage_url") or item.get("url") or ""
            extractor = (item.get("ie_key") or item.get("extractor_key") or "").lower()
            if (not item_url or not str(item_url).startswith("http")) and "youtube" in extractor and item.get("id"):
                item_url = f"https://www.youtube.com/watch?v={item['id']}"
            if not item_url or not str(item_url).startswith("http"):
                continue
            # TikTok and YouTube listings already carry title/uploader; asking for
            # each video again only earns a rate limit.
            if _has_metadata(item):
                entry = entry_from_info(item, item_url)
                entries.append(entry)
                _push_entries(on_entries, [entry])
                continue
            detail = _extract_detail(
                ydl_cls, item_url, full_opts, should_stop, sleep=sleep,
            )
            done += 1
            if detail:
                _remember_from_info(detail, cache_path)
                entry = entry_from_info(detail, item_url)
            else:
                log(f"[{index}/{len(raw)}] no metadata (throttled); keeping the link.")
                entry = entry_from_info(item, item_url)
            entries.append(entry)
            _push_entries(on_entries, [entry])
            if done == 1 or done % 10 == 0 or done == pending:
                log(f"Metadata {done}/{pending}")
        return _unique_entries(entries)

    # Bilibili.tv /play/{season} still returns a playlist even with noplaylist.
    if is_bilibili_season_url(url):
        return _collect_ytdlp(
            url,
            log=log,
            should_stop=should_stop,
            cookies_browser=cookies_browser,
            ydl_cls=ydl_cls,
            sleep=sleep,
            cache_path=cache_path,
            feed=True,
            on_entries=on_entries,
            cookies_file=cookies_file,
            dateafter=dateafter,
        )

    log("Reading post info…")
    # A watch URL can carry a playlist; collecting one post must stay one post.
    opts["noplaylist"] = True
    errors = opts["logger"] = _ErrorLog()
    info = _extract(ydl_cls, url, opts, should_stop)
    if not info and errors.last:
        raise ValueError(errors.last)
    # Season pages sometimes slip through as SINGLE; never keep the season URL alone.
    if info and info.get("_type") == "playlist" and is_bilibili_season_url(url):
        return _collect_ytdlp(
            url,
            log=log,
            should_stop=should_stop,
            cookies_browser=cookies_browser,
            ydl_cls=ydl_cls,
            sleep=sleep,
            cache_path=cache_path,
            feed=True,
            on_entries=on_entries,
            cookies_file=cookies_file,
            dateafter=dateafter,
        )
    items = _flatten_entries(info, url)
    if (
        info
        and info.get("_type") == "playlist"
        and detect_platform(url) == "bilibili"
        and len(items) > 1
    ):
        log(f"Series playlist returned {len(items)} episode(s); listing them.")
        entries = []
        for item in items:
            item_url = item.get("webpage_url") or item.get("url") or ""
            if not item_url or not str(item_url).startswith("http"):
                continue
            entry = entry_from_info(item, item_url)
            entries.append(entry)
            _push_entries(on_entries, [entry])
        entries = _unique_entries(entries)
        if entries:
            return entries
    for item in items:
        _remember_from_info(item, cache_path)
    entries = [entry_from_info(item, url) for item in items if item]
    entries = _unique_entries(entries)
    _push_entries(on_entries, entries)
    return entries


def _cookie_header_for_url(url, cookies_file, cookies_browser=""):
    if detect_platform(url) == "hongguo":
        from app.core.cookies import cookie_header_hongguo

        return cookie_header_hongguo(
            cookies_file=cookies_file,
            cookies_browser=cookies_browser,
        )
    path = (cookies_file or "").strip()
    if not path:
        return ""
    host = ""
    return cookie_header_from_netscape(path, host)


def list_bilibili_season_entries(
    url, *, log=None, should_stop=None, ydl_cls=None, cookies_browser="", cookies_file="",
):
    """Expand a bilibili.tv, wetv.vip, or hongguoduanju.com season URL into episode rows."""
    log_fn = log or (lambda *_: None)
    platform = detect_platform(url)
    if platform == "wetv" and ydl_cls is None:
        entries = _collect_wetv_entries(url, log=log_fn, should_stop=should_stop, feed=True)
        if entries:
            return entries
    if platform in WEB_FALLBACK_ONLY_PLATFORMS and ydl_cls is None:
        cookie_hdr = _cookie_header_for_url(url, cookies_file, cookies_browser)
        raw_feed = extract_web_feed(url, cookie_header=cookie_hdr, log=log_fn)
        if raw_feed:
            return [
                entry_from_url(
                    item["url"],
                    **{k: v for k, v in item.items() if k != "url"},
                )
                for item in raw_feed
                if item.get("url")
            ]
    return _collect_ytdlp(
        url,
        log=log_fn,
        should_stop=should_stop,
        cookies_browser=cookies_browser,
        ydl_cls=ydl_cls,
        feed=True,
        cookies_file=cookies_file,
    )


_WETV_NEXT_DATA_RE = re.compile(
    r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
_WETV_TRAILER_TITLE_RE = re.compile(
    r"^(?:Teaser|Trailer|Preview|PV|CM|Highlight|Clip)\b",
    re.IGNORECASE,
)


def _collect_wetv_entries(url, *, log, should_stop=None, on_entries=None, feed=None, opener=None):
    """Read WeTV Next.js videoList to list all series episodes (skipping teasers) or a 1-item movie."""
    series_id, episode_id = wetv_play_ids(url)
    if not series_id:
        return []
    check_stop(should_stop)
    log("Listing WeTV episodes…")
    try:
        page_html, _final_url = fetch_text(url, opener=opener)
    except Exception:
        return []
    match = _WETV_NEXT_DATA_RE.search(page_html or "")
    if not match:
        return []
    try:
        next_data = json.loads(match.group(1))
        raw_page_data = (
            ((next_data.get("props") or {}).get("pageProps") or {}).get("data")
        )
        page_data = json.loads(raw_page_data) if isinstance(raw_page_data, str) else (raw_page_data or {})
    except (ValueError, TypeError, json.JSONDecodeError):
        return []
    if not isinstance(page_data, dict):
        return []
    cover = page_data.get("coverInfo") if isinstance(page_data.get("coverInfo"), dict) else {}
    video_list = page_data.get("videoList") if isinstance(page_data.get("videoList"), list) else []
    if not video_list:
        return []
    series_title = collapse_text(cover.get("title")) or series_id
    full_videos = []
    skipped = 0
    for item in video_list:
        if not isinstance(item, dict) or not item.get("vid"):
            continue
        title = collapse_text(item.get("title"))
        if item.get("isTrailer") or _WETV_TRAILER_TITLE_RE.match(title) or _is_bilibili_extra_item(item, series_title):
            skipped += 1
            continue
        full_videos.append(item)
    if not full_videos:
        full_videos = [item for item in video_list if isinstance(item, dict) and item.get("vid")]
        skipped = 0

    if skipped > 0 and (feed is not False and len(full_videos) > 1):
        log(f"Skipped {skipped} teaser/extra item(s).")

    series_url = f"https://wetv.vip/en/play/{series_id}"
    # Single-item movie or explicit single-video request:
    if len(full_videos) == 1 or feed is False:
        chosen = next(
            (item for item in full_videos if item.get("vid") == episode_id),
            full_videos[0],
        )
        vid = str(chosen.get("vid"))
        ep_url = f"https://wetv.vip/en/play/{series_id}/{vid}"
        title = series_title if len(full_videos) == 1 else (collapse_text(chosen.get("title")) or series_title)
        entries = [
            entry_from_url(
                ep_url,
                id=vid,
                title=title,
                description="",
                uploader="WeTV",
                duration=chosen.get("duration"),
                platform="wetv",
                extractor_key="WeTvEpisode",
                webpage_url_domain="wetv.vip",
            )
        ]
        _push_entries(on_entries, entries)
        return entries

    entries = []
    for index, item in enumerate(full_videos, start=1):
        check_stop(should_stop)
        vid = str(item.get("vid"))
        ep_raw = str(item.get("episode") or "").strip().lstrip("0")
        ep_num = ep_raw if ep_raw.isdigit() else str(index)
        ep_url = f"https://wetv.vip/en/play/{series_id}/{vid}"
        ep_title = f"{series_title} E{ep_num}"
        entry = entry_from_url(
            ep_url,
            id=vid,
            title=ep_title,
            description="",
            uploader=series_title,
            duration=item.get("duration"),
            platform="wetv",
            extractor_key="WeTvEpisode",
            webpage_url_domain="wetv.vip",
            series=series_title,
            series_url=series_url,
        )
        entries.append(entry)
    log(f"Found {len(entries)} episode(s).")
    _push_entries(on_entries, entries)
    return entries


def _pinterest_path_segments(url):
    return [unquote(part) for part in urlparse(url).path.split("/") if part]


def _entry_from_pinterest_pin(item):
    pin_id = str(item.get("id") or "").strip()
    if not pin_id:
        return None
    title = collapse_text(item.get("grid_title") or item.get("title"))
    description = collapse_text(
        item.get("description") or item.get("seo_description") or title
    )
    return entry_from_url(
        f"https://www.pinterest.com/pin/{pin_id}/",
        id=pin_id,
        title=title,
        description=description,
        duration=_pinterest_pin_duration(item),
        platform="pinterest",
        extractor_key="Pinterest",
        webpage_url_domain="pinterest.com",
    )


def _collect_pinterest_page(resource, options, bookmark, should_stop):
    check_stop(should_stop)
    query = dict(options)
    if bookmark:
        query["bookmarks"] = [bookmark]
    page = pinterest_resource(resource, query)
    items = page.get("data")
    if isinstance(items, dict) and isinstance(items.get("results"), list):
        items = items["results"]
    if not isinstance(items, list):
        items = []
    return items, page.get("bookmark")


def _collect_pinterest_feed(url, *, log, should_stop, on_entries=None):
    """Paginate BoardFeed, UserPins, BaseSearch, or RelatedPinFeed."""
    segments = _pinterest_path_segments(url)
    if is_pinterest_search_url(url):
        query_params = parse_qs(urlparse(url).query)
        search_q = (query_params.get("q") or query_params.get("query") or [""])[0].strip()
        if not search_q:
            raise ValueError("Pinterest search query is empty.")
        log(f"Searching Pinterest for '{search_q}'…")
        resource = "BaseSearch"
        options = {"query": search_q, "scope": "pins", "page_size": 250}
    elif is_pinterest_related_url(url):
        pin_id = pinterest_pin_id(url)
        if not pin_id:
            raise ValueError("Pinterest pin id was not found for related pins.")
        log(f"Listing related Pinterest pins for {pin_id}…")
        resource = "RelatedPinFeed"
        options = {"pin": pin_id, "page_size": 50}
    else:
        if not segments or segments[0].lower() in PINTEREST_RESERVED:
            raise ValueError("Not a Pinterest board, profile, search, or related URL.")
        username = segments[0]
        if len(segments) >= 2:
            slug = segments[1]
            log("Listing Pinterest board…")
            board = pinterest_resource("Board", {"slug": slug, "username": username})
            data = board.get("data") if isinstance(board, dict) else None
            board_id = (data or {}).get("id") if isinstance(data, dict) else None
            if not board_id:
                raise ValueError("Pinterest board was not found.")
            resource = "BoardFeed"
            options = {"board_id": board_id, "page_size": 250}
        else:
            log("Listing Pinterest profile pins…")
            resource = "UserPins"
            options = {"username": username, "page_size": 250}

    bookmark = None
    entries = []
    while True:
        items, bookmark = _collect_pinterest_page(resource, options, bookmark, should_stop)
        batch = []
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("type") and item.get("type") != "pin":
                continue
            entry = _entry_from_pinterest_pin(item)
            if entry:
                batch.append(entry)
        if batch:
            entries.extend(batch)
            _push_entries(on_entries, batch)
        if not bookmark:
            break
    if not entries:
        raise ValueError("No pins found at that Pinterest URL.")
    log(f"Found {len(entries)} pin(s).")
    return _unique_entries(entries)


def _unique_entries(entries):
    found, index = [], {}
    for entry in entries:
        url = entry.get("url")
        if not url:
            continue
        if url in index:
            current = found[index[url]]
            for key in ("title", "description", "uploader", "duration"):
                if entry.get(key) and not current.get(key):
                    current[key] = entry[key]
            continue
        index[url] = len(found)
        found.append(entry)
    return found


def _enrich_facebook_captions(
    entries, *, log, should_stop, cookies_browser="", cookies_file="",
    ydl_cls=None, sleep=time.sleep, on_entries=None,
):
    """Fill empty Facebook titles with yt-dlp captions after the Chrome scrape."""
    pending = [
        entry for entry in entries
        if not collapse_text(entry.get("title")) and not collapse_text(entry.get("description"))
    ]
    if not pending:
        return entries
    log(f"Fetching captions for {len(pending)} Facebook reel(s)…")
    opts = _ydl_opts(cookies_browser, cookies_file=cookies_file)
    opts["noplaylist"] = True
    done = 0
    for entry in pending:
        check_stop(should_stop)
        detail = _extract_detail(ydl_cls, entry["url"], opts, should_stop, sleep=sleep)
        done += 1
        if detail:
            filled = entry_from_info(detail, entry["url"])
            for key in ("title", "description", "uploader", "duration"):
                if filled.get(key) and not entry.get(key):
                    entry[key] = filled[key]
            _push_entries(on_entries, [entry])
        if done == 1 or done % 10 == 0 or done == len(pending):
            log(f"Captions {done}/{len(pending)}")
    return entries


def collect_entries(
    channel,
    url,
    *,
    log=print,
    wait_for_login=None,
    should_stop=None,
    output_root=None,
    chrome_binary="",
    cookies_browser="",
    ydl_cls=None,
    sleep=time.sleep,
    cache_path=None,
    feed=None,
    on_entries=None,
    cookies_file="",
    dateafter="",
):
    """Collect entries and write AppData collect/<channel>.csv. Returns (csv_path, entries).

    `feed` overrides the URL-based guess: True lists a playlist, False keeps a
    single post even when the link also names a list. `on_entries` receives
    each batch as soon as it is known so the GUI can sync the Grabber table.

    Facebook and Instagram feeds keep strategy ``selenium`` (Chrome may still
    open). Instagram profiles list from the public page first (yt-dlp's user
    extractor is broken); Chrome is only used when that listing is empty.
    Instagram /reposts is not listed automatically.
    """
    output_root = output_root or default_output_root()
    url = normalize_source_url(url)
    strategy = collection_strategy(url)
    if strategy == "unsupported":
        platform = detect_platform(url)
        raise ValueError(UNSUPPORTED_FEED_MESSAGES.get(platform, "This feed URL is not supported."))
    if strategy == "selenium":
        platform = detect_platform(url)
        site = "Instagram" if platform == "instagram" else "Facebook"
        ytdlp_feed = True if feed is None else feed
        list_url = instagram_ytdlp_list_url(url) if platform == "instagram" else url
        entries = None
        public_entries = []
        if platform == "instagram" and ydl_cls is None and list_url is not None:
            try:
                raw_feed = extract_web_feed(url) or []
            except Exception as exc:
                detail = str(exc).strip()
                log(
                    "Instagram page listing failed; trying the next extractor."
                    + (f" ({detail})" if detail else "")
                )
                raw_feed = []
            entries = [
                entry_from_url(
                    item["url"],
                    **{k: v for k, v in item.items() if k != "url"},
                )
                for item in raw_feed
                if item.get("url")
            ]
            reels_tab = "/reels/" in url.lower()
            if entries and not reels_tab:
                csv_path = collect_csv_path(channel)
                write_entries_csv(csv_path, entries)
                log(f"Collected {len(entries)} Instagram post(s); skipped Chrome.")
                _push_entries(on_entries, entries)
                return csv_path, entries
            if entries and reels_tab:
                log(
                    f"Public page listed {len(entries)} reel(s). "
                    "Opening Chrome to load the rest of the Reels tab."
                )
                _push_entries(on_entries, entries)
        public_entries = list(entries or []) if (
            entries and platform == "instagram" and "/reels/" in url.lower()
        ) else []
        if public_entries:
            pass
        elif list_url is None:
            log(f"Cannot list that {site} tab automatically; opening Chrome.")
        else:
            try:
                entries = _collect_ytdlp(
                    list_url, log=log, should_stop=should_stop,
                    cookies_browser=cookies_browser, ydl_cls=ydl_cls, sleep=sleep,
                    cache_path=cache_path, feed=ytdlp_feed, on_entries=on_entries,
                    cookies_file=cookies_file, dateafter=dateafter,
                )
            except StopRequested:
                raise
            except Exception as exc:
                detail = str(exc).strip()
                log(
                    f"No {site} items found automatically; opening Chrome."
                    + (f" ({detail})" if detail else "")
                )
                entries = None
            else:
                if entries:
                    csv_path = collect_csv_path(channel)
                    write_entries_csv(csv_path, entries)
                    log(f"Collected {len(entries)} item(s) automatically; skipped Chrome.")
                    entries = _enrich_facebook_captions(
                        entries, log=log, should_stop=should_stop,
                        cookies_browser=cookies_browser, cookies_file=cookies_file,
                        ydl_cls=ydl_cls, sleep=sleep, on_entries=on_entries,
                    )
                    return csv_path, entries
                log(f"No {site} items found automatically; opening Chrome.")

        streamed = []
        known_urls = {item.get("url") for item in public_entries if item.get("url")}

        def push_urls(items):
            batch = []
            for item in items:
                if isinstance(item, str):
                    row = entry_from_url(item)
                else:
                    row = entry_from_url(
                        item.get("url"),
                        title=item.get("title"),
                        description=item.get("description") or item.get("title"),
                    )
                if not row.get("url") or row["url"] in known_urls:
                    continue
                if public_entries and "/reel/" not in row["url"]:
                    continue
                known_urls.add(row["url"])
                batch.append(row)
            streamed.extend(batch)
            _push_entries(on_entries, batch)

        csv_path = scrape_reel_urls(
            channel,
            url,
            log=log,
            wait_for_login=wait_for_login,
            should_stop=should_stop,
            output_root=output_root,
            chrome_binary=chrome_binary,
            on_urls=push_urls,
        )
        entries = _unique_entries(streamed) or [
            entry_from_url(item) for item in read_urls(csv_path)
        ]
        if public_entries:
            extra = [item for item in entries if "/reel/" in (item.get("url") or "")]
            merged = list(public_entries)
            seen = {item.get("url") for item in merged}
            for item in extra:
                if item.get("url") not in seen:
                    seen.add(item["url"])
                    merged.append(item)
            entries = merged
            log(f"Collected {len(entries)} Instagram reel(s).")
        if platform == "instagram" and entries:
            before = {item.get("url"): item.get("title") for item in entries}
            fill_instagram_captions(entries)
            updated = [
                item for item in entries
                if (item.get("title") or "") and item.get("title") != before.get(item.get("url"))
            ]
            if updated:
                _push_entries(on_entries, updated)
        entries = _enrich_facebook_captions(
            entries, log=log, should_stop=should_stop,
            cookies_browser=cookies_browser, cookies_file=cookies_file,
            ydl_cls=ydl_cls, sleep=sleep, on_entries=on_entries,
        )
        if on_entries and not streamed and entries:
            on_entries(entries)
        return csv_path, entries

    kind = classify_source(url) if feed is None else (FEED if feed else SINGLE)
    platform = detect_platform(url)
    if is_scraped_media_url(url) and ydl_cls is None:
        info = extract_web_media(url) or {}
        entries = [
            entry_from_url(
                url,
                id=info.get("id") or reel_id(url),
                title=info.get("title") or reel_id(url),
                description=info.get("description") or "",
                uploader=info.get("uploader") or "",
                platform=platform,
            )
        ]
        _push_entries(on_entries, entries)
        csv_path = collect_csv_path(channel)
        write_entries_csv(csv_path, entries)
        log(f"Collected {len(entries)} item(s).")
        return csv_path, entries

    if platform == "wetv" and ydl_cls is None:
        entries = _collect_wetv_entries(
            url, log=log, should_stop=should_stop, on_entries=on_entries, feed=feed,
        )
        if entries:
            csv_path = collect_csv_path(channel)
            write_entries_csv(csv_path, entries)
            log(f"Collected {len(entries)} item(s).")
            return csv_path, entries

    if platform in WEB_FALLBACK_ONLY_PLATFORMS and ydl_cls is None:
        log(f"Listing {platform.capitalize()} episodes…")
        cookie_hdr = _cookie_header_for_url(url, cookies_file, cookies_browser)
        raw_feed = (
            extract_web_feed(url, cookie_header=cookie_hdr, log=log)
            if feed is not False
            else []
        )
        entries = [
            entry_from_url(
                item["url"],
                **{k: v for k, v in item.items() if k != "url"},
            )
            for item in (raw_feed or [])
            if item.get("url")
        ]
        if not entries:
            web_info = extract_web_media(url, cookie_header=cookie_hdr)
            if web_info and web_info.get("dramabox_error") == "locked":
                raise ValueError("DramaBox has no free episodes at this link.")
            if web_info:
                entries = [
                    entry_from_url(
                        url,
                        id=web_info.get("id") or reel_id(url),
                        title=web_info.get("title") or reel_id(url),
                        description=web_info.get("description") or "",
                        uploader=web_info.get("uploader") or "",
                        duration=web_info.get("duration"),
                        platform=platform,
                    )
                ]
        if entries:
            _push_entries(on_entries, entries)
            csv_path = collect_csv_path(channel)
            write_entries_csv(csv_path, entries)
            log(f"Collected {len(entries)} item(s).")
            return csv_path, entries
        raise ValueError(f"No episodes or media found at {url}")

    if platform == "tiktok" and ydl_cls is None and tiktok_drama_ids(url)[0]:
        try:
            entries = _collect_tiktok_drama(
                url, log=log, should_stop=should_stop, on_entries=on_entries,
            )
        except StopRequested:
            raise
        if not entries:
            raise ValueError("No episodes found for that TikTok short drama.")
        csv_path = collect_csv_path(channel)
        write_entries_csv(csv_path, entries)
        log(f"Collected {len(entries)} episode(s).")
        return csv_path, entries

    if platform == "tiktok" and kind == FEED and ydl_cls is None:
        try:
            entries = _collect_tiktok_profile(
                url, log=log, should_stop=should_stop,
                on_entries=on_entries, cache_path=cache_path,
            )
        except StopRequested:
            raise
        if entries:
            csv_path = collect_csv_path(channel)
            write_entries_csv(csv_path, entries)
            log(f"Collected {len(entries)} item(s).")
            return csv_path, entries

    if platform == "pinterest" and kind == FEED:
        try:
            entries = _collect_pinterest_feed(
                url, log=log, should_stop=should_stop, on_entries=on_entries,
            )
        except StopRequested:
            raise
        except Exception as exc:
            detail = str(exc).strip()
            log(
                "Pinterest API failed; trying alternate listing."
                + (f" ({detail})" if detail else "")
            )
        else:
            csv_path = collect_csv_path(channel)
            write_entries_csv(csv_path, entries)
            log(f"Collected {len(entries)} item(s).")
            return csv_path, entries

    try:
        entries = _collect_ytdlp(
            url, log=log, should_stop=should_stop,
            cookies_browser=cookies_browser, ydl_cls=ydl_cls, sleep=sleep,
            cache_path=cache_path, feed=feed, on_entries=on_entries,
            cookies_file=cookies_file, dateafter=dateafter,
        )
    except StopRequested:
        raise
    except Exception as exc:
        if ydl_cls is not None or (platform == "tiktok" and kind == FEED):
            raise
        log(f"yt-dlp could not extract {platform}; trying fallback library…")
        entries = []
        if kind == FEED:
            entries = [
                entry_from_url(
                    item["url"],
                    **{k: v for k, v in item.items() if k != "url"},
                )
                for item in (
                    extract_web_feed(
                        url,
                        cookie_header=_cookie_header_for_url(
                            url, cookies_file, cookies_browser,
                        ),
                        log=log,
                    )
                    or []
                )
                if item.get("url")
            ]
        if not entries:
            web_info = extract_web_media(
                url,
                cookie_header=_cookie_header_for_url(
                    url, cookies_file, cookies_browser,
                ),
            )
            if web_info:
                entries = [
                    entry_from_url(
                        url,
                        id=web_info.get("id") or reel_id(url),
                        title=web_info.get("title") or reel_id(url),
                        description=web_info.get("description") or "",
                        uploader=web_info.get("uploader") or "",
                        platform=platform,
                    )
                ]
        if not entries:
            raise exc
        _push_entries(on_entries, entries)
    csv_path = collect_csv_path(channel)
    write_entries_csv(csv_path, entries)
    log(f"Collected {len(entries)} item(s).")
    return csv_path, entries
