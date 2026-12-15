import os
import sys
import tempfile
import unittest
from unittest.mock import patch

from app.core import runtime


class ToolsOnPath(unittest.TestCase):
    def test_unzipped_release_bin_folder_is_added_once(self):
        with tempfile.TemporaryDirectory() as root:
            bin_dir = os.path.join(root, "phantomjs-2.1.1-windows", "bin")
            os.makedirs(bin_dir)
            name = "phantomjs.exe" if sys.platform == "win32" else "phantomjs"
            exe = os.path.join(bin_dir, name)
            with open(exe, "wb") as handle:
                handle.write(b"x")
            os.chmod(exe, 0o755)
            with patch.object(runtime, "tools_dir", return_value=root), \
                    patch.dict(os.environ, {"PATH": "C:\\existing"}):
                self.assertEqual(runtime.add_tools_to_path(), [bin_dir])
                self.assertTrue(os.environ["PATH"].startswith(bin_dir + os.pathsep))
                self.assertEqual(runtime.add_tools_to_path(), [])

    def test_missing_tools_folder_changes_nothing(self):
        with patch.object(runtime, "tools_dir", return_value="Z:\\no\\such\\dir"), \
                patch.dict(os.environ, {"PATH": "C:\\existing"}):
            self.assertEqual(runtime.add_tools_to_path(), [])
            self.assertEqual(os.environ["PATH"], "C:\\existing")


if __name__ == "__main__":
    unittest.main()
