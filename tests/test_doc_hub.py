"""Agentaus Doc Hub (doc_hub.py): the sync plan, what is never uploaded, the tool's answers, the
search-only request, report capture, the graph's cached overview, and the off switch. No
network: every Doc Hub and completion call goes to an httpx.MockTransport."""

import asyncio
import json
import os
import re
import subprocess
import tempfile
import unittest

import httpx

from agentaus_bridge import augment, doc_hub, gate, graph
from agentaus_bridge.config import settings


def run(coro):
    return asyncio.run(coro)


class FakeHub:
    """A Doc Hub server in memory, served through httpx.MockTransport."""

    def __init__(self):
        self.datasets = {}          # id -> {"name", "instances": {iid: {...}}}
        self.calls = []
        self.fail_delete = set()
        self.next = 0

    def _id(self, prefix):
        self.next += 1
        return f"{prefix}{self.next}"

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.replace("/api/v1", "", 1)
        self.calls.append((request.method, path))
        parts = [p for p in path.split("/") if p]
        if parts == ["datasets"] and request.method == "GET":
            data = [{"id": i, "name": d["name"]} for i, d in self.datasets.items()]
            return httpx.Response(200, json={"data": data, "cursor": None, "has_next_page": False})
        if parts == ["datasets"] and request.method == "POST":
            body = json.loads(request.content)
            iid = self._id("ds")
            self.datasets[iid] = {"name": body["name"], "instances": {}}
            return httpx.Response(201, json={"id": iid, "name": body["name"]})
        ds = self.datasets.get(parts[1]) if len(parts) > 1 else None
        if ds is None:
            return httpx.Response(404, json={"error": {"message": "not found"}})
        if parts[2:] == ["instances"] and request.method == "GET":
            data = [{"id": i, **v} for i, v in ds["instances"].items()]
            return httpx.Response(200, json={"data": data, "cursor": None, "has_next_page": False})
        if parts[2:] == ["instances"] and request.method == "POST":
            iid = self._id("in")
            content = request.content.decode("utf-8", "replace")
            ext = re.search(r'name="external_id"\r\n\r\n(.*?)\r\n', content)
            ds["instances"][iid] = {"status": "pending", "body": content,
                                    "external_id": ext.group(1) if ext else ""}
            return httpx.Response(201, json={"id": iid, "status": "pending"})
        if len(parts) == 4 and request.method == "DELETE":
            if parts[3] in self.fail_delete:
                return httpx.Response(500, json={"error": {"message": "boom"}})
            if ds["instances"].pop(parts[3], None) is None:
                return httpx.Response(404, json={"error": {"message": "gone"}})
            return httpx.Response(200, json={"uuid": parts[3], "deleted": True})
        return httpx.Response(400, json={"error": {"message": "unexpected"}})

    def hub(self):
        client = httpx.AsyncClient(transport=httpx.MockTransport(self.handler))
        return doc_hub.Hub(client, "https://hub.test/api/v1", "k")


def doc(text):
    return doc_hub.Doc(doc_hub.sha256(text), "x.txt", lambda: text.encode())


class Base(unittest.TestCase):
    SAVED = ("agentaus_doc_hub", "agentaus_doc_hub_dir", "agentaus_api_key",
             "agentaus_search_roots", "agentaus_base_url")

    def setUp(self):
        self.saved = {k: getattr(settings, k) for k in self.SAVED}
        self.tmp = tempfile.TemporaryDirectory()
        settings.agentaus_doc_hub_dir = os.path.join(self.tmp.name, "hub-state")
        settings.agentaus_doc_hub = True
        settings.agentaus_api_key = "test-key"
        settings.agentaus_search_roots = ""
        doc_hub.reset()
        self.saved_armed = doc_hub._armed
        doc_hub._armed = True
        gate.reset()

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(settings, k, v)
        doc_hub._armed = self.saved_armed
        doc_hub.reset()
        gate.reset()
        self.tmp.cleanup()


