"""The repeat guard (repeat_guard.py) and GovBot's Agentaus-only lane (x-govbot-agentaus-only).

Measured on 9 Dec 2026: forced onto Agentaus, a Claude Code session ran one `grep` 57 times in
a row with the same result each time. And GovBot's bridge runs must never reach Anthropic,
even while passthrough stays on for the user's own Claude sessions.
"""

from __future__ import annotations

import asyncio
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402

from agentaus_bridge import passthrough, repeat_guard, server  # noqa: E402
from agentaus_bridge.config import settings  # noqa: E402

from test_bridge_robust import tool, user  # noqa: E402
from test_round_limit import MODES, _Loop, events_of  # noqa: E402

GREP = {"command": "grep -n def_route server.py", "description": "Read the route"}


def ran(call_id: str, args: dict, result: str, name: str = "Bash") -> list:
    return [{"role": "assistant", "content": [
                {"type": "tool_use", "id": call_id, "name": name, "input": args}]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": call_id, "content": result}]}]


def body_with(*turns) -> dict:
    messages = [user("why is the route wrong? fix it")]
    for t in turns:
        messages += t
    return {"messages": messages}


class Detection(unittest.TestCase):
    def call(self, args=GREP, name="Bash"):
        return {"id": "new", "name": name, "arguments": dict(args)}

    def test_a_third_identical_call_with_identical_results_is_refused(self):
        body = body_with(ran("a", GREP, "322: def _route"), ran("b", GREP, "322: def _route"))
        out = repeat_guard.repeated_calls([self.call()], body, 2)
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0][1].startswith(repeat_guard.MARK))
        self.assertIn("2 times", out[0][1])

    def test_a_second_call_is_still_allowed(self):
        body = body_with(ran("a", GREP, "322: def _route"))
        self.assertEqual(repeat_guard.repeated_calls([self.call()], body, 2), [])

    def test_a_changed_description_does_not_hide_a_repeat(self):
        other = {**GREP, "description": "Look at the route again"}
        body = body_with(ran("a", GREP, "same"), ran("b", other, "same"))
        self.assertEqual(len(repeat_guard.repeated_calls([self.call()], body, 2)), 1)

    def test_polling_whose_results_change_is_progress(self):
        tail = {"command": "tail -3 build.log"}
        body = body_with(ran("a", tail, "compiling 10/90"), ran("b", tail, "compiling 40/90"))
        self.assertEqual(repeat_guard.repeated_calls([self.call(tail)], body, 2), [])

    def test_a_different_call_in_between_breaks_the_run(self):
        body = body_with(ran("a", GREP, "same"), ran("e", {"file_path": "/x"}, "ok", "Read"),
                         ran("b", GREP, "same"))
        self.assertEqual(repeat_guard.repeated_calls([self.call()], body, 2), [])

    def test_different_arguments_are_not_a_repeat(self):
        body = body_with(ran("a", GREP, "same"), ran("b", GREP, "same"))
        self.assertEqual(repeat_guard.repeated_calls(
            [self.call({"command": "grep -n def_passthrough server.py"})], body, 2), [])

    def test_a_call_with_no_result_yet_is_not_judged(self):
        body = body_with(ran("a", GREP, "same"))
        body["messages"].append({"role": "assistant", "content": [
            {"type": "tool_use", "id": "b", "name": "Bash", "input": GREP}]})
        self.assertEqual(repeat_guard.repeated_calls([self.call()], body, 2), [])

    def test_limit_zero_turns_it_off(self):
        body = body_with(ran("a", GREP, "same"), ran("b", GREP, "same"))
        self.assertEqual(repeat_guard.repeated_calls([self.call()], body, 0), [])

    def test_list_results_and_string_arguments_are_read(self):
        body = body_with(ran("a", GREP, [{"type": "text", "text": "same"}]),
                         ran("b", GREP, [{"type": "text", "text": "same"}]))
        call = {"id": "n", "name": "Bash", "arguments": '{"command": "grep -n def_route server.py"}'}
        self.assertEqual(len(repeat_guard.repeated_calls([call], body, 2)), 1)

    def test_drop_repeats_keeps_other_calls(self):
        rep, other = self.call(), self.call({"command": "ls"})
        kept, dropped = repeat_guard.drop_repeats(
            [rep, other], [(rep, repeat_guard.MARK + " ..."), (other, "malformed")])
        self.assertEqual((kept, dropped), ([other], 1))

    def test_dropped_names_names_the_dropped_calls_from_their_arguments(self):
        """Read off the list from before the drop, and off `arguments` (a JSON string on
        the wire): reading the kept list, or `input`, always said "the repeated call"."""
        rep = {"id": "r", "name": "Bash", "arguments": '{"command": "grep -n def_route server.py"}'}
        other = self.call({"command": "ls"})
        kept, _ = repeat_guard.drop_repeats(
            [rep, other], [(rep, repeat_guard.MARK + " ..."), (other, "malformed")])
        names = repeat_guard.dropped_names([rep, other], kept)
        self.assertEqual(names, 'Bash({"command": "grep -n def_route server.py"})')
        self.assertEqual(repeat_guard.dropped_names([other], [other]), "the repeated call")


