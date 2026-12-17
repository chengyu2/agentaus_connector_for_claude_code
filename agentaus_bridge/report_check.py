"""Before a compacted multi-agent session's main loop ends: what its helpers left open.

The stop checks (stall_check.py, finish.py) read the conversation. After Claude Code
compacts it, the helpers' reports from before the compaction are gone from it: a helper that
said "two tests still fail" or "the Windows path is not done" is a line in a summary, if
that. The bridge kept each report in the repository's Doc Hub reports dataset
(doc_hub.capture_report), so this check asks that dataset, once per user message, just
before the main loop ends its turn:

1. **Search** the reports for open items about the current request (one Doc Hub search).
2. **Judge** which of them the final reply neither handles nor mentions (one model call).
3. If any are left, the turn goes back once with them listed. Not forced: "this one is out
   of scope" is a fair answer without a tool call.

It runs only when it can matter: the conversation was compacted, and the reports dataset has
something ingested. Doc Hub's index lags (a re-sync every 30 minutes, then 20-40 minutes of
ingest), so it is never asked about the code just edited - only about reports old enough to
have been summarised away, which is exactly what it holds.
"""

from __future__ import annotations

import hashlib
import logging
from collections import OrderedDict

import httpx

from . import doc_hub, gate, helper_calls, ledger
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


def compacted(body: dict) -> bool:
    """Whether Claude Code has compacted this conversation (its summary is a user message)."""
    return any(m.get("role") == "user"
               and COMPACTION_MARKER in _without_reminders(_block_text(m.get("content")))[:400]
               for m in body.get("messages") or [])


def report_datasets(body: dict, cwd: str | None) -> list:
    """The ids of the reports datasets to search, or [] when the check does not apply."""
    if not cwd or not doc_hub.enabled() or not compacted(body):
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


def _none(text: str) -> bool:
    cleaned = (text or "").strip().strip("`*_.").strip().upper()
    return not cleaned or cleaned == "NONE"


async def open_items(client: httpx.AsyncClient, body: dict, reply: str, cwd: str | None) -> str:
    """The correction to send back, or "" to let the reply through. Never raises."""
    ids = report_datasets(body, cwd)
    if not ids or not _take(body):
        return ""
    request = _head_and_tail(_last_user_text(body), 2500, 1000)
    try:
        found = await doc_hub.ask(ids, SEARCH_QUESTION.format(request=request),
                                  priority="urgent", label="report check search", client=client)
        if _none(found):
            log.info("report check: the helpers' reports name nothing open")
            return ""
        async with gate.hold("report check", "urgent"):
            verdict = await helper_calls._agentaus_summarise(client, JUDGE.format(
                request=request, items=found[:6000],
                ran=ledger.render(body.get("messages") or [], limit=40) or "(nothing)",
                reply=_head_and_tail(reply, 3000, 1500)))
    except Exception as exc:  # noqa: BLE001 - a check must never break a turn
        log.warning("report check failed (%s); forwarding the answer", exc)
        return ""
    if _none(verdict):
        log.info("report check: every open item in the reports is handled")
        return ""
    log.warning("report check: the reply leaves %d open item(s) from helpers' reports",
                sum(1 for line in verdict.splitlines() if line.strip().startswith(("-", "*"))))
    return CORRECTION.format(items=verdict.strip()[:4000])


def reset() -> None:
    """For tests."""
    _DONE.clear()
