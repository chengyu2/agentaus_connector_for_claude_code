---
name: cited-fact-sheet
description: Build a source inventory and a fact sheet in which every fact carries a source file and an exact 8-40 word quote, flag reprinted press releases by text similarity, then check every quote mechanically against the saved source texts with bundled scripts. Use when asked for due diligence, notability or background research, a public-wiki draft, compliance or audit evidence, a claim-by-claim evidence pack, or to check that quotes and citations really say what is claimed.
license: Apache-2.0
metadata:
  source: original, written for the bridge from procedures in past evidence-gathering sessions
  adapted-for: agentaus
---

# Cited fact sheet: every fact with a source and a quote that matches

A fact sheet written from memory or from summaries attributes quotes to the wrong page, the
wrong speaker, or to words nobody wrote. In one measured run, 35 of 41 quotes matched their
source on the first check and 64 of 65 after each failure was fixed by hand. This skill
saves every source as text, ties each fact to an exact quote, and lets a script do the
checking.

**There is no API or token limit on this model.** Use parallel helpers to gather and save
sources, and run the quote verifier after every edit, not once at the end.

## When to use

- Due diligence, background or notability research on an organisation, product or person in a public role.
- A draft for a public wiki or directory that requires independent, reliable sources.
- Compliance or audit evidence: each requirement backed by a quoted document.
- Checking that a document's quotes and citations really say what it claims.
- Not for: a narrative report or market scan → `Skill` with `skill: "research-report"`.
- Not for: one quick sourced answer → `Skill` with `skill: "research"`.

## Files and Doc Hub

Work in one folder per subject, inside the Doc Hub pages folder so later turns and helpers
can search it:

```text
~/.agentaus-bridge/doc-hub/pages/fact-sheets/<slug>/      ($AGENTAUS_DOC_HUB_DIR/pages/... if set)
├── inventory.md        one row per source (step 3)
├── sources/NN-<outlet>.md   full text of each source, one file each
├── facts.md            the fact sheet (step 6)
└── verify.txt          the latest verifier output
```

- `<slug>` is the subject in lower-case-with-hyphens. Files are mode `0600`; `scripts/save_source.py` does this for you.
- Never save passwords, keys, account or card numbers, home addresses or private contact details, even when a source shows them.
- Ask `agentaus_doc_hub` scope `pages` "what is saved about `<subject>`?" before searching the web: an earlier session may already hold sources. Check their `Fetched:` dates.
- Ingest takes many minutes. For files saved this turn use `Read`, `Grep` and the scripts; Doc Hub serves later turns and helpers. If it says a dataset is not ready, use local tools.
- Tell every helper to query `agentaus_doc_hub` (scope `pages`, then `reports`) before reading files one by one.

## Steps

1. Write the scope: the subject, what the fact sheet is for (due diligence, wiki draft, compliance), and the standard it must meet (for a public wiki: independent, reliable, significant coverage).
2. Find sources. In **one turn**, start 2-4 `Agent` helpers (`subagent_type: "general-purpose"`), one per angle: the subject's own pages; news and trade press; official registers and filings; academic or book sources. Each returns URLs only, with outlet, byline and date.
3. Write `inventory.md`:

```markdown
| # | File | URL | Outlet | Byline | Date | Independent of subject? | Depth | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 03 | sources/03-trade-news.md | https://... | Trade News | staff writer | 2026-03-02 | yes | feature, 900 words | |
| 04 | sources/04-wire.md | https://... | Wire service | none | 2026-03-01 | no - reprint | 400 words | 0.83 vs 01 |
```

   Depth is one of: passing mention, short item, feature, in-depth profile.
4. Save each source's full text with `Bash`:

```bash
python3 <skill dir>/scripts/save_source.py "<url>" --topic fact-sheets/<slug> --name 03-trade-news
```

   - Exit `3` (under 150 words) → the page renders with JavaScript; capture it with `Skill` `chrome-cdp-dom` and `page_map.py`, then save the text to `sources/` with `Write`.
   - Exit `4` (a PDF or office file) → `Skill` with `skill: "read-documents"`, then `Write` the text to `sources/NN-<name>.md` with `URL:` and `Fetched:` lines on top.
   - Do not save `WebFetch` output as a source: it is a model's summary, not the page's words, and quotes checked against it prove nothing.
5. Flag reprints: run `python3 <skill dir>/scripts/near_duplicates.py <folder>/sources`. Any pair at 0.7 or above is one source, not two; mark the later one "reprint of NN" and independence "no". Run it with `--against sources/01-<subject-press-release>.md` when the subject published a press release.
6. Write `facts.md`, one fact per item, in exactly this shape:

