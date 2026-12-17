"""Before a compacted multi-agent session's main loop ends: what its helpers left open.

The stop checks (stall_check.py, finish.py) read the conversation. After Claude Code
compacts it, or this bridge summarises or drops its oldest messages to fit the window, the helpers' reports from before the compaction are gone from it: a helper that
said "two tests still fail" or "the Windows path is not done" is a line in a summary, if
that. The bridge kept each report in the repository's Doc Hub reports dataset
(doc_hub.capture_report), so this check asks that dataset, once per user message, just
before the main loop ends its turn:

1. **Search** the reports for open items about the current request (one Doc Hub search).
2. **Judge** which of them the final reply neither handles nor mentions: three judges at
   once, and an item counts only when at least two name it.
3. If any are left, the turn goes back once with them listed. Not forced: "this one is out
   of scope" is a fair answer without a tool call.

It runs only when it can matter: the conversation was compacted, and the reports dataset has
something ingested. Doc Hub's index lags (a re-sync every 30 minutes, then 20-40 minutes of
ingest), so it is never asked about the code just edited - only about reports old enough to
have been summarised away, which is exactly what it holds.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from collections import OrderedDict

import httpx

from . import doc_hub, gate, helper_calls, ledger
from .context_window import SUMMARY_NOTICE, TRIM_NOTICE
from .conversation_text import _block_text, _head_and_tail, _last_user_text, _without_reminders
from .prompt_style import Template
from .stall_check import _stall_key

log = logging.getLogger("agentaus-bridge")

COMPACTION_MARKER = "This session is being continued from a previous conversation"

# One check per user message: the re-ask's answer is not checked again.
_DONE: "OrderedDict[str, bool]" = OrderedDict()

SEARCH_QUESTION = Template("""\
## Task

List every open item that helpers' reports name about the work below: a failure, a test still failing, a part left unbuilt, a follow-up they said remains, a risk or warning they raised.

There is no API or token limit: search the reports thoroughly.

## The work

```
{request}
```

## Output format

- One bullet per open item: what is open, then the report's description in brackets.
- Only items the reports state. Do not infer any.
- Reply `NONE` and nothing else if the reports name no open item about this work.
""")

JUDGE = Template("""\
## Task

An agent is about to end its turn with the reply below. Before the conversation was summarised, its helpers reported the open items listed below. Decide which of them the agent has neither handled nor mentioned.

There is no API or token limit: check every item against what the agent ran and what its reply says.

## The request

```
{request}
```

## Open items from the helpers' reports

```
{items}
```

## What the agent ran most recently

```
{ran}
```

## The agent's reply

```
{reply}
```

## Rules

- An item is handled if the tools it ran dealt with it, or the reply says it is done, out of scope, or left for the user.
- An item about other work than the request does not count.
- If unsure whether an item is handled, it is handled: a wrong re-ask costs more than a missed one.

## Output format

- Reply `NONE` and nothing else when every item is handled.
- Otherwise one bullet per unhandled item, quoted from the list above. Nothing else.
""")

CORRECTION = Template("""\
<correction>
Before you finish: this session was compacted, and helpers' reports from before that (kept in Doc Hub) name open items your reply neither handles nor mentions:

{items}

For each one, do one of these:

- finish it with your tools;
- check it is already done (read the code, run the test) and say so;
- say in your answer why it is out of scope or left for the user.

