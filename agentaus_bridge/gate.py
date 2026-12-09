"""One process-wide limit on bridge-initiated Agentaus calls.

The bridge makes Agentaus calls the user never asked for: summarising the head of a
long conversation, checking its own summary for gaps, reviewing an answer, expanding a
search query, and reading each chunk of a haystack. Left unbounded these fan out to
hundreds of concurrent requests against one upstream.

The cap is deliberately **global** rather than per-component. Per-component limits look
tidy and are not: two components each capped at 6 permit 12, and the number that
actually matters - how hard the bridge hits Agentaus - is then a property of which
features happen to be enabled rather than of any setting.

What this must NOT guard is the main turn's own upstream call. That call is the user's
actual request; queueing it behind background work would turn a busy gate into a
visible stall, which is the exact failure the streaming path was restructured to avoid.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time

from .config import settings

log = logging.getLogger("agentaus-bridge")

_gate: "_PriorityGate | None" = None
_gate_loop: asyncio.AbstractEventLoop | None = None

# Waiting is normal; waiting a long time is worth knowing about, because it is the
# difference between "the model is slow" and "the bridge is queued behind itself".
_SLOW_WAIT_SECONDS = 1.0


def gate() -> asyncio.Semaphore:
    """The shared semaphore, created on first use inside a running loop.

    Not a module-level instance: on Python 3.9 `asyncio.Semaphore()` binds to the
    running loop at construction time, so one built at import would bind to whichever
    loop happened to be current then - or to none at all. This venv is 3.9.6.

    Rebound if the loop changes, which happens between tests: each `asyncio.run()`
    creates and closes its own loop, and a semaphore held over from a closed one
    raises rather than blocking.
    """
    global _gate, _gate_loop
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:  # no current loop - let the caller's own failure surface
        loop = None
    if _gate is None or loop is not _gate_loop or _gate.capacity != max_concurrency():
        _gate = _PriorityGate(max_concurrency())
        _gate_loop = loop
    return _gate


def max_concurrency() -> int:
    """How many bridge-initiated calls may be in flight at once.

    AGENTAUS_SUMMARY_CONCURRENCY is honoured when AGENTAUS_MAX_CONCURRENCY was not set,
    so an existing .env keeps working, but it is no longer the name to use: it predates
    there being anything to run concurrently other than summarisation.
    """
    if settings.max_concurrency_is_explicit:
        return max(1, settings.agentaus_max_concurrency)
    if settings.summary_concurrency_is_explicit:
        log.info(
            "AGENTAUS_SUMMARY_CONCURRENCY=%d is deprecated; it now caps every "
            "bridge-initiated Agentaus call. Prefer AGENTAUS_MAX_CONCURRENCY.",
            settings.agentaus_summary_concurrency,
        )
        return max(1, settings.agentaus_summary_concurrency)
    return max(1, settings.agentaus_max_concurrency)


def reset() -> None:
    """Drop the cached semaphore. For tests, which would otherwise inherit a gate
    bound to a closed loop and sized from a previous case's settings."""
    global _gate, _gate_loop
    _gate, _gate_loop = None, None