```markdown
## Facts

- F1. The company was founded in 2015.
  source: 03-trade-news.md
  quote: "the firm, founded in 2015 by two former engineers, now employs about forty people"

- F2. The company says its product is used in 30 countries. [CLAIM]
  source: 01-company-about.md
  quote: "today our platform is trusted by customers in more than 30 countries"

## Conflicts

- Founding year: 03-trade-news.md says 2015; 05-register.md says 2016 (incorporation). Both kept; register is primary for incorporation date.
```

   - One sentence per fact. One fact per item.
   - `quote:` is copied exactly from the saved source file, 8-40 words, enough to prove the fact on its own.
   - Mark with `[CLAIM]` every fact whose only support is the subject's own statement (its site, its press release, its staff quoted).
   - When sources disagree, keep both facts and add a line under `## Conflicts`; never pick one silently.
7. Run the verifier and save its output:

```bash
python3 <skill dir>/scripts/verify_quotes.py <folder>/facts.md <folder>/sources | tee <folder>/verify.txt
```

8. Fix every `FAIL` by hand, one at a time: open the source at the closest passage the verifier printed, copy the real words, or correct the `source:` when it says "found instead in". Never edit a source file to make a quote match.
9. Re-run step 7 until every quote passes, or list each remaining failure with why under `## Unverified`.
10. Read the policy pages that govern the output live this session (the wiki's notability and conflict-of-interest rules, the compliance standard's clause), and quote them; rules change and memory of them is stale.
11. Deliver: the counts (`N/M quotes matched`), the inventory, the facts, the conflicts, and the folder path.

## Traps

- **Wrong speaker.** A quote inside an article may be the journalist, the subject, or a third party. Before marking a fact independent, check who said the quoted words; the subject quoted in a newspaper is still a `[CLAIM]`.
- **Curly quotes and dashes.** Sources use `’ “ ” – —`; the verifier normalises them. If you match by hand, normalise first, or a true quote looks false.
- **Reader comments.** Comments under an article are not the article. `save_source.py` drops elements marked as comments; check by hand when a quote sounds like an opinion.
- **The subject's own pages go stale.** An about page may list an old head count or office. Prefer a dated independent source and note the difference under Conflicts.
- **Reprinted press releases.** A news site running the press release word for word (one measured at 83% identical to the company's own post) is the company speaking, not independent coverage.
- **Public-wiki forms.** Follow the hints and field rules printed on the submission form itself; they override general advice.
- **Paid work and AI.** For paid work on a public wiki, disclose the paid relationship and the use of AI as the wiki requires. Prepare the fact sheet and sources only: never write the article prose for a paid client.

## If this → do that

- Verifier says `FAIL ... found instead in 07-x.md` → the fact cites the wrong file; change `source:` to `07-x.md`.
- Verifier says `FAIL ... not in the cited source` and the closest passage differs by a word → copy the source's exact words into `quote:`.
- Verifier says `MISSING` → the fact has no `source:` or no `quote:`; add it or delete the fact.
- `WARN quote is 5 words` → extend it to a full clause that proves the fact on its own.
- Only the subject's own pages support a fact → keep it, marked `[CLAIM]`, and say so in the delivery.
- Two outlets with near-identical text → `near_duplicates.py` will show it; count them once.
- A source is behind a login the user has → `Skill` with `skill: "browser-download"` or `chrome-cdp-dom`; never ask for the password.

## Done when

- `inventory.md`, `facts.md`, `verify.txt` and one file per source exist in the subject's folder.
- `verify.txt` ends `N/N quotes matched`, or every failure is listed under `## Unverified` with a reason.
- Every subject-sourced fact is marked `[CLAIM]`; every reprint is marked in the inventory.
- Every policy the output must meet was read live this session and is quoted with its URL.

## Scripts

All are standard-library Python 3; run them with `Bash`, no need to read them first.

- `scripts/save_source.py URL_OR_FILE --topic fact-sheets/<slug> --name NN-outlet` - save a page's verbatim readable text (no nav, comments or scripts) as Markdown in the Doc Hub pages folder; exit 3 means too short (JavaScript page), 4 means not HTML.
- `scripts/near_duplicates.py SOURCES_DIR [--threshold 0.5] [--against FILE]` - pairwise word-sequence similarity; 0.7 or more is marked LIKELY REPRINT.
- `scripts/verify_quotes.py FACTS.md SOURCES_DIR [--json]` - normalised exact-substring check of every quote against its cited file; prints PASS, FAIL with the closest passage, or MISSING per quote and `N/M quotes matched`; exit 1 if any fail.
