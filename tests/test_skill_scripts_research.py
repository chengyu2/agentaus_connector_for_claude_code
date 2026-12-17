"""Scripts bundled with the research and media library skills.

- cited-fact-sheet: `verify_quotes.py` (every quote found, normalised, in the file it cites),
  `near_duplicates.py` (reprinted press releases), `save_source.py` (verbatim page text,
  saved for Doc Hub without comments or navigation).
- live-api-probe: `variant_runner.py`, against a local `http.server` stub - counted
  outcomes, a concurrency cap, and no header value in any output.
- video-editing: `transcript_md.py`, and `contact_sheet.sh` on a synthetic `testsrc` video
  (skipped when ffmpeg is not installed).
"""

from __future__ import annotations

import contextlib
import http.server
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIBRARY = os.path.join(ROOT, "agentaus_bridge", "skill_library")


def load(skill: str, script: str):
    path = os.path.join(LIBRARY, skill, "scripts", script)
    spec = importlib.util.spec_from_file_location(script[:-3], path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verify_quotes = load("cited-fact-sheet", "verify_quotes.py")
near_duplicates = load("cited-fact-sheet", "near_duplicates.py")
save_source = load("cited-fact-sheet", "save_source.py")
variant_runner = load("live-api-probe", "variant_runner.py")
transcript_md = load("video-editing", "transcript_md.py")


def write(path: str, text: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def read(path: str) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def run_main(main, argv) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = main(argv)
    return code, out.getvalue()


class DocHubDir(unittest.TestCase):
    """Points AGENTAUS_DOC_HUB_DIR at a throwaway folder, never the user's."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.hub = os.path.join(self.tmp, "hub")
        self._saved = os.environ.get("AGENTAUS_DOC_HUB_DIR")
        os.environ["AGENTAUS_DOC_HUB_DIR"] = self.hub

    def tearDown(self):
        if self._saved is None:
            os.environ.pop("AGENTAUS_DOC_HUB_DIR", None)
        else:
            os.environ["AGENTAUS_DOC_HUB_DIR"] = self._saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def assertPrivate(self, path):
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertTrue(path.startswith(os.path.join(self.hub, "pages") + os.sep), path)


SOURCE_A = """URL: https://news.example.com/a
Title: Firm profile
Fetched: 2026-12-01T00:00:00Z

---

The firm, founded in 2015 by two former engineers, now employs about forty people — “mostly in
support and operations,” said a spokesperson.
"""
SOURCE_B = """URL: https://firm.example.com/about
Title: About us

Today our platform is trusted by customers in more than 30 countries across three continents.
"""


class VerifyQuotes(DocHubDir):
    def setUp(self):
        super().setUp()
        self.sources = os.path.join(self.tmp, "sources")
        write(os.path.join(self.sources, "03-trade-news.md"), SOURCE_A)
        write(os.path.join(self.sources, "01-company-about.md"), SOURCE_B)

    def facts(self, text):
        return write(os.path.join(self.tmp, "facts.md"), text)

    def test_quotes_match_after_curly_quotes_and_dashes_are_normalised(self):
        path = self.facts(
            "- F1. Founded in 2015.\n  source: 03-trade-news.md\n"
            "  quote: \"founded in 2015 by two former engineers, now employs about forty "
            "people - 'mostly in support and operations,'\"\n"
            "- F2. Used in 30 countries. [CLAIM]\n  source: 01-company-about.md\n"
            "  quote: “trusted by customers in more than 30 countries across three continents”\n")
        code, out = run_main(verify_quotes.main, [path, self.sources])
        self.assertEqual(code, 0, out)
        self.assertIn("2/2 quotes matched", out)

    def test_a_wrong_source_is_named_and_a_misquote_shows_the_closest_passage(self):
        path = self.facts(
            "- F1. Used in 30 countries.\n  source: 03-trade-news.md\n"
            "  quote: \"trusted by customers in more than 30 countries across three continents\"\n"
            "- F2. Founded in 2015.\n  source: 03-trade-news.md\n"
            "  quote: \"founded in 2015 by three former engineers, now employs about forty people\"\n"
            "- F3. No quote given.\n  source: 03-trade-news.md\n")
        results = verify_quotes.check(verify_quotes.parse_facts(read(path)),
                                      verify_quotes.load_sources(self.sources))
        by_id = {r["id"]: r for r in results}
        self.assertEqual(by_id["F1"]["status"], "FAIL")
        self.assertIn("found instead in 01-company-about.md", by_id["F1"]["detail"])
        self.assertEqual(by_id["F2"]["status"], "FAIL")
        self.assertIn("two former engineers", by_id["F2"]["closest"])
        self.assertEqual(by_id["F3"]["status"], "MISSING")
        code, out = run_main(verify_quotes.main, [path, self.sources])
        self.assertEqual(code, 1)
        self.assertIn("0/3 quotes matched", out)

    def test_a_url_source_and_a_short_quote_warning(self):
        path = self.facts("- F1. About forty staff.\n  source: https://news.example.com/a\n"
                          "  quote: \"about forty people\"\n")
        results = verify_quotes.check(verify_quotes.parse_facts(read(path)),
                                      verify_quotes.load_sources(self.sources))
        self.assertEqual(results[0]["status"], "PASS")
        self.assertIn("3 words", results[0]["warn"])

    def test_facts_inside_code_fences_are_ignored(self):
        facts = verify_quotes.parse_facts("```\n- F9. Example.\n  source: x.md\n```\n- F1. Real.\n")
        self.assertEqual([f["id"] for f in facts], ["F1"])


class NearDuplicates(unittest.TestCase):
    def test_a_reprint_scores_high_and_an_unrelated_text_does_not(self):
        release = ("Example Corp today announced the general availability of its new analytics "
                   "platform, which helps mid-sized retailers forecast demand, reduce stock-outs "
                   "and plan staffing across stores. The launch follows a two-year pilot with "
                   "twelve retail partners in three regions. ") * 3
        reprint = "URL: https://wire.example.net/x\nTitle: Reprint\n\n" + release.replace(
            "today announced", "announced on Tuesday")
        other = ("The council voted to extend library opening hours on weekends after a public "
                 "consultation drew more than four hundred responses from residents. ") * 3
        texts = {"01-release.md": release, "04-wire.md": reprint, "07-council.md": other}
        rows = near_duplicates.compare(texts, threshold=0.0)
        top = rows[0]
        self.assertEqual({top["a"], top["b"]}, {"01-release.md", "04-wire.md"})
        self.assertTrue(top["likely_reprint"])
        self.assertGreater(top["ratio"], 0.9)
        unrelated = [r for r in rows if "07-council.md" in (r["a"], r["b"])]
        self.assertTrue(all(r["ratio"] < 0.3 for r in unrelated), unrelated)
        against = near_duplicates.compare(texts, 0.5, against="01-release.md")
        self.assertEqual([r["b"] for r in against], ["04-wire.md"])


class SaveSource(DocHubDir):
    PAGE = """<html><head><title>Firm opens new office</title><style>p{}</style></head><body>
<nav><a href="/">Home</a> Menu items</nav>
<header class="site-header">Site masthead text</header>
<article><header><h1>Firm opens new office</h1></header>
<p>The firm, founded in <b>2015</b>, opened a second office this week.</p>
<ul><li>Forty staff</li><li>Two cities</li></ul>
<script>var tracking = "do not keep";</script>
</article>
<div id="comments"><p>Reader comment: this firm is the best ever!</p></div>
<footer>Copyright footer</footer></body></html>"""

    def test_page_text_keeps_the_article_and_drops_chrome_and_comments(self):
        title, text = save_source.html_to_text(self.PAGE)
        self.assertEqual(title, "Firm opens new office")
        self.assertIn("# Firm opens new office", text)
        self.assertIn("founded in 2015, opened a second office", text)
        self.assertIn("- Forty staff", text)
        for dropped in ("Menu items", "masthead", "tracking", "Reader comment", "Copyright"):
            self.assertNotIn(dropped, text)

    def test_saved_under_the_doc_hub_pages_folder_privately(self):
        html_file = write(os.path.join(self.tmp, "page.html"), self.PAGE)
        code, out = run_main(save_source.main,
                             [html_file, "--topic", "fact-sheets/example", "--name", "03-news"])
        self.assertEqual(code, 3)          # a short page is saved but flagged
        path = out.split(": ", 1)[1].strip()
        self.assertEqual(path, os.path.join(self.hub, "pages", "fact-sheets", "example",
                                            "sources", "03-news.md"))
        self.assertPrivate(path)
        saved = read(path)
        self.assertIn("URL: " + os.path.abspath(html_file), saved)
        self.assertIn("Fetched: ", saved)
        # The saved file is what quotes are checked against.
        facts = write(os.path.join(self.tmp, "facts.md"),
                      "- F1. Office.\n  source: 03-news.md\n"
                      "  quote: \"The firm, founded in 2015, opened a second office this week.\"\n")
        self.assertEqual(run_main(verify_quotes.main, [facts, os.path.dirname(path)])[0], 0)


SECRET = "Bearer sk-test-0123456789abcdef"


class _Stub(http.server.BaseHTTPRequestHandler):
    active = 0
    peak = 0
    lock = threading.Lock()

    def log_message(self, *args):
        pass

    def do_POST(self):
        with _Stub.lock:
            _Stub.active += 1
            _Stub.peak = max(_Stub.peak, _Stub.active)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            time.sleep(0.03)
            if self.headers.get("Authorization") != SECRET:
                return self.reply(401, {"error": "unauthorised"})
            mode = body.get("mode")
            if mode == "broken":
                return self.reply(500, {"error": "boom"})
            text = {"invent": "Call search_docs to find it.",
                    "echo": "Your header was " + self.headers.get("Authorization"),
                    "good": "Here is the answer."}.get(mode, "")
            self.reply(200, {"choices": [{"message": {"content": text}}]})
        finally:
            with _Stub.lock:
                _Stub.active -= 1

    def reply(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class VariantRunner(DocHubDir):
    def setUp(self):
        super().setUp()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Stub)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        _Stub.peak = 0
        url = f"http://127.0.0.1:{self.server.server_address[1]}/v1/chat"
        self.spec = write(os.path.join(self.tmp, "variants.json"), json.dumps({
            "defaults": {"url": url, "headers_env": {"Authorization": "PROBE_TEST_AUTH"},
                         "extract": "choices.0.message.content",
                         "flag": {"invented_tool": r"\bsearch_docs\b"},
                         "require": {"answered": r"\S"}},
            "variants": [{"name": "baseline", "body": {"mode": "invent"}},
                         {"name": "fix", "body": {"mode": "good"}},
                         {"name": "server-error", "body": {"mode": "broken"}},
                         {"name": "echo", "body": {"mode": "echo"}}]}))
        os.environ["PROBE_TEST_AUTH"] = SECRET

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        os.environ.pop("PROBE_TEST_AUTH", None)
        super().tearDown()

    def test_counts_concurrency_and_no_secret_anywhere(self):
        out_path = os.path.join(self.tmp, "results.jsonl")
        code, out = run_main(variant_runner.main, [self.spec, "--n", "6", "--concurrency", "3",
                                                   "--out", out_path, "--title", "stub probe"])
        self.assertEqual(code, 0, out)
        records = [json.loads(line) for line in read(out_path).splitlines()]
        self.assertEqual(len(records), 24)
        outcomes = {(r["variant"], r["outcome"]) for r in records}
        self.assertEqual(outcomes, {("baseline", "flag:invented_tool"), ("fix", "ok"),
                                    ("server-error", "http_500"), ("echo", "ok")})
        self.assertLessEqual(_Stub.peak, 3)
        self.assertGreaterEqual(_Stub.peak, 2)
        self.assertIn("| baseline | 6 |", out)
        self.assertIn("fix: 6/6 ok", out)
        summary = out.strip().splitlines()[-1].split(": ", 1)[1]
        self.assertTrue(os.path.basename(summary).endswith("-stub-probe.md"))
        self.assertPrivate(summary)
        saved = read(summary)
        self.assertIn("Header names: Authorization", saved)
        self.assertIn("flag:invented_tool", saved)
        for text in (out, read(out_path), saved):
            self.assertNotIn("sk-test-0123456789abcdef", text)
        self.assertIn("[redacted]", read(out_path))

    def test_a_missing_environment_variable_stops_before_any_call(self):
        os.environ.pop("PROBE_TEST_AUTH")
        code, _ = run_main(variant_runner.main, [self.spec, "--n", "2", "--no-save",
                                                 "--out", os.path.join(self.tmp, "r.jsonl")])
        self.assertEqual(code, 2)
        self.assertEqual(_Stub.peak, 0)
        self.assertFalse(os.path.exists(os.path.join(self.hub, "pages")))

    def test_unreachable_host_is_a_counted_error(self):
        record = variant_runner.call({"name": "dead", "url": "http://127.0.0.1:9/x",
                                      "body": {}}, 1, 2.0, environ={})
        self.assertTrue(record["outcome"].startswith("error:"), record)


class TranscriptMarkdown(DocHubDir):
    def test_whisper_json_and_srt_become_timestamped_markdown(self):
        whisper = write(os.path.join(self.tmp, "talk.json"), json.dumps({"segments": [
            {"start": 0.0, "end": 2.5, "text": " Welcome to the talk."},
            {"start": 62.25, "end": 65.0, "text": " Here is the demo."}]}))
        code, out = run_main(transcript_md.main, [whisper, "--title", "Sample Talk",
                                                  "--source", "talk.mp4"])
        self.assertEqual(code, 0)
        path = out.split(": ", 1)[1].strip()
        self.assertEqual(path, os.path.join(self.hub, "pages", "video",
                                            "sample-talk-transcript.md"))
        self.assertPrivate(path)
        text = read(path)
        self.assertIn("[00:00:00.0] Welcome to the talk.", text)
        self.assertIn("[00:01:02.2] Here is the demo.", text)
        self.assertIn("Source: talk.mp4", text)

        srt = write(os.path.join(self.tmp, "clip.srt"),
                    "1\n00:00:01,000 --> 00:00:02,500\nFirst line\nsecond line\n\n"
                    "2\n01:00:00,000 --> 01:00:01,000\n<i>Later</i>\n")
        segments = transcript_md.load(srt)
        self.assertEqual([s["text"] for s in segments], ["First line second line", "Later"])
        self.assertEqual(segments[1]["start"], 3600.0)

    def test_an_empty_transcript_is_refused(self):
        empty = write(os.path.join(self.tmp, "empty.json"), json.dumps({"segments": []}))
        self.assertEqual(run_main(transcript_md.main, [empty])[0], 2)


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
class ContactSheet(unittest.TestCase):
    SCRIPT = os.path.join(LIBRARY, "video-editing", "scripts", "contact_sheet.sh")

    def test_a_three_second_test_video_gives_a_sheet_and_a_time_list(self):
        tmp = tempfile.mkdtemp()
        try:
            video = os.path.join(tmp, "test.mp4")
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                            "-i", "testsrc=duration=3:size=320x240:rate=25", video],
                           check=True)
            out = os.path.join(tmp, "sheet", "sheet.png")
            done = subprocess.run(["bash", self.SCRIPT, video, out, "0.25"],
                                  capture_output=True, text=True, timeout=120)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertTrue(os.path.getsize(out) > 0)
            cells = read(os.path.join(tmp, "sheet", "sheet.txt")).splitlines()
            self.assertTrue(cells and cells[0].startswith("cell 1  t=0"), cells)
            usage = subprocess.run(["bash", self.SCRIPT], capture_output=True, text=True)
            self.assertEqual(usage.returncode, 2)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
