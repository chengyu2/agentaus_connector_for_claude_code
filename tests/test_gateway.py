"""gateway.py: other local programs reach Agentaus through the bridge, under its one limit."""

import json
import unittest

import httpx
from fastapi.testclient import TestClient

from agentaus_bridge import server, throttle
from agentaus_bridge.config import settings


class Gateway(unittest.TestCase):
    def setUp(self):
        self.saved = (settings.agentaus_base_url, settings.agentaus_api_key,
                      getattr(server.app.state, "client", None))
        settings.agentaus_base_url = "https://agentaus.test"
        settings.agentaus_api_key = "bridge-key"
        self.seen = []
        self.busy_during = []

        def handler(request: httpx.Request) -> httpx.Response:
            self.seen.append(request)
            self.busy_during.append(self.limit.busy)
            if request.url.path.endswith("/chat/completions"):
                return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                      content=b"data: {\"x\": 1}\n\ndata: [DONE]\n\n")
            return httpx.Response(201, json={"id": "inst1"})

        self.limit = throttle.AdaptiveLimit(3, 0.0)
        server.app.state.client = httpx.AsyncClient(transport=throttle.LimitedTransport(
            httpx.MockTransport(handler), adaptive=lambda: self.limit))
        self.client = TestClient(server.app)

    def tearDown(self):
        settings.agentaus_base_url, settings.agentaus_api_key, client = self.saved
        server.app.state.client = client

    def test_a_chat_call_goes_upstream_unchanged_under_the_limit(self):
        body = {"model": "agentaus.v1", "stream": True, "messages": []}
        r = self.client.post("/agentaus/api/v1/chat/completions?x=1", json=body,
                             headers={"Authorization": "Bearer caller-key",
                                      "Accept-Encoding": "br"})
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"[DONE]", r.content)
        (sent,) = self.seen
        self.assertEqual(str(sent.url), "https://agentaus.test/api/v1/chat/completions?x=1")
        self.assertEqual(sent.headers["authorization"], "Bearer caller-key")
        self.assertEqual(sent.headers["accept-encoding"], "br")   # the caller's own, not httpx's
        self.assertEqual(json.loads(sent.content), body)
        self.assertEqual(self.busy_during, [1])     # it held one of the bridge's slots
        self.assertEqual(self.limit.busy, 0)        # and gave it back when the reply ended

    def test_doc_hub_calls_pass_too_and_get_the_bridges_key_when_they_have_none(self):
        r = self.client.post("/agentaus/api/v1/datasets/ds1/instances",
                             files={"file": ("a.md", b"# hi", "text/markdown")},
                             data={"external_id": "a.md"})
        self.assertEqual((r.status_code, r.json()), (201, {"id": "inst1"}))
        self.assertEqual(self.seen[0].headers["authorization"], "Bearer bridge-key")
        self.assertIn(b'name="external_id"', self.seen[0].content)
        r = self.client.delete("/agentaus/api/v1/datasets/ds1/instances/inst1")
        self.assertEqual(self.seen[1].method, "DELETE")

    def test_a_web_page_cannot_use_it(self):
        r = self.client.post("/agentaus/api/v1/chat/completions", json={},
                             headers={"Origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.seen, [])


if __name__ == "__main__":
    unittest.main()
