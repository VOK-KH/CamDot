"""Fallback downloader against a real local server: cut-offs, retries, and cancel."""
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from app.core import web_media
from app.core.jobs import StopRequested

# ftyp, then an 80 KB mdat, then the moov index, as many CDNs order it.
MP4 = (
    b"\x00\x00\x00\x10ftypmp42\x00\x00\x00\x00"
    + (80008).to_bytes(4, "big") + b"mdat" + b"\x01" * 80000
    + b"\x00\x00\x00\x08moov"
)
PAGE = "https://hongguoduanju.com/player/1/2"


class Handler(BaseHTTPRequestHandler):
    hits = []

    def log_message(self, *_args):
        pass

    def do_GET(self):
        name = self.path.strip("/").split(".")[0]
        self.hits.append(name)
        if name in ("missing", "busy"):
            self.send_response(404 if name == "missing" else 503)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        # Every client fails in the first round, so only a second round succeeds.
        cut = name in ("cut", "nolength") or name == "flaky" and len(self.hits) <= 3
        self.send_response(200)
        if name != "nolength":
            self.send_header("Content-Length", str(len(MP4)))
        self.end_headers()
        try:
            if name == "slow":
                for start in range(0, len(MP4), 1000):
                    self.wfile.write(MP4[start:start + 1000])
                    self.wfile.flush()
                    time.sleep(0.05)
            else:
                self.wfile.write(MP4[:30000] if cut else MP4)
        except OSError:
            pass


class MediaTransfer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.server.daemon_threads = True
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}/"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        Handler.hits.clear()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.logs = []
        for patcher in (
            patch.object(web_media, "_RETRY_DELAYS", (0.01, 0.01)),
            patch.dict(os.environ, {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def download(self, name, **options):
        info = {"id": "x", "media": [("video", f"{self.base}{name}.mp4")]}
        with patch.object(web_media, "extract_web_media", return_value=info):
            return web_media.download_with_fallback(
                PAGE, self.folder, item_id="x", log=self.logs.append, **options)

    def saved(self):
        return {
            name: os.path.getsize(os.path.join(self.folder, name))
            for name in os.listdir(self.folder)
        }

    def test_whole_file_is_published_without_leftovers(self):
        self.assertTrue(self.download("ok"))
        self.assertEqual(self.saved(), {"x.mp4": len(MP4)})
        self.assertEqual(Handler.hits, ["ok"])

    def test_cut_off_downloads_are_never_saved(self):
        for name in ("cut", "nolength"):
            with self.subTest(name):
                self.assertFalse(self.download(name))
                self.assertEqual(self.saved(), {})

    def test_network_failure_is_retried_until_it_works(self):
        self.assertTrue(self.download("flaky"))
        self.assertEqual(self.saved(), {"x.mp4": len(MP4)})
        self.assertIn("retrying", self.logs[0])

    def test_busy_server_is_retried_but_a_missing_file_is_not(self):
        self.assertFalse(self.download("busy"))
        self.assertEqual(len(Handler.hits), 9)
        Handler.hits.clear()
        self.assertFalse(self.download("missing"))
        self.assertEqual(len(Handler.hits), 3)

    def test_cancel_stops_mid_file_and_leaves_nothing(self):
        started = time.monotonic()
        with self.assertRaises(StopRequested):
            self.download("slow", should_stop=lambda: time.monotonic() - started > 0.5)
        self.assertLess(time.monotonic() - started, 2.5)
        self.assertEqual(self.saved(), {})

    def test_cancel_interrupts_the_wait_between_retries(self):
        started = time.monotonic()
        with patch.object(web_media, "_RETRY_DELAYS", (30,)):
            with self.assertRaises(StopRequested):
                self.download("busy", should_stop=lambda: time.monotonic() - started > 0.5)
        self.assertLess(time.monotonic() - started, 5)

    def test_damaged_leftover_is_replaced_and_a_whole_one_is_kept(self):
        path = os.path.join(self.folder, "Title [x].mp4")
        for content, hits in ((MP4[:500], ["ok"]), (MP4, [])):
            with self.subTest(hits=hits):
                Handler.hits.clear()
                with open(path, "wb") as handle:
                    handle.write(content)
                self.assertTrue(self.download("ok", caption="Title"))
                self.assertEqual(Handler.hits, hits)
                self.assertEqual(self.saved(), {"Title [x].mp4": len(MP4)})

    def test_part_file_is_not_mistaken_for_a_finished_one(self):
        with open(os.path.join(self.folder, "Old name [x].mp4.part"), "wb") as handle:
            handle.write(MP4)
        self.assertTrue(self.download("ok"))
        self.assertIn("x.mp4", self.saved())

    def test_disk_error_is_reported_and_not_retried(self):
        with patch.object(web_media, "open", side_effect=OSError("disk full"), create=True):
            self.assertFalse(self.download("ok"))
        self.assertEqual(Handler.hits, ["ok"])
        self.assertIn("disk full", self.logs[0])

    def test_cancel_stops_a_silent_ffmpeg(self):
        started = time.monotonic()
        real = web_media.subprocess.Popen

        def silent(_cmd, **options):
            return real([sys.executable, "-c", "import time; time.sleep(30)"], **options)

        with patch.object(web_media.subprocess, "Popen", side_effect=silent):
            with self.assertRaises(StopRequested):
                web_media._download_hls_with_ffmpeg(
                    "https://example.com/a.m3u8", os.path.join(self.folder, "x.mp4.part"),
                    should_stop=lambda: time.monotonic() - started > 0.3, gpu_accel="off")
        self.assertLess(time.monotonic() - started, 10)


if __name__ == "__main__":
    unittest.main()
