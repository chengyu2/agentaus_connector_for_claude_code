"""Request-scoped logging: every line names the request it belongs to.

Also the per-request usage telemetry the bridge keeps for cost visibility. Agentaus
charges $0 for cached input, $1.70/M for input and $6.70/M for output (AUD), so the
bridge appends one JSON line per upstream call - prompt_tokens, cached_tokens (from
`prompt_tokens_details.cached_tokens`, 0 when the field is missing) and
completion_tokens - and `python -m agentaus_bridge.request_log --summary` turns those
lines into the cache-hit share and output size. A change that breaks the prefix cache
or lengthens replies shows up there instead of hiding in the bill.
"""

from __future__ import annotations

import argparse
import contextvars
import json
import logging
import math
import os
import statistics
import sys
import time
import uuid
from pathlib import Path


log = logging.getLogger("agentaus-bridge")

# The rates Agentaus charges, AUD per million tokens. Cached input is free; the whole
# point of the telemetry is to make that visible.
INPUT_RATE_PER_M = 1.70
OUTPUT_RATE_PER_M = 6.70


# --------------------------------------------------------------------------------------
# Request-scoped logging
# --------------------------------------------------------------------------------------

# Every line for one turn carries the same short id. Without it a long request is
# indistinguishable from the concurrent summarisation calls it spawns, which is exactly
# what made a 90-second stall hard to read: sixty identical "200 OK" lines and no way
# to tell which was the actual turn.
_request_id: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")


def _new_request_id() -> str:
    return uuid.uuid4().hex[:8]


def rlog(level: int, message: str, *args) -> None:
    """Log with the current request id prefixed."""
    log.log(level, "req %s " + message, _request_id.get(), *args)


class _Phase:
    """Times a phase and logs its start and end.

    Start lines matter as much as end lines: a phase that never finishes only shows up
    in the log as a start with no matching end, and that is the signature of a hang.
    """

    def __init__(self, name: str, detail: str = "") -> None:
        self.name = name
        self.detail = detail
        self.started = 0.0
        self.elapsed = 0.0

    def __enter__(self) -> "_Phase":
        self.started = time.monotonic()
        rlog(logging.INFO, "%s start%s", self.name, f" ({self.detail})" if self.detail else "")
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.elapsed = time.monotonic() - self.started
        if exc_type is not None:
            # CancelledError and GeneratorExit carry no message, so name the type -
            # "FAILED: " with nothing after it says less than it should.
            reason = str(exc).strip() or exc_type.__name__
            rlog(logging.WARNING, "%s ended after %.1fs: %s", self.name, self.elapsed, reason)
        else:
            rlog(logging.INFO, "%s done in %.1fs", self.name, self.elapsed)


# --------------------------------------------------------------------------------------
# Per-request usage telemetry
# --------------------------------------------------------------------------------------

DEFAULT_LOG = Path.home() / ".agentaus" / "request_log.jsonl"
# Recording is off until the server turns it on (`enable_recording`), or
# AGENTAUS_REQUEST_LOG names a file. Code that only imports the bridge - the test suite,
# helper scripts - therefore never writes into the user's home.
_recording = False


def enable_recording() -> None:
    """Called once by the server at start-up: record to AGENTAUS_REQUEST_LOG or the default."""
    global _recording
    _recording = True


def _log_file() -> Path:
    """Where the JSONL request log lives; AGENTAUS_REQUEST_LOG overrides it."""
    return Path(os.environ.get("AGENTAUS_REQUEST_LOG") or DEFAULT_LOG)


def record_usage(usage: dict | None) -> None:
    """Append one line per upstream Agentaus call: prompt, cached and completion tokens.

    `cached_tokens` comes from `prompt_tokens_details.cached_tokens` and is 0 when the
    field is missing, which is how a response that did not reuse the prefix cache is told
    apart from one that did. A missing usage block is still recorded, as zeros, so the
    call count in the summary stays honest.
    """
    if not (_recording or os.environ.get("AGENTAUS_REQUEST_LOG")):
        return
    if not isinstance(usage, dict):
        usage = {}
    prompt = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    completion = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    details = usage.get("prompt_tokens_details")
    cached = int(details.get("cached_tokens") or 0) if isinstance(details, dict) else 0
    entry = {
        "ts": time.time(),
        "request_id": _request_id.get(),
        "prompt_tokens": prompt,
        "cached_tokens": cached,
        "completion_tokens": completion,
    }
    path = _log_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
    except OSError:
        # Telemetry must never take a request down with it.
        rlog(logging.WARNING, "could not append request telemetry to %s", path)


def read_entries(since_hours: float | None = None) -> list[dict]:
    """Every recorded call, newest last, optionally only the last `since_hours` hours."""
    path = _log_file()
    if not path.is_file():
        return []
    cutoff = time.time() - since_hours * 3600 if since_hours else None
    entries: list[dict] = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if cutoff is not None and float(entry.get("ts") or 0) < cutoff:
                continue
            entries.append(entry)
    return entries


def summarize(entries: list[dict]) -> dict:
    """The numbers `--summary` prints, as a dict so tests can assert on them."""
    prompts = [int(e.get("prompt_tokens") or 0) for e in entries]
    cached = [int(e.get("cached_tokens") or 0) for e in entries]
    completions = [int(e.get("completion_tokens") or 0) for e in entries]
    total_prompt = sum(prompts)
    total_cached = sum(cached)
    total_completion = sum(completions)
    if entries:
        ordered = sorted(completions)
        median = statistics.median(ordered)
        p90 = ordered[min(len(ordered) - 1, int(math.ceil(0.90 * len(ordered))) - 1)]
    else:
        median = p90 = 0
    input_aud = (total_prompt - total_cached) * INPUT_RATE_PER_M / 1_000_000
    output_aud = total_completion * OUTPUT_RATE_PER_M / 1_000_000
    return {
        "calls": len(entries),
        "prompt_tokens": total_prompt,
        "cached_tokens": total_cached,
        "completion_tokens": total_completion,
        "cache_hit_share": (total_cached / total_prompt) if total_prompt else 0.0,
        "median_output_tokens": median,
        "p90_output_tokens": p90,
        "input_aud": input_aud,
        "output_aud": output_aud,
        "estimated_aud": input_aud + output_aud,
    }


def print_summary(stats: dict) -> None:
    """Human-readable form of `summarize`'s output."""
    print(f"calls: {stats['calls']}")
    print(f"cache-hit share: {stats['cache_hit_share'] * 100:.1f}% "
          f"({stats['cached_tokens']} / {stats['prompt_tokens']} prompt tokens cached)")
    print(f"output tokens per call: median {stats['median_output_tokens']:.0f}, "
          f"p90 {stats['p90_output_tokens']:.0f}")
    print(f"estimated cost: ${stats['estimated_aud']:.4f} AUD "
          f"(input ${stats['input_aud']:.4f} + output ${stats['output_aud']:.4f})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="agentaus_bridge.request_log",
        description="Per-request usage telemetry: `--summary` prints the cache-hit share "
                    "and output size so a change that breaks the prefix cache or lengthens "
                    "replies is visible.",
    )
    parser.add_argument("--summary", action="store_true", help="Print the usage summary")
    parser.add_argument("--since", type=float, default=None,
                        help="Only count calls from the last HOURS hours")
    args = parser.parse_args(argv)
    if args.summary:
        print_summary(summarize(read_entries(since_hours=args.since)))
    else:
        parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
