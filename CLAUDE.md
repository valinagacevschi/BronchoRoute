# CLAUDE.md

@AGENTS.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

BronchoRoute (formerly Lung Navigator): a macOS Electron app plus a Python pipeline. It turns a chest CT archive into an airway model and bronchoscopy routes. Use the terms in `GLOSSARY.md` (Case, Archive, Lesion, RouteTarget). Remote: GitHub (`valinagacevschi/BronchoRoute`) is primary. GitLab CI only deploys the viewer-only server image.

Source files start with a `// Changes: ...` header comment. Keep it up to date.

## Commands

- Dev setup: `cd pipeline && uv sync`, then `cd desktop && npm install && npm start`. `uv` must be on PATH, because the shell spawns `pipeline/app_server.py`.
- Desktop tests: `cd desktop && npm test` (`node --test`). One file: `node --test encoder.test.js`.
- Pipeline tests: `cd pipeline && uv run pytest`. One test: `uv run pytest test_x.py::test_name`.
- `*_playwright.py` tests need browsers. Run `uv run playwright install chromium` first.
- Server-only subset (what GitLab CI runs): `uv run pytest -q -m server test_app_server.py test_server_settings.py`.
- `npm run sign` needs `NOTARY_PROFILE`, otherwise it stops before notarising.
- No formatter or linter is configured. Match the style of the surrounding code.

## Env vars

`BRONCHOROUTE_DATA_ROOT` (data root, default `~/Library/Application Support/BronchoRoute`), `BRONCHOROUTE_FFMPEG` (dev ffmpeg path), `BRONCHOROUTE_FORCE_WEIGHTS=1`, `BRONCHOROUTE_WEIGHTS_BASE_URL`, `BRONCHOROUTE_MODELS_BASE_URL`.

## Usage traces

The Python sidecar is the only trace writer (`app/traces.py`). Events append to `<data root>/traces/YYYY-MM-DD.jsonl`. Each Work session has `traces/work/<id>/` with `case_state.json`, `snapshots/*.jpg` and `artifacts/` plus `manifest.json`. Traces never leave the machine except through Settings, Export traces. Event names and their allowed fields live in `CLIENT_EVENTS` in `app/traces.py`. Add a field there before sending it. Case deletion must never touch `traces/`. The viewer-only server writes nothing.

## Gotchas

- Desktop packaging, encoder and Windows build gotchas are in `desktop/CLAUDE.md`.
- Patient-derived and generated data must never enter git. See `.gitignore` (`pipeline/data`, `ts_out`, `out`, `models`, `app_state`, `/imports/`, `/examples/`).
- New behavior needs tests, or a stated reason in the PR.
- `path_under_root` must resolve the root too, because macOS `/tmp` is a symlink.

End-to-end tests use e2e; run `npx e2e guide writing-tests` before writing or running one. `E2E_MODEL_URL`, `E2E_MODEL` and `LLM_API_KEY` set the agent model.
