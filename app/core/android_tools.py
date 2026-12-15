"""Android platform-tools (adb) helpers for Hongguo app diagnostics."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from typing import Sequence

HONGGUO_PACKAGES = (
    "com.phoenix.read",
    "com.phoenix.read.oversea.gp",
)

CAMDOT_TOOLS_PACKAGE = "com.camdot.tools"

_LOG_FILTER = re.compile(
    r"fqnovel|video_detail|video_model|multi_video|gorgon|khronos|"
    r"novel/player|series_id|vid_list|phoenix\.read",
    re.I,
)

_configured_adb = ""


def configure(*, adb_path=""):
    """Remember Settings → Tools → Android adb path for this process."""
    global _configured_adb
    _configured_adb = (adb_path or "").strip()


def resolve_adb(explicit="") -> str:
    """Return an adb executable path, or '' if not found."""
    for candidate in (
        (explicit or "").strip(),
        _configured_adb,
        os.environ.get("CAMDOT_ADB_PATH", "").strip(),
        os.environ.get("ADB", "").strip(),
    ):
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    name = "adb.exe" if os.name == "nt" else "adb"
    local = os.environ.get("LOCALAPPDATA", "")
    # The SDK named by the environment, then where Android Studio installs it.
    for sdk in (
        os.environ.get("ANDROID_HOME", ""),
        os.environ.get("ANDROID_SDK_ROOT", ""),
        os.path.join(local, "Android", "Sdk") if local else "",
        os.path.expanduser("~/Library/Android/sdk"),
        os.path.expanduser("~/Android/Sdk"),
    ):
        candidate = os.path.join(sdk, "platform-tools", name) if sdk else ""
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return shutil.which("adb") or ""


def run_adb(*args: str, adb: str = "", timeout: float = 30) -> subprocess.CompletedProcess | None:
    binary = resolve_adb(adb)
    if not binary:
        return None
    try:
        return subprocess.run(
            [binary, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def list_devices(*, adb: str = "") -> list[dict]:
    """Connected devices in ``device`` state: [{serial, model, product}, ...]."""
    proc = run_adb("devices", "-l", adb=adb, timeout=15)
    if not proc or proc.returncode != 0:
        return []
    rows = []
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line or line.startswith("List of"):
            continue
        parts = line.split()
        if len(parts) < 2 or parts[1] != "device":
            continue
        serial = parts[0]
        meta = {"serial": serial, "model": "", "product": ""}
        for token in parts[2:]:
            if token.startswith("model:"):
                meta["model"] = token.split(":", 1)[-1]
            elif token.startswith("product:"):
                meta["product"] = token.split(":", 1)[-1]
        rows.append(meta)
    return rows


def installed_camdot_tools(*, adb: str = "") -> bool:
    proc = run_adb("shell", "pm", "path", CAMDOT_TOOLS_PACKAGE, adb=adb, timeout=15)
    return bool(proc and proc.returncode == 0 and (proc.stdout or "").strip().startswith("package:"))


def installed_hongguo_packages(*, adb: str = "") -> list[str]:
    found = []
    for package in HONGGUO_PACKAGES:
        proc = run_adb("shell", "pm", "path", package, adb=adb, timeout=15)
        if proc and proc.returncode == 0 and (proc.stdout or "").strip().startswith("package:"):
            found.append(package)
    return found


def _hongguo_open_urls(series_id: str) -> list[str]:
    """Deep links that 红果 (CN / GP) actually registers — not always hongguoduanju.com."""
    sid = str(series_id or "").strip()
    if not sid:
        return []
    return [
        f"dragon8662://detail?series_id={sid}",
        f"https://applink.novelquickapp.com/detail?series_id={sid}",
        f"https://hongguoduanju.com/detail?series_id={sid}",
        f"https://novelquickapp.com/detail?series_id={sid}",
    ]


def open_hongguo_detail(series_id: str, *, adb: str = "", device_serial: str = "") -> bool:
    """Open series page in the official Hongguo app via VIEW intent."""
    series_id = str(series_id or "").strip()
    if not series_id:
        return False
    packages = installed_hongguo_packages(adb=adb)
    prefix: list[str] = []
    if device_serial:
        prefix = ["-s", device_serial]
    for url in _hongguo_open_urls(series_id):
        for package in packages or [""]:
            args = [*prefix, "shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", url]
            if package:
                args.extend(["-p", package])
            proc = run_adb(*args, adb=adb, timeout=20)
            if not proc or proc.returncode != 0:
                continue
            err = (proc.stderr or "") + (proc.stdout or "")
            if "Error: Activity not started" in err:
                continue
            return True
        args = [*prefix, "shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", url]
        proc = run_adb(*args, adb=adb, timeout=20)
        if proc and proc.returncode == 0 and "Error: Activity not started" not in (
            (proc.stderr or "") + (proc.stdout or "")
        ):
            return True
    return False


def capture_logcat_lines(
    *,
    adb: str = "",
    device_serial: str = "",
    seconds: float = 12,
    max_lines: int = 80,
) -> list[str]:
    """Grab a short logcat slice filtered for Hongguo / fqnovel API hints."""
    args: list[str] = []
    if device_serial:
        args.extend(["-s", device_serial])
    args.extend(["logcat", "-v", "brief"])
    binary = resolve_adb(adb)
    if not binary:
        return []
    cmd = [binary, *args]
    try:
        with subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            errors="replace",
        ) as proc:
            import time

            time.sleep(max(0.5, seconds))
            proc.terminate()
            try:
                out, _ = proc.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                out, _ = proc.communicate(timeout=2)
    except OSError:
        return []
    hits = []
    for line in (out or "").splitlines():
        if _LOG_FILTER.search(line):
            hits.append(line.strip()[:240])
    return hits[-max_lines:]


def diagnose_hongguo_android(*, adb: str = "", series_id: str = "") -> dict:
    """Snapshot phone + Hongguo app readiness for logs / Settings."""
    binary = resolve_adb(adb)
    lines: list[str] = []
    if not binary:
        lines.append(
            "Android: adb not found. Install SDK platform-tools or set path in "
            "Settings → Tools → Android platform-tools (adb)."
        )
        return {"ok": False, "adb": "", "devices": [], "packages": [], "lines": lines}

    devices = list_devices(adb=binary)
    packages = installed_hongguo_packages(adb=binary) if devices else []
    lines.append(f"Android: adb OK ({binary}).")
    if not devices:
        lines.append(
            "Android: no USB device — enable Developer options → USB debugging, "
            "plug in phone, accept RSA prompt."
        )
        return {
            "ok": False,
            "adb": binary,
            "devices": devices,
            "packages": packages,
            "lines": lines,
        }

    dev = devices[0]
    label = dev.get("model") or dev.get("serial") or "device"
    lines.append(f"Android: connected — {label} ({dev.get('serial', '')}).")
    if packages:
        lines.append(f"Android: Hongguo app installed — {', '.join(packages)}.")
    else:
        lines.append(
            "Android: 红果短剧 (com.phoenix.read) not detected on this device."
        )
    if installed_camdot_tools(adb=binary):
        lines.append(
            f"Android: CamDot Tools ({CAMDOT_TOOLS_PACKAGE}) installed — "
            "share links from 红果 to copy Extract URLs."
        )
    else:
        lines.append(
            "Android: install CamDot Tools APK from android/ (see android/README.md)."
        )

    if series_id and packages:
        opened = open_hongguo_detail(
            series_id, adb=binary, device_serial=dev.get("serial", ""),
        )
        if opened:
            lines.append(
                f"Android: opened series {series_id} in Hongguo — play episode 6+ "
                "for a full-list comparison vs web (5-episode preview)."
            )
        log_hits = capture_logcat_lines(
            adb=binary,
            device_serial=dev.get("serial", ""),
            seconds=8,
            max_lines=5,
        )
        if log_hits:
            lines.append("Android logcat (sample):")
            lines.extend(f"  {row}" for row in log_hits)
        elif opened:
            lines.append(
                "Android: run scripts/hongguo_adb_debug.sh for a longer log capture."
            )

    return {
        "ok": bool(devices and packages),
        "adb": binary,
        "devices": devices,
        "packages": packages,
        "lines": lines,
    }


def log_hongguo_android_hints(log, *, series_id: str = "", adb: str = ""):
    if not log:
        return
    diag = diagnose_hongguo_android(adb=adb, series_id=series_id)
    for line in diag.get("lines") or []:
        log(line)