---
paths:
  - "app/gui/**"
  - "app/core/theme.py"
  - "app/core/i18n.py"
---

# Desktop UI rules

- PySide6 with the Fusion-based `CamDotStyle` (`app/gui/style.py`). No second UI toolkit.
- Visible text goes through `tr()` and gets a Khmer entry in `app/core/i18n.py`; re-apply it in `_refresh_locale_text`.
- Style both themes in `app/core/theme.py`.
- A button with nothing to act on is disabled (`_sync_action_states`, `_set_busy`).
- An empty list says what to do next (`EmptyTableHint`).
- The Name column stays readable at any window width (`_ReelTreeView.fit_title`).
- Network work runs off the UI thread; report back with a signal.
- Check a layout change with the `verify-camdot` skill and look at the pictures.
