import os
import tempfile
import unittest
from unittest.mock import patch

from app.core import web_media


def _page(*links, og_title="", extra=""):
    anchors = "".join(f'<a href="{href}">{label}</a>' for href, label in links)
    meta = f'<meta property="og:title" content="{og_title}" />' if og_title else ""
    return f"<html><head>{meta}</head><body>{anchors}{extra}</body></html>"


class EpisodeListTidy(unittest.TestCase):
    def test_locale_is_read_from_first_segment(self):
        self.assertEqual(web_media._url_locale("https://netshort.com/zh/episode/x-1"), "zh")
        self.assertEqual(web_media._url_locale("https://netshort.com/episode/x-1"), "")
        self.assertEqual(web_media._url_locale("https://vigloo.com/en/video/1"), "")
        # Two-letter route names are not languages.
        self.assertEqual(web_media._url_locale("https://site.com/ep/123/456"), "")

    def test_episode_numbers_from_common_url_shapes(self):
        num = web_media._episode_number_from_url
        self.assertEqual(num("https://www.flextv.cc/episodes/episode-12-title-LNnX4X8n8k"), 12)
        self.assertEqual(num("https://www.stardusttv.net/episodes/03-carried-off-30521"), 3)
        self.assertEqual(num("https://wetv.vip/en/play/abc/k4103vnfigt-EP07%3A_The_Melody"), 7)
        self.assertEqual(num("https://www.vigloo.com/en/video/1?episode=5"), 5)
        self.assertIsNone(num("https://www.kolabkhmer.com/dermbey-sne/"))

    def test_tidy_orders_by_number_and_drops_series_page(self):
        entries = [
            {"url": "https://wetv.vip/en/play/abc"},
            {"url": "https://wetv.vip/en/play/abc/x2-EP02"},
            {"url": "https://wetv.vip/en/play/abc/x1-EP01"},
        ]
        tidy = web_media._tidy_episode_entries(entries)
        self.assertEqual([e["url"] for e in tidy], [
            "https://wetv.vip/en/play/abc/x1-EP01",
            "https://wetv.vip/en/play/abc/x2-EP02",
        ])

    def test_series_page_link_matches_shared_id(self):
        ep = "https://www.reelshort.com/episodes/episode-1-the-tear-6ae05732c3f25f52170eb58b-5j3jznsj8e"
        html = _page(
            ("/movie/other-show-1111111111aaaaaaaaaa2222", "other"),
            ("/movie/the-tear-6ae05732c3f25f52170eb58b", "series"),
        )
        self.assertEqual(
            web_media._series_page_link(html, ep, "reelshort.com"),
            "https://www.reelshort.com/movie/the-tear-6ae05732c3f25f52170eb58b",
        )
        self.assertEqual(web_media._series_page_link(html, "https://www.reelshort.com/movie/x", "reelshort.com"), "")


class GenericFeed(unittest.TestCase):
    def test_episode_page_hops_to_series_page_and_keeps_language(self):
        ep1 = "https://www.stardusttv.net/episodes/01-giant-tribe-30521"
        series = "https://www.stardusttv.net/full-episodes/giant-tribe-30521"
        pages = {
            ep1: _page(("/full-episodes/giant-tribe-30521", "All episodes")),
            series: _page(
                ("http://www.stardusttv.net/episodes/02-giant-tribe-30521", "02"),
                ("/episodes/01-giant-tribe-30521", "01"),
                ("/episodes/03-giant-tribe-30521#comments", "03"),
                ("/zh/episodes/01-giant-tribe-zh-99999", "zh copy"),
                og_title="Giant Tribe",
            ),
        }

        def fake_fetch(url, **_kw):
            return pages[url], url

        with patch.object(web_media, "fetch_text", side_effect=fake_fetch):
            entries = web_media.extract_web_feed(ep1)
        self.assertEqual([e["url"] for e in entries], [
            "https://www.stardusttv.net/episodes/01-giant-tribe-30521",
            "https://www.stardusttv.net/episodes/02-giant-tribe-30521",
            "https://www.stardusttv.net/episodes/03-giant-tribe-30521",
        ])
        self.assertEqual(entries[0]["series"], "Giant Tribe")

    def test_pasted_episode_is_kept_when_page_does_not_link_it(self):
        ep1 = "https://www.flextv.cc/episodes/episode-1-crush-LNnX4X8n8k"
        html = _page(("/episodes/episode-2-crush-LNnX4X8n8k", "2"))
        with patch.object(web_media, "fetch_text", return_value=(html, ep1)):
            entries = web_media.extract_web_feed(ep1)
        self.assertEqual([e["url"] for e in entries], [
            ep1, "https://www.flextv.cc/episodes/episode-2-crush-LNnX4X8n8k",
        ])