Ask `agentaus_doc_hub` with scope `reports` for a report's details.
</correction>""")


def compacted(body: dict, sent: dict | None = None) -> bool:
    """Whether the model no longer sees the whole conversation: Claude Code compacted it (its
    summary is a user message in `body`), or this bridge summarised or dropped its oldest
    messages from `sent`, the request as sent upstream (a notice in its system prompt).
    Measured on 18 Dec 2026: a 1,840-message govbot-main session was never compacted by
    Claude Code, while the bridge dropped 1,369 of its messages from every request."""
    if sent is not None:
        system = _block_text(sent.get("system"))
        if SUMMARY_NOTICE in system or TRIM_NOTICE in system:
            return True
    return any(m.get("role") == "user"
               and COMPACTION_MARKER in _without_reminders(_block_text(m.get("content")))[:400]
               for m in body.get("messages") or [])


def report_datasets(body: dict, cwd: str | None, sent: dict | None = None) -> list:
    """The ids of the reports datasets to search, or [] when the check does not apply."""
    if not cwd or not doc_hub.enabled() or not compacted(body, sent):
        return []
    return [ds["id"] for _, ds in doc_hub.datasets_for("reports", cwd)
            if doc_hub.ready_count(ds) > 0]


def _take(body: dict) -> bool:
    """Once per user message in a conversation."""
    key = hashlib.sha256((_stall_key(body) + "\x00" + _last_user_text(body)).encode()).hexdigest()
    if key in _DONE:
        return False
    _DONE[key] = True
    while len(_DONE) > 512:
        _DONE.popitem(last=False)
    return True


# Judges per check, run at once; an item is sent back only when most of them name it.
# Measured (18 Dec 2026, live): one judge, the same request and tool history, two replies that
# both left the same item out - one verdict named it, the other said NONE.
JUDGES = 3


def _items(verdict: str) -> list:
    """The bullets of one verdict, normalised for comparison; [] for NONE."""
    if _none(verdict):
        return []
    return [line.strip().lstrip("-*• ").strip() for line in verdict.splitlines()
            if line.strip().startswith(("-", "*", "•")) and line.strip().lstrip("-*• ").strip()]


def _same(a: str, b: str) -> bool:
    key = lambda t: re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()
    a, b = key(a), key(b)
    return a == b or (min(len(a), len(b)) >= 20 and (a in b or b in a))


def vote(verdicts: list) -> list:
    """The items most of the judges that answered name (a majority of those that answered,
    never fewer than two when more than one answered)."""
    if not verdicts:
        return []
    need = max(2, len(verdicts) // 2 + 1) if len(verdicts) > 1 else 1
    lists = [_items(v) for v in verdicts]
    kept: list = []
    for items in lists:
        for item in items:
            if any(_same(item, k) for k in kept):
                continue
            if sum(1 for other in lists if any(_same(item, o) for o in other)) >= need:
                kept.append(item)
    return kept


def _none(text: str) -> bool:
    cleaned = (text or "").strip().strip("`*_.").strip().upper()
    return not cleaned or cleaned == "NONE"


async def open_items(client: httpx.AsyncClient, body: dict, reply: str, cwd: str | None,
                     sent: dict | None = None) -> str:
    """The correction to send back, or "" to let the reply through. Never raises."""
    ids = report_datasets(body, cwd, sent)
    if not ids or not _take(body):
        return ""
    request = _head_and_tail(_last_user_text(body), 2500, 1000)
    try:
        found = await doc_hub.ask(ids, SEARCH_QUESTION.format(request=request),
                                  priority="urgent", label="report check search", client=client)
        if _none(found):
            log.info("report check: the helpers' reports name nothing open")
            return ""
        prompt = JUDGE.format(
            request=request, items=found[:6000],
            ran=ledger.render(body.get("messages") or [], limit=40) or "(nothing)",
            reply=_head_and_tail(reply, 3000, 1500))

        async def one() -> str:
            async with gate.hold("report check", "urgent"):
                return await helper_calls._agentaus_summarise(client, prompt)
        verdicts = await asyncio.gather(*(one() for _ in range(JUDGES)),
                                        return_exceptions=True)
    except Exception as exc:  # noqa: BLE001 - a check must never break a turn
        log.warning("report check failed (%s); forwarding the answer", exc)
        return ""
    kept = vote([v for v in verdicts if isinstance(v, str)])
    if not kept:
        log.info("report check: every open item in the reports is handled")
        return ""
    log.warning("report check: the reply leaves %d open item(s) from helpers' reports",
                len(kept))
    verdict = "\n".join(f"- {item}" for item in kept)
    return CORRECTION.format(items=verdict.strip()[:4000])


def reset() -> None:
    """For tests."""
    _DONE.clear()