class EndToEnd(_Loop):
    """Through the bridge: the repeat is corrected, then dropped once rounds run out."""

    def setUp(self):
        super().setUp()
        self.saved["agentaus_repeat_limit"] = settings.agentaus_repeat_limit
        settings.agentaus_repeat_limit = 2

    def repeat_turn(self, stream: bool) -> list:
        body = {"model": "agentaus", "max_tokens": 200, "stream": stream,
                "tools": [tool("Bash"), tool("Read")],
                "messages": body_with(ran("a", GREP, "322: def _route"),
                                      ran("b", GREP, "322: def _route"))["messages"]}
        with TestClient(server.app) as client:
            r = client.post("/v1/messages", json=body)
        if not stream:
            message = r.json()
            return message["content"] + [message["stop_reason"]]
        blocks, stop = [], None
        for event in events_of(r.text):
            if event["type"] == "content_block_start":
                blocks.append(dict(event["content_block"]))
            elif (event["type"] == "content_block_delta"
                  and event["delta"].get("type") == "text_delta"):
                blocks[-1]["text"] = blocks[-1].get("text", "") + event["delta"]["text"]
            elif event["type"] == "message_delta":
                stop = event["delta"]["stop_reason"]
        return [b for b in blocks if b["type"] != "thinking"] + [stop]

    def test_a_model_that_moves_on_after_the_correction_is_forwarded(self):
        def behave(payload):
            told = repeat_guard.MARK in str(payload.get("messages"))
            if told:
                return {"tool_calls": [("Read", {"file_path": "/tmp/server.py"})]}
            return {"tool_calls": [("Bash", GREP)]}

        for stream, buffered in MODES:
            with self.subTest(stream=stream, buffered=buffered):
                settings.agentaus_self_review = buffered
                stub = self.tool_stub(behave)
                *blocks, stop = self.repeat_turn(stream)
                self.assertEqual(len(stub.calls), 2)
                self.assertEqual([b.get("name") for b in blocks if b["type"] == "tool_use"],
                                 ["Read"])
                self.assertEqual(stop, "tool_use")

    def test_a_model_that_keeps_repeating_ends_the_turn_without_running_it(self):
        def behave(payload):
            return {"tool_calls": [("Bash", GREP)]}

        for stream, buffered in MODES:
            with self.subTest(stream=stream, buffered=buffered):
                settings.agentaus_self_review = buffered
                stub = self.tool_stub(behave)
                *blocks, stop = self.repeat_turn(stream)
                # One initial, one per correction round, one auto-continue re-ask, one final
                # repeat that stops - never the client's tool.
                self.assertEqual(len(stub.calls), 2 + settings.agentaus_correction_rounds)
                self.assertFalse([b for b in blocks if b["type"] == "tool_use"])
                self.assertIn("Stopped", "".join(b.get("text", "") for b in blocks))
                self.assertEqual(stop, "end_turn")

    def test_a_model_that_moves_on_after_the_auto_continue_is_forwarded(self):
        def behave(payload):
            told = "repeat_continue" in str(payload.get("messages"))
            if told:
                return {"tool_calls": [("Read", {"file_path": "/tmp/server.py"})]}
            return {"tool_calls": [("Bash", GREP)]}

        for stream, buffered in MODES:
            with self.subTest(stream=stream, buffered=buffered):
                settings.agentaus_self_review = buffered
                stub = self.tool_stub(behave)
                *blocks, stop = self.repeat_turn(stream)
                # One initial, one per correction round, one auto-continue re-ask, then the
                # model moves on with a different tool.
                self.assertEqual(len(stub.calls), 2 + settings.agentaus_correction_rounds)
                self.assertEqual([b.get("name") for b in blocks if b["type"] == "tool_use"],
                                 ["Read"])
                self.assertEqual(stop, "tool_use")

    def test_the_auto_continue_names_the_dropped_call(self):
        def behave(payload):
            return {"tool_calls": [("Bash", GREP)]}

        for stream, buffered in MODES:
            with self.subTest(stream=stream, buffered=buffered):
                settings.agentaus_self_review = buffered
                stub = self.tool_stub(behave)
                self.repeat_turn(stream)
                told = [str(p.get("messages")) for p in stub.calls
                        if "repeat_continue" in str(p.get("messages"))]
                self.assertTrue(told, "the auto-continue re-ask was never sent")
                self.assertIn("Dropped: Bash(", told[0])
                self.assertIn("grep -n def_route server.py", told[0])
                self.assertNotIn("the repeated call", told[0])


