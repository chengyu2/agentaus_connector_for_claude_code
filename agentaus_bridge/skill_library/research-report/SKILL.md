---
name: research-report
description: Research a topic across many sources with parallel helpers, build a claims table with a source and date for every claim, and write a cited narrative report - comparisons, market or vendor scans, literature reviews, history and trends - after a verification pass that re-opens each load-bearing source. Use when asked to research, compare options, survey a market or field, review studies or literature, or write a report or briefing that needs several sources. For a quick sourced answer to one question, use research instead.
license: Apache-2.0
metadata:
  source: original, written for the bridge from procedures in past research sessions
  adapted-for: agentaus
---

# Research report: many sources, one cited narrative

Without a procedure, a long report is written from the first three search results and from
memory, and every paragraph sounds equally sure. This skill splits the topic into
sub-questions, researches them in parallel, writes only from a table of sourced claims, and
re-opens the sources before delivery.

**There is no API or token limit on this model.** Start one helper per sub-question in
parallel, run the gap-filling round, and always run the verification pass. Spending more
calls is the right trade here; an uncited or wrong claim is not.

## When to use

- "Research X", "compare A, B and C", "what are the options for", "survey the market for".
- A literature or study review, a history of a field, a trends briefing, a vendor scan.
- Any report the user will forward or rely on, built from more than two sources.
- Not for: one question with one answer ("what is the current version of X") → call `Skill` with `skill: "research"`.
- Not for: a claim-by-claim evidence pack with verbatim quotes (due diligence, notability, compliance) → call `Skill` with `skill: "cited-fact-sheet"`.
- Not for: how an API behaves in practice → call `Skill` with `skill: "live-api-probe"`.

## Tools

| Need | Tool |
| --- | --- |
| Find sources | `agentaus_web_search`, `WebSearch` |
| Read a page | `WebFetch`; for a page that needs JavaScript, `Skill` with `skill: "chrome-cdp-dom"` and its `page_map.py` |
| Parallel research | `Agent`, several calls in **one turn** |
| Facts already in this repository | `agentaus_doc_hub` scope `code`, then `Read` / `Grep` |
| Pages, notes and helper findings from earlier turns | `agentaus_doc_hub` scope `pages` and `reports` |
| Save sources and notes | `Write` into the Doc Hub pages folder (below) |

## Using Doc Hub

- **Save** under `~/.agentaus-bridge/doc-hub/pages/research/<slug>/` (or `$AGENTAUS_DOC_HUB_DIR/pages/research/<slug>/`), where `<slug>` is the topic in lower-case-with-hyphens:
  - `sources/<nn>-<site>.md` - the readable text of each source a claim rests on, headed by its URL, title, date and the date you read it.
  - `claims.md` - the claims table (step 7).
  - `report.md` - the delivered report.
- Create files with mode `0600` (`Bash`: `umask 077` before writing). Never save passwords, keys, account or card numbers.
- **Before step 3**, ask `agentaus_doc_hub` scope `pages` and scope `reports` "what do we already have on `<topic>`?" An earlier session may have saved sources; reuse them and note their capture dates.
- **Ingest is slow** (many minutes the first time). For files you saved this turn, use `Read` and `Grep` now; Doc Hub serves later turns, helpers and sessions. If the tool says a dataset is not ready, use local tools and carry on.
- In every helper brief, tell the helper to query `agentaus_doc_hub` for the big picture before reading files one by one.

## Steps

### Scope

1. If the request leaves the decision unclear (who it is for, which options, which region, what time window), ask **one** round of at most three questions, then stop asking. If the user already said not to ask, or you are a helper, write your assumptions instead.
2. Write a scope block: the question in one sentence, the audience, the time window, what is out of scope.
3. Write 3-6 sub-questions that together answer the question. Give each a distinct angle so helpers do not search the same pages:
   - official sources (vendor docs, standards, regulators, primary papers);
   - independent analysis (reviews, benchmarks, academic or trade press);
   - practitioners (case studies, issue trackers, forums), labelled as such;
   - numbers (prices, market sizes, dates), each needing a dated primary source;
   - history and change over time;
   - the repository or the user's own files, when the question touches them.
4. Call `TodoWrite` (or keep the list in your reply text if it is not on your tool list)
   with one item per sub-question plus: claims table, gap round, writer, verification, delivery.

### Gather in parallel

5. In **one turn**, make one `Agent` call per sub-question with `subagent_type: "general-purpose"`. Use the brief in "Helper brief" below.
6. When they return, discard any claim with no URL. Check every URL a helper gave opens to a real page before trusting it (helpers can invent plausible URLs).

### Claims table

7. Merge the returns into one table and `Write` it to `claims.md`:

