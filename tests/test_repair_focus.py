"""Fixes from the benchmark pilot, run through the real Claude Code binary.

Four failures showed up in both Agentaus arms and none in Opus: tool names spelt wrong
(`agentaus_read`, `Python`), right tools called with wrong field names (`cmd`, `path`),
turns that ended on an announcement ("We will write file at same directory."), and a
system note answered instead of the user's request. Each is pinned here.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agentaus_bridge import augment, repair  # noqa: E402
from agentaus_bridge.tool_handling import _partition_tool_calls, _validate_tool_calls  # noqa: E402
from agentaus_bridge.translate import anthropic_request_to_agentaus  # noqa: E402

KNOWN = {"Read", "Write", "Edit", "Bash", "agentaus_search"}
SCHEMAS = {
    "Bash": {"type": "object", "properties": {"command": {"type": "string"},
                                              "description": {"type": "string"}},
             "required": ["command"]},
    "Write": {"type": "object", "properties": {"file_path": {"type": "string"},
                                               "content": {"type": "string"}},
              "required": ["file_path", "content"]},
    "Read": {"type": "object", "properties": {"file_path": {"type": "string"}},
             "required": ["file_path"]},
}


def args(call):
    return json.loads(call["arguments"])


class Names(unittest.TestCase):
    def test_observed_misspellings_resolve(self):
        for asked, want in [("agentaus_read", "Read"), ("read_file", "Read"),
                            ("functions.Write", "Write"), ("run_command", "Bash"),
                            ("Python", "Bash"), ("search", "agentaus_search")]:
            with self.subTest(asked=asked):
                self.assertEqual(repair.resolve(asked, KNOWN), want)

    def test_nothing_resolves_to_a_tool_that_was_not_offered(self):
        self.assertIsNone(repair.resolve("web_search", KNOWN))
        self.assertIsNone(repair.resolve("summon_the_oracle", KNOWN))


class Arguments(unittest.TestCase):
    def fix(self, name, arguments, asked=None, cwd="/repo"):
        mine, theirs, invented = _partition_tool_calls(
            [{"id": "1", "name": asked or name, "arguments": json.dumps(arguments)}], KNOWN)
        self.assertEqual(invented, [])
        broken = _validate_tool_calls(theirs, SCHEMAS, cwd)
        return theirs[0], broken

    def test_field_aliases(self):
        call, broken = self.fix("Bash", {"cmd": "ls"})
        self.assertEqual((broken, args(call)["command"]), ([], "ls"))
        call, broken = self.fix("Write", {"path": "/repo/a.R", "text": "x <- 1"})
        self.assertEqual(broken, [])
        self.assertEqual(args(call), {"file_path": "/repo/a.R", "content": "x <- 1"})

    def test_relative_paths_become_absolute(self):
        call, _ = self.fix("Write", {"file_path": "answers.json", "content": "{}"})
        self.assertEqual(args(call)["file_path"], "/repo/answers.json")

    def test_python_runs_through_bash(self):
        call, broken = self.fix("Bash", {"code": "print(1 + 1)"}, asked="Python")
        self.assertEqual(broken, [])
        self.assertEqual(call["name"], "Bash")
        command = args(call)["command"]
        self.assertTrue(command.startswith("python3 - <<'PY_EOF'"), command)
        self.assertIn("print(1 + 1)", command)

    def test_an_existing_field_is_never_overwritten(self):
        call, _ = self.fix("Write", {"file_path": "/repo/a", "content": "keep", "text": "no"})
        self.assertEqual(args(call)["content"], "keep")

    def test_what_cannot_be_repaired_is_still_reported(self):
        _, broken = self.fix("Write", {"content": "orphan"})
        self.assertEqual(len(broken), 1)


class MultiEditFailures(unittest.TestCase):
    """An edit in a MultiEdit that cannot be applied refuses the call as a whole - Claude
    Code applies none of the group - so `pending` keeps the pre-call state and the
    unexamined rest is reported rather than silent."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "a.py")
        with open(self.path, "w") as fh:
            fh.write("x = 1\n")

    def tearDown(self):
        self.dir.cleanup()

    def group(self, *edits):
        return {"file_path": self.path, "edits": list(edits)}

    def test_a_failed_middle_edit_leaves_pending_at_the_pre_call_state(self):
        pending = {}
        changed, _ = repair._repair_edits("MultiEdit", self.group(
            {"old_string": "x = 1", "new_string": "x = 2"},
            {"old_string": "not there", "new_string": "y"},
            {"old_string": "x = 2", "new_string": "x = 3"}), pending)
        self.assertEqual(pending, {}, "nothing lands, so the first edit's result must not "
                         "stand as the file's expected state for the calls after it")
        notice = "\n".join(changed)
        self.assertIn("occurs 0 times", notice, "the blocker is named with its count")
        self.assertIn("refused as a whole", notice, "the tail is not applied with the call")

    def test_a_failed_group_does_not_clobber_what_an_earlier_call_left(self):
        pending = {}
        repair.repair({"name": "Edit", "arguments": {
            "file_path": self.path, "old_string": "x = 1", "new_string": "x = 2"}},
            "Edit", {}, None, pending)
        self.assertEqual(pending[self.path], "x = 2\n")
        repair._repair_edits("MultiEdit", self.group(
            {"old_string": "not there", "new_string": "y"}), pending)
        self.assertEqual(pending[self.path], "x = 2\n", "the earlier call's text stands")

    def test_an_applying_group_still_leaves_its_result_in_pending(self):
        pending = {}
        changed, _ = repair._repair_edits("MultiEdit", self.group(
            {"old_string": "x = 1", "new_string": "x = 2"},
            {"old_string": "x = 2", "new_string": "x = 3"}), pending)
        self.assertEqual((changed, pending[self.path]), ([], "x = 3\n"))

    def test_a_failed_single_edit_leaves_pending_at_the_pre_call_state(self):
        held = {self.path: "x = 1\n"}
        changed, _ = repair._repair_edits("Edit", {
            "file_path": self.path, "old_string": "not there", "new_string": "y"}, held)
        self.assertIn("occurs 0 times", "\n".join(changed))
        self.assertEqual(held[self.path], "x = 1\n")
        absent = {}
        repair._repair_edits("Edit", {"file_path": self.path, "old_string": "not there",
                                      "new_string": "y"}, absent)
        self.assertEqual(absent, {})

    def test_a_malformed_edit_is_recorded_and_keeps_pending(self):
        pending = {}
        changed, _ = repair._repair_edits("MultiEdit", self.group(
            {"old_string": "x = 1", "new_string": "x = 2"},
            {"old_string": None, "new_string": "y"}), pending)
        self.assertIn("not strings", "\n".join(changed))
        self.assertEqual(pending, {})

    def test_a_failed_replace_all_is_reported(self):
        pending = {}
        changed, correction = repair._repair_edits("Edit", {
            "file_path": self.path, "old_string": "not there", "new_string": "y",
            "replace_all": True}, pending)
        self.assertIsNone(correction)
        self.assertIn("not found", "\n".join(changed))
        self.assertEqual(pending, {})

    def test_each_failure_names_the_edit_that_failed(self):
        changed, _ = repair._repair_edits("MultiEdit", self.group(
            {"old_string": "x = 1", "new_string": "x = 2"},
            {"old_string": "not there", "new_string": "y"}), {})
        self.assertIn("edit 2: old_string occurs 0 times", "\n".join(changed))
        changed, _ = repair._repair_edits("MultiEdit", self.group(
            {"old_string": "x = 1", "new_string": "x = 2"},
            {"old_string": "not there", "new_string": "y", "replace_all": True}), {})
        self.assertIn("edit 2: old_string not found", "\n".join(changed))

    def test_an_empty_old_string_gets_its_own_reason(self):
        for extra in ({}, {"replace_all": True}):
            pending = {}
            changed, _ = repair._repair_edits("Edit", {
                "file_path": self.path, "old_string": "", "new_string": "y", **extra}, pending)
            notice = "\n".join(changed)
            self.assertIn("edit 1: old_string is empty", notice)
            self.assertNotIn("occurs", notice, "no len(text) + 1 count for an empty string")
            self.assertEqual(pending, {})

    def test_the_skipped_edits_show_in_the_repair_notice(self):
        with self.assertLogs("agentaus-bridge", level="INFO") as logs:
            repair.repair({"name": "MultiEdit", "arguments": self.group(
                {"old_string": "x = 1", "new_string": "x = 2"},
                {"old_string": "not there", "new_string": "y"},
                {"old_string": "also not there", "new_string": "z"})},
                "MultiEdit", {}, None, {})
        notice = "\n".join(logs.output)
        self.assertIn("occurs 0 times", notice)
        self.assertIn("refused as a whole", notice)
        self.assertIn("not applied", notice)


