# CamDot for Android

A download tool that runs on the phone itself; no PC needed. Package `com.camdot.tools`, Android 8 and newer.

| Page | What it does |
|------|--------------|
| Browse | Hongguo lists, search, drama page, favourites, continue watching, player that goes on to the next episode |
| Download | Tap the link box for a full screen to put links in; Get goes back to the page, which shows a card for each video; Download opens a bottom sheet to choose the quality |
| Task | The queue and saved files, listed like a file manager; pause, resume, retry; goes on in the background |
| Settings | Default quality, how many at once, Wi-Fi only, automatic next episode |

Sharing a link from another app opens it on the Download page, or on the drama page for a Hongguo link.
Files go to `Movies/CamDot`, `Music/CamDot` and `Pictures/CamDot`.

Only what a site gives its visitors can be downloaded: no locked episodes, no protected video.
There is no sign-in on the phone, so sites that ask for one refuse.

## Build

JDK 17, Android SDK 34, NDK, and Python 3.12 on the build machine (for Chaquopy).

```bash
./gradlew testDebugUnitTest assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

The app carries Python and yt-dlp, about 50 MB. The yt-dlp version is fixed in `app/build.gradle.kts`.
When a site stops working, raise it there (keep it equal to the desktop's) and build again.

## Code

| Path | Role |
|------|------|
| `app/src/main/python/camdot_engine.py` | yt-dlp: look behind a link, fetch it. Tested on the PC by `tests/test_android_engine.py` |
| `…/tools/engine/DownloadEngine.kt` | The queue: saved list, parallel transfers, pause and retry, network rules |
| `…/tools/engine/MediaEngine.kt` | Calls Python; Hongguo episodes |
| `…/tools/engine/MediaFiles.kt` | Joins video and sound (there is no ffmpeg) and saves to the shared folders |
| `…/tools/engine/DownloadService.kt` | Background work and the notification |
| `…/tools/WatchLibrary.kt` | Favourites and where the user stopped watching |
| `…/tools/ui/` | One class for each page; `MainActivity` only switches pages and takes shared links |
