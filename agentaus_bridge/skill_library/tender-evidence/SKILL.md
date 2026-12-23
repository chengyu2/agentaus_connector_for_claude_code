---
name: tender-evidence
description: Attach verbatim, cited evidence from past submissions and collateral to the claims in a new tender, RFP, RFQ, REOI, EOI, grant application or security or supplier questionnaire response, row by row, without inventing support. Use when asked to strengthen, beef up, review, evidence, fact-check or fill gaps in a tender, RFP, REOI, grant or questionnaire response against previous responses, case studies, certificates or other collateral.
license: Apache-2.0
metadata:
  source: .claude/skills/tender-evidence in the Agentaus bridge repository
  adapted-for: agentaus
---

# Evidencing a draft response against past responses

The draft is the spine. Its claims stay as written; you find **evidence for what it already
says**. You do not rewrite it to resemble a past response, and you do not import a past
response's content because it sounds good.

A past response to a similar request overlaps only partly. On one real pairing, a past
response to a national agency was matched against a draft for a local-government buyer:
the overlap was real in hosting, integration and security, and absent in the buyer's
domain workflows and governance. 22 of 43 rows honestly had no supporting evidence. That
was the correct result.

## When to use

- "Strengthen / evidence / fact-check this tender, RFP, REOI, grant application or questionnaire response."
- "Use our previous submissions to back up this draft."
- Not for: writing a response from scratch with no draft → draft it first, then use this skill.
- Not for: reading one document's table → `read-documents` skill.

## Steps

1. **Call `TodoWrite`** (or keep the list in your reply text if it is not on your tool
   list) with one item per section of the draft, plus "Extract" and "Report".
2. **Extract each table with its cells intact.** On bridge turns `agentaus_search` and
   `agentaus_zoom` already read `.docx` and `.pdf` with one row per line. Otherwise convert:

```bash
mkdir -p /tmp/tender-out && soffice --headless --convert-to html --outdir /tmp/tender-out "/path/to/draft.docx"
```

   Parse `<tr>`/`<td>`. Requirement and response often share one cell, split by a label
   such as "Response:" rather than by markup. Never flatten the XML with a regex: on one
   43-row table that lost 2,695 characters across 12 rows and hid the compliance column.
3. **Confirm the extraction.** Count the rows and compare with the document. Name any row
   with no substantive answer: a cross-reference such as "see Q20 in Section 6" is not an
   answer, and a mandatory row with only a cross-reference is worth flagging to a human.
4. **Save the extracted text to Doc Hub** (see "Using Doc Hub"): the draft and each past
   response, one Markdown file each.
5. **Work in small batches**: three or four rows per batch, grouped by section so one search
   serves the whole batch. A single turn asked for nine rows delivered one.
6. **Search the reference corpus once per batch** with `agentaus_search` on the folder of
   past responses and collateral, then `agentaus_zoom` each citation you intend to quote.
   If `agentaus_search` is not offered, `Grep` the converted text for the batch's key terms and `Read` each hit.
7. **Fan out sections to helpers (no limit on this model).** There is no API or token limit
   on this model. For a long response, in one reply start one `Agent` helper per section
   (`subagent_type: "general-purpose"`). Brief each with: the section's rows verbatim, the
   reference folder's absolute path, the output template below, the rules below, and
   "use `agentaus_doc_hub` scope `pages` for the big picture first, then quote only text you
   read with `agentaus_zoom` or `Read`".
8. **Check every helper's quotes yourself**: `agentaus_zoom` or `Read` each cited line; drop
   any quote not found verbatim, and set that row to "no evidence found".
9. **Emit one block per row, in the draft's own order**, using the template.
10. **Report the count** of rows with no evidence. That number is the useful finding, not a failure.

## Output template

```text
### [row ref]
**Evidence:** "[verbatim quote]" ([file]:[line] or [file] [page N])   or exactly: no evidence found
**Suggested addition:** [ONE sentence to append to the draft, carrying only what the quote supports]   or exactly: nothing to add
**Buyer fit:** [one line: does this evidence suit THIS buyer, or read as padding from a different one?]
```

## Using Doc Hub

- **Save:** write each converted document as Markdown to
  `~/.agentaus-bridge/doc-hub/pages/tender-evidence/<draft-slug>/<file-slug>.md`
  (or under `$AGENTAUS_DOC_HUB_DIR/pages/`), with the source path on the first line and
  rows kept one per line. Use mode 0600: `install -m 600 /tmp/tender-out/draft.md "$dest"`.
  Never save passwords, bank or card numbers, or keys.
- **Query:** `agentaus_doc_hub` with scope `pages` for big-picture questions ("which past
  responses cover data sovereignty?"); scope `reports` to find what earlier helpers already
  evidenced; scope `all` when unsure.
- **Not ready:** first ingest takes 20-40 minutes. Do not wait. Work from `agentaus_search`,
  `Grep` and `Read` on the local files now; Doc Hub serves later batches, sessions and helpers.

## If this → do that

- A row claims "ISO 27001 certified" and the corpus has the certificate → quote the certificate's scope line with its page; suggest nothing beyond what it says.
- A row claims a certification and nothing in the corpus shows it → "no evidence found" / "nothing to add", even if you believe the claim is true.
- The best quote is from a past response to a different kind of buyer → use it only if the fact is buyer-neutral (hosting, security); mark Buyer fit "padding" otherwise.
- The only support is a public web page → label it "web, not a submitted response" and expect it to be verified.

## Rules

- **No evidence means nothing to add.** If Evidence is "no evidence found", Suggested addition
  must be exactly "nothing to add". This is the rule that gets broken: one run proposed four
  rows asserting real certifications with no quote behind them. Real certifications,
  invented support, which reads as verified.
- Never replace a buyer-specific claim with one written for a different buyer.
- Quote verbatim and cite file and line, or file and page. A paraphrase cannot be checked.
- A web citation is weaker than a submitted response; label it.

## Done when

- Every row of the draft has a block, in order, and every quote was re-read verbatim.
- The reply states how many rows had evidence and how many had none.