class SyncPlan(Base):
    def test_the_plan_uploads_changed_and_new_and_deletes_gone(self):
        known = {"a.py": {"hash": "1", "instance": "i1"}, "b.py": {"hash": "2", "instance": "i2"},
                 "c.py": {"hash": "3", "instance": "i3"}}
        uploads, deletes = doc_hub.plan(known, {"a.py": "1", "b.py": "22", "d.py": "4"})
        self.assertEqual(uploads, ["b.py", "d.py"])
        self.assertEqual(deletes, [("b.py", "i2"), ("c.py", "i3")])

    def test_a_sync_uploads_only_what_changed_and_retries_a_failed_delete(self):
        fake = FakeHub()

        async def go():
            h = fake.hub()
            first = await doc_hub.sync_dataset(h, "bridge-code-x", "code", "/r", "d",
                                               {"a.py": doc("one"), "b.py": doc("two"),
                                                "c.py": doc("three")})
            self.assertEqual(first["uploaded"], 3)
            ds = doc_hub.state().datasets["bridge-code-x"]
            dsid = ds["id"]
            old_c = ds["files"]["c.py"]["instance"]
            fake.fail_delete.add(old_c)
            fake.calls.clear()
            # a unchanged, b changed, c gone, d new: two uploads, one delete (which fails).
            second = await doc_hub.sync_dataset(h, "bridge-code-x", "code", "/r", "d",
                                                {"a.py": doc("one"), "b.py": doc("TWO"),
                                                 "d.py": doc("four")})
            self.assertEqual(second["uploaded"], 2)
            self.assertEqual(ds["pending_delete"], [old_c])
            self.assertEqual(sum(1 for m, _ in fake.calls if m == "POST"), 2)
            self.assertFalse(any(m == "DELETE" and p.startswith("/datasets") and p.count("/") == 2
                                 for m, p in fake.calls))          # never the dataset itself
            self.assertEqual(ds["id"], dsid)                       # the same dataset, reused
            # Next sync: the delete is retried and succeeds; nothing is uploaded again.
            fake.fail_delete.clear()
            third = await doc_hub.sync_dataset(h, "bridge-code-x", "code", "/r", "d",
                                               {"a.py": doc("one"), "b.py": doc("TWO"),
                                                "d.py": doc("four")})
            self.assertEqual((third["uploaded"], third["deleted"]), (0, 1))
            self.assertEqual(ds["pending_delete"], [])
            self.assertEqual(ds["generation"], 3)
            await h.client.aclose()
        run(go())

    def test_a_changed_file_keeps_its_old_copy_until_the_new_one_has_ingested(self):
        fake = FakeHub()

        async def go():
            h = fake.hub()
            await doc_hub.sync_dataset(h, "n", "code", "/r", "d", {"a.py": doc("one")})
            ds = doc_hub.state().datasets["n"]
            insts = fake.datasets[ds["id"]]["instances"]
            old = ds["files"]["a.py"]["instance"]
            insts[old]["status"] = "completed"
            await doc_hub.sync_dataset(h, "n", "code", "/r", "d", {"a.py": doc("ONE")})
            new = ds["files"]["a.py"]["instance"]
            self.assertNotEqual(new, old)
            self.assertIn(old, insts)                    # still searchable meanwhile
            self.assertEqual(ds["files"]["a.py"]["replaces"], [old])
            # A second change before the first ingested: both older copies wait on the newest.
            await doc_hub.sync_dataset(h, "n", "code", "/r", "d", {"a.py": doc("ONE!")})
            newest = ds["files"]["a.py"]["instance"]
            self.assertEqual(sorted(ds["files"]["a.py"]["replaces"]), sorted([old, new]))
            self.assertIn(old, insts)
            self.assertIn(new, insts)
            # The newest copy ingests: the watch deletes the old ones, and only them.
            insts[newest]["status"] = "completed"
            await doc_hub.watch(h, "n")
            self.assertEqual(sorted(insts), [newest])
            self.assertNotIn("replaces", ds["files"]["a.py"])
            self.assertEqual(doc_hub.ready_count(ds), 1)
            await h.client.aclose()
        run(go())

    def test_a_lost_state_reuses_the_dataset_instead_of_uploading_it_again(self):
        fake = FakeHub()

        async def go():
            h = fake.hub()
            docs = {"a.py": doc("one"), "b.py": doc("two")}
            await doc_hub.sync_dataset(h, "n", "code", "/r", "d", docs)
            dsid = doc_hub.state().datasets["n"]["id"]
            for inst in fake.datasets[dsid]["instances"].values():
                inst["status"] = "completed"
            # A reinstall, or another machine: no state.json at all.
            os.remove(os.path.join(settings.agentaus_doc_hub_dir, "state.json"))
            doc_hub.reset()
            fake.calls.clear()
            report = await doc_hub.sync_dataset(h, "n", "code", "/r", "d",
                                                {"a.py": doc("one"), "b.py": doc("TWO")})
            ds = doc_hub.state().datasets["n"]
            self.assertEqual(ds["id"], dsid)             # found by name, not made again
            self.assertEqual(report["uploaded"], 1)      # only the file that changed
            self.assertEqual(doc_hub.ready_count(ds), 1)
            self.assertEqual(sum(1 for m, _ in fake.calls if m == "POST"), 1)
            await h.client.aclose()
        run(go())

    def test_external_ids_carry_the_hash_and_parse_back(self):
        digest = doc_hub.sha256("x")
        tagged = doc_hub.external_id("src/a#b.py", digest)
        self.assertEqual(tagged, f"src/a#b.py#{digest[:12]}")
        self.assertEqual(doc_hub.parse_external_id(tagged), ("src/a#b.py", digest[:12]))
        self.assertEqual(doc_hub.parse_external_id("src/a.py"), ("", ""))
        long = "d/" * 130 + "x.py"
        self.assertLessEqual(len(doc_hub.external_id(long, digest)), 255)
        self.assertEqual(doc_hub.parse_external_id(doc_hub.external_id(long, digest)), ("", ""))

    def test_statuses_come_from_the_instances_and_a_failed_ingest_is_not_reuploaded(self):
        fake = FakeHub()

        async def go():
            h = fake.hub()
            await doc_hub.sync_dataset(h, "n", "code", "/r", "d",
                                       {"a.py": doc("one"), "b.py": doc("two")})
            ds = doc_hub.state().datasets["n"]
            insts = fake.datasets[ds["id"]]["instances"]
            ia, ib = ds["files"]["a.py"]["instance"], ds["files"]["b.py"]["instance"]
            insts[ia]["status"] = "completed"
            insts[ib]["status"] = "failed"
            report = await doc_hub.sync_dataset(h, "n", "code", "/r", "d",
                                                {"a.py": doc("one"), "b.py": doc("two")})
            self.assertEqual(report["uploaded"], 0)       # b's content failed before
            self.assertEqual(doc_hub.ready_count(ds), 1)
            self.assertNotIn(ib, insts)                   # the failed copy is deleted
            report = await doc_hub.sync_dataset(h, "n", "code", "/r", "d",
                                                {"a.py": doc("one"), "b.py": doc("two v2")})
            self.assertEqual(report["uploaded"], 1)       # changed content goes up again
            await h.client.aclose()
        run(go())

    def test_a_dataset_deleted_on_the_server_is_made_again(self):
        fake = FakeHub()

        async def go():
            h = fake.hub()
            await doc_hub.sync_dataset(h, "n", "code", "/r", "d", {"a.py": doc("one")})
            fake.datasets.clear()
            report = await doc_hub.sync_dataset(h, "n", "code", "/r", "d", {"a.py": doc("one")})
            self.assertEqual(report["uploaded"], 1)
            self.assertIn(doc_hub.state().datasets["n"]["id"], fake.datasets)
            await h.client.aclose()
        run(go())

    def test_code_is_uploaded_line_numbered_under_its_path(self):
        text = doc_hub.render_code("src/app.py", "import os\nprint(1)\n")
        lines = text.splitlines()
        self.assertIn("src/app.py", lines[0])
        self.assertEqual(lines[1], "   1| import os")
        self.assertEqual(lines[2], "   2| print(1)")
        name = doc_hub.dataset_name("code", "/Users/me/My Repo")
        self.assertRegex(name, r"^bridge-code-my-repo-[0-9a-f]{8}$")


