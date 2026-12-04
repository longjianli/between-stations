#!/usr/bin/env bash
# Vendor KaTeX into site/vendor/katex (no CDN at runtime).
# Usage: scripts/vendor_katex.sh [version]   (default: the version pinned below)
set -euo pipefail
VERSION="${1:-0.19.1}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$ROOT/site/vendor/katex"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
( cd "$TMP" && npm pack "katex@${VERSION}" --silent >/dev/null && tar xzf katex-*.tgz )
rm -rf "$DEST" && mkdir -p "$DEST/fonts"
cp "$TMP/package/dist/katex.min.js" "$DEST/"
cp "$TMP/package/LICENSE" "$DEST/LICENSE"
cp "$TMP/package/dist/fonts/"*.woff2 "$DEST/fonts/"
# Keep only the woff2 sources in @font-face (every target browser supports woff2),
# so the offline cache never needs .woff/.ttf and no request can 404.
python3 - "$TMP/package/dist/katex.min.css" "$DEST/katex.min.css" <<'PY'
import re, sys
css = open(sys.argv[1], encoding="utf-8").read()
css = re.sub(r',url\(fonts/[^)]+\.woff\) format\("woff"\)', '', css)
css = re.sub(r',url\(fonts/[^)]+\.ttf\) format\("truetype"\)', '', css)
assert ".woff)" not in css and ".ttf)" not in css
open(sys.argv[2], "w", encoding="utf-8").write(css)
PY
echo "KaTeX ${VERSION} vendored into ${DEST} ($(ls "$DEST/fonts" | wc -l) fonts)"
