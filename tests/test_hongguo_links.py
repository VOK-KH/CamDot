import json
import os
import tempfile
import unittest

from app.core.hongguo_api import _episodes_from_payload, _pick_stream
from app.core.web_media import (
    _hongguo_candidate_urls,
    _hongguo_episode_catalog,
    _hongguo_payload_ok,
    _mp4_file_ok,
)
from app.core.urls import (
    classify_source,
    extract_supported_urls,
    hongguo_play_ids,
    normalize_source_url,
)
from app.core.urls import FEED, SINGLE


class HongguoShareLinks(unittest.TestCase):
    def test_share_query_becomes_series_page(self):
        text = "打开红果 https://share.example/s/abc?video_series_id=7612345678"
        self.assertEqual(
            extract_supported_urls(text),
            ["https://hongguoduanju.com/detail?series_id=7612345678"],
        )

    def test_pasted_series_id_text(self):
        self.assertEqual(
            extract_supported_urls("video_series_id=99887766"),
            ["https://hongguoduanju.com/detail?series_id=99887766"],
        )

    def test_prefixed_key_is_not_a_series_id(self):
        self.assertEqual(extract_supported_urls("not_series_id=1234567"), [])
        self.assertEqual(extract_supported_urls("not_video_series_id=1234567"), [])

    def test_novelquick_player_rewrites_to_official_page(self):
        raw = "https://novelquickapp.com/player/42/v1_episode"
        self.assertEqual(hongguo_play_ids(raw), ("42", "v1_episode"))
        self.assertEqual(
            normalize_source_url(raw),
            "https://hongguoduanju.com/player/42/v1_episode",
        )
        self.assertEqual(classify_source(raw), SINGLE)

    def test_detail_page_is_a_series_feed(self):
        url = "https://hongguoduanju.com/detail?series_id=77"
        self.assertEqual(hongguo_play_ids(url), ("77", ""))
        self.assertEqual(classify_source(url), FEED)

    def test_scheme_params_series_id(self):
        raw = 'https://share.example/open?schemeParams=%7B%22video_id%22%3A%22556677%22%7D'
        self.assertEqual(
            extract_supported_urls(raw),
            ["https://hongguoduanju.com/detail?series_id=556677"],
        )


def _router_html(loader):
    payload = json.dumps({"loaderData": loader}, ensure_ascii=False)
    return f"<script>window._ROUTER_DATA = {payload}</script>"


class _HtmlResponse:
    def __init__(self, body):
        self._body = body.encode("utf-8")

    def read(self):
        return self._body

    def geturl(self):
        return "https://hongguoduanju.com/player/88"

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class HongguoPlayerList(unittest.TestCase):
    def test_player_route_beats_a_shorter_preview(self):
        html = _router_html({
            "detail_page": {
                "seriesDetail": {
                    "series_id": "88",
                    "series_name": "Preview",
                    "episode_cnt": 4,
                    "vid_list": ["v1_aaaaaaaaaaaaaaaaaaaa", "v1_bbbbbbbbbbbbbbbbbbbb"],
                }
            },
            "player_(series_id)/page": {
                "series_id": "88",
                "isSuccess": True,
                "seriesDetail": {
                    "series_id": "88",
                    "series_name": "Full Show",
                    "episode_cnt": 4,
                    "vid_list": ["101", "102", "103", "104"],
                },
            },
        })

        called = []

        def opener(req, timeout=15):
            called.append(req.full_url)
            raise OSError(req.full_url)

        detail, episodes = _hongguo_episode_catalog("88", html, opener=opener)
        self.assertEqual(called, [])
        self.assertEqual(detail.get("series_name"), "Full Show")
        self.assertEqual([row["vid"] for row in episodes], ["101", "102", "103", "104"])

    def test_series_player_page_fills_a_short_detail_list(self):
        detail_html = _router_html({
            "detail_page": {
                "seriesDetail": {
                    "series_id": "88",
                    "series_name": "Preview",
                    "episode_cnt": 4,
                    "vid_list": ["v1_aaaaaaaaaaaaaaaaaaaa"],
                }
            }
        })
        player_html = _router_html({
            "player_(series_id)/page": {
                "series_id": "88",
                "isSuccess": True,
                "seriesDetail": {
                    "series_id": "88",
                    "series_name": "Full Show",
                    "episode_cnt": 4,
                    "vid_list": ["201", "202", "203", "204"],
                },
            }
        })

        def opener(req, timeout=15):
            self.assertIn("/player/88", req.full_url)
            return _HtmlResponse(player_html)

        detail, episodes = _hongguo_episode_catalog("88", detail_html, opener=opener)
        self.assertEqual(detail.get("series_name"), "Full Show")
        self.assertEqual([row["index"] for row in episodes], [1, 2, 3, 4])
        self.assertEqual(episodes[-1]["vid"], "204")


