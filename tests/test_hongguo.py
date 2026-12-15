"""Hongguo episode lists (side-by-side sources, time budget) and locked episodes."""
import json
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.core import hongguo_api, web_media

SERIES = "77"


def detail(count, total=10, series_id=SERIES):
    return {
        "series_id": series_id, "series_name": "Demo", "episode_cnt": total,
        "accessible_episode_cnt": count, "vid_list": [f"v{n}" for n in range(1, count + 1)],
    }


def page(data, seo=None):
    router = {"loaderData": {"page": {"seriesDetail": data, "publicVideoSeo": seo or {}}}}
    return f"<script>window._ROUTER_DATA = {json.dumps(router)}</script>"


class HongguoCase(unittest.TestCase):
    def setUp(self):
        web_media._HONGGUO_SERIES_CACHE.clear()
        self.addCleanup(web_media._HONGGUO_SERIES_CACHE.clear)

    def stub(self, name, **options):
        patcher = patch.object(web_media, name, **options)
        self.addCleanup(patcher.stop)
        return patcher.start()


class EpisodeList(HongguoCase):
    def sources(self, player=(), details=(), app=()):
        pages = list(details) or [{}]
        lock = threading.Lock()

        def next_detail(*_args, **_options):
            with lock:
                return pages.pop(0) if len(pages) > 1 else pages[0]

        self.player = self.stub("_hongguo_try_multi_video_detail", return_value=list(player))
        self.detail = self.stub("_hongguo_detail_page", side_effect=next_detail)
        self.app = self.stub("_hongguo_app_episodes", return_value=list(app))

    def catalog(self, data):
        return web_media._hongguo_episode_catalog(SERIES, page(data))

    def test_longest_preview_wins(self):
        self.sources(details=[detail(3), detail(8), detail(5)])
        series, episodes = self.catalog(detail(4))
        self.assertEqual([row["vid"] for row in episodes], [f"v{n}" for n in range(1, 9)])
        self.assertEqual([row["index"] for row in episodes], list(range(1, 9)))
        self.assertEqual(len(series["vid_list"]), 8)

    def test_page_for_another_series_is_ignored(self):
        self.sources(details=[detail(9, series_id="other")])
        self.assertEqual(len(self.catalog(detail(4))[1]), 4)

    def test_full_app_list_replaces_a_short_preview(self):
        app = [{"vid": f"a{n}", "index": n, "title": ""} for n in range(1, 11)]
        self.sources(details=[detail(5)], app=app)
        self.assertEqual(self.catalog(detail(5))[1], app)

    def test_complete_page_skips_the_extra_requests(self):
        self.sources()
        self.assertEqual(len(self.catalog(detail(10))[1]), 10)
        self.detail.assert_not_called()
        self.app.assert_not_called()

    def test_a_slow_or_broken_source_does_not_hold_up_the_list(self):
        self.sources(details=[detail(6)])
        release = threading.Event()
        self.addCleanup(release.set)
        self.app.side_effect = lambda *_a, **_k: release.wait(20)
        self.player.side_effect = RuntimeError("down")
        self.stub("_HONGGUO_LIST_BUDGET", new=0.5)
        started = time.monotonic()
        self.assertEqual(len(self.catalog(detail(4))[1]), 6)
        self.assertLess(time.monotonic() - started, 3)

    def test_extracting_again_never_shrinks_the_list(self):
        self.sources(details=[detail(8)])
        self.catalog(detail(4))
        self.detail.side_effect = lambda *_a, **_k: detail(3)
        self.assertEqual(len(self.catalog(detail(5))[1]), 8)

    def test_short_list_message_names_the_website_limit(self):
        lines = []
        web_media.hongguo_log_episode_gap(detail(5, total=133), 5, log=lines.append)
        self.assertIn("listed 5 of 133 episodes", lines[0])

    def test_episode_number_survives_a_shorter_later_preview(self):
        self.sources(details=[detail(8)])
        self.catalog(detail(4))
        self.stub("_fetch_hongguo_fallback_stream", return_value=("https://cdn/x.mp4", ""))
        info = web_media._hongguo_media_info(
            f"https://hongguoduanju.com/player/{SERIES}/v7", page(detail(3)))
        self.assertEqual(info["episode_number"], 7)


class AppApi(unittest.TestCase):
    def test_a_refusal_is_not_repeated(self):
        refused = SimpleNamespace(status_code=200, content=b"")
        with patch.object(hongguo_api, "_curl_post", return_value=refused) as curl, \
                patch.object(hongguo_api, "_requests_post") as plain:
            self.assertEqual(hongguo_api.fetch_episode_list(SERIES, timeout=5), [])
        self.assertEqual(curl.call_count, len(hongguo_api._API_HOSTS))
        plain.assert_not_called()

    def test_time_budget_covers_all_hosts(self):
        def hang(_url, timeout, **_options):
            time.sleep(timeout)
            raise TimeoutError

        with patch.object(hongguo_api, "_curl_post", side_effect=hang) as curl:
            started = time.monotonic()
            self.assertIsNone(hongguo_api._post_signed("/x", {}, timeout=0.3))
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(curl.call_count, 1)


class LockedEpisode(HongguoCase):
    URL = f"https://hongguoduanju.com/player/{SERIES}/v2"

    def info(self, html, hint="locked"):
        self.stub("_fetch_hongguo_fallback_stream", return_value=("", hint))
        with patch("app.core.hongguo_api.fetch_app_play_url", return_value=("", "", False)) as app, \
                patch("curl_cffi.requests.head", side_effect=OSError) as head:
            result = web_media._hongguo_media_info(self.URL, html)
        return result, app, head

    def test_locked_stops_and_never_saves_the_page_preview(self):
        # Even on the episode's own page, contentUrl is only a 10-second clip.
        html = page(detail(3), {"itemId": "v2"}) + '"contentUrl":"https://cdn/2.mp4"'
        result, app, head = self.info(html)
        self.assertEqual((result["hongguo_error"], result["media"]), ("locked", []))
        app.assert_not_called()
        head.assert_not_called()

    def test_preview_is_not_saved_after_other_errors_either(self):
        html = page(detail(3), {"itemId": "v2"}) + '"contentUrl":"https://cdn/2.mp4"'
        self.assertIsNone(self.info(html, "unavailable")[0])

    def test_other_errors_still_try_the_app(self):
        self.assertEqual(self.info(page(detail(3)), "unavailable")[1].call_count, 1)


if __name__ == "__main__":
    unittest.main()
