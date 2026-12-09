# CamDot Tools (Android)

Kotlin companion app with a small **JNI native** library for Hongguo (红果) + CamDot desktop workflows.

## What it does

- **Share** a Hongguo / hongguoduanju.com link into CamDot Tools (or open a VIEW link).
- **Open in 红果短剧** (`com.phoenix.read` / overseas GP package).
- **Copy** the `detail?series_id=` URL for **CamDot → Grabber → Extract**.
- Shows **adb / desktop** hints (pairs with `app/core/android_tools.py` and `scripts/hongguo_adb_debug.sh`).

Package: **`com.camdot.tools`**

Native library: **`libcamdot_tools_native.so`** (`NativeDiag.nativeVersion()`).

## Build

Requirements: Android Studio Hedgehog+ or Android SDK + **NDK**, JDK 17.

```bash
sdkmanager "ndk;26.1.10909125"
```

```bash
cd android
# First time: Android Studio → Open → android/, or install Gradle and run:
# gradle wrapper
./gradlew assembleDebug
```

APK: `app/build/outputs/apk/debug/app-debug.apk`

Install:

```bash
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

## Desktop pairing

1. Phone: USB debugging on, install **CamDot Tools** and **红果短剧**.
2. Mac: **CamDot → Settings → Tools → Android platform-tools (adb)** (optional path).
3. Share series link to CamDot Tools → **Copy detail URL** → paste in CamDot Grabber.
4. Run Extract; read log for `Android:` lines from `android_tools.py`.

## Project layout

| Path | Role |
|------|------|
| `app/src/main/java/com/camdot/tools/` | Kotlin UI + HongguoBridge |
| `app/src/main/cpp/` | JNI (`camdot_native.cpp`) |
| `../app/core/android_tools.py` | Desktop adb diagnostics |

## Roadmap (not in v0.1)

- Local HTTP bridge (`adb reverse`) for desktop to trigger open/copy from CamDot GUI.
- Optional log export from Hongguo traffic (policy / debug builds only).
- Shared episode list cache when official APIs are reachable from device session.