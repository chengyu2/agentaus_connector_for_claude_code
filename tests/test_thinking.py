"""Synthesised thinking, tool injection, and keeping bridge tools off the wire.

Agentaus has no native thinking mode, so the bridge asks for the plan as its own turn
and presents it in the block the client already renders for reasoning. Two properties
have to hold: the plan must reach the client as a well-formed thinking block, and it
must not come back to haunt the next turn - Claude Code replays every block it was
sent, and a thinking block Agentaus cannot parse would break the conversation.

The third group here guards the invariant that makes bridge-executed tools work at all:
`agentaus_search` must never appear in anything Claude Code is asked to run, because it
has never heard of it.
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from xml_style import setUpModule, tearDownModule  # noqa: E402,F401

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agentaus_bridge import tools  # noqa: E402
from agentaus_bridge.augment import plan_prompt, should_think, with_plan  # noqa: E402
from agentaus_bridge.tool_handling import (  # noqa: E402
    _openai_calls,
    _partition_tool_calls,
    _without_bridge_calls,
)
from agentaus_bridge.translate import (  # noqa: E402
    AnthropicStreamBuilder,
    agentaus_response_to_anthropic,
    anthropic_request_to_agentaus,
    inject_bridge_tools,
)
from agentaus_bridge import agentaus_stream, tool_handling  # noqa: E402


def events(raw: bytes) -> list:
    """Parse an SSE byte string into its decoded data payloads."""
    out = []
    for block in raw.decode().split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                out.append(json.loads(line[5:].strip()))
    return out


class TestWhenThinkingRuns(unittest.TestCase):
    def test_a_bare_prose_turn_is_not_planned(self):
        """A planning round trip on "what does this do" costs latency and buys nothing."""
        self.assertFalse(should_think({"messages": [{"role": "user", "content": "hi"}]}))

    def test_tools_present_means_the_turn_will_act(self):
        self.assertTrue(should_think({"tools": [{"name": "Read"}]}))

    def test_the_clients_own_thinking_toggle_drives_it(self):
        self.assertTrue(should_think({"thinking": {"type": "enabled", "budget_tokens": 4000}}))
        self.assertFalse(should_think({"thinking": {"type": "disabled"}}))

    def test_the_plan_prompt_names_the_tools_actually_available(self):
        prompt = plan_prompt("fix it", {"tools": [{"name": "Read"}, {"name": "Bash"}]})
        self.assertIn('<tool name="Read">', prompt)
        self.assertIn('<tool name="Bash">', prompt)
        self.assertIn("<tools_available>", prompt)
        self.assertIn("fix it", prompt)

    def test_an_empty_plan_leaves_the_system_prompt_alone(self):
        self.assertEqual(with_plan("sys", ""), "sys")
        self.assertEqual(with_plan("sys", "   "), "sys")

    def test_the_plan_is_folded_into_the_system_prompt(self):
        merged = with_plan("sys", "1. read config.py")
        self.assertIn("sys", merged)
        self.assertIn("read config.py", merged)

    def test_a_block_system_prompt_stays_a_list(self):
        merged = with_plan([{"type": "text", "text": "sys"}], "plan")
        self.assertIsInstance(merged, list)
        self.assertEqual(len(merged), 2)


class TestThinkingReachesTheClient(unittest.TestCase):
    def test_the_stream_block_is_well_formed(self):
        builder = AnthropicStreamBuilder("agentaus")
        builder.start()
        parsed = events(builder.thinking("check config.py first"))

        self.assertEqual(parsed[0]["type"], "content_block_start")
        self.assertEqual(parsed[0]["content_block"], {"type": "thinking", "thinking": ""})
        self.assertTrue(any(e.get("delta", {}).get("type") == "thinking_delta" for e in parsed))
        self.assertEqual(parsed[-1]["type"], "content_block_stop")
        self.assertEqual(
            "".join(e["delta"]["thinking"] for e in parsed
                    if e.get("delta", {}).get("type") == "thinking_delta"),
            "check config.py first",
        )

    def test_indices_stay_in_order_when_text_follows(self):
        """Anthropic's contract: block indices match their position in the message."""
        builder = AnthropicStreamBuilder("agentaus")
        builder.start()
        thinking = events(builder.thinking("plan"))
        text = events(builder.text("answer"))
        self.assertEqual(thinking[0]["index"], 0)
        self.assertEqual(text[0]["index"], 1)

    def test_an_empty_plan_emits_no_block(self):
        builder = AnthropicStreamBuilder("agentaus")
        builder.start()
        self.assertEqual(builder.thinking(""), b"")
        self.assertEqual(builder.thinking("   "), b"")

    def test_the_non_stream_response_leads_with_it(self):
        message = agentaus_response_to_anthropic(
            {"choices": [{"message": {"content": "the answer"}, "finish_reason": "stop"}]},
            model="agentaus",
            thinking="the plan",
        )
        self.assertEqual(message["content"][0], {"type": "thinking", "thinking": "the plan"})
        self.assertEqual(message["content"][1]["text"], "the answer")

    def test_a_plan_with_no_answer_still_carries_a_text_block(self):
        """Otherwise the client renders a turn that reasoned and then said nothing."""
        message = agentaus_response_to_anthropic(
            {"choices": [{"message": {"content": ""}, "finish_reason": "stop"}]},
            model="agentaus",
            thinking="the plan",
        )
        self.assertTrue(any(b["type"] == "text" for b in message["content"]))

    def test_a_replayed_thinking_block_is_dropped(self):
        """Claude Code sends every block back next turn. These must not be replayed:
        they are the bridge's own synthesis and Agentaus cannot parse the type."""
        payload = anthropic_request_to_agentaus({
            "messages": [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": [
                    {"type": "thinking", "thinking": "my plan"},
                    {"type": "text", "text": "the answer"},
                ]},
            ]
        })
        rendered = json.dumps(payload)
        self.assertNotIn("my plan", rendered)
        self.assertIn("the answer", rendered)