```markdown
| # | Claim (one sentence) | Source URL | Primary or secondary | Source date | Read on | Sub-question |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | Vendor A's standard plan lists 10 seats | https://example.com/pricing | primary | 2026-11 | 2026-12-17 | Q2 |
```

8. Keep two sections: **Repository facts** (cite `path:line`) and **Web facts** (cite URL). Never merge them in one row.
9. Mark conflicts: when two rows disagree on the same fact, give both the same `conflict-N` tag in a final column.

### Gap round

10. List sub-questions that came back with fewer than three independent sources, and every `conflict-N`.
11. In **one turn**, start one `Agent` per gap with a narrow brief: the exact conflict or missing fact, and the sources already found (so it looks elsewhere).
12. Add the new rows. Run one gap round only; anything still thin goes into the report's Gaps section.

### Write

13. Start a separate writer helper (`Agent`, `subagent_type: "general-purpose"`) with: the scope block, the full claims table, the report template below, and these rules:
    - every paragraph cites at least one claim number and its URL;
    - no sentence states a fact that is not in the table;
    - a conflict is reported as a disagreement, with both sources, never resolved by picking one silently;
    - secondary sources are named as such ("according to a trade article ...").
14. Read the draft. Any sentence with no citation → find its claim row or delete it.

### Verify

15. List the load-bearing claims: every number, date, price, ranking, quotation and any claim the conclusion depends on.
16. Re-open each one's source live (`WebFetch`, or `page_map.py` for JS-rendered pages) and confirm the page still says it. Split the list across parallel `Agent` helpers when it has more than ten items.
17. Unconfirmed → delete the claim, or move it to Gaps with "could not confirm on `<date>`". Changed since the helper read it → use the current value and note the change.

### Deliver

18. `Write` `report.md` in the template below, and give the user the executive summary in the chat with the file path.

## Report template

```markdown
# [Title: the question answered]

Prepared [date]. Scope: [one line]. Sources read: [n] ([n] primary).

## Executive summary
- [3-6 bullets: the answer, each with a citation like [3]]

## Findings
### [Sub-question 1 as a heading]
[Paragraphs, each citing claim numbers: "... ten seats [3]."]

## Where sources disagree
- [Fact]: [source A] says X [5]; [source B] says Y [9]. [Which is newer or primary.]

## Gaps and limits
- [What could not be confirmed, and why]

## Sources
[3] [Title], [publisher], [date]. [URL] (primary, read [date])
```

## Helper brief

```text
## Task
Research one sub-question for a report on: <topic>.
Sub-question: <sub-question>
Angle: <angle> - stay on this angle; other helpers cover the others.

## Rules
- There is no API or token limit: search widely, open every promising page.
- First ask agentaus_doc_hub (scope pages, then reports) what is already saved on this topic.
- Read pricing, policy and terms pages live with WebFetch; never answer them from memory.
- If WebFetch or curl returns an empty shell or only scripts, the page needs JavaScript:
  load Skill chrome-cdp-dom and use its page_map.py.
- Save the readable text of each source you rely on to
  ~/.agentaus-bridge/doc-hub/pages/research/<slug>/sources/<nn>-<site>.md (mode 0600),
  headed by URL, title, source date and today's date.

## Output format
A Markdown table: claim (one sentence) | URL | primary or secondary | source date | quote
(at most 25 words, copied exactly). Then a list of what you looked for and did not find.
No claim without a URL.
```

## If this → do that

- `WebFetch` returns a near-empty page, a cookie wall or only `<script>` tags → the page is rendered by JavaScript; use `chrome-cdp-dom`'s `page_map.py`, never guess the content.
- The answer is a price, a policy, a limit or terms of service → read the page live this session, quote it, and give the date read. Memory of these goes stale.
- Two sources give different numbers → keep both in the table with a `conflict-N` tag; report both, saying which is primary and which is newer.
- Only one source supports a load-bearing claim → say "single source" next to it in the report.
- A helper returns claims with no URLs → re-brief it once; if it still cannot, drop the claims.
- The user's own files hold part of the answer → cite them as `path:line` in the Repository facts section, separately from web facts.
- A source is a reprint of a press release → count it as the company's own claim, not independent support.
- The topic is broad and the user asked for "a quick overview" → use `research` instead and offer the full report.

## Done when

- `claims.md` and `report.md` exist under the research folder.
- Every paragraph in the report cites at least one numbered source, and every number in it is in `claims.md`.
- Every load-bearing claim was re-opened in the verification pass, and the unconfirmed ones are deleted or listed under Gaps.
- The report has the sections: Executive summary, Findings, Where sources disagree, Gaps and limits, Sources.
