#!/usr/bin/env bash
# Capture Hongguo (红果) app hints from a USB-debugged phone for CamDot listing/play research.
# Usage: ./scripts/hongguo_adb_debug.sh
# Phone: enable Developer options → USB debugging, plug in, accept RSA prompt.

set -euo pipefail

ADB="${ADB:-${ANDROID_HOME:-$HOME/Library/Android/sdk}/platform-tools/adb}"
CN_PKG="com.phoenix.read"
GP_PKG="com.phoenix.read.oversea.gp"

if [[ ! -x "$ADB" ]]; then
  echo "adb not found at: $ADB"
  echo "Set ADB= or install Android SDK platform-tools."
  exit 1
fi

echo "=== adb devices ==="
"$ADB" devices -l

serial="$("$ADB" devices | awk 'NR>1 && $2=="device"{print $1; exit}')"
if [[ -z "$serial" ]]; then
  echo ""
  echo "No device in 'device' state. Plug in the phone, enable USB debugging, unlock screen, accept RSA."
  exit 2
fi

echo ""
echo "=== Hongguo packages ==="
for pkg in "$CN_PKG" "$GP_PKG"; do
  if "$ADB" shell pm path "$pkg" 2>/dev/null | grep -q package; then
    echo "installed: $pkg"
    "$ADB" shell dumpsys package "$pkg" 2>/dev/null | grep -E "versionName|versionCode" | head -2 || true
  else
    echo "not installed: $pkg"
  fi
done

active="$("$ADB" shell dumpsys activity activities 2>/dev/null | grep -E 'mResumedActivity|topResumedActivity' | head -1 || true)"
echo ""
echo "=== foreground (snapshot) ==="
echo "${active:-unknown}"

echo ""
echo "=== logcat (30s) — fqnovel / video_detail / Gorgon / phoenix ==="
echo "Open the drama in 红果短剧 now, then wait…"
"$ADB" logcat -c || true
timeout 30 "$ADB" logcat -v brief 2>/dev/null | grep -iE \
  'fqnovel|video_detail|video_model|multi_video|gorgon|khronos|phoenix\.read|novel/player|series_id|vid_list' \
  || echo "(no matching lines in 30s — try longer: $ADB logcat | grep -i fqnovel)"

OUT="${TMPDIR:-/tmp}/hongguo-adb-$(date +%Y%m%d-%H%M%S).log"
echo ""
echo "Saving full 60s logcat slice to: $OUT"
"$ADB" logcat -c || true
timeout 60 "$ADB" logcat -v threadtime >"$OUT" 2>/dev/null || true
echo "Done. Search: rg -i 'fqnovel|video_detail|series_id' $OUT"