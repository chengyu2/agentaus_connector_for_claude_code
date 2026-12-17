---
name: expense-receipt-filing
description: On macOS, find receipt and invoice emails and PDFs in Apple Mail (read-only, through a copy of its index) and in vendor portals, match them to incomplete expenses by amount and date, attach them in a web expense tool and fill the fields the way earlier expenses were filed, then reopen each to verify - or send the invoices to whoever asked. Use when asked to complete expenses, file or attach receipts, find invoices, or send invoices or receipts to accounts or a bookkeeper.
license: Apache-2.0
metadata:
  adapted-for: agentaus
  source: user's Claude Code sessions (procedures mined 17 Dec 2026)
---

# File receipts against incomplete expenses

Expenses look finished when they are not: a receipt attached to the wrong transaction, a
category guessed instead of copied from last month, a submit that silently failed, or a
receipt that never downloaded because a blob download from a background tab saves nothing.
This procedure matches on evidence (amount and date), copies field values from expenses the
user already filed, and reopens every expense after submitting.

There is no API or token limit on this model. Reopen every expense after filing, and use
helpers to extract amounts from many PDFs in parallel.

## When to use

- "Complete my expenses", "attach the receipts", "file last month's receipts".
- "Find the invoice from <vendor> and send it to accounts", "get the invoices for the
  bookkeeper".
- Not for: general Mail work (drafts, replies) → `mac-mail-calendar`. Other web forms →
  `safari-web-app-automation`.

## Rules

- **Mail is read-only.** Query a copy of its index; never write in `~/Library/Mail`.
- **Match on evidence.** A receipt goes on an expense only when the amount matches and the
  date is close (step 4). Anything less is shown to the user, not filed.
- **Copy, don't guess, field values.** Category, project, tax code and description follow an
  expense the user already filed for the same merchant.
- **Show the match table and get a go-ahead before the first submit.** Then work through the
  batch.
- **Send email only after the user confirms** the recipients and attachments.
- **Delete what you made, and only that**: temporary copies, downloaded duplicates, scripts.
  Never delete the user's own files.
- Never save card numbers, bank details or portal tokens anywhere, Doc Hub included.

## The script

`scripts/mail_index_query.py` (next to this file; `<skill-dir>` below is the base directory
shown when this skill loaded) copies Mail's `Envelope Index` with its `-wal` and `-shm`
files to a temp folder, queries the copy, deletes it, and prints JSON. Without `-wal` and
`-shm` the copy misses recent mail or fails with "unable to open database file".

```bash
python3 <skill-dir>/scripts/mail_index_query.py --sender "<vendor or domain>" \
  --since 2026-11-01 --until 2026-11-30 --attachment .pdf --find-files
```

- Filters: `--sender` (address or display name), `--subject`, `--since`/`--until`
  (YYYY-MM-DD, inclusive), `--has-attachment`, `--attachment <name part>`, `--limit`.
- `--find-files` adds `attachment_dirs`: the `.../Attachments/<rowid>/` folders that hold the
  files. List them with `find "<dir>" -type f`.
- `--save <topic>` also writes the result table to Doc Hub's pages folder.
- Exit 3 means no index or no access: the terminal needs Full Disk Access (System Settings >
  Privacy & Security). Tell the user; do not try to grant it.

Browser work uses `safari-web-app-automation`'s scripts (`sjs.sh`, `map_controls.js`,
`set_value.js`, `click.js`, `make_upload_js.py`). They sit in the library folder next to this
one: `<web>` below means `<skill-dir>/../safari-web-app-automation/scripts`.

## Steps

### 1. List the incomplete expenses

1. Find the expense tool's tab (`sjs.sh --list`) or open its list page with `sjs.sh --open`.
2. Check the signed-in account and the company or entity selector.
3. Read the incomplete expenses with a page script: date, merchant, amount, currency, status,
   and each one's link or id. Use `map_controls.js` with `find` to locate the list first.
4. Write them to `expenses.tsv` in a work folder and save a copy to Doc Hub.

### 2. Learn how the user files them

1. For each merchant on the list, open one expense the user already completed for that
   merchant (or the same kind of cost).
2. Record its field values: category, project or cost centre, tax treatment, description
   pattern, billable flag.
3. If no earlier expense exists for a merchant → leave those fields for the user and say so.

### 3. Find the receipts

1. For each expense, query Mail around its date (3 days before to 5 days after), by merchant
   or its billing domain, with `--attachment .pdf --find-files`.
2. Copy each candidate PDF to the work folder (`cp`, never move).
3. Read each PDF's total, currency, date and merchant (`read-documents`, or
   `pdftotext -layout`). With many PDFs, start helpers in one message, each with a batch.
4. If the receipt is the email body itself (no attachment) → read the message with
   `mac-mail-calendar`, save its HTML, and print it to PDF in a throwaway headless Chrome:

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new \
  --user-data-dir="$(mktemp -d)" --print-to-pdf=/tmp/receipt.pdf "file:///tmp/receipt.html"
