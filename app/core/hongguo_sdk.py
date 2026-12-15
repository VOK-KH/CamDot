"""Full Hongguo episode list and play URL via the openhongguo SDK.

The website player only embeds a short ``v1_`` preview. The reference app's
complete list is ``getSeriesBatch`` from that SDK (numeric episode ids).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time

_PACKAGE_NAME = "openhongguo"
_SCRIPT = os.path.join(os.path.dirname(__file__), "hongguo_sdk.mjs")


def _package_roots():
    found = []
    env = os.environ.get("CAMDOT_OPENHONGGUO", "").strip()
    if env:
        found.append(env)
    desktop = os.path.join(
        os.path.expanduser("~"),
        "Desktop",
        "hongguo-drama-main",
        "hongguo-drama-main",
        "node_modules",
        _PACKAGE_NAME,
    )
    found.append(desktop)
    return found


def package_root() -> str:
    for root in _package_roots():
        index = os.path.join(root, "index.js")
        wasm = os.path.join(root, "dist", "openhongguo.wasm")
        if os.path.isfile(index) and os.path.isfile(wasm):
            return root
    return ""


def _profile_path() -> str:
    try:
        from app.core.runtime import state_dir

        folder = state_dir()
        if folder:
            return os.path.join(folder, "openhongguo-profile.json")
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), ".camdot", "openhongguo-profile.json")


def _no_window():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _invoke(command: str, arg: str, *, timeout=45) -> dict | None:
    root = package_root()
    node = shutil.which("node")
    if not root or not node or not os.path.isfile(_SCRIPT) or not arg:
        return None
    for attempt in range(2):
        try:
            proc = subprocess.run(
                [node, _SCRIPT, root, _profile_path(), command, arg],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=_no_window(),
            )
        except subprocess.TimeoutExpired:
            return None
        except OSError:
            proc = None
        data = None
        if proc is not None and proc.returncode == 0 and (proc.stdout or "").strip():
            try:
                data = json.loads(proc.stdout)
            except json.JSONDecodeError:
                data = None
        if isinstance(data, dict):
            return data
        if attempt == 0:
            time.sleep(0.4)
    return None


def episode_list(series_id: str) -> dict | None:
    """``{series_id, title, total, episodes:[{vid, index, title}]}`` or None."""
    data = _invoke("list", str(series_id or "").strip(), timeout=50)
    if not data or not isinstance(data.get("episodes"), list) or not data["episodes"]:
        return None
    return data


def play_url(episode_id: str) -> dict | None:
    """``{url, backup_url, key, codec, duration}`` for one numeric episode id."""
    data = _invoke("play", str(episode_id or "").strip(), timeout=40)
    if not data or not str(data.get("url") or "").startswith("http"):
        return None
    return data
