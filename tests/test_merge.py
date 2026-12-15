"""Joining downloaded episodes: ordering, real FFmpeg joins, and the menu action."""
import os
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QItemSelectionModel, QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

from app.core import merge
from app.core.jobs import StopRequested
from app.gui import MainWindow
from app.gui import window as window_module

FFMPEG = merge.find_ffmpeg()


def make_video(path, color="red", size="160x284", seconds=2, audio=True, rate=25):
    sound = ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100"] if audio else []
    subprocess.run(
        [FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i",
         f"color={color}:size={size}:rate={rate}", *sound, "-t", str(seconds),
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
         *(["-c:a", "aac"] if audio else []), path],
        check=True, stdin=subprocess.DEVNULL)
    return path


def color_at(path, second):
    """Average (r, g, b) of the frame at ``second``."""
    raw = subprocess.run(
        [FFMPEG, "-loglevel", "error", "-ss", str(second), "-i", path, "-frames:v", "1",
         "-vf", "scale=1:1,format=rgb24", "-f", "rawvideo", "-"],
        check=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE).stdout
    return max(range(3), key=lambda i: raw[i])


class Ordering(unittest.TestCase):
    def test_episode_number(self):
        for names, number in (
            (("Demo E7",), 7), (("", "EP03_ 认下混混 [e3].mp4"), 3), (("EP01: Demo",), 1),
            (("Room 12 E5",), 5), (("第10集",), 10), (("The 100 Days",), 0),
            (("Demo", "Demo [7612345].mp4"), 0),
        ):
            with self.subTest(names):
                self.assertEqual(merge.episode_number(*names), number)

    def test_order_gaps_and_free_name(self):
        self.assertEqual(
            merge.in_episode_order([(10, "j"), (2, "b"), (1, "a")]),
            [(1, "a"), (2, "b"), (10, "j")])
        mixed = [(3, "x"), (0, "y"), (1, "z")]
        self.assertEqual(merge.in_episode_order(mixed), mixed)
        missing = merge.missing_numbers([1, 2, 5, 8, 10])
        self.assertEqual(merge.number_ranges(missing), "3-4, 6-7, 9")
        with tempfile.TemporaryDirectory() as folder:
            first = merge.output_path(folder, "Demo", [1, 3])
            self.assertEqual(os.path.basename(first), "Demo E1-E3.mp4")
            open(first, "wb").close()
            self.assertEqual(
                os.path.basename(merge.output_path(folder, "Demo", [1, 3])), "Demo E1-E3 (2).mp4")


