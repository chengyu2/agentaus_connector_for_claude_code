---
name: address-pr-feedback
description: Work through every review comment on a pull request - fetch reviews and inline threads, drop the ones already fixed, decide relevant or not with a reason, fix and test each, push, prove the remote head, CI and mergeability, then reply to each comment with the fixing commit. Use when asked to "fix all comments on PR 123", "address the review", "resolve the feedback", or given pasted review text, on GitHub or Bitbucket.
license: Apache-2.0
metadata:
  source: written here from the user's past sessions fixing review feedback; GitHub review API details from team pr-review skills, generalised
  adapted-for: agentaus
---

# Address every review comment on a pull request

Review feedback goes wrong in four ways: fixing a comment that was already fixed (an old
review pasted again), missing a comment buried in a thread, saying "pushed" when the push
or CI did not land, and never replying, so the reviewer re-checks everything. This
procedure keeps one row per comment from fetch to reply.

## When to use

- "Fix all comments on PR 123", "address the review", "resolve the feedback on my PR".
- The user pastes review text, or a link to a review.
- Not for: reviewing someone else's PR → `thorough-code-review`.
- On a shared team repository, also follow `team-repo-pull-requests` for every push.

## Steps

### 1. Fetch everything, from the server

1. Identify host, repo and PR number from the link or `git remote -v`.
2. GitHub → run the bundled script; it prints a worklist and saves the full text for Doc Hub:

   ```bash
   python3 <skill dir>/scripts/pr_feedback.py <owner>/<repo> <number>
   ```

   It calls `gh api repos/{o}/{r}/pulls/{n}` (head, base, mergeable), `.../pulls/{n}/reviews`,
   `.../pulls/{n}/comments` (inline threads) and `.../issues/{n}/comments` (conversation),
   all paginated, and retries a dropped call.
3. Bitbucket → follow `references/bitbucket.md` to list comments, and save them yourself as
   in "Using Doc Hub" below.
4. Pasted review text → still fetch from the server, then match each pasted point to a
   fetched comment. A pasted point with no match → ask whether it is new or from an older
   round.

### 2. Drop what is already done

1. Record the PR head: `gh pr view <n> --json headRefOid -q .headRefOid` (Bitbucket:
   `source.commit.hash`).
2. For each review and thread, compare the commit it was made on with the head:
   - same commit → still open;
   - older commit and flagged `OUTDATED` (the lines changed since) → read the current code
     at that place; if the point is already handled, mark it `already fixed in <sha>`;
   - a thread whose last reply is the author's "done"/"fixed" → check the code, then mark
     it done or reopen it in your table.
3. A whole review on an old commit whose points are all handled is an old round. Say so
   and skip it. This happened: a re-pasted old review was "fixed" a second time.

### 3. Classify each comment

Write a table before touching code, one row per comment or thread:

```text
| # | id | where | reviewer's point (short) | verdict | reason |
| 1 | 1234567 | src/upload.py:88 | retry loop has no cap | relevant | infinite retry on 503 |
| 2 | 1234570 | README.md:12 | typo "recieve" | relevant | trivial |
| 3 | 1234601 | src/api.py:40 | rename to fetch_all | not relevant | name matches the 14 other fetch_* helpers |
| 4 | review 998 | - | "LGTM after nits" | no action | approval note |
```

- `relevant` → will be fixed. `not relevant` → will get a reply with the reason, not a
  silent skip. `question` → answer it in the reply; change code only if the answer shows a bug.
- When unsure whether a comment is right, check the code or the docs it refers to; if still
  unsure, mark it `ask user` and ask before changing anything.

### 4. Fix and test each, one at a time

1. Make sure you are on the PR's branch, up to date: `git fetch origin` and
   `git status` shows `up to date` with the remote branch. If the branch is not yours on a
   team repo → stop; see `team-repo-pull-requests`.
2. For each `relevant` row: `Read` the code, make the smallest change that answers the
   point, run the narrowest test, commit with a message naming the point
   (`Cap upload retries at three (review)`). One commit per comment or per small group
   makes the replies precise.
3. Record the commit SHA in the table.
4. After the last fix, run the whole test suite and the linters the repo uses. A failure
   you did not cause → compare with the base branch before blaming your change
   (`feature-development`, "Failing tests").

### 5. Push and prove it landed

