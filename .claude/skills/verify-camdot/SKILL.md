---
name: verify-camdot
description: Run CamDot's tests and render its desktop screens to images, without touching the user's settings. Use after changing app code, before saying a change works.
---

# Verify CamDot

Run from the repository root.

Everything except the window tests:

```bash
uv run python -m unittest $(ls tests/test_*.py | grep -v test_gui.py | sed 's#/#.#; s#\.py##')
```

Window tests, in batches so one hang does not hide the rest:

```bash
uv run python .claude/skills/verify-camdot/scripts/gui_tests.py
```

Screens, for any visible change. Writes PNGs for dark and light into the folder given (use a temporary one):

```bash
uv run python .claude/skills/verify-camdot/scripts/screens.py <out-dir>
```

Open the images and look: clipped text, invisible controls, empty states, button states. Rendering is not clicking, so say so if the change needs trying by hand.

`tools/preview.py` does not redirect the app's data folder; prefer `screens.py`.
