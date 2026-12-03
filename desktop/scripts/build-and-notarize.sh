#!/bin/bash
# Build BronchoRoute for macOS arm64 and produce a Developer ID signed, notarized DMG.
# Usage: bash scripts/build-and-notarize.sh   (from desktop/)
set -euo pipefail
export LANG=C LC_ALL=C

desktop=$(cd "$(dirname "$0")/.." && pwd)
cd "$desktop"

TEAM_ID="${TEAM_ID:-}"
NOTARY_PROFILE="${NOTARY_PROFILE:-br-notary}"

if [[ -z "$TEAM_ID" ]]; then
  echo "Set TEAM_ID to your 10-character Apple team id." >&2
  exit 1
fi
if [[ ! "$TEAM_ID" =~ ^[A-Z0-9]{10}$ ]]; then
  echo "TEAM_ID must be a 10-character Apple team id." >&2
  exit 1
fi

log="dist/notarized-build.log"
mkdir -p dist
echo ">> build chain (python, ffmpeg, pack, smoke) — ~6-7 min" | tee "$log"

env -u NODE_ENV -u PYTHONPATH sh -c \
  "npm run build:python && npm run build:ffmpeg && npm run pack && npm run smoke:packaged" \
  >> "$log" 2>&1

# The pack step leaves a broken ad-hoc signature; the sign step fixes and notarizes.
echo ">> Developer ID sign + notarize — submit takes minutes" | tee -a "$log"
TEAM_ID="$TEAM_ID" NOTARY_PROFILE="$NOTARY_PROFILE" npm run sign >> "$log" 2>&1

echo ">> done. DMG: dist/mac-arm64/BronchoRoute-<version>-arm64.dmg" | tee -a "$log"
echo ">> log: $log"