class TestBridgeToolsNeverReachTheClient(unittest.TestCase):
    def test_search_is_injected_and_grep_is_restricted(self):
        body = inject_bridge_tools(
            {"tools": [
                {"name": "Grep", "description": "search with a regex",
                 "input_schema": {"type": "object"}},
                {"name": "Read", "description": "read a file",
                 "input_schema": {"type": "object"}},
            ]},
            [tools.SEARCH_SCHEMA],
        )
        names = [t["name"] for t in body["tools"]]
        self.assertIn(tools.SEARCH_TOOL, names)

        grep = next(t for t in body["tools"] if t["name"] == "Grep")
        self.assertIn("search with a regex", grep["description"], "the original was lost")
        self.assertIn("agentaus_search", grep["description"])
        self.assertEqual(grep["input_schema"], {"type": "object"},
                         "the schema must be untouched - Claude Code still runs Grep")

        read = next(t for t in body["tools"] if t["name"] == "Read")
        self.assertEqual(read["description"], "read a file")

    def test_a_turn_with_no_tools_is_left_alone(self):
        body = {"messages": [{"role": "user", "content": "hi"}]}
        self.assertEqual(inject_bridge_tools(body, [tools.SEARCH_SCHEMA]), body)

    def test_injection_does_not_duplicate_on_a_refit(self):
        first = inject_bridge_tools(
            {"tools": [{"name": "Read", "input_schema": {"type": "object"}}]},
            [tools.SEARCH_SCHEMA],
        )
        second = inject_bridge_tools(first, [tools.SEARCH_SCHEMA])
        names = [t["name"] for t in second["tools"]]
        self.assertEqual(names.count(tools.SEARCH_TOOL), 1)

    def test_the_callers_body_is_not_mutated(self):
        body = {"tools": [{"name": "Read", "input_schema": {"type": "object"}}]}
        inject_bridge_tools(body, [tools.SEARCH_SCHEMA])
        self.assertEqual(len(body["tools"]), 1)

    def test_calls_are_split_by_owner(self):
        mine, theirs, invented = _partition_tool_calls([
            {"id": "1", "name": tools.SEARCH_TOOL, "arguments": "{}"},
            {"id": "2", "name": "Read", "arguments": "{}"},
        ], {"Read", tools.SEARCH_TOOL})
        self.assertEqual([c["id"] for c in mine], ["1"])
        self.assertEqual([c["id"] for c in theirs], ["2"])
        self.assertEqual(invented, [])

    def test_a_tool_the_model_made_up_is_caught(self):
        """Observed on the first live Agentaus turn: it answered a search by calling
        `open_file`, which nobody had offered it. Passing that to Claude Code fails a
        tool_use for a tool that does not exist, and the turn dies looking like a
        bridge fault."""
        # `open_file` itself is now resolved to `Read` (repair.py), so the made-up
        # name here is one that cannot mean any offered tool.
        mine, theirs, invented = _partition_tool_calls([
            {"id": "1", "name": "summon_the_oracle", "arguments": "{}"},
            {"id": "2", "name": "Read", "arguments": "{}"},
        ], {"Read", tools.SEARCH_TOOL})
        self.assertEqual(mine, [])
        self.assertEqual([c["id"] for c in theirs], ["2"])
        self.assertEqual([c["id"] for c in invented], ["1"])

    def test_a_name_that_can_only_mean_one_offered_tool_is_resolved(self):
        mine, theirs, invented = _partition_tool_calls([
            {"id": "1", "name": "open_file", "arguments": "{}"},
        ], {"Read", tools.SEARCH_TOOL})
        self.assertEqual(invented, [])
        self.assertEqual([c["name"] for c in theirs], ["Read"])

    def test_nothing_is_called_invented_when_the_offered_set_is_unknown(self):
        """Without the list actually sent upstream, nothing can be judged invented -
        so the check is skipped rather than guessed at."""
        mine, theirs, invented = _partition_tool_calls(
            [{"id": "1", "name": "whatever", "arguments": "{}"}], set())
        self.assertEqual(invented, [])
        self.assertEqual([c["id"] for c in theirs], ["1"])

    def test_the_correction_names_the_real_tools(self):
        from agentaus_bridge.tool_handling import _correction_for
        text = _correction_for({"name": "open_file"}, {"Read", "Grep"})
        self.assertIn("open_file", text)
        self.assertIn("Grep, Read", text)
        self.assertIn("invented", text)

    def test_known_names_come_from_the_payload_actually_sent(self):
        from agentaus_bridge.tool_handling import _known_tool_names
        self.assertEqual(
            _known_tool_names({"tools": [
                {"type": "function", "function": {"name": "Read"}},
                {"type": "function", "function": {"name": "agentaus_search"}},
            ]}),
            {"Read", "agentaus_search"},
        )

    def test_an_unanswered_bridge_call_is_stripped_from_the_response(self):
        """Out of tool rounds, the pending call must not be surfaced: Claude Code has
        never heard of agentaus_search and would fail the tool_use rather than run it."""
        data = {"choices": [{
            "message": {"content": "", "tool_calls": [
                {"id": "1", "type": "function",
                 "function": {"name": tools.SEARCH_TOOL, "arguments": "{}"}},
            ]},
            "finish_reason": "tool_calls",
        }]}
        cleaned = _without_bridge_calls(data)
        message = cleaned["choices"][0]["message"]
        self.assertIsNone(message["tool_calls"])
        self.assertTrue(message["content"].strip(), "an empty turn tells the user nothing")
        self.assertEqual(cleaned["choices"][0]["finish_reason"], "stop")

    def test_a_clients_own_call_survives_stripping(self):
        data = {"choices": [{
            "message": {"content": "", "tool_calls": [
                {"id": "1", "type": "function",
                 "function": {"name": tools.SEARCH_TOOL, "arguments": "{}"}},
                {"id": "2", "type": "function",
                 "function": {"name": "Read", "arguments": "{}"}},
            ]},
            "finish_reason": "tool_calls",
        }]}
        cleaned = _without_bridge_calls(data)
        kept = cleaned["choices"][0]["message"]["tool_calls"]
        self.assertEqual([c["function"]["name"] for c in kept], ["Read"])
        self.assertEqual(cleaned["choices"][0]["finish_reason"], "tool_calls")

    def test_calls_are_read_out_of_a_non_stream_response(self):
        calls = _openai_calls({"choices": [{"message": {"tool_calls": [
            {"id": "x", "type": "function",
             "function": {"name": "Read", "arguments": '{"p":1}'}},
        ]}}]})
        self.assertEqual(calls, [{"id": "x", "name": "Read", "arguments": '{"p":1}'}])


