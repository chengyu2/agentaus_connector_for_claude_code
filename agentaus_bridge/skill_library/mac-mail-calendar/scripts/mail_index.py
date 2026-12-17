#!/usr/bin/env python3
"""Search Apple Mail and Calendar in milliseconds from read-only copies of their databases.

An AppleScript sweep over every mailbox takes minutes and can time out; Mail's own SQLite
index answers the same question at once. Nothing here opens, scripts or writes to Mail or
Calendar: each database is copied with its `-wal` and `-shm` files (without them, the newest
mail and events are missing) into a private temporary folder, queried there, and deleted.

    mail_index.py search [--from T] [--to T] [--subject T] [--mailbox T] [--days N] [--limit N]
    mail_index.py show <id> [--keep-quotes] [--doc-hub]
    mail_index.py sent-check --to ADDRESS --subject T [--minutes 240]
    mail_index.py calendar --start YYYY-MM-DD --end YYYY-MM-DD [--tz Area/City] [--calendar T]

- `search` prints `id | local date | mailbox | sender | subject`, newest first. Text tests
  are case-insensitive "contains".
- `show` prints one message's headers and text, read from its `.emlx` file. `--doc-hub`
  also saves a Markdown copy, with addresses and phone numbers masked, to
  `<doc hub>/pages/mail/<UTC stamp>-<slug>.md` for later Doc Hub searches.
- `sent-check` answers "did that message go out?" before anything is sent again: it prints
  `FOUND` lines from any Sent mailbox, or `NONE`.
- `calendar` lists event occurrences between two dates in the given time zone (default: the
  Mac's). Calendar stores seconds since 2001-01-01 UTC, so 978307200 is added to each value.

Needs Full Disk Access for the app running it. Mail and Calendar may lag a few seconds in
writing their index: for a message sent seconds ago, wait and ask again.
"""

from __future__ import annotations

import argparse
import datetime
import email
import email.policy
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import urllib.parse
from zoneinfo import ZoneInfo

MAIL_DIR = os.path.expanduser("~/Library/Mail")
CALENDAR_DB = os.path.expanduser(
    "~/Library/Group Containers/group.com.apple.calendar/Calendar.sqlitedb")
APPLE_EPOCH = 978307200  # 2001-01-01T00:00:00Z as a Unix time
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE = re.compile(r"(?<!\w)\+?\(?\d[\d ()-]{7,}\d(?!\w)")


# --------------------------------------------------------------------------------------
# Copies
# --------------------------------------------------------------------------------------

def copy_db(path: str, dest_dir: str) -> str:
    """Copy a SQLite file with its -wal and -shm into dest_dir; return the copy's path."""
    if not os.path.exists(path):
        raise FileNotFoundError(f"{path} not found (or no Full Disk Access)")
    base = os.path.join(dest_dir, os.path.basename(path))
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(path + suffix):
            shutil.copyfile(path + suffix, base + suffix)
    return base


def mail_version_dir(mail_dir: str = MAIL_DIR) -> str:
    found = []
    for name in os.listdir(mail_dir):
        m = re.fullmatch(r"V(\d+)", name)
        if m and os.path.exists(os.path.join(mail_dir, name, "MailData", "Envelope Index")):
            found.append((int(m.group(1)), name))
    if not found:
        raise FileNotFoundError(f"no V*/MailData/Envelope Index under {mail_dir}")
    return os.path.join(mail_dir, max(found)[1])


def open_copy(path: str, work: str) -> sqlite3.Connection:
    db = sqlite3.connect(copy_db(path, work))
    db.row_factory = sqlite3.Row
    return db


def mailbox_name(url: str) -> str:
    return urllib.parse.unquote(url.rstrip("/").rsplit("/", 1)[-1]) if url else "?"


def local(ts: float | None, tz: datetime.tzinfo | None = None) -> str:
    if ts is None:
        return "?"
    return datetime.datetime.fromtimestamp(ts, tz).strftime("%Y-%m-%d %H:%M")


