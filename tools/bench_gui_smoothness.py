"""Measure how smooth the GUI stays during a big collect + download.

Builds a real MainWindow offscreen (isolated settings, state and output dirs),
streams a fake N-episode series through the Grabber, then runs the real
download path (``_start_download`` -> ``JobWorker``) with ``download_urls``
swapped for a fake that drives ``W`` worker threads emitting yt-dlp-like
progress events, log lines and finished files.

A 5 ms heartbeat timer on the UI thread records how late each tick fires; the
gaps are the event-loop latency a user would feel as stutter.

    uv run python tools/bench_gui_smoothness.py --episodes 100 --workers 4
    uv run python tools/bench_gui_smoothness.py --profile   # + cProfile top 25
"""
import argparse
import cProfile
import io
import os
import pstats
import random
import sys
import tempfile
import threading
import time

HEARTBEAT_MS = 5


def _percentile(values, pct):
    if not values:
        return 0.0
    ordered = sorted(values)
    k = min(len(ordered) - 1, max(0, int(round(pct / 100.0 * (len(ordered) - 1)))))
    return ordered[k]


class Heartbeat:
    def __init__(self, QTimer):
        self.lags = []
        self.at = []
        self._t0 = 0.0
        self._last = None
        self.timer = QTimer()
        self.timer.setInterval(HEARTBEAT_MS)
        self.timer.timeout.connect(self._tick)

    def start(self):
        self.lags.clear()
        self.at.clear()
        self._last = self._t0 = time.perf_counter()
        self.timer.start()

    def stop(self):
        self.timer.stop()

    def _tick(self):
        now = time.perf_counter()
        self.lags.append(max(0.0, (now - self._last) * 1000.0 - HEARTBEAT_MS))
        self.at.append(self._last - self._t0)
        self._last = now

    def summary(self, wall_s):
        lags = self.lags
        stalls = [lag for lag in lags if lag >= 50]
        return {
            "wall_s": round(wall_s, 2),
            "ticks": len(lags),
            "p50_ms": round(_percentile(lags, 50), 1),
            "p95_ms": round(_percentile(lags, 95), 1),
            "p99_ms": round(_percentile(lags, 99), 1),
            "max_ms": round(max(lags) if lags else 0.0, 1),
            "stalls_50ms": len(stalls),
            "stall_total_ms": round(sum(stalls), 0),
            # (start second, ms) of the three worst stalls, to tell one-off work from churn.
            "worst": sorted(
                ((round(at, 1), round(lag)) for at, lag in zip(self.at, lags) if lag >= 50),
                key=lambda pair: -pair[1],
            )[:3],
        }


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--episodes", type=int, default=100)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--ticks", type=int, default=40, help="progress ticks per episode")
    parser.add_argument("--tick-ms", type=int, default=50, help="raw yt-dlp tick interval")
    parser.add_argument("--profile", choices=("collect", "download", "both"), nargs="?",
                        const="both", default=None)
    parser.add_argument("--visible", action="store_true", help="real window, not offscreen")
    args = parser.parse_args(argv)

    if not args.visible:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    tmp = tempfile.mkdtemp(prefix="camdot-bench-")
    # Keep logs, list.json, CSVs and gui state out of the user's AppData.
    os.environ["LOCALAPPDATA"] = os.path.join(tmp, "appdata")
    out_root = os.path.join(tmp, "out")
    os.makedirs(out_root, exist_ok=True)

    sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
    from PySide6.QtCore import QEvent, QEventLoop, QObject, QSettings, QTimer
    from PySide6.QtWidgets import QApplication

    from app.core import theme
    from app.gui import jobs as gui_jobs
    from app.gui import window as gui_window

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    app.setStyleSheet(theme.stylesheet(theme.DEFAULT_DARK))
    settings = QSettings(os.path.join(tmp, "gui.ini"), QSettings.Format.IniFormat)
    settings.setValue("output_root", out_root)
    settings.setValue("check_app_updates", False)
    settings.setValue("auto_update", False)
    settings.setValue("add_download_skip_confirm", True)
    settings.setValue("workers", args.workers)
    settings.setValue("channel", "")

    win = gui_window.MainWindow(settings=settings)
    # No modal popups during the run.
    win._notify_downloads_finished = lambda *a, **k: None
    win._delete_reel_files = lambda *a, **k: None
    win.show()
    win.resize(1280, 800)

    def pump(seconds):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
            time.sleep(0.001)

    class PaintCounter(QObject):
        count = 0

        def eventFilter(self, obj, event):
            if event.type() == QEvent.Type.Paint:
                PaintCounter.count += 1
            return False

    painter = PaintCounter()
    win.table.viewport().installEventFilter(painter)

    pump(0.5)
    series_url = "https://www.bilibili.tv/en/play/990001"
    episodes = [
        {
            "url": f"{series_url}/{5000 + i}",
            "id": f"{5000 + i}",
            "title": f"Bench Show E{i + 1}",
            "series": "Bench Show",
            "series_url": series_url,
            "platform": "bilibili",
            "extractor_key": "BiliIntl",
            "webpage_url_domain": "bilibili.tv",
        }
        for i in range(args.episodes)
    ]
    package = {
        "url": series_url,
        "title": "Bench Show",
        "series": "Bench Show",
        "series_url": series_url,
        "package_kind": "series",
        "platform": "bilibili",
    }

    hb = Heartbeat(QTimer)
    results = {}
    prof = cProfile.Profile() if args.profile else None

    # ---------------------------------------------------------------- collect
    def fake_collect(channel, url, log=None, on_entries=None, should_stop=None, **_kw):
        rows = [package] + episodes
        for start in range(0, len(rows), 5):
            batch = rows[start:start + 5]
            for row in batch:
                log(f"[extract] {row['url']}")
            on_entries(batch)
            time.sleep(0.02)
        return "bench", rows

    gui_jobs.collect_entries = fake_collect
    win.source_edit.setText(series_url)
    win._channel = lambda: "bench"
    win._playlist_choice = lambda url: (url, None)
    hb.start()
    if prof and args.profile in ("collect", "both"):
        prof.enable()
    t0 = time.perf_counter()
    win._collecting = True
    win._grab_current = series_url
    win._run(gui_jobs.JobWorker("collect", "bench", url=series_url, **win._speed()), merge=True)
    while win._thread is not None or win._grab_sync:
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
        time.sleep(0.001)
    pump(0.3)
    if prof:
        prof.disable()
    hb.stop()
    results["collect"] = hb.summary(time.perf_counter() - t0)
    results["collect"]["grab_rows"] = win.grab_model.rowCount()

    # ---------------------------------------------------------------- download
    win._add_to_downloads()
    pump(0.3)
    results["download_rows"] = win.model.rowCount()

    def fake_download(channel, urls, log=None, should_stop=None, on_progress=None,
                      workers=4, output_root=None, source_folders=None, **_kw):
        pending = list(urls)
        lock = threading.Lock()
        failures = [0]

        def run_one(url):
            dest = source_folders.get(url) or os.path.join(output_root, "Bench Show")
            os.makedirs(dest, exist_ok=True)
            rid = url.rsplit("/", 1)[-1]
            on_progress(url, {"status": "downloading"})
            log(f"[{rid}] [info] {rid}: Downloading 1 format(s): 64+30280")
            log(f"[{rid}] [hlsnative] Total fragments: {args.ticks}")
            total = 50_000_000 + random.randint(0, 10_000_000)
            for tick in range(1, args.ticks + 1):
                if should_stop():
                    on_progress(url, {"status": "cancelled"})
                    return
                on_progress(url, {
                    "status": "downloading",
                    "percent": 100.0 * tick / args.ticks,
                    "total": total,
                    "speed": 4_000_000.0,
                    "eta": (args.ticks - tick) * args.tick_ms / 1000.0,
                })
                if tick % 10 == 0:
                    log(f"[{rid}] [download] fragment {tick}/{args.ticks}")
                time.sleep(args.tick_ms / 1000.0)
            path = os.path.join(dest, f"Bench Show E{rid} [{rid}].mp4")
            with open(path, "wb") as handle:
                handle.write(b"\0" * 1024)
            on_progress(url, {"filepath": path, "title": f"Bench Show E{rid}"})
            log(f"[{rid}] [Merger] Merging formats into \"{path}\"")
            on_progress(url, {"status": "done", "code": 0})

        def worker():
            while True:
                with lock:
                    if not pending:
                        return
                    url = pending.pop(0)
                run_one(url)

        log(f"Downloading {len(urls)} item(s) into {output_root}")
        threads = [threading.Thread(target=worker, daemon=True) for _ in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        log(f"Finished: {len(urls) - failures[0]} ok, {failures[0]} failed.")
        return failures[0]

    gui_jobs.download_urls = fake_download
    # Look at the queue the way a user would: Download tab, series folder open.
    win.table.expandAll()
    pump(0.3)
    hb.start()
    if prof and args.profile in ("download", "both"):
        prof.enable()
    t0 = time.perf_counter()
    paints0 = PaintCounter.count
    win._start_download(ignore_checks=True)
    while win._thread is not None:
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
        time.sleep(0.001)
    pump(0.6)
    if prof:
        prof.disable()
    hb.stop()
    results["download"] = hb.summary(time.perf_counter() - t0)
    counts = win.model.counts()
    results["download"]["done"] = counts.get("done", 0)
    results["download"]["table_repaints"] = PaintCounter.count - paints0

    # ------------------------------------------------------------------- idle
    # Download tab, nothing running: only the 2 s disk poll should touch the list.
    hb.start()
    t0 = time.perf_counter()
    pump(5.0)
    hb.stop()
    results["idle"] = hb.summary(time.perf_counter() - t0)

    print("episodes=%d workers=%d ticks=%d tick_ms=%d" % (
        args.episodes, args.workers, args.ticks, args.tick_ms))
    for phase in ("collect", "download", "idle"):
        print(phase, results[phase])
    print("download_rows", results["download_rows"])
    if prof:
        stream = io.StringIO()
        pstats.Stats(prof, stream=stream).sort_stats("cumulative").print_stats(35)
        print(stream.getvalue())
        stream = io.StringIO()
        pstats.Stats(prof, stream=stream).sort_stats("tottime").print_stats(25)
        print(stream.getvalue())
    win._quitting = True
    win.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
