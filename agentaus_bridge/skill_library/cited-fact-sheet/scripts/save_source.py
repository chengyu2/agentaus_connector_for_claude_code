#!/usr/bin/env python3
"""Save the readable text of a web page (or a saved .html file) as Markdown for quoting.

Usage:
    python3 save_source.py URL_OR_HTML_FILE --topic TOPIC --name NN-OUTLET [--out-dir DIR]

Writes `<doc hub dir>/pages/<TOPIC>/sources/<NAME>.md` (mode 0600), where the doc hub dir is
`$AGENTAUS_DOC_HUB_DIR` or `~/.agentaus-bridge/doc-hub`; the bridge syncs that folder into
Doc Hub. `--out-dir` writes to DIR instead. The file starts with `URL:`, `Title:` and
`Fetched:` lines, then the page text with headings and list items kept.

Dropped on purpose: scripts, styles, navigation, footers, asides, forms, and any element
whose id or class names comments, share buttons, cookie banners, ads or the site masthead,
so reader comments do not end up quoted as the article. Text is kept verbatim otherwise - this is what quotes are checked
against, so it is not summarised.

Prints the saved path and the word count. Exit status: 0 saved, 2 usage or fetch error,
3 saved but under 150 words (the page probably needs JavaScript: use chrome-cdp-dom's
page_map.py), 4 the URL is not HTML or text (a PDF: use the read-documents skill).
Standard library only.
"""

from __future__ import annotations

import argparse
import datetime
import html.parser
import os
import re
import sys
import urllib.request

DEFAULT_DOC_HUB_DIR = os.path.join("~", ".agentaus-bridge", "doc-hub")
SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "nav", "footer", "aside",
             "form", "iframe", "button", "select"}
SKIP_ATTR_RE = re.compile(r"(?:^|[\s_-])(?:comments?|disqus|share|sharing|social|newsletter|"
                          r"related|cookie|consent|advert|ads?|promo|site-header|masthead)"
                          r"(?:$|[\s_-])", re.I)
BLOCK_TAGS = {"p", "div", "section", "article", "main", "br", "tr", "table", "blockquote",
              "figcaption", "dd", "dt", "pre", "hr"}
VOID_TAGS = {"br", "hr", "img", "input", "meta", "link", "source", "wbr", "area", "col",
             "embed", "param", "track", "base"}
SHORT_WORDS = 150


class _Text(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip: list[list] = []      # [tag, depth] of the element being skipped
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if self.skip:
            if tag == self.skip[-1][0] and tag not in VOID_TAGS:
                self.skip[-1][1] += 1
            return
        marker = " ".join(v or "" for k, v in attrs if k in ("id", "class", "role"))
        if tag in SKIP_TAGS or (tag not in VOID_TAGS and SKIP_ATTR_RE.search(marker)):
            if tag not in VOID_TAGS:
                self.skip.append([tag, 1])
            return
        if tag == "title":
            self._in_title = True
        elif re.fullmatch(r"h[1-6]", tag):
            self.parts.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in BLOCK_TAGS:
            self.parts.append("\n\n" if tag != "br" else "\n")

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip[-1][0]:
                self.skip[-1][1] -= 1
                if self.skip[-1][1] == 0:
                    self.skip.pop()
            return
        if tag == "title":
            self._in_title = False
        elif re.fullmatch(r"h[1-6]", tag) or tag in BLOCK_TAGS:
            self.parts.append("\n\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.skip:
            self.parts.append(data)


def html_to_text(markup: str) -> tuple[str, str]:
    """(title, readable text) of an HTML document."""
    parser = _Text()
    parser.feed(markup)
    parser.close()
    text = "".join(parser.parts)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    text = re.sub(r"(?m)^(#{1,6}|-)\s*$\n?", "", text)   # empty headings and bullets
    return " ".join(parser.title.split()), text


def fetch(target: str) -> tuple[str, str, str]:
    """(source url or path, content type, decoded body)."""
    if os.path.isfile(target):
        with open(target, encoding="utf-8", errors="replace") as handle:
            kind = "text/html" if target.lower().endswith((".html", ".htm")) else "text/plain"
            return os.path.abspath(target), kind, handle.read()
    request = urllib.request.Request(target, headers={
        "User-Agent": "Mozilla/5.0 (compatible; source-capture/1.0)",
        "Accept": "text/html,text/plain;q=0.9,*/*;q=0.5"})
    with urllib.request.urlopen(request, timeout=30) as response:
        kind = response.headers.get_content_type()
        charset = response.headers.get_content_charset() or "utf-8"
        return response.geturl(), kind, response.read().decode(charset, errors="replace")


def doc_hub_dir() -> str:
    return os.path.expanduser(os.environ.get("AGENTAUS_DOC_HUB_DIR") or DEFAULT_DOC_HUB_DIR)


def document(url: str, title: str, text: str, now: datetime.datetime) -> str:
    return (f"# {title or url}\n\nURL: {url}\nTitle: {title}\n"
            f"Fetched: {now.strftime('%Y-%m-%dT%H:%M:%SZ')}\n"
            "Saved by: cited-fact-sheet save_source.py (verbatim page text; navigation, "
            "comments and scripts removed)\n\n---\n\n" + text + "\n")


def save(content: str, directory: str, name: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.") or "source"
    if not name.endswith(".md"):
        name += ".md"
    os.makedirs(directory, mode=0o700, exist_ok=True)
    path = os.path.join(directory, name)
    base, n = path[:-3], 2
    while os.path.exists(path):
        path = f"{base}-{n}.md"
        n += 1
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(content)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("target", help="URL, or a saved .html / .txt file")
    parser.add_argument("--topic", default="fact-sheets/untitled",
                        help="folder under the Doc Hub pages folder, e.g. fact-sheets/acme")
    parser.add_argument("--name", required=True, help="file name, e.g. 03-trade-news")
    parser.add_argument("--out-dir", help="write here instead of the Doc Hub pages folder")
    args = parser.parse_args(argv)
    try:
        url, kind, body = fetch(args.target)
    except Exception as error:  # noqa: BLE001 - one line for the caller, whatever failed
        print(f"fetch failed: {error}", file=sys.stderr)
        return 2
    if kind not in ("text/html", "application/xhtml+xml", "text/plain", "text/markdown"):
        print(f"not HTML or text ({kind}); for PDFs and office files use the read-documents "
              "skill, then save the text with Write", file=sys.stderr)
        return 4
    title, text = html_to_text(body) if "html" in kind else ("", body.strip())
    now = datetime.datetime.now(datetime.timezone.utc)
    topic = re.sub(r"[^A-Za-z0-9/_-]+", "-", args.topic).strip("/")
    directory = args.out_dir or os.path.join(doc_hub_dir(), "pages", topic, "sources")
    path = save(document(url, title, text, now), directory, args.name)
    count = len(text.split())
    print(f"saved {count} words: {path}")
    if count < SHORT_WORDS:
        print(f"only {count} words: the page probably renders with JavaScript; capture it with "
              "chrome-cdp-dom's page_map.py instead", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