def _tool(name):
    return {"name": name, "description": name, "input_schema": {"type": "object"}}


class Focus(unittest.TestCase):
    def body(self, text, *names, history=()):
        return {"tools": [_tool(n) for n in names],
                "messages": list(history) + [{"role": "user", "content": text}]}

    def test_non_coding_tools_are_held_back(self):
        focused, dropped = augment.focus_tools(self.body("fix the bug", "Read", "Bash",
                                                         "Artifact", "CronCreate"))
        self.assertEqual([t["name"] for t in focused["tools"]], ["Read", "Bash"])
        self.assertEqual(sorted(dropped), ["Artifact", "CronCreate"])

    def test_a_tool_it_does_not_know_is_never_hidden(self):
        """The first version hid the smoke test's custom tool and the model answered
        from memory; a user's MCP tools would have vanished the same way."""
        focused, dropped = augment.focus_tools(self.body(
            "what is the AUD rate", "Read", "get_exchange_rate", "mcp__slack__send", "Artifact"))
        names = [t["name"] for t in focused["tools"]]
        self.assertIn("get_exchange_rate", names)
        self.assertIn("mcp__slack__send", names)
        self.assertEqual(dropped, ["Artifact"])

    def test_a_tool_the_user_names_stays(self):
        focused, _ = augment.focus_tools(self.body("publish it as an Artifact", "Read", "Artifact"))
        self.assertIn("Artifact", [t["name"] for t in focused["tools"]])

    def test_a_tool_already_used_stays(self):
        used = {"role": "assistant", "content": [{"type": "tool_use", "id": "t",
                                                  "name": "CronCreate", "input": {}}]}
        focused, _ = augment.focus_tools(self.body("again", "Read", "CronCreate", history=[used]))
        self.assertIn("CronCreate", [t["name"] for t in focused["tools"]])


