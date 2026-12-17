---
name: multi-agent-work-packages
description: Split a large change into work packages, run one background helper per package in its own git worktree, have reviewers try to refute the findings, then merge on an integration branch in a separate worktree and gate the result before it reaches main. Use when a request has several independent fixes or features, a list of issues or tickets to implement, says fix them all, or asks for an audit or survey across many modules. Bundles a merge script that stops at the first conflict and a cleanup script that removes only merged worktrees.
license: Apache-2.0
metadata:
  adapted-for: agentaus
  source: user's Claude Code sessions (procedures mined 17 Dec 2026)
---

# Multi-agent work packages

A big change done by one agent in one checkout runs out of context halfway. Done by many
helpers carelessly, it breaks in other ways: helpers edit the live checkout under a running
service, start from an old commit, die on a usage limit and get restarted from scratch, or
leave a merge half-finished in the checkout a service runs from. This procedure keeps each
package in its own worktree and branch, checks every claim, and merges somewhere safe.

**There is no API or token limit on this model.** Start a helper per package, a reviewer
per finished package, and an extra verification pass whenever it makes the result better.

Paths such as `scripts/merge_branches.sh` are relative to this skill's base directory (the
`Base directory for this skill:` line above). Run them by absolute path.

## When to use

- Several independent fixes or features in one request; a list of issues; "fix them all".
- An audit or survey across many modules or folders (read-only helpers, no worktrees).
- Not for: one fix, or parts that edit the same files → do it yourself, or give the
  overlapping parts to one helper.

## How this fits the bridge's "Parallel helpers" section

The bridge already tells you how to start background `Agent` helpers. This skill follows
it and adds what a multi-package change needs:

- Same: start every helper at once, `run_in_background: true`, `isolation: "worktree"` for
  helpers that edit files, a 3-5 word `description`, a Markdown brief that stands alone.
- Same: never poll; a `<task-notification>` arrives when each helper finishes.
- Added: an audit before any brief, reviewers who try to refute each package, a resume rule
  for stopped helpers, and a gate on the merged result.
- Added: the short guidance says to merge a helper's branch into the working checkout. For
  several packages, or when the checkout runs a live service, do that merge on an
  integration branch **in its own worktree**, gate it there, and only then fast-forward the
  working checkout's branch.

## Using Doc Hub

- **Before the audit:** ask `agentaus_doc_hub` with `scope: "code"` for the big picture,
  such as "where is retry logic implemented and which modules call it?". Then `Read` the
  cited lines; the index lags edits by up to 30 minutes.
- **In every brief:** tell the helper to ask `agentaus_doc_hub` (`scope: "code"`) how the
  area fits together before reading files one by one. Helpers in a worktree search the main
  checkout's index, so they must `Read` their own branch's files for anything they changed.
- **After helpers finish:** their reports are captured into Doc Hub automatically. Ask with
  `scope: "reports"` ("what did the helpers find about the cache module?") instead of
  scrolling back, and point later helpers at it too.
