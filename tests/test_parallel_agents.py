"""An Agentaus main loop is taught to fan work out to background `Agent` helpers.

Measured (17 Dec 2026): 8 of 146 Agentaus sessions called `Agent` at all, while an Opus
session audited first and then started four background worktree helpers in one reply, each
a row in Claude Code's agent map under its `description`. The bridge now adds a "Parallel
helpers" section to a main loop offered `Agent`, and treats a background launch as a turn
that may end while the helpers run.
"""

from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agentaus_bridge import augment, diet  # noqa: E402
from agentaus_bridge.config import settings  # noqa: E402


def tool(name):
    return {"name": name, "description": "", "input_schema": {"type": "object"}}


def user(text):
    return {"role": "user", "content": [{"type": "text", "text": text}]}


def body(*tools, text="implement issues #1, #2 and #3", system="You are Claude Code."):
    return {"model": "agentaus", "system": system, "tools": [tool(t) for t in tools],
            "messages": [user(text)]}


def guidance(b):
    notes = augment.with_guidance(b.get("system"), b)
    return notes if isinstance(notes, str) else str(notes)


ASYNC_RESULT = (
    "Async agent launched successfully. (This tool result is internal metadata.)\n"
    "agentId: a97314ff3625adae2\nThe agent is working in the background. You will be "
    "notified automatically when it completes.")


def launched(result_text, name="Agent", is_error=False):
    b = body("Agent", "Bash")
    b["messages"] += [
        {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t1", "name": name,
             "input": {"description": "Tests for parser", "prompt": "## Task\n...",
                       "run_in_background": True}},
            {"type": "tool_use", "id": "t2", "name": name,
             "input": {"description": "Docs for parser", "prompt": "## Task\n...",
                       "run_in_background": True}}]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": result_text,
             "is_error": is_error},
            {"type": "tool_result", "tool_use_id": "t2", "content": result_text,
             "is_error": is_error}]},
    ]
    return b


class ParallelHelpersGuidance(unittest.TestCase):
    def test_main_loop_offered_agent_is_taught_to_fan_out(self):
        text = guidance(body("Agent", "Bash", "Read"))
        self.assertIn("Parallel helpers", text)
        self.assertIn("run_in_background", text)
        self.assertIn("description", text)
        self.assertIn("agent map", text)

    def test_says_how_to_start_them_together(self):
        with mock.patch.object(settings, "agentaus_batch_tools", True):
            self.assertIn("`run_tools`", augment.parallel_agents_guidance(body("Agent")))
        with mock.patch.object(settings, "agentaus_batch_tools", False):
            text = augment.parallel_agents_guidance(body("Agent"))
            self.assertNotIn("run_tools", text)
            self.assertIn("all in the same reply", text)

    def test_present_with_the_diet_on(self):
        with mock.patch.object(settings, "agentaus_prompt_diet", True):
            self.assertIn("Parallel helpers", guidance(body("Agent", "Bash")))

    def test_not_without_agent(self):
        self.assertNotIn("Parallel helpers", guidance(body("Bash", "Read")))

    def test_not_for_a_subagent(self):
        b = body("Agent", "Bash", system=[{"type": "text", "text": "x-anthropic-billing-header: "
                                           "cc_version=2; cc_is_subagent=true"},
                                          {"type": "text", "text": "You are an agent."}])
        self.assertNotIn("Parallel helpers", guidance(b))

    def test_not_for_an_opted_in_session(self):
        # Ultracode has its own multi-agent notes; two sets of orchestration rules conflict.
        self.assertNotIn("Parallel helpers",
                         guidance(body("Agent", "Workflow", text="ultracode: fix the bugs")))

    def test_switch_turns_it_off(self):
        with mock.patch.object(settings, "agentaus_parallel_agents", False):
            self.assertNotIn("Parallel helpers", guidance(body("Agent", "Bash")))

    def test_fixed_text_keeps_the_prefix_stable(self):
        first = augment.parallel_agents_guidance(body("Agent", text="one thing"))
        second = augment.parallel_agents_guidance(body("Agent", text="another thing entirely"))
        self.assertEqual(first, second)

    def test_lean_notes_no_longer_forbid_several_calls(self):
        self.assertNotIn("at most one tool", diet.LEAN_GUIDANCE)


class BackgroundAgentLaunch(unittest.TestCase):
    def test_background_agent_launch_counts_as_waiting(self):
        self.assertTrue(augment.awaiting_background(launched(ASYNC_RESULT)))

    def test_foreground_agent_result_does_not(self):
        self.assertFalse(augment.awaiting_background(launched("The parser has 3 bugs: ...")))

    def test_failed_launch_does_not(self):
        self.assertFalse(augment.awaiting_background(launched(ASYNC_RESULT, is_error=True)))

    def test_other_tools_do_not(self):
        self.assertFalse(augment.awaiting_background(launched(ASYNC_RESULT, name="Bash")))


if __name__ == "__main__":
    unittest.main()
