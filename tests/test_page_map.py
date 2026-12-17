"""The chrome-cdp-dom skill's page_map.py: a compact map on stdout, the full page on disk.

An agent driving a page should see a numbered map of what it can click - each element with
a unique selector - not a raw HTML dump in its context. The full page goes to the Doc Hub
folder instead, with field values, script bodies and inline handlers removed.

The pure parts are tested directly. The live test starts its own headless Chrome on a free
port with a throwaway profile (never the user's Chrome or port 9222), maps a local page,
and is skipped when Chrome is not installed.
"""

from __future__ import annotations

import datetime
import importlib.util
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "agentaus_bridge", "skill_library", "chrome-cdp-dom", "scripts",
                      "page_map.py")
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

_spec = importlib.util.spec_from_file_location("page_map", SCRIPT)
page_map = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(page_map)

NOW = datetime.datetime(2026, 12, 17, 9, 30, 0, tzinfo=datetime.timezone.utc)


def element(label, candidates=(), path="div > button", tag="button", **extra):
    base = {"tag": tag, "type": "", "role": "", "label": label,
            "candidates": [list(c) for c in candidates], "path": path,
            "x": 10, "y": 20, "w": 30, "h": 40, "disabled": False, "checked": None,
            "in_view": True, "href": ""}
    base.update(extra)
    return base


def page(**extra):
    base = {"title": "Accounts", "url": "https://bank.example.com/accounts?x=1",
            "viewport": {"w": 1280, "h": 720, "scroll_x": 0, "scroll_y": 0},
            "headings": [{"level": 1, "text": "Your accounts"}],
            "elements": [element("Sign out", [("#signout", 1)])],
            "element_total": 1, "forms": [], "text_root": "main",
            "blocks": ["Everyday account balance shown below."],
            "html": "<html><body><p>hi</p></body></html>", "html_truncated": False,
            "stylesheets": [{"href": "", "text": "p { color: red; }"}],
            "stylesheets_skipped": ["https://cdn.example.net/x.css"]}
    base.update(extra)
    return base


class SelectorChoice(unittest.TestCase):
    def test_a_unique_id_wins(self):
        self.assertEqual(page_map.choose_selector(
            [["#go", 1], ['[data-testid="go"]', 1]], "div > button"), "#go")

    def test_a_duplicated_id_falls_through_to_the_next_unique_candidate(self):
        self.assertEqual(page_map.choose_selector(
            [["#go", 2], ['[data-testid="go"]', 1], ['button[name="go"]', 1]], "p"),
            '[data-testid="go"]')

    def test_preference_order_is_kept_after_the_id(self):
        self.assertEqual(page_map.choose_selector(
            [['button[name="go"]', 1], ['button[aria-label="Go"]', 1]], "p"),
            'button[name="go"]')
        self.assertEqual(page_map.choose_selector(
            [['button[name="go"]', 3], ['button[aria-label="Go"]', 1]], "p"),
            'button[aria-label="Go"]')

    def test_no_unique_candidate_means_the_nth_of_type_path(self):
        self.assertEqual(page_map.choose_selector(
            [['button[name="go"]', 4], ["#x", -1]], "form > button:nth-of-type(2)"),
            "form > button:nth-of-type(2)")
        self.assertEqual(page_map.choose_selector([], "main > a"), "main > a")


