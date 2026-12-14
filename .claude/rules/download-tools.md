---
paths:
  - "app/core/**"
  - "app/gui/jobs.py"
  - "app/gui/worker/**"
  - "android/**"
  - "ios/**"
  - "tests/**"
---

# Download tool rules

## What CamDot may download

- Only what the site gives this visitor: public pages and APIs, or the user's own signed-in session and cookies.
- Never forge app signatures or device registrations, decrypt protected video, or get round a paid lock. This holds for desktop, Android and iOS.
- Locked episode: say so (see `dramabox_error == "locked"`). Never save a teaser or preview as if it were the episode.
- Older signing and decryption code exists (`hongguo_api.py`, `hongguo_decrypt.py`, the FlickReels decrypt in `web_media.py`). Do not extend or copy it.
- Do not copy code from another project without checking its license (CamDot is MIT).

## Behaviour that must not regress

- A finished file is not downloaded again (`.downloaded.txt`, list restore).
- A broken or partial transfer never counts as done: use `download_to_file` with `validate=video_file_is_whole`.
- Retry only what can succeed: `MediaError(retryable=...)` for transfers, `MediaSaveError` for local write failures.
- Stop means stop: call `check_stop(should_stop)` in loops and waits, and re-raise `StopRequested` before any `except Exception`.
- URLs keep their `&` query parts.
- Downloads go to the output folder; lists, caches and profiles go to `state_dir()`.

## Errors and logging

- Raise a short message a user can act on. Do not swallow a failure and report success.
- Never log cookies, tokens or signed media URLs.

## Tests

- stdlib `unittest`, no live network: pass `opener=` or mock the fetch.
- Patch `app.core.runtime.state_dir` so tests never touch the real profile.
