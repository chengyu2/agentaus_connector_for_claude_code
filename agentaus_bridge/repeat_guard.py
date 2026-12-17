"""Refusing a client tool call the model has already made, identically, several times in a row.

Measured (9 Dec 2026, a Claude Code session forced onto Agentaus): the model ran one `grep`
57 times in a row, another 27 times and a third 7 times. Each result was identical to the one
before; the tool ledger listed them all, and the model still asked again. Every repeat was a
full round trip through Claude Code and Agentaus, and the turn made no progress at all.

So before a call reaches the client: if the newest `limit` client calls in the conversation
are this same call (same tool, same arguments, ignoring Bash's free-text `description`) and
they all returned the same result, the call is answered here with a correction instead of
being run again. A call whose earlier results differed - polling a log, waiting on a job -
is progress, and is let through.

The correction rides the normal correction round (agentaus_correction_rounds). Once those are
spent, a repeat is dropped rather than forwarded; if nothing else is left, the turn ends with
STOP_TEXT, which hands control back to the user (or to GovBot's harness) instead of looping.
"""
from __future__ import annotations

import json

# Starts every correction, so the out-of-rounds path can tell a repeat from other corrections.
MARK = "Not run: repeated call."

STOP_TEXT = (
    "Stopped: the model kept repeating the same tool call with the same result, so the "
    "bridge ended this turn instead of running it again. Send a new instruction to continue."
)

# Arguments that do not change what a call does.
_IGNORED_ARGS = {"description"}


def _args(raw) -> dict | str:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return raw.strip()
    if isinstance(raw, dict):
        return {k: v for k, v in raw.items() if k not in _IGNORED_ARGS}
    return raw


def _key(name: str, raw) -> str:
    return (name or "") + "\x00" + json.dumps(_args(raw), sort_keys=True, default=str)


def _result_text(block: dict) -> str:
    content = block.get("content")
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict):
                parts.append(part.get("text") if part.get("type") == "text"
                             else json.dumps(part, sort_keys=True, default=str))
            else:
                parts.append(str(part))
        content = "\n".join(p or "" for p in parts)
    return ("error:" if block.get("is_error") else "") + str(content or "")


def history(body: dict) -> list[tuple[str, str | None]]:
    """(call key, result text or None) for every client tool call, oldest first."""
    calls: list[tuple[str, str]] = []
    results: dict[str, str] = {}
    for message in body.get("messages") or []:
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if message.get("role") == "assistant" and block.get("type") == "tool_use":
                calls.append((block.get("id") or "", _key(block.get("name") or "",
                                                           block.get("input"))))
            elif message.get("role") == "user" and block.get("type") == "tool_result":
                results[block.get("tool_use_id") or ""] = _result_text(block)
    return [(key, results.get(call_id)) for call_id, key in calls]


def repeat_count(key: str, past: list[tuple[str, str | None]]) -> int:
    """How many of the newest calls in `past` are `key` with one and the same result; 0 when
    the run's results differ (progress) or any is missing."""
    run = []
    for past_key, result in reversed(past):
        if past_key != key:
            break
        run.append(result)
    if not run or any(r is None for r in run) or len(set(run)) > 1:
        return 0
    return len(run)


def repeated_calls(calls: list, body: dict, limit: int) -> list:
    """(call, correction) for each call in `calls` that repeats the newest `limit` or more
    identical calls with identical results. `limit` <= 0 turns the guard off."""
    if limit <= 0 or not calls:
        return []
    past = history(body)
    if not past:
        return []
    out = []
    for call in calls:
        name = call.get("name") or ""
        times = repeat_count(_key(name, call.get("arguments")), past)
        if times >= limit:
            out.append((call, (
                f"{MARK} You already ran exactly this {name} call {times} times in a row, and "
                "it returned the same result each time; that result is in the conversation "
                "above and will not change. Do not run it again. Use the result you have: take "
                "the next step of the task (an edit, a different command, or your answer). If "
                "you are waiting for something to change, say what and run a different check.")))
    return out


def drop_repeats(calls: list, broken: list) -> tuple[list, int]:
    """`calls` without those `broken` marks as repeats (out of correction rounds), and how
    many were dropped."""
    repeats = [c for c, message in broken if isinstance(message, str) and message.startswith(MARK)]
    kept = [c for c in calls if all(c is not r for r in repeats)]
    return kept, len(calls) - len(kept)


def dropped_names(calls: list, kept: list) -> str:
    """The calls in `calls` that `drop_repeats` left out of `kept`, as `name(arguments)`, for
    the auto-continue instruction. `calls` must be the list from before the drop."""
    shown = []
    for call in calls:
        if any(call is k for k in kept):
            continue
        raw = call.get("arguments")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (TypeError, ValueError):
                pass
        args = raw if isinstance(raw, str) else json.dumps(raw, sort_keys=True, default=str)
        shown.append(f"{call.get('name')}({args[:120]})")
    return ", ".join(shown) or "the repeated call"
