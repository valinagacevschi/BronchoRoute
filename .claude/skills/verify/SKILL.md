---
name: verify
description: Run the desktop and pipeline unit tests and report failures. Use after code changes in desktop/ or pipeline/.
---

Run these two commands. Run them from their own directories.

1. `cd desktop && npm test`
2. `cd pipeline && uv run pytest -q -m server test_app_server.py test_server_settings.py`

If a change touches other pipeline code, also run `cd pipeline && uv run pytest <relevant test file>`. The `*_playwright.py` tests need `uv run playwright install chromium` first.

Report each failure with the exact command and the key error. If all tests pass, say so in one line. Say clearly when a passing test does not cover the changed behavior.
