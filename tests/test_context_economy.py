"""The three compensations that are about context rather than capability.

The ledger stops the model re-running what it already ran. Distillation stops one large
tool result eating the window. Investigation trades latency for corroboration. Each has
one property that matters more than the rest, and each is tested for it first.
"""

from __future__ import annotations

import asyncio
import time
import os
import sys
import unittest
from unittest import mock
from xml_style import setUpModule, tearDownModule  # noqa: E402,F401

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agentaus_bridge import ledger, tools  # noqa: E402
from agentaus_bridge.distill import ResultDistiller  # noqa: E402
from agentaus_bridge.translate import estimate_tokens  # noqa: E402


def run(coro):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)


def call(id_: str, name: str, **kwargs) -> dict:
    return {"role": "assistant",
            "content": [{"type": "tool_use", "id": id_, "name": name, "input": kwargs}]}


def result(id_: str, body, **kwargs) -> dict:
    return {"role": "user",
            "content": [{"type": "tool_result", "tool_use_id": id_, "content": body, **kwargs}]}


class TestTheLedger(unittest.TestCase):
    def test_it_names_the_call_and_how_it_turned_out(self):
        text = ledger.render([
            call("a", "Read", file_path="config.py"),
            result("a", "x = 1"),
            call("b", "Bash", command="pytest -q"),
            result("b", "boom", is_error=True),
        ])
        self.assertIn("Read(config.py) -> ok", text)
        self.assertIn("Bash(pytest -q) -> error", text)

    def test_an_unanswered_call_is_pending_not_successful(self):
        """A call still in flight has told the model nothing yet."""
        text = ledger.render([call("a", "Grep", pattern="semaphore")])
        self.assertIn("-> pending", text)

    def test_an_empty_result_is_distinguished_from_a_useful_one(self):
        """The failure this guards: a search that found nothing, read as an answer."""
        text = ledger.render([call("a", "Grep", pattern="nope"), result("a", "")])
        self.assertIn("-> empty", text)

    def test_it_costs_nothing_when_no_tools_have_run(self):
        self.assertEqual(ledger.render([{"role": "user", "content": "hi"}]), "")
        self.assertEqual(ledger.with_ledger("sys", []), "sys")

    def test_old_entries_are_counted_rather_than_listed(self):
        messages = []
        for i in range(60):
            messages += [call(f"c{i}", "Read", file_path=f"f{i}.py"), result(f"c{i}", "x")]
        text = ledger.render(messages, limit=10)
        self.assertIn("60 call(s)", text)
        self.assertIn("50 older not listed", text)
        self.assertIn("f59.py", text)
        self.assertNotIn("f0.py", text)

    def test_it_is_derived_not_stored(self):
        """Same input, same output, with no state carried between calls."""
        messages = [call("a", "Read", file_path="x.py"), result("a", "x")]
        self.assertEqual(ledger.render(messages), ledger.render(messages))

    def test_a_long_input_is_digested_rather_than_dumped(self):
        text = ledger.render([call("a", "Bash", command="echo " + "x" * 500)])
        self.assertLess(len(text.splitlines()[-1]), 140)


