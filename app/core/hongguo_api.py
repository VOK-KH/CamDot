"""Hongguo (红果) mobile API: X-Gorgon signed listing and play URLs.

Ported from the open-source hongguo-dl flow (fqnovel.com app endpoints).
Used when the website SSR only exposes a short ``vid_list``.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import random
import re
import struct
import time
import uuid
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
last_series_title: str = ""

# Preload bodies match the public player client. They do not need a registered device.
_DETAIL_BIZ = {
    "detail_page_version": 0,
    "need_all_video_definition": False,
    "need_mp4_align": False,
    "source": 7,
    "use_os_player": False,
    "video_platform": 3,
}
_MODEL_BIZ = {
    "detail_page_version": 0,
    "device_level": 3,
    "need_all_video_definition": True,
    "need_mp4_align": False,
    "use_os_player": False,
    "video_platform": 1024,
}
_PLAIN_UA = (
    "com.phoenix.read/71532 (Linux; U; Android 9; SM-N9860; "
    "Build/PQ3A.190705.10241111;tt-ok/3.12.13.20)"
)
_REGISTER_UA = (
    "com.phoenix.read/72232 (Linux; U; Android 16; zh_CN; 25053RT47C; "
    "Build/BP2A.250605.031.A3)"
)
_REGISTER_URL = (
    "https://log5-applog-lf.fqnovel.com/service/2/device_register/"
    "?tt_data=a&cronet_version=8d40f833_2026-03-03"
    "&ttnet_version=4.2.243.31-douyin&use_store_region_cookie=1"
)
_REGISTER_SALT = bytes.fromhex(
    "4dd4c2e6b83162090e52b3c7a6733ba41cb2462b829ab58a196b39db57177524"
    "f49baf7f08e8d68d26a72e37c1a95a2f1f05a51892aef2949732b62a38aadd58"
)
_DEVICE_FILE = "hongguo-device.json"
_registered_device: dict | None = None
_register_retry_at = 0.0


def _new_device_id() -> str:
    return str(1_000_000_000_000_000_000 + random.getrandbits(63) % 8_000_000_000_000_000_000)


def _device_ids(*, fresh=False):
    global _device_id, _install_id
    if fresh or _device_id is None:
        _device_id = _new_device_id()
        _install_id = _new_device_id()
    return _device_id, _install_id


def _device_state_path():
    try:
        from app.core.runtime import state_dir

        folder = state_dir()
        if folder:
            return os.path.join(folder, _DEVICE_FILE)
    except Exception:
        return ""
    return ""


def _numeric_api_id(value) -> str:
    text = str(value or "").strip()
    if re.fullmatch(r"\d{1,30}", text) and re.search(r"[1-9]", text):
        return text
    return ""


def _id_from_register_body(body: dict, name: str) -> str:
    if not isinstance(body, dict):
        return ""
    preferred = body.get(f"{name}_str")
    value = body.get(name) if preferred in (None, "") else preferred
    return _numeric_api_id(value)


def encode_register_payload(header: dict, now_ms: int, random_bytes: bytes) -> bytes:
    """ttEncrypt body: magic + 32-byte seed + AES-CBC(SHA-512(gzip) || gzip)."""
    from Crypto.Cipher import AES
    from Crypto.Util.Padding import pad

    raw = json.dumps(
        {"magic_tag": "ss_app_log", "header": header, "_gen_time": now_ms},
        separators=(",", ":"),
    ).encode("utf-8")
    compressed = gzip.compress(raw)
    digest = hashlib.sha512(random_bytes).digest()
    derived = hashlib.sha512(digest + _REGISTER_SALT).digest()
    plaintext = hashlib.sha512(compressed).digest() + compressed
    cipher = AES.new(derived[:16], AES.MODE_CBC, derived[16:32])
    return bytes.fromhex("746305100000") + random_bytes + cipher.encrypt(pad(plaintext, 16))


def _register_playback_device() -> dict | None:
    now_ms = int(time.time() * 1000)
    cdid = str(uuid.uuid4())
    header = {
        "display_name": "红果免费短剧",
        "update_version_code": 73932,
        "manifest_version_code": 73932,
        "app_version_minor": "7.3.9.32",
        "aid": 8662,
        "channel": "update_64",
        "package": "com.phoenix.read",
        "app_version": "7.3.9.32",
        "version_code": 73932,
        "sdk_version": "3.7.0-rc.34-fanqie-xiaoshuo",
        "os": "Android",
        "os_version": "16",
        "os_api": 36,
        "device_model": "25053RT47C",
        "device_brand": "Redmi",
        "device_manufacturer": "Redmi",
        "cpu_abi": "arm64-v8a",
        "cdid": cdid,
        "sig_hash": "56a962410c494bbaf0b58dba20cae56f",
        "openudid": os.urandom(8).hex(),
        "clientudid": str(uuid.uuid4()),
        "region": "CN",
        "tz_name": "Asia/Shanghai",
        "tz_offset": 28800,
        "language": "zh",
        "device_platform": "android",
        "req_id": str(uuid.uuid4()),
        "apk_first_install_time": now_ms,
    }
    try:
        payload = encode_register_payload(header, now_ms, os.urandom(32))
    except Exception:
        return None
    headers = {
        "User-Agent": _REGISTER_UA,
        "Accept": "application/json",
        "Content-Type": "application/octet-stream;tt-data=a",
        "log-encode-type": "gzip",
        "x-ss-dp": "8662",
        "x-ss-req-ticket": str(now_ms),
        "sdk-version": "2",
        "passport-sdk-version": "5051452",
        "x-ss-stub": hashlib.md5(payload).hexdigest().upper(),
    }
    body = None
    try:
        from curl_cffi import requests as curl_requests

        resp = curl_requests.post(
            _REGISTER_URL, data=payload, headers=headers, timeout=8, impersonate="chrome",
        )
        if resp.status_code == 200 and resp.content:
            body = resp.content
    except Exception:
        body = None
    if body is None:
        try:
            import requests

            resp = requests.post(_REGISTER_URL, data=payload, headers=headers, timeout=8)
            if resp.status_code == 200 and resp.content:
                body = resp.content
        except Exception:
            return None
    parsed = _parse_api_json(body or b"")
    if not parsed:
        return None
    device_id = _id_from_register_body(parsed, "device_id")
    install_id = _id_from_register_body(parsed, "install_id")
    if not device_id or not install_id:
        return None
    return {"device_id": device_id, "iid": install_id, "cdid": cdid}


def _load_saved_device() -> dict | None:
    path = _device_state_path()
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    device_id = _numeric_api_id(data.get("device_id"))
    install_id = _numeric_api_id(data.get("iid"))
    cdid = str(data.get("cdid") or "").strip()
    if not device_id or not install_id:
        return None
    return {"device_id": device_id, "iid": install_id, "cdid": cdid}


def _save_device(ident: dict) -> None:
    path = _device_state_path()
    if not path:
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(ident, handle)
    except OSError:
        return


def playback_device() -> dict | None:
    """Registered Hongguo device. Unsigned random ids get an empty HTTP 200."""
    global _registered_device, _register_retry_at
    if _registered_device:
        return _registered_device
    saved = _load_saved_device()
    if saved:
        _registered_device = saved
        return saved
    if time.time() < _register_retry_at:
        return None
    ident = _register_playback_device()
    if not ident:
        _register_retry_at = time.time() + 10
        return None
    _registered_device = ident
    _save_device(ident)
    return ident


def _common_query(*, fresh=False):
    ident = None if fresh else playback_device()
    if ident:
        device_id, install_id = ident["device_id"], ident["iid"]
    else:
        device_id, install_id = _device_ids(fresh=fresh or ident is None)
    query = {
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
    if ident and ident.get("cdid"):
        query["cdid"] = ident["cdid"]
    return query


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


def _plain_query():
    """Query string used by the public preload API (no fake device id)."""
    return {
        "ac": "wifi",
        "channel": "oppo_8662_64",
        "aid": "8662",
        "app_name": "novelread",
        "version_code": "71532",
        "version_name": "7.1.5.32",
        "device_platform": "android",
        "os": "android",
        "ssmix": "a",
        "device_type": "SM-N9860",
        "device_brand": "Samsung",
        "language": "zh",
        "os_api": "28",
        "os_version": "9",
        "manifest_version_code": "71532",
        "resolution": "900*1600",
        "dpi": "320",
        "update_version_code": "71532",
        "_rticket": str(int(time.time() * 1000)),
    }


def _post_plain(path: str, body: dict, *, hosts=None, timeout=25) -> dict | None:
    """POST a player preload endpoint without X-Gorgon.

    A random device id makes ByteDance answer with an empty 200. The preload
    routes used by the public downloader omit device registration.
    """
    body_bytes = json.dumps(body, separators=(",", ":")).encode("utf-8")
    for host in hosts or _API_HOSTS:
        q = _plain_query()
        headers = {
            "User-Agent": _PLAIN_UA,
            "Accept": "application/json; charset=utf-8,application/x-protobuf",
            "Content-Type": "application/json; charset=utf-8",
            "Accept-Encoding": "gzip",
            "Host": host.split("://", 1)[-1].split("/", 1)[0],
        }
        url = host.rstrip("/") + path
        for client_name in ("curl", "requests"):
            try:
                if client_name == "curl":
                    from curl_cffi import requests as curl_requests

                    resp = curl_requests.post(
                        url, params=q, data=body_bytes, headers=headers,
                        timeout=timeout, impersonate="chrome",
                    )
                else:
                    import requests

                    resp = requests.post(
                        url, params=q, data=body_bytes, headers=headers, timeout=timeout,
                    )
            except Exception:
                continue
            if resp.status_code == 200 and resp.content:
                parsed = _parse_api_json(resp.content)
                if parsed is not None:
                    return parsed
            break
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


def _episodes_from_payload(root: dict | None, series_id: str) -> list[dict]:
    """Episode rows from either preload ``data[series_id]`` or ``video_detail``."""
    global last_series_title
    if not isinstance(root, dict):
        return []
    data = root.get("data") if isinstance(root.get("data"), dict) else {}
    series_id = str(series_id or "").strip()
    vd = None
    block = data.get(series_id) if series_id else None
    if isinstance(block, dict):
        nested = block.get("video_data") if isinstance(block.get("video_data"), dict) else None
        vd = nested or block
    if not isinstance(vd, dict) or not isinstance(vd.get("video_list"), list):
        nested = data.get("video_data") if isinstance(data.get("video_data"), dict) else None
        vd = nested if isinstance(nested, dict) else {}
    if vd.get("series_id") and str(vd.get("series_id")) != series_id:
        return []
    title = str(vd.get("series_title") or vd.get("series_name") or "").strip()
    if title:
        last_series_title = title
    video_list = vd.get("video_list") if isinstance(vd.get("video_list"), list) else []
    episodes = []
    for item in video_list:
        if not isinstance(item, dict):
            continue
        if item.get("series_id") and str(item.get("series_id")) != series_id:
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


def _pick_stream(video_model) -> tuple[str, str, bool]:
    """Best plain MP4 from a video_model object. Skips ByteVC2."""
    vm = video_model
    if isinstance(vm, str):
        try:
            vm = json.loads(vm) if vm else {}
        except (ValueError, json.JSONDecodeError):
            vm = {}
    if not isinstance(vm, dict):
        return "", "", False
    video_list = vm.get("video_list")
    if isinstance(video_list, dict):
        entries = list(video_list.values())
    elif isinstance(video_list, list):
        entries = video_list
    else:
        entries = []
    best_url = ""
    best_spade = ""
    best_score = -1
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        meta = entry.get("video_meta") if isinstance(entry.get("video_meta"), dict) else {}
        codec = str(meta.get("codec_type") or "").lower()
        if codec == "bytevc2":
            continue
        codec_rank = 2
        if codec in ("h264", "avc", "avc1"):
            codec_rank = 0
        elif codec in ("h265", "hevc", "hvc1", "bytevc1"):
            codec_rank = 1
        defn = str(meta.get("definition") or "")
        dm = re.search(r"(\d+)", defn)
        height = int(dm.group(1)) if dm else 0
        width = int(meta.get("vwidth") or 0)
        pixels = width * int(meta.get("vheight") or 0)
        score = (2 - codec_rank) * 10_000_000_000 + height * 1_000_000 + pixels
        main = ""
        for raw in (entry.get("main_url"), entry.get("backup_url")):
            candidate = _unescape_stream_url(str(raw or ""))
            if candidate.startswith("http"):
                main = candidate
                break
        if not main or score <= best_score:
            continue
        enc = entry.get("encrypt_info") if isinstance(entry.get("encrypt_info"), dict) else {}
        best_score = score
        best_url = main
        best_spade = str(enc.get("spade_a") or "")
    if not best_url:
        return "", "", False
    return best_url, best_spade, bool(best_spade)


def fetch_episode_list(
    series_id: str, *, timeout=30, cookie_header="",
) -> list[dict]:
    """Full episode list. Preload first, then signed ``video_detail/v1/``."""
    global last_list_note, last_series_title
    last_list_note = ""
    last_series_title = ""
    series_id = str(series_id or "").strip()
    if not series_id:
        return []
    preloaded = _episodes_from_payload(
        _post_plain(
            "/novel/player/multi_video_detail/preload/v1",
            {
                "biz_param": _DETAIL_BIZ,
                "dr_scene": "preload",
                "series_id": series_id,
            },
            timeout=timeout,
        ),
        series_id,
    )
    if preloaded:
        return preloaded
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
    return _episodes_from_payload(root, series_id)


def fetch_app_play_url(series_id: str, vid: str, *, timeout=30) -> tuple[str, str, bool]:
    """Play URL. Web MP4, then preload model, then signed ``video_model/v1/``.

    Returns ``(main_url, spade_a, encrypted)``.
    """
    series_id = str(series_id or "").strip()
    vid = str(vid or "").strip()
    web_url = scrape_player_main_url(series_id, vid, timeout=timeout)
    if web_url:
        return web_url, "", False

    if vid:
        preloaded = _post_plain(
            "/novel/player/multi_video_model/preload/v1",
            {
                "biz_param": _MODEL_BIZ,
                "dr_scene": "preload",
                "mixed_video_id_map": {"1004": [vid]},
            },
            hosts=("https://reading.snssdk.com",) + _API_HOSTS,
            timeout=min(timeout, 20),
        )
        data = preloaded.get("data") if isinstance(preloaded, dict) else {}
        item = data.get(vid) if isinstance(data, dict) else None
        if isinstance(item, dict):
            picked = _pick_stream(item.get("video_model"))
            if picked[0]:
                return picked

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
    return _pick_stream(data.get("video_model"))


def merge_app_episodes(catalog: list[dict], app_rows: list[dict]) -> list[dict]:
    if not app_rows:
        return list(catalog or [])
    if len(app_rows) <= len(catalog or []):
        return list(catalog or [])
    return list(app_rows)