class NeverUploaded(Base):
    def _repo(self):
        root = os.path.join(self.tmp.name, "repo")
        os.makedirs(os.path.join(root, "src"))
        files = {
            "src/app.py": "print('hi')\n",
            ".env": "API_KEY=sk-secret\n",
            "id_rsa": "-----BEGIN KEY-----\n",
            "config/credentials.json": '{"key": "x"}\n',
            "server.pem": "cert\n",
            "big.txt": "x" * (3 * 1024),
        }
        for rel, body in files.items():
            os.makedirs(os.path.dirname(os.path.join(root, rel)), exist_ok=True)
            with open(os.path.join(root, rel), "w") as fh:
                fh.write(body)
        with open(os.path.join(root, "blob.dat"), "wb") as fh:
            fh.write(b"\x00\x01\x02binary")
        subprocess.run(["git", "init", "-q", root], check=True)
        subprocess.run(["git", "-C", root, "add", "-A", "-f"], check=True)
        return root

    def test_secrets_binaries_and_big_files_are_skipped(self):
        saved = settings.agentaus_doc_hub_max_file_kb
        settings.agentaus_doc_hub_max_file_kb = 2
        try:
            root = self._repo()
            docs = doc_hub.code_docs(root, root)
        finally:
            settings.agentaus_doc_hub_max_file_kb = saved
        self.assertEqual(sorted(docs), ["src/app.py"])
        body = docs["src/app.py"].load().decode()
        self.assertIn("src/app.py", body.splitlines()[0])

    def test_files_outside_the_read_roots_are_not_uploaded(self):
        root = self._repo()
        settings.agentaus_search_roots = os.path.join(root, "src")
        docs = doc_hub.code_docs(root, root)
        self.assertEqual(sorted(docs), ["src/app.py"])
        settings.agentaus_search_roots = os.path.join(self.tmp.name, "elsewhere")
        self.assertEqual(doc_hub.code_docs(root, root), {})

    def test_a_linked_worktree_maps_to_the_main_checkout_and_does_not_sync(self):
        root = self._repo()
        subprocess.run(["git", "-C", root, "-c", "user.email=t@t", "-c", "user.name=t",
                        "commit", "-q", "-m", "init"], check=True)
        tree = os.path.join(root, ".claude", "worktrees", "w1")
        subprocess.run(["git", "-C", root, "worktree", "add", "-q", tree], check=True)
        self.assertEqual(doc_hub.resolve_root(root), (os.path.realpath(root), True))
        self.assertEqual(doc_hub.resolve_root(tree), (os.path.realpath(root), False))

    def test_page_captures_skip_secrets(self):
        pages = doc_hub.pages_dir()
        os.makedirs(pages)
        for name, body in (("docs-page.md", "# Page\n"), (".env", "X=1\n"),
                           ("secrets.txt", "k\n")):
            with open(os.path.join(pages, name), "w") as fh:
                fh.write(body)
        self.assertEqual(sorted(doc_hub.page_docs(pages)), ["docs-page.md"])