if __name__ == "__main__":
    unittest.main(verbosity=2)


class _FakeResponse:
    def __init__(self, payload: dict):
        self.status_code = 200
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self) -> dict:
        return self._payload


class _SSEResponse:
    """A scripted completion served as the SSE stream `_agentaus_event_stream` reads."""

    def __init__(self, reply: _FakeResponse):
        self.status_code = reply.status_code
        self._payload = reply.json()

    async def aread(self) -> bytes:
        return json.dumps(self._payload).encode()

    async def aiter_lines(self):
        choices = []
        for i, choice in enumerate(self._payload.get("choices") or []):
            message = choice.get("message") or {}
            delta = {"content": message["content"]} if message.get("content") else {}
            if message.get("tool_calls"):
                delta["tool_calls"] = [{"index": k, **call}
                                       for k, call in enumerate(message["tool_calls"])]
            choices.append({"index": i, "delta": delta,
                            "finish_reason": choice.get("finish_reason")})
        chunk = {"choices": choices}
        if self._payload.get("usage"):
            chunk["usage"] = self._payload["usage"]
        yield f"data: {json.dumps(chunk)}"
        yield "data: [DONE]"


class _SSEOpening:
    def __init__(self, reply):
        self._reply = reply

    async def __aenter__(self) -> _SSEResponse:
        return _SSEResponse(await self._reply)

    async def __aexit__(self, *exc) -> bool:
        return False


