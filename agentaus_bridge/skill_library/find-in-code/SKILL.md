---
name: find-in-code
description: Locate something in a codebase or document tree - where a behaviour lives, what handles a case, why a value is set - and answer with path and line. Use when asked "where is", "how does this work", "which file does X", "what handles", or before answering any question whose answer is a location. Chooses the right search tool for the question and reads the passage before quoting it.
license: Apache-2.0
metadata:
  source: .claude/skills/find-in-code in the Agentaus bridge repository
  adapted-for: agentaus
---

# Finding something, and being able to quote it afterwards

A regex only finds text you can already spell. "Where do we cap concurrent calls?" is
answered by `asyncio.Semaphore(6)`, which shares no word with the question. This skill
picks the tool by the shape of the question, then reads before quoting.

## When to use

- Locating **one** thing: a behaviour, a handler, a setting, a definition.
- Not for: "all", "every", "the whole repo" → use the `search-exhaustively` skill. This one stops early by design.
- Not for: a finding that will drive an expensive change → use the `investigate` skill.
- Not for: anything outside the repository → use the `research` skill.

## Pick the tool by the question

| Question shape | Tool | If that tool is not offered |
| --- | --- | --- |
| Where a behaviour lives, why a value is set | `agentaus_search` (reads by meaning) | `Grep` for 2-3 likely names, then `Read` the hits |
| How X works across the whole codebase (the big picture) | `agentaus_doc_hub` (indexed codebases only) | `agentaus_search`, or `Grep` + `Read` the entry point |
| An exact string you can spell: a function name, an error message | `Grep` | `Bash`: `grep -rn "<string>" <root> \| head -50` |
| A filename you know or can pattern | `Glob` | `Bash`: `find <root> -name "<pattern>" \| head -50` |
| Being wrong would be expensive | parallel passes, see `investigate` | - |

- `agentaus_doc_hub` scope `code` covers the current repository (indexed automatically); scope `pages` covers saved documents and web captures; scope `reports` covers what earlier helpers found ("did a helper already locate the retry logic?").
- It says when a dataset is not ready yet (a fresh repository takes 20-40 minutes once). Do not wait: fall back to `agentaus_search`, `Grep` and `Read`.
- Use Doc Hub to pick where to look, then read the file: a Doc Hub answer is a lead, not a citation.
- `Bash` is for running things: tests, builds, git. A bare `find`, `ls -R` or `grep -r` over a large tree overflows the turn and leaves you answering from a truncated preview. Always add `| head`.

## Steps

1. **Search once**, in plain language, with the absolute repository path.
2. **Read before you quote.** Call `agentaus_zoom` on the citation (or `Read` the file at
   that line). A search hit proves a fact is there; it is not enough to paraphrase
   accurately or to see what it depends on.
3. **Answer with locations**: `path:line` or `path:symbol`. A location can be checked; a description cannot.
4. **If you found nothing, say so.** "No evidence found in X" is a real answer. An invented location is worse than an absent one.

## If this → do that

- "Where do we retry failed uploads?" → `agentaus_search` "retry failed upload" on the repo root → `agentaus_zoom` the top hit → answer `src/upload.py:142`.
- "What raises `QuotaExceeded`?" → `Grep` `QuotaExceeded` → `Read` the raising line.
- "Which file defines the CLI?" → `Glob` `**/cli*.py` or `**/__main__.py` → `Read` it.
- "How does auth work end to end?" → `agentaus_doc_hub` on the codebase; if not indexed, `agentaus_search` "authentication flow", then `Read` the entry point.
- `agentaus_search` not offered → `Grep` with 2-3 synonyms (`retry|backoff|attempt`) and `Read` each distinct file hit.

## Rules

- Do not run the same search twice. Re-read the result you already have.
- Do not call a tool that was not offered. If you need one that does not exist, say what is missing.
- Do not list directories to get your bearings when you were given a path. Use the path.
- One search, then at most two reads, then answer. This bound applies to finding **one** thing only.

## Done when

- The answer cites `path:line` for each location, and you read each cited passage; or it says plainly that nothing was found and where you looked.
