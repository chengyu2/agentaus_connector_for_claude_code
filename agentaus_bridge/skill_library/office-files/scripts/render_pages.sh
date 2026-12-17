#!/bin/bash
# Render every page of an office file or PDF to PNG, so the layout can be looked at.
#
#   render_pages.sh <file> <outdir> [dpi]
#
# - .docx/.xlsx/.pptx/.odt/.doc/... are converted to PDF with LibreOffice first
#   (a throwaway profile, so a LibreOffice window the user has open is not disturbed).
# - Pages are written as <outdir>/page-1.png, page-2.png, ... (dpi defaults to 80).
# - Prints: PDF <path>, PAGES <n>, one PNG <path> per page, then the fonts the document
#   asks for, the fonts that were actually embedded, and any MISSING font (silently
#   replaced by LibreOffice - the layout you see is not the one the reader will see).
# - Never modifies <file>. Exit 1 on a failed conversion or render.
set -euo pipefail

if [ "$#" -lt 2 ]; then
  echo "usage: render_pages.sh <file> <outdir> [dpi]" >&2
  exit 2
fi
src=$1
out=$2
dpi=${3:-80}
[ -f "$src" ] || { echo "NO FILE $src" >&2; exit 1; }
command -v pdftoppm >/dev/null || { echo "NEED pdftoppm (brew install poppler)" >&2; exit 1; }

mkdir -p "$out"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

name=$(basename "$src")
stem=${name%.*}
ext=$(printf '%s' "${name##*.}" | tr '[:upper:]' '[:lower:]')

if [ "$ext" = "pdf" ]; then
  pdf="$out/$stem.pdf"
  cp "$src" "$pdf"
else
  soffice=$(command -v soffice || true)
  [ -n "$soffice" ] || soffice=/Applications/LibreOffice.app/Contents/MacOS/soffice
  [ -x "$soffice" ] || { echo "NEED LibreOffice (soffice)" >&2; exit 1; }
  # Copy first: the original may be open (and locked) in Word.
  cp "$src" "$work/$name"
  "$soffice" -env:UserInstallation="file://$work/profile" --headless --norestore \
    --convert-to pdf --outdir "$work/pdf" "$work/$name" >"$work/soffice.log" 2>&1 || true
  [ -f "$work/pdf/$stem.pdf" ] || { echo "CONVERSION FAILED" >&2; cat "$work/soffice.log" >&2; exit 1; }
  pdf="$out/$stem.pdf"
  cp "$work/pdf/$stem.pdf" "$pdf"
fi
echo "PDF $pdf"

rm -f "$out"/page-*.png
pdftoppm -png -r "$dpi" "$pdf" "$out/page"
# pdftoppm pads page numbers by the page count (page-01.png); strip the padding.
for f in "$out"/page-*.png; do
  n=${f##*/page-}
  n=${n%.png}
  m=$((10#$n))
  [ "$n" = "$m" ] || mv "$f" "$out/page-$m.png"
done
pages=$(ls "$out"/page-*.png | wc -l | tr -d ' ')
echo "PAGES $pages"
ls "$out"/page-*.png | sort -t- -k2 -n | sed 's/^/PNG /'

python3 -I - "$src" "$pdf" <<'PY'
import re, subprocess, sys, zipfile

src, pdf = sys.argv[1], sys.argv[2]
asked = set()
patterns = {
    "word/": [rb'w:ascii="([^"]+)"', rb'w:hAnsi="([^"]+)"'],
    "ppt/": [rb'<a:latin typeface="([^"]+)"'],
    "xl/": [rb'<name val="([^"]+)"'],
}
try:
    with zipfile.ZipFile(src) as z:
        for item in z.namelist():
            if not item.endswith(".xml"):
                continue
            for prefix, pats in patterns.items():
                if item.startswith(prefix):
                    data = z.read(item)
                    for p in pats:
                        asked.update(m.decode("utf-8", "replace") for m in re.findall(p, data))
except (zipfile.BadZipFile, FileNotFoundError, IsADirectoryError):
    pass
asked = {a for a in asked if a and not a.startswith("+")}  # +mj-lt etc. are theme slots

try:
    listing = subprocess.run(["pdffonts", pdf], capture_output=True, text=True).stdout
except FileNotFoundError:
    listing = ""
rendered = set()
for line in listing.splitlines()[2:]:
    if line.strip():
        rendered.add(line.split()[0].split("+", 1)[-1])

def key(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())

rkeys = [key(r) for r in rendered]
missing = sorted(a for a in asked if not any(r.startswith(key(a)) for r in rkeys))
print("FONTS ASKED " + (", ".join(sorted(asked)) or "(none found)"))
print("FONTS EMBEDDED " + (", ".join(sorted(rendered)) or "(pdffonts not available)"))
for m in missing:
    print(f"MISSING FONT {m} (replaced by another font: check line breaks and page count)")
PY
