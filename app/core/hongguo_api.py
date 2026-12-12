"""Hongguo (红果) mobile API: X-Gorgon signed listing and play URLs.

Ported from the open-source hongguo-dl flow (fqnovel.com app endpoints).
Used when the website SSR only exposes a short ``vid_list``.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import struct
import time
from urllib.parse import urlencode

# Primary + fallbacks (ByteDance novel CDN hosts).
_API_HOSTS = (
    "https://api5-normal-sinfonlineb.fqnovel.com",
    "https://api5-normal-lf.fqnovel.com",
    "https://reading.snssdk.com",
)

_APP_UA = (
    "com.phoenix.read/73532 (Linux; U; Android 16; zh_CN; 25053RT47C; "
    "Build/BP2A.250605.031.A3; Cronet/TTNetVersion:04657795 2026-01-23 "
    "QuicVersion:c67e9834 2025-09-08)"
)

_WEB_PLAYER_UA = (
    "Mozilla/5.0 (Linux; Android 16; 25053RT47C) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36"
)

_MAIN_URL_RE = re.compile(r'"main_url"\s*:\s*"([^"]+)"')

_device_id: str | None = None
_install_id: str | None = None
last_list_note: str = ""
last_api_error: str = ""


def _new_device_id() -> str:
    return str(1_000_000_000_000_000_000 + random.getrandbits(63) % 8_000_000_000_000_000_000)


def _device_ids(*, fresh=False):
    global _device_id, _install_id
    if fresh or _device_id is None:
        _device_id = _new_device_id()
        _install_id = _new_device_id()
    return _device_id, _install_id


def _common_query(*, fresh=False):
    device_id, install_id = _device_ids(fresh=fresh)
    return {
        "aid": "8662",
        "app_name": "novelread",
        "version_code": "73532",
        "version_name": "7.3.5.32",
        "manifest_version_code": "73532",
        "update_version_code": "73532",
        "channel": "update_64",
        "device_platform": "android",
        "os": "android",
        "ssmix": "a",
        "device_type": "25053RT47C",
        "device_brand": "Redmi",
        "language": "zh",
        "os_api": "36",
        "os_version": "16",
        "resolution": "1280*2772",
        "dpi": "520",
        "ac": "wifi",
        "device_id": device_id,
        "iid": install_id,
    }


def _app_headers():
    return {
        "User-Agent": _APP_UA,
        "Accept-Encoding": "gzip",
        "Accept": "application/json",
        "Content-Type": "application/json; charset=utf-8",
        "X-XS-From-Web": "0",
        "Sdk-Version": "2",
    }


def _rotl8(b, n):
    return ((b << n) | (b >> (8 - n))) & 0xFF


def _rev8(b):
    return int(f"{b:08b}"[::-1], 2)


def _sign_request(query_str: str, body: bytes, now: float) -> dict:
    """X-Gorgon / X-Khronos (juku-backend style)."""
    ts = int(now)
    query_hash = hashlib.md5(query_str.encode()).digest()
    payload = bytearray(20)
    payload[0:4] = query_hash[0:4]
    stub = None
    if body:
        body_hash = hashlib.md5(body).digest()
        payload[4:8] = body_hash[0:4]
        stub = body_hash.hex().upper()
    payload[12:16] = bytes([0, 6, 11, 28])
    struct.pack_into(">I", payload, 16, ts)
    key = bytes(
        [
            0x44, 0xB9, 0xB9, 0xD9, 0xA4, 0xAE, 0xF9, 0xFC, 0xA4, 0x93, 0xAA, 0x75,
            0x7C, 0xA3, 0xC2, 0xC4, 0xA4, 0x96, 0x93, 0x8F,
        ]
    )
    for i in range(len(payload)):
        payload[i] ^= key[i]
    for i in range(len(payload)):
        payload[i] = _rev8(_rotl8(payload[i], 4) ^ payload[(i + 1) % len(payload)]) ^ 0xFF ^ len(payload)
    signature = bytes([0x84, 0x04, 0x40, 0x1C, 0, 0]) + bytes(payload)
    out = {
        "X-Khronos": str(ts),
        "X-Gorgon": signature.hex().upper(),
        "X-SS-Req-Ticket": str(int(now * 1000)),
    }
    if stub:
        out["X-SS-STUB"] = stub
    return out


def _parse_api_json(raw: bytes | str):
    if not raw:
        return None
    if isinstance(raw, bytes):
        text = raw.decode("utf-8", errors="replace")
    else:
        text = raw
    try:
        data = json.loads(text)
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    code = data.get("code", data.get("Code"))
    if code not in (0, None, "0"):
        return None
    return data


def _post_signed(
    path: str, body: dict, *, timeout=30, cookie_header="",
) -> dict | None:
    global last_api_error
    body_bytes = json.dumps(body, separators=(",", ":")).encode("utf-8")
    last_err = None
    for host in _API_HOSTS:
        for fresh in (False, True):
            q = _common_query(fresh=fresh)
            q["_rticket"] = str(int(time.time() * 1000))
            qs = urlencode(q)
            headers = dict(_app_headers())
            headers["Host"] = host.split("://", 1)[-1].split("/", 1)[0]
            sig = _sign_request(qs, body_bytes, time.time())
            for key, val in sig.items():
                if val:
                    headers[key] = val
            if cookie_header:
                headers["Cookie"] = cookie_header
            url = host.rstrip("/") + path
            empty_reply = False
            for attempt in range(3):
                if empty_reply:
                    break
                if attempt:
                    time.sleep(1.5 * attempt)
                try:
                    from curl_cffi import requests as curl_requests

                    resp = curl_requests.post(
                        url,
                        params=q,
                        data=body_bytes,
                        headers=headers,
                        timeout=timeout,
                        impersonate="chrome",
                    )
                    if resp.status_code == 200 and resp.content:
                        parsed = _parse_api_json(resp.content)
                        if parsed is not None:
                            return parsed
                    if resp.status_code == 200 and not resp.content:
                        # ByteDance answers an unregistered device with an empty 200.
                        # Retrying the same device is pointless; move to the next one.
                        empty_reply = True
                        last_err = "empty_reply"
                        continue
                    last_err = f"empty_or_error status={resp.status_code}"
                except Exception as exc:
                    last_err = str(exc)
                try:
                    import requests

                    resp = requests.post(url, params=q, data=body_bytes, headers=headers, timeout=timeout)
                    if resp.status_code == 200 and resp.content:
                        parsed = _parse_api_json(resp.content)
                        if parsed is not None:
                            return parsed
                    if resp.status_code == 200 and not resp.content:
                        empty_reply = True
                        last_err = "empty_reply"
                        continue
                    last_err = f"requests empty status={resp.status_code}"
                except Exception as exc:
                    last_err = str(exc)
    last_api_error = str(last_err or "")
    return None


def _unescape_stream_url(url: str) -> str:
    if not url:
        return ""
    return (
        url.replace("\\u002f", "/")
        .replace("\\u002F", "/")
        .replace("\\/", "/")
    )


def scrape_player_main_url(series_id: str, vid: str, *, timeout=25) -> str:
    """Scrape embedded main_url from Hongguo / novelquick player HTML."""
    series_id = str(series_id or "").strip()
    vid = str(vid or "").strip()
    if not series_id or not vid:
        return ""
    hosts = (
        ("https://hongguoduanju.com", "https://hongguoduanju.com/"),
        ("https://novelquickapp.com", "https://novelquickapp.com/"),
    )
    for origin, referer in hosts:
        page_url = f"{origin}/player/{series_id}/{vid}"
        headers = {
            "User-Agent": _WEB_PLAYER_UA,
            "Referer": referer,
        }
        text = ""
        try:
            from curl_cffi import requests as curl_requests

            resp = curl_requests.get(page_url, headers=headers, timeout=timeout, impersonate="chrome")
            if resp.status_code < 400:
                text = resp.text or ""
        except Exception:
            pass
        if not text:
            try:
                import urllib.request

                req = urllib.request.Request(page_url, headers=headers)
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    text = resp.read().decode("utf-8", errors="replace")
            except Exception:
                continue
        if not text:
            continue
        idx = text.find("video_player_info")
        segment = text[idx : idx + 8000] if idx >= 0 else text
        match = _MAIN_URL_RE.search(segment)
        if match:
            main = _unescape_stream_url(match.group(1))
            if main.startswith("http"):
                return main
    return ""


def fetch_episode_list(
    series_id: str, *, timeout=30, cookie_header="",
) -> list[dict]:
    """Full episode list via ``video_detail/v1/``. Each row: vid, index, title."""
    global last_list_note
    last_list_note = ""
    series_id = str(series_id or "").strip()
    if not series_id:
        return []
    root = _post_signed(
        "/novel/player/video_detail/v1/",
        {"series_id": series_id},
        timeout=timeout,
        cookie_header=cookie_header,
    )
    if not root:
        if last_api_error == "empty_reply":
            last_list_note = (
                "Hongguo app catalogue API sent an empty reply: it only answers devices "
                "registered with Hongguo, so the full episode list is unavailable."
            )
        else:
            last_list_note = (
                "Hongguo app catalogue API returned no data "
                f"({last_api_error or 'network 风控'}). "
                "Try browser cookies after login or another network."
            )
        return []
    data = root.get("data") if isinstance(root.get("data"), dict) else {}
    vd = data.get("video_data") if isinstance(data.get("video_data"), dict) else {}
    video_list = vd.get("video_list") if isinstance(vd.get("video_list"), list) else []
    episodes = []
    for item in video_list:
        if not isinstance(item, dict):
            continue
        vid = str(item.get("vid") or item.get("video_id") or "").strip()
        if not vid:
            continue
        episodes.append({
            "vid": vid,
            "index": int(item.get("vid_index") or len(episodes) + 1),
            "title": str(item.get("title") or "").strip(),
        })
    episodes.sort(key=lambda row: row["index"])
    return episodes


def fetch_app_play_url(series_id: str, vid: str, *, timeout=30) -> tuple[str, str, bool]:
    """``video_model/v1/`` play URL. Returns ``(main_url, spade_a, encrypted)``."""
    series_id = str(series_id or "").strip()
    vid = str(vid or "").strip()
    web_url = scrape_player_main_url(series_id, vid, timeout=timeout)
    if web_url:
        return web_url, "", False

    root = _post_signed(
        "/novel/player/video_model/v1/",
        {
            "video_id": vid,
            "content_type": 1,
            "biz_param": {"need_all_video_definition": True, "video_platform": 3},
        },
        timeout=timeout,
        cookie_header="",
    )
    if not root:
        return "", "", False
    data = root.get("data") if isinstance(root.get("data"), dict) else {}
    vm = data.get("video_model")
    if isinstance(vm, str):
        try:
            vm = json.loads(vm) if vm else {}
        except (ValueError, json.JSONDecodeError):
            vm = {}
    if not isinstance(vm, dict):
        return "", "", False
    video_list = vm.get("video_list") if isinstance(vm.get("video_list"), list) else []
    best_url = ""
    best_spade = ""
    best_score = -1
    for entry in video_list:
        if not isinstance(entry, dict):
            continue
        meta = entry.get("video_meta") if isinstance(entry.get("video_meta"), dict) else {}
        codec = str(meta.get("codec_type") or "").lower()
        if codec == "bytevc2":
            continue
        defn = str(meta.get("definition") or "")
        dm = re.search(r"(\d+)", defn)
        score = int(dm.group(1)) if dm else 0
        score = score * 1_000_000 + int(meta.get("vwidth") or 0) * int(meta.get("vheight") or 0)
        main = _unescape_stream_url(str(entry.get("main_url") or ""))
        if not main.startswith("http"):
            continue
        if score > best_score:
            enc = entry.get("encrypt_info") if isinstance(entry.get("encrypt_info"), dict) else {}
            best_score = score
            best_url = main
            best_spade = str(enc.get("spade_a") or "")
    if not best_url:
        return "", "", False
    return best_url, best_spade, bool(best_spade)


def merge_app_episodes(catalog: list[dict], app_rows: list[dict]) -> list[dict]:
    if not app_rows:
        return list(catalog or [])
    if len(app_rows) <= len(catalog or []):
        return list(catalog or [])
    return list(app_rows)