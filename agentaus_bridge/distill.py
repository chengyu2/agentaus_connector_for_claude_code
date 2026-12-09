"""Compressing oversized tool results before they reach Agentaus.

The thing that exhausts the window is not the conversation, it is tool output. One
`Read` of a 3,000-line file, or one test run, can be 40k tokens - most of the real
headroom - and it stays in the transcript for the rest of the session, forcing a
compaction that costs a minute of visible latency every time the boundary moves.

Claude Code executes those tools and sends the result back in the *next* request, so the
bridge sees them without needing a tool of its own. Anything over the threshold is
replaced by a distilled version before translation.

Two properties make this safe rather than merely cheaper:

* **Deterministic and cached.** Tool results are immutable and re-sent every turn, so a
  distillation is keyed by `tool_use_id` + content hash and computed once. If it were
  recomputed - or worse, computed differently each turn - the conversation prefix would
  change on every request and the compactor's cache would never hit again, turning a
  saving into the 173-seconds-per-turn problem that cache was built to fix.

* **Focused only on the call itself.** The distiller is told which tool ran and with
  what input, and nothing about the current question. Conditioning on the latest user
  message would make the output change every turn, which breaks the same cache. So it
  extracts rather than answers: keep the identifiers, signatures, values and errors;
  compress the repetition.

Errors are never distilled. An `is_error` result is short and its exact text is usually
the thing being debugged.

A turn never waits on a cold backlog for long (`turn_budget_seconds`). Each condensation
runs as its own task that the distiller owns, writes its verdict the moment it finishes,
and keeps running when the turn that started it is cancelled. Measured (7-8 Dec 2026): one
session crossed the distillation floor with ~370 chunk calls to make; every turn was cut at
900 s, threw away all of the work, and the same body was re-sent 14 times over 20 hours.
Now the turn goes ahead with what is ready, and the rest warms the cache for the next one.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections import OrderedDict
from typing import Awaitable, Callable

from .compact import _chunk, normalise_identifiers
from .gate import hold
from .translate import content_text, estimate_tokens, has_unseen
from .prompt_style import Template

log = logging.getLogger("agentaus-bridge")

# The cached verdict for a condensation the growth gate rejected: keep the raw
# result. An object, never a string the summariser could have produced, so a
# rejection cannot be mistaken for a usable condensation.
REJECTED = object()

Summariser = Callable[[str], Awaitable[str]]


DISTIL_INSTRUCTION = Template("""\
<tool_call>
name: {tool}
input: {input}
</tool_call>

<output>
{body}
</output>

<task>
Condense the output above so an agent can still work from it. This is an extraction task, not a \
summary: the agent will act on what you keep, so a fact you drop is a fact it no \
longer has.

Keep, exactly as written:
- Every identifier: file paths, function/class/variable names, flags, commands, versions
- Signatures and declarations, and the structure they sit in
- Error messages, stack frames, failing test names, and line numbers
- Concrete values: ports, URLs, limits, counts, timings, return values
- Anything that looks like a configuration setting or a constant

Compress:
- Repetition, boilerplate, licence headers, import blocks of no consequence
- Long runs of similar lines - say "12 more of the same shape" instead of listing them
- Prose and comments that restate what the code already says

Rules:
- Never invent anything. Omission is fine; fabrication is not.
- Reproduce identifiers EXACTLY. Plain ASCII hyphens and quotes, never typographic \
ones, and never wrap an identifier in $$. Put identifiers in backticks.
- Keep the original ordering, and keep line numbers where the input had them.
- End with one line: "[elided: <what you left out>]".
- No preamble and no commentary.
</task>

<output_format>
The condensed output only. No tags.
</output_format>
""")


MERGE_INSTRUCTION = Template("""\
<pieces>
{body}
</pieces>

<task>
These are condensed pieces of one tool output, in order. Join them into a single record.

Keep every identifier, value and error. Remove duplication introduced by the overlap \
between pieces, but never drop something that appears only once. Preserve the order. \
Add nothing.
</task>

