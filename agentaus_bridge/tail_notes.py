"""Per-call notes at the end of the conversation instead of in the system prompt
(AGENTAUS_STABLE_PREFIX).

Agentaus caches prompt prefixes: a call whose prompt starts with the bytes of an earlier
call's prompt pays only for what follows. The bridge used to append notes that change on
every call - the tool ledger ("Tools already run ... 5 call(s)"), the task list, the finish
nudges, the plan once it joined mid-turn - to the system prompt, which comes first. So every
call of a tool loop differed from the one before it a few thousand tokens in, and the whole
conversation after that point was prefilled again.

Measured on the live bridge log (2,258 main-loop calls that reported cached tokens): the
median call had 18% of its prompt cached, 13.5% for prompts over 50k tokens. Calls with
under 5k uncached tokens took 4.7 s at the median; calls with 100-200k uncached tokens took
19.5 s. A probe of two consecutive calls of one tool loop showed them diverging at the
ledger's call count, 13 kB into the prompt.

Here those notes ride on the last user message, after the newest tool results. The system
prompt and every earlier message stay byte-identical from call to call, so the next call's
cache covers everything up to this call's notes.
"""
from __future__ import annotations

# Starts every notes block, so a body that is prepared again (a refit) can drop the old
# block before adding the new one.
MARK = "[Bridge notes for this step"

HEADER = (MARK + " - written by the bridge, not by the user. Context for your next action, "
          "not a new request.]")


def _is_notes(block) -> bool:
    return (isinstance(block, dict) and block.get("type") == "text"
            and isinstance(block.get("text"), str) and block["text"].startswith(MARK))


def strip(body: dict) -> dict:
    """`body` without a notes block an earlier preparation attached. Unchanged (the same
    object) when there is none."""
    messages = body.get("messages") or []
    if not messages:
        return body
    last = messages[-1]
    content = last.get("content") if isinstance(last, dict) else None
    if not isinstance(content, list) or not any(_is_notes(b) for b in content):
        return body
    kept = [b for b in content if not _is_notes(b)]
    return {**body, "messages": list(messages[:-1]) + [{**last, "content": kept}]}


def attach(body: dict, notes: list[str]) -> tuple[dict, bool]:
    """Add `notes` as one text block at the end of the last user message.

    Returns (body, attached). Not attached - and `body` unchanged - when there is nothing to
    add or the conversation does not end on a user message (an assistant prefill), where a
    note would change what the model continues; the caller then keeps the system prompt.
    """
    parts = [n.strip() for n in notes if n and n.strip()]
    if not parts:
        return body, False
    body = strip(body)
    messages = body.get("messages") or []
    if not messages or not isinstance(messages[-1], dict) or messages[-1].get("role") != "user":
        return body, False
    last = messages[-1]
    content = last.get("content")
    if isinstance(content, str):
        content = [{"type": "text", "text": content}] if content.strip() else []
    elif not isinstance(content, list):
        return body, False
    block = {"type": "text", "text": HEADER + "\n\n" + "\n\n".join(parts)}
    return {**body, "messages": list(messages[:-1]) + [{**last, "content": list(content) + [block]}]}, True
