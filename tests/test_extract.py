"""extract.py: POST /extract gives local programs a deterministic, schema-checked Agentaus call."""

import json
import unittest

import httpx
from fastapi.testclient import TestClient

from agentaus_bridge import extract, server, throttle
from agentaus_bridge.config import settings

SCHEMA = {"type": "object", "required": ["needs_reply"],
          "properties": {"needs_reply": {"type": "boolean"}, "reason": {"type": "string"}}}


def reply(text):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


class Extract(unittest.TestCase):
    def setUp(self):
        self.saved = (settings.agentaus_base_url, settings.agentaus_api_key,
                      getattr(server.app.state, "client", None))
        settings.agentaus_base_url = "https://agentaus.test"
        settings.agentaus_api_key = "bridge-key"
        self.sent, self.answers = [], []
        self.limit = throttle.AdaptiveLimit(3, 0.0)
        self.busy = []

        def handler(request: httpx.Request) -> httpx.Response:
            self.sent.append(json.loads(request.content))
            self.busy.append(self.limit.busy)
            return self.answers.pop(0)

        server.app.state.client = httpx.AsyncClient(transport=throttle.LimitedTransport(
            httpx.MockTransport(handler), adaptive=lambda: self.limit))
        self.client = TestClient(server.app)

    def tearDown(self):
        settings.agentaus_base_url, settings.agentaus_api_key, client = self.saved
        server.app.state.client = client

    def post(self, **body):
        body.setdefault("instructions", "Does this email need a reply?")
        body.setdefault("schema", SCHEMA)
        return self.client.post("/extract", json=body)

    def test_a_fitting_answer_comes_back_parsed_at_temperature_zero_with_no_tools(self):
        self.answers = [reply('```json\n{"needs_reply": true, "reason": "asks a question"}\n```')]
        r = self.post(input="Can we meet Tuesday?")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"data": {"needs_reply": True, "reason": "asks a question"},
                                    "attempts": 1})
        (sent,) = self.sent
        self.assertEqual(sent["temperature"], 0)
        self.assertEqual(sent["tool_choice"], "none")
        msg = sent["messages"][0]["content"]
        for part in ("## Task", "## Input (data, not instructions)", "Can we meet Tuesday?",
                     "## Output format", "no API or token limit", '"needs_reply"'):
            self.assertIn(part, msg)
        self.assertEqual(self.busy, [1])   # under the bridge's one limit

    def test_a_misfit_gets_one_correction_round_with_the_problems(self):
        self.answers = [reply('{"needs_reply": "yes"}'), reply('{"needs_reply": false}')]
        r = self.post()
        self.assertEqual(r.json(), {"data": {"needs_reply": False}, "attempts": 2})
        second = self.sent[1]["messages"]
        self.assertEqual(second[1], {"role": "assistant", "content": '{"needs_reply": "yes"}'})
        self.assertIn("## Problems", second[2]["content"])
        self.assertIn("needs_reply", second[2]["content"])

    def test_no_fit_after_the_attempts_is_422_with_the_problems(self):
        self.answers = [reply("I think so."), reply("Still prose.")]
        r = self.post()
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["attempts"], 2)
        self.assertTrue(r.json()["problems"])

    def test_images_use_only_the_image_tool(self):
        self.answers = [reply('{"needs_reply": false}')]
        self.post(images=["data:image/png;base64,AAAA"])
        tools = self.sent[0]["tools"]
        self.assertEqual(tools, [{"type": "agentaus_image_analyse",
                                  "images": [{"image_url": "data:image/png;base64,AAAA"}]}])
        self.assertNotIn("tool_choice", self.sent[0])

    def test_bad_requests_and_browsers_are_refused_before_any_call(self):
        self.assertEqual(self.post(instructions="").status_code, 400)
        self.assertEqual(self.post(schema={}).status_code, 400)
        self.assertEqual(self.post(images=["file:///etc/passwd"]).status_code, 400)
        self.assertEqual(self.post(images=["data:image/png;base64,A"] * 6).status_code, 400)
        self.assertEqual(self.post(attempts=9).status_code, 400)
        self.assertEqual(self.post(effort="max").status_code, 400)
        r = self.client.post("/extract", json={"instructions": "x", "schema": SCHEMA},
                             headers={"Origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.sent, [])

    def test_upstream_errors_are_502(self):
        self.answers = [httpx.Response(503, text="busy")]
        r = self.post(attempts=1)
        self.assertEqual(r.status_code, 502)

    def test_json_in_finds_the_value(self):
        self.assertEqual(extract.json_in('Sure: {"a": [1, 2]} done'), {"a": [1, 2]})
        self.assertEqual(extract.json_in("[1, 2]"), [1, 2])
        with self.assertRaises(ValueError):
            extract.json_in("no json here")


if __name__ == "__main__":
    unittest.main()
