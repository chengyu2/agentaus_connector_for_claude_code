"""Per-request usage telemetry: cached-input share and output size.

Agentaus charges $0 for cached input, $1.70/M for input and $6.70/M for output (AUD).
The bridge records one JSONL line per upstream call - prompt_tokens, cached_tokens (from
`prompt_tokens_details.cached_tokens`, 0 when the field is missing) and
completion_tokens - and `python -m agentaus_bridge.request_log --summary` turns those
lines into the cache-hit share and output size. A change that breaks the prefix cache or
lengthens replies shows up there instead of hiding in the bill.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import httpx  # noqa: E402

from agentaus_bridge import agentaus_stream, request_log  # noqa: E402
from agentaus_bridge.config import settings  # noqa: E402

import stub_server  # noqa: E402


def run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class _TempLog(unittest.TestCase):
    """Point AGENTAUS_REQUEST_LOG at a fresh temp file for the duration of a test."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._saved = os.environ.get("AGENTAUS_REQUEST_LOG")
        os.environ["AGENTAUS_REQUEST_LOG"] = os.path.join(self._tmp.name, "request_log.jsonl")

    def tearDown(self):
        if self._saved is None:
            os.environ.pop("AGENTAUS_REQUEST_LOG", None)
        else:
            os.environ["AGENTAUS_REQUEST_LOG"] = self._saved
        self._tmp.cleanup()


class TestRecordUsage(_TempLog):
    def test_usage_with_prompt_tokens_details_records_cached_tokens(self):
        request_log.record_usage({
            "prompt_tokens": 1000,
            "completion_tokens": 250,
            "prompt_tokens_details": {"cached_tokens": 800},
        })
        entry = request_log.read_entries()[-1]
        self.assertEqual(entry["prompt_tokens"], 1000)
        self.assertEqual(entry["cached_tokens"], 800)
        self.assertEqual(entry["completion_tokens"], 250)

    def test_usage_without_prompt_tokens_details_records_zero_cached(self):
        """A response that did not reuse the prefix cache must not look like one that did."""
        request_log.record_usage({"prompt_tokens": 1000, "completion_tokens": 250})
        entry = request_log.read_entries()[-1]
        self.assertEqual(entry["prompt_tokens"], 1000)
        self.assertEqual(entry["cached_tokens"], 0)
        self.assertEqual(entry["completion_tokens"], 250)

    def test_missing_usage_still_records_a_call(self):
        request_log.record_usage(None)
        entry = request_log.read_entries()[-1]
        self.assertEqual(entry["prompt_tokens"], 0)
        self.assertEqual(entry["cached_tokens"], 0)
        self.assertEqual(entry["completion_tokens"], 0)


