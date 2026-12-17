---
name: research
description: Answer a question that needs information from outside this machine - current facts, standards, vendors, prices, versions, documentation - and keep a source attached to every claim. Use when the answer is not in the repository, when a claim needs a citation, when asked to check what something is or what is current, or before putting a price, version or certification into a document. Keeps web-sourced and repository-sourced claims separate.
license: Apache-2.0
metadata:
  source: .claude/skills/research in the Agentaus bridge repository
  adapted-for: agentaus
---

# Bringing something back from outside, with its provenance intact

Two failures this prevents:

- **Answering from memory when the question was about now.** Prices, model names,
  versions, standards and company details go stale. A confident answer with no source is
  unfalsifiable: the reader cannot tell recall from research.
- **Blending.** Repository facts and web facts merged into one paragraph. Later someone
  asks "where did this come from" and there is no way back.

## When to use

- The answer is not in the repository or on this machine.
- A claim needs a citation, or will go into a document someone relies on.
- "What is the current version / price / standard for X?", "does vendor Y support Z?"
- Not for: a question the repository answers → `find-in-code` or `search-exhaustively` skill.

## Which tool

| Need | Tool | If that tool is not offered |
| --- | --- | --- |
| Search the web | `agentaus_web_search` | `WebSearch` |
| Read one known page | `WebFetch` | `Bash`: `curl -sL "<url>" \| head -200` |
| Find a page captured earlier | `agentaus_doc_hub` (scope `pages`) | search again with `agentaus_web_search` or `WebSearch` |

## Steps

1. **Decide where the answer lives before you search.** In the repository → `find-in-code`
   or `search-exhaustively`. Outside it → here. Both → do the local half first; it usually
   tells you what to ask the web.
2. **Search with the intent stated.** `agentaus_web_search` works best when the query says
   "web search", names the thing, and names the kind of answer wanted. Expect it to take
   longer than a local search.
   - Weak: `Acme Cloud`
   - Better: `web search for Acme Cloud's published security certifications and the date of each`
3. **Keep each claim with its origin as you go**, not afterwards; afterwards is when they merge:

| Claim | Source |
| --- | --- |
| Certified to ISO/IEC 27001 since 2023 | web - vendor's certifications page, `https://...` |
| Our API client retries 3 times | repository - `src/client.py:88` |
| Python 3.13 is the latest stable release | web - python.org downloads page |

4. **Open the primary source.** Call `WebFetch` on the page a search result points to and
   quote it. A vendor's own page beats a directory that copied it.
5. **Cross-check claims that will be relied on (no limit on this model).** There is no API
   or token limit on this model. For a fact going into a document, start one `Agent` helper
   (`subagent_type: "general-purpose"`) per claim, in one reply, each told to find an
   independent source and return the URL and the quoted sentence.
6. **Report the shape of the evidence.** "Found on the vendor's own site, not confirmed by
   an independent register" is part of the answer.
7. **Say when you found nothing.** "No public source found for X" is a real result, and
   often the important one.

## Using Doc Hub

- **Check first:** before searching the web, ask `agentaus_doc_hub` scope `pages` whether
  the topic was researched or captured before, and scope `reports` whether an earlier helper
  already found it. Re-check the date: an old capture of a current fact may be stale.
- **Save:** write research notes as Markdown - each claim, its quoted sentence, its URL and
  the date read - to `~/.agentaus-bridge/doc-hub/pages/research/<topic-slug>.md` (or under
  `$AGENTAUS_DOC_HUB_DIR/pages/`), with `install -m 600 notes.md "$dest"`. Save long fetched
  pages you quote from as their own file beside it. No secrets or personal data.
- **Helpers:** tell each helper to use `agentaus_doc_hub` for the big picture before reading pages one by one.
- **Not ready:** first ingest takes 20-40 minutes. Do not wait; the web tools answer now.

## If this → do that

- "Is library X still maintained?" → web search for its repository and release page; report the latest release date with its URL.
- "What does the standard say about Y?" → find the standard's official page; quote the clause and its number, not a blog's summary.
- A search returns only reseller or directory pages → say the primary source was not found, and label the claim as secondary.
- No web tool is offered → say the figure is from memory and may be stale.
- The question turns out to be answerable locally → stop and answer it locally.

## Rules

- Never present a web claim as a repository fact, or the reverse.
- Never state a current fact (price, version, certification, availability) from memory without searching.
- Do not repeat a search that already returned something. Re-read what came back.

## Done when

- Every claim in the answer carries its source: a URL for web claims, `path:line` for repository claims.
- Claims with no source found are listed as such.
