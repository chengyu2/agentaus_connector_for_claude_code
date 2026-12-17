"""Offline tests for the web skills' helper scripts.

- safari-web-app-automation: `sjs.sh` (run through a fake `osascript`, never the user's
  Safari), `make_upload_js.py`, `capture_file_input.js`, `sheet_paste.js`, `save_to_doc_hub.py`.
- expense-receipt-filing: `mail_index_query.py` against a small synthetic SQLite in WAL mode.

The DOM tests run the page scripts in a separate headless Chrome with a throwaway profile on
a free port, against a local HTML file (the fake osascript forwards `do JavaScript` to it
over CDP). They are skipped when Chrome or node is not installed.
"""

from __future__ import annotations

import base64
import contextlib
import datetime
import importlib.util
import io
import json
import os
import shutil
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(ROOT, "agentaus_bridge", "skill_library")
SAFARI = os.path.join(LIB, "safari-web-app-automation", "scripts")
SJS = os.path.join(SAFARI, "sjs.sh")
PAGE_MAP_DIR = os.path.join(LIB, "chrome-cdp-dom", "scripts")
MAIL_QUERY = os.path.join(LIB, "expense-receipt-filing", "scripts", "mail_index_query.py")
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
NODE = shutil.which("node")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


make_upload_js = _load("make_upload_js", os.path.join(SAFARI, "make_upload_js.py"))
save_to_doc_hub = _load("save_to_doc_hub", os.path.join(SAFARI, "save_to_doc_hub.py"))
mail_index_query = _load("mail_index_query", MAIL_QUERY)

FAKE_OSASCRIPT = r'''#!%(python)s
"""Stands in for osascript: runs the JS file sjs.sh hands over, in node or headless Chrome."""
import os, subprocess, sys
args = sys.argv[1:]
sys.stdin.read()
if len(args) < 3:
    print("")
    sys.exit(0)
needle, js_file = args[1], args[2]
if needle == "hang":
    sys.stderr.write("execution error: Safari got an error: AppleEvent timed out. (-1712)\n")
    sys.exit(1)
if needle == "nothing":
    print("__SJS_NO_TAB__")
    sys.exit(0)
port = os.environ.get("FAKE_CDP_PORT")
if port:
    sys.path.insert(0, %(page_map_dir)r)
    import page_map
    tab = page_map.choose_tab(page_map.list_tabs("127.0.0.1", int(port)), needle)
    try:
        value = page_map.evaluate("127.0.0.1", int(port), tab, open(js_file).read())
    except page_map.PageMapError:
        value = None
    print("__SJS_MISSING_VALUE__" if value is None else value)
else:
    code = ("globalThis.window = globalThis; let r; "
            "try { r = (0, eval)(require('fs').readFileSync(process.argv[1], 'utf8')); } "
            "catch (e) { r = '__SJS_MISSING_VALUE__'; } console.log(r);")
    proc = subprocess.run([%(node)r, "-e", code, js_file], capture_output=True, text=True)
    sys.stdout.write(proc.stdout)
'''


class _Fake:
    """A fake osascript in a temp dir, and an env that points sjs.sh at it."""

    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="sjs-fake-")
        self.path = os.path.join(self.dir, "osascript")
        with open(self.path, "w") as handle:
            handle.write(FAKE_OSASCRIPT % {"python": sys.executable, "node": NODE or "node",
                                           "page_map_dir": PAGE_MAP_DIR})
        os.chmod(self.path, 0o755)

    def env(self, **extra):
        env = dict(os.environ, SJS_OSASCRIPT=self.path, SJS_TIMEOUT="20")
        env.update(extra)
        return env

    def cleanup(self):
        shutil.rmtree(self.dir, ignore_errors=True)


def _sjs(*args, env=None, timeout=90):
    return subprocess.run(["bash", SJS, *args], capture_output=True, text=True, env=env,
                          timeout=timeout)


