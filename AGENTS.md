# CamDot

Python download manager (PySide6 GUI + collect/download pipeline). Package lives in `app/`. Tests: `uv run python -m unittest discover -s tests -v`. GUI entry: `uv run camdot`.

## Android

Kotlin companion app + JNI: `android/` (`com.camdot.tools`). Desktop adb helpers: `app/core/android_tools.py`.

## iOS

SwiftUI app: `ios/` (`com.camdot.ios`). Download-tool modules ship inside the app (`ios/CamDotKit`). Installing a module copies it onto the phone. Saved media goes to the Files app. There is no module server.

## Download tools

CamDot downloads only what a site gives the visitor or the user's own signed-in session. No forged app signatures or device registrations, no decrypting protected video, no getting round paid locks.

Rules: `.claude/rules/`. Skills: `.claude/skills/` (`add-download-site`, `verify-camdot`, `cto-dispatch`). Claude Code roles: `.claude/agents/` (`cto`, `explorer`, `core-engineer`, `gui-engineer`, `qa-tester`, `reviewer`), on the same job queue as below (`cto-dispatch` skill).

## Agent org

The **CTO** (`cto` subagent, skill `cto-dispatch`) is the only manager. It reads `.cursor/job.json`, assigns jobs to specialist subagents, and writes status back. Do not implement a queued job yourself unless you are that job's assignee or the user asked you to do the work directly.

Specialists: `gui-engineer`, `core-engineer`, `qa-tester`, `explorer`, `reviewer`.
