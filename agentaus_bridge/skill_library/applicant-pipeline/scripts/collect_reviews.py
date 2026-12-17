#!/usr/bin/env python3
"""Check that every reviewer's Markdown review parses, and tabulate the scores.

    python3 collect_reviews.py <review.md> [<review.md> ...] [--criteria a,b,c] [--csv out.csv]

Each review must hold, as written by the brief in `references/reviewer-brief.md`:

    - requirements: 7/10 - one line of evidence
    ... one line per criterion ...
    TOTAL: 6.5/10
    VERDICT: shortlist            (shortlist, maybe or decline)
    FLAGS: none                   (or a short list: secrets in history, late commits, ...)

Prints one table row per review, sorted by total, then a `BROKEN <file>: <why>` line for each
review that is missing a criterion, a total, a verdict, or whose total is not the mean of
its scores (within 0.5). Exit 1 when any review is broken - send that reviewer back.
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import sys

DEFAULT_CRITERIA = ["requirements", "correctness", "code_quality", "tests", "docs",
                    "git_practice"]
SCORE = re.compile(r"^\s*[-*]\s*`?([a-z_ ]+?)`?\s*:\s*(\d+(?:\.\d+)?)\s*/\s*10\b", re.I | re.M)
TOTAL = re.compile(r"^\s*\**TOTAL\**\s*:\s*(\d+(?:\.\d+)?)\s*/\s*10\b", re.I | re.M)
VERDICT = re.compile(r"^\s*\**VERDICT\**\s*:\s*(shortlist|maybe|decline)\b", re.I | re.M)
FLAGS = re.compile(r"^\s*\**FLAGS\**\s*:\s*(.+)$", re.I | re.M)


def parse(text: str, criteria: list[str]) -> tuple[dict, list[str]]:
    scores = {m.group(1).strip().lower().replace(" ", "_"): float(m.group(2))
              for m in SCORE.finditer(text)}
    problems = [f"no score for {c}" for c in criteria if c not in scores]
    problems += [f"{c} = {v} is outside 0-10" for c, v in scores.items() if not 0 <= v <= 10]
    total = TOTAL.search(text)
    verdict = VERDICT.search(text)
    flags = FLAGS.search(text)
    if not total:
        problems.append("no TOTAL line")
    if not verdict:
        problems.append("no VERDICT line (shortlist, maybe or decline)")
    row = {"scores": {c: scores.get(c) for c in criteria},
           "total": float(total.group(1)) if total else None,
           "verdict": verdict.group(1).lower() if verdict else None,
           "flags": flags.group(1).strip() if flags else ""}
    have = [scores[c] for c in criteria if c in scores]
    if row["total"] is not None and len(have) == len(criteria):
        mean = sum(have) / len(have)
        if abs(mean - row["total"]) > 0.5:
            problems.append(f"TOTAL {row['total']} is not the mean of the scores ({mean:.1f})")
    return row, problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("reviews", nargs="+")
    parser.add_argument("--criteria", default=",".join(DEFAULT_CRITERIA))
    parser.add_argument("--csv", help="also write the table as CSV")
    args = parser.parse_args(argv)
    criteria = [c.strip().lower() for c in args.criteria.split(",") if c.strip()]

    rows, broken = [], []
    for path in args.reviews:
        name = os.path.splitext(os.path.basename(path))[0]
        try:
            with open(path, encoding="utf-8") as handle:
                row, problems = parse(handle.read(), criteria)
        except OSError as exc:
            broken.append(f"BROKEN {path}: {exc}")
            continue
        row["review"] = name
        rows.append(row)
        if problems:
            broken.append(f"BROKEN {path}: " + "; ".join(problems))

    rows.sort(key=lambda r: -(r["total"] if r["total"] is not None else -1))
    head = ["review", "total", "verdict"] + criteria + ["flags"]
    print("| " + " | ".join(head) + " |")
    print("|" + " --- |" * len(head))
    table = []
    for r in rows:
        cells = [r["review"], r["total"], r["verdict"]] + [r["scores"][c] for c in criteria] \
            + [r["flags"]]
        cells = ["" if c is None else str(c) for c in cells]
        table.append(cells)
        print("| " + " | ".join(cells) + " |")
    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(head)
            writer.writerows(table)
    for line in broken:
        print(line)
    print(f"REVIEWS {len(rows)}, BROKEN {len(broken)}")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