class AgentausOnly(unittest.TestCase):
    def setUp(self):
        self.saved = (settings.passthrough_enabled, settings.agentaus_subagents_only)
        settings.passthrough_enabled = True

    def tearDown(self):
        settings.passthrough_enabled, settings.agentaus_subagents_only = self.saved

    def route(self, model, headers):
        body = {"model": model, "messages": [user("fix it")], "tools": [tool("Read")]}
        return server._route(SimpleNamespace(headers=headers), body, model, main_loop=True)

    def test_the_header_sends_a_claude_model_to_agentaus(self):
        headers = {passthrough.AGENTAUS_ONLY_HEADER: "1"}
        self.assertEqual(self.route("claude-opus-5-5", headers),
                         (True, server.ROUTE_AGENTAUS_ONLY))
        self.assertEqual(self.route("claude-haiku-5-5", {**headers,
                                    "x-claude-code-agent-id": "a1"}),
                         (True, server.ROUTE_AGENTAUS_ONLY))

    def test_without_it_passthrough_is_unchanged(self):
        self.assertEqual(self.route("claude-opus-5-5", {}), (False, None))
        self.assertEqual(self.route("claude-opus-5-5", {passthrough.AGENTAUS_ONLY_HEADER: "0"}),
                         (False, None))

    def test_passthrough_refuses_a_marked_request(self):
        request = SimpleNamespace(headers={passthrough.AGENTAUS_ONLY_HEADER: "true"},
                                  url=SimpleNamespace(path="/v1/messages"), app=None)
        response = asyncio.run(passthrough._passthrough(request, b"{}"))
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"x-govbot-agentaus-only", response.body)

    def test_the_header_is_not_sent_upstream(self):
        request = SimpleNamespace(headers={passthrough.AGENTAUS_ONLY_HEADER: "1",
                                           "anthropic-version": "2023-06-01"})
        headers = passthrough._anthropic_request_headers(request)
        self.assertNotIn(passthrough.AGENTAUS_ONLY_HEADER, {k.lower() for k in headers})


if __name__ == "__main__":
    unittest.main()
