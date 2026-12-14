"""Render CamDot's screens to PNGs with a throwaway profile. Usage (repo root): screens.py <out-dir>"""
import os
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, os.getcwd())
out = sys.argv[1]
os.makedirs(out, exist_ok=True)

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from app.core.fonts import setup_app_font

app = QApplication.instance() or QApplication([])
setup_app_font(app)
profile = tempfile.mkdtemp(prefix="camdot-screens-")
# No real settings, and no speed test over the network.
patch("app.core.runtime.state_dir", return_value=profile).start()
patch("app.core.speedtest.run_speedtest", return_value={"error": "off"}).start()

from app.gui import MainWindow
from app.gui.dialogs.dramabox import DramaBoxDialog
from app.gui.dialogs.settings import SettingsDialog
from app.gui.style import CamDotStyle

app.setStyle(CamDotStyle())
ENTRIES = [
    {"url": f"https://www.facebook.com/reel/{n}", "title": f"Sample drama · Episode {n}"}
    for n in range(1, 7)
]


def shown(widget):
    widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    widget.show()
    return widget


def grab(widget, name):
    for _ in range(5):
        app.processEvents()
    widget.grab().save(os.path.join(out, name + ".png"))


for theme_name, dark in (("dark", True), ("light", False)):
    ini = QSettings(os.path.join(profile, theme_name + ".ini"), QSettings.Format.IniFormat)
    for key, value in (("output_root", profile), ("link_grabber", False), ("dark", dark),
                       ("close_to_tray", False), ("ui_language", "en")):
        ini.setValue(key, value)
    window = shown(MainWindow(settings=ini))
    window.resize(1180, 680)
    grab(window, theme_name + "-1-empty")
    window.grab_model.set_entries(ENTRIES)
    window.tabs.setCurrentIndex(1)
    grab(window, theme_name + "-2-grabber")
    window.model.set_entries(ENTRIES)
    window.tabs.setCurrentIndex(0)
    grab(window, theme_name + "-3-downloads")

    box = DramaBoxDialog(parent=window)
    box._fetch = lambda lang, page: None  # draw without loading anything
    shown(box)
    box._on_loaded(box._request, {"page": 1, "pages": 2, "total": 16, "titles": [
        {"url": f"u{n}", "name": f"Sample title {n}", "tags": ["Romance"], "episodes": 60 + n,
         "summary": "A short description."} for n in range(8)]}, "")
    grab(box, theme_name + "-4-dramabox")
    box.close()
    settings = shown(SettingsDialog(ini, parent=window))
    grab(settings, theme_name + "-5-settings")
    settings.close()

print("saved to", out, flush=True)
os._exit(0)  # Background threads of the hidden window must not keep this alive.
