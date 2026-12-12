import json
import os
import tempfile
import unittest
from unittest.mock import patch

from app.core import download, web_media
from app.core.collect import entry_from_url
from app.core.download import group_series_entries
from app.core.model import COL_TITLE, Reel, ReelModel

SERIES = "https://hongguoduanju.com/detail?series_id=77"


def _vid(n):
    return f"v1_{n:024d}"


class RememberedEpisodes(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "order.json")
        for patcher in (
            patch.object(web_media, "_hongguo_order_path", return_value=self.path),
            patch.object(web_media, "_urllib_is_mocked", return_value=False),
            patch.dict(web_media._HONGGUO_EPISODE_ORDER, {}, clear=True),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _listed(self, *numbers):
        return [{"vid": _vid(n), "index": n, "title": ""} for n in numbers]

    def test_shorter_visit_keeps_earlier_episodes(self):
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump({"77": {_vid(n): n for n in range(1, 11)}}, fh)
        rows = web_media._hongguo_recall_episodes("77", self._listed(1, 2, 3), total=133)
        self.assertEqual([row["index"] for row in rows], list(range(1, 11)))

    def test_listed_episode_wins_and_impossible_numbers_are_dropped(self):
        web_media._HONGGUO_EPISODE_ORDER["77"] = {"v1_old": 2, "v1_far": 9}
        rows = web_media._hongguo_recall_episodes("77", self._listed(1, 2), total=5)
        self.assertEqual([row["vid"] for row in rows], [_vid(1), _vid(2)])

    def test_missing_player_page_still_asks_for_the_stream(self):
        info = {"id": _vid(8), "media": [("video", "https://cdn/x.mp4")]}
        with patch.object(web_media, "fetch_text", side_effect=OSError("404")), \
                patch.object(web_media, "_hongguo_media_info", return_value=info):
            got = web_media.extract_web_media(f"https://hongguoduanju.com/player/77/{_vid(8)}")
        self.assertEqual(got, info)


class LockedRetry(unittest.TestCase):
    def _run(self, answers):
        calls, logs = [], []

        def fake_fallback(url, *_args, on_locked=None, **_kw):
            calls.append(url)
            ok = answers[url].pop(0)
            if ok == "locked":
                on_locked()
            return ok is True

        with tempfile.TemporaryDirectory() as root, \
                patch.object(download, "LOCKED_RETRY_DELAY", 0), \
                patch.object(download, "channel_state_dir", return_value=root), \
                patch("app.core.cookies.cookie_header_hongguo", return_value=""), \
                patch.object(download, "download_with_fallback", side_effect=fake_fallback):
            failures = download.download_urls("t", list(answers), log=logs.append, output_root=root)
        return failures, calls, logs

    def test_locked_is_retried_once_and_can_recover(self):
        one, two = (f"https://hongguoduanju.com/player/77/{_vid(n)}" for n in (1, 2))
        failures, calls, logs = self._run({one: [True], two: ["locked", True]})
        self.assertEqual(failures, 0)
        self.assertEqual((calls.count(one), calls.count(two)), (1, 2))
        self.assertIn("Finished: 2 ok, 0 failed.", logs)

    def test_still_locked_counts_once_and_other_failures_are_not_retried(self):
        one, two = (f"https://hongguoduanju.com/player/77/{_vid(n)}" for n in (1, 2))
        failures, calls, _logs = self._run({one: [False], two: ["locked", "locked"]})
        self.assertEqual(failures, 2)
        self.assertEqual((calls.count(one), calls.count(two)), (1, 2))


class SeriesLabel(unittest.TestCase):
    def _entries(self, count, total):
        return group_series_entries([
            entry_from_url(
                f"https://hongguoduanju.com/player/77/{_vid(n)}",
                title=f"Show E{n}", series="Show", series_url=SERIES, series_total=total,
            )
            for n in range(1, count + 1)
        ])

    def test_label_shows_available_of_total(self):
        model = ReelModel()
        model.add_entries(self._entries(3, 133))
        self.assertEqual(model.index(0, COL_TITLE).data(), "Show (3 of 133 EP on web)")
        self.assertEqual(Reel(**model.reel_at(0).as_entry()).series_total, 133)

    def test_complete_series_keeps_plain_label(self):
        model = ReelModel()
        model.add_entries(self._entries(3, 3))
        self.assertEqual(model.index(0, COL_TITLE).data(), "Show (3 EP)")

    def test_rows_saved_before_totals_learn_it_on_the_next_check(self):
        model = ReelModel()
        model.add_entries(self._entries(3, 0))
        model.add_entries(self._entries(3, 133))
        self.assertEqual(model.index(0, COL_TITLE).data(), "Show (3 of 133 EP on web)")


if __name__ == "__main__":
    unittest.main()
