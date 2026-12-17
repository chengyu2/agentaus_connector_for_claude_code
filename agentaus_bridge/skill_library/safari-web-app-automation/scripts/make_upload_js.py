#!/usr/bin/env python3
"""Turn a local file into JavaScript files that attach it to a web page's file input.

Usage:
    python3 make_upload_js.py FILE CSS_SELECTOR [--target input|captured|drop]
                              [--mime TYPE] [--name NAME] [--append] [--chunk-mb 3]
                              [--out-dir DIR]

Prints the paths of the generated files, one per line, in the order to run them with
`sjs.sh <url-substring> <path>`: one or more `NN-chunk.js` (the file as base64, at most
--chunk-mb MB each, because one huge string hangs Safari) and a final `NN-attach.js`.
Every file is a function body for sjs.sh. Run all of them in the same tab, in order.

Targets:
    input     (default) the `input[type=file]` matched by CSS_SELECTOR
    captured  the input the site created on click, kept by `capture_file_input.js`
              (CSS_SELECTOR is ignored; pass -)
    drop      dispatch dragenter/dragover/drop with the file on the element CSS_SELECTOR

The attach step builds a `File`, puts it in a `DataTransfer`, sets `input.files`, dispatches
`input` and `change`, and returns {target, name, size, files_on_input}. Standard library only.
"""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import sys
import tempfile
import uuid

CHUNK_JS = """var ID = %(id)s, INDEX = %(index)d, TOTAL = %(total)d;
var s = window.__sjsUpload;
if (!s || s.id !== ID) { s = window.__sjsUpload = { id: ID, parts: [] }; }
s.parts[INDEX] = %(data)s;
var got = 0;
for (var i = 0; i < TOTAL; i++) if (typeof s.parts[i] === "string") got++;
return { chunk: INDEX + 1, of: TOTAL, received: got };
"""

ATTACH_JS = """var ID = %(id)s, TOTAL = %(total)d, NAME = %(name)s, MIME = %(mime)s, SIZE = %(size)d;
var TARGET = %(target)s, SELECTOR = %(selector)s, APPEND = %(append)s;
var s = window.__sjsUpload;
if (!s || s.id !== ID) throw new Error("no upload chunks in this tab: run the NN-chunk.js files first, in this same tab");
var missing = [];
for (var i = 0; i < TOTAL; i++) if (typeof s.parts[i] !== "string") missing.push(i + 1);
if (missing.length) throw new Error("missing chunk(s): " + missing.join(", "));
var arrays = s.parts.map(function (b64) {
  var bin = atob(b64), bytes = new Uint8Array(bin.length);
  for (var j = 0; j < bin.length; j++) bytes[j] = bin.charCodeAt(j);
  return bytes;
});
var file = new File(arrays, NAME, { type: MIME, lastModified: Date.now() });
if (file.size !== SIZE) throw new Error("rebuilt file is " + file.size + " bytes, expected " + SIZE);
var dt = new DataTransfer();
if (TARGET === "drop") {
  var zone = document.querySelector(SELECTOR);
  if (!zone) throw new Error("no element matches " + SELECTOR);
  dt.items.add(file);
  ["dragenter", "dragover", "drop"].forEach(function (type) {
    zone.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt }));
  });
  delete window.__sjsUpload;
  return { target: "drop", name: NAME, size: SIZE, dispatched: true };
}
var input = TARGET === "captured" ? window.__capturedFileInput : document.querySelector(SELECTOR);
if (!input) throw new Error(TARGET === "captured"
  ? "no captured input: run capture_file_input.js, click the site's upload button, then run this again"
  : "no element matches " + SELECTOR);
if (input.tagName !== "INPUT" || input.type !== "file")
  throw new Error("the element is " + input.tagName.toLowerCase() + "[type=" + input.type + "], not input[type=file]");
if (APPEND && input.multiple) for (var k = 0; k < input.files.length; k++) dt.items.add(input.files[k]);
dt.items.add(file);
input.files = dt.files;
input.dispatchEvent(new Event("input", { bubbles: true }));
input.dispatchEvent(new Event("change", { bubbles: true }));
if (TARGET === "captured" && window.__restoreFileInputClick) window.__restoreFileInputClick();
delete window.__sjsUpload;
return { target: TARGET, name: NAME, size: SIZE, files_on_input: input.files.length };
"""


def chunk_strings(data: bytes, chunk_mb: float) -> list[str]:
    """Base64 of `data`, split into pieces each a multiple of 4 characters long, so each
    piece decodes on its own."""
    encoded = base64.b64encode(data).decode("ascii")
    size = max(4, int(chunk_mb * 1024 * 1024) // 4 * 4)
    return [encoded[i:i + size] for i in range(0, len(encoded), size)] or [""]


def build(path: str, selector: str, target: str = "input", mime: str | None = None,
          name: str | None = None, append: bool = False, chunk_mb: float = 3.0) -> list[str]:
    """The JavaScript sources, in run order: the chunks, then the attach step."""
    with open(path, "rb") as handle:
        data = handle.read()
    name = name or os.path.basename(path)
    mime = mime or mimetypes.guess_type(name)[0] or "application/octet-stream"
    upload_id = uuid.uuid4().hex
    parts = chunk_strings(data, chunk_mb)
    sources = [CHUNK_JS % {"id": json.dumps(upload_id), "index": i, "total": len(parts),
                           "data": json.dumps(part)} for i, part in enumerate(parts)]
    sources.append(ATTACH_JS % {
        "id": json.dumps(upload_id), "total": len(parts), "name": json.dumps(name),
        "mime": json.dumps(mime), "size": len(data), "target": json.dumps(target),
        "selector": json.dumps(selector), "append": "true" if append else "false"})
    return sources


def write(sources: list[str], out_dir: str) -> list[str]:
    os.makedirs(out_dir, mode=0o700, exist_ok=True)
    width = max(2, len(str(len(sources))))
    paths = []
    for i, source in enumerate(sources, 1):
        kind = "attach" if i == len(sources) else "chunk"
        path = os.path.join(out_dir, f"{i:0{width}d}-{kind}.js")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(source)
        paths.append(path)
    return paths


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Make sjs.sh JavaScript that attaches a file "
                                                 "to a page's file input.")
    parser.add_argument("file")
    parser.add_argument("selector", help="CSS selector of the input (or drop zone); - for captured")
    parser.add_argument("--target", choices=("input", "captured", "drop"), default="input")
    parser.add_argument("--mime", help="MIME type (default: guessed from the name)")
    parser.add_argument("--name", help="file name the site sees (default: the file's own)")
    parser.add_argument("--append", action="store_true",
                        help="keep files already on a multiple input")
    parser.add_argument("--chunk-mb", type=float, default=3.0,
                        help="base64 MB per chunk file (default 3; 3 MB is known to work)")
    parser.add_argument("--out-dir", help="where to write the .js files (default: a new temp dir)")
    args = parser.parse_args(argv)
    if not os.path.isfile(args.file):
        print(f"make_upload_js: no such file: {args.file}", file=sys.stderr)
        return 2
    if args.target != "captured" and args.selector in ("", "-"):
        print("make_upload_js: give the CSS selector of the input or drop zone", file=sys.stderr)
        return 2
    out_dir = args.out_dir or tempfile.mkdtemp(prefix="upload-js-")
    sources = build(args.file, args.selector, args.target, args.mime, args.name, args.append,
                    args.chunk_mb)
    for path in write(sources, out_dir):
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
