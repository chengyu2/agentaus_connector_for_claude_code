"""The mail and office skills' scripts, tested offline on synthetic files.

- `office-files`: `xlsx_recalc.py` reads cached values from a hand-built workbook; with
  LibreOffice installed it recalculates one; `render_pages.sh` renders a two-page `.docx`
  and names the font it could not find.
- `html-graphics-render`: `render.sh` makes a PNG of the exact size and `font_report.py`
  tells a loaded face from a missing one (needs Chrome; a throwaway profile).
- `writing-voice-profile`: `sent_mail_sample.py` against a temporary Mail folder with a
  SQLite index and `.emlx` files - quotes stripped, notices and template copies dropped.
- `applicant-pipeline`: `repo_facts.py` on a temporary git repository with dated commits,
  a deleted `.env` and a key-like line in history.
- `mac-mail-calendar`: `mail_index.py` against temporary Mail and Calendar databases, and
  every AppleScript compiles (`osacompile`, never run).

Nothing here opens Mail, Calendar, Word or the user's browser profile.
"""

from __future__ import annotations

import contextlib
import datetime
import io
import importlib.util
import json
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(ROOT, "agentaus_bridge", "skill_library")
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def load(skill: str, script: str):
    path = os.path.join(LIB, skill, "scripts", script)
    spec = importlib.util.spec_from_file_location(script[:-3], path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


xlsx_recalc = load("office-files", "xlsx_recalc.py")
font_report = load("html-graphics-render", "font_report.py")
sent_mail_sample = load("writing-voice-profile", "sent_mail_sample.py")
mail_index = load("mac-mail-calendar", "mail_index.py")
repo_facts = load("applicant-pipeline", "repo_facts.py")


def read_bytes(path: str) -> bytes:
    with open(path, "rb") as handle:
        return handle.read()


def soffice() -> str | None:
    return xlsx_recalc.find_soffice()


# --------------------------------------------------------------------------------------
# Synthetic files
# --------------------------------------------------------------------------------------

def write_xlsx(path: str) -> None:
    """A two-sheet workbook with formulas, one cached value and one cached error."""
    m = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    r = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    files = {
        "[Content_Types].xml":
            '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
            '</Types>',
        "_rels/.rels":
            '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>',
        "xl/workbook.xml":
            f'<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="{m}" xmlns:r="{r}"><sheets>'
            '<sheet name="Data" sheetId="1" r:id="rId1"/><sheet name="Totals" sheetId="2" r:id="rId2"/>'
            '</sheets></workbook>',
        "xl/_rels/workbook.xml.rels":
            '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
            '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
            '</Relationships>',
        "xl/sharedStrings.xml":
            f'<?xml version="1.0" encoding="UTF-8"?><sst xmlns="{m}"><si><t>Label</t></si></sst>',
        "xl/worksheets/sheet1.xml":
            f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="{m}"><sheetData>'
            '<row r="1"><c r="A1"><v>2</v></c><c r="B1" t="s"><v>0</v></c><c r="C1" t="e"><f>1/0</f><v>#DIV/0!</v></c></row>'
            '<row r="2"><c r="A2"><v>3</v></c></row>'
            '<row r="3"><c r="A3"><f>A1*A2</f></c></row>'
            '</sheetData></worksheet>',
        "xl/worksheets/sheet2.xml":
            f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="{m}"><sheetData>'
            '<row r="1"><c r="A1"><f>SUM(Data!A1:A2)</f><v>5</v></c></row>'
            '</sheetData></worksheet>',
    }
    with zipfile.ZipFile(path, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)


def write_docx(path: str, font: str) -> None:
    """Two pages of text in `font`, separated by a page break."""
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    run = (f'<w:p><w:r><w:rPr><w:rFonts w:ascii="{font}" w:hAnsi="{font}"/></w:rPr>'
           '<w:t>Synthetic page</w:t></w:r></w:p>')
    brk = '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                   '</Types>')
        z.writestr("_rels/.rels",
                   '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                   '</Relationships>')
        z.writestr("word/document.xml",
                   f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{w}"><w:body>'
                   f'{run}{brk}{run}</w:body></w:document>')


def emlx(raw: str) -> bytes:
    data = raw.replace("\n", "\r\n").encode("utf-8")
    return str(len(data)).encode() + b"\n" + data + b"<?xml version=\"1.0\"?><plist/>"


def message(subject: str, body: str, extra_headers: str = "",
            content_type: str = "text/plain; charset=utf-8") -> str:
    return (f"From: Sam Sender <sam@example.com>\nTo: Pat <pat@example.org>\n"
            f"Subject: {subject}\nDate: Mon, 14 Dec 2026 10:00:00 +1100\n"
            f"MIME-Version: 1.0\nContent-Type: {content_type}\n{extra_headers}\n{body}\n")


class FakeMail:
    """A ~/Library/Mail look-alike: V10/MailData/Envelope Index (+ -wal) and .emlx files."""

    def __init__(self, root: str):
        self.root = root
        self.v = os.path.join(root, "V10")
        os.makedirs(os.path.join(self.v, "MailData"))
        self.index = os.path.join(self.v, "MailData", "Envelope Index")
        self.db = sqlite3.connect(self.index)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE mailboxes (ROWID INTEGER PRIMARY KEY, url TEXT);
            CREATE TABLE subjects (ROWID INTEGER PRIMARY KEY, subject TEXT);
            CREATE TABLE addresses (ROWID INTEGER PRIMARY KEY, address TEXT, comment TEXT);
            CREATE TABLE messages (ROWID INTEGER PRIMARY KEY, sender INTEGER,
                subject_prefix TEXT, subject INTEGER, date_sent INTEGER,
                date_received INTEGER, mailbox INTEGER, deleted INTEGER DEFAULT 0);
            CREATE TABLE recipients (ROWID INTEGER PRIMARY KEY, message INTEGER,
                address INTEGER, type INTEGER, position INTEGER);
            INSERT INTO mailboxes VALUES (1, 'imap://acct-1/INBOX'),
                                         (2, 'imap://acct-1/Sent%20Items');
            INSERT INTO addresses VALUES (1, 'sam@example.com', 'Sam Sender'),
                                         (2, 'pat@example.org', 'Pat'),
                                         (3, 'lee@example.net', 'Lee');
        """)
        self.next_subject = 1

    def add(self, rowid: int, mailbox: int, subject: str, raw: str, when: int,
            to=(2,), cc=(), sender=1, partial=False, file=True) -> None:
        self.db.execute("INSERT INTO subjects VALUES (?, ?)", (self.next_subject, subject))
        self.db.execute("INSERT INTO messages (ROWID, sender, subject_prefix, subject, "
                        "date_sent, date_received, mailbox) VALUES (?, ?, '', ?, ?, ?, ?)",
                        (rowid, sender, self.next_subject, when, when, mailbox))
        for pos, a in enumerate(to):
            self.db.execute("INSERT INTO recipients (message, address, type, position) "
                            "VALUES (?, ?, 0, ?)", (rowid, a, pos))
        for pos, a in enumerate(cc):
            self.db.execute("INSERT INTO recipients (message, address, type, position) "
                            "VALUES (?, ?, 1, ?)", (rowid, a, pos))
        self.next_subject += 1
        if file:
            box = "Sent Items.mbox" if mailbox == 2 else "INBOX.mbox"
            d = os.path.join(self.v, "acct-1", box, "UUID", "Data", "1", "Messages")
            os.makedirs(d, exist_ok=True)
            name = f"{rowid}.partial.emlx" if partial else f"{rowid}.emlx"
            with open(os.path.join(d, name), "wb") as handle:
                handle.write(emlx(raw))

    def commit(self) -> None:
        # committed, but left in the -wal: a copy without the -wal would miss these rows
        self.db.commit()


# --------------------------------------------------------------------------------------
# office-files
# --------------------------------------------------------------------------------------

class XlsxRecalc(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.book = os.path.join(self.tmp, "book.xlsx")
        write_xlsx(self.book)

    def test_reads_cached_values_errors_and_empty_formulas(self):
        cells = xlsx_recalc.read_cells(self.book)
        self.assertEqual(list(cells), ["Data", "Totals"])
        self.assertEqual(cells["Data"]["B1"]["value"], "Label")
        lines, problems = xlsx_recalc.report(cells, ["Totals!A1", "Data!Z9"])
        self.assertEqual(problems, 2)
        self.assertIn("ERROR Data!C1 = #DIV/0!  (formula: =1/0)", lines)
        self.assertIn("EMPTY Data!A3  (formula: =A1*A2)", lines)
        self.assertIn("CELL Totals!A1 = 5", lines)
        self.assertIn("CELL Data!Z9 = (no such cell)", lines)

    def test_never_overwrites_the_input(self):
        before = read_bytes(self.book)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(xlsx_recalc.main([self.book, "--out", self.book]), 2)
        self.assertEqual(read_bytes(self.book), before)

    @unittest.skipUnless(soffice(), "LibreOffice not installed")
    def test_libreoffice_fills_in_the_missing_value(self):
        out = os.path.join(self.tmp, "book-recalc.xlsx")
        before = read_bytes(self.book)
        with contextlib.redirect_stdout(io.StringIO()):
            code = xlsx_recalc.main([self.book, "--out", out])
        self.assertEqual(code, 1)  # the #DIV/0! remains
        cells = xlsx_recalc.read_cells(out)
        self.assertEqual(float(cells["Data"]["A3"]["value"]), 6.0)
        self.assertEqual(read_bytes(self.book), before)


@unittest.skipUnless(soffice() and shutil.which("pdftoppm"), "LibreOffice or poppler missing")
class RenderPages(unittest.TestCase):
    def test_two_pages_and_the_missing_font(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        doc = os.path.join(tmp, "two.docx")
        write_docx(doc, "NoSuchFontForTests")
        script = os.path.join(LIB, "office-files", "scripts", "render_pages.sh")
        run = subprocess.run(["bash", script, doc, os.path.join(tmp, "out"), "40"],
                             capture_output=True, text=True, timeout=240)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("PAGES 2", run.stdout)
        self.assertTrue(os.path.exists(os.path.join(tmp, "out", "page-2.png")))
        self.assertIn("MISSING FONT NoSuchFontForTests", run.stdout)


# --------------------------------------------------------------------------------------
# html-graphics-render
# --------------------------------------------------------------------------------------

class FontReportLogic(unittest.TestCase):
    def test_classifies_each_case(self):
        data = {"faces": [{"family": "Brand", "weight": "400", "status": "loaded"},
                          {"family": "Broken", "weight": "400", "status": "error"},
                          {"family": "Range", "weight": "100 900", "status": "loaded"}],
                "used": [{"family": "Brand", "weight": "400", "count": 3, "available": True},
                         {"family": "Brand", "weight": "700", "count": 1, "available": True},
                         {"family": "Range", "weight": "650", "count": 1, "available": True},
                         {"family": "Nope", "weight": "400", "count": 1, "available": False},
                         {"family": "Helvetica", "weight": "400", "count": 1,
                          "available": True},
                         {"family": "sans-serif", "weight": "400", "count": 1,
                          "available": True}]}
        lines = font_report.classify(data)
        joined = "\n".join(lines)
        self.assertIn("FACE ERROR Broken", joined)
        self.assertIn("FONT OK Brand 400", joined)
        self.assertIn("WEIGHT FAKED Brand 700", joined)
        self.assertIn("FONT OK Range 650", joined)
        self.assertIn("FONT MISSING Nope", joined)
        self.assertIn("FONT SYSTEM Helvetica", joined)
        self.assertIn("FONT GENERIC sans-serif", joined)

    def test_probe_goes_into_a_copy_with_a_base(self):
        page = font_report.probed_copy("<html><head></head><body><p>x</p></body></html>",
                                       "/tmp/site")
        self.assertIn('<base href="file:///tmp/site/">', page)
        self.assertLess(page.index("__font_report__"), page.index("</body>"))


@unittest.skipUnless(os.path.exists(CHROME), "Chrome not installed")
class RenderHtml(unittest.TestCase):
    def test_exact_size_and_fonts(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        face = "/System/Library/Fonts/Supplemental/Arial.ttf"
        rule = ""
        if os.path.exists(face):
            shutil.copyfile(face, os.path.join(tmp, "face.ttf"))
            rule = '@font-face{font-family:"TestFace";src:url("face.ttf");font-weight:400}'
        html = os.path.join(tmp, "card.html")
        with open(html, "w") as handle:
            handle.write("<!doctype html><html><head><style>" + rule +
                         "html,body{margin:0;width:600px;height:300px;background:#234}"
                         "h1{font-family:'TestFace';font-weight:400;color:#fff}"
                         "p{font-family:'NoSuchFamilyForTests';color:#fff}</style></head>"
                         "<body><h1>Title</h1><p>Line</p></body></html>")
        png = os.path.join(tmp, "out", "card.png")
        script = os.path.join(LIB, "html-graphics-render", "scripts", "render.sh")
        run = subprocess.run(["bash", script, html, png, "600", "300", "2"],
                             capture_output=True, text=True, timeout=240)
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)  # a font is missing
        self.assertIn("SIZE OK 1200x600", run.stdout)
        with open(png, "rb") as handle:
            self.assertEqual(struct.unpack(">II", handle.read(24)[16:24]), (1200, 600))
        self.assertIn("FONT MISSING NoSuchFamilyForTests", run.stdout)
        if rule:
            self.assertIn("FONT OK TestFace 400", run.stdout)


# --------------------------------------------------------------------------------------
# writing-voice-profile
# --------------------------------------------------------------------------------------

PROSE = ("Thanks for sending this through. I had a look this morning and I think we can "
         "make the Thursday slot work if we move the review to after lunch. I'll check "
         "with the team and get back to you by the end of the day.")


class SentMailSample(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.mail = FakeMail(os.path.join(self.tmp, "Mail"))
        t = 1_797_000_000
        m = self.mail
        m.add(1, 2, "Re: Plans", message("Re: Plans", "Hi Pat,\n\n" + PROSE +
              "\n\nThanks,\nSam\n\nOn Mon, 14 Dec 2026 at 9:00, Pat <pat@example.org> wrote:"
              "\n> Can we meet?\n> Old text"), t + 10)
        m.add(2, 2, "Accepted: Weekly sync", message("Accepted: Weekly sync",
              "Accepted.", content_type="text/calendar; method=REPLY"), t + 9)
        m.add(3, 2, "Update", message("Update", "> Hi Lee,\n>\n> " + PROSE +
              " Call me on +61 400 123 456.\n>\n> Sam"), t + 8, to=(3,))
        for n, who in ((4, "Pat"), (5, "Lee")):
            m.add(n, 2, "Invitation to apply", message(
                "Invitation to apply", f"Hi {who},\n\n" + PROSE.replace("Thursday", "Friday")
                + " Write to sam@example.com with questions."), t + n)
        m.add(6, 2, "Status", message("Status", "- item one is done now\n- item two is done now\n"
              "- item three is in review\n- item four is waiting\n- 2026-12-17 is the deadline"), t + 1)
        m.add(7, 1, "Inbound", message("Inbound", PROSE), t + 20)          # not Sent
        m.add(8, 2, "Lost", message("Lost", PROSE), t, file=False)         # no .emlx
        m.add(9, 2, "Out of office", message("Out of office", PROSE,
              "Auto-Submitted: auto-replied\n"), t + 2)
        m.commit()

    def test_cleans_ranks_and_writes_privately(self):
        out = os.path.join(self.tmp, "sample")
        stats = sent_mail_sample.build(self.mail.root, out, limit=10, slices=2)
        self.assertEqual(stats["index_rows"], 8)           # Sent only, -wal rows included
        self.assertEqual(stats["calendar"], 1)
        self.assertEqual(stats["automatic"], 1)
        self.assertEqual(stats["no_emlx"], 1)
        self.assertEqual(stats["template_duplicates"], 1)
        self.assertEqual(stats["kept"], 4)
        with open(os.path.join(out, "sample.jsonl")) as handle:
            rows = [json.loads(line) for line in handle]
        bodies = {r["id"]: r["body"] for r in rows}
        self.assertNotIn("Old text", bodies[1])            # quoted reply removed
        self.assertNotIn("wrote:", bodies[1])
        self.assertIn("I had a look", bodies[3])           # fully quoted body un-quoted
        self.assertIn("[phone]", bodies[3])
        self.assertNotIn("example.com", json.dumps(rows))  # addresses masked
        self.assertIn("2026-12-17", bodies[6])             # a date is not a phone number
        self.assertEqual([r for r in rows if r["id"] in (4, 5)][0]["copies"], 2)
        self.assertEqual(rows[-1]["id"], 6)                # the bullet list ranks last
        self.assertEqual(os.stat(out).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(os.path.join(out, "sample.jsonl")).st_mode & 0o777, 0o600)
        self.assertEqual(len(os.listdir(os.path.join(out, "slices"))), 2)
        # the original index was never written
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "Mail", "V10", "MailData",
                                                     "Envelope Index-journal")))

    def test_refuses_the_doc_hub_pages_folder(self):
        hub = os.path.join(self.tmp, "hub")
        old = os.environ.get("AGENTAUS_DOC_HUB_DIR")
        os.environ["AGENTAUS_DOC_HUB_DIR"] = hub
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                code = sent_mail_sample.main(["--mail-dir", self.mail.root, "--out",
                                              os.path.join(hub, "pages", "voice")])
        finally:
            if old is None:
                os.environ.pop("AGENTAUS_DOC_HUB_DIR")
            else:
                os.environ["AGENTAUS_DOC_HUB_DIR"] = old
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(os.path.join(hub, "pages")))


# --------------------------------------------------------------------------------------
# mac-mail-calendar
# --------------------------------------------------------------------------------------

class MailIndex(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.mail = FakeMail(os.path.join(self.tmp, "Mail"))
        self.now = 1_797_000_000
        self.mail.add(11, 1, "Quarterly report", message(
            "Quarterly report", "Hi Sam,\n\nPlease see the numbers. Call 0400 123 456.\n\n"
            "On Fri, Pat wrote:\n> OLDTHREADTEXT"), self.now - 3600, sender=2, to=(1,), cc=(3,))
        self.mail.add(12, 2, "Re: Quarterly report", message("Re: Quarterly report", "Done."),
                      self.now - 600, to=(2,), cc=(3,))
        self.mail.add(13, 1, "Old news", message("Old news", "x"), self.now - 90 * 86400,
                      sender=3, to=(1,), partial=True)
        self.mail.commit()
        self.work = os.path.join(self.tmp, "work")
        os.makedirs(self.work)
        self.db = mail_index.open_copy(self.mail.index, self.work)
        self.addCleanup(self.db.close)

    def test_search_by_sender_subject_mailbox_and_age(self):
        rows = mail_index.search(self.db, sender="pat", now=self.now)
        self.assertEqual([r["id"] for r in rows], [11])
        rows = mail_index.search(self.db, subject="quarterly", mailbox="Sent Items")
        self.assertEqual([r["id"] for r in rows], [12])
        rows = mail_index.search(self.db, to="lee", days=30, now=self.now)
        self.assertEqual([r["id"] for r in rows], [12, 11])
        self.assertEqual(mail_index.mailbox_name("imap://a/Sent%20Items"), "Sent Items")

    def test_show_strips_quotes_and_saves_a_masked_page(self):
        hub = os.path.join(self.tmp, "hub")
        old = os.environ.get("AGENTAUS_DOC_HUB_DIR")
        os.environ["AGENTAUS_DOC_HUB_DIR"] = hub
        try:
            text = mail_index.show(self.db, self.mail.v, 11, doc_hub=True)
        finally:
            if old is None:
                os.environ.pop("AGENTAUS_DOC_HUB_DIR")
            else:
                os.environ["AGENTAUS_DOC_HUB_DIR"] = old
        self.assertIn("Cc: lee@example.net", text)
        self.assertIn("Please see the numbers", text)
        self.assertNotIn("OLDTHREADTEXT", text)
        saved = text.rsplit("SAVED ", 1)[1].strip()
        self.assertTrue(saved.startswith(os.path.join(hub, "pages", "mail")))
        with open(saved) as handle:
            page = handle.read()
        self.assertNotIn("@", page)
        self.assertIn("[phone]", page)
        self.assertEqual(os.stat(saved).st_mode & 0o777, 0o600)
        self.assertIn("Old news", mail_index.show(self.db, self.mail.v, 13))  # .partial.emlx

    def test_sent_check_finds_the_copy_before_a_resend(self):
        found = mail_index.sent_check(self.db, "pat@example.org", "Quarterly", now=self.now)
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0].startswith("FOUND id 12"))
        self.assertEqual(mail_index.sent_check(self.db, "lee@example.net", "Nothing",
                                               now=self.now), [])

    def test_calendar_offsets_from_2001_and_uses_the_time_zone(self):
        path = os.path.join(self.tmp, "Calendar.sqlitedb")
        db = sqlite3.connect(path)
        db.executescript("""
            CREATE TABLE Calendar (ROWID INTEGER PRIMARY KEY, title TEXT);
            CREATE TABLE Location (ROWID INTEGER PRIMARY KEY, title TEXT);
            CREATE TABLE CalendarItem (ROWID INTEGER PRIMARY KEY, summary TEXT,
                calendar_id INTEGER, all_day INTEGER, location_id INTEGER);
            CREATE TABLE OccurrenceCache (event_id INTEGER, occurrence_date REAL,
                occurrence_end_date REAL);
            INSERT INTO Calendar VALUES (1, 'Work');
            INSERT INTO Location VALUES (1, 'Room 2');
            INSERT INTO CalendarItem VALUES (1, 'Planning', 1, 0, 1), (2, 'Holiday', 1, 1, NULL);
        """)
        tz = mail_index.ZoneInfo("Australia/Sydney")
        start = datetime.datetime(2026, 12, 18, 9, 30, tzinfo=tz).timestamp() - 978307200
        day = datetime.datetime(2026, 12, 18, tzinfo=datetime.timezone.utc).timestamp() \
            - 978307200
        db.execute("INSERT INTO OccurrenceCache VALUES (1, ?, ?)", (start, start + 1800))
        db.execute("INSERT INTO OccurrenceCache VALUES (2, ?, ?)", (day, day + 86400))
        db.commit()
        copy = mail_index.open_copy(path, self.work)
        lines = mail_index.calendar(copy, "2026-12-18", "2026-12-19", tz)
        copy.close()
        db.close()
        self.assertIn("2026-12-18 09:30 - 10:00 | Work | Planning | Room 2", lines)
        self.assertIn("2026-12-18 all day | Work | Holiday", lines)


# --------------------------------------------------------------------------------------
# applicant-pipeline
# --------------------------------------------------------------------------------------

@unittest.skipUnless(shutil.which("git"), "git not installed")
class RepoFacts(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.repo, True)
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q")

    def git(self, *args, when=None, author="Cand One", mail="one@example.com"):
        env = dict(self.env, GIT_AUTHOR_NAME=author, GIT_AUTHOR_EMAIL=mail,
                   GIT_COMMITTER_NAME=author, GIT_COMMITTER_EMAIL=mail)
        if when:
            env.update(GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
        subprocess.run(["git", "-C", self.repo, *args], env=env, check=True,
                       capture_output=True)

    def commit(self, path, text, when, **who):
        full = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as handle:
            handle.write(text)
        self.git("add", "-A", when=when, **who)
        self.git("commit", "-q", "-m", f"edit {path}", when=when, **who)

    def test_dates_authors_and_secrets(self):
        self.commit("README.md", "old project", "2026-11-20T10:00:00+11:00")
        self.commit(".env", "TOKEN=x", "2026-12-02T10:00:00+11:00")
        os.remove(os.path.join(self.repo, ".env"))
        self.commit("app/main.py", 'KEY = "AKIA' + "ABCDEFGHIJKLMNOP" + '"\n',
                    "2026-12-03T10:00:00+11:00", author="Cand Two", mail="two@example.com")
        self.commit(".env.example", "TOKEN=", "2026-12-04T10:00:00+11:00")
        self.commit("tests/test_main.py", "def test(): pass", "2026-12-09T10:00:00+11:00")
        f = repo_facts.facts(self.repo, "2026-12-01T09:00:00+11:00",
                             "2026-12-08T17:00:00+11:00")
        self.assertEqual(f["commits"], 5)
        self.assertEqual(f["authors"], {"Cand One": 4, "Cand Two": 1})
        self.assertEqual(len(f["before_brief"]), 1)
        self.assertEqual(len(f["late_authored"]), 1)
        self.assertEqual(f["secret_files_in_history"], [".env"])   # .env.example is fine
        self.assertEqual([s["kind"] for s in f["secret_like_lines"]], ["AWS access key"])
        self.assertTrue(f["tree"]["readme"] and f["tree"]["tests"])
        text = repo_facts.markdown(f)
        self.assertNotIn("AKIAABCDEFGHIJKLMNOP", text)                # never the value
        self.assertNotIn("example.com", text)                        # no addresses by default
        self.assertIn("Commits authored after the deadline: 1", text)


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("osacompile"), "macOS only")
class AppleScriptsCompile(unittest.TestCase):
    def test_every_script_compiles(self):
        folder = os.path.join(LIB, "mac-mail-calendar", "scripts")
        scripts = sorted(f for f in os.listdir(folder) if f.endswith(".applescript"))
        self.assertIn("build-reply-body.applescript", scripts)
        self.assertIn("reply-all-recipients.applescript", scripts)
        with tempfile.TemporaryDirectory() as tmp:
            for name in scripts:
                with self.subTest(script=name):
                    run = subprocess.run(["osacompile", "-o", os.path.join(tmp, name + ".scpt"),
                                          os.path.join(folder, name)],
                                         capture_output=True, text=True, timeout=60)
                    self.assertEqual(run.returncode, 0, run.stderr)


if __name__ == "__main__":
    unittest.main()