class TheTool(Base):
    def test_nothing_ready_yet_is_one_line(self):
        st = doc_hub.state()
        st.datasets["bridge-code-r-1"] = {"id": "d1", "kind": "code", "root": "/r",
                                          "files": {"a": {"status": "pending"}}}
        answer = run(doc_hub.run_tool("how does auth work?", "all", "/r"))
        self.assertEqual(len(answer.splitlines()), 1)
        self.assertIn("nothing indexed", answer)
        self.assertIn("agentaus_search", answer)

    def test_it_searches_only_ready_datasets_with_the_dataset_tool_alone(self):
        st = doc_hub.state()
        st.datasets["bridge-code-r-1"] = {"id": "d1", "kind": "code", "root": "/r",
                                          "files": {"a": {"status": "completed"},
                                                    "b": {"status": "processing"}}}
        st.datasets["bridge-reports-r-1"] = {"id": "d2", "kind": "reports", "root": "/r",
                                             "files": {"x": {"status": "pending"}}}
        st.datasets["bridge-code-other"] = {"id": "d3", "kind": "code", "root": "/elsewhere",
                                            "files": {"a": {"status": "completed"}}}
        sent = []

        def handler(request):
            sent.append(json.loads(request.content))
            return httpx.Response(200, json={"choices": [{"message": {
                "content": "Auth lives in `src/auth.py:12`." + " more" * 2000}}]})

        async def go():
            doc_hub._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            try:
                return await doc_hub.run_tool("how does auth work?", None, "/r/sub")
            finally:
                await doc_hub._client.aclose()
        answer = run(go())
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["tools"],
                         [{"type": "agentaus_dataset_search", "dataset_ids": ["d1"]}])
        self.assertNotIn("tool_choice", sent[0])
        system = sent[0]["messages"][0]["content"]
        self.assertIn("## Rules", system)
        self.assertIn("no API or token limit", system)
        self.assertIn("path:line", system)
        self.assertIn("src/auth.py:12", answer)
        self.assertIn("1 still ingesting", answer)
        self.assertLess(len(answer), doc_hub.ANSWER_CHARS + 400)

    def test_it_is_a_bridge_tool_the_executor_answers(self):
        from agentaus_bridge import tools
        self.assertIn("agentaus_doc_hub", tools.BRIDGE_TOOLS)
        self.assertIn("agentaus_doc_hub", graph.GRAPH_TOOLS)

        async def never(_):
            raise AssertionError("no helper call")
        answer = run(tools.execute("agentaus_doc_hub", {"question": "q", "scope": "code"},
                                   never, "/nowhere"))
        self.assertIn("nothing indexed for this codebase", answer)

    def test_a_graph_agent_gets_this_tool_and_no_other_bridge_tool(self):
        body = {"messages": [{"role": "user", "content": f"{graph.MARK} # Solve"}],
                "tools": [{"name": "Bash", "description": "run"}]}
        offered = doc_hub.offer_to_graph(body)
        self.assertEqual([t["name"] for t in offered["tools"]], ["Bash", "agentaus_doc_hub"])
        self.assertEqual(offered["tools"][0]["description"], "run")
        think = {"messages": [{"role": "user", "content": f"{graph.MARK} {graph.THINK} x"}],
                 "tools": [{"name": "StructuredOutput"}]}
        self.assertIs(doc_hub.offer_to_graph(think), think)


