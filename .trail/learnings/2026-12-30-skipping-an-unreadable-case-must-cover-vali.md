---
title: Skipping an unreadable Case must cover the desktop startup request
author: Vali
date: 2026-12-30
branch: fix/windows-stability
cost: { minutes: 29, tokens: 101121 }
id: l-a5c5fa9f
scope: repo
status: active
src: agent
touches:
  - desktop/main.js
  - app/jobs.py
  - app/cases.py
---

## Decided
- Skip unreadable Case records in the startup recovery scan and in both local Case lists. Electron's `chooseStartUrl` in `desktop/main.js` requires a successful `/api/cases` request before opening the window.

## Tried and ruled out
- Guarding only `initialize_sidecar` in `app/jobs.py` let the sidecar start, but the same invalid UTF-8 still raised in `app/cases.py` during the startup request.

## Watch out
- Keep unreadable Case files on disk. Skipping one in a list is not a request to delete it.
