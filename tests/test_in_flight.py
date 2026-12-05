"""In-flight request counting for /healthz.

GovBot restarts the bridge only when in_flight == 0, so the count must cover the
whole lifetime of a /v1/messages request - including errors and client
disconnects - and must never count anything else.
"""

from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agentaus_bridge import in_flight, server  # noqa: E402


def run(coro):
    return asyncio.run(coro)


class InFlight(unittest.TestCase):
    def setUp(self) -> None:
        in_flight.COUNT = 0

    def test_count_is_one_while_a_messages_request_is_served(self) -> None:
        released = asyncio.Event()

        async def app(scope, receive, send):
            await released.wait()

        async def go():
            task = asyncio.ensure_future(in_flight.InFlight(app)(
                {"type": "http", "path": "/v1/messages"}, None, None))
            await asyncio.sleep(0)
            self.assertEqual(in_flight.COUNT, 1)
            released.set()
            await task
            self.assertEqual(in_flight.COUNT, 0)

        run(go())

    def test_count_returns_to_zero_when_the_app_raises(self) -> None:
        async def app(scope, receive, send):
            raise RuntimeError("boom")

        async def go():
            with self.assertRaises(RuntimeError):
                await in_flight.InFlight(app)(
                    {"type": "http", "path": "/v1/messages"}, None, None)
            self.assertEqual(in_flight.COUNT, 0)

        run(go())

    def test_healthz_is_never_counted(self) -> None:
        async def app(scope, receive, send):
            pass

        async def go():
            await in_flight.InFlight(app)(
                {"type": "http", "path": "/healthz"}, None, None)
            self.assertEqual(in_flight.COUNT, 0)

        run(go())

    def test_healthz_reports_in_flight(self) -> None:
        data = run(server.healthz()).body
        import json
        self.assertIn("in_flight", json.loads(data))


if __name__ == "__main__":
    unittest.main()
