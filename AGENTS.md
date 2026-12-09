# CamDot

Python download manager (PySide6 GUI + collect/download pipeline). Package lives in `app/`. Tests: `uv run python -m unittest discover -s tests -v`. GUI entry: `uv run camdot`.

## Android

Kotlin companion app + JNI: `android/` (`com.camdot.tools`). Desktop adb helpers: `app/core/android_tools.py`.

## iOS

SwiftUI app: `ios/` (`com.camdot.ios`). Download-tool modules ship inside the app (`ios/CamDotKit`). Installing a module copies it onto the phone. Saved media goes to the Files app. There is no module server.

## Agent org

The **CTO** (`cto` subagent, skill `cto-dispatch`) is the only manager. It reads `.cursor/job.json`, assigns jobs to specialist subagents, and writes status back. Do not implement a queued job yourself unless you are that job's assignee or the user asked you to do the work directly.

Specialists: `gui-engineer`, `core-engineer`, `qa-tester`, `explorer`, `reviewer`.
