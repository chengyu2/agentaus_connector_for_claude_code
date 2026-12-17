#!/usr/bin/env python3
"""Send the same API request in several variants, N times each, and count the outcomes.

Usage:
    python3 variant_runner.py VARIANTS.json [--n 10] [--concurrency 4] [--timeout 120]
                              [--out results.jsonl] [--no-save] [--title TEXT]

VARIANTS.json:

    {
      "defaults": {
        "url": "https://api.example.com/v1/chat/completions",
        "method": "POST",
        "headers": {"Content-Type": "application/json"},
        "headers_env": {"Authorization": "PROBE_AUTH_HEADER"},
        "extract": "choices.0.message.content",
        "flag": {"invented_tool": "\\\\b(search_docs|lookup_tool)\\\\b"},
        "require": {"answer_given": "\\\\S"}
      },
      "variants": [
        {"name": "baseline", "body": {"model": "m", "messages": [...]}},
        {"name": "fix-generic-wording", "body": {"model": "m", "messages": [...]}}
      ]
    }

- Each variant inherits `defaults` and may override any key.
- `headers` holds literal, non-secret headers. Put every key, token or cookie in
  `headers_env` instead: it maps a header name to the NAME of an environment variable holding
  its value (for example `export PROBE_AUTH_HEADER="Bearer ..."`). No header value is ever
  printed or written to the JSONL or the Markdown, and response text (or a saved body) that
  echoes a `headers_env` value has it replaced with `[redacted]`.
- `body` is sent as JSON; `body_text` is sent as-is.
- `extract` is a dotted path into the JSON response (list indexes as numbers); without it
  the whole response body is the text that checks run on.
- Outcome of one call, first that applies: `error:<Type>` (no response), `http_<code>`
  (not 2xx), `flag:<name>` (a `flag` regex matched the text), `missing:<name>` (a
  `require` regex did not match), else `ok`.

Prints a counts table (variant x outcome), writes one JSON line per call to `--out`, and
unless `--no-save` writes a Markdown summary with sample responses to
`<doc hub dir>/pages/api-probes/<UTC stamp>-<slug>.md` (mode 0600), where the doc hub dir is
`$AGENTAUS_DOC_HUB_DIR` or `~/.agentaus-bridge/doc-hub`. Standard library only.
Exit status: 0 ran, 2 bad variants file or a missing environment variable.
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import datetime
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

DEFAULT_DOC_HUB_DIR = os.path.join("~", ".agentaus-bridge", "doc-hub")
TEXT_LIMIT = 4000
SAMPLES_PER_OUTCOME = 2


class ConfigError(Exception):
    pass


def load_variants(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as handle:
        spec = json.load(handle)
    defaults = spec.get("defaults", {})
    variants = []
    for n, raw in enumerate(spec.get("variants", []), 1):
        merged = {**defaults, **raw}
        merged.setdefault("name", f"variant-{n}")
        if not merged.get("url"):
            raise ConfigError(f"variant {merged['name']!r} has no url")
        for key in ("flag", "require"):
            for label, pattern in (merged.get(key) or {}).items():
                try:
                    re.compile(pattern)
                except re.error as error:
                    raise ConfigError(f"{key} {label!r}: bad regex: {error}") from None
        variants.append(merged)
    if not variants:
        raise ConfigError("no variants")
    names = [v["name"] for v in variants]
    if len(set(names)) != len(names):
        raise ConfigError("variant names must be unique")
    return variants


def secret_headers(variant: dict, environ=os.environ) -> dict:
    headers = {}
    for header, var in (variant.get("headers_env") or {}).items():
        if var not in environ or not environ[var]:
            raise ConfigError(f"environment variable {var} (for header {header}) is not set")
        headers[header] = environ[var]
    return headers


def extract(data, path: str | None):
    if not path:
        return data
    for part in path.split("."):
        if isinstance(data, list) and part.lstrip("-").isdigit():
            data = data[int(part)]
        elif isinstance(data, dict):
            data = data[part]
        else:
            raise KeyError(part)
    return data


def redact(text: str, secrets: list[str]) -> str:
    for value in secrets:
        if value:
            text = text.replace(value, "[redacted]")
            token = value.split()[-1] if " " in value else ""
            if len(token) >= 8:
                text = text.replace(token, "[redacted]")
    return text


def classify(text: str, variant: dict) -> str:
    for label, pattern in (variant.get("flag") or {}).items():
        if re.search(pattern, text):
            return f"flag:{label}"
    for label, pattern in (variant.get("require") or {}).items():
        if not re.search(pattern, text):
            return f"missing:{label}"
    return "ok"


def call(variant: dict, run: int, timeout: float, environ=os.environ) -> dict:
    secrets = secret_headers(variant, environ)
    headers = {**(variant.get("headers") or {}), **secrets}
    if "body_text" in variant:
        data = str(variant["body_text"]).encode("utf-8")
    elif "body" in variant:
        data = json.dumps(variant["body"]).encode("utf-8")
        headers.setdefault("Content-Type", "application/json")
    else:
        data = None
    method = variant.get("method") or ("POST" if data is not None else "GET")
    request = urllib.request.Request(variant["url"], data=data, headers=headers, method=method)
    record = {"variant": variant["name"], "run": run}
    hidden = list(secrets.values())
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, raw = error.code, error.read()
    except Exception as error:  # noqa: BLE001 - every failure becomes a counted outcome
        record.update(status=None, outcome=f"error:{type(error).__name__}",
                      error=redact(str(error), hidden)[:500],
                      elapsed_ms=round((time.monotonic() - started) * 1000))
        return record
    record["elapsed_ms"] = round((time.monotonic() - started) * 1000)
    record["status"] = status
    body = raw.decode("utf-8", errors="replace")
    text = body
    if variant.get("extract"):
        try:
            value = extract(json.loads(body), variant["extract"])
            text = value if isinstance(value, str) else json.dumps(value)
        except (ValueError, KeyError, IndexError, TypeError):
            text = body
            record["extract_failed"] = True
    text = redact(text, hidden)
    record["text"] = text[:TEXT_LIMIT]
    if not 200 <= status < 300:
        record["outcome"] = f"http_{status}"
    else:
        record["outcome"] = classify(text, variant)
    return record


def run_all(variants: list[dict], n: int, concurrency: int, timeout: float,
            environ=os.environ) -> list[dict]:
    for variant in variants:          # fail fast on a missing variable, before any call
        secret_headers(variant, environ)
    jobs = [(v, r) for v in variants for r in range(1, n + 1)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        futures = [pool.submit(call, v, r, timeout, environ) for v, r in jobs]
        records = [f.result() for f in futures]
    return records


def counts(records: list[dict]) -> tuple[list[str], list[str], dict]:
    table: dict = collections.defaultdict(collections.Counter)
    variants: list[str] = []
    for r in records:
        if r["variant"] not in variants:
            variants.append(r["variant"])
        table[r["variant"]][r["outcome"]] += 1
    outcomes = sorted({o for c in table.values() for o in c}, key=lambda o: (o != "ok", o))
    return variants, outcomes, table


def markdown_table(records: list[dict]) -> str:
    variants, outcomes, table = counts(records)
    lines = ["| variant | n | " + " | ".join(outcomes) + " |",
             "| --- | --- | " + " | ".join("---" for _ in outcomes) + " |"]
    for v in variants:
        row = table[v]
        lines.append(f"| {v} | {sum(row.values())} | "
                     + " | ".join(str(row.get(o, 0)) for o in outcomes) + " |")
    return "\n".join(lines)


def summary_document(title: str, variants: list[dict], records: list[dict],
                     now: datetime.datetime) -> str:
    out = [f"# API probe: {title}", "",
           f"- Run: {now.strftime('%Y-%m-%dT%H:%M:%SZ')}",
           f"- Calls: {len(records)}",
           "- Saved by: live-api-probe variant_runner.py (header values never recorded)", "",
           "## Outcome counts", "", markdown_table(records), "", "## Variants", ""]
    for v in variants:
        header_names = sorted(set(v.get("headers") or {}) | set(v.get("headers_env") or {}))
        try:
            hidden = list(secret_headers(v).values())
        except ConfigError:
            hidden = []
        out += [f"### {v['name']}", "",
                f"- {v.get('method') or ('POST' if 'body' in v or 'body_text' in v else 'GET')} "
                f"{v['url']}",
                f"- Header names: {', '.join(header_names) or 'none'}",
                f"- Flags: {json.dumps(v.get('flag') or {})}",
                f"- Requires: {json.dumps(v.get('require') or {})}", ""]
        if "body" in v:
            body = json.dumps(v["body"], indent=2, ensure_ascii=False)
            out += ["```json", redact(body, hidden), "```", ""]
        elif "body_text" in v:
            out += ["```text", redact(str(v["body_text"]), hidden), "```", ""]
        seen: collections.Counter = collections.Counter()
        for r in records:
            if r["variant"] != v["name"] or seen[r["outcome"]] >= SAMPLES_PER_OUTCOME:
                continue
            seen[r["outcome"]] += 1
            sample = r.get("text") or r.get("error") or ""
            out += [f"Sample, run {r['run']}, outcome `{r['outcome']}`:", "",
                    "````text", sample[:1500], "````", ""]
    return "\n".join(out) + "\n"


def doc_hub_dir() -> str:
    return os.path.expanduser(os.environ.get("AGENTAUS_DOC_HUB_DIR") or DEFAULT_DOC_HUB_DIR)


def save_summary(content: str, title: str, now: datetime.datetime) -> str:
    slug = "-".join(re.findall(r"[a-z0-9]+", title.lower()))[:60].strip("-") or "probe"
    folder = os.path.join(doc_hub_dir(), "pages", "api-probes")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    path = os.path.join(folder, f"{now.strftime('%Y%m%dT%H%M%SZ')}-{slug}.md")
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
    parser.add_argument("variants")
    parser.add_argument("--n", type=int, default=10, help="calls per variant (default 10)")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--out", default="results.jsonl")
    parser.add_argument("--no-save", action="store_true", help="skip the Doc Hub summary")
    parser.add_argument("--title", help="title for the summary (default: the file name)")
    args = parser.parse_args(argv)
    try:
        variants = load_variants(args.variants)
        records = run_all(variants, args.n, args.concurrency, args.timeout)
    except (ConfigError, OSError, ValueError) as error:
        print(f"variant_runner: {error}", file=sys.stderr)
        return 2
    with open(args.out, "w", encoding="utf-8") as handle:
        for r in records:
            handle.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(markdown_table(records))
    for v in variants:
        ok = sum(1 for r in records if r["variant"] == v["name"] and r["outcome"] == "ok")
        print(f"{v['name']}: {ok}/{args.n} ok")
    print(f"\n{len(records)} calls written to {args.out}")
    if not args.no_save:
        now = datetime.datetime.now(datetime.timezone.utc)
        title = args.title or os.path.splitext(os.path.basename(args.variants))[0]
        path = save_summary(summary_document(title, variants, records, now), title, now)
        print(f"Summary saved for Doc Hub (searchable after ingest, not now): {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