class SystemNotesJoinTheSystemPrompt(unittest.TestCase):
    def body(self):
        return {"system": "You are Claude Code.",
                "messages": [
                    {"role": "user", "content": "write model.R"},
                    {"role": "system", "content": [{"type": "text", "text":
                        "# Environment\n - Primary working directory: /work/repo\n"}]},
                ]}

    def test_the_conversation_ends_on_the_user(self):
        out = anthropic_request_to_agentaus(self.body())
        self.assertEqual([m["role"] for m in out["messages"]], ["system", "user"])
        self.assertIn("Primary working directory: /work/repo", out["messages"][0]["content"])
        self.assertIn("You are Claude Code.", out["messages"][0]["content"])

    def test_the_working_directory_is_found_there(self):
        self.assertEqual(augment.working_directory_of(self.body()), "/work/repo")


class StalledTurns(unittest.TestCase):
    def test_verdicts(self):
        self.assertEqual(augment.read_turn_verdict("STALLED"), "stalled")
        self.assertEqual(augment.read_turn_verdict("**REFUSAL**"), "refusal")
        self.assertEqual(augment.read_turn_verdict("ANSWER"), "answer")
        self.assertEqual(augment.read_turn_verdict("maybe?"), "answer")

    def test_the_judge_sees_the_request_and_what_already_ran(self):
        prompt = augment.CLASSIFY_REFUSAL_INSTRUCTION.format(
            request="write answers.json", ran="Write answers.json -> ok",
            answer="We will write file at same directory.")
        self.assertIn("write answers.json", prompt)
        self.assertIn("Write answers.json -> ok", prompt)
        self.assertIn("STALLED", prompt)

    def test_the_judge_measures_against_the_latest_message(self):
        from agentaus_bridge import stall_check
        one = {"messages": [{"role": "user", "content": "Write answers.json"}]}
        self.assertEqual(stall_check.judge_request(one), "Write answers.json")
        body = {"messages": [
            {"role": "user", "content": "Show the helpers in the agent map"},
            {"role": "assistant", "content": "Done."},
            {"role": "user", "content": "Now prime Doc Hub at install time"}]}
        text = stall_check.judge_request(body)
        self.assertLess(text.index("Now prime Doc Hub"), text.index("Show the helpers"))
        self.assertIn("Judge the reply against this", text)
        self.assertIn("Background only", text)
        long_ask = "Build it. " + "detail " * 2000 + "Then write report.md."
        body["messages"][-1]["content"] = long_ask
        text = stall_check.judge_request(body)
        self.assertIn("Then write report.md.", text)       # the end survives the cut
        self.assertLess(len(text), 6000)

    def test_the_request_is_what_the_user_typed(self):
        from agentaus_bridge.conversation_text import _last_user_text, _original_request
        body = {"messages": [
            {"role": "user", "content": [
                {"type": "text", "text": "<system-reminder>\nuserEmail: x@y\n</system-reminder>"},
                {"type": "text", "text": "Answer the questions in questions.json"}]},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "Read",
                                               "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t",
                                          "content": "..."},
                                         {"type": "text", "text": "<system-reminder>todo</system-reminder>"}]},
        ]}
        self.assertEqual(_original_request(body), "Answer the questions in questions.json")
        self.assertEqual(_last_user_text(body), "Answer the questions in questions.json")


if __name__ == "__main__":
    unittest.main()
