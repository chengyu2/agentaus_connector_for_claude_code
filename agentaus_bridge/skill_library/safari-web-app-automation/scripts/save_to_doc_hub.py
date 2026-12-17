#!/usr/bin/env python3
"""Save long text (a page's innerText, a thread, a draft log) as Markdown in the Doc Hub
pages folder, so later turns and helpers can search it with `agentaus_doc_hub` scope `pages`.

Usage:
    python3 save_to_doc_hub.py --topic TOPIC --title TITLE [--url URL] [--source TEXT] [FILE|-]

Reads FILE, or stdin when FILE is - or missing. Writes
`<AGENTAUS_DOC_HUB_DIR or ~/.agentaus-bridge/doc-hub>/pages/<topic>/<UTC stamp>-<title slug>.md`
(directory 0700, file 0600) and prints its path. Refuses (exit 6) text that looks like a
secret: a private key block, a cloud or API key, a bearer token, or a card number.
Exit status: 0 saved, 2 usage or empty input, 6 refused.
"""

from __future__ import annotations

import argparse
import datetime
import os
import re
import sys

DEFAULT_DOC_HUB_DIR = "~/.agentaus-bridge/doc-hub"

SECRET_PATTERNS = [
    ("a private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("an AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("an API key", re.compile(r"\b(?:sk|rk|pk)-(?:[a-z]+-)?[A-Za-z0-9_\-]{24,}")),
    ("a GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}")),
    ("a Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}")),
    ("a bearer token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9\-._~+/]{30,}=*")),
]
CARD_RE = re.compile(r"(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])")


def doc_hub_dir() -> str:
    return os.path.expanduser(os.environ.get("AGENTAUS_DOC_HUB_DIR") or DEFAULT_DOC_HUB_DIR)


def slugify(text: str, limit: int = 60) -> str:
    return "-".join(re.findall(r"[a-z0-9]+", (text or "").lower()))[:limit].strip("-") or "note"


def _luhn(digits: str) -> bool:
    total, double = 0, False
    for ch in reversed(digits):
        n = int(ch)
        if double:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
        double = not double
    return total % 10 == 0


def secret_reason(text: str) -> str | None:
    """What secret-like thing `text` holds, or None."""
    for label, pattern in SECRET_PATTERNS:
        if pattern.search(text):
            return label
    for match in CARD_RE.finditer(text):
        digits = re.sub(r"\D", "", match.group())
        if 13 <= len(digits) <= 19 and _luhn(digits):
            return "a card number"
    return None


def document(text: str, title: str, url: str | None, source: str | None,
             now: datetime.datetime) -> str:
    head = [f"# {title}", ""]
    if url:
        head.append(f"- URL: {url}")
    head.append(f"- Captured: {now.strftime('%Y-%m-%dT%H:%M:%SZ')}")
    if source:
        head.append(f"- Source: {source}")
    return "\n".join(head) + "\n\n" + text.rstrip() + "\n"


def save(text: str, topic: str, title: str, url: str | None = None, source: str | None = None,
         directory: str | None = None, now: datetime.datetime | None = None) -> str:
    now = now or datetime.datetime.now(datetime.timezone.utc)
    folder = os.path.join(directory or doc_hub_dir(), "pages", slugify(topic))
    os.makedirs(folder, mode=0o700, exist_ok=True)
    base = os.path.join(folder, f"{now.strftime('%Y%m%dT%H%M%SZ')}-{slugify(title)}")
    path, n = base + ".md", 2
    while os.path.exists(path):
        path, n = f"{base}-{n}.md", n + 1
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(document(text, title, url, source, now))
    return path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Save text as Markdown in the Doc Hub pages folder.")
    parser.add_argument("--topic", required=True, help="folder under pages/, for example site-audit-example-com")
    parser.add_argument("--title", required=True)
    parser.add_argument("--url")
    parser.add_argument("--source", help="where the text came from, for example 'Safari tab innerText'")
    parser.add_argument("file", nargs="?", default="-")
    args = parser.parse_args(argv)
    if args.file == "-":
        text = sys.stdin.read()
    else:
        with open(args.file, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    if not text.strip():
        print("save_to_doc_hub: nothing to save (empty input)", file=sys.stderr)
        return 2
    reason = secret_reason(text)
    if reason:
        print(f"save_to_doc_hub: refused - the text looks like it contains {reason}. "
              f"Remove it and save again; Doc Hub must never hold secrets.", file=sys.stderr)
        return 6
    print(save(text, args.topic, args.title, args.url, args.source))
    return 0


if __name__ == "__main__":
    sys.exit(main())
