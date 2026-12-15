"""yt-dlp for the phone app: list what is behind a link, then fetch it.

Answers are JSON strings, so nothing but text crosses into Kotlin. There is no ffmpeg on
the phone: video and audio arrive as separate files and Kotlin joins them.
"""
import copy
import json
import os
import re

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadCancelled

AUDIO = "audio"
LIST_LIMIT = 500
RETRY_WAIT = 2  # Seconds, longer each time: a phone loses its connection for a moment often.
# Codecs Android can put into an MP4 come first; a ready-made file is the fallback.
_VIDEO = (
    "bv*[vcodec~='^(avc|h264|hev|hvc|h265)']+ba[ext=m4a]/b/"
    "bv*[ext=webm]+ba[ext=webm]/bv*+ba/bv*"
)
_AUDIO = "ba[ext=m4a]/ba/b"
# The same video as a stream. YouTube refuses its direct files (403) to some phones.
_STREAM = "[protocol*=m3u8]"
_VIDEO_STREAM = (
    f"bv*[vcodec~='^(avc|h264|hev|hvc|h265)']{_STREAM}+ba{_STREAM}/b{_STREAM}"
)
_AUDIO_STREAM = f"ba{_STREAM}/b{_STREAM}"


class _Log:
    """Keeps the last error; yt-dlp has no console here."""

    def __init__(self):
        self.last = ""

    def debug(self, _message):
        pass

    info = warning = debug

    def error(self, message):
        self.last = str(message)


def _options(quality="best", **extra):
    # Size before sound: YouTube's only ready-made file with AAC sound is 360p.
    sort = ["vcodec:h264", "res", "acodec:aac"]
    if str(quality).isdigit():
        sort = [f"res:{quality}", "vcodec:h264", "acodec:aac"]
    return {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "logger": _Log(),
        "cachedir": False,
        "noplaylist": True,
        "socket_timeout": 20,
        "retries": 5,
        "fragment_retries": 5,
        "retry_sleep_functions": dict.fromkeys(
            ("http", "fragment"), lambda n: RETRY_WAIT * n),
        "skip_unavailable_fragments": False,  # A file with holes is not a finished file.
        "concurrent_fragment_downloads": 4,
        "hls_prefer_native": True,
        "format": _AUDIO if quality == AUDIO else _VIDEO,
        "format_sort": [] if quality == AUDIO else sort,
        **extra,
    }


def clean_error(error):
    """One readable line from a yt-dlp error."""
    text = re.sub(r"\x1b\[[0-9;]*m", "", str(error))
    text = re.sub(r"^ERROR:\s*", "", text)
    text = re.sub(r"^\[[^\]]+\]\s*(?:[\w-]+:\s*)?", "", text)
    text = re.split(r"; please report|\. Use --|\(caused by", text)[0]
    return " ".join(text.split())[:300] or type(error).__name__


def _failure(error):
    return json.dumps({"error": clean_error(error)})


def _row(info, fallback_url=""):
    thumbs = info.get("thumbnails") or [{}]
    url = info.get("webpage_url") or info.get("url") or fallback_url
    return {
        "url": url,
        "title": " ".join(str(info.get("title") or info.get("id") or url).split()),
        "uploader": info.get("uploader") or info.get("channel") or "",
        "duration": int(info.get("duration") or 0),
        "thumb": info.get("thumbnail") or thumbs[-1].get("url") or "",
    }


def _side(info):
    """Height as people say it: a tall 1080x1920 video is 1080p too."""
    sides = [info.get(key) for key in ("width", "height") if info.get(key)]
    return int(min(sides)) if sides else 0


def _size(formats, duration):
    total = 0
    for chosen in formats:
        size = chosen.get("filesize") or chosen.get("filesize_approx")
        size = size or (chosen.get("tbr") or 0) * 125 * (duration or 0)
        if not size:
            return 0  # Half a size would be a wrong size.
        total += size
    return int(total)


def _variants(info):
    """The qualities this video really comes in: each is what `download` would choose."""
    keys = ("id", "title", "extractor", "extractor_key", "webpage_url", "duration", "formats")
    base = {key: info[key] for key in keys if info.get(key)}
    formats = [f for f in base.get("formats") or [] if f.get("vcodec") != "none"]
    sides = sorted({_side(f) for f in formats} - {0}, reverse=True)
    found = []
    for quality in [*map(str, sides), AUDIO]:
        try:
            with YoutubeDL(_options(quality)) as ydl:
                got = ydl.process_ie_result(copy.deepcopy(base), download=False)
        except Exception:
            continue  # Not to be had in this quality.
        chosen = got.get("requested_formats") or [got]
        if quality == AUDIO:
            fits = all(f.get("vcodec") == "none" for f in chosen)
        else:
            fits = str(_side(got)) == quality
        if fits:
            found.append({"quality": quality, "size": _size(chosen, info.get("duration"))})
    return found