- **Long material** (the audit table, a reviewer's long evidence, a conflict log): save it
  as Markdown under `~/.agentaus-bridge/doc-hub/pages/work-packages/<slug>.md` (mode 0600,
  no secrets), so later turns and helpers can search it.
- **Not ready** (the tool says a dataset is still ingesting; a first ingest takes 20-40
  minutes): do not wait. Use `Grep`, `Read` and `agentaus_search` now.

## Steps

### Phase 1 - Audit, read-only, against `main`

1. Run `git fetch` and `git log -1 --oneline main` so you audit the current `main`.
2. List every requested item. For each, find the code with `agentaus_doc_hub`, `Grep` and
   `Read` and give a verdict:
   - `done`: wired in (called from a real entry point) **and** tested. A stub, a TODO or an
     unused function is not done.
   - `partly`: some of it exists; say exactly what is missing.
   - `not started`.
   - `outdated`: the request no longer applies; say why, with `path:line`.
3. If the list is long, run the audit itself as read-only helpers (no `isolation`), one per
   group of items, each returning the verdict table.
4. Write the audit table: item, verdict, evidence (`path:line`), what remains.
5. If an autonomous bot or queue also works these items, remove each item you will take
   from that queue first (unlabel it, or take it out of the queue file), so two workers do
   not race on it. Do the same when the user says they will do one by hand.

### Phase 2 - Packages and briefs

1. Group the remaining work into packages. One package = one branch = one helper.
2. Two items that touch the same file go in the same package.
3. Find the gate command once: the project's full test command from `README`,
   `pyproject.toml`, `package.json`, `Makefile` or CI config. Every brief uses it.
4. Write one brief per package from the template below. The helper sees none of this
   conversation: give it the goal, the files and functions, what already exists, the rules,
   the gate command and the return format.

### Phase 3 - Start the helpers

1. Start every helper in **one reply** (one `run_tools` call with one `Agent` use per
   package, or several `Agent` calls in the same reply).
2. Give each `Agent` call `description` (3-5 words, its row in the agent map, such as
   `"Fix retry backoff"`), `subagent_type: "general-purpose"`, `run_in_background: true`,
   and `isolation: "worktree"` for any helper that edits files.
3. Tell the user in two or three lines which helpers started and what each does.
4. End your turn, or do work no helper is doing.
   - Never poll, `sleep`, or read a helper's output file.
   - Never start the same package twice.

### Phase 4 - Check each finished package

When a helper's `<task-notification>` arrives:

1. **Check its base.** A worktree can start from an older commit. Run
   `git merge-base --is-ancestor main <branch> && echo ok`. If it is not `ok`, resume the
   helper (Phase 5) and tell it to run `git merge --ff-only main` or `git merge main`, then
   re-run the gate.
2. **Check its claims.** Run `git log --oneline main..<branch>` and `git diff --stat main...<branch>`.
   Open the changed files. Run the gate in its worktree yourself.
3. **Start a reviewer** per package (background, read-only, no `isolation`), with the
   reviewer brief below. Its job is to refute: find what is wrong, not to agree.
4. **Handle findings.** For each blocking finding:
   - real → resume the implementer with the finding and the evidence;
   - wrong → rebut it with evidence (`path:line`, a test run) and record the rebuttal.
5. A package is ready when the gate passes in its worktree and no real blocking finding is
   open.

### Phase 5 - A helper that stopped

1. A helper that stops on a usage limit, a spend limit or an auth error is **resumed**,
   not restarted: `SendMessage` to its agent ID with "Continue where you stopped". If
   `SendMessage` is not loaded, load it with `ToolSearch` (`select:SendMessage`).
2. The resumed helper continues in the same worktree and branch. Never start a fresh
   helper on the same package: it would redo the work on a new branch.
3. If the limit has not reset, tell the user which packages are waiting, then end the turn.

### Phase 6 - Merge and gate, never in the live checkout

1. Make an integration worktree from current `main`:
   `git worktree add ../integration-<date> -b integration/<date> main`.
2. Merge the ready branches in a sensible order (foundations first):
   `bash scripts/merge_branches.sh ../integration-<date> <branch-1> <branch-2> ...`.
   It merges each with `git merge --no-ff`, stops at the first conflict and names the files.
3. On a conflict: open each file in the integration worktree, keep **both** sides' intent
   (never just "ours" or "theirs"), run the narrow tests, `git commit`, then run the script
   again with the remaining branches it printed.
4. Run the full gate on the merged result, keeping its exit code:
   `<gate command> > /tmp/gate.log 2>&1; echo "exit=$?"`, then `Grep` the log.
   Never `<gate> | grep ...`: the pipe returns grep's status and hides a failing gate.
5. If the gate fails, fix it on the integration branch (or resume the package's helper),
   and run the gate again. Do not go on with a failing gate.

### Phase 7 - Land and clean up

1. Push with retries, from the integration worktree:
   `git push origin integration/<date>:main`. If rejected: `git fetch origin`,
   `git rebase --rebase-merges origin/main`, re-run the gate, push again. At most 3 tries,
   then report.
2. Fast-forward the local `main`: `git -C <main checkout> merge --ff-only integration/<date>`.
   A fast-forward cannot leave conflicts. If a service runs from that checkout, this is a
   deploy: follow its restart procedure (the `launchd-services` skill) and warn about work
   in flight.
3. Close each issue with the commit that fixed it (for example
   `gh issue close <n> --comment "Fixed in <sha>"`), only if the user uses that tracker.
4. Clean up: `bash scripts/prune_merged_worktrees.sh --dry-run`, read the list, then run it
   without `--dry-run`. It removes only worktrees whose branch is an ancestor of `main`, and
   keeps dirty or locked ones.
5. Report: packages, branches, merge commits, gate result line, anything left open.

## Brief template (one per package)

````markdown
## Task
<What to change and why, in 2-4 sentences. What counts as done: the gate passes and ...>

## What exists
- <path:line - function or class, what it does now>
- <the audit verdict for this item and what is missing>
- For how the codebase fits together, ask `agentaus_doc_hub` with `scope: "code"` first,
  then `Read` the cited lines. Your own edits are not in that index.

## Rules
- First run `git merge --ff-only main` in your worktree, so you start from current main.
- Edit only files in your worktree. Never edit, merge or run formatters in
  <live checkout path>: a service runs from it.
- Touch only <files or modules>. Do not reformat code you did not change.
- Commit on your branch with clear messages. Do not push. Do not merge into main.
- Gate: `<full test command>`. Run it as `<gate> > /tmp/gate-<pkg>.log 2>&1; echo "exit=$?"`.
- There is no API or token limit on this model: run extra checks whenever they help.

## Return
- Branch name and worktree path.
- `git log --oneline main..HEAD`.
- Files changed, each with one line on what changed.
- The gate's exit code and its summary line.
- Anything you could not do, and why.
````

## Reviewer brief template

````markdown
## Task
Try to refute this change. Find what is wrong: wrong behaviour, missing cases, a test that
passes without testing the claim, an edit outside scope, code wired to nothing.

## What exists
- Repository: <path of the helper's worktree>; branch <branch>; compare with `main`.
- The claim: <the helper's summary, pasted>.
- Ask `agentaus_doc_hub` (`scope: "code"`) for how the area is used elsewhere, then `Read`.

## Rules
- Read-only: do not edit, stage or commit.
- Every finding cites `path:line` and says how to reproduce it.

## Return
- `BLOCKING` findings (must be fixed before merge), then `NON-BLOCKING` ones.
- "No blocking findings" if you found none after trying.
````

## If this → do that

- "Fix all 12 open issues" → audit all 12 first; 4 turn out `done`, 1 `outdated` → brief and
  start helpers only for the other 7.
- Two issues both change `config.py` → one package, one helper.
- A helper reports "all tests pass" → run the gate yourself in its worktree before believing it.
- `git merge-base --is-ancestor main <branch>` fails → the helper started from an old
  commit; resume it to merge `main` and re-run the gate.
- A helper stopped with "usage limit reached" → `SendMessage` to resume it once the limit
  resets; never start a new one.
- A reviewer says a function is unused, but `Grep` shows two callers → rebut with the two
  `path:line` citations; do not change the code.
- `merge_branches.sh` prints `CONFLICT merging pkg/b` → resolve in the integration
  worktree, commit, rerun with the remaining branches.
- The user says "I'll do #42 myself" → take #42 out of any bot queue, and out of your
  packages.

## Traps seen in practice

- Helpers edited the live checkout, and the running service broke. Every editor gets
  `isolation: "worktree"`, and every brief names the live checkout as off-limits.
- A merge in the main checkout stopped mid-conflict under a running service. Merge only in
  an integration worktree.
- Helpers died on spend or auth limits, and were restarted from scratch. Resume them.
- Leftover worktrees piled up. Prune them once merged, with the script.
- `gate | grep passed` showed success over a failing gate. Keep the exit code.

## Done when

- Every requested item has a verdict, and every `partly` or `not started` item is in a merged
  package or reported as left open.
- The full gate passed on the merged integration branch, with its exit code shown.
- `main` contains the integration branch, and the push succeeded (or the failure is reported).
- `git worktree list` shows no worktree whose branch is already in `main`.

## Scripts

- `scripts/merge_branches.sh <integration-worktree> <branch>...` - merges in order with
  `--no-ff`, refuses the main checkout or a dirty worktree, stops at the first conflict,
  prints the conflicted files and the command to continue.
- `scripts/prune_merged_worktrees.sh [--dry-run] [--base main] [--repo DIR]` - removes
  worktrees and branches already contained in the base; keeps unmerged, dirty, locked and
  detached ones, and says why.
