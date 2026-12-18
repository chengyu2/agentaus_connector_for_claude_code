"""Failover from the primary Agentaus server to a second one (for example rnd-02).

Measured (7-8 Dec 2026): agentaus.com.au "sent nothing for 120s" 15 times and answered
InternalServerErrors, and every bridge client stalled behind it, while GovBot already had a
second Agentaus server (rnd-02) the bridge could not use.

- **Off unless configured:** `AGENTAUS_FALLBACK_BASE_URL` and `AGENTAUS_FALLBACK_API_KEY` both
  set. Otherwise every call goes to the primary exactly as before.
- **Per-server limits:** each server has its own adaptive limit (`throttle.limit(name)`, the
  fallback's ceiling is `AGENTAUS_FALLBACK_CONCURRENCY`) and its own health record, so one slow
  server does not narrow the other.
- **When:** a session goes to the fallback when the primary is down (`throttle.Health.down`:
  gateway failures in a row with no success, or a 402), or when it starts while every primary
  slot is taken and the fallback has one free.
- **Sticky sessions:** a Claude Code session stays on the server it started on, so the
  upstream's prompt cache keeps working. It moves only when its server is down and the other
  is not.

The choice is made in `throttle.LimitedTransport`, beneath every caller, so main turns, graph
agents and the bridge's helper calls all fail over the same way. The session comes from
`SESSION`, set by the server for each client request.
"""
from __future__ import annotations

import contextvars
import logging
from collections import OrderedDict

import httpx

from . import throttle
from .config import settings
from .throttle import FALLBACK, PRIMARY

log = logging.getLogger("agentaus-bridge")

# The client session the current request serves ("" when none: a background call).
SESSION: contextvars.ContextVar[str] = contextvars.ContextVar("upstream_session", default="")

_MAX_PINS = 2000
_pins: "OrderedDict[str, str]" = OrderedDict()


def enabled() -> bool:
    return bool(settings.agentaus_fallback_url)


def reset() -> None:
    """Forget every session's server. For tests."""
    _pins.clear()


def _saturated(name: str) -> bool:
    gate = throttle.limit(name)
    return gate.busy >= gate.limit


def choose(session: str = "") -> str:
    """The server for a call from `session`: PRIMARY or FALLBACK (see the module notes)."""
    if not enabled():
        return PRIMARY
    primary_down, fallback_down = throttle.health(PRIMARY).down, throttle.health(FALLBACK).down
    pinned = _pins.get(session) if session else None
    if pinned == PRIMARY and primary_down and not fallback_down:
        chosen = FALLBACK
    elif pinned == FALLBACK and fallback_down and not primary_down:
        chosen = PRIMARY
    elif pinned is not None:
        chosen = pinned
    elif primary_down and not fallback_down:
        chosen = FALLBACK
    elif _saturated(PRIMARY) and not fallback_down and not _saturated(FALLBACK):
        chosen = FALLBACK
    else:
        chosen = PRIMARY
    if session:
        if pinned is not None and chosen != pinned:
            log.warning("session %s moves to the %s Agentaus server: the %s one is down",
                        session[:8], chosen, pinned)
        elif pinned is None and chosen == FALLBACK:
            log.info("session %s starts on the fallback Agentaus server (primary %s)",
                     session[:8], "down" if primary_down else "busy")
        _pins[session] = chosen
        _pins.move_to_end(session)
        while len(_pins) > _MAX_PINS:
            _pins.popitem(last=False)
    return chosen


def _fails_over(url: httpx.URL) -> bool:
    """Only the primary's completions endpoint has a twin on the fallback server. Anything else
    on the primary - the Doc Hub REST API (`/api/v1/datasets/...`), whether the bridge's own
    `doc_hub.py` or a pass-through caller's - stays there: `redirect` would otherwise turn it into
    a completions call on the fallback, and the datasets live only on the primary."""
    return str(url.copy_with(query=None)).rstrip("/") == settings.agentaus_url.rstrip("/")


def redirect(request: httpx.Request) -> httpx.Request:
    """`request`, sent to the fallback server with the fallback's key."""
    url = httpx.URL(settings.agentaus_fallback_url)
    if request.url.query:
        url = url.copy_with(query=request.url.query)
    headers = request.headers.copy()
    headers["Host"] = url.netloc.decode("ascii")
    if "authorization" in headers:
        headers["Authorization"] = f"Bearer {settings.agentaus_fallback_api_key}"
    return httpx.Request(request.method, url, headers=headers, stream=request.stream,
                         extensions=request.extensions)


def route(request: httpx.Request) -> tuple[str, httpx.Request]:
    """The server name for `request` and the request to send. Anything that is not a call to
    the primary's completions endpoint (or failover off) passes through on the primary's limit."""
    if not enabled() or not _fails_over(request.url):
        return PRIMARY, request
    name = choose(SESSION.get())
    return name, (redirect(request) if name == FALLBACK else request)


def snapshot() -> dict | None:
    """The fallback server for /healthz/upstream, or None when failover is off."""
    if not enabled():
        return None
    gate = throttle.limit(FALLBACK)
    return {"url": settings.agentaus_fallback_url,
            "sessions": sum(1 for v in _pins.values() if v == FALLBACK),
            **throttle.health(FALLBACK).snapshot(gate.limit, gate.ceiling, gate.busy)}