class TheMap(unittest.TestCase):
    def test_it_names_each_element_with_its_selector_and_rect(self):
        out = page_map.render_map(page())
        self.assertIn("# Page map: Accounts", out)
        self.assertIn("URL: https://bank.example.com/accounts?x=1", out)
        self.assertIn('1. button "Sign out" `#signout` @10,20 30x40', out)
        self.assertIn("- h1 Your accounts", out)
        self.assertIn("Everyday account balance", out)

    def test_flags_and_long_labels(self):
        out = page_map.render_map(page(elements=[
            element("x" * 200, [("#a", 1)], disabled=True),
            element("Remember", [("#r", 1)], tag="input", type="checkbox", checked=True,
                    in_view=False)]))
        line = next(l for l in out.splitlines() if l.startswith("1. "))
        self.assertIn("disabled", line)
        self.assertLess(len(line), 140)  # the label is clipped to 60 characters
        self.assertIn('2. input[checkbox] "Remember" `#r` @10,20 30x40 checked off-screen', out)

    def test_a_big_page_stays_under_the_cap_and_says_what_was_left_out(self):
        elements = [element(f"Row {i} action button", [(f"#row-{i}", 1)]) for i in range(600)]
        blocks = [f"Paragraph {i} " + "words " * 40 for i in range(300)]
        headings = [{"level": 2, "text": f"Section {i}"} for i in range(80)]
        forms = [{"candidates": [[f"#f{i}", 1]], "path": "form", "method": "POST",
                  "action": "/x", "fields": [{"tag": "input", "type": "text",
                                              "name": f"n{j}", "label": f"Field {j}"}
                                             for j in range(10)]} for i in range(20)]
        out = page_map.render_map(page(elements=elements, element_total=600, blocks=blocks,
                                       headings=headings, forms=forms))
        self.assertLessEqual(len(out), page_map.MAP_CAP)
        self.assertIn("## Elements (600 visible)", out)
        self.assertIn("1. button \"Row 0 action button\" `#row-0`", out)
        self.assertRegex(out, r"- \.\.\. \d+ more elements: narrow with --find")
        self.assertIn("## Text (main)", out)
        self.assertIn("## Forms", out)
        # Elements get the largest share of the map.
        numbered = [l for l in out.splitlines() if l[:1].isdigit() and "Row" in l]
        self.assertGreater(len(numbered), 15)

    def test_forms_show_names_types_and_labels_but_hide_hidden_fields(self):
        form = {"candidates": [["#login", 1]], "path": "form", "method": "POST",
                "action": "/session", "fields": [
                    {"tag": "input", "type": "email", "name": "email", "label": "Email"},
                    {"tag": "input", "type": "hidden", "name": "csrf", "label": "csrf"}]}
        out = page_map.render_map(page(forms=[form]))
        self.assertIn('1. `#login` POST /session: email [email] "Email"', out)
        self.assertNotIn("csrf", out)


class Find(unittest.TestCase):
    def setUp(self):
        self.page = page(
            elements=[element("Sign out", [("#signout", 1)]),
                      element("Transfer money", [("#transfer", 1)]),
                      element("Help", [], path="nav > a:nth-of-type(3)", tag="a",
                              href="/support/transfer-limits")],
            element_total=3,
            blocks=["Your daily TRANSFER limit is $5,000.", "Nothing relevant here."])

    def test_only_matches_are_shown_with_their_original_numbers(self):
        out = page_map.render_map(self.page, find="transfer")
        self.assertIn("# Matches for \"transfer\" on: Accounts", out)
        self.assertIn('2. button "Transfer money" `#transfer`', out)
        self.assertIn('3. a "Help" `nav > a:nth-of-type(3)`', out)  # matched on its href
        self.assertNotIn("Sign out", out)
        self.assertIn("Your daily TRANSFER limit", out)
        self.assertNotIn("Nothing relevant", out)
        self.assertIn("## Elements (2 of 3 match)", out)

    def test_a_long_block_is_clipped_around_the_match(self):
        long = "filler " * 100 + "the needle is here " + "filler " * 100
        out = page_map.render_map(page(blocks=[long]), find="NEEDLE")
        line = next(l for l in out.splitlines() if "needle" in l)
        self.assertLess(len(line), 200)

    def test_no_match_says_so(self):
        out = page_map.render_map(self.page, find="zzz-not-there")
        self.assertIn("Nothing on this page matches", out)


class Sanitising(unittest.TestCase):
    RAW = ('<!DOCTYPE html><html><head><script>var token = "SCRIPT-SECRET";</script>'
           '<script src="/app.js"></script></head><body onload="boot()">'
           '<input name="user" value="VALUE-SECRET">'
           '<input type="password" name="pw" value="PW-SECRET">'
           '<input type="hidden" name="csrf" value="HIDDEN-SECRET"/>'
           '<input type="checkbox" name="c" checked>'
           '<textarea name="t">TEXTAREA-SECRET <b>bold</b></textarea>'
           '<select name="s"><option value="a" selected>A</option></select>'
           '<input type="submit" value="Send">'
           '<a href="javascript:steal()" onclick="x()">link &amp; more</a>'
           '<p title="a &quot;q&quot;">Fish &amp; chips &#169;</p></body></html>')

    def test_values_scripts_and_handlers_are_removed(self):
        out = page_map.sanitise_html(self.RAW)
        for secret in ("SCRIPT-SECRET", "VALUE-SECRET", "PW-SECRET", "HIDDEN-SECRET",
                       "TEXTAREA-SECRET", "bold", "onload", "onclick", "steal", "checked",
                       "selected"):
            self.assertNotIn(secret, out)

    def test_the_rest_of_the_page_survives(self):
        out = page_map.sanitise_html(self.RAW)
        self.assertIn("<!DOCTYPE html>", out)
        self.assertIn('<script src="/app.js"></script>', out)
        self.assertIn('<input name="user">', out)
        self.assertIn('<textarea name="t"></textarea>', out)
        self.assertIn('<input type="submit" value="Send">', out)  # a caption, not a value
        self.assertIn('<option value="a">A</option>', out)
        self.assertIn("Fish &amp; chips &#169;", out)
        self.assertIn('title="a &quot;q&quot;"', out)


