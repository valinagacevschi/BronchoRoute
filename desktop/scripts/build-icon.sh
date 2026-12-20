#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
version=$(node -p "require('./package.json').version")
mkdir -p build
work=$(mktemp -d "$PWD/build/icon.XXXXXX")
trap 'rm -rf "$work"' EXIT
iconutil -c iconset build-resources/icon.icns -o "$work/app.iconset"
xcrun clang -fobjc-arc -framework AppKit scripts/version-icon.m -o "$work/badge"
"$work/badge" "$version" "$work/app.iconset"
node scripts/pack-icon.js "$work/app.iconset" "$work/versioned.icns"
mv "$work/versioned.icns" build/icon.icns
echo "Built BronchoRoute $version Mac icon"
