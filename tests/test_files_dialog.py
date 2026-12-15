"""CamDot's own file browser: listing, moving around, opening, and picking a folder."""
import os
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from app.gui import MainWindow
from app.gui import window as window_module
from app.gui.dialogs import files
from app.gui.dialogs.files import FilesDialog


class FilesDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = os.path.abspath(folder.name)
        os.mkdir(os.path.join(self.root, "zz drama"))
        for name, size in (("Episode 10.mp4", 10), ("Episode 2.mp4", 3000), ("notes.txt", 5)):
            with open(os.path.join(self.root, name), "wb") as handle:
                handle.write(b"x" * size)

    def dialog(self, **options):
        dialog = FilesDialog(self.root, **options)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def names(self, dialog):
        return [dialog.list.topLevelItem(row).text(0)
                for row in range(dialog.list.topLevelItemCount())]

    def test_folders_come_first_and_episodes_sort_by_number(self):
        dialog = self.dialog()
        self.assertEqual(
            self.names(dialog), ["zz drama", "Episode 2.mp4", "Episode 10.mp4", "notes.txt"])
        dialog._sort_by(files.COL_SIZE)
        self.assertEqual(self.names(dialog)[:2], ["zz drama", "Episode 2.mp4"])

    def test_opening_a_folder_stays_inside_and_up_returns(self):
        dialog = self.dialog()
        with patch.object(files.QDesktopServices, "openUrl") as open_url:
            dialog.open_item(dialog.list.topLevelItem(0))
            open_url.assert_not_called()
            self.assertEqual(dialog.folder, os.path.join(self.root, "zz drama"))
            dialog.go_up()
            self.assertEqual(dialog.folder, self.root)
            self.assertEqual(dialog._selected().text(0), "zz drama")
            dialog.open_item(dialog.list.topLevelItem(1))
            open_url.assert_called_once()

    def test_filter_and_a_file_preselected(self):
        dialog = self.dialog(select=os.path.join(self.root, "Episode 10.mp4"))
        self.assertEqual(dialog._selected().text(0), "Episode 10.mp4")
        dialog.filter_edit.setText("episode")
        self.assertEqual(self.names(dialog), ["Episode 2.mp4", "Episode 10.mp4"])
        self.assertFalse(dialog.action_btn.isEnabled())

    def test_a_missing_folder_is_explained_and_the_list_kept(self):
        dialog = self.dialog()
        self.assertFalse(dialog.go(os.path.join(self.root, "gone")))
        self.assertIn("Cannot open this folder", dialog.status.text())
        self.assertEqual(dialog.folder, self.root)
        self.assertEqual(len(self.names(dialog)), 4)

    def test_choosing_lists_folders_only_and_can_create_one(self):
        dialog = self.dialog(choose=True)
        self.assertEqual(self.names(dialog), ["zz drama"])
        self.assertEqual(dialog.chosen_folder(), self.root)
        with patch.object(files.QInputDialog, "getText", return_value=("new one", True)):
            dialog._new_folder()
        self.assertEqual(dialog.chosen_folder(), os.path.join(self.root, "new one"))
        with patch.object(files.QInputDialog, "getText", return_value=("..\\up", True)):
            dialog._new_folder()
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.root), "up")))

    def test_the_window_opens_folders_in_this_dialog_not_the_file_manager(self):
        ini = QSettings(os.path.join(self.root, "t.ini"), QSettings.Format.IniFormat)
        for key, value in (("output_root", self.root), ("link_grabber", False),
                           ("close_to_tray", False), ("ui_language", "en")):
            ini.setValue(key, value)
        with tempfile.TemporaryDirectory() as state, \
                patch("app.core.runtime.state_dir", return_value=state):
            window = MainWindow(settings=ini)
            shown = []
            try:
                with patch.object(FilesDialog, "exec",
                                  lambda dialog: shown.append(dialog.folder) or 0), \
                        patch.object(window_module.QDesktopServices, "openUrl") as open_url:
                    window.open_folder_btn.click()
                    window._open_folder()
                    window._open_state_folder()
                    window._open_logs_folder()
                    window._browse_save_path()
                open_url.assert_not_called()
                self.assertEqual(len(shown), 5)
                self.assertEqual(shown[0], self.root)
            finally:
                window._quitting = True
                window.close()
                window.deleteLater()
                QApplication.processEvents()


if __name__ == "__main__":
    unittest.main()
