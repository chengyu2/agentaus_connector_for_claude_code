#!/usr/bin/env python3
"""Turn a Whisper JSON, SRT or WebVTT transcript into timestamped Markdown for Doc Hub.

Usage:
    python3 transcript_md.py TRANSCRIPT [--title TEXT] [--source VIDEO_OR_URL]
                             [--topic video/<slug>] [--out-dir DIR] [--stdout]

Reads Whisper's JSON (`{"segments": [{"start", "end", "text"}, ...]}`, as written by
openai-whisper, faster-whisper scripts or mlx-whisper), an `.srt` or a `.vtt` file. Writes
`<doc hub dir>/pages/<topic>/<slug>-transcript.md` (mode 0600), one line per segment as
`[hh:mm:ss.s] text`, headed by the source and duration. The doc hub dir is
`$AGENTAUS_DOC_HUB_DIR` or `~/.agentaus-bridge/doc-hub`; the bridge syncs it into Doc Hub.
`--out-dir` writes there instead; `--stdout` prints and saves nothing.

Prints the saved path. Standard library only.
Exit status: 0 written, 2 unreadable or empty transcript.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys

DEFAULT_DOC_HUB_DIR = os.path.join("~", ".agentaus-bridge", "doc-hub")
CUE_TIME = re.compile(
    r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})")


def _seconds(h, m, s, frac) -> float:
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(frac.ljust(3, "0")[:3]) / 1000


def parse_cues(text: str) -> list[dict]:
    """Segments of an SRT or WebVTT file."""
    segments = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n")):
        lines = block.strip().splitlines()
        for i, line in enumerate(lines):
            found = CUE_TIME.search(line)
            if found:
                g = found.groups()
                words = " ".join(re.sub(r"<[^>]+>", "", l).strip() for l in lines[i + 1:])
                if words.strip():
                    segments.append({"start": _seconds(*g[:4]), "end": _seconds(*g[4:]),
                                     "text": words.strip()})
                break
    return segments


def load(path: str) -> list[dict]:
    with open(path, encoding="utf-8", errors="replace") as handle:
        raw = handle.read()
    if path.lower().endswith(".json") or raw.lstrip().startswith("{"):
        data = json.loads(raw)
        return [{"start": float(s.get("start", 0)), "end": float(s.get("end", 0)),
                 "text": " ".join(str(s.get("text", "")).split())}
                for s in data.get("segments", []) if str(s.get("text", "")).strip()]
    return parse_cues(raw)


def stamp(seconds: float) -> str:
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{int(h):02d}:{int(m):02d}:{s:04.1f}"


def document(segments: list[dict], title: str, source: str, now: datetime.datetime) -> str:
    end = max(s["end"] for s in segments)
    words = sum(len(s["text"].split()) for s in segments)
    lines = [f"# Transcript: {title}", "",
             f"- Source: {source}",
             f"- Duration covered: {stamp(end)} ({len(segments)} segments, {words} words)",
             f"- Saved: {now.strftime('%Y-%m-%dT%H:%M:%SZ')} by video-editing transcript_md.py",
             "- Machine transcript: check names and numbers against the audio before quoting.",
             "", "## Segments", ""]
    lines += [f"[{stamp(s['start'])}] {s['text']}" for s in segments]
    return "\n".join(lines) + "\n"


def doc_hub_dir() -> str:
    return os.path.expanduser(os.environ.get("AGENTAUS_DOC_HUB_DIR") or DEFAULT_DOC_HUB_DIR)


def save(content: str, directory: str, slug: str) -> str:
    os.makedirs(directory, mode=0o700, exist_ok=True)
    path = os.path.join(directory, f"{slug}-transcript.md")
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
    parser.add_argument("transcript")
    parser.add_argument("--title")
    parser.add_argument("--source", help="the video file or URL it came from")
    parser.add_argument("--topic", default="video", help="folder under the pages folder")
    parser.add_argument("--out-dir")
    parser.add_argument("--stdout", action="store_true")
    args = parser.parse_args(argv)
    try:
        segments = load(args.transcript)
    except (OSError, ValueError) as error:
        print(f"transcript_md: cannot read {args.transcript}: {error}", file=sys.stderr)
        return 2
    if not segments:
        print("transcript_md: no segments found", file=sys.stderr)
        return 2
    name = os.path.splitext(os.path.basename(args.transcript))[0]
    title = args.title or name
    slug = "-".join(re.findall(r"[a-z0-9]+", title.lower()))[:60].strip("-") or "video"
    now = datetime.datetime.now(datetime.timezone.utc)
    content = document(segments, title, args.source or args.transcript, now)
    if args.stdout:
        sys.stdout.write(content)
        return 0
    topic = re.sub(r"[^A-Za-z0-9/_-]+", "-", args.topic).strip("/") or "video"
    directory = args.out_dir or os.path.join(doc_hub_dir(), "pages", topic)
    path = save(content, directory, slug)
    print(f"transcript saved ({len(segments)} segments): {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
