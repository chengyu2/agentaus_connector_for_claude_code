"""Failover to a second Agentaus server (upstreams.py): off unless configured, per-server
limits and health, sticky sessions. Fake servers only (httpx.MockTransport)."""
import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx  # noqa: E402

from agentaus_bridge import throttle, upstreams  # noqa: E402
from agentaus_bridge.config import settings  # noqa: E402
from agentaus_bridge.throttle import FALLBACK, PRIMARY  # noqa: E402

PRIMARY_BASE = "https://primary.example"
FALLBACK_BASE = "https://rnd-02.example"
PATH = "/api/v1/chat/completions"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def run(coro):
    return asyncio.run(coro)


class Failover(unittest.TestCase):
    def setUp(self):
        throttle.reset()
        upstreams.reset()
        self.addCleanup(throttle.reset)
        self.addCleanup(upstreams.reset)
        for name, value in (("agentaus_base_url", PRIMARY_BASE), ("agentaus_path", PATH),
                            ("agentaus_fallback_base_url", FALLBACK_BASE),
                            ("agentaus_fallback_path", ""),
                            ("agentaus_fallback_api_key", "fallback-test-key"),
                            ("agentaus_fallback_concurrency", 3),
                            ("agentaus_upstream_concurrency", 6)):
            patcher = mock.patch.object(settings, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.clock = Clock()
        throttle._healths[PRIMARY] = throttle.Health(clock=self.clock)
        throttle._healths[FALLBACK] = throttle.Health(clock=self.clock)
        self.seen: list[tuple[str, str]] = []

    def take_primary_down(self):
        self.clock.t += throttle.Health.DOWN_QUIET_S + 1
        for _ in range(throttle.Health.DOWN_AFTER):
            throttle.health(PRIMARY).record("fail", 524, 125.0, 6)
        self.assertTrue(throttle.health(PRIMARY).down)

    def handler(self, primary_status=200):
        def answer(request: httpx.Request) -> httpx.Response:
            self.seen.append((request.url.host, request.headers.get("authorization", "")))
            if request.url.host == "primary.example":
                return httpx.Response(primary_status, json={"id": "p"})
            return httpx.Response(200, json={"id": "f"})
        return answer

    async def post(self, session: str, handler):
        transport = throttle.LimitedTransport(httpx.MockTransport(handler))
        async with httpx.AsyncClient(transport=transport) as c:
            upstreams.SESSION.set(session)
            return await c.post(PRIMARY_BASE + PATH, json={"m": 1},
                                headers={"Authorization": "Bearer primary-test-key"})

    def test_off_unless_both_the_fallback_url_and_key_are_set(self):
        with mock.patch.object(settings, "agentaus_fallback_api_key", ""):
            self.assertFalse(upstreams.enabled())
            self.assertEqual(settings.agentaus_fallback_url, "")
            self.take_primary_down()
            request = httpx.Request("POST", PRIMARY_BASE + PATH)
            self.assertEqual(upstreams.route(request), (PRIMARY, request))
            self.assertIsNone(upstreams.snapshot())
        self.assertEqual(settings.agentaus_fallback_url, FALLBACK_BASE + PATH)

    def test_a_down_primary_sends_the_next_turn_to_the_fallback_with_its_own_key(self):
        r = run(self.post("s-healthy", self.handler()))
        self.assertEqual(r.json()["id"], "p")
        # The primary keeps failing: three 524s, no success for over two minutes.
        self.clock.t += throttle.Health.DOWN_QUIET_S + 1
        for _ in range(throttle.Health.DOWN_AFTER):
            r = run(self.post("s-healthy", self.handler(primary_status=524)))
            self.assertEqual(r.status_code, 524)
        self.assertTrue(throttle.health(PRIMARY).down)
        self.seen.clear()
        r = run(self.post("s-new", self.handler(primary_status=524)))
        self.assertEqual((r.status_code, r.json()["id"]), (200, "f"))
        self.assertEqual(self.seen, [("rnd-02.example", "Bearer fallback-test-key")])
        # The session that started on the primary moves too: its server is down.
        self.assertEqual(upstreams.choose("s-healthy"), FALLBACK)
        # The primary's failures cut only the primary's limit.
        self.assertLess(throttle.limit(PRIMARY).limit, 6)
        self.assertEqual(throttle.limit(FALLBACK).limit, 3)
        self.assertEqual(throttle.health(FALLBACK).snapshot(3, 3)["ok_10m"], 1)

    def test_sessions_stay_on_their_server_so_the_prompt_cache_keeps_working(self):
        self.assertEqual(upstreams.choose("a"), PRIMARY)
        self.take_primary_down()
        self.assertEqual(upstreams.choose("b"), FALLBACK)
        self.assertEqual(upstreams.choose("a"), FALLBACK, "a's server is down: it moves")
        throttle.health(PRIMARY).record("ok", 200, 1.0, 6)   # the primary is back
        self.assertFalse(throttle.health(PRIMARY).down)
        self.assertEqual(upstreams.choose("b"), FALLBACK, "b stays where its cache is")
        self.assertEqual(upstreams.choose("a"), FALLBACK, "a stays where it moved to")
        self.assertEqual(upstreams.choose("c"), PRIMARY, "a new session starts on the primary")
        # Both down: a session stays where it is rather than bouncing.
        for name in (PRIMARY, FALLBACK):
            throttle.health(name)._enter_down(self.clock(), "test")
        self.assertEqual((upstreams.choose("b"), upstreams.choose("c")), (FALLBACK, PRIMARY))

    def test_a_new_session_starts_on_the_fallback_while_every_primary_slot_is_taken(self):
        primary = throttle.limit(PRIMARY)
        self.assertEqual((primary.ceiling, throttle.limit(FALLBACK).ceiling), (6, 3))

        async def fill(gate, n):
            for _ in range(n):
                await gate.acquire()

        run(fill(primary, primary.limit))
        self.assertEqual(upstreams.choose("busy-1"), FALLBACK)
        fallback = throttle.limit(FALLBACK)
        run(fill(fallback, fallback.limit))
        self.assertEqual(upstreams.choose("busy-2"), PRIMARY, "both full: queue on the primary")
        self.assertEqual(upstreams.choose("busy-1"), FALLBACK, "still sticky")
        snap = upstreams.snapshot()
        self.assertEqual((snap["url"], snap["sessions"], snap["ceiling"]), (FALLBACK_BASE + PATH, 1, 3))

    def test_other_hosts_and_background_calls_pass_through(self):
        anthropic = httpx.Request("POST", "https://api.anthropic.example/v1/messages")
        self.take_primary_down()
        self.assertEqual(upstreams.route(anthropic), (PRIMARY, anthropic))
        name, sent = upstreams.route(httpx.Request("POST", PRIMARY_BASE + PATH))
        self.assertEqual((name, sent.url.host), (FALLBACK, "rnd-02.example"))
        self.assertEqual(sent.headers["host"], "rnd-02.example")
        self.assertNotIn("", upstreams._pins, "a call with no session is never pinned")



    def test_doc_hub_calls_stay_on_the_primary_even_when_it_is_down(self):
        """The datasets live only on the primary: a Doc Hub call (the bridge's own, or GovBot's
        through the pass-through) must never become a completions call on the fallback."""
        self.take_primary_down()
        for method, path in (("GET", "/api/v1/datasets/abc/documents"),
                             ("POST", "/api/v1/datasets/abc/search"),
                             ("GET", "/api/v1/models")):
            request = httpx.Request(method, PRIMARY_BASE + path)
            self.assertEqual(upstreams.route(request), (PRIMARY, request), path)
        name, sent = upstreams.route(httpx.Request("POST", PRIMARY_BASE + PATH + "?x=1"))
        self.assertEqual((name, sent.url.host, sent.url.query), (FALLBACK, "rnd-02.example", b"x=1"))


class OutageClockWithFailover(unittest.TestCase):
    """throttle.down_total() is what turn deadlines leave out: with a fallback answering, a
    down primary is not an outage."""

    def setUp(self):
        throttle.reset()
        self.addCleanup(throttle.reset)
        self.clock = Clock()
        throttle._healths[PRIMARY] = throttle.Health(clock=self.clock)
        throttle._healths[FALLBACK] = throttle.Health(clock=self.clock)

    def outage(self, name, start, end=None):
        h = throttle.health(name)
        self.clock.t = start
        h._enter_down(start, "test")
        if end is not None:
            self.clock.t = end
            h.record("ok", 200, 1.0, 1)

    def test_without_failover_the_primary_alone_counts(self):
        with mock.patch.object(settings, "agentaus_fallback_api_key", ""):
            self.outage(PRIMARY, 1000, 1300)
            self.assertAlmostEqual(throttle.down_total(), 300)

    def test_with_failover_only_time_both_servers_were_down_counts(self):
        with mock.patch.object(settings, "agentaus_fallback_base_url", FALLBACK_BASE), \
                mock.patch.object(settings, "agentaus_fallback_api_key", "fallback-test-key"):
            self.outage(PRIMARY, 1000, 1300)
            self.assertEqual(throttle.down_total(), 0.0, "the fallback answered throughout")
            self.outage(PRIMARY, 2000)              # down from 2000, still down
            self.outage(FALLBACK, 2100, 2150)       # both down 2100-2150
            self.clock.t = 2400
            self.assertAlmostEqual(throttle.down_total(), 50)
            self.outage(FALLBACK, 2500)             # both down from 2500 on
            self.clock.t = 2560
            self.assertAlmostEqual(throttle.down_total(), 110)


class FailoverKeepsTheGovBotLaneAndTheRepeatGuard(unittest.TestCase):
    """A request marked x-govbot-agentaus-only whose primary is down goes to the fallback
    Agentaus server - never to Anthropic - and the repeat guard still answers a repeat."""

    def setUp(self):
        import test_round_limit as rl
        from agentaus_bridge import passthrough, repeat_guard, server
        from test_repeat_guard import GREP, body_with, ran
        self.rl, self.passthrough, self.repeat_guard, self.server = rl, passthrough, repeat_guard, server
        self.GREP, self.body_with, self.ran = GREP, body_with, ran
        loop = rl._Loop("run")
        loop.setUp()
        self.addCleanup(loop.tearDown)
        self.loop = loop
        upstreams.reset()
        self.addCleanup(upstreams.reset)
        self.stub = loop.tool_stub(self.behave)            # sets agentaus_base_url to the stub
        fallback = self.stub.url
        for name, value in (("agentaus_base_url", "http://127.0.0.1:9"),   # the primary: nothing listens
                            ("agentaus_fallback_base_url", fallback),
                            ("agentaus_fallback_path", ""),
                            ("agentaus_fallback_api_key", "fallback-test-key"),
                            ("agentaus_repeat_limit", 2),
                            ("passthrough_enabled", True),
                            ("agentaus_self_review", False)):
            patcher = mock.patch.object(settings, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        throttle.health(PRIMARY)._enter_down(throttle.health(PRIMARY)._clock(), "test")

    @staticmethod
    def behave(payload):
        from agentaus_bridge import repeat_guard
        if repeat_guard.MARK in str(payload.get("messages")):
            return {"tool_calls": [("Read", {"file_path": "/tmp/server.py"})]}
        return {"tool_calls": [("Bash", {"command": "grep -n def_route server.py",
                                         "description": "Read the route"})]}

    def test_the_marked_request_fails_over_to_agentaus_and_is_guarded(self):
        from fastapi.testclient import TestClient

        async def no_anthropic(*a, **k):
            raise AssertionError("a GovBot request reached the passthrough")

        body = {"model": "claude-opus-5-5", "max_tokens": 200, "stream": False,
                "tools": [self.rl.tool("Bash"), self.rl.tool("Read")],
                "messages": self.body_with(self.ran("a", self.GREP, "322: def _route"),
                                           self.ran("b", self.GREP, "322: def _route"))["messages"]}
        with mock.patch.object(self.server, "_passthrough", no_anthropic), \
                TestClient(self.server.app) as client:
            r = client.post("/v1/messages", json=body,
                            headers={self.passthrough.AGENTAUS_ONLY_HEADER: "1",
                                     "x-claude-code-session-id": "govbot-s1"})
        self.assertEqual(r.status_code, 200, r.text)
        # Served by the fallback stub: the repeat was corrected, then the model moved on.
        self.assertEqual(len(self.stub.calls), 2)
        self.assertIn(self.repeat_guard.MARK, str(self.stub.calls[-1]["messages"]))
        tools = [b.get("name") for b in r.json()["content"] if b["type"] == "tool_use"]
        self.assertEqual(tools, ["Read"])
        self.assertEqual(upstreams.choose("govbot-s1"), FALLBACK)


if __name__ == "__main__":
    unittest.main()