class TestEvidenceForTheGroundingCheck(unittest.TestCase):
    """`render` says a call happened; `render_evidence` says what it returned.

    The grounding check was given the first and asked a question only the second can
    answer, and it destroyed correct work: shown `Bash(python fit.py) -> ok` beside an
    answer stating a regression coefficient, it replied "would need the actual output
    from fit.py" and the rewrite turned 0.8493 into "may be 0.849; I have not read the
    source" - while the right number sat in the file the turn had just written.
    """

    def test_the_output_a_call_returned_is_shown(self):
        text = ledger.render_evidence([
            call("a", "Bash", command="python fit.py"),
            result("a", "coef=0.8492778865371\nse=0.9584713297165"),
        ])
        self.assertIn("coef=0.8492778865371", text)
        self.assertIn("se=0.9584713297165", text)

    def test_an_image_result_is_evidence_as_its_note(self):
        """The grounding check cannot read base64; it must see that the image never arrived."""
        image = {"type": "image", "source": {"type": "base64", "data": "iVBORw0KGgo" + "A" * 4000}}
        text = ledger.render_evidence([call("a", "Read", file_path="/a.png"), result("a", [image])])
        self.assertIn("Image omitted", text)
        self.assertNotIn("iVBORw0KGgo", text)

    def test_the_plain_ledger_still_carries_no_output(self):
        """The two callers want opposite things, and the cheap one must stay cheap."""
        messages = [call("a", "Bash", command="python fit.py"), result("a", "coef=0.849")]
        self.assertNotIn("coef=0.849", ledger.render(messages))

    def test_a_long_result_keeps_both_ends(self):
        """A traceback says what broke on its last line; a table says what it holds on
        its first. The middle of either is padding."""
        body = "FIRST\n" + ("filler\n" * 4000) + "LAST"
        text = ledger.render_evidence([call("a", "Bash", command="run"), result("a", body)])
        self.assertIn("FIRST", text)
        self.assertIn("LAST", text)
        self.assertIn("characters omitted", text)

    def test_the_total_is_bounded(self):
        messages = []
        for i in range(40):
            messages += [call(f"c{i}", "Read", file_path=f"f{i}.py"), result(f"c{i}", "z" * 5000)]
        text = ledger.render_evidence(messages)
        self.assertLess(len(text), 40000)

    def test_the_newest_call_keeps_its_output_when_the_budget_runs_out(self):
        """An answer is written from what the turn found last."""
        messages = []
        for i in range(40):
            messages += [call(f"c{i}", "Bash", command=f"step{i}"),
                         result(f"c{i}", f"MARKER{i} " + "z" * 4000)]
        text = ledger.render_evidence(messages)
        self.assertIn("MARKER39", text)

    def test_it_costs_nothing_when_no_tools_have_run(self):
        self.assertEqual(ledger.render_evidence([{"role": "user", "content": "hi"}]), "")

    def test_a_pending_call_has_nothing_to_show(self):
        text = ledger.render_evidence([call("a", "Bash", command="python fit.py")])
        body = text.split("]\n", 1)[1]          # past the explanatory header
        self.assertIn("-> pending", body)
        self.assertNotIn("<output>", body)


