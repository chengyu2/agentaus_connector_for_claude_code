#!/usr/bin/env python3
"""Report which fonts an HTML page actually renders with, in headless Chrome.

Chrome never says when a font is missing: text silently falls back to another face and the
graphic looks almost right. This loads a copy of the page (with a `<base>` pointing at the
original folder, so relative font paths still work) plus a small script that waits for
`document.fonts.ready`, then prints one line per font:

    FONT OK <family> <weight>        embedded with @font-face and loaded
    FONT SYSTEM <family>             not embedded; installed on this machine only
    FONT MISSING <family>            not available at all: the text used a fallback font
    FACE ERROR <family> <weight>     an @font-face file failed to load (path or format)
    WEIGHT FAKED <family> <weight>   no face of that weight: the browser synthesised it

    python3 font_report.py <page.html>        (CHROME=/path overrides the Chrome binary)

Exit status 1 when any MISSING, FACE ERROR or WEIGHT FAKED line was printed. The original
HTML file is never changed; Chrome runs with a throwaway profile.
"""

from __future__ import annotations

import html as htmllib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

GENERIC = {"serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "emoji",
           "math", "fangsong", "-apple-system", "blinkmacsystemfont", "ui-serif",
           "ui-sans-serif", "ui-monospace", "ui-rounded", "inherit", "initial"}

PROBE = r"""<script>
(async () => {
  await document.fonts.ready;
  const faces = [];
  document.fonts.forEach(f => faces.push({family: f.family.replace(/["']/g, ''),
    weight: String(f.weight), style: f.style, status: f.status}));
  const canvas = document.createElement('canvas').getContext('2d');
  const sample = 'mmmmmmmmmlli1WQ@#ag';
  const available = fam => ['monospace', 'serif'].some(base => {
    canvas.font = '72px ' + base; const a = canvas.measureText(sample).width;
    canvas.font = '72px "' + fam + '", ' + base; const b = canvas.measureText(sample).width;
    return a !== b; });
  const used = {};
  for (const el of document.querySelectorAll('body *')) {
    if (el.id === '__font_report__' || ['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE'].includes(el.tagName)) continue;
    const text = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
    if (!text) continue;
    const cs = getComputedStyle(el);
    const family = cs.fontFamily.split(',')[0].trim().replace(/["']/g, '');
    const key = family + '|' + cs.fontWeight + '|' + cs.fontStyle;
    if (!used[key]) used[key] = {family, weight: cs.fontWeight, style: cs.fontStyle,
                                 count: 0, available: available(family)};
    used[key].count += 1;
  }
  const pre = document.createElement('pre');
  pre.id = '__font_report__';
  pre.textContent = JSON.stringify({faces, used: Object.values(used)});
  document.body.appendChild(pre);
})();
</script>"""


def find_chrome() -> str | None:
    env = os.environ.get("CHROME")
    if env and os.path.exists(env):
        return env
    for path in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                 "/Applications/Chromium.app/Contents/MacOS/Chromium"):
        if os.path.exists(path):
            return path
    return shutil.which("google-chrome") or shutil.which("chromium")


def probed_copy(source: str, base_dir: str) -> str:
    """The page with a <base> for its folder and the probe script before </body>."""
    base = f'<base href="file://{base_dir.rstrip("/")}/">'
    text = source
    head = re.search(r"<head[^>]*>", text, re.I)
    text = (text[:head.end()] + base + text[head.end():]) if head else base + text
    end = text.lower().rfind("</body>")
    return (text[:end] + PROBE + text[end:]) if end >= 0 else text + PROBE


def weight_matches(face_weight: str, weight: str) -> bool:
    try:
        w = float(weight)
        parts = [float(p) for p in face_weight.split()]
    except ValueError:
        return face_weight == weight
    return parts[0] <= w <= parts[-1]


def classify(data: dict) -> list[str]:
    lines, faces = [], data.get("faces", [])
    for face in faces:
        if face.get("status") == "error":
            lines.append(f"FACE ERROR {face['family']} {face['weight']} "
                         "(the @font-face file did not load: check its path and format)")
    for use in sorted(data.get("used", []), key=lambda u: -u.get("count", 0)):
        family, weight = use["family"], use["weight"]
        if family.lower() in GENERIC:
            lines.append(f"FONT GENERIC {family} {weight} ({use['count']} elements; "
                         "the look depends on the machine)")
            continue
        own = [f for f in faces if f["family"].lower() == family.lower()]
        loaded = [f for f in own if f.get("status") == "loaded"]
        if loaded:
            if any(weight_matches(f["weight"], weight) for f in loaded):
                lines.append(f"FONT OK {family} {weight} ({use['count']} elements)")
            else:
                have = ", ".join(sorted({f["weight"] for f in loaded}))
                lines.append(f"WEIGHT FAKED {family} {weight} (embedded weights: {have}; "
                             "add an @font-face for this weight)")
        elif use.get("available"):
            lines.append(f"FONT SYSTEM {family} {weight} ({use['count']} elements; installed "
                         "here, not embedded - embed it with @font-face)")
        else:
            lines.append(f"FONT MISSING {family} {weight} ({use['count']} elements fell back "
                         "to another font)")
    return lines


def run(path: str, chrome: str) -> dict:
    path = os.path.abspath(path)
    with open(path, encoding="utf-8", errors="replace") as handle:
        source = handle.read()
    with tempfile.TemporaryDirectory() as work:
        page = os.path.join(work, "probe.html")
        with open(page, "w", encoding="utf-8") as handle:
            handle.write(probed_copy(source, os.path.dirname(path)))
        cmd = [chrome, "--headless=new", "--disable-gpu", "--no-first-run",
               "--no-default-browser-check", f"--user-data-dir={work}/profile",
               "--allow-file-access-from-files", "--virtual-time-budget=10000",
               "--dump-dom", f"file://{page}"]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=120).stdout
    match = re.search(r'<pre id="__font_report__">(.*?)</pre>', out, re.S)
    if not match:
        raise RuntimeError("the probe did not run (is JavaScript blocked, or no <body>?)")
    return json.loads(htmllib.unescape(match.group(1)))


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: font_report.py <page.html>", file=sys.stderr)
        return 2
    chrome = find_chrome()
    if not chrome:
        print("NEED Chrome or Chromium (or set CHROME=/path)", file=sys.stderr)
        return 2
    try:
        lines = classify(run(argv[0], chrome))
    except (RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        print(f"FONT REPORT FAILED: {exc}", file=sys.stderr)
        return 2
    print("\n".join(lines) or "NO TEXT found")
    bad = any(line.startswith(("FONT MISSING", "FACE ERROR", "WEIGHT FAKED")) for line in lines)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
