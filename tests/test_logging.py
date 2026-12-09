"""Logging must be sufficient to diagnose a stall without guessing.

This exists because it was not. A plain "hello" on a large session produced no
response, and the log showed only sixty identical "200 OK" lines: no request arrival,
no phase timings, no way to tell a summarisation call from the real turn, and complete
silence when the client gave up. The cause had to be inferred from an *absence* of
lines rather than read from them.
"""

from __future__ import annotations

import logging
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agentaus_bridge import server  # noqa: E402
from agentaus_bridge import request_log  # noqa: E402

_SPLIT = ("server", "request_log", "bridge_responses", "upstream_http", "passthrough",
          "conversation_text", "helper_calls", "graph_turn", "tool_handling",
          "stall_check", "context_window", "stream_delivery", "agentaus_stream",
          "agentaus_turn")


def _bridge_source() -> str:
    """server.py and the modules split out of it: the request path spans all of them."""
    folder = os.path.dirname(server.__file__)
    return "".join(open(os.path.join(folder, f"{name}.py")).read() for name in _SPLIT)


class TestRequestScopedLogging(unittest.TestCase):
    def test_every_request_path_log_call_carries_a_request_id(self):
        """A line without an id cannot be tied to the turn that produced it."""
        source = _bridge_source()
        bare = re.findall(r"^\s*log\.(?:info|warning|error)\(", source, re.M)

        # Only the three startup lines may be bare: they belong to no request.
        self.assertLessEqual(len(bare), 3,
                             f"{len(bare)} request-path log calls have no request id")

    def test_log_helper_prefixes_the_id(self):
        with self.assertLogs("agentaus-bridge", level="INFO") as captured:
            token = request_log._request_id.set("abcd1234")
            try:
                request_log.rlog(logging.INFO, "something happened")
            finally:
                request_log._request_id.reset(token)

        self.assertIn("req abcd1234 something happened", captured.output[0])

    def test_ids_are_distinct_per_request(self):
        self.assertNotEqual(request_log._new_request_id(), request_log._new_request_id())


class TestPhaseLogging(unittest.TestCase):
    def test_a_phase_logs_both_start_and_end(self):
        """A start with no matching end is the signature of a hang - which is only
        visible if the start was logged at all."""
        with self.assertLogs("agentaus-bridge", level="INFO") as captured:
            with request_log._Phase("compaction", "est 400,000 tok"):
                pass

        joined = "\n".join(captured.output)
        self.assertIn("compaction start", joined)
        self.assertIn("est 400,000 tok", joined, "the start line must carry the detail")
        self.assertRegex(joined, r"compaction done in \d+\.\d+s")

    def test_a_failed_phase_names_the_exception_type(self):
        """CancelledError carries no message; "ended after 0.0s:" says nothing."""
        with self.assertLogs("agentaus-bridge", level="WARNING") as captured:
            try:
                with request_log._Phase("compaction"):
                    raise __import__("asyncio").CancelledError()
            except BaseException:
                pass

        self.assertIn("CancelledError", "\n".join(captured.output))

    def test_a_failed_phase_still_reports_its_duration(self):
        with self.assertLogs("agentaus-bridge", level="WARNING") as captured:
            try:
                with request_log._Phase("compaction"):
                    raise RuntimeError("upstream refused")
            except RuntimeError:
                pass

        joined = "\n".join(captured.output)
        self.assertIn("upstream refused", joined)
        self.assertRegex(joined, r"ended after \d+\.\d+s")


class TestDiagnosticCoverage(unittest.TestCase):
    """The specific things whose absence made the original stall unreadable."""

    def setUp(self) -> None:
        self.source = _bridge_source()

    def test_requests_are_logged_on_arrival_not_only_on_completion(self):
        """A hung request never completes, so a completion-only log never mentions it.

        This is precisely what hid the stall: the turn was logged only when it
        finished, and it never finished.
        """
        self.assertIn('rlog(\n        logging.INFO,\n        "recv model=', self.source)
        self.assertIn("bytes=%d", self.source,
                      "arrival should record the payload size")
        self.assertIn("msgs=%d", self.source,
                      "arrival should record how many messages were sent")

    def test_client_disconnects_are_logged(self):
        self.assertIn("client disconnected after", self.source,
                      "an abandoned turn must not look like one still running")

    def test_compaction_is_timed(self):
        self.assertIn('_Phase("compaction"', self.source,
                      "the slowest phase must report its own duration")

    def test_passthrough_is_logged(self):
        """Claude-model turns were previously invisible in the log entirely."""
        self.assertIn("passthrough -> ", self.source)