class TestDistillation(unittest.TestCase):
    BIG = "def handler(x):\n    return x.strip()\n" * 900

    def stub(self, answer="`handler` at line 1, repeated.\n[elided: 899 identical defs]"):
        seen = []

        async def summarise(prompt: str) -> str:
            seen.append(prompt)
            return answer

        summarise.seen = seen  # type: ignore[attr-defined]
        return summarise

    def test_an_image_result_is_never_distilled(self):
        """A screenshot's base64 is not text to condense; it reaches the model as its note."""
        stub = self.stub()
        d = ResultDistiller(stub, threshold_tokens=500, chunk_tokens=4000)
        image = {"type": "image", "source": {"type": "base64", "data": "iVBORw0KGgo" + "A" * 40000}}
        body = {"messages": [call("a", "Read", file_path="shot.png"), result("a", [image])]}

        run(d.distill(body))
        self.assertEqual(stub.seen, [], "the image's base64 was sent to be summarised")

    def test_a_large_result_is_condensed(self):
        stub = self.stub()
        d = ResultDistiller(stub, threshold_tokens=500, chunk_tokens=4000)
        body = {"messages": [call("a", "Read", file_path="big.py"), result("a", self.BIG)]}

        before = estimate_tokens(self.BIG)
        out = run(d.distill(body))
        after = estimate_tokens(out["messages"][1]["content"][0]["content"])

        self.assertLess(after, before)
        self.assertIn("Condensed by the bridge", out["messages"][1]["content"][0]["content"])

    def test_the_distiller_is_told_which_tool_produced_the_output(self):
        stub = self.stub()
        d = ResultDistiller(stub, threshold_tokens=500)
        run(d.distill({"messages": [call("a", "Read", file_path="big.py"),
                                    result("a", self.BIG)]}))
        self.assertIn("name: Read", stub.seen[0])
        self.assertIn("big.py", stub.seen[0])

    def test_it_is_cached_so_the_prefix_stays_stable(self):
        """The property the compaction cache depends on.

        Tool results are re-sent every turn. If distillation recomputed - or returned
        anything different - the conversation prefix would change on every request and
        the compactor would re-summarise the whole history each time.
        """
        stub = self.stub()
        d = ResultDistiller(stub, threshold_tokens=500)
        body = {"messages": [call("a", "Read", file_path="big.py"), result("a", self.BIG)]}

        first = run(d.distill(body))
        calls_after_first = len(stub.seen)
        second = run(d.distill(body))

        self.assertEqual(len(stub.seen), calls_after_first, "it recomputed on turn two")
        self.assertEqual(first["messages"][1]["content"][0]["content"],
                         second["messages"][1]["content"][0]["content"])
        self.assertEqual(d.hits, 1)

    def test_small_results_are_left_exactly_alone(self):
        stub = self.stub()
        d = ResultDistiller(stub, threshold_tokens=500)
        body = {"messages": [call("a", "Read", file_path="x.py"), result("a", "x = 1")]}
        self.assertIs(run(d.distill(body)), body)
        self.assertEqual(stub.seen, [])

    def test_errors_are_never_condensed(self):
        """The exact text of a failure is usually the thing being debugged."""
        stub = self.stub()
        d = ResultDistiller(stub, threshold_tokens=100)
        body = {"messages": [call("a", "Bash", command="pytest"),
                             result("a", "Traceback\n" * 400, is_error=True)]}
        out = run(d.distill(body))
        self.assertIs(out, body)
        self.assertEqual(stub.seen, [])

    def test_a_failing_distiller_keeps_the_raw_result(self):
        """Worse for the window, but correct. Failing the turn would be a bad trade."""
        async def broken(_: str) -> str:
            raise RuntimeError("upstream down")

        d = ResultDistiller(broken, threshold_tokens=500)
        body = {"messages": [call("a", "Read", file_path="big.py"), result("a", self.BIG)]}
        out = run(d.distill(body))
        self.assertEqual(out["messages"][1]["content"][0]["content"], self.BIG)

    def test_results_are_condensed_together_not_one_after_another(self):
        """Measured 2 Dec 2026: fifteen results condensed in sequence held one turn for
        10 min 48 s before its own call. The turn should wait for the slowest result,
        not for the sum of them."""
        running = {"now": 0, "peak": 0}

        async def slow(_: str) -> str:
            running["now"] += 1
            running["peak"] = max(running["peak"], running["now"])
            await asyncio.sleep(0.05)
            running["now"] -= 1
            return "`handler` at line 1.\n[elided: 899 identical defs]"

        d = ResultDistiller(slow, threshold_tokens=500, chunk_tokens=100_000)
        body = {"messages": [call("a", "Read", file_path="a.py"), result("a", self.BIG),
                             call("b", "Read", file_path="b.py"),
                             result("b", self.BIG + "# b\n")]}
        out = run(d.distill(body))

        self.assertGreaterEqual(running["peak"], 2, "the results were condensed one at a time")
        for i in (1, 3):
            self.assertIn("Condensed by the bridge",
                          out["messages"][i]["content"][0]["content"])
        self.assertEqual(d.misses, 2)
        self.assertEqual(d.hits, 0)

    def test_a_failed_condensation_is_not_retried_on_the_next_turn(self):
        """Seen live: one result's condensation drew a 125 s HTTP 524 on three turns in a
        row. A failure is remembered for a while - the raw result goes meanwhile - and
        then tried again, because the failure was the upstream's, not the result's."""
        attempts = []

        async def broken(prompt: str) -> str:
            attempts.append(prompt)
            raise RuntimeError("HTTP 524")

        d = ResultDistiller(broken, threshold_tokens=500, chunk_tokens=100_000,
                            retry_after_seconds=900)
        body = {"messages": [call("a", "Read", file_path="big.py"), result("a", self.BIG)]}
        clock = [1000.0]
        with mock.patch("agentaus_bridge.distill.time") as fake_time:
            fake_time.monotonic.side_effect = lambda: clock[0]
            first = run(d.distill(body))
            tried = len(attempts)
            clock[0] += 60
            second = run(d.distill(body))
            self.assertEqual(len(attempts), tried, "the failure was retried on the next turn")
            clock[0] += 900
            run(d.distill(body))

        self.assertGreater(len(attempts), tried, "it was never tried again")
        self.assertEqual(first["messages"][1]["content"][0]["content"], self.BIG)
        self.assertEqual(second["messages"][1]["content"][0]["content"], self.BIG)

    def test_a_distillation_that_grew_is_discarded(self):
        d = ResultDistiller(self.stub(answer="x" * 200_000), threshold_tokens=500)
        body = {"messages": [call("a", "Read", file_path="big.py"), result("a", self.BIG)]}
        out = run(d.distill(body))
        self.assertEqual(out["messages"][1]["content"][0]["content"], self.BIG)

    def test_a_rejected_condensation_is_cached_as_rejected(self):
        """The verdict is cached, not just the condensation: a later turn with the
        same result emits the raw block again without paying for the model call.
        """
        stub = self.stub(answer="x" * 200_000)
        d = ResultDistiller(stub, threshold_tokens=500)
        body = {"messages": [call("a", "Read", file_path="big.py"), result("a", self.BIG)]}

        first = run(d.distill(body))
        self.assertEqual(first["messages"][1]["content"][0]["content"], self.BIG)
        calls_after_first = len(stub.seen)

        second = run(d.distill(body))

        self.assertEqual(len(stub.seen), calls_after_first, "the rejection was re-condensed")
        self.assertEqual(second["messages"][1]["content"][0]["content"], self.BIG)
        self.assertEqual(d.hits, 1, "the cached rejection did not count as a hit")

    def test_the_gate_is_not_re_run_on_a_cached_rejection(self):
        """What the rejection marker buys over caching the condensation alone: the
        growth gate is paid at most once per unique output, not on every later hit.
        """
        answer = "x" * 200_000
        stub = self.stub(answer=answer)
        d = ResultDistiller(stub, threshold_tokens=500)
        body = {"messages": [call("a", "Read", file_path="big.py"), result("a", self.BIG)]}

        counted = []

        def counting(text):
            counted.append(text)
            return estimate_tokens(text)

        with mock.patch("agentaus_bridge.distill.estimate_tokens", counting):
            run(d.distill(body))
            run(d.distill(body))

        self.assertEqual(counted.count(answer), 1, "the gate re-ran on the cached rejection")

    def test_an_accepted_condensation_stays_cached_and_emitted(self):
        """Control for the rejection cache: a good condensation is unaffected."""
        stub = self.stub()
        d = ResultDistiller(stub, threshold_tokens=500)
        body = {"messages": [call("a", "Read", file_path="big.py"), result("a", self.BIG)]}

        first = run(d.distill(body))
        calls_after_first = len(stub.seen)
        second = run(d.distill(body))

        self.assertEqual(len(stub.seen), calls_after_first, "it re-condensed")
        self.assertIn("Condensed by the bridge",
                      second["messages"][1]["content"][0]["content"])
        self.assertEqual(first["messages"][1]["content"][0]["content"],
                         second["messages"][1]["content"][0]["content"])

    def test_typography_is_normalised(self):
        d = ResultDistiller(self.stub(answer="see $$retry_budget_ms$$ in EU‑WEST‑2"),
                            threshold_tokens=500)
        body = {"messages": [call("a", "Read", file_path="big.py"), result("a", self.BIG)]}
        out = run(d.distill(body))
        text = out["messages"][1]["content"][0]["content"]
        self.assertIn("`retry_budget_ms`", text)
        self.assertIn("EU-WEST-2", text)


