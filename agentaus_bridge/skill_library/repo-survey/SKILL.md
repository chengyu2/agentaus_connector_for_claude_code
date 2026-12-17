---
name: repo-survey
description: Survey what is actually in a repository or folder tree - file counts by type, folders, what each file is - before answering about it, and separate what was read from what was not. Use when asked to review, audit, compare, map or summarise "the whole repo", "all the files", "what collateral exists", "what is in this folder", or any question whose honest answer depends on more files than you can read. Prevents answering a repository-wide question from a truncated directory listing.
license: Apache-2.0
metadata:
  source: .claude/skills/repo-survey in the Agentaus bridge repository
  adapted-for: agentaus
---

# Surveying a tree without inventing the parts you did not read

Asked to review a whole repository, the usual reflex is one `find` or `ls -R`. That
output is larger than the conversation can carry, so the client cuts it to a short preview
and saves the rest to a file. The preview then gets treated as the survey. In one real
session that produced, stated as findings:

> "the repo's `_notes.md` usually enforces a single, consistent fit label" - a file that was never opened
>
> "No apparent breach of the 'prohibitions live once' rule" - a policy that does not exist

Not a wrong answer: an invented one.

## When to use

- "Review this repo", "what is in this folder", "audit the collateral", "summarise all the files".
- Any question whose honest answer depends on more files than you can read.
- Not for: examining every file for one question → after this survey, use the `search-exhaustively` skill, which owns when a search is finished.
- Not for: locating one thing → `find-in-code` skill.

## Steps

1. **Count before you read.** Call `agentaus_inventory` on the root. It returns the file
   count, the breakdown by type, the folders, and one line on what each file is, in under
   a second.
2. **If `agentaus_inventory` is not offered**, run these bounded `Bash` commands instead (never a bare `find`):

```bash
find "/path/to/root" -type f -not -path '*/.git/*' | wc -l
find "/path/to/root" -type f -not -path '*/.git/*' | sed 's/.*\.//' | tr 'A-Z' 'a-z' | sort | uniq -c | sort -rn | head -20
find "/path/to/root" -maxdepth 2 -type d -not -path '*/.git*' | head -50
```

3. **State the count in your answer.** "512 files: 312 PDF, 120 Markdown, ..." is the one
   claim about "the whole repo" you have earned.
4. **If a tool result was truncated, read the file it names.** The client writes the full
   output to disk and tells you the path. `Read` that path; do not survey from a preview.
5. **Find by meaning, not by listing.** For "which files matter for X", call
   `agentaus_search` with the root path and a plain-language query. If it is not offered,
   `Grep` with 2-3 synonyms and `output_mode: "files_with_matches"`.
6. **Read before you characterise.** Any sentence about what a file contains requires
   having read it: `agentaus_zoom` on a citation, or `Read`.
7. **Split helpers across folders when the tree is large.** There is no API or token limit
   on this model: for a tree with several large top-level folders, start one `Agent` helper
   per folder in one reply (`subagent_type: "Explore"`), each told to read its folder and
   return one line per file read, with what it contains and `path:line` evidence.
8. **Separate what you read from what you did not**, using the template below.

## Using Doc Hub

- **Big picture first:** for the current repository, ask `agentaus_doc_hub` scope `code`
  ("what are the main components and how do they connect?") after the inventory, to decide
  which files to read. Its answer is a lead; cite only files you read.
- **Helpers:** tell each helper to use `agentaus_doc_hub` for the big picture before reading files one by one.
- **Earlier surveys:** scope `reports` finds what earlier helpers reported about this tree.
- **Save:** write the finished survey (inventory, read-and-verified list) to
  `~/.agentaus-bridge/doc-hub/pages/surveys/<repo-slug>.md` (or under
  `$AGENTAUS_DOC_HUB_DIR/pages/`), mode 0600, so later sessions start from it. No secrets.
- **Not ready:** a repository not yet indexed takes 20-40 minutes once; the tool says so.
  Do not wait: use `agentaus_inventory`, `agentaus_search` and `Read` now.

## Answer template

```text
## Inventory
<N files: counts by type; top-level folders>

## Read and verified
<file> - <what it contains, with a line reference>

## Present but not read
<file or group> - <why: too many, not relevant, not text>

## Not covered
<anything the survey could not reach: image-only PDFs, binaries, archives>
```

## If this → do that

- "Review the whole repo" on a 2,000-file tree → inventory, then read the README, the entry points and one file per major folder; list the rest under "Present but not read".
- "What collateral do we have on X?" → inventory the collateral folder, then `agentaus_search` it for X; read each hit before describing it.
- A listing ends with "output truncated, full output saved to ..." → `Read` that file before saying anything about the tree.
- The answer depends on a repository convention → quote the file that states it, or say none was found.

## Rules

- Never describe the contents of a file you did not open. If there are too many, say how many and which you sampled.
- Never name a policy, convention or standard you did not read.
- A count is a claim too: "hundreds of Markdown files" needs the number.
- Image-only PDFs cannot be read as text; say so rather than guessing.
- When the honest answer is "this tree is larger than I surveyed", that is the answer.

## Done when

- The answer states the file count by type, and every file it characterises appears under "Read and verified".
