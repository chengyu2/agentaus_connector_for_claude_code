---
name: thorough-code-review
description: Review a code change with several independent reviewers in parallel (bugs, project guidelines, git history, error handling, tests, type design, comments, simplification), then verify every finding against the code and report the survivors ranked by severity with file and line. Use when asked to review code, a diff, uncommitted changes, a branch or a pull request - "review my changes", "review PR 123", "check this before I commit", "is this ready to merge", "any bugs in this file". Works from git diff, a GitHub PR through gh, or named files.
license: Apache-2.0
metadata:
  source: "anthropics/claude-plugins-official plugins/code-review/commands/code-review.md; plugins/pr-review-toolkit/commands/review-pr.md; plugins/pr-review-toolkit/agents/{code-reviewer,silent-failure-hunter,pr-test-analyzer,type-design-analyzer,comment-analyzer,code-simplifier}.md; eligibility, design lens and posting rules generalised from team pr-review skills"
  adapted-for: agentaus
---

# Thorough code review

Several reviewers, one lens each, read the change at the same time. Then you check every
finding against the code yourself, drop what does not hold up, and report the rest.

## When to use

- "Review my changes", "review this diff", "review PR 123", "check before I commit",
  "is this ready to merge", "find bugs in `src/auth.ts`".
- Before you call your own non-trivial change finished.
- "Just check the error handling" or "just the tests": still this skill, but run only
  those lenses (step 5).

## The lenses

Each lens has a full reviewer prompt in `references/`.

| Lens | Reference | Run it when |
| --- | --- | --- |
| design | `references/design.md` | always for a PR or branch; skip for a few named files |
| bugs | `references/bugs.md` | always |
| guidelines | `references/guidelines.md` | step 4 found a guideline file |
| history | `references/history.md` | the scope is a diff or PR in a git repo |
| errors | `references/errors.md` | change touches try/catch/except, error returns, fallbacks, defaults on failure, retries, `?.`, `??` |
| tests | `references/tests.md` | change adds or edits logic in source files, or edits tests |
| types | `references/types.md` | change adds or edits a class, interface, type alias, struct, enum, dataclass, schema or model |
| comments | `references/comments.md` | change adds or edits comments, docstrings or API docs |
| simplify | `references/simplify.md` | change adds 20 or more lines of non-test source |

## Steps

1. Make a task list with `TodoWrite` (or in your reply text if it is not on your tool
   list): one item per step. Never spend a turn announcing the tool is missing.
2. Fix the scope. Use the first line that applies:
   - PR number or URL: `gh pr view <n> --json number,title,body,state,isDraft,author,baseRefName,headRefOid,url`, then `gh pr diff <n>`.
     Bitbucket PR: the `team-repo-pull-requests` skill's Bitbucket reference (`GET` the PR, then its `/diff` with `curl -L`).
   - Files or folders named: review those files in full. There is no diff.
   - Branch or commit named: `git diff <base>...<branch>` or `git show <sha>`.
   - Nothing named: `git diff` plus `git diff --staged`. Both empty: `git diff origin/HEAD...HEAD`. Still empty: ask what to review, and stop.
   - A `gh` call that returns nothing or a network error was dropped, not empty: retry it up to three times before concluding anything.
3. **Eligibility (PRs only).** Stop and report in one line, posting nothing, when:
   - the PR is closed or merged → say so; review only if the user then asks;
   - the PR is a draft → say so; review only if the user named this draft explicitly;
   - you already reviewed it and there are no new commits since: compare the `commit_id`
     of your last review (`gh api repos/{o}/{r}/pulls/<n>/reviews`, your login from
     `gh api user -q .login`) with `headRefOid`;
   - new commits exist but your review would repeat your last one (same verdict, same open
     points) → report "nothing materially changed";
   - the thread shows the PR is still in flux (the author says "still working on this",
     active trial-and-error) → treat it as a draft.
4. **Read the existing discussion before forming any opinion** (PRs only). Fetch reviews, inline
   comments and the conversation (for GitHub run the library script
   `address-pr-feedback/scripts/pr_feedback.py <owner>/<repo> <n> --no-save`, or the three
   `gh api` calls it names). List what each reviewer already said, what the author answered,
   and what is unresolved. A point already raised is never raised again, even reworded; if
   the author asked a question there that nobody answered, reply in that thread instead.