class TestDistillationNeverLivelocks(unittest.TestCase):
    """Measured 7-8 Dec 2026: a session crossed the distillation floor with ~370 chunk calls
    to make. Every turn was cut at 900 s and threw all of its finished work away, so the same
    body was re-sent 14 times over 20 hours and never served."""

    BIG = TestDistillation.BIG
    ANSWER = "`handler` at line 1.\n[elided: 899 identical defs]"

    def body(self, n: int) -> dict:
        messages = []
        for i in range(n):
            messages += [call(f"t{i}", "Read", file_path=f"f{i}.py"),
                         result(f"t{i}", self.BIG + f"# {i}\n")]
        return {"messages": messages}

    def gated(self):
        """A summariser that answers only once `release` is set, one call per release."""
        state = {"calls": 0, "release": None}

        async def summarise(prompt: str) -> str:
            state["calls"] += 1
            await state["release"].wait()
            return self.ANSWER
        return summarise, state

    def test_a_cancelled_turn_keeps_the_work_that_finished(self):
        delays = iter([0.0, 0.0, 10.0, 10.0])

        async def summarise(prompt: str) -> str:
            await asyncio.sleep(next(delays))
            return self.ANSWER

        d = ResultDistiller(summarise, threshold_tokens=500, chunk_tokens=100_000)
        body = self.body(4)

        async def go():
            turn = asyncio.ensure_future(d.distill(body))
            await asyncio.sleep(0.05)
            turn.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await turn
            return d.calls, len(d._cache)

        loop = asyncio.new_event_loop()
        try:
            calls, cached = loop.run_until_complete(go())
            self.assertEqual(cached, 2, "the two finished condensations were thrown away")
            self.assertEqual(len(d._inflight), 2, "the unfinished ones were cancelled with the turn")
        finally:
            pending = list(d._inflight.values())
            for task in pending:
                task.cancel()
            loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

    def test_a_turn_waits_no_longer_than_its_budget(self):
        summarise, state = self.gated()
        d = ResultDistiller(summarise, threshold_tokens=500, chunk_tokens=100_000,
                            turn_budget_seconds=0.1)
        body = self.body(40)

        async def go():
            state["release"] = asyncio.Event()
            started = time.monotonic()
            out = await d.distill(body)
            took = time.monotonic() - started
            # Raw this turn: nothing was ready.
            self.assertIs(out, body)
            self.assertLess(took, 1.0)
            # The work carries on after the turn and lands in the cache...
            state["release"].set()
            await asyncio.gather(*list(d._inflight.values()))
            calls = state["calls"]
            # ...so the next turn is served from it without a single new call.
            again = await d.distill(body)
            self.assertEqual(state["calls"], calls)
            self.assertIn("Condensed by the bridge", again["messages"][1]["content"][0]["content"])
            self.assertEqual(d.hits, 40)

        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(go())
        finally:
            loop.close()

    def test_a_resent_body_joins_the_work_already_running(self):
        summarise, state = self.gated()
        d = ResultDistiller(summarise, threshold_tokens=500, chunk_tokens=100_000,
                            turn_budget_seconds=0.05)
        body = self.body(3)

        async def go():
            state["release"] = asyncio.Event()
            await d.distill(body)
            await d.distill(body)
            self.assertEqual(state["calls"], 3, "the re-sent body queued a second copy")
            state["release"].set()
            await asyncio.gather(*list(d._inflight.values()))

        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(go())
        finally:
            loop.close()

    def test_warming_fills_the_cache_without_waiting(self):
        summarise, state = self.gated()
        d = ResultDistiller(summarise, threshold_tokens=500, chunk_tokens=100_000)
        body = self.body(2)

        async def go():
            state["release"] = asyncio.Event()
            self.assertEqual(d.warm(body), 2)
            self.assertEqual(d.warm(body), 2, "warming twice must join, not duplicate")
            await asyncio.sleep(0.05)
            self.assertEqual(state["calls"], 2)
            state["release"].set()
            await asyncio.gather(*list(d._inflight.values()))
            out = await d.distill(body)
            self.assertEqual(state["calls"], 2)
            self.assertEqual(d.hits, 2)
            self.assertIn("Condensed by the bridge", out["messages"][1]["content"][0]["content"])

        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(go())
        finally:
            loop.close()

    def test_the_live_defaults_bound_a_turn_and_warm_below_the_floor(self):
        from agentaus_bridge.config import Settings
        fresh = Settings()
        self.assertEqual(fresh.agentaus_distill_turn_budget_seconds, 45.0)
        self.assertEqual(fresh.agentaus_distill_warm_share, 0.5)

    def test_a_chunk_that_finished_is_not_paid_for_again(self):
        """One chunk of a large result failed; the next attempt re-pays only that chunk."""
        attempts = {"n": 0}

        async def flaky(prompt: str) -> str:
            attempts["n"] += 1
            if "# poison" in prompt and attempts["n"] < 50:
                raise RuntimeError("HTTP 524")
            return self.ANSWER

        d = ResultDistiller(flaky, threshold_tokens=500, chunk_tokens=1000,
                            retry_after_seconds=0)
        big = self.BIG + "# poison\n"
        body = {"messages": [call("a", "Read", file_path="big.py"), result("a", big)]}
        run(d.distill(body))
        first = attempts["n"]
        self.assertGreater(first, 2)
        attempts["n"] = 100  # the upstream recovered
        run(d.distill(body))
        # Only the failed chunk and the merge are called again.
        self.assertLessEqual(attempts["n"] - 100, 2)