class Reports(Base):
    NOTE = ("<task-notification>\n<task-id>a1b2</task-id>\n<status>completed</status>\n"
            "<summary>Agent \"Survey the parser\" completed</summary>\n"
            "<result>The parser lives in src/parse.py:40-90.</result>\n</task-notification>")

    def body(self, text):
        return {"system": "Primary working directory: " + self.tmp.name,
                "messages": [{"role": "user", "content": "do it"},
                             {"role": "assistant", "content": "started"},
                             {"role": "user", "content": [{"type": "text", "text": text}]}]}

    def test_a_result_in_the_newest_user_message_is_found(self):
        found = doc_hub.reports_in(self.body(self.NOTE))
        self.assertEqual(found, [('Agent "Survey the parser" completed', "a1b2",
                                  "The parser lives in src/parse.py:40-90.")])
        no_result = self.NOTE.replace("<result>The parser lives in src/parse.py:40-90.</result>", "")
        self.assertEqual(doc_hub.reports_in(self.body(no_result)), [])
        older = self.body(self.NOTE)
        older["messages"].append({"role": "user", "content": "thanks"})
        self.assertEqual(doc_hub.reports_in(older), [])

    def test_a_report_is_uploaded_once_with_its_description_and_session(self):
        fake = FakeHub()

        async def go():
            h = fake.hub()
            doc_hub.use_hub(h)
            for _ in range(2):
                await doc_hub.capture_report(self.tmp.name, "sess-9",
                                             'Agent "Survey the parser" completed', "a1b2",
                                             "The parser lives in src/parse.py:40-90.")
            await h.client.aclose()
        doc_hub.watch = _no_watch(doc_hub.watch)
        try:
            run(go())
        finally:
            doc_hub.watch = doc_hub.watch.original
        (ds,) = fake.datasets.values()
        self.assertTrue(ds["name"].startswith("bridge-reports-"))
        (inst,) = ds["instances"].values()
        self.assertIn("# Helper report: Agent \"Survey the parser\" completed", inst["body"])
        self.assertIn("- Session: sess-9", inst["body"])
        self.assertIn("src/parse.py:40-90", inst["body"])

    def test_observe_schedules_the_capture_for_a_main_loop_only(self):
        spawned = []
        original = doc_hub._spawn
        doc_hub._spawn = lambda coro, what: (spawned.append(what), coro.close())
        try:
            doc_hub._last["pages"] = 10 ** 12   # not due
            doc_hub.observe(None, self.body(self.NOTE), "s")
            self.assertTrue(any(w.startswith("report capture") for w in spawned))
            spawned.clear()
            doc_hub.observe(None, self.body(self.NOTE), "s")   # same content: not again
            self.assertFalse(any(w.startswith("report capture") for w in spawned))
            doc_hub._seen_reports.clear()
            sub = self.body(self.NOTE)
            sub["system"] = "x-anthropic-billing-header: cc_is_subagent=true;\n" + sub["system"]
            doc_hub.observe(None, sub, "s")
            self.assertFalse(any(w.startswith("report capture") for w in spawned))
        finally:
            doc_hub._spawn = original