class RealJoins(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = temp.name
        self.dest = self.path("out.mp4")

    def path(self, name):
        return os.path.join(self.folder, name)

    def test_same_format_joins_in_order_without_converting(self):
        paths = [make_video(self.path("EP1 it's 红 .mp4"), "red"),
                 make_video(self.path("EP2.mp4"), "lime"),
                 make_video(self.path("EP3.mp4"), "blue")]
        seen = []
        with patch.object(merge, "_convert_args", side_effect=AssertionError("converted")):
            merge.merge_videos(paths, self.dest, progress=seen.append)
        self.assertEqual([color_at(self.dest, at) for at in (1, 3, 5)], [0, 1, 2])
        self.assertAlmostEqual(merge.probe(self.dest, FFMPEG).duration, 6, delta=0.4)
        self.assertEqual(seen[-1], 1.0)
        self.assertEqual(len(os.listdir(self.folder)), 4)  # Episodes kept, no leftovers.

    def test_mixed_formats_are_converted_to_the_common_size(self):
        paths = [make_video(self.path("1.mp4"), "red"),
                 make_video(self.path("2.mp4"), "lime", size="320x240", rate=30),
                 make_video(self.path("3.mp4"), "blue", audio=False)]
        merge.merge_videos(paths, self.dest)
        clip = merge.probe(self.dest, FFMPEG)
        self.assertEqual((clip.width, clip.height, clip.has_audio), (160, 284, True))
        self.assertAlmostEqual(clip.duration, 6, delta=0.5)
        self.assertEqual([color_at(self.dest, at) for at in (1, 3, 5)], [0, 1, 2])

    def test_damaged_episode_is_named_and_nothing_is_left(self):
        good = make_video(self.path("1.mp4"))
        with open(good, "rb") as handle:
            data = handle.read()
        with open(self.path("2.mp4"), "wb") as handle:
            handle.write(data[:len(data) // 2])
        with self.assertRaisesRegex(merge.MergeError, "2.mp4"):
            merge.merge_videos([good, self.path("2.mp4")], self.dest)
        self.assertEqual(sorted(os.listdir(self.folder)), ["1.mp4", "2.mp4"])

    def test_wrong_length_is_rejected(self):
        paths = [make_video(self.path(f"{n}.mp4"), seconds=4) for n in (1, 2)]
        real = merge._join_args
        with patch.object(merge, "_join_args", side_effect=lambda f, p, *rest: real(f, p[:1], *rest)):
            with self.assertRaisesRegex(merge.MergeError, "should be 8s"):
                merge.merge_videos(paths, self.dest)
        self.assertEqual(sorted(os.listdir(self.folder)), ["1.mp4", "2.mp4"])

    def test_full_disk_is_reported_first(self):
        paths = [make_video(self.path(f"{n}.mp4")) for n in (1, 2)]
        with patch.object(merge.shutil, "disk_usage") as usage:
            usage.return_value.free = 10
            with self.assertRaisesRegex(merge.MergeError, "disk space"):
                merge.merge_videos(paths, self.dest)

    def test_cancel_stops_ffmpeg_and_cleans_up(self):
        paths = [make_video(self.path("1.mp4"), seconds=20),
                 make_video(self.path("2.mp4"), size="320x240", seconds=20)]
        started = time.monotonic()
        real = merge._convert_args
        with patch.object(merge, "_convert_args",
                          side_effect=lambda ff, *a: [ff, "-re", *real(ff, *a)[1:]]):
            with self.assertRaises(StopRequested):
                merge.merge_videos(
                    paths, self.dest, should_stop=lambda: time.monotonic() - started > 1)
        self.assertLess(time.monotonic() - started, 6)
        self.assertEqual(sorted(os.listdir(self.folder)), ["1.mp4", "2.mp4"])


class MenuAction(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = temp.name
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        settings = QSettings(os.path.join(state.name, "t.ini"), QSettings.Format.IniFormat)
        for key, value in (("output_root", self.folder), ("link_grabber", False),
                           ("close_to_tray", False), ("ui_language", "en")):
            settings.setValue(key, value)
        guard = patch("app.core.runtime.state_dir", return_value=state.name)
        guard.start()
        self.addCleanup(guard.stop)
        self.window = MainWindow(settings=settings)
        self.addCleanup(self.close_window)

    def close_window(self):
        self.window._quitting = True
        self.window.close()
        self.window.deleteLater()
        QApplication.processEvents()

    def rows(self, *episodes):
        page = "https://www.dramaboxdb.com/movie/9"
        rows = [{"url": page, "id": "9", "title": "Demo", "series": "Demo",
                 "series_url": page, "package_kind": "series"}]
        for number, path in episodes:
            rows.append({
                "url": f"{page}/{number}", "id": f"c{number}", "title": f"Demo E{number}",
                "series": "Demo", "series_url": page, "filepath": path,
                "status": "done" if path else "queued",
            })
        self.window.set_urls(rows)
        self.window.tabs.setCurrentIndex(window_module.TAB_DOWNLOAD)

    def select(self, *titles):
        reels = [reel for reel in self.window._model_rows() if reel.title in titles]
        return patch.object(self.window, "_selected_reels", return_value=reels)

    def test_one_click_on_any_row_merges_the_drama(self):
        # Listed out of order, one gap, one not downloaded.
        paths = {n: make_video(os.path.join(self.folder, f"c{n}.mp4"), color)
                 for n, color in ((4, "blue"), (1, "red"), (2, "lime"))}
        for selected in ("Demo", "Demo E2"):
            with self.subTest(selected):
                self.rows(*paths.items(), (5, ""))
                buttons = QMessageBox.StandardButton
                with self.select(selected), patch.object(
                        window_module, "alert", side_effect=[buttons.Yes, buttons.No]) as asked:
                    self.window._merge_selected()
                    deadline = time.monotonic() + 30
                    while asked.call_count < 2 and time.monotonic() < deadline:
                        QApplication.processEvents()
                        time.sleep(0.01)
                question = asked.call_args_list[0].args[3]
                self.assertIn("Join 3 episodes", question)
                self.assertIn("Missing: episode 3.", question)
                self.assertIn("1 listed episode(s) are not downloaded", question)
                self.assertEqual(asked.call_args_list[1].args[2], "Merge finished")
                dest = os.path.join(self.folder, "Demo E1-E4.mp4")
                self.assertEqual([color_at(dest, at) for at in (1, 3, 5)], [0, 1, 2])
                self.assertIsNone(self.window._merge_job)
                os.remove(dest)

    def test_a_path_from_another_episode_is_not_merged_twice(self):
        own = [make_video(os.path.join(self.folder, f"Demo E{n} [c{n}].mp4")) for n in (1, 2)]
        stray = make_video(os.path.join(self.folder, "other.mp4"))
        # Row 2 wrongly points at episode 1; rows 3 and 4 share one unlabelled file.
        self.rows((1, own[0]), (2, own[0]), (3, stray), (4, stray))
        buttons = QMessageBox.StandardButton
        with self.select("Demo"), patch.object(
                window_module, "alert", return_value=buttons.Yes), patch.object(
                self.window, "_start_merge") as start:
            self.window._merge_selected()
        self.assertEqual(start.call_args.args[0], [*own, stray])

    def test_several_selected_episodes_merge_only_those(self):
        self.rows((1, "a.mp4"), (2, "b.mp4"), (3, "c.mp4"))
        with self.select("Demo E1", "Demo E3"):
            self.assertEqual([r.title for r in self.window._merge_rows()], ["Demo E1", "Demo E3"])

    def test_nothing_downloaded_explains_what_to_do(self):
        self.rows((1, ""), (2, ""))
        with self.select("Demo"), patch.object(window_module, "alert") as asked:
            self.window._merge_selected()
        self.assertIn("at least two episodes", asked.call_args.args[3])
        self.assertIsNone(self.window._merge_job)

    def test_context_menu_offers_merge_for_downloads_only(self):
        self.rows((1, ""), (2, ""))
        for table, expected in ((self.window.table, True), (self.window.grab_table, False)):
            if table is self.window.grab_table:
                self.window.add_grab_urls(["https://www.facebook.com/reel/1"])
            table.selectionModel().select(
                table.model().index(0, 0),
                QItemSelectionModel.SelectionFlag.ClearAndSelect
                | QItemSelectionModel.SelectionFlag.Rows)
            labels = [a.text() for a in self.window._context_menu_for(table).actions()]
            self.assertEqual("Merge episodes…" in labels, expected)


if __name__ == "__main__":
    unittest.main()
