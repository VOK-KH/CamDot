"""DramaBox catalog client, free-only episode handling, and the browse dialog."""
import io
import json
import os
import tempfile
import time
import unittest
import urllib.error
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.core import dramabox_catalog as catalog
from app.core import web_media
from app.core.collect import collect_entries
from app.core.urls import FEED, classify_source, dramabox_play_ids, is_bilibili_season_url
from app.core.web_media import download_with_fallback, extract_web_feed, extract_web_media
from app.gui.dialogs.dramabox import DramaBoxDialog

EP = "https://www.dramaboxdb.com/ep/42_my-drama/{}_Episode-{}"
TEASER = "https://cdn.dramaboxdb.com/x.720p.15s.mp4"


def page(unlocks=(True, True, False), chapter_id="", free_source=""):
    chapters = []
    for number, unlock in enumerate(unlocks, start=1):
        chapter = {"id": str(700 + number), "unlock": unlock, "duration": 60000}
        if unlock:
            chapter["mp4"] = f"https://cdn.dramaboxdb.com/{number}.mp4"
        chapters.append(chapter)
    props = {
        "bookInfo": {"bookId": "42", "bookName": "My Drama", "bookNameLower": "my-drama"},
        "chapterList": chapters, "chapterId": chapter_id, "freeSource": free_source,
    }
    data = json.dumps({"props": {"pageProps": props}})
    return f'<script id="__NEXT_DATA__" type="application/json">{data}</script>'


class Response(io.BytesIO):
    def geturl(self):
        return ""


def opener_for(body):
    return lambda request, timeout=None: Response(body.encode("utf-8"))


def list_page(props):
    data = json.dumps({"props": {"pageProps": props}})
    return f'<script id="__NEXT_DATA__" type="application/json">{data}</script>'


class Catalog(unittest.TestCase):
    def record(self, props):
        self.urls = []

        def opener(request, timeout=None):
            self.urls.append(request.full_url)
            return Response(list_page(props).encode("utf-8"))

        return opener

    def test_search_reads_the_official_result_page(self):
        opener = self.record({
            "pageNo": 2, "totalPage": 4, "totalNum": 61,
            "bookList": [
                {"bookId": "42", "bookName": " My  Drama ", "introduction": "Hi",
                 "bookTypeTwo": {"9": "Revenge"}, "totalChapterNum": 76},
                {"bookId": "42", "bookName": "Duplicate"},
                {"bookId": "../evil", "bookName": "Bad id"},
                {"bookId": "43", "bookName": ""},
                "junk",
            ],
        })
        result = catalog.search("love & war", "th", 2, opener=opener)
        self.assertEqual(
            self.urls, ["https://www.dramabox.com/th/search?searchValue=love+%26+war&page=2"])
        self.assertEqual(result, {
            "page": 2, "pages": 4, "total": 61,
            "titles": [{
                "id": "42", "name": "My Drama", "url": "https://www.dramaboxdb.com/movie/42",
                "summary": "Hi", "tags": ["Revenge"], "episodes": 76,
            }],
        })

    def test_browse_reads_both_list_layouts(self):
        row = {"bookId": "42", "bookName": "My Drama", "tags": ["Love"], "chapterCount": 50}
        for mode, props, path in (
            ("trending", {"moreData": {"items": [row]}, "pageNo": 1, "pages": 4}, "/more/trending/1"),
            ("latest", {"bookList": [row], "pageNo": 1, "pages": 167}, "/browse/0/1"),
        ):
            with self.subTest(mode):
                result = catalog.browse(mode, "en", opener=self.record(props))
                self.assertEqual(self.urls, ["https://www.dramabox.com" + path])
                self.assertEqual(result["titles"][0]["episodes"], 50)
                self.assertEqual(result["titles"][0]["tags"], ["Love"])
                self.assertEqual(result["pages"], props["pages"])

    def test_failures_become_readable_errors(self):
        def limited(request, timeout=None):
            raise urllib.error.HTTPError(request.full_url, 429, "", {}, None)

        def offline(request, timeout=None):
            raise urllib.error.URLError("down")

        for opener, text in (
            (limited, "Wait a minute"), (offline, "Could not reach"),
            (opener_for("<html>"), "changed its site"),
            (opener_for(list_page({"bookList": None})), "changed its site"),
        ):
            with self.assertRaisesRegex(catalog.CatalogError, text):
                catalog.browse("trending", opener=opener)

    def test_repeat_views_use_the_cache(self):
        catalog.clear_cache()
        self.addCleanup(catalog.clear_cache)
        html = list_page({"bookList": [], "pageNo": 1, "pages": 1})
        with patch("urllib.request.urlopen", side_effect=opener_for(html)) as sent:
            catalog.browse("latest")
            catalog.browse("latest")
        self.assertEqual(sent.call_count, 1)


