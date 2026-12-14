"""Tests for Android platform-tools helpers (mocked adb)."""
import os
import tempfile
import unittest
from unittest.mock import patch

from app.core import android_tools as at


class AndroidToolsTests(unittest.TestCase):
    def test_resolve_adb_finds_the_default_sdk_install(self):
        with tempfile.TemporaryDirectory() as local:
            folder = os.path.join(local, "Android", "Sdk", "platform-tools")
            os.makedirs(folder)
            path = os.path.join(folder, "adb.exe" if os.name == "nt" else "adb")
            with open(path, "w", encoding="utf-8"):
                pass
            os.chmod(path, 0o755)
            with patch.dict(os.environ, {"LOCALAPPDATA": local}, clear=True), \
                    patch.object(at, "_configured_adb", ""), \
                    patch.object(at.shutil, "which", return_value=None):
                self.assertEqual(at.resolve_adb(), path)

    def test_resolve_adb_explicit_path(self):
        with patch("os.path.isfile", return_value=True), patch(
            "os.access", return_value=True,
        ):
            self.assertEqual(at.resolve_adb("/tmp/adb"), "/tmp/adb")

    def test_list_devices_parses_output(self):
        stdout = "List of devices attached\nXYZ device usb:1-1 product:foo model:Pixel_6\n"
        proc = type("P", (), {"returncode": 0, "stdout": stdout})()
        with patch.object(at, "resolve_adb", return_value="/adb"), patch.object(
            at, "run_adb", return_value=proc,
        ):
            devices = at.list_devices()
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0]["serial"], "XYZ")
        self.assertEqual(devices[0]["model"], "Pixel_6")

    def test_diagnose_without_adb(self):
        with patch.object(at, "resolve_adb", return_value=""):
            diag = at.diagnose_hongguo_android(series_id="123")
        self.assertFalse(diag["ok"])
        self.assertTrue(any("adb not found" in line for line in diag["lines"]))

    def test_installed_hongguo_packages(self):
        proc = type("P", (), {"returncode": 0, "stdout": "package:/data/app/base.apk\n"})()
        missing = type("P", (), {"returncode": 1, "stdout": ""})()
        with patch.object(at, "run_adb", side_effect=[proc, missing]):
            pkgs = at.installed_hongguo_packages(adb="/adb")
        self.assertEqual(pkgs, ["com.phoenix.read"])


if __name__ == "__main__":
    unittest.main()