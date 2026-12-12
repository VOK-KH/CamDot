"""The GUI stays smooth under heavy progress traffic (offscreen, no downloads)."""
import os
import tempfile
import threading
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings, QThread
from PySide6.QtWidgets import QApplication

from app.core.model import ReelModel
from app.gui import MainWindow
from app.gui.constants import TAB_DOWNLOAD
from app.gui.helpers import run_off_ui_thread

SERIES = "https://www.bilibili.tv/en/play/990001"


def _series_entries(count):
    rows = [{
        "url": SERIES, "title": "Show", "series": "Show", "series_url": SERIES,
        "package_kind": "series",
    }]
    rows += [
        {
            "url": f"{SERIES}/{5000 + i}", "id": str(5000 + i), "title": f"Show E{i + 1}",
            "series": "Show", "series_url": SERIES,
        }
        for i in range(count)
    ]
    return rows


class ModelIndexes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_row_and_variant_indexes_follow_inserts(self):
        model = ReelModel()
        model.set_entries([{"url": "https://a/1"}])
        model.add_entries([
            {"url": "https://a/2"},
            {"url": "https://a/2", "variant": "video"},
            {"url": "https://a/2", "variant": "music"},
        ])
        self.assertEqual(model._rows_for_url("https://a/2"), [1, 2, 3])
        self.assertTrue(model.has_variant_rows("https://a/2"))
        self.assertFalse(model.has_variant_rows("https://a/1"))
        self.assertEqual(
            sorted(reel.variant for reel in model._variant_rows("https://a/2")),
            ["music", "video"],
        )

    def test_series_package_lookup(self):
        model = ReelModel()
        model.set_entries(_series_entries(3))
        self.assertIs(model.series_package_for(SERIES), model.reel_at(0))
        self.assertIsNone(model.series_package_for("https://elsewhere"))

    def test_late_series_url_regroups_episodes(self):
        model = ReelModel()
        model.set_entries(_series_entries(0) + [{"url": f"{SERIES}/1", "title": "E1"}])
        self.assertEqual(model._series_episode_rows(SERIES), [])
        model.add_entries([{"url": f"{SERIES}/1", "series_url": SERIES}])
        self.assertEqual([r.url for r in model._series_episode_rows(SERIES)], [f"{SERIES}/1"])


class RunOffUiThread(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_returns_the_value_from_a_helper_thread(self):
        seen = {}

        def work(a, b=0):
            seen["main"] = QThread.currentThread() is self.app.thread()
            seen["name"] = threading.current_thread().name
            return a + b

        self.assertEqual(run_off_ui_thread(work, 2, b=3), 5)
        self.assertFalse(seen["main"])
        self.assertEqual(seen["name"], "camdot-ui-offload")

    def test_reraises_on_the_caller(self):
        def boom():
            raise ValueError("nope")

        with self.assertRaises(ValueError):
            run_off_ui_thread(boom)


class WindowSmoothness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.state_folder = tempfile.TemporaryDirectory()
        settings = QSettings(os.path.join(self.folder.name, "test.ini"), QSettings.Format.IniFormat)
        settings.setValue("output_root", self.folder.name)
        settings.setValue("link_grabber", False)
        settings.setValue("close_to_tray", False)
        settings.setValue("ui_language", "en")
        self._state_patch = patch("app.core.runtime.state_dir", return_value=self.state_folder.name)
        self._state_patch.start()
        self.window = MainWindow(settings=settings)

    def tearDown(self):
        self.window._quitting = True
        self.window.close()
        self.window.deleteLater()
        QApplication.processEvents()
        self._state_patch.stop()
        self.folder.cleanup()
        self.state_folder.cleanup()

    def test_progress_reaches_the_tree_view(self):
        # The tree proxy used to drop dataChanged, so bars only moved on hover.
        self.window.set_urls(_series_entries(5))
        tree = self.window.download_tree
        changed = []
        tree.dataChanged.connect(lambda top, bottom, roles=(): changed.append((top, bottom)))
        url = f"{SERIES}/5002"
        for percent in (10.0, 20.0, 30.0):
            self.window.model.apply_event(url, {"status": "downloading", "percent": percent})
        tree.flush_data_changed()
        self.assertTrue(changed)
        source_rows = {
            self.window._map_index_to_source(self.window.table, top).row()
            for top, _bottom in changed
        }
        self.assertIn(self.window.model._row_by_url[url], source_rows)
        self.assertLessEqual(len(changed), 3, "ticks should be coalesced per flush")

    def test_tree_parent_and_source_mapping_agree(self):
        self.window.set_urls(_series_entries(4))
        tree = self.window.download_tree
        root = tree.index(0, 0)
        self.assertEqual(tree.rowCount(root), 4)
        for row in range(4):
            child = tree.index(row, 0, root)
            self.assertEqual(tree.parent(child), root)
            self.assertEqual(tree.mapFromSource(tree.mapToSource(child)), child)

    def test_worker_log_lines_are_batched_in_order(self):
        self.window._queue_log("first")
        self.window._queue_log("second")
        self.assertNotIn("first", self.window.log.toPlainText())
        self.window._append_log("third")   # direct lines flush the batch first
        text = self.window.log.toPlainText()
        self.assertLess(text.index("first"), text.index("second"))
        self.assertLess(text.index("second"), text.index("third"))

    def test_output_tree_sync_waits_for_the_batch_during_a_job(self):
        self.window.set_urls([{"url": "https://www.facebook.com/reel/111"}])
        self.window._thread = object()      # pretend a download job is running
        try:
            with patch.object(self.window, "_sync_output_trees") as sync:
                self.window._on_progress(
                    "https://www.facebook.com/reel/111", {"status": "done", "filepath": "x.mp4"},
                )
                sync.assert_not_called()
                self.window._flush_output_tree_queue()
                sync.assert_called_once_with(["https://www.facebook.com/reel/111"])
        finally:
            self.window._thread = None

    def test_disk_poll_probes_an_unreadable_finished_file_once(self):
        path = os.path.join(self.folder.name, "clip [111].mp4")
        with open(path, "wb") as handle:
            handle.write(b"\0" * 64)        # no duration/quality can be read
        self.window.tabs.setCurrentIndex(TAB_DOWNLOAD)
        self.window.set_urls([{
            "url": "https://www.facebook.com/reel/111", "id": "111",
            "status": "done", "filepath": path, "total": 64,
        }])
        from app.core import store
        with patch.object(store, "reconcile_entries", wraps=store.reconcile_entries) as rec:
            self.window._refresh_download_progress_from_disk()
            self.window._refresh_download_progress_from_disk()
        self.assertEqual(rec.call_count, 1)


if __name__ == "__main__":
    unittest.main()
