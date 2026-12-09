# CamDot for iPhone

Local download app. The site modules are stored in the app, every module is free, and files you save stay on the phone.

Open `CamDot.xcodeproj` in Xcode and run it on a simulator or your iPhone.

## What the tabs do

- **Modules** — the download tools that ship with this build. **Download** copies that module from the app onto the phone. There is no module server and no account.
- **Download** — paste a public link. CamDot picks the matching module, saves it on the phone if it is not there yet, then saves the file.
- **Files** — progress, share, and delete. The same files are in the Files app under **CamDot**.

On iPhone, a module can save:

- a direct video, audio, or image link
- a video, audio, or image linked from a public page
- an HLS playlist (`.m3u8`)

Keep CamDot open while a long file is saving. Login-only players still use the desktop app.

## Checks

From the repo root:

```shell
PYTHONPATH=. python3 ios/scripts/generate_modules.py
cd ios/CamDotKit && swift test
```

Regenerate the module list after host changes in `app/core/platforms.py`.