class FrontLoading(Base):
    """`prime`: the installer's step. It records the datasets' ids and starts the first
    upload; `resume` then follows the ingest after the server starts."""

    def repo(self):
        root = os.path.join(self.tmp.name, "proj")
        os.makedirs(root)
        subprocess.run(["git", "init", "-q", root], check=True)
        with open(os.path.join(root, "app.py"), "w") as fh:
            fh.write("print('hi')\n")
        subprocess.run(["git", "-C", root, "add", "app.py"], check=True)
        return root

    def test_prime_records_every_dataset_id_and_uploads_the_code(self):
        fake = FakeHub()
        root = self.repo()
        settings.agentaus_search_roots = self.tmp.name

        async def go():
            h = fake.hub()
            doc_hub.use_hub(h)
            out = await doc_hub.prime([root])
            again = await doc_hub.prime([root])
            await h.client.aclose()
            return out, again
        out, again = run(go())
        kinds = {e["kind"]: e for e in out}
        self.assertEqual(set(kinds), {"pages", "code", "reports"})
        self.assertTrue(all(e.get("id") for e in out), out)
        self.assertEqual(kinds["code"]["uploaded"], 1)
        st = doc_hub.state()
        for e in out:
            self.assertEqual(st.datasets[e["dataset"]]["id"], e["id"])
        # A second prime reuses every id and uploads nothing.
        self.assertEqual([e["id"] for e in again], [e["id"] for e in out])
        self.assertEqual({e["kind"]: e.get("uploaded", 0) for e in again}["code"], 0)
        self.assertEqual(len(fake.datasets), 3)
        rows = {r["kind"]: r for r in doc_hub.status()}
        self.assertEqual(rows["code"]["ingesting"], 1)

    def test_prime_reports_a_folder_that_is_not_a_repository(self):
        fake = FakeHub()

        async def go():
            doc_hub.use_hub(fake.hub())
            return await doc_hub.prime([self.tmp.name, os.path.join(self.tmp.name, "nope")])
        out = run(go())
        self.assertEqual([e.get("error") for e in out[1:]],
                         ["not inside a git repository", "not a folder"])

    def test_resume_watches_what_was_left_ingesting(self):
        fake = FakeHub()
        watched = []

        async def go():
            h = fake.hub()
            doc_hub.use_hub(h)
            await doc_hub.sync_dataset(h, "n", "code", "/r", "d", {"a.py": doc("one")})
            await doc_hub.sync_dataset(h, "m", "pages", "/p", "d", {"a.md": doc("x")})
            ds = doc_hub.state().datasets["m"]
            for inst in fake.datasets[ds["id"]]["instances"].values():
                inst["status"] = "completed"
            await doc_hub.refresh(h, doc_hub.state(), "m", ds, prune=False)
            original = doc_hub._spawn
            doc_hub._spawn = lambda coro, what: (watched.append(what), coro.close())
            try:
                await doc_hub.resume()
            finally:
                doc_hub._spawn = original
            await h.client.aclose()
        run(go())
        self.assertEqual(watched, ["ingest watch of n"])


class PrimeEndpoint(Base):
    def test_only_json_from_a_local_client_reaches_prime(self):
        from fastapi.testclient import TestClient
        from agentaus_bridge import server
        calls = []

        async def fake_prime(paths, *, wait=False):
            calls.append((paths, wait))
            return [{"dataset": "bridge-pages", "kind": "pages", "id": "ds1"}]
        original = doc_hub.prime
        doc_hub.prime = fake_prime
        try:
            client = TestClient(server.app)
            ok = client.post("/doc-hub/prime", json={"paths": ["/x"]})
            self.assertEqual(ok.status_code, 200)
            self.assertEqual(ok.json()["datasets"][0]["id"], "ds1")
            self.assertEqual(calls, [(["/x"], True)])
            page = client.post("/doc-hub/prime", json={"paths": ["/x"]},
                               headers={"Origin": "https://evil.example"})
            form = client.post("/doc-hub/prime", content='{"paths": ["/x"]}',
                               headers={"Content-Type": "text/plain"})
            self.assertEqual((page.status_code, form.status_code), (403, 403))
            self.assertEqual(len(calls), 1)
            self.assertEqual(client.get("/doc-hub/status").json(), {"datasets": []})
        finally:
            doc_hub.prime = original


