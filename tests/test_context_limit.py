"""Agentaus has a 131,072-token context window. Two failure modes are covered here.

1. Over-length requests must be rejected with an actionable message rather than
   being sent upstream.

2. Agentaus reports an over-length *streaming* request as HTTP 200 with the error
   buried in the SSE body:

       HTTP/1.1 200 OK
       data: {"error":{"code":400,"message":"The engine prompt length 224662
              exceeds the max_model_len 131072. Please reduce prompt."}}
       data: [DONE]

   The bridge parser reads chunk["choices"], which an error object does not have,
   so before this fix the error was skipped and the turn ended as an empty but
   apparently successful message - a failure with no explanation anywhere.
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402

from agentaus_bridge import server as server_mod  # noqa: E402

import stub_server  # noqa: E402
from agentaus_bridge import upstream_http  # noqa: E402

OVERSIZE_ERROR = {
    "error": {
        "code": 400,
        "message": "The engine prompt length 224662 exceeds the max_model_len 131072. "
                   "Please reduce prompt.",
        "type": "invalid_request_error",
    }
}


class _InBandErrorUpstream(BaseHTTPRequestHandler):
    """Reproduces Agentaus: HTTP 200, error inside the body."""

    def do_POST(self) -> None:
        raw = self.rfile.read(int(self.headers.get("content-length", 0) or 0))
        streaming = json.loads(raw or b"{}").get("stream")
        self.send_response(200)
        if streaming:
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            self.wfile.write(f"data: {json.dumps(OVERSIZE_ERROR)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            body = json.dumps(OVERSIZE_ERROR).encode()
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass


_SERVER: HTTPServer | None = None


def setUpModule() -> None:
    global _SERVER
    _SERVER = stub_server.start(_InBandErrorUpstream)


def tearDownModule() -> None:
    stub_server.stop(_SERVER)


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        from agentaus_bridge.config import settings

        self._saved = (
            settings.agentaus_base_url,
            settings.agentaus_api_key,
            settings.agentaus_max_input_tokens,
        )
        settings.agentaus_base_url = stub_server.url(_SERVER)
        settings.agentaus_api_key = "test-key"
        # The learned window is module state; without clearing it a limit picked up
        # by an earlier test silently overrides the one set here.
        upstream_http._reset_learned_limit()
        self._saved_explicit = settings.max_input_tokens_is_explicit
        settings.max_input_tokens_is_explicit = True
        # The stub answers every request with an error, so the real one-second retry
        # backoff would make this file sleep for half a minute.
        self._saved_backoff = settings.retry_backoff_seconds
        settings.retry_backoff_seconds = 0.01

    def tearDown(self) -> None:
        from agentaus_bridge.config import settings

        (
            settings.agentaus_base_url,
            settings.agentaus_api_key,
            settings.agentaus_max_input_tokens,
        ) = self._saved
        settings.max_input_tokens_is_explicit = self._saved_explicit
        settings.retry_backoff_seconds = self._saved_backoff
        upstream_http._reset_learned_limit()

    def _post(self, text: str, stream: bool, max_tokens: int = 64):
        from agentaus_bridge import server

        with TestClient(server.app) as client:
            return client.post(
                "/v1/messages",
                json={
                    "model": "agentaus",
                    "max_tokens": max_tokens,
                    "stream": stream,
                    "messages": [{"role": "user", "content": text}],
                },
            )


class TestAdaptiveFitting(_Base):
    """The bridge must not refuse a request on its own arithmetic.

    Our token count is an estimate, so refusing a request the model would have
    accepted is a brittle way to fail. Agentaus states its real limit when it rejects
    something, which is better evidence than anything computed here - so the estimate
    decides only *when to compact*, a recoverable choice, and an actual rejection
    drives a tighter retry rather than ending the turn.
    """

    def test_oversized_request_is_attempted_not_refused(self):
        from agentaus_bridge.config import settings

        settings.agentaus_max_input_tokens = 1000
        response = self._post("x" * 40_000, stream=False)

        # The stub always rejects as over-length, so an error is expected - but it must
        # be Agentaus' verdict, quoted, not the bridge refusing on its own arithmetic.
        self.assertIn("Agentaus said:", response.text,
                      "the bridge refused without ever asking Agentaus")

    def test_upstream_rejection_carries_recovery_guidance(self):
        from agentaus_bridge.config import settings

        settings.agentaus_max_input_tokens = 1000
        message = self._post("x" * 40_000, stream=False).json()["error"]["message"]

        self.assertIn("prompt is too long", message,
                      "must use the wording Claude Code can auto-recover from")
        self.assertIn("/model opus", message, "must name a recovery that works")
        self.assertIn("/compact on Agentaus fails", message,
                      "must warn that /compact deadlocks when already over the window")

    def test_rejection_teaches_the_bridge_the_real_window(self):
        """The rejection states max_model_len; that is better than our default."""
        from agentaus_bridge import server as srv
        from agentaus_bridge.config import settings

        upstream_http._reset_learned_limit()
        settings.max_input_tokens_is_explicit = False
        try:
            self._post("x" * 40_000, stream=False)
            self.assertEqual(upstream_http._context_limit(), 131072,
                             "the limit stated by Agentaus was not adopted")
        finally:
            settings.max_input_tokens_is_explicit = True
            upstream_http._reset_learned_limit()

    def test_a_learned_window_only_lowers_the_configured_one(self):
        """The default sits below Agentaus's real limit for headroom; an error stating
        that real limit must not spend it."""
        from agentaus_bridge.config import settings

        saved = settings.agentaus_max_input_tokens
        upstream_http._reset_learned_limit()
        settings.max_input_tokens_is_explicit = False
        settings.agentaus_max_input_tokens = 900_000
        try:
            upstream_http._learn_limit_from("This model's maximum context length is 1048576 tokens.")
            self.assertEqual(upstream_http._context_limit(), 900_000)
            upstream_http._learn_limit_from("exceeds the max_model_len 500000")
            self.assertEqual(upstream_http._context_limit(), 500_000)
        finally:
            settings.agentaus_max_input_tokens = saved
            settings.max_input_tokens_is_explicit = True
            upstream_http._reset_learned_limit()

    def test_compaction_point_is_in_tokens(self):
        """AGENTAUS_COMPACT_AT is a token count; compaction gets it as a fraction of the
        window, keeps the configured proportion on a smaller window, and the older
        fraction setting still wins when set explicitly."""
        from agentaus_bridge.config import (AGENTAUS_COMPACT_AT, AGENTAUS_CONTEXT_WINDOW,
                                            Settings)

        s = Settings()
        s.compact_threshold_is_explicit = False
        s.agentaus_compact_at = 820_000
        self.assertEqual(int(900_000 * s.compact_fraction(900_000)), 820_000)
        ratio = AGENTAUS_COMPACT_AT / AGENTAUS_CONTEXT_WINDOW
        self.assertEqual(s.compact_fraction(500_000), ratio)
        self.assertLess(s.compact_fraction(500_000), 1.0)
        s.compact_threshold_is_explicit = True
        s.agentaus_compact_threshold = 0.5
        self.assertEqual(s.compact_fraction(900_000), 0.5)

    def test_distillation_waits_until_the_window_needs_it(self):
        """Distillation starts at a share of the compaction point. Measured 2 Dec 2026: a
        254k-token conversation in the 900k window spent 10 min 48 s condensing results
        to save 0.7%, before its own 39 s call. Under the floor that work is skipped."""
        from agentaus_bridge.config import Settings

        s = Settings()
        s.compact_threshold_is_explicit = False
        s.agentaus_compact_at = 820_000
        s.agentaus_distill_from_share = 0.5
        self.assertEqual(s.distill_from(900_000), 410_000)
        self.assertLess(254_000, s.distill_from(900_000),
                        "the conversation measured on 2 Dec would still be distilled")
        # It follows a smaller window - one learned from Agentaus, or set per machine.
        self.assertEqual(s.distill_from(131_072),
                         int(131_072 * s.compact_fraction(131_072) * 0.5))
        s.agentaus_distill_from_share = 0
        self.assertEqual(s.distill_from(900_000), 0, "a share of 0 distils every request")
        s.agentaus_distill_from_share = 0.5
        self.assertEqual(s.distill_from(0), 0, "an unknown window distils every request")

    def test_small_request_reaches_upstream_untouched(self):
        from agentaus_bridge.config import settings

        settings.agentaus_max_input_tokens = 131072
        response = self._post("hello", stream=False)

        self.assertIn("Agentaus said:", response.text,
                      "a small request should have gone straight upstream")

    def test_request_is_still_attempted_with_compaction_disabled(self):
        from agentaus_bridge.config import settings

        settings.agentaus_auto_trim = False
        try:
            response = self._post("x" * 40_000, stream=False)
        finally:
            settings.agentaus_auto_trim = True

        self.assertIn("Agentaus said:", response.text)

    def test_fit_shrinks_the_target_on_each_retry(self):
        """Each retry must aim lower - repeating the same arithmetic would just fail again."""
        from agentaus_bridge.config import settings

        self.assertLess(settings.agentaus_fit_shrink, 1.0)
        self.assertGreater(settings.agentaus_fit_attempts, 0)


class TestInBandErrorSurfacing(_Base):
    """The core bug: HTTP 200 + error in body became a silent empty reply."""

    def setUp(self) -> None:
        super().setUp()
        from agentaus_bridge.config import settings

        settings.agentaus_max_input_tokens = 0  # bypass the guard to reach the stub

    def test_streaming_in_band_error_reaches_the_client(self):
        """The exact regression: message_start -> message_stop with no content."""
        body = self._post("hi", stream=True).text

        self.assertIn("max_model_len", body, "the upstream reason must survive")
        self.assertIn("message_stop", body, "stream must still terminate")
        has_error_event = "event: error" in body or '"type": "error"' in body
        self.assertTrue(has_error_event, f"no error event in stream:\n{body[:400]}")
        self.assertIn("/model opus", body, "an over-length error must name a working recovery")

    def test_buffered_in_band_error_reaches_the_client(self):
        body = self._post("hi", stream=False).text

        self.assertIn("max_model_len", body)


class TestCanonicalOverLengthWording(_Base):
    """Claude Code matches on Anthropic's "prompt is too long" to auto-compact and
    retry. If our wording drifts, an over-length turn dies instead of recovering."""

    def test_preflight_error_uses_canonical_wording(self):
        from agentaus_bridge.config import settings

        settings.agentaus_max_input_tokens = 1000
        message = self._post("x" * 40_000, stream=False).json()["error"]["message"]

        self.assertTrue(
            message.startswith("prompt is too long:"),
            f"Claude Code will not recognise this as over-length: {message[:80]!r}",
        )

    def test_upstream_error_uses_canonical_wording(self):
        from agentaus_bridge.config import settings

        settings.agentaus_max_input_tokens = 0  # let the stub's error through
        body = self._post("hi", stream=True).text

        self.assertIn("prompt is too long", body)


if __name__ == "__main__":
    unittest.main()


class TestTrimReachesUpstream(unittest.TestCase):
    """Regression: trimming was applied to `body` *after* the upstream payload had
    already been built from it, so the full untrimmed conversation was still sent.
    Unit-testing the trim function in isolation cannot catch that - only asserting
    on what the upstream actually received can."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.received = []
        received = cls.received

        class _Recorder(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                raw = self.rfile.read(int(self.headers.get("content-length", 0) or 0))
                received.append(json.loads(raw or b"{}"))
                body = json.dumps({
                    "choices": [{"index": 0, "finish_reason": "stop",
                                 "message": {"role": "assistant", "content": "ok"}}],
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                }).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a) -> None:
                pass

        cls.server = stub_server.start(_Recorder)

    @classmethod
    def tearDownClass(cls) -> None:
        stub_server.stop(cls.server)

    def test_upstream_receives_the_trimmed_conversation(self):
        from agentaus_bridge import server
        from agentaus_bridge.config import settings

        self.received.clear()
        saved = (settings.agentaus_base_url, settings.agentaus_api_key,
                 settings.agentaus_max_input_tokens, settings.agentaus_auto_trim)
        settings.agentaus_base_url = stub_server.url(self.server)
        settings.agentaus_api_key = "k"
        settings.agentaus_max_input_tokens = 2000
        settings.agentaus_auto_trim = True
        settings.max_input_tokens_is_explicit = True
        upstream_http._reset_learned_limit()
        try:
            messages = []
            for i in range(20):
                messages.append({"role": "user", "content": f"turn {i} " + "filler " * 400})
                messages.append({"role": "assistant", "content": "ok"})
            messages.append({"role": "user", "content": "final question"})
            with TestClient(server.app) as client:
                client.post("/v1/messages", json={
                    "model": "agentaus", "max_tokens": 32,
                    "stream": False, "messages": messages,
                })
        finally:
            (settings.agentaus_base_url, settings.agentaus_api_key,
             settings.agentaus_max_input_tokens, settings.agentaus_auto_trim) = saved

        self.assertGreaterEqual(len(self.received), 1, "upstream was not called")
        # Compaction summarises first, so the actual turn is the final request.
        sent = self.received[-1]["messages"]
        self.assertLess(len(sent), len(messages),
                        "upstream got the full conversation - the trim was discarded")
        blob = json.dumps(sent)
        self.assertIn("final question", blob, "the question being answered was lost")
        self.assertLess(len(blob) // 4, 2000 * 2, "trimmed payload still far over the limit")