class _Streams:
    """The upstream is always streamed: `stream()` serves what the fake's `post` scripts."""

    def stream(self, method, url, *, json=None, headers=None):  # noqa: A002
        return _SSEOpening(self.post(url, json=json, headers=headers))


class _ScriptedAgentaus(_Streams):
    """An upstream that calls agentaus_search once, then answers.

    Each reply is scripted as one JSON completion and served as a one-chunk stream: the
    tool round-trip is what is under test here, not the SSE parsing (covered in
    test_translate.py).
    """

    def __init__(self) -> None:
        self.bodies: list = []

    async def post(self, url, *, json=None, headers=None):  # noqa: A002
        self.bodies.append(json)
        roles = [m.get("role") for m in (json or {}).get("messages") or []]
        if "tool" in roles:
            return _FakeResponse({
                "choices": [{"message": {"content": "The cap is asyncio.Semaphore(6) in gate.py."},
                             "finish_reason": "stop"}],
                "usage": {"input_tokens": 10, "output_tokens": 5},
            })
        return _FakeResponse({
            "choices": [{"message": {"content": "", "tool_calls": [
                {"id": "call_1", "type": "function", "function": {
                    "name": tools.SEARCH_TOOL,
                    "arguments": '{"query": "where is the cap", "path": "/tmp"}'}},
            ]}, "finish_reason": "tool_calls"}],
            "usage": {"input_tokens": 10, "output_tokens": 5},
        })


class TestTheInnerToolLoop(unittest.IsolatedAsyncioTestCase):
    async def test_a_search_is_run_and_answered_without_the_client_seeing_it(self):
        from unittest import mock

        from agentaus_bridge import server
        from agentaus_bridge.config import settings

        upstream = _ScriptedAgentaus()

        async def fake_search(name, arguments, call, default_path=None):
            return "gate.py:12  _gate = asyncio.Semaphore(6)"

        previous = settings.agentaus_self_review
        settings.agentaus_self_review = False
        try:
            with mock.patch.object(tools, "execute", fake_search):
                chunks = []
                async for chunk in agentaus_stream._agentaus_event_stream(
                    upstream,
                    {"messages": [{"role": "user", "content": "where is the cap"}],
                     "stream": False},
                    {"messages": [{"role": "user", "content": "where is the cap"}]},
                    "agentaus",
                    0.0,
                    plan="1. search for the cap",
                ):
                    chunks.append(chunk)
        finally:
            settings.agentaus_self_review = previous

        raw = b"".join(chunks).decode()

        # The tool ran, and its result went back upstream as a `tool` message.
        self.assertEqual(len(upstream.bodies), 2, "the search result was never re-asked")
        self.assertIn("Semaphore(6)", json.dumps(upstream.bodies[1]))

        # None of that reached the client: no tool_use block at all.
        self.assertNotIn("agentaus_search", raw)
        self.assertNotIn("tool_use", raw)

        # The answer did, and so did the plan.
        self.assertIn("asyncio.Semaphore(6) in gate.py", raw)
        self.assertIn("thinking_delta", raw)

    async def test_a_client_owned_call_is_emitted_untouched(self):
        from agentaus_bridge import server
        from agentaus_bridge.config import settings

        class _ClientTool(_Streams):
            bodies: list = []

            async def post(self, url, *, json=None, headers=None):  # noqa: A002
                self.bodies.append(json)
                return _FakeResponse({
                    "choices": [{"message": {"content": "", "tool_calls": [
                        {"id": "t1", "type": "function",
                         "function": {"name": "Read", "arguments": '{"file_path":"a.py"}'}},
                    ]}, "finish_reason": "tool_calls"}],
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                })

        upstream = _ClientTool()
        previous = settings.agentaus_self_review
        settings.agentaus_self_review = False
        try:
            chunks = []
            async for chunk in agentaus_stream._agentaus_event_stream(
                upstream,
                {"messages": [{"role": "user", "content": "read a.py"}], "stream": False},
                {"messages": [{"role": "user", "content": "read a.py"}]},
                "agentaus",
                0.0,
            ):
                chunks.append(chunk)
        finally:
            settings.agentaus_self_review = previous

        raw = b"".join(chunks).decode()
        self.assertEqual(len(upstream.bodies), 1, "a client tool must not be re-asked")
        self.assertIn("tool_use", raw)
        self.assertIn("Read", raw)