class TheSavedPage(unittest.TestCase):
    def test_path_document_and_fences(self):
        tricky = page(html="<html><body><pre>```code```</pre>"
                           "<input value='SECRET-1'></body></html>")
        path = page_map.page_path(tricky, "/hub", NOW)
        self.assertEqual(path, "/hub/pages/bank.example.com/20261217T093000Z-accounts.md")
        doc = page_map.page_document(tricky, NOW)
        self.assertIn("- URL: https://bank.example.com/accounts?x=1", doc)
        self.assertIn("- Captured: 2026-12-17T09:30:00Z", doc)
        self.assertIn('1. button "Sign out" `#signout`', doc)
        self.assertIn("````html\n", doc)  # longer than the backticks inside
        self.assertIn("```css\n", doc)
        self.assertIn("p { color: red; }", doc)
        self.assertIn("https://cdn.example.net/x.css", doc)
        self.assertNotIn("SECRET-1", doc)
        self.assertLess(doc.index("## Elements"), doc.index("## HTML"))
        self.assertLess(doc.index("## HTML"), doc.index("## Stylesheets"))

    def test_file_urls_and_odd_titles(self):
        path = page_map.page_path(page(url="file:///tmp/x.html", title="  !!  "), "/hub", NOW)
        self.assertEqual(path, "/hub/pages/local-file/20261217T093000Z-tmp-x-html.md")

    def test_save_writes_a_private_file_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as hub:
            first = page_map.save_page(page(), hub, NOW)
            second = page_map.save_page(page(), hub, NOW)
            self.assertNotEqual(first, second)
            self.assertTrue(os.path.isfile(first) and os.path.isfile(second))
            self.assertEqual(os.stat(first).st_mode & 0o777, 0o600)

    def test_the_doc_hub_dir_can_be_moved(self):
        saved = os.environ.get("AGENTAUS_DOC_HUB_DIR")
        try:
            os.environ["AGENTAUS_DOC_HUB_DIR"] = "/somewhere/else"
            self.assertEqual(page_map.doc_hub_dir(), "/somewhere/else")
            del os.environ["AGENTAUS_DOC_HUB_DIR"]
            self.assertEqual(page_map.doc_hub_dir(),
                             os.path.expanduser("~/.agentaus-bridge/doc-hub"))
        finally:
            if saved is None:
                os.environ.pop("AGENTAUS_DOC_HUB_DIR", None)
            else:
                os.environ["AGENTAUS_DOC_HUB_DIR"] = saved


class Tabs(unittest.TestCase):
    TABS = [{"id": "A", "url": "chrome://newtab/", "title": "New Tab"},
            {"id": "B", "url": "https://bank.example.com/home", "title": "Bank"},
            {"id": "C", "url": "https://mail.example.com/", "title": "Inbox"}]

    def test_by_id_url_or_title_and_a_sensible_default(self):
        self.assertEqual(page_map.choose_tab(self.TABS, "C")["id"], "C")
        self.assertEqual(page_map.choose_tab(self.TABS, "bank.example")["id"], "B")
        self.assertEqual(page_map.choose_tab(self.TABS, "inbox")["id"], "C")
        self.assertEqual(page_map.choose_tab(self.TABS, None)["id"], "B")

    def test_no_match_is_an_error_with_its_own_status(self):
        with self.assertRaises(page_map.PageMapError) as caught:
            page_map.choose_tab(self.TABS, "nowhere")
        self.assertEqual(caught.exception.status, 3)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _run(*args, env=None):
    return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True,
                          timeout=120, env=env)


class Errors(unittest.TestCase):
    def test_a_closed_port_is_one_line_and_a_non_zero_exit(self):
        result = _run("--port", str(_free_port()), "--no-save")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertEqual(len(result.stderr.strip().splitlines()), 1)
        self.assertIn("nothing is answering", result.stderr)


