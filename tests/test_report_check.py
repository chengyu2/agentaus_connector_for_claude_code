"""report_check.py: before a compacted main loop ends, its helpers' Doc Hub reports are searched
for open items the reply skips. No network: Doc Hub and the judge are stubbed."""

import asyncio
import os
import tempfile
import unittest

from agentaus_bridge import doc_hub, helper_calls, report_check
from agentaus_bridge.config import settings

SUMMARY = ("This session is being continued from a previous conversation that ran out of "
           "context. The summary below covers the earlier portion of the conversation.")


def body(*texts, cwd):
    messages = [{"role": "user", "content": t} for t in texts]
    return {"system": f"Primary working directory: {cwd}\n", "messages": messages}


class ReportCheck(unittest.TestCase):
    def setUp(self):
        self.saved = {k: getattr(settings, k) for k in
                      ("agentaus_doc_hub", "agentaus_doc_hub_dir", "agentaus_api_key")}
        self.tmp = tempfile.TemporaryDirectory()
        self.cwd = os.path.realpath(self.tmp.name)
        settings.agentaus_doc_hub_dir = os.path.join(self.cwd, "hub")
        settings.agentaus_doc_hub = True
        settings.agentaus_api_key = "k"
        doc_hub.reset()
        report_check.reset()
        self.armed, doc_hub._armed = doc_hub._armed, True
        st = doc_hub.state()
        ds = st.dataset(doc_hub.dataset_name("reports", self.cwd), "reports", self.cwd, "b")
        ds.update(id="rep1", files={"report-1": {"hash": "h", "instance": "i",
                                                 "status": "completed"}})
        st.roots[self.cwd] = self.cwd
        self.asked, self.judged = [], []
        self.found, self.verdict = "- tests/test_io.py still fails [Agent \"fix io\"]", "NONE"
        self.originals = (doc_hub.ask, helper_calls._agentaus_summarise)

        async def ask(ids, question, **kw):
            self.asked.append((ids, question))
            if isinstance(self.found, Exception):
                raise self.found
            return self.found

        async def judge(client, text, **kw):
            self.judged.append(text)
            return self.verdict
        doc_hub.ask, helper_calls._agentaus_summarise = ask, judge

    def tearDown(self):
        doc_hub.ask, helper_calls._agentaus_summarise = self.originals
        for k, v in self.saved.items():
            setattr(settings, k, v)
        doc_hub._armed = self.armed
        doc_hub.reset()
        report_check.reset()
        self.tmp.cleanup()

    def check(self, b, reply="All done."):
        return asyncio.run(report_check.open_items(None, b, reply, self.cwd))

    def test_it_applies_only_after_a_compaction_with_reports_indexed(self):
        self.assertEqual(report_check.report_datasets(body("Fix io", cwd=self.cwd), self.cwd), [])
        compacted = body(SUMMARY, "Now finish the io work", cwd=self.cwd)
        self.assertEqual(report_check.report_datasets(compacted, self.cwd), ["rep1"])
        doc_hub.state().datasets[doc_hub.dataset_name("reports", self.cwd)]["files"] = {}
        self.assertEqual(report_check.report_datasets(compacted, self.cwd), [])
        self.assertEqual(self.check(compacted), "")
        self.assertEqual(self.asked, [])

    def test_the_bridges_own_compaction_counts_too(self):
        from agentaus_bridge import context_window
        b = body("Fix io", "Now finish it", cwd=self.cwd)
        summarised = {"system": context_window._with_summary("You are an agent.", "s", 900)}
        trimmed = {"system": context_window._with_trim_notice(
            [{"type": "text", "text": "You are an agent."}], 1369)}
        self.assertEqual(report_check.report_datasets(b, self.cwd, summarised), ["rep1"])
        self.assertEqual(report_check.report_datasets(b, self.cwd, trimmed), ["rep1"])
        self.assertEqual(report_check.report_datasets(b, self.cwd, {"system": "plain"}), [])

    def test_an_open_item_the_reply_skips_sends_the_turn_back_once(self):
        b = body(SUMMARY, "Now finish the io work", cwd=self.cwd)
        self.verdict = "- tests/test_io.py still fails [Agent \"fix io\"]"
        correction = self.check(b)
        self.assertIn("tests/test_io.py still fails", correction)
        self.assertIn("agentaus_doc_hub", correction)
        (ids, question), = self.asked
        self.assertEqual(ids, ["rep1"])
        self.assertIn("Now finish the io work", question)    # the latest request
        self.assertIn("All done.", self.judged[0])
        self.assertEqual(len(self.judged), report_check.JUDGES)
        self.assertIn("no API or token limit", question)
        self.assertEqual(self.check(b), "")                  # once per user message
        b["messages"].append({"role": "user", "content": "And the docs"})
        self.assertTrue(self.check(b))                       # a new message checks again

    def test_nothing_open_or_everything_handled_lets_the_reply_through(self):
        self.found = "NONE"
        self.assertEqual(self.check(body(SUMMARY, "a", cwd=self.cwd)), "")
        self.assertEqual(self.judged, [])                    # no judge call needed
        self.found, self.verdict = "- x is open", "**NONE**"
        self.assertEqual(self.check(body(SUMMARY, "b", cwd=self.cwd)), "")

    def test_an_item_is_kept_only_when_most_judges_name_it(self):
        a = "- tests/test_io.py::test_unicode still fails [Agent \"fix io\"]"
        b = "- the README still names the old flag [Agent \"docs\"]"
        self.assertEqual(report_check.vote([a, a + "\n" + b, "NONE"]),
                         ['tests/test_io.py::test_unicode still fails [Agent "fix io"]'])
        self.assertEqual(report_check.vote(["NONE", b, "**NONE**"]), [])
        self.assertEqual(report_check.vote([b]), [b[2:]])           # one judge answered
        self.assertEqual(report_check.vote([b, "NONE"]), [])          # two answered: both needed
        self.assertEqual(report_check.vote([]), [])

    def test_a_failure_never_breaks_the_turn(self):
        self.found = RuntimeError("Doc Hub down")
        self.assertEqual(self.check(body(SUMMARY, "c", cwd=self.cwd)), "")


if __name__ == "__main__":
    unittest.main()
