"""Failover to a second Agentaus server (upstreams.py): off unless configured, per-server
limits and health, sticky sessions. Fake servers only (httpx.MockTransport)."""
import asyncio
import unittest
from unittest import mock

import httpx

from agentaus_bridge import throttle, upstreams
from agentaus_bridge.config import settings
from agentaus_bridge.throttle import FALLBACK, PRIMARY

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


if __name__ == "__main__":
    unittest.main()