class TestNameResolution(unittest.TestCase):
    """A model that spells a tool name carelessly has not invented a tool.

    Observed live: a turn spent one of its three tool rounds being corrected from `read`
    to `Read`. That is the same tool, and burning a round on it left nothing for the
    work the rounds were for.
    """

    def setUp(self):
        from agentaus_bridge.tool_handling import _canonical
        self.canonical = _canonical
        self.known = {"Read", "Grep", "agentaus_search"}

    def test_case_is_forgiven(self):
        self.assertEqual(self.canonical("read", self.known), "Read")
        self.assertEqual(self.canonical("GREP", self.known), "Grep")

    def test_separators_are_forgiven(self):
        self.assertEqual(self.canonical("agentaus-search", self.known), "agentaus_search")
        self.assertEqual(self.canonical("agentaussearch", self.known), "agentaus_search")

    def test_an_exact_name_passes_straight_through(self):
        self.assertEqual(self.canonical("Read", self.known), "Read")

    def test_a_genuinely_invented_name_is_not_rescued(self):
        """`open_file` is not a misspelling of anything offered - it was made up."""
        self.assertIsNone(self.canonical("open_file", self.known))

    def test_a_resolved_call_is_routed_by_its_canonical_name(self):
        mine, theirs, invented = _partition_tool_calls(
            [{"id": "1", "name": "AGENTAUS_SEARCH", "arguments": "{}"}],
            {"Read", tools.SEARCH_TOOL},
        )
        self.assertEqual(invented, [])
        self.assertEqual(theirs, [])
        self.assertEqual(mine[0]["name"], tools.SEARCH_TOOL,
                         "a resolved name must be rewritten, or the dispatcher misses it")