class EpisodeStreamsAndSeries(unittest.TestCase):
    STREAMS = [
        "https://tcdn-v.stardust-tv.com/prod/30521/1/aaa.m3u8",
        "https://tcdn-v.stardust-tv.com/prod/30521/1/bbb.m3u8",
        "https://tcdn-v.stardust-tv.com/prod/30521/2/ccc.m3u8",
        "https://tcdn-v.stardust-tv.com/prod/30521/7/ddd.m3u8",
    ]

    def test_page_with_several_episodes_keeps_only_its_own(self):
        pick = web_media._streams_for_episode
        self.assertEqual(
            pick(self.STREAMS, "https://www.stardusttv.net/episodes/02-giant-30521"),
            ["https://tcdn-v.stardust-tv.com/prod/30521/2/ccc.m3u8"],
        )
        # Episode 11 has no stream on the page (paid): nothing, not episode 1.
        self.assertEqual(pick(self.STREAMS, "https://www.stardusttv.net/episodes/11-giant-30521"), [])

    def test_single_stream_pages_are_untouched(self):
        streams = ["https://cdn.example.com/v/12/master.m3u8"]
        self.assertEqual(
            web_media._streams_for_episode(streams, "https://x.com/episodes/episode-3-a"), streams,
        )

    def test_recommended_shows_are_dropped(self):
        entries = [
            {"url": "https://www.reelshort.com/episodes/episode-1-tear-6ae05732c3f25f52170eb58b-aa111"},
            {"url": "https://www.reelshort.com/episodes/episode-2-tear-6ae05732c3f25f52170eb58b-bb222"},
            {"url": "https://www.reelshort.com/episodes/episode-1-other-6ad938394ef19c4fba0923b5-cc333"},
        ]
        tokens = web_media._id_tokens("https://www.reelshort.com/movie/tear-6ae05732c3f25f52170eb58b")
        kept = web_media._same_series_entries(entries, tokens)
        self.assertEqual(len(kept), 2)
        self.assertTrue(all("6ae05732" in e["url"] for e in kept))

    def test_page_link_is_never_a_video(self):
        url = "https://www.flextv.cc/episodes/episode-21-crush-LNnX4X8n8k"
        html = f'<html><body><video src="{url}"></video></body></html>'
        with patch.object(web_media, "fetch_text", return_value=(html, url)):
            info = web_media.extract_web_media(url)
        self.assertFalse([u for k, u in (info or {}).get("media", []) if k == "video"])


class DramaDownloadNeedsVideo(unittest.TestCase):
    def test_og_video_pointing_at_page_is_ignored(self):
        url = "https://netshort.com/episode/the-ticket-2124640022571061250"
        html = (
            f'<html><head><meta property="og:video" content="{url}" />'
            '<meta property="og:image" content="https://cdn.netshort.com/p.webp" /></head></html>'
        )
        with patch.object(web_media, "fetch_text", return_value=(html, url)):
            info = web_media.extract_web_media(url)
        kinds = [k for k, _u in (info or {}).get("media", [])]
        self.assertNotIn("video", kinds)

    def test_poster_only_drama_page_is_a_failure(self):
        url = "https://www.vigloo.com/en/video/15004438"
        info = {"id": "15004438", "media": [("image", "https://api.vigloo.com/poster.png")]}
        logs = []
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(web_media, "extract_web_media", return_value=info):
            ok = web_media.download_with_fallback(url, folder, item_id="15004438", log=logs.append)
            self.assertFalse(ok)
            self.assertEqual(os.listdir(folder), [])
        self.assertTrue(any("only a poster" in line for line in logs))

    def test_poster_only_is_still_fine_for_social_posts(self):
        self.assertNotIn("pinterest", web_media.MOVIE_DRAMA_PLATFORMS)


if __name__ == "__main__":
    unittest.main()