class HongguoDeviceRegister(unittest.TestCase):
    def test_register_payload_matches_app_envelope(self):
        from app.core.hongguo_api import encode_register_payload

        payload = encode_register_payload({"aid": 8662, "cdid": "abc"}, 1700000000000, b"\x11" * 32)
        self.assertTrue(payload.startswith(bytes.fromhex("746305100000")))
        self.assertEqual(payload[6:38], b"\x11" * 32)
        self.assertGreater(len(payload), 70)

    def test_register_ids_ignore_zero_and_text(self):
        from app.core.hongguo_api import _id_from_register_body

        body = {"device_id": 0, "device_id_str": "739291001122334455", "install_id": "not-a-number"}
        self.assertEqual(_id_from_register_body(body, "device_id"), "739291001122334455")
        self.assertEqual(_id_from_register_body(body, "install_id"), "")


class HongguoPreloadParse(unittest.TestCase):
    def test_preload_detail_rows(self):
        root = {
            "code": 0,
            "data": {
                "88": {
                    "video_data": {
                        "series_id": "88",
                        "series_title": "Sample",
                        "video_list": [
                            {"vid": "v1_b", "vid_index": 2, "title": "two", "series_id": "88"},
                            {"vid": "v1_a", "vid_index": 1, "title": "one", "series_id": "88"},
                            {"vid": "other", "vid_index": 3, "series_id": "99"},
                        ],
                    }
                }
            },
        }
        rows = _episodes_from_payload(root, "88")
        self.assertEqual([row["vid"] for row in rows], ["v1_a", "v1_b"])
        self.assertEqual(rows[0]["index"], 1)

    def test_pick_stream_prefers_h264(self):
        model = {
            "video_list": [
                {
                    "main_url": "https://cdn.example/hevc.mp4",
                    "video_meta": {"codec_type": "h265", "definition": "1080p", "vwidth": 1920, "vheight": 1080},
                },
                {
                    "main_url": "https://cdn.example/avc.mp4",
                    "video_meta": {"codec_type": "h264", "definition": "720p", "vwidth": 1280, "vheight": 720},
                    "encrypt_info": {"spade_a": "abc"},
                },
            ]
        }
        url, spade, encrypted = _pick_stream(model)
        self.assertEqual(url, "https://cdn.example/avc.mp4")
        self.assertEqual(spade, "abc")
        self.assertTrue(encrypted)


class HongguoDownloadCheck(unittest.TestCase):
    def test_html_and_tiny_bodies_are_rejected(self):
        self.assertFalse(_hongguo_payload_ok(b"<!doctype html><html></html>"))
        self.assertFalse(_hongguo_payload_ok(b'{"error":"locked"}' + b" " * 2000))
        self.assertTrue(_hongguo_payload_ok(b"\x00\x00\x00\x18ftyp" + b"\x00" * 2000))

    def test_saved_file_must_be_a_real_mp4(self):
        with tempfile.TemporaryDirectory() as folder:
            good = os.path.join(folder, "good.mp4")
            with open(good, "wb") as handle:
                handle.write(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 20000)
            bad = os.path.join(folder, "bad.mp4")
            with open(bad, "wb") as handle:
                handle.write(b"<html>" + b" " * 20000)
            self.assertTrue(_mp4_file_ok(good))
            self.assertFalse(_mp4_file_ok(bad))

    def test_backup_url_is_kept_once(self):
        info = {
            "hongguo_urls": [
                "https://cdn.example/a.mp4",
                "https://cdn.example/b.mp4",
            ],
            "hongguo_backup_url": "https://cdn.example/b.mp4",
        }
        self.assertEqual(
            _hongguo_candidate_urls("https://cdn.example/a.mp4", info),
            ["https://cdn.example/a.mp4", "https://cdn.example/b.mp4"],
        )


if __name__ == "__main__":
    unittest.main()
