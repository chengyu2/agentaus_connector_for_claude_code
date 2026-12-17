---
name: website-copy-audit
description: Walk every page of a website in background browser tabs and produce a numbered changelist (URL, old sentence, new sentence) against legal, compliance or reviewer advice, with each page's text saved to Doc Hub, helpers analysing page batches in parallel, and every quoted sentence checked against the live text. Use when asked to check, audit or review a website against advice, feedback, a style guide or compliance rules, or to list the wording changes a site needs.
license: Apache-2.0
metadata:
  adapted-for: agentaus
  source: user's Claude Code sessions (procedures mined 17 Dec 2026)
---

# Audit a website's wording against advice, page by page

The usual failure is a confident changelist built from three pages and a memory of the rest:
sentences quoted that are not on the site, pages never opened, advice points silently
skipped. A second failure is the method: `curl` of a JavaScript-rendered site returns an
empty shell, and the user stopped `WebFetch` and Safari jumping to the front. This procedure
captures every page in a background tab, analyses them in parallel, and checks every quote.

There is no API or token limit on this model. Capture every page, give each batch its own
helper, and run the quote check on every row.

## When to use

- "Check our website against the lawyer's advice", "go through the site with this feedback",
  "what needs to change on the site for compliance", "apply the style guide to the website".
- The output is a list of wording changes, not edits to a repository. To then edit the
  site's source files, use the `content-modification` skill if it is available.
- Not for: one page → read it directly with `safari-web-app-automation`. Downloading files →
  `browser-download`.

## Rules

- **Background tabs only.** Open pages with `sjs.sh --open` and close them after reading. Never
  `open -a Safari`, never bring Safari to the front.
- **Do not use `WebFetch` or `WebSearch` for the site's pages**, and do not trust `curl` for
  page text: a JavaScript-rendered page returns an empty shell. `curl` is fine for
  `robots.txt` and `sitemap.xml`.
- **Quote, never paraphrase.** Every "old sentence" is copied verbatim from the captured text.
- **Every advice point gets an outcome**: at least one change, or "no change needed" with the
  number of pages checked.
- **Read only.** Do not log in, submit forms or click anything that changes state.

## Steps

The scripts named below are in `safari-web-app-automation/scripts/`, next to this skill's
directory in the library (`<web>` below). This skill has none of its own.

### 1. Number the advice

1. Read the advice (memo, email, review comments, style guide). Use `read-documents` for
   `.docx` or `.pdf`.
2. Split it into points `A1`, `A2`, ... One point = one rule you can check a sentence against.
3. Save the numbered list as `advice.md` in a work folder, and to Doc Hub (see "Using Doc Hub").
4. If a point is ambiguous → write your reading of it next to it, and say so in the report.

### 2. List every page

1. Fetch the sitemap: `curl -sL https://<site>/robots.txt` (look for `Sitemap:` lines), then
   `curl -sL https://<site>/sitemap.xml`. Follow sitemap index files to their child sitemaps.
2. Open the home page in a background tab and collect the navigation and footer links with
   this page script (save it as `/tmp/links.js`):

```javascript
var here = location.origin;
var seen = {};
document.querySelectorAll("a[href]").forEach(function (a) {
  var u = new URL(a.getAttribute("href"), location.href);
  if (u.origin !== here || /\.(pdf|jpg|png|zip)$/i.test(u.pathname)) return;
  seen[u.origin + u.pathname.replace(/\/$/, "") ] = true;
});
return Object.keys(seen).sort();
```

3. Merge both lists, drop fragments and query strings, de-duplicate, and write `pages.txt`,
   one URL per line. Linked PDFs (terms, disclosures) go on a separate list: download and
   read them too if the advice covers documents.
4. Show the user the page count and ask whether any section is out of scope, when there are
   more than about 50 pages.

### 3. Capture every page

Save this page script as `/tmp/page_text.js`. It waits until the text stops changing, so
JavaScript-rendered pages are complete:

```javascript
return new Promise(function (resolve) {
  var last = -1, stable = 0, start = Date.now();
  (function check() {
    var len = document.body ? document.body.innerText.length : 0;
    stable = len === last ? stable + 1 : 0;
    last = len;
    if ((stable >= 3 && len > 0) || Date.now() - start > 15000) resolve(document.body.innerText);
    else setTimeout(check, 400);
  })();
});
```

For each URL in `pages.txt`, one at a time:

1. `final=$(bash <web>/sjs.sh --open "<url>")`
2. `bash <web>/sjs.sh --raw "$final" /tmp/page_text.js > "pages/<n>.txt"`
3. `python3 <web>/save_to_doc_hub.py --topic site-audit-<host> --title "<path>" --url "$final" "pages/<n>.txt"`
4. `bash <web>/sjs.sh --close "$final"`
5. Add a line to `captured.tsv`: number, URL, final URL, character count.