class TestDatedRotatedLog(unittest.TestCase):
    """Measured 8 Dec 2026: 74k undated lines over 23 days in one file; day boundaries could
    only be found where the clock went backwards."""

    def test_lines_carry_the_date(self):
        import time
        from agentaus_bridge import log_files
        formatter = logging.Formatter(log_files.FORMAT, log_files.DATEFMT)
        record = logging.LogRecord("agentaus-bridge", logging.INFO, __file__, 1, "hi", (), None)
        record.created = time.mktime((2026, 12, 9, 13, 5, 7, 0, 0, -1))
        self.assertRegex(formatter.format(record),
                         r"^2026-12-09 13:05:07 INFO    agentaus-bridge: hi$")

    def _service_log(self, size: int):
        """A temp log file held open on a spare descriptor, as launchd holds the real one."""
        import tempfile
        folder = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, folder, True)
        path = os.path.join(folder, "agentaus-bridge.log")
        with open(path, "wb") as fh:
            fh.write(b"x" * size)
        fd = os.open(path, os.O_WRONLY | os.O_APPEND)
        self.addCleanup(os.close, fd)
        return path, fd

    def test_the_service_log_is_rotated_past_its_size(self):
        from agentaus_bridge import log_files
        path, fd = self._service_log(2048)
        rotator = log_files.Rotator(path, 1024, backups=2, fd=fd, also=())
        self.assertTrue(rotator.maybe_rotate())
        self.assertEqual(os.path.getsize(path + ".1"), 2048)
        # The held descriptor now writes to the fresh file, not the old one.
        os.write(fd, b"after\n")
        with open(path, "rb") as fh:
            self.assertEqual(fh.read(), b"after\n")
        self.assertEqual(os.path.getsize(path + ".1"), 2048)

    def test_older_copies_shift_and_the_oldest_is_dropped(self):
        from agentaus_bridge import log_files
        path, fd = self._service_log(2048)
        for n, body in ((1, b"one"), (2, b"two")):
            with open(f"{path}.{n}", "wb") as fh:
                fh.write(body)
        log_files.Rotator(path, 1024, backups=2, fd=fd, also=()).rotate()
        with open(path + ".2", "rb") as fh:
            self.assertEqual(fh.read(), b"one")
        self.assertFalse(os.path.exists(path + ".3"))

    def test_a_small_log_and_a_terminal_are_left_alone(self):
        from agentaus_bridge import log_files
        path, fd = self._service_log(10)
        self.assertFalse(log_files.Rotator(path, 1024, 2, fd=fd, also=()).maybe_rotate())
        # stderr under the test runner is not this file: nothing is rotated.
        other, _ = self._service_log(4096)
        self.assertFalse(log_files.Rotator(other, 1024, 2).active())
        self.assertIsNone(log_files.install_rotation(other, 0.001, 2))
        self.assertFalse(os.path.exists(other + ".1"))

    def test_the_recv_line_names_the_session_and_folder(self):
        from starlette.requests import Request
        request = Request({"type": "http", "headers": [
            (b"x-claude-code-session-id", b"0123456789abcdef")]})
        body = {"system": "Working directory: /Users/me/ticket-work/inference_server\n",
                "messages": [{"role": "user", "content": "hi"}]}
        session, cwd = server._client_of(request, body)
        self.assertEqual(session, "01234567")
        self.assertEqual(cwd, "inference_server")
        self.assertEqual(server._client_of(Request({"type": "http", "headers": []}), {}),
                         ("-", "-"))
        self.assertIn("session=%s cwd=%s", _bridge_source())

if __name__ == "__main__":
    unittest.main()
