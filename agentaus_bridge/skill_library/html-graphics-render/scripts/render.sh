#!/bin/bash
# Render an HTML file to a PNG of an exact size with headless Chrome, then report fonts.
#
#   render.sh <html> <png> <width> <height> [scale]
#
# - <width> x <height> is the CSS size of the page; the PNG is that times [scale]
#   (default 1; use 2 for a sharper image at the same layout).
# - TRANSPARENT=1 render.sh ... keeps the background transparent (caption frames, overlays);
#   the page's html and body must have no background colour.
# - Runs Chrome with a throwaway --user-data-dir: never the user's profile, never their tabs.
# - Checks the PNG has exactly the expected pixel size (prints SIZE OK or SIZE WRONG).
# - Then runs font_report.py: which fonts actually rendered, and which silently fell back.
# Exit 1 when Chrome is missing, no PNG was written, or the size is wrong; exit 3 when the
# PNG is fine but a font is missing, failed to load or had its weight faked.
set -euo pipefail

if [ "$#" -lt 4 ]; then
  echo "usage: render.sh <html> <png> <width> <height> [scale]" >&2
  exit 2
fi
html=$1; png=$2; w=$3; h=$4; scale=${5:-1}
here=$(cd "$(dirname "$0")" && pwd)

chrome=${CHROME:-}
if [ -z "$chrome" ]; then
  for c in "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
           "/Applications/Chromium.app/Contents/MacOS/Chromium" \
           "$(command -v google-chrome || true)" "$(command -v chromium || true)"; do
    if [ -n "$c" ] && [ -x "$c" ]; then chrome=$c; break; fi
  done
fi
[ -n "$chrome" ] || { echo "NEED Chrome or Chromium (or set CHROME=/path)" >&2; exit 1; }
[ -f "$html" ] || { echo "NO FILE $html" >&2; exit 1; }

abs_html="$(cd "$(dirname "$html")" && pwd)/$(basename "$html")"
mkdir -p "$(dirname "$png")"
abs_png="$(cd "$(dirname "$png")" && pwd)/$(basename "$png")"
background=()
[ "${TRANSPARENT:-0}" = "1" ] && background=(--default-background-color=00000000)
profile=$(mktemp -d)
trap 'rm -rf "$profile"' EXIT
rm -f "$abs_png"

"$chrome" --headless=new --disable-gpu --hide-scrollbars --no-first-run \
  --no-default-browser-check --user-data-dir="$profile" \
  --force-device-scale-factor="$scale" --window-size="$w,$h" \
  --virtual-time-budget=10000 ${background[@]+"${background[@]}"} --screenshot="$abs_png" "file://$abs_html" >/dev/null 2>&1 || true

[ -s "$abs_png" ] || { echo "NO PNG written" >&2; exit 1; }
echo "PNG $abs_png"

python3 -I - "$abs_png" "$w" "$h" "$scale" <<'PY'
import struct, sys
path, w, h, scale = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4])
with open(path, "rb") as f:
    head = f.read(24)
pw, ph = struct.unpack(">II", head[16:24])
want = (round(w * scale), round(h * scale))
if (pw, ph) == want:
    print(f"SIZE OK {pw}x{ph}")
else:
    print(f"SIZE WRONG {pw}x{ph}, expected {want[0]}x{want[1]}")
    sys.exit(1)
PY

status=0
CHROME="$chrome" python3 -I "$here/font_report.py" "$abs_html" || status=$?
[ "$status" -eq 1 ] && exit 3
exit 0