1. Push: `git push` (fast-forward only).
2. Remote head equals local head: `git ls-remote origin refs/heads/<branch>` prints
   `git rev-parse HEAD`. Not equal → you did not push what you think; find out why.
3. CI: `gh pr checks <n> --watch` (Bitbucket: the PR's `statuses`). Wait for the result.
   Red → read the failing job's log, fix, push again.
4. Mergeability against the **current** base: the base may have moved while you worked.
   `git fetch origin` then
   `git merge-tree --write-tree --name-only origin/<base> origin/<branch>`; exit 1 means
   conflicts. GitHub's `mergeable` can say `UNKNOWN` for a while; the local test is the truth.
   Conflicts → merge the base into the branch, resolve, test, push, and repeat step 5.

### 6. Close the loop: reply to each comment

1. Reply in each comment's own thread, never one summary comment for all:
   - fixed → `Fixed in abc1234: capped retries at three with backoff.`
   - not relevant → the reason from the table, politely, with evidence (`path:line`).
   - question → the answer.
2. GitHub inline thread: write the reply to a file, then
   `gh api -X POST repos/{o}/{r}/pulls/{n}/comments/{id}/replies -F body=@/tmp/reply.md`
   (`-F` with `@file` reads the value from the file; `{id}` is the thread's root comment).
   A review summary or conversation point: `gh pr comment <n> --body-file /tmp/reply.md`
   quoting the point.
3. Bitbucket: reply with `parent.id` set (`references/bitbucket.md`).
4. Do not resolve threads unless the user or the repo's convention says the author
   resolves them.
5. Count: replies posted = rows in the table (except `no action` rows). Report the table
   with SHAs.

## If this → do that

| Situation | Do |
| --- | --- |
| The pasted review matches comments on a commit three pushes ago, all handled | Report "this is the earlier review; all its points are already fixed in ..." and stop |
| Two reviewers ask for opposite changes | Mark both `ask user`, quote both, and ask which to follow |
| A comment asks for a change outside the PR's scope | Reply that it belongs in a separate PR; offer to open an issue; do not widen the PR |
| CI fails in a job your change did not touch | Check the same job on the base branch; if it fails there too, say so in the PR and the report |
| The base moved and now conflicts | Merge the base in (do not rebase a pushed branch), resolve, test, push, re-check |
| You need to post a review on a PR authored by the same account `gh` uses | GitHub allows only `event: COMMENT`, never `APPROVE` or `REQUEST_CHANGES` |
| You forgot replies after pushing | Post them now; the work is not done without them |
| A `gh` call returns nothing or a network error | Retry it up to three times before concluding there are no comments |

## Using Doc Hub

There is no API or token limit on this model: query `agentaus_doc_hub` freely whenever it
saves reading files one by one.

- `pr_feedback.py` saves every review, thread (with its diff hunk) and conversation comment to
  `~/.agentaus-bridge/doc-hub/pages/pr-feedback/<owner>-<repo>-pr-<n>.md` (mode 0600,
  overwritten each run). For Bitbucket, write the same file yourself from the fetched JSON.
- Scope `pages`: "what did the reviewers say about retries on PR 123" in a later turn or
  session, instead of fetching again.
- Scope `code`: "where else is the retry helper used", "which tests cover upload" while
  fixing a comment. Read the cited `path:line` before editing.
- Scope `reports`: findings of helpers you sent to fix or investigate comments.
- When you split fixes across helpers (`Agent`), tell each helper to use `agentaus_doc_hub`
  (scopes `code` and `pages`) for the big picture before reading files one by one, and give it
  its rows of the table, not the whole review.
- A page you just saved is not searchable yet (ingest takes minutes). For this turn, use the
  worklist the script printed and `Read`. If the tool says a dataset is not ready, use local
  tools.

## Done when

- The table has a row for every review and inline thread, each with a verdict and reason.
- Every `relevant` row has a commit SHA, and the full test suite passes.
- `git ls-remote` shows the local head on the PR branch; CI is green or each red job is explained.
- `git merge-tree` against the current base reports no conflicts.
- Every row except `no action` has a reply in its own thread.

## References

- `scripts/pr_feedback.py` - GitHub worklist and Doc Hub copy. `--no-save` prints only; `--help` explains the flags.
- `references/bitbucket.md` - Bitbucket Cloud: list comments with paging, reply in a thread, PR head and builds. Open it for any Bitbucket PR.
