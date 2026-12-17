#!/usr/bin/env python3
"""Find Apple Mail messages by sender, subject, date range and attachment, read-only, as JSON.

Usage:
    python3 mail_index_query.py [--sender TEXT] [--subject TEXT] [--since YYYY-MM-DD]
                                [--until YYYY-MM-DD] [--has-attachment] [--attachment TEXT]
                                [--limit 50] [--index PATH] [--find-files] [--save TOPIC]

Copies Mail's `Envelope Index` together with its `-wal` and `-shm` files to a new temp
directory (without them the copy misses recent mail or fails with "unable to open database
file"), queries the copy with parameterised SQL, deletes the copy, and prints a JSON list,
newest first: rowid, date (local ISO time), sender, sender_name, subject, mailbox,
attachments (names) and, with --find-files, attachment_dirs (folders named
`Attachments/<rowid>` under the Mail folder that hold the files).

--index defaults to the newest `~/Library/Mail/V*/MailData/Envelope Index`.
--save TOPIC also writes the result as a Markdown table to the Doc Hub pages folder
(`pages/<TOPIC>/`), and prints that path on stderr.
TEXT filters are case-insensitive substrings. --until is inclusive (the whole day).
Exit status: 0 ok (even with no matches), 2 usage, 3 no index found or it cannot be read
(Full Disk Access is needed for the terminal running this).
Reading Mail's folder needs Full Disk Access; the script never writes there.
"""

from __future__ import annotations

import argparse
import datetime
import glob
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time

MAIL_ROOT = os.path.expanduser("~/Library/Mail")
DEFAULT_DOC_HUB_DIR = "~/.agentaus-bridge/doc-hub"


def find_index(mail_root: str = MAIL_ROOT) -> str | None:
    def version(path: str) -> int:
        match = re.search(r"/V(\d+)/MailData/", path)
        return int(match.group(1)) if match else 0
    found = glob.glob(os.path.join(mail_root, "V*", "MailData", "Envelope Index"))
    return max(found, key=version) if found else None


def copy_index(index: str, into: str) -> str:
    """Copy the index and its -wal/-shm siblings (when present) into `into`."""
    target = os.path.join(into, "Envelope Index")
    shutil.copy2(index, target)
    for suffix in ("-wal", "-shm"):
        if os.path.exists(index + suffix):
            shutil.copy2(index + suffix, target + suffix)
    return target


def columns(db: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in db.execute(f"PRAGMA table_info({table})")}


def day_start(text: str) -> float:
    return time.mktime(datetime.datetime.strptime(text, "%Y-%m-%d").timetuple())


def query(db: sqlite3.Connection, sender=None, subject=None, since=None, until=None,
          has_attachment=False, attachment=None, limit=50) -> list[dict]:
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for needed in ("messages", "addresses", "subjects"):
        if needed not in tables:
            raise sqlite3.DatabaseError(f"no '{needed}' table: not a Mail Envelope Index")
    message_cols = columns(db, "messages")
    date_col = "date_received" if "date_received" in message_cols else "date_sent"
    has_comment = "comment" in columns(db, "addresses")
    has_mailboxes = "mailboxes" in tables and "mailbox" in message_cols
    has_attachments = "attachments" in tables

    select = [f"m.ROWID AS rowid, m.{date_col} AS ts, a.address AS sender, s.subject AS subject",
              "a.comment AS sender_name" if has_comment else "'' AS sender_name",
              "mb.url AS mailbox" if has_mailboxes else "'' AS mailbox"]
    sql = [f"SELECT {', '.join(select)} FROM messages m",
           "LEFT JOIN addresses a ON a.ROWID = m.sender",
           "LEFT JOIN subjects s ON s.ROWID = m.subject"]
    if has_mailboxes:
        sql.append("LEFT JOIN mailboxes mb ON mb.ROWID = m.mailbox")
    where, params = [], []
    if "deleted" in message_cols:
        where.append("COALESCE(m.deleted, 0) = 0")
    if sender:
        if has_comment:
            where.append("(a.address LIKE ? OR a.comment LIKE ?)")
            params += [f"%{sender}%", f"%{sender}%"]
        else:
            where.append("a.address LIKE ?")
            params.append(f"%{sender}%")
    if subject:
        where.append("s.subject LIKE ?")
        params.append(f"%{subject}%")
    if since:
        where.append(f"m.{date_col} >= ?")
        params.append(day_start(since))
    if until:
        where.append(f"m.{date_col} < ?")
        params.append(day_start(until) + 86400)
    if (has_attachment or attachment) and not has_attachments:
        return []
    if has_attachment:
        where.append("EXISTS (SELECT 1 FROM attachments t WHERE t.message = m.ROWID)")
    if attachment:
        where.append("EXISTS (SELECT 1 FROM attachments t WHERE t.message = m.ROWID AND t.name LIKE ?)")
        params.append(f"%{attachment}%")
    if where:
        sql.append("WHERE " + " AND ".join(where))
    sql.append(f"ORDER BY m.{date_col} DESC LIMIT ?")
    params.append(int(limit))

    rows = []
    for row in db.execute("\n".join(sql), params):
        rowid, ts, sender_addr, subj, sender_name, mailbox = row
        names = []
        if has_attachments:
            names = [r[0] for r in db.execute(
                "SELECT name FROM attachments WHERE message = ? ORDER BY ROWID", (rowid,))]
        rows.append({
            "rowid": rowid,
            "date": datetime.datetime.fromtimestamp(ts).isoformat(timespec="minutes") if ts else None,
            "sender": sender_addr or "", "sender_name": sender_name or "",
            "subject": subj or "", "mailbox": mailbox or "", "attachments": names})
    return rows