def _write(directory, name, text):
    path = os.path.join(directory, name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


# --------------------------------------------------------------------------------------
# sjs.sh
# --------------------------------------------------------------------------------------

class SjsUsage(unittest.TestCase):
    def test_no_arguments_prints_usage_and_exits_2(self):
        result = _sjs()
        self.assertEqual(result.returncode, 2)
        self.assertIn("Usage:", result.stdout)

    def test_bad_args_json_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            js = _write(tmp, "a.js", "return 1;")
            result = _sjs("--wrap", js, "{not json")
        self.assertEqual(result.returncode, 2)

    def test_scripts_are_executable(self):
        self.assertTrue(os.stat(SJS).st_mode & stat.S_IXUSR)


@unittest.skipUnless(NODE, "node is not installed")
class SjsWrapIsValidJavaScript(unittest.TestCase):
    """Every page script, once wrapped by sjs.sh, parses (node --check)."""

    def check(self, js_file, args=None):
        extra = [json.dumps(args)] if args is not None else []
        wrapped = _sjs("--wrap", js_file, *extra)
        self.assertEqual(wrapped.returncode, 0, wrapped.stderr)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as handle:
            handle.write(wrapped.stdout)
        try:
            checked = subprocess.run([NODE, "--check", handle.name], capture_output=True, text=True)
            self.assertEqual(checked.returncode, 0, checked.stderr)
        finally:
            os.unlink(handle.name)

    def test_bundled_scripts(self):
        self.check(os.path.join(SAFARI, "capture_file_input.js"))
        self.check(os.path.join(SAFARI, "sheet_paste.js"), {"cell": "A1", "rows": [["x"]]})
        for name in ("map_controls.js", "set_value.js", "click.js", "editor_insert.js"):
            self.check(os.path.join(SAFARI, name), {"selector": "#x", "text": "y"})

    def test_generated_upload_scripts(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = _write(tmp, "r.pdf", "%PDF-1.4 fake")
            for target in ("input", "captured", "drop"):
                paths = make_upload_js.write(
                    make_upload_js.build(data, "#f", target=target), os.path.join(tmp, target))
                for path in paths:
                    self.check(path)


@unittest.skipUnless(NODE, "node is not installed")
class SjsThroughFakeOsascript(unittest.TestCase):
    """sjs.sh end to end, with node standing in for Safari's JavaScript."""

    @classmethod
    def setUpClass(cls):
        cls.fake = _Fake()
        cls.tmp = tempfile.mkdtemp(prefix="sjs-js-")

    @classmethod
    def tearDownClass(cls):
        cls.fake.cleanup()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_value_and_args_come_back_as_json(self):
        js = _write(self.tmp, "v.js", "return {sum: ARGS.a + ARGS.b, word: 'café'};")
        result = _sjs("page", js, '{"a": 2, "b": 3}', env=self.fake.env())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), '{"sum": 5, "word": "café"}')

    def test_args_from_file(self):
        js = _write(self.tmp, "f.js", "return ARGS.cell;")
        args = _write(self.tmp, "args.json", '{"cell": "B2"}')
        result = _sjs("page", js, "@" + args, env=self.fake.env())
        self.assertEqual(result.stdout.strip(), '"B2"')

    def test_raw_prints_plain_text(self):
        js = _write(self.tmp, "t.js", "return 'line one\\nline two';")
        result = _sjs("--raw", "page", js, env=self.fake.env())
        self.assertEqual(result.stdout, "line one\nline two\n")

    def test_page_exception_exits_1_with_message(self):
        js = _write(self.tmp, "e.js", "throw new Error('no such field');")
        result = _sjs("page", js, env=self.fake.env())
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout), {"error": "no such field"})

    def test_syntax_error_is_reported(self):
        js = _write(self.tmp, "s.js", "return {;")
        result = _sjs("page", js, env=self.fake.env())
        self.assertEqual(result.returncode, 1)
        self.assertIn("syntax error", result.stderr)

    def test_no_matching_tab_exits_3(self):
        js = _write(self.tmp, "n.js", "return 1;")
        result = _sjs("nothing", js, env=self.fake.env())
        self.assertEqual(result.returncode, 3)
        self.assertIn("--list", result.stderr)

    def test_timeout_1712_explains_leave_page_dialog(self):
        js = _write(self.tmp, "h.js", "return 1;")
        result = _sjs("hang", js, env=self.fake.env())
        self.assertEqual(result.returncode, 4)
        self.assertIn("Leave Page", result.stderr)