def _no_watch(original):
    async def watch(h, name):
        return None
    watch.original = original
    return watch


class GraphOverview(Base):
    def test_prepare_takes_the_overview_from_the_cache_and_never_calls_doc_hub(self):
        cwd = os.path.join(self.tmp.name, "proj")
        os.makedirs(cwd)
        with open(os.path.join(cwd, "main.py"), "w") as fh:
            fh.write("print(1)\n")
        st = doc_hub.state()
        st.datasets["bridge-code-proj-1"] = {
            "id": "d1", "kind": "code", "root": cwd, "generation": 2,
            "files": {"main.py": {"status": "completed"}},
            "overview": {"generation": 2, "text": "### Architecture\n- one script"}}

        def explode(*_a, **_k):
            raise AssertionError("prepare must not call Doc Hub")
        saved = (doc_hub.hub, doc_hub.ask)
        doc_hub.hub, doc_hub.ask = explode, explode
        saved_scratch = graph.scratch_root
        graph.scratch_root = lambda: os.path.join(self.tmp.name, "scratch")
        try:
            extra = graph.prepare(cwd, "do the task")
        finally:
            doc_hub.hub, doc_hub.ask = saved
            graph.scratch_root = saved_scratch
        self.assertEqual(extra.get("overview"), "### Architecture\n- one script")

    def test_no_overview_cached_means_no_field(self):
        self.assertEqual(doc_hub.cached_overview(self.tmp.name), "")

    def test_the_overview_is_computed_once_per_generation(self):
        st = doc_hub.state()
        st.datasets["n"] = {"id": "d1", "kind": "code", "root": "/r", "generation": 1,
                            "files": {"a": {"status": "completed"}}}
        asked = []

        async def fake_ask(ids, question, **kw):
            asked.append((ids, kw["priority"]))
            return "### Architecture\n- x"
        saved = doc_hub.ask
        doc_hub.ask = fake_ask
        doc_hub._client = object()
        try:
            run(doc_hub.refresh_overview("n"))
            run(doc_hub.refresh_overview("n"))
            st.datasets["n"]["generation"] = 2
            run(doc_hub.refresh_overview("n"))
        finally:
            doc_hub.ask = saved
        self.assertEqual(asked, [(["d1"], "background")] * 2)
        self.assertEqual(st.datasets["n"]["overview"]["generation"], 2)


class Off(Base):
    def test_everything_is_off_under_the_setting(self):
        settings.agentaus_doc_hub = False
        self.assertFalse(doc_hub.enabled())
        spawned = []
        original = doc_hub._spawn
        doc_hub._spawn = lambda coro, what: (spawned.append(what), coro.close())
        try:
            doc_hub.observe(None, Reports.body(self, Reports.NOTE), "s")
        finally:
            doc_hub._spawn = original
        self.assertEqual(spawned, [])
        self.assertIn("turned off", run(doc_hub.run_tool("q", "all", "/r")))
        st = doc_hub.state()
        st.datasets["n"] = {"id": "d1", "kind": "code", "root": self.tmp.name,
                            "overview": {"generation": 0, "text": "cached"}}
        self.assertEqual(doc_hub.cached_overview(self.tmp.name), "")
        body = {"messages": [{"role": "user", "content": graph.MARK}],
                "tools": [{"name": "Bash"}]}
        self.assertIs(doc_hub.offer_to_graph(body), body)
        main = {"tools": [{"name": "Agent"}], "system": "x"}
        self.assertNotIn("agentaus_doc_hub", augment.parallel_agents_guidance(main))
        settings.agentaus_doc_hub = True
        self.assertIn("agentaus_doc_hub", augment.parallel_agents_guidance(main))

    def test_not_armed_until_the_server_starts(self):
        doc_hub._armed = False
        self.assertFalse(doc_hub.enabled())


if __name__ == "__main__":
    unittest.main()