class _PriorityGate:
    """Capacity with a queue that is not first-come-first-served.

    Not every bridge call is equally urgent, and a plain semaphore cannot express that.
    A search chunk is inside a tool the model is blocked on - the user is watching a
    cursor. The second pass that checks a summary for gaps, or the review that critiques
    an answer, improves quality and can wait: neither is required for the turn to be
    correct.

    With one FIFO queue a burst of background work delays the calls a user is waiting on,
    which is how a run comes to spend 1236 waits on slots while the thing being waited
    for is a quality pass nobody asked for. Urgent waiters are served first here, and
    background waiters take what is left.

    Within one priority, a waiter whose owner already holds several slots yields to a
    waiter whose owner holds fewer: one large search queues dozens of excerpt reads, and
    a small search arriving later must not wait behind all of them.
    """

    __slots__ = ("_capacity", "_free", "_waiters", "_sequence", "_held")

    def __init__(self, capacity: int) -> None:
        self._capacity = capacity
        self._free = capacity
        # Waiters as a list of [priority, arrival, future, owner]. With at most a few
        # dozen waiters a linear scan on each hand-off is simpler than a heap, and the
        # scan is required anyway: the fairness key includes how many slots the owner
        # holds right now, which changes while waiters sit queued. Cancelled waiters are
        # left in place (their future is `done`) and swept lazily.
        self._waiters: list = []
        self._sequence = 0
        # Slots each owner holds right now; an owner with no entry holds 0.
        self._held: dict = {}

    @property
    def capacity(self) -> int:
        return self._capacity

    async def acquire(self, priority: int, owner=None) -> None:
        if self._free > 0:
            # With lazy deletion a cancelled waiter can sit in the queue; a new acquire
            # must sweep it before taking a free slot, or the fast path would wait
            # behind a waiter nobody is going to release for.
            self._discard_dead()
        if self._free > 0 and not self._waiters:
            self._free -= 1
            if owner is not None:
                self._held[owner] = self._held.get(owner, 0) + 1
            return
        loop = asyncio.get_event_loop()
        future = loop.create_future()
        self._sequence += 1
        self._waiters.append([priority, self._sequence, future, owner])
        try:
            await future
        except asyncio.CancelledError:
            # Cancelled while queued: leave no ghost waiter behind, and if a slot was
            # handed to us in the same tick, pass it on rather than leaking capacity.
            if future.done() and not future.cancelled():
                self._release_one(owner)
            else:
                # Still queued and nothing will ever await it. Mark it dead rather
                # than leaving a pending future in the queue: a release would otherwise
                # "serve" it and consume a slot nobody ever holds.
                future.cancel()
            raise

    def release(self, owner=None) -> None:
        self._release_one(owner)

    def _discard_dead(self) -> None:
        """Drop cancelled waiters from the queue.

        Lazy deletion: entries whose future is `done` are never served, so they are
        removed here - and only here, and only when they would otherwise block a live
        waiter or a free slot.
        """
        self._waiters = [w for w in self._waiters if not w[2].done()]

    def _release_one(self, owner=None) -> None:
        if owner is not None:
            held = self._held.get(owner, 0) - 1
            if held > 0:
                self._held[owner] = held
            else:
                self._held.pop(owner, None)
        live = [w for w in self._waiters if not w[2].done()]
        if live:
            best = min(
                live,
                key=lambda w: (w[0], 0 if w[3] is None else self._held.get(w[3], 0), w[1]),
            )
            self._waiters.remove(best)
            best[2].set_result(None)
            if best[3] is not None:
                self._held[best[3]] = self._held.get(best[3], 0) + 1
            return
        self._free = min(self._capacity, self._free + 1)


# Lower number wins. Background work yields to anything a turn is actually waiting on.
URGENT = 0
NORMAL = 1
BACKGROUND = 2

_PRIORITIES = {"urgent": URGENT, "normal": NORMAL, "background": BACKGROUND}


class _Held:
    """Async context manager that acquires the gate and reports a long wait."""

    __slots__ = ("_label", "_priority", "_started", "_token", "_owner")

    def __init__(self, label: str, priority: str, owner=None) -> None:
        self._label = label
        self._priority = _PRIORITIES.get(priority, NORMAL)
        self._started = 0.0
        self._token = None
        self._owner = owner

    async def __aenter__(self) -> "_Held":
        self._started = time.monotonic()
        await gate().acquire(self._priority, self._owner)
        if self._priority == BACKGROUND:
            # The upstream limit leaves a reserve of slots to the turns clients wait on.
            from .throttle import BACKGROUND as background_call
            self._token = background_call.set(True)
        waited = time.monotonic() - self._started
        if waited >= _SLOW_WAIT_SECONDS:
            log.info(
                "%s waited %.1fs for a slot (cap %d) - the bridge is queued behind "
                "its own background work", self._label, waited, max_concurrency(),
            )
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._token is not None:
            from .throttle import BACKGROUND as background_call
            with contextlib.suppress(ValueError):
                background_call.reset(self._token)
            self._token = None
        gate().release(self._owner)


def hold(label: str = "helper call", priority: str = "normal", owner=None) -> _Held:
    """`async with hold("search", "urgent"):` around one bridge-initiated call.

    "urgent"     - a turn is blocked on this; serve it first.
    "normal"     - the default.
    "background" - improves quality but the turn is correct without it, so it yields.

    `owner` groups calls that belong to one logical request (one search's excerpt
    reads); within a priority, an owner already holding slots yields to one holding
    fewer, so a small search is not buried behind a large one.
    """
    return _Held(label, priority, owner)