<output_format>
The joined record only. No tags.
</output_format>
""")


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if has_unseen(content):
        # Never distil an image's base64; keep its note so the model knows it never saw it.
        return content_text(content)
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
            elif isinstance(block, str):
                parts.append(block)
        if parts:
            return "\n".join(parts)
    return json.dumps(content, default=str) if content is not None else ""


class ResultDistiller:
    """Replaces oversized tool results with condensed ones, cached by content."""

    def __init__(
        self,
        summarise: Summariser,
        *,
        threshold_tokens: int = 4000,
        chunk_tokens: int = 4000,
        cache_size: int = 256,
        retry_after_seconds: float = 900.0,
        turn_budget_seconds: float | None = None,
        piece_cache_size: int = 4096,
    ) -> None:
        self._summarise = summarise
        self._threshold = threshold_tokens
        self._chunk_tokens = chunk_tokens
        self._cache: OrderedDict[str, str | object] = OrderedDict()
        self._cache_size = cache_size
        # When each failed condensation failed. Not a verdict like REJECTED: the failure
        # was the upstream's, so the result is tried again once this has passed.
        self._failed: dict[str, float] = {}
        self._retry_after = retry_after_seconds
        # How long one turn waits for condensations still running; None waits for all.
        # What is not ready by then is sent raw and keeps going in the background.
        self._turn_budget = turn_budget_seconds
        # One task per result being condensed, so a re-sent body joins the work already
        # running instead of queueing a second copy of it.
        self._inflight: dict[str, asyncio.Task] = {}
        # Each chunk's condensation, by prompt: a result split into many chunks keeps the
        # chunks it finished even if another chunk fails.
        self._pieces: OrderedDict[str, str] = OrderedDict()
        self._piece_cache_size = piece_cache_size
        self.hits = 0
        self.misses = 0
        self.calls = 0

    @staticmethod
    def _key(tool_use_id: str, text: str) -> str:
        return hashlib.sha256(f"{tool_use_id}\x00{text}".encode()).hexdigest()

    def _remember(self, key: str, value: str | object) -> None:
        self._cache[key] = value
        self._cache.move_to_end(key)
        while len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)

    async def _call(self, prompt: str) -> str:
        key = hashlib.sha256(prompt.encode()).hexdigest()
        done = self._pieces.get(key)
        if done is not None:
            self._pieces.move_to_end(key)
            return done
        async with hold("distillation", "background"):
            self.calls += 1
            out = (await self._summarise(prompt)) or ""
        if out.strip():
            self._pieces[key] = out
            while len(self._pieces) > self._piece_cache_size:
                self._pieces.popitem(last=False)
        return out

    async def _condense(self, tool: str, tool_input: str, text: str) -> str:
        pieces = _chunk(text, self._chunk_tokens)
        # Concurrent: the pieces are independent, and doing them in sequence is the
        # difference between seconds and a minute of latency on one large tool result.
        # Measured: four sequential chunks added ~60s to a single turn.
        raw = await asyncio.gather(*[
            self._call(DISTIL_INSTRUCTION.format(
                tool=tool, input=tool_input[:400], body=piece))
            for piece in pieces
        ])
        parts = [p for p in (normalise_identifiers((r or "").strip()) for r in raw) if p]
        if not parts:
            raise RuntimeError("distiller produced nothing")
        if len(parts) == 1:
            return parts[0]
        merged = await self._call(MERGE_INSTRUCTION.format(body="\n\n---\n\n".join(parts)))
        return normalise_identifiers(merged.strip()) or "\n\n".join(parts)

    def _tool_for(self, messages: list) -> dict:
        """Map tool_use_id -> (name, input) so a result can say what produced it."""
        index: dict = {}
        for message in messages or []:
            content = message.get("content")
            if not isinstance(content, list):
                continue
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    index[block.get("id") or ""] = (
                        block.get("name") or "?",
                        json.dumps(block.get("input") or {}, default=str),
                    )
        return index

    def _oversized(self, messages: list) -> dict[int, tuple[str, str, int, str]]:
        """id(block) -> (call_id, text, tokens, key) for every result worth condensing."""
        found: dict[int, tuple[str, str, int, str]] = {}
        for message in messages:
            content = message.get("content")
            if not isinstance(content, list):
                continue
            for block in content:
                if not (isinstance(block, dict) and block.get("type") == "tool_result"):
                    continue
                # An error is short, and its exact wording is what is being debugged.
                if block.get("is_error"):
                    continue
                text = _text_of(block.get("content"))
                before = estimate_tokens(text)
                if before <= self._threshold:
                    continue
                call_id = block.get("tool_use_id") or ""
                found[id(block)] = (call_id, text, before, self._key(call_id, text))
        return found

    async def _work(self, key: str, call_id: str, tool: str, tool_input: str, text: str,
                    before: int):
        """Condense one result and record its verdict as soon as it is known - not after
        the whole turn's batch, so a cancelled turn keeps every result that finished.

        Returns the verdict, or None when the condensation failed."""
        try:
            outcome = await self._condense(tool, tool_input, text)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - the raw result is the fallback
            self.misses += 1
            # The raw result is worse for the window but correct. Failing the turn over a
            # compression step would be a bad trade - and so would paying for the same
            # failure again on the very next turn.
            self._failed[key] = time.monotonic()
            log.warning("distillation failed for %s (%s); keeping the raw result, "
                        "not retried for %.0f s", call_id, exc, self._retry_after)
            return None
        self.misses += 1
        self._failed.pop(key, None)
        # A distillation that grew is not one worth having. Cache the verdict either way -
        # the condensation if it passed, REJECTED if not - so the gate is paid at most
        # once per unique output.
        verdict = REJECTED if estimate_tokens(outcome) >= before else outcome
        self._remember(key, verdict)
        return verdict

    def _start(self, key: str, call_id: str, tool: str, tool_input: str, text: str,
               before: int) -> asyncio.Task:
        """The task condensing `key`: the one already running, or a new one."""
        loop = asyncio.get_running_loop()
        task = self._inflight.get(key)
        if task is not None and not task.done() and task.get_loop() is loop:
            return task
        task = loop.create_task(self._work(key, call_id, tool, tool_input, text, before))
        self._inflight[key] = task

        def _forget(done: asyncio.Task, key: str = key) -> None:
            if self._inflight.get(key) is done:
                del self._inflight[key]
        task.add_done_callback(_forget)
        return task

    def _todo(self, messages: list, oversized: dict) -> dict:
        """key -> (call_id, tool, input, text, tokens) for each result with no verdict yet
        and not cooling off from a failure."""
        now = time.monotonic()
        index = self._tool_for(messages)
        todo: dict[str, tuple[str, str, str, str, int]] = {}
        for call_id, text, before, key in oversized.values():
            if key in self._cache or key in todo or self._cooling(key, now):
                continue
            tool, tool_input = index.get(call_id, ("unknown tool", "{}"))
            todo[key] = (call_id, tool, tool_input, text, before)
        return todo

    def warm(self, body: dict) -> int:
        """Start condensing `body`'s oversized results without waiting for any of them.

        Called below the distillation floor, so the cache fills a few results per turn as
        they arrive instead of all at once on the turn that crosses the floor. Returns how
        many condensations it started or joined."""
        messages = body.get("messages") or []
        oversized = self._oversized(messages)
        if not oversized:
            return 0
        todo = self._todo(messages, oversized)
        for key, (call_id, tool, tool_input, text, before) in todo.items():
            self._start(key, call_id, tool, tool_input, text, before)
        return len(todo)

    def _cooling(self, key: str, now: float) -> bool:
        """Whether this result's last condensation failed too recently to try again."""
        failed_at = self._failed.get(key)
        return failed_at is not None and now - failed_at < self._retry_after

    async def distill(self, body: dict) -> dict:
        """Return `body` with oversized tool results condensed. Never raises.

        Every result still to condense is condensed at once rather than one after
        another: the gate bounds how many calls run together, and a turn waits for the
        slowest result instead of the sum of all of them. Measured: fifteen results in
        sequence held one turn for 10 min 48 s before its own call was made.

        The wait is capped at `turn_budget_seconds`. Results not condensed by then are
        sent raw this turn - compaction and clipping still make the request fit - and
        their condensations carry on, so a later turn finds them cached. Cancelling the
        turn does not cancel them either.
        """
        messages = body.get("messages") or []
        oversized = self._oversized(messages)
        if not oversized:
            return body

        todo = self._todo(messages, oversized)

        # This call's verdicts, kept here as well as in the cache so a body with more
        # results than the cache holds still gets every one of them.
        fresh: dict[str, str | object] = {}
        if todo:
            tasks = {key: self._start(key, *item) for key, item in todo.items()}
            # asyncio.wait, not gather: cancelling this turn must not cancel the work.
            _done, pending = await asyncio.wait(
                list(tasks.values()), timeout=self._turn_budget)
            if pending:
                log.info("distillation: %d of %d result(s) not ready within %.0f s; sent "
                         "raw this turn, still condensing for the next",
                         len(pending), len(tasks), self._turn_budget or 0)
            for key, task in tasks.items():
                if task.done() and not task.cancelled() and task.exception() is None:
                    verdict = task.result()
                    if verdict is not None:
                        fresh[key] = verdict

        saved = 0
        out_messages = []
        for message in messages:
            content = message.get("content")
            if not isinstance(content, list):
                out_messages.append(message)
                continue

            blocks = []
            changed = False
            for block in content:
                found = oversized.get(id(block))
                if found is None:
                    blocks.append(block)
                    continue
                call_id, text, before, key = found
                if key in fresh:
                    condensed = fresh[key]
                else:
                    condensed = self._cache.get(key)
                    if condensed is None:
                        # Failed this turn, or cooling off from an earlier failure.
                        blocks.append(block)
                        continue
                    self._cache.move_to_end(key)
                    self.hits += 1
                if condensed is REJECTED:
                    # The gate rejected this condensation once; the verdict is cached, so
                    # a later turn re-pays neither the model call nor the gate.
                    blocks.append(block)
                    continue

                after = estimate_tokens(condensed)
                saved += before - after
                changed = True
                blocks.append({
                    **block,
                    "content": (
                        f"[Condensed by the bridge from ~{before:,} tokens of output. "
                        f"Identifiers, values and errors were kept verbatim; repetition "
                        f"was compressed.]\n{condensed}"
                    ),
                })

            out_messages.append({**message, "content": blocks} if changed else message)

        if saved:
            log.info(
                "distilled tool results: saved ~%d tokens (%d cached, %d computed)",
                saved, self.hits, self.misses,
            )
            return {**body, "messages": out_messages}
        return body