# --------------------------------------------------------------------------------------
# Code blocks inside the SKILL.md files
# --------------------------------------------------------------------------------------

def _blocks(skill, lang):
    import re
    with open(os.path.join(LIB, skill, "SKILL.md"), encoding="utf-8") as handle:
        text = handle.read()
    return re.findall(r"```" + lang + r"\n(.*?)\n```", text, re.S)


class SkillDocCode(unittest.TestCase):
    @unittest.skipUnless(NODE, "node is not installed")
    def test_audit_page_scripts_parse(self):
        blocks = _blocks("website-copy-audit", "javascript")
        self.assertEqual(len(blocks), 2)
        with tempfile.TemporaryDirectory() as tmp:
            for i, body in enumerate(blocks):
                wrapped = _sjs("--wrap", _write(tmp, f"b{i}.js", body))
                path = _write(tmp, f"w{i}.js", wrapped.stdout)
                checked = subprocess.run([NODE, "--check", path], capture_output=True, text=True)
                self.assertEqual(checked.returncode, 0, checked.stderr)

    @unittest.skipUnless(NODE, "node is not installed")
    def test_expense_page_scripts_parse(self):
        blocks = _blocks("expense-receipt-filing", "javascript")
        self.assertEqual(len(blocks), 2)
        with tempfile.TemporaryDirectory() as tmp:
            for i, body in enumerate(blocks):
                wrapped = _sjs("--wrap", _write(tmp, f"b{i}.js", body))
                path = _write(tmp, f"w{i}.js", wrapped.stdout)
                checked = subprocess.run([NODE, "--check", path], capture_output=True, text=True)
                self.assertEqual(checked.returncode, 0, checked.stderr)

    def test_audit_quote_check(self):
        import re
        with open(os.path.join(LIB, "website-copy-audit", "SKILL.md"), encoding="utf-8") as handle:
            code = re.search(r"<<'PY'\n(.*?)\nPY\n", handle.read(), re.S).group(1)
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "pages"))
            _write(tmp, "pages/1.txt", "About us\nWe guarantee   the best\nreturns. Call us.")
            _write(tmp, "captured.tsv", "1\thttps://s.example/about\thttps://s.example/about/\t50\n")
            rows = [{"url": "https://s.example/about", "advice": "A1",
                     "old": "We guarantee the best returns.", "new": "x"},
                    {"url": "https://s.example/about/", "advice": "A2", "old": "Invented line.", "new": "y"},
                    {"advice": "A3", "none": True}]
            _write(tmp, "rows.jsonl", "\n".join(json.dumps(r) for r in rows) + "\n")
            out = subprocess.run([sys.executable, "-", "rows.jsonl", "captured.tsv"], input=code,
                                 capture_output=True, text=True, cwd=tmp)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip().splitlines(),
                         ["row 2: not found verbatim on https://s.example/about/: Invented line."])

    def test_social_mechanical_check(self):
        import re
        with open(os.path.join(LIB, "social-post-and-engage", "SKILL.md"), encoding="utf-8") as handle:
            code = re.search(r"<<'PY'\n(.*?)\nPY\n", handle.read(), re.S).group(1)
        with tempfile.TemporaryDirectory() as tmp:
            bad = _write(tmp, "bad.txt", "A game-changer \u2014 truly \U0001F680")
            good = _write(tmp, "good.txt", "Plain words, a comma, a full stop.")
            run = lambda f: subprocess.run([sys.executable, "-", f], input=code,
                                           capture_output=True, text=True).stdout
            self.assertEqual(run(bad).splitlines(),
                             ["em dash found", "emoji found", "stock phrase: game-changer"])
            self.assertEqual(run(good), "")


# --------------------------------------------------------------------------------------
# make_upload_js.py
# --------------------------------------------------------------------------------------