# --------------------------------------------------------------------------------------
# Mail
# --------------------------------------------------------------------------------------

def search(db: sqlite3.Connection, sender=None, to=None, subject=None, mailbox=None,
           days=None, limit=50, now=None) -> list[sqlite3.Row]:
    where, args = [], []
    if sender:
        where.append("(a.address LIKE ? OR a.comment LIKE ?)")
        args += [f"%{sender}%"] * 2
    if to:
        where.append("m.ROWID IN (SELECT r.message FROM recipients r JOIN addresses ra "
                     "ON r.address = ra.ROWID WHERE ra.address LIKE ? OR ra.comment LIKE ?)")
        args += [f"%{to}%"] * 2
    if subject:
        where.append("s.subject LIKE ?")
        args.append(f"%{subject}%")
    if mailbox:
        where.append("mb.url LIKE ?")
        args.append(f"%{urllib.parse.quote(mailbox)}%")
    if days:
        now = now if now is not None else datetime.datetime.now().timestamp()
        where.append("m.date_received >= ?")
        args.append(now - days * 86400)
    sql = ("SELECT m.ROWID AS id, m.date_received AS received, mb.url AS url, "
           "a.address AS sender, a.comment AS sender_name, "
           "COALESCE(m.subject_prefix, '') || COALESCE(s.subject, '') AS subject "
           "FROM messages m LEFT JOIN addresses a ON m.sender = a.ROWID "
           "LEFT JOIN subjects s ON m.subject = s.ROWID "
           "LEFT JOIN mailboxes mb ON m.mailbox = mb.ROWID"
           + (" WHERE " + " AND ".join(where) if where else "")
           + " ORDER BY m.date_received DESC LIMIT ?")
    return list(db.execute(sql, args + [limit]))


def recipients(db: sqlite3.Connection, rowid: int) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {"To": [], "Cc": [], "Bcc": []}
    kinds = {0: "To", 1: "Cc", 2: "Bcc"}
    for row in db.execute("SELECT r.type, a.address FROM recipients r JOIN addresses a "
                          "ON r.address = a.ROWID WHERE r.message = ? ORDER BY r.type, "
                          "r.position", (rowid,)):
        out.setdefault(kinds.get(row[0], str(row[0])), []).append(row[1])
    return out


def find_emlx(version_dir: str, rowid: int) -> str | None:
    full = partial = None
    for root, _dirs, files in os.walk(version_dir):
        for name in (f"{rowid}.emlx", f"{rowid}.partial.emlx"):
            if name in files:
                if name.endswith(".partial.emlx"):
                    partial = os.path.join(root, name)
                else:
                    full = os.path.join(root, name)
        if full:
            return full
    return partial


def read_emlx(path: str) -> email.message.EmailMessage:
    with open(path, "rb") as handle:
        length = int(handle.readline().strip() or 0)
        raw = handle.read(length)
    return email.message_from_bytes(raw, policy=email.policy.default)