class TestNoReplanningMidLoop(unittest.TestCase):
    """A plan is written from the user's message, and the planner never sees tool
    results. Re-deriving one mid-loop tells the model to redo the step it just did.

    Observed live on a real document: the model read a .docx, was handed a fresh plan
    saying "read the .docx", and answered "I am unable to access files on your local
    system" while holding the file's contents.
    """

    def test_a_fresh_tool_turn_still_plans(self):
        self.assertTrue(should_think({"tools": [{"name": "Read"}],
                                      "messages": [{"role": "user", "content": "do it"}]}))

    def test_a_returning_tool_result_does_not(self):
        self.assertFalse(should_think({
            "tools": [{"name": "Read"}],
            "messages": [
                {"role": "user", "content": "do it"},
                {"role": "assistant", "content": [
                    {"type": "tool_use", "id": "a", "name": "Read", "input": {}}]},
                {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": "a", "content": "data"}]},
            ]}))

    def test_a_new_user_message_after_a_tool_plans_again(self):
        """The loop is over once the user speaks again - that is a new turn."""
        self.assertTrue(should_think({
            "tools": [{"name": "Read"}],
            "messages": [
                {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": "a", "content": "data"}]},
                {"role": "assistant", "content": "done"},
                {"role": "user", "content": "now the next bit"},
            ]}))


class TestReviewSitsOutOnToolAnswers(unittest.TestCase):
    """The bridge was reliably turning right answers into wrong ones.

    A reviewer is a fresh call shown the request and the answer and nothing else - it
    cannot see tool results. Given "list the Section 5 headings" and a correct list of
    headings, with the source document invisible to it, it ruled the answer unverified
    and the revise pass replaced it with "Please provide the DOCX file."

    Measured on a real 60,000-character tender document: 0 of 6 turns correct through
    the bridge, 3 of 3 posting the identical payload straight to Agentaus. Every
    component was individually correct, which is why only a live document found it.
    """

    def setUp(self):
        from agentaus_bridge.augment import worth_reviewing_turn
        self.worth = worth_reviewing_turn

    def test_an_answer_derived_from_a_tool_result_is_not_reviewed(self):
        self.assertFalse(self.worth({"messages": [
            {"role": "user", "content": "list the Section 5 headings"},
            {"role": "assistant", "content": [
                {"type": "tool_use", "id": "t1", "name": "ReadDocx", "input": {}}]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": "the document"}]},
        ]}))

    def test_a_plain_prose_answer_is_still_reviewed(self):
        """The review pass is valuable where it can actually judge the answer."""
        self.assertTrue(self.worth({"messages": [
            {"role": "user", "content": "write a function that reverses a list"},
        ]}))

    def test_review_resumes_once_the_user_speaks_again(self):
        self.assertTrue(self.worth({"messages": [
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": "data"}]},
            {"role": "assistant", "content": "here are the headings"},
            {"role": "user", "content": "now tidy that up"},
        ]}))

    def test_an_empty_conversation_is_reviewable(self):
        self.assertTrue(self.worth({}))
        self.assertTrue(self.worth({"messages": []}))


class _ReviewCounting(_Streams):
    """An upstream that answers once and records every call it receives."""

    def __init__(self) -> None:
        self.prompts: list = []

    async def post(self, url, *, json=None, headers=None):  # noqa: A002
        self.prompts.append(json)
        return _FakeResponse({
            "choices": [{"message": {"content":
                "5.1 Functional Capability, 5.2 Technical and Integration, "
                "5.3 Security and Governance, 5.4 Responsible AI, 5.5 Vendor Capability."},
                "finish_reason": "stop"}],
            "usage": {"input_tokens": 10, "output_tokens": 5},
        })


class TestReviewIsNotCalledEndToEnd(unittest.IsolatedAsyncioTestCase):
    async def test_a_tool_derived_answer_costs_exactly_one_upstream_call(self):
        """The regression guard for the whole bug.

        With review firing this turn made two to four calls and the answer came back
        rewritten. One call means the review never ran, which is the fix.
        """
        from agentaus_bridge import server
        from agentaus_bridge.config import settings

        conversation = [
            {"role": "user", "content": "list the Section 5 headings"},
            {"role": "assistant", "content": [
                {"type": "tool_use", "id": "t1", "name": "ReadDocx", "input": {}}]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": "x " * 4000}]},
        ]
        upstream = _ReviewCounting()
        previous = settings.agentaus_self_review
        settings.agentaus_self_review = True  # on, and still must not fire
        try:
            chunks = []
            async for chunk in agentaus_stream._agentaus_event_stream(
                upstream,
                {"messages": [{"role": "user", "content": "x"}], "stream": False},
                {"messages": conversation},
                "agentaus",
                0.0,
            ):
                chunks.append(chunk)
        finally:
            settings.agentaus_self_review = previous

        self.assertEqual(len(upstream.prompts), 1,
                         "the review pass ran on an answer it could not judge")
        raw = b"".join(chunks).decode()
        self.assertIn("Functional Capability", raw)
        self.assertNotIn("provide the DOCX", raw)


class TestGuidanceNeverDriftsFromTheWire(unittest.TestCase):
    """The guidance must describe only tools that are actually on the wire.

    It used to be a hardcoded block naming every bridge tool. With
    AGENTAUS_ZOOM=false the model was still told to call `agentaus_zoom`, would
    invent it, and spend a correction round being told it does not exist - the bridge
    teaching its upstream to call a tool the bridge had removed.
    """

    @staticmethod
    def named_in(block: str) -> set:
        import re
        # Only the leading column of a row is a tool name; backticks also appear in the
        # advice text (e.g. "pass the working directory as `path`").
        return set(re.findall(r"^\s+`([A-Za-z_]+)`\s+-", block, re.M))

    def test_it_describes_exactly_what_is_offered(self):
        from agentaus_bridge.augment import tool_selection
        offered = [{"name": "Read"}, {"name": "Grep"}, {"name": tools.SEARCH_TOOL}]
        named = self.named_in(tool_selection({"tools": offered}))
        self.assertLessEqual(named, {t["name"] for t in offered},
                             "it named a tool that was never offered")
        self.assertIn(tools.SEARCH_TOOL, named)
        self.assertNotIn(tools.ZOOM_TOOL, named, "a tool that is not on the wire was named")

    def test_a_disabled_bridge_tool_is_not_mentioned(self):
        from agentaus_bridge.augment import tool_selection
        # What injection produces with AGENTAUS_ZOOM / AGENTAUS_INVESTIGATE off.
        body = inject_bridge_tools(
            {"tools": [{"name": "Read", "input_schema": {"type": "object"}}]},
            [tools.SEARCH_SCHEMA, tools.WEB_SEARCH_SCHEMA],
        )
        named = self.named_in(tool_selection(body))
        self.assertIn(tools.SEARCH_TOOL, named)
        self.assertNotIn(tools.ZOOM_TOOL, named)
        self.assertNotIn(tools.INVESTIGATE_TOOL, named)

    def test_an_all_bridge_tool_request_names_them_all(self):
        from agentaus_bridge.augment import tool_selection
        body = inject_bridge_tools(
            {"tools": [{"name": "Grep", "description": "regex",
                        "input_schema": {"type": "object"}}]},
            [tools.SEARCH_SCHEMA, tools.WEB_SEARCH_SCHEMA,
             tools.INVESTIGATE_SCHEMA, tools.ZOOM_SCHEMA],
        )
        named = self.named_in(tool_selection(body))
        self.assertEqual(
            named,
            {"Grep", tools.SEARCH_TOOL, tools.WEB_SEARCH_TOOL,
             tools.INVESTIGATE_TOOL, tools.ZOOM_TOOL},
        )

    def test_a_turn_with_no_recognised_tools_gets_no_block(self):
        from agentaus_bridge.augment import tool_selection
        self.assertEqual(tool_selection({"tools": [{"name": "SomeMcpServerTool"}]}), "")
        self.assertEqual(tool_selection({}), "")

    def test_guidance_only_carries_the_block_when_tools_are_present(self):
        from agentaus_bridge.augment import guidance_for
        self.assertNotIn("<tool_selection>", guidance_for({}))
        self.assertIn("<tool_selection>", guidance_for({"tools": [{"name": "Grep"}]}))


class _CountingTools(_Streams):
    """Upstream that keeps asking for the same bridge tool call."""

    def __init__(self, repeats: int = 3) -> None:
        self.repeats = repeats
        self.turns = 0

    async def post(self, url, *, json=None, headers=None):  # noqa: A002
        self.turns += 1
        if self.turns <= self.repeats:
            return _FakeResponse({
                "choices": [{"message": {"content": "", "tool_calls": [
                    {"id": f"c{self.turns}", "type": "function", "function": {
                        "name": tools.SEARCH_TOOL,
                        "arguments": '{"query": "same question", "path": "/tmp"}'}},
                ]}, "finish_reason": "tool_calls"}],
                "usage": {"input_tokens": 1, "output_tokens": 1},
            })
        return _FakeResponse({
            "choices": [{"message": {"content": "the answer"}, "finish_reason": "stop"}],
            "usage": {"input_tokens": 1, "output_tokens": 1},
        })


class TestRepeatedBridgeCallsAreShortCircuited(unittest.IsolatedAsyncioTestCase):
    """The tool ledger cannot see bridge tool calls.

    They never enter the Anthropic message list, so the ledger - which is derived from
    that list - is blind to exactly the tools most likely to be repeated. Observed live:
    one turn made twelve bridge calls, zoomed the same passage twice, re-ran a
    58-second search, and exhausted its round budget unfinished.
    """

    async def test_an_identical_call_is_answered_from_the_earlier_result(self):
        from unittest import mock

        from agentaus_bridge import server
        from agentaus_bridge.config import settings

        executed = []

        async def counting_execute(name, arguments, call, default_path=None):
            executed.append((name, arguments.get("query")))
            return "the search result"

        previous = settings.agentaus_self_review
        settings.agentaus_self_review = False
        upstream = _CountingTools(repeats=3)
        try:
            with mock.patch.object(tools, "execute", counting_execute):
                chunks = []
                async for chunk in agentaus_stream._agentaus_event_stream(
                    upstream,
                    {"messages": [{"role": "user", "content": "q"}], "stream": False},
                    {"messages": [{"role": "user", "content": "q"}]},
                    "agentaus",
                    0.0,
                ):
                    chunks.append(chunk)
        finally:
            settings.agentaus_self_review = previous

        self.assertEqual(len(executed), 1,
                         f"the same search ran {len(executed)} times instead of once")
        raw = b"".join(chunks).decode()
        self.assertIn("the answer", raw)

    async def test_a_different_call_still_runs(self):
        from agentaus_bridge import server

        calls = [
            {"id": "1", "name": tools.SEARCH_TOOL, "arguments": '{"query": "a"}'},
            {"id": "2", "name": tools.SEARCH_TOOL, "arguments": '{"query": "b"}'},
        ]
        self.assertNotEqual(tool_handling._call_signature(calls[0]),
                            tool_handling._call_signature(calls[1]))

    async def test_argument_order_does_not_defeat_the_check(self):
        from agentaus_bridge import server
        a = {"id": "1", "name": "t", "arguments": '{"x": 1, "y": 2}'}
        b = {"id": "2", "name": "t", "arguments": '{"y": 2, "x": 1}'}
        self.assertEqual(tool_handling._call_signature(a), tool_handling._call_signature(b))


class TestRefusalClassification(unittest.TestCase):
    """Whether a reply is a refusal is a judgement about language, so Agentaus makes it.

    Three phrase lists used to do this - about forty entries - and they were wrong both
    ways: they missed phrasings nobody had thought of, and they needed a companion list
    of "filesystem words" to stop "I don't have access to next year's budget" being read
    as a refusal to use tools. What remains here is only the structural gate that decides
    whether a call is worth making at all.
    """

    def setUp(self):
        from agentaus_bridge.augment import could_be_a_refusal, read_turn_verdict
        self.gate = could_be_a_refusal
        self.verdict = lambda reply: read_turn_verdict(reply) == "refusal"

    def test_a_turn_that_used_a_tool_is_not_refusing(self):
        self.assertFalse(self.gate("anything", tools_offered=True, called_a_tool=True))

    def test_a_turn_offered_no_tools_cannot_refuse_to_use_them(self):
        self.assertFalse(self.gate("I cannot read files", tools_offered=False,
                                   called_a_tool=False))

    def test_a_short_toolless_reply_is_worth_classifying(self):
        self.assertTrue(self.gate(
            "I'm sorry, but I can't complete this request because I don't have the "
            "ability to search local file system paths.",
            tools_offered=True, called_a_tool=False))

    def test_a_very_long_answer_is_an_answer(self):
        """No call is spent on something that is evidently a real reply. The line used to
        sit at 1,200 characters; the benchmark found a turn that printed a whole R script
        instead of writing and running it, which a length gate cannot tell from an answer
        and a judge shown the request can. So only the truly enormous skip it now."""
        self.assertFalse(self.gate("Here are the headings. " * 1000,
                                   tools_offered=True, called_a_tool=False))

    def test_saying_it_cannot_see_an_image_it_was_given_is_not_judged(self):
        """The bridge tells the model it cannot see images. Its honest reply - short, no
        tool, tools on offer - must not reach the judge, whose correction ("nobody will
        upload anything, call the tool") brings back the repeated Read or invented content."""
        reply = "I can't view images, so I can't read that screenshot. Could you describe it?"
        self.assertTrue(self.gate(reply, tools_offered=True, called_a_tool=False))
        self.assertFalse(self.gate(reply, tools_offered=True, called_a_tool=False,
                                   answers_an_image=True))

    def test_the_judge_is_told_a_cannot_see_reply_is_an_answer(self):
        """For a later turn, where the image is no longer in the newest input."""
        from agentaus_bridge.augment import CLASSIFY_REFUSAL_INSTRUCTION
        prompt = CLASSIFY_REFUSAL_INSTRUCTION.format(request="r", ran="", answer="a")
        self.assertIn("cannot see an image, screenshot or picture is an ANSWER", prompt)

    def test_a_script_printed_instead_of_written_is_judged(self):
        printed = "**pareto.R**\n\n```r\nlibrary(readxl)\n" + "x <- 1\n" * 400 + "```"
        self.assertTrue(self.gate(printed, tools_offered=True, called_a_tool=False))

    def test_an_empty_reply_is_not_classified(self):
        self.assertFalse(self.gate("", tools_offered=True, called_a_tool=False))
        self.assertFalse(self.gate("   ", tools_offered=True, called_a_tool=False))

    def test_the_verdict_is_read_strictly(self):
        self.assertTrue(self.verdict("REFUSAL"))
        self.assertTrue(self.verdict("  refusal  "))
        self.assertFalse(self.verdict("ANSWER"))

    def test_an_unreadable_verdict_is_treated_as_a_real_answer(self):
        """Biased on purpose: re-asking a good answer is worse than passing a bad one,
        because the user can simply repeat a turn."""
        for reply in ("I think maybe?", "", None, "Well, it depends"):
            self.assertFalse(self.verdict(reply), repr(reply))


