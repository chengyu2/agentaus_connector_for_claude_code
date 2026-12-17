---
name: search-exhaustively
description: Cover every part of a large body of files patiently, instead of answering from the first two that matched - tracking what was read and searching in rounds from different angles until two rounds find nothing new. Use when the question says "all", "every", "each", "the whole repo", "across the documents", "comprehensive" or "complete list", or when a wrong answer would come from having stopped too early.
license: Apache-2.0
metadata:
  source: .claude/skills/search-exhaustively in the Agentaus bridge repository
  adapted-for: agentaus
---

# Covering the ground, not sampling it

Asked to go through a whole repository of hundreds of documents, the answer came back
built on one or two files: not wrong about those files, simply blind to the rest. A first
hit feels like an answer, so the stopping condition becomes "I have something to say"
rather than "there is nothing left to find". For a question about one thing that is fine.
For a question about **all** things it is the whole bug.

## When to use

- The question says "all", "every", "each", "the whole repo", "across the documents", "comprehensive".
- Not for: locating **one** thing → `find-in-code` skill, which stops early on purpose.
- Not for: just taking inventory of a tree → `repo-survey` skill.
- Not for: deciding something expensive on what you find → `investigate` skill.

## Steps

1. **Write down the ground before you search it.** Call `agentaus_inventory` on the root
   and name the total: "41 Markdown, 48 PDF, 12 docx". You cannot know you have finished
   if you never knew what "all" was.
2. **If `agentaus_inventory` is not offered**, count with bounded `Bash` commands:

```bash
find "/path/to/root" -type f -not -path '*/.git/*' | wc -l
find "/path/to/root" -type f -not -path '*/.git/*' | sed 's/.*\.//' | tr 'A-Z' 'a-z' | sort | uniq -c | sort -rn | head -20
```

3. **Do not open with a search.** Search asks each excerpt whether it answers your question,
   and no single excerpt answers a question about a whole corpus. Measured: two searches
   over a 312-file folder took 183 s and 52 s and returned 116 and 130 characters; the
   inventory listed all 512 files in 0.01 s.
4. **Search in rounds, changing the angle each round.** One phrasing finds one neighbourhood:
   - by **what it does**: "how the retry budget is decided"
   - by **what it is called**: "backoff, retry, attempt, ceiling"
   - by **who uses it**: "callers that give up after a failure"
   - by **when it happens**: "what runs after a 429"
   Use `agentaus_search` for meaning and `Grep` (`output_mode: "files_with_matches"`) for names.
5. **Keep a covered list.** After each round, write down the files you actually read, not
   the files that matched. This ledger tells you whether you are progressing or circling.
6. **Split the ground across helpers (no limit on this model).** There is no API or token
   limit on this model. For a large corpus, in one reply start one `Agent` helper per folder
   or file type (`subagent_type: "Explore"`), each given the question, its slice of the
   inventory, and told to read every file in its slice and return `path:line` evidence plus
   the list of files it read. Merge their covered lists into yours.
7. **Stop on two dry rounds, not on one good hit.** Two consecutive rounds from different
   angles that add no new file is a finished search.
8. **Say what you did not cover**: "Covered 38 of 48 PDFs; the remaining 10 are scans with
   no text layer." A silent cap reads as full coverage.

## Using Doc Hub

- **One extra angle per round:** `agentaus_doc_hub` reads long context, so it can answer a
  corpus-wide question that excerpt search cannot. Use scope `code` for the current
  repository, `pages` for saved documents and captures, `reports` for what earlier helpers
  covered. Each file it names goes on the to-read list, not the covered list.
- **Helpers:** tell each helper to use `agentaus_doc_hub` for the big picture of its slice before reading files one by one.
- **Save:** write the covered list and findings to
  `~/.agentaus-bridge/doc-hub/pages/searches/<question-slug>.md` (or under
  `$AGENTAUS_DOC_HUB_DIR/pages/`), mode 0600, so a later session resumes instead of restarting. No secrets.
- **Not ready:** first ingest takes 20-40 minutes. Do not wait; the rounds run on `agentaus_search`, `Grep` and `Read`.

## If this → do that

- "List every place we call the payments API" → inventory, then `Grep` the client's names, then search by meaning for "charge a card", then read each file; stop after two rounds add nothing.
- "Which of our documents mention data sovereignty?" → inventory the folder (say 120 files), split by subfolder across helpers, merge their file lists, report the count found out of 120.
- A round adds three new files → it was not dry; run another round from a new angle.
- Output was truncated → `Read` the saved full output; a preview is not the survey.

## Rules

- Never answer an "all" question from a single search. One search is one angle.
- Re-reading a result you already have is free; re-running the same search returns the same thing.
- If two rounds are dry and the answer is still thin, the honest report is "this is what exists, and it is thin".

## Done when

- The answer states the total from step 1, the number of files read, and what was not covered.
- The last two search rounds, from different angles, added no new file.
