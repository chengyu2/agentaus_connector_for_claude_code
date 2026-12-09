"""Per-call notes after the newest message, so the prompt prefix holds (AGENTAUS_STABLE_PREFIX).

Consecutive calls of a tool loop must send the same system prompt and the same earlier
messages, byte for byte, so Agentaus' prompt cache covers them. The ledger, the task list,
the finish nudges and a mid-turn plan change from call to call; they go in a notes block on
the last user message. Ultracode turns, and the setting turned off, keep the old placement.
See tail_notes.py.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import unittest
from unittest import mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx  # noqa: E402

import stub_server  # noqa: E402
from agentaus_bridge import agentaus_turn, plans, server, tail_notes  # noqa: E402
from agentaus_bridge import augment  # noqa: E402
from agentaus_bridge.augment import WRITE_NOW_AFTER_CALLS, guidance_for  # noqa: E402
from agentaus_bridge.config import Settings, settings  # noqa: E402

PAYLOADS: list[dict] = []


class _Upstream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0) or 0)))
        if body.get("tools"):
            PAYLOADS.append(body)
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        chunk = {"choices": [{"index": 0, "delta": {"content": "Done."}, "finish_reason": "stop"}]}
        self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *args):
        pass


TOOLS = [{"name": n, "description": f"The {n} tool.",
          "input_schema": {"type": "object", "properties": {"file_path": {"type": "string"}}}}
         for n in ("Read", "Edit", "Write")]


def loop_body(calls: int, request: str = "fix the bug in app.py") -> dict:
    """A main loop `calls` tool round trips into its turn."""
    messages = [{"role": "user", "content": request}]
    for i in range(calls):
        tid = f"toolu_{i}"
        messages += [
            {"role": "assistant", "content": [
                {"type": "text", "text": f"Reading part {i}."},
                {"type": "tool_use", "id": tid, "name": "Read",
                 "input": {"file_path": f"/tmp/app_{i}.py"}}]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": tid, "content": f"def f{i}(): pass"}]},
        ]
    return {"model": "agentaus", "stream": True, "max_tokens": 100, "system": "You are a coder.",
            "tools": TOOLS, "messages": messages}


def wire(payload: dict) -> list[str]:
    """The payload's messages as the cache sees them: one serialised string each."""
    return [json.dumps(m, sort_keys=True) for m in payload["messages"]]


class TailNotes(unittest.TestCase):
    def test_attached_to_the_last_user_message(self):
        body = loop_body(1)
        out, attached = tail_notes.attach(body, ["ledger here", "", "plan here"])
        self.assertTrue(attached)
        last = out["messages"][-1]["content"]
        self.assertEqual(last[0]["type"], "tool_result")
        self.assertTrue(last[-1]["text"].startswith(tail_notes.MARK))
        self.assertIn("ledger here\n\nplan here", last[-1]["text"])
        self.assertEqual(len(body["messages"][-1]["content"]), 1, "the input was changed")

    def test_a_string_message_becomes_blocks(self):
        out, attached = tail_notes.attach({"messages": [{"role": "user", "content": "hi"}]},
                                          ["note"])
        self.assertTrue(attached)
        self.assertEqual(out["messages"][0]["content"][0], {"type": "text", "text": "hi"})

    def test_attaching_again_replaces_the_old_notes(self):
        once, _ = tail_notes.attach(loop_body(1), ["first"])
        twice, _ = tail_notes.attach(once, ["second"])
        texts = [b.get("text", "") for b in twice["messages"][-1]["content"]]
        self.assertEqual(sum(t.startswith(tail_notes.MARK) for t in texts), 1)
        self.assertIn("second", texts[-1])
        self.assertEqual(tail_notes.strip(twice)["messages"], loop_body(1)["messages"])

    def test_not_attached_after_an_assistant_prefill(self):
        body = {"messages": [{"role": "user", "content": "hi"},
                             {"role": "assistant", "content": "Sure"}]}
        out, attached = tail_notes.attach(body, ["note"])
        self.assertFalse(attached)
        self.assertEqual(out, body)

    def test_nothing_to_attach(self):
        body = loop_body(1)
        self.assertEqual(tail_notes.attach(body, ["", "  "]), (body, False))
        self.assertIs(tail_notes.strip(body), body)


class WriteNowNote(unittest.TestCase):
    def test_left_out_of_the_guidance_on_request(self):
        body = loop_body(WRITE_NOW_AFTER_CALLS + 1)
        with mock.patch.object(augment, "write_now_note", return_value="\nWRITE-NOW-MARK\n"):
            self.assertIn("WRITE-NOW-MARK", guidance_for(body))
            self.assertNotIn("WRITE-NOW-MARK", guidance_for(body, write_now=False))


class Defaults(unittest.TestCase):
    def test_defaults(self):
        fresh = Settings()
        self.assertTrue(fresh.agentaus_stable_prefix)
        self.assertEqual(fresh.agentaus_plan_wait_seconds, 10.0)