class FreeEpisodesOnly(unittest.TestCase):
    def test_feed_lists_only_free_episodes(self):
        logs = []
        rows = extract_web_feed(
            "https://www.dramaboxdb.com/movie/42", opener=opener_for(page()), log=logs.append)
        self.assertEqual([row["url"] for row in rows], [EP.format(701, 1), EP.format(702, 2)])
        self.assertIn("skips them", logs[0])

    def test_locked_episode_never_returns_the_teaser(self):
        html = page(chapter_id="703", free_source=TEASER)
        info = extract_web_media(EP.format(703, 3), opener=opener_for(html))
        self.assertEqual(info["media"], [])
        self.assertEqual(info["dramabox_error"], "locked")

    def test_episode_missing_from_the_list_never_returns_the_teaser(self):
        html = page(chapter_id="999", free_source=TEASER)
        info = extract_web_media(EP.format(999, 9), opener=opener_for(html))
        self.assertEqual((info or {}).get("media"), [])
        self.assertNotIn(TEASER, str(info))

    def test_free_episode_still_resolves(self):
        info = extract_web_media(EP.format(702, 2), opener=opener_for(page(chapter_id="702")))
        self.assertEqual(info["media"], [("video", "https://cdn.dramaboxdb.com/2.mp4")])

    def test_download_of_a_locked_episode_fails_with_a_reason(self):
        logs = []
        with tempfile.TemporaryDirectory() as folder:
            done = download_with_fallback(
                EP.format(703, 3), folder, log=logs.append,
                opener=opener_for(page(chapter_id="703", free_source=TEASER)))
            self.assertEqual(os.listdir(folder), [])
        self.assertFalse(done)
        self.assertIn("paid", logs[0])

    def test_collect_explains_a_fully_locked_drama(self):
        with patch("urllib.request.urlopen", side_effect=opener_for(page((False, False)))):
            with self.assertRaisesRegex(ValueError, "No episodes or media found"):
                collect_entries("test", "https://www.dramaboxdb.com/movie/42", log=lambda _m: None)


class BrowseDialog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, ready):
        end = time.monotonic() + 5
        while not ready() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(ready())

    def result(self, *numbers, page=1, pages=1, total=0):
        return {"page": page, "pages": pages, "total": total, "titles": [
            {"id": str(n), "name": f"Drama {n}", "summary": "Plot",
             "url": catalog.series_url(n), "tags": ["Love"], "episodes": 50}
            for n in numbers
        ]}

    def test_search_then_more_then_collect_links(self):
        dialog = DramaBoxDialog("th")
        self.assertEqual(dialog.language(), "th")
        dialog.search_edit.setText("love")
        pages = [
            self.result(1, 2, pages=2, total=3),
            self.result(2, 3, page=2, pages=2, total=3),
        ]
        with patch.object(catalog, "search", side_effect=pages) as sent:
            dialog._search()
            self.wait(lambda: dialog.list.topLevelItemCount() == 2)
            self.assertEqual(dialog.status.text(), "2 / 3 dramas")
            self.assertTrue(dialog.more_btn.isEnabled())
            dialog.list.topLevelItem(0).setSelected(True)
            dialog.more_btn.click()
            self.wait(lambda: dialog.list.topLevelItemCount() == 3)
        self.assertEqual([call.args for call in sent.call_args_list],
                         [("love", "th", 1), ("love", "th", 2)])
        self.assertFalse(dialog.more_btn.isEnabled())
        self.assertEqual(dialog.summary.toPlainText(), "Plot")
        self.assertTrue(dialog.add_btn.isEnabled())
        self.assertEqual(dialog.selected_urls(), [catalog.series_url(1)])

    def test_changing_language_reloads_the_current_list(self):
        dialog = DramaBoxDialog()
        with patch.object(catalog, "browse", return_value=self.result(1)) as sent:
            dialog._browse("must-sees")
            self.wait(lambda: dialog.list.topLevelItemCount() == 1)
            dialog.lang_combo.setCurrentIndex(dialog.lang_combo.findData("ko"))
            self.wait(lambda: sent.call_count == 2 and dialog.list.topLevelItemCount() == 1)
        self.assertEqual(sent.call_args.args, ("must-sees", "ko", 1))

    def test_failed_more_keeps_the_list_and_can_be_retried(self):
        dialog = DramaBoxDialog()
        with patch.object(catalog, "browse", side_effect=[
            self.result(1, pages=2), catalog.CatalogError("Down"),
        ]):
            dialog._browse("trending")
            self.wait(lambda: dialog.more_btn.isEnabled())
            dialog.more_btn.click()
            self.wait(lambda: dialog.status.text() == "Down")
        self.assertEqual(dialog.list.topLevelItemCount(), 1)
        self.assertTrue(dialog.more_btn.isEnabled())

    def test_stale_results_are_ignored(self):
        dialog = DramaBoxDialog()
        dialog._on_loaded(dialog._request - 1, self.result(1), "")
        self.assertEqual(dialog.list.topLevelItemCount(), 0)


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