- If this: a page's text is under about 200 characters → do that: open it again once; if it
  is still short, mark it "empty or blocked" and report it.
- If this: the final URL is a different page (a redirect) → do that: record both; do not
  capture the same final URL twice.
- If this: calls start failing with `-1712` → a dialog is open in a tab; stop and ask the
  user (see `safari-web-app-automation`).
- Captures stay sequential: all tabs share one Safari, and one page at a time keeps tab
  matching unambiguous.

Check before moving on: the number of lines in `captured.tsv` equals the number of URLs in
`pages.txt`.

### 4. Analyse in parallel

1. Split the captured pages into batches of about 5 pages.
2. In **one** message, start one `Agent` helper per batch, with this brief:

```text
## Task
Check the pages below against the numbered advice and list every sentence that must change.
There is no API or token limit: read every page in full. Ask agentaus_doc_hub (scope pages)
for the advice and related pages first, then read your page files.

## Inputs
- Advice: [path to advice.md]
- Pages (text files, one per page, URL in captured.tsv): [paths]

## Rules
- Quote the old sentence exactly as it appears in the page file, character for character.
- One row per sentence and advice point. A sentence breaking two points gets two rows.
- The new sentence changes only what the advice requires; keep the rest of the wording.
- Do not invent facts in new sentences; write [CHECK: ...] where a fact is needed.
- For each advice point, also report "no issue on these pages" when that is the result.

## Output format
JSON lines, one per row:
{"url": "...", "advice": "A3", "old": "...", "new": "...", "why": "..."}
then one line per advice point with no rows: {"advice": "A5", "none": true}
```

3. Write each helper's rows into `rows.jsonl`.

### 5. Check every quote

Run this; it must print nothing. Any row it prints is fixed (re-quoted from the page file)
or dropped:

```bash
python3 - rows.jsonl captured.tsv <<'PY'
import json, sys
pages = {}
for line in open(sys.argv[2], encoding="utf-8"):
    n, url, final, _ = line.rstrip("\n").split("\t")
    text = " ".join(open(f"pages/{n}.txt", encoding="utf-8").read().split())
    pages[url] = pages[final] = text
for i, line in enumerate(open(sys.argv[1], encoding="utf-8"), 1):
    row = json.loads(line)
    if row.get("none"):
        continue
    if " ".join(row["old"].split()) not in pages.get(row["url"], ""):
        print(f"row {i}: not found verbatim on {row['url']}: {row['old'][:80]}")
PY
```

Then check coverage: every advice point `A1`...`An` has at least one row or a `none` line
from every batch.

### 6. Write the changelist

1. Sort rows by page (in `pages.txt` order), then by position on the page.
2. Number them and write the table:

```markdown
| # | URL | Advice | Old sentence | New sentence |
| --- | --- | --- | --- | --- |
| 1 | /about | A2 | We guarantee the best returns. | We aim for strong returns; past performance is not a guarantee. |
```

3. Below it: advice points with no changes and how many pages were checked; pages that were
   empty or blocked; any ambiguous advice and how you read it.
4. Save the changelist as a file the user named (or `changelist.md`), and to Doc Hub.

## If this → do that

| Situation | Do |
| --- | --- |
| No sitemap | Crawl the navigation: run `/tmp/links.js` on every captured page and add new same-site URLs until no new ones appear |
| The site needs a login | Capture only what the user's signed-in tab can see; never log in yourself |
| Same sentence on many pages (footer, banner) | One row, with "all pages" or the list of URLs |
| Advice conflicts with other advice | Do not choose; list both with the sentence and ask |
| The user asks for edits to the site's source | Hand over the changelist, then edit with `content-modification` |

## Using Doc Hub

- **Save** each page's text with `save_to_doc_hub.py --topic site-audit-<host>` (step 3); the
  numbered advice and the final changelist go under the same topic. Files land in
  `~/.agentaus-bridge/doc-hub/pages/site-audit-<host>/`.
- **Ask** `agentaus_doc_hub` scope `pages` for questions across the whole site ("which pages
  mention guarantees", "where is the complaints process described") and to answer the user's
  follow-ups in a later session without re-capturing; scope `reports` for what earlier
  helpers found.
- Ingest takes many minutes. During this run, helpers read the local page files; tell them to
  try Doc Hub first and fall back to the files when it is not ready.

## Done when

- `captured.tsv` has one line per URL in `pages.txt`, and short or blocked pages are listed.
- The quote check prints nothing.
- Every advice point has rows or a "no change needed" line.
- The numbered changelist is saved and its path reported; every tab you opened is closed.