def text_of(msg: email.message.EmailMessage, keep_quotes: bool) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    text = part.get_content()
    if part.get_content_type() == "text/html":
        text = re.sub(r"(?is)<(style|script|head).*?</\1>", "", text)
        text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", text)
        text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("\r\n", "\n").replace(" ", " ")
    if keep_quotes:
        return text.strip()
    out = []
    for line in text.split("\n"):
        if re.match(r"^\s*On .{0,300}wrote:\s*$", line) or re.match(
                r"^\s*-{2,}\s*Original Message", line, re.I) or re.match(r"^\s*_{10,}\s*$", line):
            break
        if not line.lstrip().startswith(">"):
            out.append(line.rstrip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def mask(text: str) -> str:
    text = EMAIL.sub("[email]", text)
    return PHONE.sub(lambda m: "[phone]" if sum(c.isdigit() for c in m.group()) >= 9
                     else m.group(), text)


def doc_hub_dir() -> str:
    return os.path.expanduser(os.environ.get("AGENTAUS_DOC_HUB_DIR")
                              or os.path.join("~", ".agentaus-bridge", "doc-hub"))


def save_page(title: str, body: str, now: datetime.datetime | None = None) -> str:
    now = now or datetime.datetime.now(datetime.timezone.utc)
    slug = "-".join(re.findall(r"[a-z0-9]+", title.lower()))[:60].strip("-") or "message"
    folder = os.path.join(doc_hub_dir(), "pages", "mail")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    base = os.path.join(folder, f"{now.strftime('%Y%m%dT%H%M%SZ')}-{slug}")
    path, n = base + ".md", 2
    while os.path.exists(path):
        path, n = f"{base}-{n}.md", n + 1
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(body)
    return path


def show(db, version_dir, rowid: int, keep_quotes=False, doc_hub=False) -> str:
    row = db.execute("SELECT m.date_received AS received, mb.url AS url, a.address AS sender, "
                     "COALESCE(m.subject_prefix, '') || COALESCE(s.subject, '') AS subject "
                     "FROM messages m LEFT JOIN addresses a ON m.sender = a.ROWID "
                     "LEFT JOIN subjects s ON m.subject = s.ROWID "
                     "LEFT JOIN mailboxes mb ON m.mailbox = mb.ROWID WHERE m.ROWID = ?",
                     (rowid,)).fetchone()
    if row is None:
        return f"NO MESSAGE {rowid}"
    rcpt = recipients(db, rowid)
    path = find_emlx(version_dir, rowid)
    body = text_of(read_emlx(path), keep_quotes) if path else "(no .emlx on disk: the " \
        "message is not downloaded; open it in Mail once, or read it with AppleScript)"
    lines = [f"From: {row['sender']}"] + [f"{k}: {', '.join(v)}" for k, v in rcpt.items() if v]
    lines += [f"Date: {local(row['received'])}", f"Mailbox: {mailbox_name(row['url'])}",
              f"Subject: {row['subject']}", "", body]
    text = "\n".join(lines)
    if doc_hub:
        page = "\n".join([f"# {row['subject'] or '(no subject)'}", "",
                          f"- Date: {local(row['received'])}",
                          f"- Mailbox: {mailbox_name(row['url'])}",
                          "- Source: Apple Mail, saved by mac-mail-calendar `mail_index.py`; "
                          "addresses and phone numbers masked", "", mask(body), ""])
        text += f"\n\nSAVED {save_page(row['subject'] or 'message', page)}"
    return text


def sent_check(db, to: str, subject: str, minutes: int = 240, now=None) -> list[str]:
    now = now if now is not None else datetime.datetime.now().timestamp()
    rows = db.execute(
        "SELECT m.ROWID, m.date_received, mb.url FROM messages m "
        "JOIN mailboxes mb ON m.mailbox = mb.ROWID LEFT JOIN subjects s ON m.subject = s.ROWID "
        "WHERE mb.url LIKE '%Sent%' AND s.subject LIKE ? AND m.date_received >= ? "
        "AND m.ROWID IN (SELECT r.message FROM recipients r JOIN addresses ra "
        "ON r.address = ra.ROWID WHERE ra.address LIKE ?) ORDER BY m.date_received",
        (f"%{subject}%", now - minutes * 60, to)).fetchall()
    return [f"FOUND id {r[0]} at {local(r[1])} in {mailbox_name(r[2])}" for r in rows]


# --------------------------------------------------------------------------------------
# Calendar
# --------------------------------------------------------------------------------------

def calendar(db, start: str, end: str, tz: datetime.tzinfo, title=None) -> list[str]:
    t0 = datetime.datetime.fromisoformat(start).replace(tzinfo=tz).timestamp() - APPLE_EPOCH
    t1 = datetime.datetime.fromisoformat(end).replace(tzinfo=tz).timestamp() - APPLE_EPOCH
    item_cols = {r[1] for r in db.execute("PRAGMA table_info(CalendarItem)")}
    loc = "COALESCE(l.title, '')" if "location_id" in item_cols else "''"
    join = " LEFT JOIN Location l ON i.location_id = l.ROWID" if "location_id" in item_cols else ""
    sql = (f"SELECT o.occurrence_date AS s, o.occurrence_end_date AS e, i.all_day AS all_day, "
           f"c.title AS cal, i.summary AS summary, {loc} AS location "
           "FROM OccurrenceCache o JOIN CalendarItem i ON o.event_id = i.ROWID "
           f"JOIN Calendar c ON i.calendar_id = c.ROWID{join} "
           "WHERE o.occurrence_date >= ? AND o.occurrence_date < ?")
    args: list = [t0, t1]
    if title:
        sql += " AND c.title LIKE ?"
        args.append(f"%{title}%")
    out = []
    for r in db.execute(sql + " ORDER BY o.occurrence_date", args):
        if r["all_day"]:
            # all-day events are floating dates kept as midnight UTC: reading them in a
            # zone east of UTC would move them a day; check one against Calendar if unsure
            when = datetime.datetime.fromtimestamp(r["s"] + APPLE_EPOCH,
                                                   datetime.timezone.utc).strftime("%Y-%m-%d")
            when += " all day"
        else:
            when = local(r["s"] + APPLE_EPOCH, tz)
            if r["e"] is not None:
                when += " - " + local(r["e"] + APPLE_EPOCH, tz)[11:]
        out.append(f"{when} | {r['cal']} | {r['summary']}"
                   + (f" | {r['location']}" if r["location"] else ""))
    return out


def local_zone() -> datetime.tzinfo:
    try:
        name = os.readlink("/etc/localtime").split("zoneinfo/", 1)[1]
        return ZoneInfo(name)
    except (OSError, IndexError, KeyError):
        return datetime.datetime.now().astimezone().tzinfo


# --------------------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mail-dir", default=MAIL_DIR, help=argparse.SUPPRESS)
    parser.add_argument("--calendar-db", default=CALENDAR_DB, help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search")
    s.add_argument("--from", dest="sender")
    s.add_argument("--to")
    s.add_argument("--subject")
    s.add_argument("--mailbox")
    s.add_argument("--days", type=float)
    s.add_argument("--limit", type=int, default=50)
    sh = sub.add_parser("show")
    sh.add_argument("id", type=int)
    sh.add_argument("--keep-quotes", action="store_true")
    sh.add_argument("--doc-hub", action="store_true")
    sc = sub.add_parser("sent-check")
    sc.add_argument("--to", required=True)
    sc.add_argument("--subject", required=True)
    sc.add_argument("--minutes", type=int, default=240)
    c = sub.add_parser("calendar")
    c.add_argument("--start", required=True)
    c.add_argument("--end", required=True)
    c.add_argument("--tz")
    c.add_argument("--calendar")
    args = parser.parse_args(argv)

    try:
        with tempfile.TemporaryDirectory() as work:
            os.chmod(work, 0o700)
            if args.cmd == "calendar":
                tz = ZoneInfo(args.tz) if args.tz else local_zone()
                db = open_copy(args.calendar_db, work)
                lines = calendar(db, args.start, args.end, tz, args.calendar)
                db.close()
                print("\n".join(lines) or "NO EVENTS")
                return 0
            version_dir = mail_version_dir(args.mail_dir)
            db = open_copy(os.path.join(version_dir, "MailData", "Envelope Index"), work)
            if args.cmd == "search":
                rows = search(db, args.sender, args.to, args.subject, args.mailbox,
                              args.days, args.limit)
                for r in rows:
                    who = r["sender"] or "?"
                    print(f"{r['id']} | {local(r['received'])} | {mailbox_name(r['url'])} | "
                          f"{who} | {r['subject']}")
                if not rows:
                    print("NO MATCH")
            elif args.cmd == "show":
                print(show(db, version_dir, args.id, args.keep_quotes, args.doc_hub))
            elif args.cmd == "sent-check":
                print("\n".join(sent_check(db, args.to, args.subject, args.minutes)) or "NONE")
            db.close()
    except (FileNotFoundError, PermissionError, sqlite3.Error) as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
