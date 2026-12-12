"""Merge a drama's downloaded episodes into one video, off the GUI thread."""
import os
import threading

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtWidgets import QProgressDialog

from app.core import merge, store
from app.core.download import is_series_package, source_folder_name
from app.core.i18n import tr
from app.core.model import output_file_kind


def _win_mod():
    from app.gui import window as _w
    return _w


class MergeJob(QObject):
    """One background merge at a time; the results arrive as signals."""

    progress = Signal(float)
    log_line = Signal(str)
    finished = Signal(str, str)  # saved path, error; both empty after Cancel

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop = threading.Event()
        self._thread = None

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self, paths, dest, ffmpeg_location=""):
        self._stop.clear()

        def run():
            saved, error = "", ""
            try:
                saved = merge.merge_videos(
                    paths, dest, ffmpeg_location=ffmpeg_location,
                    should_stop=self._stop.is_set,
                    progress=self.progress.emit, log=self.log_line.emit,
                )
            except merge.StopRequested:
                pass
            except merge.MergeError as exc:
                error = str(exc)
            except Exception as exc:  # Never leave the progress window waiting.
                error = f"Merging failed: {exc}"
            try:
                self.finished.emit(saved, error)
            except RuntimeError:
                pass  # The window closed meanwhile.

        self._thread = threading.Thread(target=run, daemon=True, name="merge-episodes")
        self._thread.start()

    def stop(self, wait=0):
        self._stop.set()
        if wait and self.running:
            self._thread.join(wait)


class MergeMixin:
    """``Merge episodes`` for the Downloads list."""

    def _merge_rows(self):
        """Episode rows to join: a whole drama for one selected row, else the selection."""
        selected = [reel for reel in self._selected_reels() if not reel.variant] or (
            self._selected_reels())
        series = {reel.series_url or (reel.url if is_series_package(reel) else "")
                  for reel in selected}
        if len(series) != 1:
            return []  # Nothing selected, or rows from different dramas.
        key = next(iter(series))
        if key and (len(selected) == 1 or any(is_series_package(reel) for reel in selected)):
            return list(self.model._series_episode_rows(key))
        if not key:
            urls = {reel.url for reel in selected}
            return [reel for reel in self._model_rows() if reel.url in urls and not reel.variant]
        chosen = {reel.url for reel in selected}
        return [reel for reel in self.model._series_episode_rows(key) if reel.url in chosen]

    def _model_rows(self):
        return [self.model.reel_at(row) for row in range(self.model.rowCount())]

    def _episode_video(self, reel):
        """The finished video saved for one row, or an empty string."""
        if reel.status != "done":
            return ""
        # Look the file up by its id first: a saved path can belong to a neighbour episode.
        folder = self._folder_for_reel(reel)
        for paths in (store.list_output_files(folder, reel.rid), [reel.filepath]):
            for path in paths:
                if output_file_kind(path) == "video" and os.path.isfile(path):
                    return os.path.abspath(path)
        return ""

    def _merge_selected(self):
        if self._merge_job is not None and self._merge_job.running:
            _win_mod().alert(self, "info", "Merge episodes", "A merge is already running.")
            return
        rows = self._merge_rows()
        items, waiting = [], 0
        for reel in rows:
            path = self._episode_video(reel)
            if path and path not in {known for _number, known in items}:
                items.append((merge.episode_number(reel.title, os.path.basename(path)), path))
            else:
                waiting += 1
        if len(items) < 2:
            _win_mod().alert(
                self, "warning", "Merge episodes",
                "Download at least two episodes of one drama first, then select the drama "
                "or any of its episodes.",
            )
            return
        items = merge.in_episode_order(items)
        numbers = [number for number, _path in items]
        paths = [path for _number, path in items]
        try:
            folder = os.path.commonpath([os.path.dirname(path) for path in paths])
        except ValueError:  # Episodes saved on different drives.
            folder = os.path.dirname(paths[0])
        name = source_folder_name(
            next((reel.series for reel in rows if reel.series), "") or "Videos")
        dest = merge.output_path(folder, name, numbers)

        text = f"Join {len(items)} episodes into one video? The episode files are kept."
        if all(numbers) and len(set(numbers)) == len(numbers):
            missing = merge.missing_numbers(numbers)
            if missing:
                text += f"\n\nMissing: episode {merge.number_ranges(missing)}."
        elif len(items) > 1:
            text += "\n\nThe episodes are not numbered, so they follow the order of the list."
        if waiting:
            text += f"\n\n{waiting} listed episode(s) are not downloaded and will be left out."
        text += f"\n\n{os.path.basename(dest)}"
        buttons = _win_mod().QMessageBox.StandardButton
        if _win_mod().alert(
            self, "question", "Merge episodes", text, buttons.Yes | buttons.No, buttons.Yes,
        ) != buttons.Yes:
            return
        self._start_merge(paths, dest)

    def _start_merge(self, paths, dest):
        dialog = QProgressDialog(tr("Merging episodes…"), tr("Cancel"), 0, 1000, self)
        dialog.setWindowTitle(tr("Merge episodes"))
        dialog.setWindowModality(Qt.WindowModality.NonModal)
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        dialog.setMinimumWidth(380)
        job = MergeJob(self)
        job.progress.connect(lambda part: dialog.setValue(int(part * 1000)))
        job.log_line.connect(self._append_log)
        job.finished.connect(self._on_merge_finished)
        dialog.canceled.connect(job.stop)
        self._merge_job, self._merge_dialog = job, dialog
        self._append_log(f"Merging {len(paths)} episodes into {dest}")
        dialog.setValue(0)
        job.start(paths, dest, self._settings.value("ffmpeg_location", "", str))

    def _on_merge_finished(self, saved, error):
        dialog, job = self._merge_dialog, self._merge_job
        self._merge_dialog = self._merge_job = None
        if dialog is not None:
            dialog.blockSignals(True)
            dialog.close()
            dialog.deleteLater()
        if job is not None:
            job.deleteLater()
        if self._quitting:
            return
        if error:
            self._append_log(f"Merge failed: {error}")
            _win_mod().alert(self, "warning", "Merge failed", error)
            return
        if not saved:
            self._append_log("Merge cancelled.")
            return
        self._append_log(f"Merged video saved: {saved}")
        buttons = _win_mod().QMessageBox.StandardButton
        if _win_mod().alert(
            self, "question", "Merge finished",
            f"{os.path.basename(saved)}\n\nOpen its folder now?",
            buttons.Yes | buttons.No, buttons.Yes,
        ) == buttons.Yes:
            _win_mod().QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(saved)))