TEST_PAGE = """<!DOCTYPE html>
<html><head><title>Live Map Test</title>
<style>#signin { background: rgb(0, 0, 255); }</style>
<script>window.TOKEN = "script-secret-77";</script></head>
<body><main>
<h1>Sign in to the test bank</h1>
<p>Balances appear after you sign in.</p>
<form id="login" method="post" action="/session">
  <label for="email">Email</label> <input id="email" name="email" type="email" value="attr-secret@example.com">
  <label for="pw">Password</label> <input id="pw" name="password" type="password" value="pw-secret-123">
  <input type="hidden" name="csrf" value="csrf-secret-456">
  <textarea name="note">textarea-secret-789</textarea>
  <button id="signin" type="submit" onclick="return false">Sign in</button>
</form>
<button data-testid="forgot">Forgot password</button>
<button style="display:none">Invisible</button>
</main>
<script>document.getElementById('email').value = 'typed-secret-000';</script>
</body></html>
"""


@unittest.skipUnless(os.path.exists(CHROME), "Google Chrome is not installed")
class LiveChrome(unittest.TestCase):
    """A separate headless Chrome on a free port with a throwaway profile."""

    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.mkdtemp(prefix="page-map-test-")
        cls.profile = os.path.join(cls.work, "profile")
        cls.hub = os.path.join(cls.work, "hub")
        page_file = os.path.join(cls.work, "page.html")
        with open(page_file, "w") as handle:
            handle.write(TEST_PAGE)
        cls.port = _free_port()
        cls.chrome = subprocess.Popen(
            [CHROME, "--headless=new", f"--remote-debugging-port={cls.port}",
             f"--user-data-dir={cls.profile}", "--no-first-run", "--no-default-browser-check",
             "file://" + page_file],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{cls.port}/json/list",
                                            timeout=2) as response:
                    tabs = json.loads(response.read().decode())
                if any(t.get("type") == "page" and t.get("title") == "Live Map Test"
                       for t in tabs):
                    return
            except OSError:
                pass
            time.sleep(0.3)
        cls.tearDownClass()
        raise unittest.SkipTest("headless Chrome did not open the test page in 30s")

    @classmethod
    def tearDownClass(cls):
        if cls.chrome.poll() is None:
            try:
                os.killpg(cls.chrome.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                cls.chrome.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(cls.chrome.pid, signal.SIGKILL)
                cls.chrome.wait(timeout=10)
        shutil.rmtree(cls.work, ignore_errors=True)

    def env(self):
        env = dict(os.environ)
        env["AGENTAUS_DOC_HUB_DIR"] = self.hub
        return env

    def saved_files(self):
        return {os.path.join(d, f) for d, _, files in os.walk(self.hub) for f in files}

    def test_map_and_saved_page(self):
        result = _run("--port", str(self.port), "--tab", "Live Map Test", env=self.env())
        self.assertEqual(result.returncode, 0, result.stderr)
        out = result.stdout
        self.assertIn("# Page map: Live Map Test", out)
        self.assertIn('button "Sign in" `#signin`', out)
        self.assertIn('button "Forgot password" `[data-testid="forgot"]`', out)
        self.assertIn('input[password] "Password" `#pw`', out)
        self.assertNotIn("Invisible", out)
        self.assertNotIn("secret", out)
        self.assertLessEqual(len(out), page_map.MAP_CAP + 300)

        last = out.strip().splitlines()[-1]
        saved = last.rsplit(": ", 1)[1]
        self.assertTrue(saved.startswith(os.path.join(self.hub, "pages", "local-file")), last)
        self.assertTrue(os.path.isfile(saved))
        with open(saved) as handle:
            doc = handle.read()
        self.assertNotIn("secret", doc)
        self.assertIn("`#signin`", doc)
        self.assertIn('<input id="pw" name="password" type="password">', doc)
        self.assertIn("rgb(0, 0, 255)", doc)

    def test_find_and_no_save(self):
        before = self.saved_files()
        result = _run("--port", str(self.port), "--find", "FORGOT", "--no-save", env=self.env())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('`[data-testid="forgot"]`', result.stdout)
        self.assertNotIn("#signin", result.stdout)
        self.assertNotIn("saved", result.stdout)
        self.assertEqual(before, self.saved_files())

    def test_no_matching_tab(self):
        result = _run("--port", str(self.port), "--tab", "no-such-tab-anywhere", env=self.env())
        self.assertEqual(result.returncode, 3)
        self.assertEqual(len(result.stderr.strip().splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
