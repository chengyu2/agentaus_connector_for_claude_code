"""Keeping a long polling loop from crowding the context window.

Measured (9 Dec 2026): a watch that ran the same short command every few minutes
left every result in the conversation, and the conversation grew without bound.
The model only needs the trend and the newest result; the older ones are noise.

So when the same call has run `min_runs` or more times and every result is short
(`max_chars`), the older results are stubbed to one line each and the newest two
are kept whole. The repeat guard (repeat_guard.py) still sees the newest result
to compare against, and the trend stays readable.

A result is "short" when its text is under `max_chars`; a long result (a build
log, a test run) is never stubbed - it is either what the loop is waiting for or
worth keeping. The stub keeps the first line, which for the commands this targets
is the whole point of the poll (a progress line, a count, a status word).
"""
from __future__ import annotations

import json

from .repeat_guard import _result_text

# Starts every stub, so a later pass can tell a stub from a real result.
MARK = "[Bridge: older result of this repeated poll, kept as one line]"

# A result at or under this many characters is "short" and may be stubbed.
_MAX_CHARS = 400
# After this many runs of the same call, older short results are stubbed.
_MIN_RUNS = 3
# How many of the newest results stay whole.
_KEEP_NEWEST = 2


def _stub(text: str) -> str:
    first = next((line.strip() for line in text.splitlines() if line.strip()), "")
    return f"{MARK} {first[:200]}"


def compact(body: dict, *, min_runs: int = _MIN_RUNS, max_chars: int = _MAX_CHARS,
            keep_newest: int = _KEEP_NEWEST) -> tuple[dict, int]:
    """`body` with older short results of a repeated poll stubbed; (body, stubbed).

    Unchanged (the same object) when there is nothing to stub. A result that is
    already a stub is not counted as a run, so a long watch does not re-stub the
    same results every call.
    """
    messages = body.get("messages") or []
    if not messages or min_runs <= 0:
        return body, 0
    # (message index, block index, call key, result text) for every tool result.
    results: list[tuple[int, int, str, str]] = []
    for mi, message in enumerate(messages):
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        for bi, block in enumerate(content):
            if not isinstance(block, dict) or block.get("type") != "tool_result":
                continue
            text = _result_text(block)
            if text.startswith(MARK):
                continue
            # The call this result answers: the nearest tool_use before it.
            key = ""
            for prev in reversed(messages[:mi]):
                pcontent = prev.get("content") if isinstance(prev, dict) else None
                if not isinstance(pcontent, list):
                    continue
                for pblock in reversed(pcontent):
                    if (isinstance(pblock, dict) and pblock.get("type") == "tool_use"
                            and (pblock.get("id") or "") == (block.get("tool_use_id") or "")):
                        key = (pblock.get("name") or "") + "\x00" + json.dumps(
                            pblock.get("input"), sort_keys=True, default=str)
                        break
                if key:
                    break
            if key:
                results.append((mi, bi, key, text))
    if len(results) < min_runs:
        return body, 0
    # Runs of the same call, oldest first.
    runs: list[list[tuple[int, int, str, str]]] = []
    for mi, bi, key, text in results:
        if runs and runs[-1][-1][2] == key:
            runs[-1].append((mi, bi, key, text))
        else:
            runs.append([(mi, bi, key, text)])
    stubbed = 0
    changed = False
    for run in runs:
        if len(run) < min_runs:
            continue
        # Only stub when every result in the run is short.
        if any(len(text) > max_chars for _, _, _, text in run):
            continue
        for mi, bi, _, text in run[:-keep_newest]:
            block = messages[mi]["content"][bi]
            messages[mi]["content"][bi] = {**block, "content": _stub(text)}
            stubbed += 1
            changed = True
    if not changed:
        return body, 0
    return {**body, "messages": messages}, stubbed
