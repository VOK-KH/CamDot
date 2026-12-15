"""The Python half of the Android app, run on the PC against a server on this machine."""
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(
    Path(__file__).resolve().parents[1] / "android" / "app" / "src" / "main" / "python"))

import camdot_engine as engine  # noqa: E402

BODY = bytes(range(256)) * 12000  # 3 MB
SEGMENT = b"\x47" + bytes(187)


class _Server(BaseHTTPRequestHandler):
    ranges = []
    referers = []

    def log_message(self, *_args):
        pass

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        self.referers.append(self.headers.get("Referer"))
        if self.path.startswith("/clip.mp4"):
            return self.send_file(BODY, "video/mp4")
        if self.path in ("/good.m3u8", "/holes.m3u8"):
            missing = "gone.ts" if "holes" in self.path else "b.ts"
            text = ("#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\na.ts\n"
                    f"#EXTINF:2,\n{missing}\n#EXT-X-ENDLIST\n")
            return self.send_file(text.encode(), "application/vnd.apple.mpegurl")
        if self.path in ("/a.ts", "/b.ts"):
            return self.send_file(SEGMENT * 10, "video/mp2t")
        self.send_error(404)

    def send_file(self, body, kind):
        wanted = self.headers.get("Range")
        start = 0
        if wanted:
            start = int(wanted.split("=")[1].split("-")[0])
            self.ranges.append(start)
        self.send_response(206 if wanted else 200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body) - start))
        self.send_header("Accept-Ranges", "bytes")
        if wanted:
            self.send_header("Content-Range", f"bytes {start}-{len(body) - 1}/{len(body)}")
        self.end_headers()
        if self.command == "GET":
            try:
                self.wfile.write(body[start:])
            except OSError:
                pass  # The engine was told to stop.


class _Watcher:
    def __init__(self, stop_at=None):
        self.stop_at = stop_at
        self.calls = []

    def progress(self, done, total, speed, eta):
        self.calls.append((done, total, speed, eta))
        return self.stop_at is not None and done >= self.stop_at


class EngineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        wait, engine.RETRY_WAIT = engine.RETRY_WAIT, 0
        cls.addClassCleanup(setattr, engine, "RETRY_WAIT", wait)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Server)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        _Server.ranges.clear()
        _Server.referers.clear()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def fetch(self, name, watcher=None, quality="best", referer=""):
        return json.loads(engine.download(
            f"{self.base}/{name}", self.folder, quality, referer, watcher or _Watcher()))

    def test_probe_gives_one_row_for_a_file(self):
        rows = json.loads(engine.probe(f"{self.base}/clip.mp4?x=1&y=2"))["rows"]
        self.assertEqual(1, len(rows))
        self.assertTrue(rows[0]["url"].endswith("/clip.mp4?x=1&y=2"))

    def test_download_saves_the_whole_file_and_reports_progress(self):
        watcher = _Watcher()
        result = self.fetch("clip.mp4", watcher, referer="https://example.test/")
        self.assertEqual(BODY, Path(result["files"][0]).read_bytes())
        self.assertEqual((len(BODY), len(BODY)), watcher.calls[-1][:2])
        self.assertIn("https://example.test/", _Server.referers)

    def test_stopped_download_goes_on_where_it_was(self):
        self.assertEqual({"stopped": True}, self.fetch("clip.mp4", _Watcher(stop_at=1)))
        _Server.ranges.clear()
        result = self.fetch("clip.mp4")
        self.assertEqual(BODY, Path(result["files"][0]).read_bytes())
        self.assertTrue(any(start > 0 for start in _Server.ranges), _Server.ranges)

    def test_stream_is_joined_in_order(self):
        result = self.fetch("good.m3u8")
        self.assertEqual(SEGMENT * 20, Path(result["files"][0]).read_bytes())

    def test_stream_with_a_missing_piece_is_a_failure(self):
        result = self.fetch("holes.m3u8")
        self.assertIn("error", result)
        self.assertNotIn("files", result)

    def test_missing_page_gives_a_readable_error(self):
        error = json.loads(engine.probe(f"{self.base}/nothing"))["error"]
        self.assertIn("404", error)
        self.assertNotIn("ERROR", error)
        self.assertNotIn("\x1b", error)

    def test_channel_tabs_are_opened_and_repeats_dropped(self):
        class Fake:
            def extract_info(self, url, download):
                return {"entries": [{"url": url + "/1"}, {"url": url + "/2"}]}

        tabs = [{"ie_key": "YoutubeTab", "url": "v"}, None, {"url": "single"}]
        urls = [entry["url"] for entry in engine._flat(Fake(), tabs, 10)]
        self.assertEqual(["v/1", "v/2", "single"], urls)

    def test_best_prefers_full_size_over_a_small_ready_made_file(self):
        def video(name, height, **extra):
            return {"format_id": name, "url": f"http://127.0.0.1/{name}", "ext": "mp4",
                    "protocol": "https", "height": height, "width": height * 16 // 9,
                    "vcodec": "avc1.64002A", "acodec": "none", **extra}

        def chosen(quality):
            formats = [
                {"format_id": "140", "url": "http://127.0.0.1/140", "ext": "m4a",
                 "protocol": "https", "vcodec": "none", "acodec": "mp4a.40.2"},
                video("18", 360, acodec="mp4a.40.2"),
                video("136", 720),
                video("299", 1080),
                video("401", 2160, vcodec="av01.0.13M.08"),
            ]
            with engine.YoutubeDL(engine._options(quality)) as ydl:
                info = ydl.process_ie_result(
                    {"id": "x", "title": "x", "extractor": "t", "extractor_key": "T",
                     "webpage_url": "http://127.0.0.1/", "formats": formats}, download=False)
            return info["format_id"]

        self.assertEqual("299+140", chosen("best"))
        self.assertEqual("136+140", chosen("720"))

    def test_only_qualities_the_phone_can_get_are_offered(self):
        def video(name, width, height, **extra):
            return {"format_id": name, "url": f"http://127.0.0.1/{name}", "ext": "mp4", "protocol": "https",
                    "width": width, "height": height, "vcodec": "avc1", "acodec": "none", "filesize": 100, **extra}

        sound = {"format_id": "a", "url": "http://127.0.0.1/a", "ext": "m4a", "protocol": "https",
                 "vcodec": "none", "acodec": "mp4a", "filesize": 10}
        info = {"id": "x", "title": "x", "extractor": "t", "extractor_key": "T", "webpage_url": "http://127.0.0.1/"}
        tall = [sound, video("720", 720, 1280), video("1080", 1080, 1920, filesize=None),
                video("2160", 2160, 3840, vcodec="av01")]
        self.assertEqual(
            [{"quality": "1080", "size": 0}, {"quality": "720", "size": 110}, {"quality": "audio", "size": 10}],
            engine._variants({**info, "formats": tall}))
        # Both sizes lose to the ready-made file, whose size the site does not tell.
        ready = {"format_id": "hd", "url": "http://127.0.0.1/hd", "ext": "mp4", "protocol": "https"}
        self.assertEqual([], engine._variants(
            {**info, "formats": [video("v", 480, 848, vcodec="vp9"), ready]}))

    def test_refused_file_is_taken_as_a_stream(self):
        for second, expected in (('{"files": ["a"]}', "files"), ('{"error": "none"}', "403")):
            with patch.object(engine, "_fetch", side_effect=['{"error": "HTTP Error 403: Forbidden"}', second]) as fetch:
                self.assertIn(expected, engine.download("u", "f", "best", "", None))
            self.assertIn("m3u8", fetch.call_args.kwargs["format"])

    def test_other_failures_are_not_tried_again(self):
        with patch.object(engine, "_fetch", return_value='{"error": "HTTP Error 404: Not Found"}') as fetch:
            engine.download("u", "f", "best", "", None)
        fetch.assert_called_once()

    def test_quality_is_a_ceiling_on_height(self):
        self.assertEqual("res:720", engine._options("720")["format_sort"][0])
        self.assertTrue(engine._options("audio")["format"].startswith("ba"))


if __name__ == "__main__":
    unittest.main()
