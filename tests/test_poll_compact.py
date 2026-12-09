"""poll_compact: a long polling loop stops crowding the context window."""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agentaus_bridge import poll_compact  # noqa: E402
from agentaus_bridge.config import settings  # noqa: E402

from test_bridge_robust import user  # noqa: E402


def ran(call_id: str, args: dict, result: str, name: str = "Bash") -> list:
    return [{"role": "assistant", "content": [
                {"type": "tool_use", "id": call_id, "name": name, "input": args}]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": call_id, "content": result}]}]


def body_with(*turns) -> dict:
    messages = [user("watch the build")]
    for t in turns:
        messages += t
    return {"messages": messages}


class Compact(unittest.TestCase):
    def test_three_short_results_stub_the_oldest_and_keep_two(self):
        body = body_with(ran("a", {"command": "tail -1 log"}, "compiling 1/10"),
                         ran("b", {"command": "tail -1 log"}, "compiling 5/10"),
                         ran("c", {"command": "tail -1 log"}, "compiling 9/10"))
        out, n = poll_compact.compact(body)
        self.assertEqual(n, 1)
        self.assertTrue(out["messages"][2]["content"][0]["content"].startswith(
            poll_compact.MARK))
        self.assertIn("compiling 1/10", out["messages"][2]["content"][0]["content"])
        self.assertEqual(out["messages"][4]["content"][0]["content"], "compiling 5/10")
        self.assertEqual(out["messages"][6]["content"][0]["content"], "compiling 9/10")

    def test_two_runs_are_left_alone(self):
        body = body_with(ran("a", {"command": "tail -1 log"}, "compiling 1/10"),
                         ran("b", {"command": "tail -1 log"}, "compiling 5/10"))
        out, n = poll_compact.compact(body)
        self.assertEqual((out, n), (body, 0))

    def test_a_long_result_is_never_stubbed(self):
        long = "line1\n" + "x" * 500
        body = body_with(ran("a", {"command": "tail -1 log"}, long),
                         ran("b", {"command": "tail -1 log"}, long),
                         ran("c", {"command": "tail -1 log"}, long))
        out, n = poll_compact.compact(body)
        self.assertEqual((out, n), (body, 0))

    def test_a_different_call_in_between_breaks_the_run(self):
        body = body_with(ran("a", {"command": "tail -1 log"}, "compiling 1/10"),
                         ran("e", {"file_path": "/x"}, "ok", "Read"),
                         ran("b", {"command": "tail -1 log"}, "compiling 5/10"),
                         ran("c", {"command": "tail -1 log"}, "compiling 9/10"))
        out, n = poll_compact.compact(body)
        self.assertEqual(n, 0)

    def test_a_stub_is_not_counted_again(self):
        body = body_with(ran("a", {"command": "tail -1 log"}, "compiling 1/10"),
                         ran("b", {"command": "tail -1 log"}, "compiling 5/10"),
                         ran("c", {"command": "tail -1 log"}, "compiling 9/10"))
        out, _ = poll_compact.compact(body)
        out2, n2 = poll_compact.compact(out)
        self.assertEqual(n2, 0)

    def test_four_runs_stub_two(self):
        body = body_with(ran("a", {"command": "tail -1 log"}, "1"),
                         ran("b", {"command": "tail -1 log"}, "2"),
                         ran("c", {"command": "tail -1 log"}, "3"),
                         ran("d", {"command": "tail -1 log"}, "4"))
        out, n = poll_compact.compact(body)
        self.assertEqual(n, 2)
        self.assertEqual(out["messages"][8]["content"][0]["content"], "4")

    def test_limit_zero_turns_it_off(self):
        body = body_with(ran("a", {"command": "tail -1 log"}, "1"),
                         ran("b", {"command": "tail -1 log"}, "2"),
                         ran("c", {"command": "tail -1 log"}, "3"))
        out, n = poll_compact.compact(body, min_runs=0)
        self.assertEqual((out, n), (body, 0))

    def test_config_default_is_three(self):
        self.assertEqual(settings.agentaus_poll_compact, 3)


if __name__ == "__main__":
    unittest.main()