class TestInvestigate(unittest.TestCase):
    def test_it_runs_every_lens_and_corroborates(self):
        seen = []

        async def call_(prompt: str) -> str:
            seen.append(prompt)
            if "list the literal strings" in prompt.lower():
                return "Semaphore"
            if "<excerpt file=" in prompt:
                return "12: _gate = asyncio.Semaphore(6)"
            if "Three independent searches" in prompt:
                return "## Established\n- `gate.py:12`\n\n## Single-source\nnone"
            return "NONE"

        import tempfile
        with tempfile.TemporaryDirectory() as tree:
            with open(os.path.join(tree, "gate.py"), "w") as fh:
                fh.write("import asyncio\n_gate = asyncio.Semaphore(6)\n")
            out = run(tools.run_investigate("where is the cap", tree, call_, default_path=tree))

        angles = [p for p in seen if p.startswith("A developer is searching")]
        self.assertEqual(len(angles), 3, "not every lens ran")
        self.assertIn("Established", out)

    def test_a_single_surviving_lens_is_not_presented_as_agreement(self):
        """One source is not corroboration, and must not be dressed up as it."""
        import tempfile

        async def call_(prompt: str) -> str:
            if "list the literal strings" in prompt.lower():
                return "alpha"
            if "<excerpt file=" in prompt:
                # Only the "definition" lens finds anything.
                return "1: alpha = 1" if "Specifically: Where is this implemented" in prompt else "NONE"
            return "merged"

        with tempfile.TemporaryDirectory() as tree:
            with open(os.path.join(tree, "a.py"), "w") as fh:
                fh.write("alpha = 1\n")
            out = run(tools.run_investigate("where is alpha", tree, call_, default_path=tree))

        self.assertIn("nothing here is corroborated", out)
        self.assertNotIn("## Established", out)

    def test_nothing_found_says_so(self):
        import tempfile

        async def call_(prompt: str) -> str:
            return "alpha" if "list the literal strings" in prompt.lower() else "NONE"

        with tempfile.TemporaryDirectory() as tree:
            with open(os.path.join(tree, "a.py"), "w") as fh:
                fh.write("alpha = 1\n")
            out = run(tools.run_investigate("where is the parser", tree, call_, default_path=tree))
        self.assertIn("None of the", out)

    def test_a_relative_path_is_refused(self):
        async def call_(_: str) -> str:
            raise AssertionError("should not be called")
        self.assertIn("absolute path", run(tools.run_investigate("q", "rel/path", call_)))


