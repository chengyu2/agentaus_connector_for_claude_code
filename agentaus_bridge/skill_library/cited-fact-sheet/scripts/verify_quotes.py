#!/usr/bin/env python3
"""Check that every quote in a fact sheet appears, word for word, in the source it cites.

Usage:
    python3 verify_quotes.py FACTS.md SOURCES_DIR [--json]

FACTS.md holds facts in this shape (one per item; the id is F followed by digits):

    - F1. The company was founded in 2015. [CLAIM]
      source: 03-trade-news.md
      quote: "founded in 2015 by two former engineers who had worked together"

`source:` is a file name under SOURCES_DIR (a relative path, a bare file name found anywhere
below it, or a URL that appears in exactly one source file's text). A fact may carry several
`quote:` lines; each is checked.

Both the quote and the source text are normalised before matching: Unicode NFKC, every
quote mark (straight or curly, single or double) removed, every dash to '-', ellipsis to '...', Markdown links to their text,
emphasis marks and backticks removed, whitespace collapsed, case folded.

For each quote the report says PASS, FAIL (with the closest passage in the cited source and
any other source that does contain it), or MISSING (no source or no quote). Quotes shorter
than 8 or longer than 40 words get a WARN. Standard library only.
Exit status: 0 every quote matched, 1 at least one FAIL or MISSING, 2 usage error.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import sys
import unicodedata

FACT_RE = re.compile(r"^\s*(?:[-*+]\s+|#{1,6}\s+)?\**(F\d+)\**\s*[.:)\-]?\s*(.*)$")
FIELD_RE = re.compile(r"^\s*(?:[-*+]\s+)?\**(source|quote)\**\s*:\s*(.*)$", re.I)
LINK_RE = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
# Quote marks are dropped (nesting turns "..." into '...'); dashes, ellipses and odd spaces unified.
TRANSLATE = str.maketrans({
    "\u2018": "", "\u2019": "", "\u201a": "", "\u201b": "", "\u2032": "", "'": "",
    "\u201c": "", "\u201d": "", "\u201e": "", "\u201f": "", "\u2033": "", '"': "",
    "\u00ab": "", "\u00bb": "", "`": "",
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-",
    "\u2015": "-", "\u2212": "-", "\ufe58": "-", "\ufe63": "-", "\uff0d": "-",
    "\u2026": "...", "\u00a0": " ", "\u202f": " ", "\u2009": " ", "\u200b": "",
    "*": "", "_": " ",
})
SOURCE_SUFFIXES = (".md", ".txt", ".markdown", ".html", ".htm")
MIN_WORDS, MAX_WORDS = 8, 40


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    text = LINK_RE.sub(r"\1", text)
    text = text.translate(TRANSLATE)
    text = re.sub(r"\s*-\s*", " - ", text)  # "word-word", "word - word" and "word -word" alike
    return " ".join(text.split()).casefold()


def strip_quote(value: str) -> str:
    value = value.strip()
    pairs = {'"': '"', "'": "'", "\u201c": "\u201d", "\u2018": "\u2019", "\u00ab": "\u00bb"}
    if len(value) >= 2 and pairs.get(value[0]) == value[-1]:
        value = value[1:-1]
    return value.strip()


def parse_facts(text: str) -> list[dict]:
    """[{id, text, sources: [..], quotes: [..], line}] in file order."""
    facts: list[dict] = []
    current = None
    in_fence = False
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        field = FIELD_RE.match(line)
        if field and current is not None:
            key, value = field.group(1).lower(), field.group(2).strip()
            if value:
                current["sources" if key == "source" else "quotes"].append(
                    value if key == "source" else strip_quote(value))
            continue
        fact = FACT_RE.match(line)
        if fact:
            current = {"id": fact.group(1), "text": fact.group(2).strip(), "sources": [],
                       "quotes": [], "line": number}
            facts.append(current)
    return facts


def load_sources(directory: str) -> dict[str, str]:
    """{path relative to directory: raw text} for every text file below it."""
    found: dict[str, str] = {}
    for here, dirs, names in os.walk(directory):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(names):
            if name.lower().endswith(SOURCE_SUFFIXES):
                full = os.path.join(here, name)
                with open(full, encoding="utf-8", errors="replace") as handle:
                    found[os.path.relpath(full, directory).replace(os.sep, "/")] = handle.read()
    return found


def resolve(source: str, sources: dict[str, str]) -> str | None:
    """The key in `sources` that `source` names, or None."""
    source = source.strip().strip("<>`").strip()
    if source in sources:
        return source
    base = os.path.basename(source)
    named = [key for key in sources if os.path.basename(key) == base]
    if len(named) == 1:
        return named[0]
    if re.match(r"https?://", source):
        holders = [key for key, text in sources.items() if source in text]
        if len(holders) == 1:
            return holders[0]
    return None


def closest(quote: str, text: str, width: int = 160) -> str:
    """The passage of `text` (normalised) that shares the longest run with `quote`."""
    if not text:
        return ""
    matcher = difflib.SequenceMatcher(None, text, quote, autojunk=False)
    block = matcher.find_longest_match(0, len(text), 0, len(quote))
    start = max(0, block.a - block.b - 20)
    return text[start:start + max(width, len(quote) + 40)].strip()


def check(facts: list[dict], sources: dict[str, str]) -> list[dict]:
    normal = {key: normalise(text) for key, text in sources.items()}
    results = []
    for fact in facts:
        base = {"id": fact["id"], "line": fact["line"]}
        if not fact["sources"] or not fact["quotes"]:
            missing = "source" if not fact["sources"] else "quote"
            results.append({**base, "status": "MISSING", "detail": f"no {missing}: line"})
            continue
        keys = [resolve(s, sources) for s in fact["sources"]]
        unknown = [s for s, k in zip(fact["sources"], keys) if k is None]
        for quote in fact["quotes"]:
            wanted = normalise(quote)
            words = len(wanted.replace(" - ", "-").split())
            entry = {**base, "quote": quote, "source": ", ".join(fact["sources"]),
                     "words": words, "warn": ""}
            if not (MIN_WORDS <= words <= MAX_WORDS):
                entry["warn"] = f"quote is {words} words; aim for {MIN_WORDS}-{MAX_WORDS}"
            if unknown:
                entry.update(status="FAIL", detail="source file not found: " + ", ".join(unknown))
            elif any(wanted in normal[k] for k in keys):
                entry.update(status="PASS", detail="")
            else:
                elsewhere = [k for k, t in normal.items() if k not in keys and wanted in t]
                detail = "not in the cited source"
                if elsewhere:
                    detail += "; found instead in " + ", ".join(elsewhere)
                entry.update(status="FAIL", detail=detail,
                             closest=closest(wanted, normal[keys[0]]))
            results.append(entry)
    return results


def report(results: list[dict]) -> str:
    lines = []
    for r in results:
        head = f"{r['status']:<7} {r['id']} (line {r['line']})"
        if r["status"] == "MISSING":
            lines.append(f"{head}: {r['detail']}")
            continue
        lines.append(f"{head} [{r['source']}]" + (f": {r['detail']}" if r["detail"] else ""))
        if r.get("closest"):
            lines.append(f"        closest passage: \"{r['closest']}\"")
        if r.get("warn"):
            lines.append(f"        WARN {r['warn']}")
    passed = sum(r["status"] == "PASS" for r in results)
    lines.append(f"\n{passed}/{len(results)} quotes matched")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("facts")
    parser.add_argument("sources_dir")
    parser.add_argument("--json", action="store_true", help="print results as JSON")
    args = parser.parse_args(argv)
    if not os.path.isfile(args.facts) or not os.path.isdir(args.sources_dir):
        print("usage: verify_quotes.py FACTS.md SOURCES_DIR", file=sys.stderr)
        return 2
    with open(args.facts, encoding="utf-8") as handle:
        facts = parse_facts(handle.read())
    if not facts:
        print("no facts found: each fact starts with an id like 'F1.'", file=sys.stderr)
        return 2
    results = check(facts, load_sources(args.sources_dir))
    print(json.dumps(results, indent=2) if args.json else report(results))
    return 0 if all(r["status"] == "PASS" for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
