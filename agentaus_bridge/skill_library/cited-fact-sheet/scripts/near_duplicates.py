#!/usr/bin/env python3
"""Find source texts that are near-copies of each other, such as reprinted press releases.

Usage:
    python3 near_duplicates.py SOURCES_DIR [--threshold 0.5] [--against FILE] [--json]

Compares the words of every pair of `.md` / `.txt` / `.html` files below SOURCES_DIR with
difflib's SequenceMatcher ratio (0 = nothing shared, 1 = identical), after the same
normalisation as verify_quotes.py and after dropping the header lines a saved source starts
with (`URL:`, `Title:`, `Fetched:` and similar). Pairs at or above the threshold are listed,
highest first; 0.7 or more is marked LIKELY REPRINT.

`--against FILE` compares every file with that one only - for example the company's own
press release - instead of every pair. Standard library only.
Exit status: 0 always when the arguments are valid (this is a report, not a gate), 2 usage error.
"""

from __future__ import annotations

import argparse
import difflib
import itertools
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from verify_quotes import load_sources, normalise  # noqa: E402

HEADER_RE = re.compile(r"^\s*[-*]?\s*\**(url|source|title|outlet|byline|author|date|published|"
                       r"fetched|captured|read on|saved)\**\s*:", re.I)
REPRINT = 0.7


def words(text: str) -> list[str]:
    body = [line for line in text.splitlines()[:15] if not HEADER_RE.match(line)]
    body += text.splitlines()[15:]
    return re.findall(r"[a-z0-9']+", normalise("\n".join(body)))


def ratio(a: list[str], b: list[str]) -> float:
    if not a or not b:
        return 0.0
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if matcher.real_quick_ratio() == 0 or matcher.quick_ratio() == 0:
        return 0.0
    return matcher.ratio()


def compare(texts: dict[str, str], threshold: float, against: str | None = None) -> list[dict]:
    tokens = {name: words(text) for name, text in texts.items()}
    if against:
        pairs = [(against, name) for name in tokens if name != against]
    else:
        pairs = list(itertools.combinations(sorted(tokens), 2))
    rows = []
    for a, b in pairs:
        score = ratio(tokens[a], tokens[b])
        if score >= threshold:
            rows.append({"a": a, "b": b, "ratio": round(score, 3),
                         "words_a": len(tokens[a]), "words_b": len(tokens[b]),
                         "likely_reprint": score >= REPRINT})
    return sorted(rows, key=lambda r: (-r["ratio"], r["a"], r["b"]))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("sources_dir")
    parser.add_argument("--threshold", type=float, default=0.5)
    parser.add_argument("--against", help="compare every file with this one only")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if not os.path.isdir(args.sources_dir):
        print("usage: near_duplicates.py SOURCES_DIR", file=sys.stderr)
        return 2
    texts = load_sources(args.sources_dir)
    against = None
    if args.against:
        against = os.path.relpath(os.path.abspath(args.against), os.path.abspath(args.sources_dir))
        against = against.replace(os.sep, "/")
        if against not in texts:
            with open(args.against, encoding="utf-8", errors="replace") as handle:
                texts[against] = handle.read()
    rows = compare(texts, args.threshold, against)
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    print(f"{len(texts)} source files; pairs with ratio >= {args.threshold}: {len(rows)}")
    for r in rows:
        mark = "  LIKELY REPRINT" if r["likely_reprint"] else ""
        print(f"{r['ratio']:.2f}  {r['a']} ({r['words_a']} words)  ~  "
              f"{r['b']} ({r['words_b']} words){mark}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