5. PRs only: check out the PR head for reading, without touching your working tree:
   `git fetch origin pull/<n>/head:refs/review/pr-<n>` (Bitbucket:
   `git fetch origin <source branch>:refs/review/pr-<n>`), then
   `git worktree add --detach /tmp/review-pr-<n> refs/review/pr-<n>`. Lenses read files there.
6. Record the repository root (`git rev-parse --show-toplevel`), the changed-file list
   (same command with `--name-only`), and the diff text.
7. Find guideline files: `Glob` for `**/CLAUDE.md`, `**/AGENTS.md`, `**/CONTRIBUTING.md`
   in the PR head checkout (the repo's own rules, as of this PR).
   Keep the root ones and those in a directory that holds a changed file, or a parent of one.
   Rules there (severity labels, "post as pending", "compare against `dev`") override this skill's defaults.
8. Collect the change's context for the design lens: the description, and every linked issue,
   RFC, design doc or paper (`gh issue view <n> --comments`, `WebFetch` for papers).
9. Choose lenses. Go down the table and write `run` or `skip: <reason>` for each.
   If the user named aspects, run only those: "design", "architecture", "scope" = design;
   "bugs" = bugs; "style", "conventions",
   "CLAUDE.md" = guidelines; "regression", "blame" = history; "error handling",
   "exceptions" = errors; "tests", "coverage" = tests; "types", "data model" = types;
   "comments", "docs" = comments; "readability", "cleanup" = simplify.
10. `Read` the reference file of every lens you will run.
11. Launch all chosen lenses **in one turn**: one `Agent` call per lens, each with
    `subagent_type: "general-purpose"`, using the template below. Paste the full text
    of the reference file. The subagent cannot see this skill. There is no API or token
    limit on this model: run every lens that applies.
12. Wait for every result. If a lens errored or returned nothing, relaunch it once.
    **Do not re-read files you have already read while you wait, and do not re-launch a
    lens that is still running.** Measured (b1ed5af9): re-reading the same changed files a
    dozen times and re-launching reviewers "while they run" burned ~85 turns and the user
    switched models. Read each file once; if you need it again, you have it in the
    conversation.
13. Merge into one list. Two findings in the same file within 3 lines about the same
    problem become one finding that names both lenses.
14. Verify each finding yourself:
    1. `Read` the cited lines with 20 lines of context each side.
    2. Confirm the quoted evidence is there and the problem follows from it.
    3. Score it and apply the false-positive list in `references/verify.md`.
    4. Drop it if step 4's list shows the point was already raised by anyone.
    5. If it depends on code you have not seen, give it to a verifier `Agent` with
       `references/verify.md` pasted in. Launch all verifiers in one turn.
15. Rank the kept findings with the severity table.
16. Write the report with the template.
17. Post only if the user asked, following `references/post-to-pr.md`. No finding
    survived → post nothing on the PR; tell the user.
18. Clean up: `git worktree remove /tmp/review-pr-<n>` and
    `git update-ref -d refs/review/pr-<n>` for each PR you fetched.
    `git worktree list` and `git for-each-ref refs/review/` must show none of yours.

### Subagent prompt template

~~~text
You are one reviewer in a multi-lens code review. Your lens: <lens>.
Do not edit any files. Read any file you need.

Repository root: <absolute path>
PR head checkout (read files here): <absolute path, or "same as root">
Scope: <"uncommitted changes" | "PR 123, base main" | "these files in full">
Changed files:
- <path>
Guideline files: <paths, or "none">

<full text of references/<lens>.md>

The diff:
```diff
<diff text, or: "No diff. Review the changed files above in full.">
```

Already raised by other reviewers (do not repeat these):
<one line per existing point, or "none">

Before reading files one by one, ask the `agentaus_doc_hub` tool (scope `code`) how the
changed area fits into the rest of the system - callers, conventions, similar code. It
indexes the main checkout, not this PR's changes: use it for the surroundings, the diff for
the change. If it says the dataset is not ready, use `Grep` and `Read`.

Answer in the report format from your lens instructions. Every finding needs
path:line and the exact code quoted.
~~~

### Severity table

| Lens | Critical | High | Medium | Low |
| --- | --- | --- | --- | --- |
| design | - | wrong approach, or contradicts the linked issue, RFC or paper | bloat, splittable, missing motivation, DRY/YAGNI/KISS | wording of the description |
| bugs, guidelines, history | confidence 90-100 with security, data loss or crash | other confidence 90-100, or 80-89 with a concrete failure | 80-89 | drop below 80 |
| errors | CRITICAL | HIGH | MEDIUM | - |
| tests | rating 9-10 | 7-8 | 5-6 | - |
| types | "invalid state reachable: yes" | any axis rated 4/10 or lower | other improvements | - |
| comments | - | - | critical issues | improvements, removals |
| simplify | - | - | - | every suggestion |

Typical Critical: hard-coded credentials, injection, missing auth, data loss. Typical High:
off-by-one, races, missing error handling, breaking API changes. Typical Medium: a written
project rule broken, missing tests, undocumented magic values. Typical Low: naming,
readability, documentation gaps. A severity scheme in the repo's own guideline files wins.

### Report template

~~~markdown
# Code review: <scope>

Reviewed <N> files. Lenses run: <list>. Skipped: <lens (reason)>.
Already raised by others and not repeated: <n>.

## Design
<1-3 sentences: is this the right change, at the right size, for the stated motivation?>

## Critical Issues
- [ ] <what goes wrong, and when> (`path:line`) [<lens>]
      Fix: <concrete change>

## High Issues
- [ ] ... (`path:line`)

## Medium Issues
- [ ] ... (`path:line`)

## Low Issues
- [ ] ... (`path:line`)

## Strengths
- <what the change does well, with path>

## Dropped on verification (<n>)
- `path:line` - <claim> - <why it did not hold, or "already raised by <reviewer>">
~~~

If nothing survives: "No issues found. Checked for: <lenses run>." and nothing is posted.

## If this → do that

- PR is closed or merged → say so in one line and ask whether to review anyway.
- PR is a draft → say so and stop, unless the user named this draft explicitly.
- You reviewed this PR before and no commits arrived since → say so; post nothing.
- A reviewer already made your point → drop yours; if the author's question to them is unanswered, reply in that thread.
- The PR cites an issue, RFC or paper → the design lens compares against it, quoting both the source and the code; a mismatch you cannot quote from both sides is dropped.
- `gh` missing or not logged in → `git fetch origin pull/<n>/head`, then `git diff origin/<base>...FETCH_HEAD`.
- `origin/HEAD` does not exist → use `main` or `master`, whichever `git branch -a` lists.
- Diff longer than about 1500 lines → split changed files into groups of about 10 and launch each lens once per group.
- Only lockfiles, generated files or version bumps changed → run the bugs lens only, and say why.
- Finding is on a line the change did not touch → drop it (unless reviewing named files in full).
- New code sends untrusted data into an existing shell, SQL, `eval` or HTML call → keep it. The new data path is the bug.
- Finding is something a compiler, type checker or linter would catch → drop it.
- Guideline finding whose rule you cannot find word for word → drop it.
- User wants a security review, or the change touches auth, request handlers, shell commands, user file paths, deserialization or HTML output → after this review, `Skill` with `skill: "secure-coding"` on the same files.
- User wants the simplify suggestions applied → `Skill` with `skill: "simplify-code"`.
- User asks to post the review on the PR → follow `references/post-to-pr.md`: one atomic review, `event: COMMENT`, never `APPROVE`; on Bitbucket, pending (draft) comments only.
- The PR is authored by the account `gh` is logged in as → GitHub accepts only a `COMMENT` review there.

## Using Doc Hub

There is no API or token limit on this model: use `agentaus_doc_hub` wherever it saves
reading files one by one.

- Every lens prompt (template above) tells the lens to ask scope `code` for the big
  picture first. Scope `code` is the main checkout, so it explains the surroundings; the
  diff and the PR head worktree show the change.
- After the lenses return, or after your context was compacted, ask scope `reports`
  ("what did the error-handling lens find in `src/upload.py`") instead of relaunching a lens.
- For a PR with a long discussion, save it once with
  `address-pr-feedback/scripts/pr_feedback.py <owner>/<repo> <n>` (without `--no-save`); later
  turns ask scope `pages` "what has already been said about retries on PR <n>".
- Save linked RFCs, design docs or paper sections you fetched as Markdown under
  `~/.agentaus-bridge/doc-hub/pages/code-review/<repo>-pr-<n>-<source>.md` (mode 0600, with
  the URL at the top), so a re-review does not fetch them again.
- If the tool says a dataset is not ready, use `Grep`, `Read` and the saved worklist now.

## Done when

- Every chosen lens returned, or was relaunched once and is reported as failed.
- You read every kept finding at its cited line yourself.
- Every report item has `path:line`, a lens and a fix.
- Every skipped lens is listed with its reason.
- No reported finding repeats a point already raised on the PR.
- Review worktrees and `refs/review/*` refs you created are removed.