# A streamed upstream that carries usage only on the final chunk, which is where
# Agentaus puts it: the SSE chunks carry deltas, the last one the usage block.
class _UsageInFinalChunk(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length", 0) or 0))
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        for piece in ("The ", "answer."):
            chunk = {"choices": [{"index": 0, "delta": {"content": piece}}]}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        final = {
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1200, "completion_tokens": 60,
                      "prompt_tokens_details": {"cached_tokens": 900}},
        }
        self.wfile.write(f"data: {json.dumps(final)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *args):
        pass


class TestStreamedUsage(_TempLog):
    @classmethod
    def setUpClass(cls):
        cls.stub = stub_server.start(_UsageInFinalChunk)

    @classmethod
    def tearDownClass(cls):
        stub_server.stop(cls.stub)

    def setUp(self):
        super().setUp()
        names = ("agentaus_base_url", "agentaus_api_key", "agentaus_self_review",
                 "agentaus_grounding_check", "agentaus_syntax_check", "agentaus_search",
                 "agentaus_web_search", "agentaus_inventory", "agentaus_zoom",
                 "agentaus_investigate", "agentaus_live_draft", "agentaus_batch_tools")
        self._settings_saved = {n: getattr(settings, n) for n in names}
        settings.agentaus_base_url = stub_server.url(self.stub)
        settings.agentaus_api_key = "test-key"
        settings.agentaus_self_review = False
        settings.agentaus_grounding_check = False
        settings.agentaus_syntax_check = False
        settings.agentaus_search = False
        settings.agentaus_web_search = False
        settings.agentaus_inventory = False
        settings.agentaus_zoom = False
        settings.agentaus_investigate = False
        settings.agentaus_live_draft = False
        settings.agentaus_batch_tools = False

    def tearDown(self):
        for n, v in self._settings_saved.items():
            setattr(settings, n, v)
        super().tearDown()

    def test_a_streamed_final_chunk_carrying_usage_is_recorded(self):
        async def go():
            async with httpx.AsyncClient() as client:
                body = {"model": "agentaus", "messages": [{"role": "user", "content": "q"}]}
                payload = {"messages": [{"role": "user", "content": "q"}], "stream": True}
                async for _ in agentaus_stream._agentaus_event_stream(
                        client, payload, body, "agentaus", 0.0):
                    pass

        run(go())
        entries = request_log.read_entries()
        self.assertEqual(len(entries), 1, "the streamed call must be recorded exactly once")
        entry = entries[0]
        self.assertEqual(entry["prompt_tokens"], 1200)
        self.assertEqual(entry["cached_tokens"], 900)
        self.assertEqual(entry["completion_tokens"], 60)


class TestSummary(_TempLog):
    FIXTURE = [
        {"prompt_tokens": 1000, "cached_tokens": 800, "completion_tokens": 100},
        {"prompt_tokens": 1000, "cached_tokens": 0, "completion_tokens": 300},
        {"prompt_tokens": 1000, "cached_tokens": 1000, "completion_tokens": 200},
        {"prompt_tokens": 1000, "cached_tokens": 0, "completion_tokens": 400},
    ]

    def test_summary_numbers_on_a_fixture_log(self):
        stats = request_log.summarize(self.FIXTURE)
        self.assertEqual(stats["calls"], 4)
        self.assertEqual(stats["prompt_tokens"], 4000)
        self.assertEqual(stats["cached_tokens"], 1800)
        self.assertEqual(stats["cache_hit_share"], 0.45)
        self.assertEqual(stats["median_output_tokens"], 250)
        self.assertEqual(stats["p90_output_tokens"], 400)
        # Input is charged on the uncached part only: (4000 - 1800) * $1.70/M.
        self.assertAlmostEqual(stats["input_aud"], 2200 * 1.70 / 1_000_000)
        self.assertAlmostEqual(stats["output_aud"], 1000 * 6.70 / 1_000_000)
        self.assertAlmostEqual(stats["estimated_aud"],
                              2200 * 1.70 / 1_000_000 + 1000 * 6.70 / 1_000_000)

    def test_summary_command_reads_the_fixture_log(self):
        with open(os.environ["AGENTAUS_REQUEST_LOG"], "w", encoding="utf-8") as fh:
            for entry in self.FIXTURE:
                fh.write(json.dumps(entry) + "\n")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            request_log.main(["--summary"])
        out = buf.getvalue()
        self.assertIn("cache-hit share: 45.0%", out)
        self.assertIn("median 250", out)
        self.assertIn("p90 400", out)


if __name__ == "__main__":
    unittest.main()


class RecordingIsOffUntilTheServerTurnsItOn(unittest.TestCase):
    """Importing the bridge (the test suite, helper scripts) must never write to the home."""

    def test_no_env_and_not_enabled_writes_nothing(self):
        import agentaus_bridge.request_log as rl

        saved_env, saved_flag, saved_default = os.environ.pop("AGENTAUS_REQUEST_LOG", None), rl._recording, rl.DEFAULT_LOG
        with tempfile.TemporaryDirectory() as tmp:
            rl.DEFAULT_LOG = Path(tmp) / "request_log.jsonl"
            try:
                rl._recording = False
                rl.record_usage({"prompt_tokens": 5, "completion_tokens": 1})
                self.assertFalse(rl.DEFAULT_LOG.exists())
                rl.enable_recording()
                rl.record_usage({"prompt_tokens": 5, "completion_tokens": 1})
                self.assertTrue(rl.DEFAULT_LOG.exists())
            finally:
                rl._recording, rl.DEFAULT_LOG = saved_flag, saved_default
                if saved_env is not None:
                    os.environ["AGENTAUS_REQUEST_LOG"] = saved_env
