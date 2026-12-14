"""Run tests/test_gui.py in small batches. Usage (repo root): python gui_tests.py"""
import os
import re
import subprocess
import sys
import unittest

sys.path.insert(0, os.getcwd())
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten(item)
        else:
            yield item.id()


ids = list(flatten(unittest.defaultTestLoader.loadTestsFromName("tests.test_gui")))
ran = failed = 0
for start in range(0, len(ids), 12):
    batch = ids[start:start + 12]
    try:
        result = subprocess.run(
            [sys.executable, "-m", "unittest", *batch],
            capture_output=True, text=True, errors="replace", timeout=150)
    except subprocess.TimeoutExpired:
        print("TIMEOUT", batch, flush=True)
        failed += 1
        continue
    match = re.search(r"Ran (\d+) test", result.stderr)
    ran += int(match.group(1)) if match else 0
    if result.returncode:
        failed += 1
        print(result.stderr[-2500:], flush=True)
print(f"ran {ran} of {len(ids)}, failed batches: {failed}")
sys.exit(1 if failed or ran != len(ids) else 0)