if __name__ == "__main__":
    unittest.main(verbosity=2)


def todo(id_: str, items) -> dict:
    return {"role": "assistant", "content": [{"type": "tool_use", "id": id_,
            "name": "TodoWrite", "input": {"todos": items}}]}


class TestTheTaskListIsReflectedBack(unittest.TestCase):
    """Claude Code re-injects the todo list after tool use so the objective stays in
    view across a long loop. The bridge did not know the tool existed, so on an Agentaus
    turn the list was written once and never referred to again - on exactly the model
    where losing the thread is the documented failure.

    Derived, like the rest of this module: it restates what the model itself recorded and
    costs no upstream call.
    """

    ITEMS = [
        {"content": "Load the ATO spreadsheet", "status": "completed"},
        {"content": "Compute the concentration shares", "status": "in_progress"},
        {"content": "Write findings.md", "status": "pending"},
    ]

    def test_the_list_comes_back_with_its_statuses(self):
        text = ledger.render_todos([todo("a", self.ITEMS)])
        self.assertIn("[x] Load the ATO spreadsheet", text)
        self.assertIn("[>] Compute the concentration shares", text)
        self.assertIn("[ ] Write findings.md", text)
        self.assertIn("1/3 complete", text)

    def test_it_names_the_next_thing_to_do(self):
        text = ledger.render_todos([todo("a", self.ITEMS)])
        self.assertIn("Next: Compute the concentration shares", text)

    def test_the_next_item_falls_through_to_the_first_unfinished_one(self):
        """Nothing is in_progress, so the next pending item is what is next."""
        items = [{"content": "one", "status": "completed"},
                 {"content": "two", "status": "pending"}]
        self.assertIn("Next: two", ledger.render_todos([todo("a", items)]))

    def test_a_finished_list_says_so_rather_than_inventing_a_next_step(self):
        items = [{"content": "one", "status": "completed"}]
        text = ledger.render_todos([todo("a", items)])
        self.assertIn("Every item is complete", text)
        self.assertNotIn("Next:", text)

    def test_only_the_most_recent_list_is_used(self):
        """TodoWrite replaces the whole list, so an earlier call is a stale snapshot."""
        old = [{"content": "stale item", "status": "pending"}]
        new = [{"content": "current item", "status": "pending"}]
        text = ledger.render_todos([todo("a", old), todo("b", new)])
        self.assertIn("current item", text)
        self.assertNotIn("stale item", text)

    def test_it_costs_nothing_when_no_list_was_written(self):
        self.assertEqual(ledger.render_todos([call("a", "Read", file_path="x.py")]), "")
        self.assertEqual(ledger.render_todos([]), "")

    def test_the_system_prompt_carries_both_the_ledger_and_the_list(self):
        messages = [call("a", "Read", file_path="d.csv"), result("a", "rows"),
                    todo("b", self.ITEMS)]
        text = ledger.with_ledger("SYS", messages)
        self.assertIn("SYS", text)
        self.assertIn("Read(d.csv) -> ok", text)
        self.assertIn("Next: Compute the concentration shares", text)

    def test_a_malformed_list_is_ignored_rather_than_crashing(self):
        self.assertEqual(ledger.render_todos([todo("a", "not a list")]), "")
        self.assertEqual(ledger.render_todos([todo("a", [None, 3])]), "")
