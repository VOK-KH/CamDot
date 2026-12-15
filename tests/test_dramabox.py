import json
import os
import tempfile
import unittest
from unittest.mock import patch

from app.core import web_media
from app.core.urls import FEED, classify_source, dramabox_play_ids, is_bilibili_season_url

SHARE_URL = (
    "https://sharet.dramabox.com/play?bid=42000018529&cid=701151231&cindex=0"
    "&lan=en&st=98&rf=1"
)
FREE_MP4 = "https://hwvideoseo.dramaboxdb.com/1/701151231.720p.narrowv3.mp4?Expires=1&Signature=x"
PREVIEW_MP4 = "https://hwztvideo.dramaboxdb.com/1/701151242.720p.nav2.15s.mp4?Expires=1&Signature=y"


def _next_data(page_props):
    body = json.dumps({"props": {"pageProps": page_props}})
    return f'<html><script id="__NEXT_DATA__" type="application/json">{body}</script></html>'


def _series_html():
    chapters = [
        {"id": "701151231", "index": 0, "unlock": True, "mp4": FREE_MP4, "m3u8Url": "", "duration": 294750},
        {"id": "701151232", "index": 1, "unlock": True, "mp4": FREE_MP4, "m3u8Url": "", "duration": 120000},
        {"id": "701151242", "index": 2, "unlock": False, "mp4": "", "m3u8Url": "", "duration": 137651},
    ]
    return _next_data({
        "bookInfo": {
            "bookId": "42000018529",
            "bookName": "Tempest: The Last Mecha",
            "bookNameLower": "tempest-the-last-mecha",
        },
        "chapterList": chapters,
    })


class DramaBoxShareLinks(unittest.TestCase):
    def test_share_link_is_series(self):
        self.assertEqual(dramabox_play_ids(SHARE_URL), ("42000018529", ""))
        self.assertTrue(is_bilibili_season_url(SHARE_URL))
        self.assertEqual(classify_source(SHARE_URL), FEED)

    def test_share_link_without_bid_is_ignored(self):
        self.assertEqual(dramabox_play_ids("https://sharet.dramabox.com/play?cid=1"), ("", ""))


class DramaBoxSeriesCollect(unittest.TestCase):
    def setUp(self):
        web_media._DRAMABOX_SERIES_CACHE.clear()

    def test_share_link_collects_free_episodes_from_series_page(self):
        fetched = []

        def fake_fetch(url, **_kw):
            fetched.append(url)
            return _series_html(), "https://www.dramaboxdb.com/movie/42000018529/tempest-the-last-mecha"

        logs = []
        with patch.object(web_media, "fetch_text", side_effect=fake_fetch):
            entries = web_media.extract_web_feed(SHARE_URL, log=logs.append)

        self.assertEqual(fetched, ["https://www.dramaboxdb.com/movie/42000018529"])
        self.assertEqual([e["title"] for e in entries], [
            "Tempest: The Last Mecha E1",
            "Tempest: The Last Mecha E2",
        ])
        self.assertTrue(entries[0]["url"].startswith(
            "https://www.dramaboxdb.com/ep/42000018529_tempest-the-last-mecha/701151231"
        ))
        self.assertTrue(any("2 of 3 episodes are free" in line for line in logs))

    def test_preview_stream_is_reported_as_locked(self):
        html = _next_data({
            "bookInfo": {"bookId": "42000018529", "bookName": "Tempest"},
            "chapterList": [
                {"id": "701151242", "index": 0, "unlock": False, "mp4": "", "m3u8Url": ""},
            ],
            "chapterId": "701151242",
            "freeSource": PREVIEW_MP4,
        })
        url = "https://www.dramaboxdb.com/ep/42000018529_tempest/701151242_Episode-1"
        info = web_media._dramabox_media_info(url, html, url)
        self.assertEqual(info["dramabox_error"], "locked")
        self.assertEqual(info["media"], [])

    def test_free_stream_is_downloadable(self):
        html = _series_html()
        url = "https://www.dramaboxdb.com/ep/42000018529_tempest/701151232_Episode-2"
        info = web_media._dramabox_media_info(url, html, url)
        self.assertEqual(info["media"], [("video", FREE_MP4)])
        self.assertEqual(info["episode_number"], 2)
        self.assertNotIn("dramabox_error", info)

    def test_preview_detection(self):
        self.assertTrue(web_media._dramabox_is_preview(PREVIEW_MP4))
        self.assertFalse(web_media._dramabox_is_preview(FREE_MP4))


_MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64


class DownloadCheckRetry(unittest.TestCase):
    def _download(self, page_url, info, fetch):
        logs = []
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(web_media, "extract_web_media", return_value=info), \
                patch.object(web_media, "fetch_bytes", side_effect=fetch):
            ok = web_media.download_with_fallback(
                page_url, folder, item_id="ep1", media_kinds={"video"}, log=logs.append,
            )
            saved = [name for name in os.listdir(folder) if name.endswith(".mp4")]
        return ok, saved, logs

    def test_dramabox_retries_when_the_first_body_is_html(self):
        calls = {"n": 0}

        def fetch(url, **_kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                return b"<!doctype html><html>blocked</html>"
            return _MP4

        info = {"id": "ep1", "media": [("video", "https://cdn.dramaboxdb.com/stream/ep1.mp4")]}
        ok, saved, logs = self._download("https://www.dramaboxdb.com/episode/ep-1", info, fetch)
        self.assertTrue(ok)
        self.assertEqual(saved, ["ep1.mp4"])
        self.assertEqual(calls["n"], 2)
        self.assertTrue(any("Retrying" in line for line in logs))

    def test_other_platform_uses_the_backup_url(self):
        seen = []

        def fetch(url, **_kwargs):
            seen.append(url)
            if url.endswith("bad.mp4"):
                return b'{"status":403,"message":"blocked"}'
            return _MP4

        info = {
            "id": "ep1",
            "media": [
                ("video", "https://cdn.netshort.com/bad.mp4"),
                ("video", "https://cdn.netshort.com/good.mp4"),
            ],
        }
        ok, saved, _logs = self._download("https://www.netshort.com/episode/ep-1", info, fetch)
        self.assertTrue(ok)
        self.assertEqual(saved, ["ep1.mp4"])
        self.assertEqual(seen, [
            "https://cdn.netshort.com/bad.mp4",
            "https://cdn.netshort.com/good.mp4",
        ])

    def test_repeated_error_pages_do_not_save_a_file(self):
        def fetch(url, **_kwargs):
            return b"<html>still blocked</html>"

        info = {"id": "ep1", "media": [("video", "https://cdn.example/ep.mp4")]}
        ok, saved, logs = self._download("https://www.reelshort.com/episodes/ep-1", info, fetch)
        self.assertFalse(ok)
        self.assertEqual(saved, [])
        self.assertTrue(any("failed after a retry" in line for line in logs))


if __name__ == "__main__":
    unittest.main()