def attachment_dirs(mail_root: str, rowids) -> dict[int, list[str]]:
    """Folders `.../Attachments/<rowid>` under the Mail folder, by rowid."""
    wanted = {str(r) for r in rowids}
    found: dict[int, list[str]] = {}
    for folder, subdirs, _ in os.walk(mail_root):
        if os.path.basename(folder) == "Attachments":
            for name in subdirs:
                if name in wanted:
                    found.setdefault(int(name), []).append(os.path.join(folder, name))
            subdirs[:] = []  # do not descend into the attachment folders themselves
    return found


def markdown(rows: list[dict], filters: str) -> str:
    def cell(text) -> str:
        return str(text).replace("|", "\\|").replace("\n", " ")
    lines = ["# Mail messages matching " + filters, "",
             "| rowid | date | sender | subject | attachments |", "| --- | --- | --- | --- | --- |"]
    for r in rows:
        who = f"{r['sender_name']} ({r['sender']})" if r["sender_name"] else r["sender"]
        lines.append(f"| {r['rowid']} | {r['date']} | {cell(who)} | {cell(r['subject'])} | "
                     f"{cell(', '.join(r['attachments']))} |")
    return "\n".join(lines) + "\n"


def save_markdown(text: str, topic: str) -> str:
    base_dir = os.path.expanduser(os.environ.get("AGENTAUS_DOC_HUB_DIR") or DEFAULT_DOC_HUB_DIR)
    slug = "-".join(re.findall(r"[a-z0-9]+", topic.lower())) or "mail"
    folder = os.path.join(base_dir, "pages", slug)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path, n = os.path.join(folder, f"{stamp}-mail-query.md"), 2
    while os.path.exists(path):
        path, n = os.path.join(folder, f"{stamp}-mail-query-{n}.md"), n + 1
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Query a copy of Apple Mail's Envelope Index.")
    parser.add_argument("--sender")
    parser.add_argument("--subject")
    parser.add_argument("--since", help="YYYY-MM-DD, local time")
    parser.add_argument("--until", help="YYYY-MM-DD, local time, inclusive")
    parser.add_argument("--has-attachment", action="store_true")
    parser.add_argument("--attachment", help="attachment name contains this, for example .pdf")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--index", help="path to an Envelope Index (default: newest under ~/Library/Mail)")
    parser.add_argument("--mail-root", default=MAIL_ROOT, help=argparse.SUPPRESS)
    parser.add_argument("--find-files", action="store_true",
                        help="also list the Attachments/<rowid> folders holding the files")
    parser.add_argument("--save", metavar="TOPIC", help="also save the result to the Doc Hub pages folder")
    args = parser.parse_args(argv)
    for value in (args.since, args.until):
        if value and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            print(f"mail_index_query: dates are YYYY-MM-DD, got {value!r}", file=sys.stderr)
            return 2

    index = args.index or find_index(args.mail_root)
    if not index or not os.path.isfile(index):
        print("mail_index_query: no Envelope Index found (Mail not set up, or this terminal "
              "lacks Full Disk Access)", file=sys.stderr)
        return 3
    work = tempfile.mkdtemp(prefix="mail-index-")
    try:
        try:
            copy = copy_index(index, work)
            db = sqlite3.connect(f"file:{copy}?mode=ro", uri=True)
            try:
                rows = query(db, args.sender, args.subject, args.since, args.until,
                             args.has_attachment, args.attachment, args.limit)
            finally:
                db.close()
        except (OSError, sqlite3.Error) as exc:
            print(f"mail_index_query: cannot read the index: {exc} (Full Disk Access?)", file=sys.stderr)
            return 3
    finally:
        shutil.rmtree(work, ignore_errors=True)

    if args.find_files and rows:
        dirs = attachment_dirs(args.mail_root, [r["rowid"] for r in rows])
        for r in rows:
            r["attachment_dirs"] = dirs.get(r["rowid"], [])
    print(json.dumps(rows, ensure_ascii=False, indent=1))
    if args.save:
        filters = ", ".join(f"{k}={v}" for k, v in (("sender", args.sender), ("subject", args.subject),
                                                      ("since", args.since), ("until", args.until),
                                                      ("attachment", args.attachment)) if v) or "all"
        print(f"saved: {save_markdown(markdown(rows, filters), args.save)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