```

5. If the invoice is only in a vendor portal → step 6.

### 4. Match receipts to expenses

| Evidence | Decision |
| --- | --- |
| Same amount and currency, receipt date within 0-3 days | Match |
| Same amount, date 4-10 days apart | Likely; show the user |
| Different currency (card in another currency) | Match on merchant + date, and show the user both amounts |
| Two receipts with the same amount near the date | Ambiguous; show both, ask |
| No receipt found | Report it; do not file anything |

Write `matches.tsv`: expense, receipt file, amount on each, dates, decision. Show the user the
table and wait for a go-ahead before step 5.

### 5. File each matched expense

For each match, one at a time:

1. Open the expense.
2. Upload the receipt: `make_upload_js.py <pdf> "<file input selector>"`, run the printed
   files with `sjs.sh` in order; use `capture_file_input.js` first when the input only
   appears after clicking "Upload".
3. Count the attachments on the page: it must have gone up by one.
4. Fill the fields from step 2 with `set_value.js` and `click.js` (dropdowns: open, then pick
   the `[role=option]`).
5. Read every field back.
6. Submit (or save, if the user said not to submit).
7. Reopen the expense from the list and check: the attachment is there, the fields match, the
   status changed. Record the result in `matches.tsv`.

### 6. Invoices in a vendor portal

When the portal's "Download" makes a blob or opens a viewer, nothing saves from a background
tab. Capture the real PDF request instead:

1. Run this page script in the portal tab, then click "Download" with `click.js`:

```javascript
if (!window.__origFetch) window.__origFetch = window.fetch;
window.__captured = [];
window.fetch = function (input, init) {
  var url = typeof input === "string" ? input : input.url;
  var headers = new Headers((init && init.headers) || (input && input.headers) || {});
  if (/pdf|invoice|receipt|download|document/i.test(url))
    window.__captured.push({ url: url, auth: headers.get("authorization") || "" });
  return window.__origFetch.apply(this, arguments);
};
return "hooked";
```

   If the portal uses `XMLHttpRequest` instead (nothing captured), hook
   `XMLHttpRequest.prototype.open` and `setRequestHeader` the same way.
2. Fetch the PDF inside the page with the captured request, so the token never leaves it,
   and redirect the base64 to a file (never print it):

```javascript
var c = window.__captured[window.__captured.length - 1];
if (!c) throw new Error("nothing captured: click Download after hooking");
return window.__origFetch(c.url, { headers: c.auth ? { Authorization: c.auth } : {} })
  .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.arrayBuffer(); })
  .then(function (buf) {
    var bytes = new Uint8Array(buf), bin = "";
    for (var i = 0; i < bytes.length; i += 32768) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 32768));
    return btoa(bin);
  });
```

```bash
bash <web>/sjs.sh --raw "<portal url part>" /tmp/fetch_pdf.js > /tmp/invoice.b64
base64 -D -i /tmp/invoice.b64 -o invoice.pdf && file invoice.pdf && rm /tmp/invoice.b64
```

3. `file` must say "PDF document". An HTML result is an error or sign-in page.
4. If the in-page fetch fails (CORS, a signed URL) → fall back to `curl` with the token in a
   0600 header file, never on the command line or in the transcript:
   `(umask 077; sjs.sh --raw ... > /tmp/h.txt)` with a script returning
   `"Authorization: " + c.auth`, then `curl -sL -H @/tmp/h.txt -o invoice.pdf "<url>"`,
   then `rm /tmp/h.txt`.
5. Restore the page: `window.fetch = window.__origFetch`.

### 7. Sending invoices to someone

1. Collect the PDFs (steps 3 and 6) and check each with `file`.
2. Draft the email with `mac-mail-calendar` from the account the user names, attachments
   added, and show the user the recipients, subject and file list.
3. Send only after the user confirms.

### 8. Clean up and report

1. Delete the work folder's copies, `/tmp` scripts and any duplicate downloads you created.
2. Report a table: expense, receipt, decision, filed (yes/no), verified after reopening.
3. List expenses with no receipt and anything left for the user.

## If this → do that

| You see | Do |
| --- | --- |
| `unable to open database file` | You copied the index without `-wal`/`-shm`; use the script |
| Exit 3 from the script | Full Disk Access is missing for this terminal; ask the user |
| A blob download that never appears in Downloads | Use step 6 (capture the request) |
| The expense form says the receipt is required after upload | The upload did not register; re-map the page and use `--target captured` or `drop` |
| An expense already has a receipt | Skip it; report it |
| Amount differs by a few cents | Not a match; show the user (tips, FX and fees cause this) |
| A "Leave Page" dialog or `-1712` timeouts | Stop and ask the user to dismiss the dialog |

## Using Doc Hub

- **Save** the incomplete-expense list, the match table and the final report as Markdown with
  `safari-web-app-automation`'s `save_to_doc_hub.py --topic expenses-<yyyy-mm>`, and mail
  query results with `mail_index_query.py --save expenses-<yyyy-mm>`. They land in
  `~/.agentaus-bridge/doc-hub/pages/expenses-<yyyy-mm>/`.
- **Ask** `agentaus_doc_hub` scope `pages` for "how was <merchant> categorised last time" or
  "which receipts were missing in November" before re-reading the expense tool; scope
  `reports` for PDF-extraction helpers' results.
- Ingest is slow. For anything saved this turn, read the local file; if Doc Hub says the
  dataset is not ready, use local tools.
- Merchants, dates and amounts are fine to save. Never save card or account numbers, tokens
  or portal passwords (`save_to_doc_hub.py` refuses card numbers and keys).

## Done when

- Every incomplete expense is filed and verified after reopening, or listed with the reason
  it is not.
- Every filed receipt's amount matches its expense, or the user approved the difference.
- Any email was sent only after confirmation, with the files checked by `file`.
- Temporary files you created are deleted.