class ConsecutiveCallsShareTheirPrefix(unittest.TestCase):
    NAMES = ("agentaus_base_url", "agentaus_api_key", "agentaus_self_review",
             "agentaus_thinking", "agentaus_grounding_check", "agentaus_syntax_check",
             "agentaus_search", "agentaus_web_search", "agentaus_inventory", "agentaus_zoom",
             "agentaus_investigate", "agentaus_correction_rounds", "agentaus_finish_gate",
             "agentaus_stable_prefix", "agentaus_tool_ledger")

    @classmethod
    def setUpClass(cls):
        cls.stub = stub_server.start(_Upstream, ThreadingHTTPServer)

    @classmethod
    def tearDownClass(cls):
        stub_server.stop(cls.stub)

    def setUp(self):
        self._saved = {n: getattr(settings, n) for n in self.NAMES}
        settings.agentaus_base_url = stub_server.url(self.stub)
        settings.agentaus_api_key = "test-key"
        for n in ("agentaus_self_review", "agentaus_grounding_check", "agentaus_syntax_check",
                  "agentaus_search", "agentaus_web_search", "agentaus_inventory",
                  "agentaus_zoom", "agentaus_investigate", "agentaus_thinking",
                  "agentaus_finish_gate"):
            setattr(settings, n, False)
        settings.agentaus_correction_rounds = 0
        settings.agentaus_stable_prefix = True
        settings.agentaus_tool_ledger = True
        PAYLOADS.clear()
        plans.clear()

    def tearDown(self):
        for n, v in self._saved.items():
            setattr(settings, n, v)
        plans.clear()

    def _send(self, bodies):
        from starlette.requests import Request

        async def go():
            server.app.state.client = httpx.AsyncClient()
            try:
                for body in bodies:
                    request = Request({"type": "http", "app": server.app, "headers": [
                        (b"x-claude-code-session-id", b"prefix-session")]})
                    response = await agentaus_turn._handle_agentaus(request, body, "agentaus", True)
                    async for _ in response.body_iterator:
                        pass
            finally:
                await server.app.state.client.aclose()

        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(go())
        finally:
            loop.close()
        return PAYLOADS

    def test_the_earlier_call_is_a_prefix_of_the_next(self):
        first, second = self._send([loop_body(2), loop_body(3)])
        a, b = wire(first), wire(second)
        self.assertEqual(a[0], b[0], "the system prompt changed between calls")
        # Everything but the first call's notes is the start of the second call.
        self.assertIn(tail_notes.MARK, a[-1])
        self.assertEqual(a[:-1], b[:len(a) - 1])

    def test_the_ledger_rides_after_the_newest_message(self):
        (payload,) = self._send([loop_body(2)])
        system = payload["messages"][0]
        self.assertEqual(system["role"], "system")
        self.assertNotIn("Tools already run", system["content"])
        last = payload["messages"][-1]
        self.assertEqual(last["role"], "user")
        self.assertIn(tail_notes.MARK, last["content"])
        self.assertIn("Tools already run", last["content"])
        self.assertEqual(payload["messages"][-2]["role"], "tool")

    def test_the_write_now_note_rides_after_the_newest_message(self):
        marker = "\nWRITE-NOW-MARK\n"
        with mock.patch.object(augment, "write_now_note", return_value=marker), \
                mock.patch.object(agentaus_turn, "write_now_note", return_value=marker):
            (payload,) = self._send([loop_body(2)])
        self.assertNotIn("WRITE-NOW-MARK", payload["messages"][0]["content"])
        self.assertIn("WRITE-NOW-MARK", payload["messages"][-1]["content"])

    def test_off_keeps_the_ledger_in_the_system_prompt(self):
        settings.agentaus_stable_prefix = False
        (payload,) = self._send([loop_body(2)])
        self.assertIn("Tools already run", payload["messages"][0]["content"])
        self.assertNotIn(tail_notes.MARK, json.dumps(payload))

    def test_an_ultracode_main_loop_keeps_its_prefix_too(self):
        # Measured: an ultracode main loop with its notes in the system prompt had 21% of
        # its prompts cached, against 68% for the other sessions.
        first, second = self._send([loop_body(2, request="ultracode: fix the bug in app.py"),
                                    loop_body(3, request="ultracode: fix the bug in app.py")])
        a, b = wire(first), wire(second)
        self.assertNotIn("Tools already run", first["messages"][0]["content"])
        self.assertIn(tail_notes.MARK, a[-1])
        self.assertIn("Tools already run", a[-1])
        self.assertEqual(a[0], b[0], "the system prompt changed between calls")
        self.assertEqual(a[:-1], b[:len(a) - 1])

    def test_a_graph_agent_keeps_the_old_placement(self):
        from agentaus_bridge import graph
        (payload,) = self._send([loop_body(2, request=f"{graph.MARK} Survey the project")])
        self.assertNotIn(tail_notes.MARK, json.dumps(payload))


if __name__ == "__main__":
    unittest.main()
