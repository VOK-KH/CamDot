import json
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


if __name__ == "__main__":
    unittest.main()