def probe(url, limit=LIST_LIMIT):
    """The videos behind a link: one row for a video, many for a playlist or profile."""
    try:
        with YoutubeDL(_options(extract_flat="in_playlist", playlistend=int(limit))) as ydl:
            info = ydl.extract_info(url, download=False)
            if info.get("entries") is None:
                return json.dumps({"title": "", "rows": [{**_row(info, url), "variants": _variants(info)}]})
            rows, seen = [], set()
            for entry in _flat(ydl, info["entries"], int(limit)):
                row = _row(entry)
                if row["url"] and row["url"] not in seen:
                    seen.add(row["url"])
                    rows.append(row)
        return json.dumps({"title": info.get("title") or "", "rows": rows[:int(limit)]})
    except Exception as error:
        return _failure(error)


def _flat(ydl, entries, limit, depth=0):
    """A channel lists its tabs (Videos, Shorts) first; open those one level down."""
    count = 0
    for entry in entries:
        if not entry:
            continue
        tab = entry.get("ie_key") == "YoutubeTab" and depth == 0
        inner = entry.get("entries")
        if tab and inner is None:
            inner = (ydl.extract_info(entry["url"], download=False) or {}).get("entries")
        if inner is not None:
            yield from _flat(ydl, inner, limit, depth + 1)
            continue
        yield entry
        count += 1
        if count >= limit:
            return


def download(url, folder, quality, referer, watcher):
    """Fetch one link into `folder` and return its files: the video, then any extra audio.

    `watcher.progress(done, total, speed, eta)` returns True to stop. A stopped transfer
    keeps its partial files, and the next call goes on from there.
    """
    answer = _fetch(url, folder, quality, referer, watcher)
    if "403" in (json.loads(answer).get("error") or ""):
        stream = _AUDIO_STREAM if quality == AUDIO else _VIDEO_STREAM
        again = _fetch(url, folder, quality, referer, watcher, format=stream)
        if "error" not in json.loads(again):
            return again
    return answer


def _fetch(url, folder, quality, referer, watcher, **extra):
    try:
        options = _options(quality, **extra)
        if referer:
            options["http_headers"] = {"Referer": referer}
        with YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=False)
            if info.get("entries") is not None:
                info = next((entry for entry in info["entries"] if entry), None)
                if info is None:
                    raise ValueError("Nothing to download at this link.")
            if info.get("is_live"):
                raise ValueError("This is a live stream. Try again when it has ended.")
            formats = info.get("requested_formats") or [info]
            sizes = [f.get("filesize") or f.get("filesize_approx") or 0 for f in formats]
            finished = 0
            files = []
            for index, chosen in enumerate(formats):
                rest = sum(sizes[index + 1:])

                def hook(state, base=finished, rest=rest):
                    done = state.get("downloaded_bytes") or 0
                    total = state.get("total_bytes") or state.get("total_bytes_estimate") or 0
                    stop = watcher.progress(
                        int(base + done), int(base + total + rest) if total else 0,
                        int(state.get("speed") or 0), int(state.get("eta") or 0))
                    if stop:
                        raise DownloadCancelled("stopped")

                merged = {key: value for key, value in info.items() if key != "requested_formats"}
                merged.update(chosen)
                path = os.path.join(
                    folder, f"{index}-{_safe(merged.get('format_id'))}.{merged.get('ext') or 'mp4'}")
                ydl._progress_hooks = [hook]
                done, _fresh = ydl.dl(path, merged)
                if not done or not os.path.isfile(path):
                    raise ValueError(ydl.params["logger"].last or "The file could not be saved.")
                finished += os.path.getsize(path)
                files.append(path)
            return json.dumps({**_row(info, url), "files": files,
                               "height": _side(info)})
    except DownloadCancelled:
        return json.dumps({"stopped": True})
    except Exception as error:
        return _failure(error)


def _safe(text):
    return re.sub(r"[^\w-]", "_", str(text or "file"))[:40]