class MakeUploadJs(unittest.TestCase):
    def test_chunks_are_independently_decodable_and_rejoin(self):
        data = os.urandom(10_001)
        parts = make_upload_js.chunk_strings(data, chunk_mb=0.001)
        self.assertGreater(len(parts), 5)
        for part in parts:
            self.assertEqual(len(part) % 4, 0)
        self.assertEqual(b"".join(base64.b64decode(p) for p in parts), data)

    def test_cli_prints_chunk_files_then_attach(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = os.path.join(tmp, "receipt.pdf")
            with open(data, "wb") as handle:
                handle.write(os.urandom(5000))
            out = subprocess.run(
                [sys.executable, os.path.join(SAFARI, "make_upload_js.py"), data, "input[type=file]",
                 "--chunk-mb", "0.002", "--out-dir", os.path.join(tmp, "js")],
                capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            paths = out.stdout.split()
            self.assertGreater(len(paths), 2)
            self.assertTrue(all(p.endswith("-chunk.js") for p in paths[:-1]))
            self.assertTrue(paths[-1].endswith("-attach.js"))
            with open(paths[-1]) as handle:
                attach = handle.read()
            self.assertIn('"application/pdf"', attach)
            self.assertIn('"receipt.pdf"', attach)

    def test_selector_required_unless_captured(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = _write(tmp, "a.txt", "x")
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = make_upload_js.main([data, "-", "--out-dir", tmp])
                captured = make_upload_js.main([data, "-", "--target", "captured", "--out-dir", tmp])
            self.assertEqual(code, 2)
            self.assertEqual(captured, 0)


# --------------------------------------------------------------------------------------
# save_to_doc_hub.py
# --------------------------------------------------------------------------------------

class SaveToDocHub(unittest.TestCase):
    def test_saves_markdown_with_private_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = datetime.datetime(2026, 12, 17, 1, 2, 3, tzinfo=datetime.timezone.utc)
            path = save_to_doc_hub.save("Body text.", "Site Audit: example.com", "About Us",
                                        url="https://example.com/about", source="Safari tab",
                                        directory=tmp, now=now)
            self.assertEqual(path, os.path.join(tmp, "pages", "site-audit-example-com",
                                                "20261217T010203Z-about-us.md"))
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            with open(path) as handle:
                text = handle.read()
            self.assertTrue(text.startswith("# About Us\n"))
            self.assertIn("- URL: https://example.com/about", text)
            self.assertIn("Body text.", text)
            again = save_to_doc_hub.save("x", "t", "About Us", directory=tmp, now=now)
            self.assertNotEqual(again, save_to_doc_hub.save("x", "t", "About Us", directory=tmp, now=now))

    def test_refuses_secrets(self):
        self.assertEqual(save_to_doc_hub.secret_reason("key sk-proj-" + "a" * 40), "an API key")
        self.assertEqual(save_to_doc_hub.secret_reason("card 4111 1111 1111 1111 ok"), "a card number")
        self.assertIsNone(save_to_doc_hub.secret_reason("order 1234 5678 9012 3456 not luhn"))
        self.assertIsNone(save_to_doc_hub.secret_reason("Phone 0412 345 678, invoice INV-20261217"))

    def test_cli_reads_stdin_and_refuses_with_6(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = os.path.join(SAFARI, "save_to_doc_hub.py")
            env = dict(os.environ, AGENTAUS_DOC_HUB_DIR=tmp)
            ok = subprocess.run([sys.executable, script, "--topic", "t", "--title", "Page"],
                                input="hello", capture_output=True, text=True, env=env)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertTrue(ok.stdout.strip().startswith(os.path.join(tmp, "pages", "t")))
            bad = subprocess.run([sys.executable, script, "--topic", "t", "--title", "Keys"],
                                 input="-----BEGIN RSA PRIVATE KEY-----", capture_output=True,
                                 text=True, env=env)
            self.assertEqual(bad.returncode, 6)


# --------------------------------------------------------------------------------------
# mail_index_query.py
# --------------------------------------------------------------------------------------

def _ts(text):
    return time.mktime(datetime.datetime.strptime(text, "%Y-%m-%d %H:%M").timetuple())


class MailIndexQuery(unittest.TestCase):
    """A tiny Envelope Index in WAL mode, with the newest message only in the -wal file."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mail-test-")
        self.mail = os.path.join(self.tmp, "Mail")
        data = os.path.join(self.mail, "V10", "MailData")
        os.makedirs(data)
        self.index = os.path.join(data, "Envelope Index")
        self.db = sqlite3.connect(self.index)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA wal_autocheckpoint=0")
        self.db.executescript("""
            CREATE TABLE addresses (ROWID INTEGER PRIMARY KEY, address TEXT, comment TEXT);
            CREATE TABLE subjects (ROWID INTEGER PRIMARY KEY, subject TEXT);
            CREATE TABLE mailboxes (ROWID INTEGER PRIMARY KEY, url TEXT);
            CREATE TABLE messages (ROWID INTEGER PRIMARY KEY, sender INTEGER, subject INTEGER,
                                   date_received INTEGER, mailbox INTEGER, deleted INTEGER);
            CREATE TABLE attachments (ROWID INTEGER PRIMARY KEY, message INTEGER,
                                      attachment_id TEXT, name TEXT);
            INSERT INTO addresses VALUES (1, 'billing@vendor.example', 'Vendor Billing'),
                                         (2, 'friend@mail.example', 'A Friend');
            INSERT INTO subjects VALUES (1, 'Your receipt'), (2, 'Lunch?'), (3, 'Invoice 42');
            INSERT INTO mailboxes VALUES (1, 'imap://account/INBOX');
        """)
        rows = [(101, 1, 1, _ts("2026-11-03 09:00"), 1, 0),
                (102, 2, 2, _ts("2026-11-04 12:00"), 1, 0),
                (103, 1, 3, _ts("2026-11-30 23:30"), 1, 1)]
        self.db.executemany("INSERT INTO messages VALUES (?,?,?,?,?,?)", rows)
        self.db.execute("INSERT INTO attachments VALUES (1, 101, '2', 'receipt-0001.pdf')")
        self.db.commit()
        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        # Only in the WAL from here on: the connection stays open, so nothing is checkpointed.
        self.db.execute("INSERT INTO messages VALUES (104, 1, 3, ?, 1, 0)", (_ts("2026-12-01 08:15"),))
        self.db.execute("INSERT INTO attachments VALUES (2, 104, '2', 'invoice-42.pdf')")
        self.db.commit()
        attach = os.path.join(self.mail, "V10", "ACCOUNT", "INBOX.mbox", "UUID", "Data",
                              "1", "Attachments", "104", "2")
        os.makedirs(attach)
        _write(attach, "invoice-42.pdf", "%PDF")
        self.before = {p: os.stat(p).st_mtime_ns for p in self._index_files()}

    def tearDown(self):
        self.db.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _index_files(self):
        return [p for p in (self.index, self.index + "-wal", self.index + "-shm") if os.path.exists(p)]

    def run_cli(self, *args, env=None):
        result = subprocess.run([sys.executable, MAIL_QUERY, "--mail-root", self.mail, *args],
                                capture_output=True, text=True, env=env)
        return result

    def test_finds_wal_only_message_with_attachment_folder(self):
        result = self.run_cli("--sender", "VENDOR", "--attachment", ".pdf", "--find-files")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = json.loads(result.stdout)
        self.assertEqual([r["rowid"] for r in rows], [104, 101])
        self.assertEqual(rows[0]["subject"], "Invoice 42")
        self.assertEqual(rows[0]["attachments"], ["invoice-42.pdf"])
        self.assertEqual(rows[0]["sender_name"], "Vendor Billing")
        self.assertTrue(rows[0]["attachment_dirs"][0].endswith(os.path.join("Attachments", "104")))
        self.assertEqual(rows[1]["attachment_dirs"], [])

    def test_date_range_is_inclusive_and_deleted_is_skipped(self):
        rows = json.loads(self.run_cli("--since", "2026-11-01", "--until", "2026-11-30").stdout)
        self.assertEqual([r["rowid"] for r in rows], [102, 101])

    def test_wal_is_needed(self):
        """Copying the main file alone loses the newest message: the reason for -wal/-shm."""
        lone = os.path.join(self.tmp, "lone")
        os.makedirs(lone)
        shutil.copy2(self.index, os.path.join(lone, "Envelope Index"))
        db = sqlite3.connect(os.path.join(lone, "Envelope Index"))
        ids = [r[0] for r in db.execute("SELECT ROWID FROM messages")]
        db.close()
        self.assertNotIn(104, ids)

    def test_originals_untouched_and_no_temp_left(self):
        tmpdir = tempfile.mkdtemp(prefix="mail-tmpdir-")
        try:
            env = dict(os.environ, TMPDIR=tmpdir)
            self.assertEqual(self.run_cli("--subject", "invoice", env=env).returncode, 0)
            self.assertEqual(os.listdir(tmpdir), [])
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
        self.assertEqual(self.before, {p: os.stat(p).st_mtime_ns for p in self._index_files()})

    def test_save_writes_markdown_table(self):
        hub = os.path.join(self.tmp, "hub")
        env = dict(os.environ, AGENTAUS_DOC_HUB_DIR=hub)
        result = self.run_cli("--sender", "vendor", "--save", "Expenses Dec", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        saved = result.stderr.strip().split("saved: ", 1)[1]
        self.assertTrue(saved.startswith(os.path.join(hub, "pages", "expenses-dec")))
        with open(saved) as handle:
            text = handle.read()
        self.assertIn("| 104 |", text)
        self.assertIn("invoice-42.pdf", text)

    def test_missing_index_exits_3(self):
        result = subprocess.run([sys.executable, MAIL_QUERY, "--mail-root",
                                 os.path.join(self.tmp, "nowhere")], capture_output=True, text=True)
        self.assertEqual(result.returncode, 3)


# --------------------------------------------------------------------------------------
# The page scripts in a real (headless, throwaway) browser
# --------------------------------------------------------------------------------------

TEST_PAGE = """<!doctype html>
<html><head><title>Web Skills Test</title></head><body>
<input type="file" id="f" multiple>
<div id="zone" style="width:100px;height:50px">drop here</div>
<button id="make">Upload</button>
<input id="t-name-box" value="A1">
<form id="exp"><label for="amt">Amount</label><input id="amt" name="amount">
<select id="cat" name="category"><option value="t">Travel</option><option value="m">Meals</option></select>
<button type="button" data-testid="save-btn">Save</button></form>
<div role="listbox"><div role="option">Travel</div><div role="option">Travel abroad</div></div>
<div role="menu"><div role="menuitem" id="mi">Archive</div></div>
<div id="ed" contenteditable="true"></div>
<div id="plain" contenteditable="true"></div>
<script>
window.events = [];
for (const id of ['amt', 'cat']) for (const type of ['input', 'change'])
  document.getElementById(id).addEventListener(type, e => window.events.push(id + ':' + type));
for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'])
  document.getElementById('mi').addEventListener(type, () => window.events.push('mi:' + type));
document.querySelectorAll('[role=option]').forEach(o =>
  o.addEventListener('click', () => window.events.push('option:' + o.textContent)));
document.getElementById('ed').addEventListener('paste', e => {
  e.preventDefault();
  const lines = e.clipboardData.getData('text/plain').split(String.fromCharCode(10));
  e.currentTarget.innerHTML += lines.map(l => '<p>' + l + '</p>').join('');
});
window.got = [];
function record(where, files) {
  for (const file of files) {
    const reader = new FileReader();
    reader.onload = () => window.got.push({where, name: file.name, type: file.type,
                                           size: file.size, text: reader.result});
    reader.readAsText(file);
  }
}
document.getElementById('f').addEventListener('change', e => record('input', e.target.files));
const zone = document.getElementById('zone');
zone.addEventListener('dragover', e => e.preventDefault());
zone.addEventListener('drop', e => { e.preventDefault(); record('drop', e.dataTransfer.files); });
document.getElementById('make').addEventListener('click', () => {
  const input = document.createElement('input');
  input.type = 'file';
  input.addEventListener('change', () => record('created', input.files));
  input.click();
});
window.keys = [];
document.getElementById('t-name-box').addEventListener('keydown',
  e => window.keys.push({key: e.key, keyCode: e.keyCode, value: e.target.value}));
const frame = document.createElement('iframe');
frame.className = 'docs-texteventtarget-iframe';
document.body.appendChild(frame);
frame.contentDocument.body.innerHTML = '<div contenteditable="true"></div>';
frame.contentDocument.addEventListener('paste',
  e => { window.pasted = e.clipboardData.getData('text/plain'); });
</script>
</body></html>
"""

WAIT_FOR_GOT = """return new Promise(function (resolve) {
  var start = Date.now();
  (function check() {
    if (window.got.length >= ARGS.n || Date.now() - start > 5000) resolve(window.got);
    else setTimeout(check, 50);
  })();
});
"""


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@unittest.skipUnless(os.path.exists(CHROME) and NODE, "Google Chrome or node is not installed")
class PageScriptsInHeadlessChrome(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.mkdtemp(prefix="web-skills-test-")
        page = _write(cls.work, "page.html", TEST_PAGE)
        cls.port = _free_port()
        cls.chrome = subprocess.Popen(
            [CHROME, "--headless=new", f"--remote-debugging-port={cls.port}",
             f"--user-data-dir={os.path.join(cls.work, 'profile')}", "--no-first-run",
             "--no-default-browser-check", "--allow-file-access-from-files", "file://" + page],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        cls.fake = _Fake()
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{cls.port}/json/list", timeout=2) as r:
                    if any(t.get("title") == "Web Skills Test" for t in json.loads(r.read())):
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
                cls.chrome.wait(timeout=10)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                pass
        cls.fake.cleanup()
        shutil.rmtree(cls.work, ignore_errors=True)

    def sjs(self, js_file, args=None):
        extra = [json.dumps(args)] if args is not None else []
        result = _sjs("page.html", js_file, *extra, env=self.fake.env(FAKE_CDP_PORT=str(self.port)))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def inline(self, body, args=None):
        return self.sjs(_write(self.work, "inline.js", body), args)

    def setUp(self):
        self.inline("window.got = []; window.pasted = null; window.keys = []; return true;")

    def upload(self, target, selector, content=b"receipt body \xe2\x9c\x93", name="r.txt"):
        data = os.path.join(self.work, name)
        with open(data, "wb") as handle:
            handle.write(content)
        paths = make_upload_js.write(
            make_upload_js.build(data, selector, target=target, chunk_mb=0.00001),
            os.path.join(self.work, f"js-{target}"))
        self.assertGreater(len(paths), 2)
        results = [self.sjs(p) for p in paths]
        return results[-1]

    def test_upload_to_input(self):
        result = self.upload("input", "#f")
        self.assertEqual(result["files_on_input"], 1)
        got = self.inline(WAIT_FOR_GOT, {"n": 1})
        self.assertEqual(got, [{"where": "input", "name": "r.txt", "type": "text/plain",
                                "size": 16, "text": "receipt body ✓"}])

    def test_upload_to_input_created_on_click(self):
        installed = self.sjs(os.path.join(SAFARI, "capture_file_input.js"))
        self.assertTrue(installed["installed"])
        self.inline("document.getElementById('make').click(); "
                    "return !!window.__capturedFileInput;")
        result = self.upload("captured", "-")
        self.assertEqual(result["target"], "captured")
        got = self.inline(WAIT_FOR_GOT, {"n": 1})
        self.assertEqual(got[0]["where"], "created")
        self.assertEqual(got[0]["text"], "receipt body ✓")
        restored = self.inline("return HTMLInputElement.prototype.click === window.__sjsOrigInputClick;")
        self.assertTrue(restored)

    def test_upload_by_drop(self):
        result = self.upload("drop", "#zone")
        self.assertTrue(result["dispatched"])
        got = self.inline(WAIT_FOR_GOT, {"n": 1})
        self.assertEqual(got[0]["where"], "drop")

    def test_attach_without_chunks_throws(self):
        data = _write(self.work, "x.txt", "x")
        attach = make_upload_js.write(make_upload_js.build(data, "#f"),
                                      os.path.join(self.work, "js-lone"))[-1]
        result = _sjs("page.html", attach, env=self.fake.env(FAKE_CDP_PORT=str(self.port)))
        self.assertEqual(result.returncode, 1)
        self.assertIn("no upload chunks", result.stdout)

    def test_sheet_paste(self):
        result = self.sjs(os.path.join(SAFARI, "sheet_paste.js"),
                          {"cell": "c3", "rows": [["Name", "'007"], ["=SUM(1)", "x\ty"]]})
        self.assertEqual((result["cell"], result["rows"], result["cols"]), ("C3", 2, 2))
        self.assertEqual(len(result["warnings"]), 3)
        state = self.inline("return {keys: window.keys, pasted: window.pasted};")
        self.assertEqual(state["keys"][0], {"key": "Enter", "keyCode": 13, "value": "C3"})
        self.assertEqual(state["pasted"], "Name\t'007\n=SUM(1)\tx y")

    def test_map_controls(self):
        page = self.sjs(os.path.join(SAFARI, "map_controls.js"))
        by_label = {c["label"]: c for c in page["controls"]}
        self.assertEqual(by_label["Amount"]["sel"], "#amt")
        self.assertEqual(by_label["Save"]["sel"], '[data-testid="save-btn"]')
        self.assertEqual(by_label["Archive"]["role"], "menuitem")
        found = self.sjs(os.path.join(SAFARI, "map_controls.js"), {"find": "amount"})
        self.assertEqual([c["sel"] for c in found["controls"]], ["#amt"])
        self.assertNotIn("value", json.dumps(page["controls"][0]))

    def test_set_value_fires_input_and_change(self):
        self.inline("window.events = []; return true;")
        done = self.sjs(os.path.join(SAFARI, "set_value.js"), {"selector": "#amt", "value": "42.50"})
        self.assertEqual(done["value"], "42.50")
        done = self.sjs(os.path.join(SAFARI, "set_value.js"), {"selector": "#cat", "value": "Meals"})
        self.assertEqual(done["value"], "m")
        events = self.inline("return window.events;")
        self.assertEqual(events, ["amt:input", "amt:change", "cat:input", "cat:change"])

    def test_click_dispatches_pointer_sequence_and_disambiguates(self):
        self.inline("window.events = []; return true;")
        self.sjs(os.path.join(SAFARI, "click.js"), {"text": "Archive", "role": "menuitem"})
        self.sjs(os.path.join(SAFARI, "click.js"), {"text": "Travel", "role": "option"})
        events = self.inline("return window.events;")
        self.assertEqual(events, ["mi:pointerdown", "mi:mousedown", "mi:pointerup", "mi:mouseup",
                                  "mi:click", "option:Travel"])
        result = _sjs("page.html", os.path.join(SAFARI, "click.js"), json.dumps({"text": "Trav", "role": "option"}),
                      env=self.fake.env(FAKE_CDP_PORT=str(self.port)))
        self.assertEqual(result.returncode, 1)
        self.assertIn("2 elements match", result.stdout)

    def test_editor_insert_paste_and_insert_text(self):
        pasted = self.sjs(os.path.join(SAFARI, "editor_insert.js"),
                          {"selector": "#ed", "text": "Line one\nLine two", "replace": True})
        self.assertEqual(pasted["text"].split(), ["Line", "one", "Line", "two"])
        typed = self.sjs(os.path.join(SAFARI, "editor_insert.js"),
                         {"selector": "#plain", "text": "Alpha\nBeta", "mode": "insertText"})
        self.assertIn("Alpha", typed["text"])
        self.assertIn("Beta", typed["text"])

    def test_sheet_paste_rejects_bad_cell(self):
        js = os.path.join(SAFARI, "sheet_paste.js")
        result = _sjs("page.html", js, json.dumps({"cell": "nope", "tsv": "a"}),
                      env=self.fake.env(FAKE_CDP_PORT=str(self.port)))
        self.assertEqual(result.returncode, 1)
        self.assertIn("ARGS.cell", result.stdout)


if __name__ == "__main__":
    unittest.main()
