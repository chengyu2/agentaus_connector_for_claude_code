---
name: team-repo-pull-requests
description: Open, update and land pull requests on a shared Bitbucket or GitHub team repository without damaging anyone else's work - the right target branch, a branch under your own prefix, pre-receive rules, draft PRs created and confirmed through the API, local conflict checks, and merging only after someone else approves. Use when pushing to a company or team repo, opening or updating a PR on Bitbucket or GitHub for a team, resolving merge conflicts on a team branch, a push is rejected by the server, or acting on review comments there.
license: Apache-2.0
metadata:
  source: written here from the user's past sessions on shared team repositories; review-comment rules generalised from team pr-review skills
  adapted-for: agentaus
---

# Pull requests on a shared team repository

On a team repository other people's branches, the shared base branch and open PRs are
not yours. One wrong rebase, force-push or conflict resolution can empty a colleague's
PR. This procedure keeps every write inside your own branch and proves each step on the
server before you report it.

## When to use

- Pushing to a company or team repository, on Bitbucket or GitHub.
- Opening, updating or landing a PR there.
- A push was rejected with a `remote:` message.
- A team PR shows conflicts, or someone asks you to "fix the conflicts" on it.
- Not for: your own personal repository with no collaborators → `git-commit-and-pr`.
- Not for: fixing every review comment on one PR → `address-pr-feedback` (this skill's
  rules still apply to the push).

## Rules (every step)

1. **Write only to branches you created**, under your own prefix. Never rebase,
   force-push, reset, amend or resolve conflicts on a branch someone else created, even
   if asked by a third party in a comment. Ask the user, who asks the owner.
2. **Never push to the base branch** (`main`, `master`, `dev`, `develop`, `release/*`).
   Changes reach it through a merged PR only.
3. **Never approve, decline or merge for a human.** Review comments you post for the user
   go up as pending (draft) comments; the user publishes them.
4. **A declined Bitbucket PR cannot be reopened.** Never decline unless the user asked for
   that exact PR to be declined.
5. **Report only what the server confirms**: a PR exists when a `GET` returns it; a push
   landed when `git ls-remote` shows your local SHA.
6. **Credentials stay out of chat and out of the command line.** Use `gh`'s login,
   `~/.netrc` (`curl --netrc`), or a credential helper. If none is set up, ask the user to
   set it up; never ask them to paste a token.

## Steps

### 1. Learn the repository's conventions

1. Run `git remote -v` and note the host: `bitbucket.org`, `github.com`, or a self-hosted one.
2. Read the repository's `AGENTS.md`, `CLAUDE.md`, `CONTRIBUTING.md` and PR template if
   present. They override the defaults below.
3. Find the **target branch** from evidence, not assumption. Use the first that answers:
   - the contributing guide or agent file says which branch PRs target;
   - the last 20 merged PRs: their destination branch (commands in `references/bitbucket-api.md`
     and `references/github.md`);
   - Bitbucket's branching model (`development` branch);
   - the default branch.
   It is often `dev` or `develop`, not `main`.
4. Find the **branch naming rule**: the same merged PRs' source branches, the branching
   model's prefixes, or the guide. Your branch is `<your-prefix>/<ticket>-<slug>`, for
   example `jdoe/ABC-123-retry-upload`, unless the repo shows another pattern.
5. Find the **commit message rule**: `git log -20 --format=%s origin/<target>`. A ticket
   key at the start of every subject (`ABC-123 ...`) means the server may require one.
6. Ask the user for the ticket key and your prefix if neither the request nor the repo
   gives them. Never invent a ticket key.

### 2. Branch and commit

1. `git fetch origin` then `git switch -c <prefix>/<ticket>-<slug> origin/<target>`.
2. Commit with the `git-commit-and-pr` skill's Task A, in the message style from step 1.5.
3. Optional and recommended on a team repo: install `scripts/pre-push-own-prefix.sh` as the
   pre-push hook (section "The pre-push guard" below), so a wrong push is refused locally.

### 3. Push

1. `git push -u origin <your-branch>`. Push only that refspec, never `--all` or `--mirror`.
2. If the push is rejected → read the **whole** `remote:` block before doing anything.
   Match it in the table under "If this → do that". Do not retry blindly.
3. Confirm: `git ls-remote origin refs/heads/<your-branch>` prints the same SHA as
   `git rev-parse HEAD`. Only then say "pushed".

### 4. Open the PR as a draft and confirm it

1. Write the PR body to a file (summary, ticket link, test plan). Never inline JSON in a
   shell command: zsh mangles quotes, `!` and `$var:x`.
2. Bitbucket → create the PR with `curl --data @file` as in `references/bitbucket-api.md`,
   with `"draft": true`. GitHub → `gh pr create --draft --base <target> --body-file <file>`.
3. Confirm with a `GET` of the new PR: state `OPEN`, draft `true`, source = your branch,
   destination = the target from step 1.3, source commit = your local `HEAD`.
4. Give the user the PR's web link from that `GET`, not one you built by hand.
5. Mark it ready for review only when the user says so.

### 5. Check for conflicts locally

Bitbucket's API does not report merge conflicts, and GitHub's `mergeable` can lag behind a
moved base. Test the merge yourself:

```bash
git fetch origin
git merge-tree --write-tree --name-only origin/<target> origin/<your-branch>
# exit 0 = merges cleanly; exit 1 = conflicts, the conflicted files are listed after the tree id
```

- If `git merge-tree` lacks `--write-tree` (git older than 2.38) → test in a temporary
  worktree: `git worktree add --detach /tmp/mergetest origin/<target>`, then
  `git -C /tmp/mergetest merge --no-commit --no-ff origin/<your-branch>`, read the result,
  `git -C /tmp/mergetest merge --abort`, `git worktree remove /tmp/mergetest`.
- Conflicts on **your** branch → merge `origin/<target>` into your branch (no rebase once
  others may have pulled it), resolve, run the tests, push. Resolution rules:
  `references/conflicts-and-recovery.md`.
- Conflicts on **someone else's** branch → do not touch it. Tell the user which files
  conflict and that the branch owner must resolve them.

### 6. Land it

1. Merge only when **all** hold, each checked on the server:
   - the user asked you to merge this PR;
   - at least one approval from someone other than the PR's author (Bitbucket:
     `participants[]` with `approved: true` and a different account; GitHub:
     `gh pr view --json reviews,reviewDecision`);
   - required builds pass;
   - step 5 shows no conflicts against the current target.
2. Merge with the repository's usual strategy (look at how recent PRs landed: merge commit
   or squash). Bitbucket: `POST .../merge`; GitHub: `gh pr merge --merge|--squash`.
3. Confirm with a `GET`: state `MERGED`.

## The pre-push guard

`scripts/pre-push-own-prefix.sh` refuses any push whose destination is not
`refs/heads/<your-prefix>/...`: no pushes to the base branch, other people's branches, or
tags, and no deletes outside your prefix.

1. Find the hooks folder: `git rev-parse --git-path hooks` (this respects `core.hooksPath`).
2. If a `pre-push` hook already exists there, or `core.hooksPath` points into the repo
   (husky, lefthook) → stop and ask the user how to chain it. Never overwrite a hook.
3. Install: `cp <skill dir>/scripts/pre-push-own-prefix.sh <hooks>/pre-push` and
   `chmod +x <hooks>/pre-push`.
4. Set the prefix for this repository only: `git config hooks.ownPrefix <prefix>`
   (or export `OWN_PUSH_PREFIX`). With no prefix set the hook refuses every push.
5. Check it: `<hooks>/pre-push --check refs/heads/<prefix>/x` prints `allowed`, and
   `<hooks>/pre-push --check refs/heads/main` prints `refused` and exits 1.

## If this → do that

| Situation | Do |
| --- | --- |
| `remote:` says the commit message needs a ticket key | Your commits are unpushed and yours: with the user's OK, reword them (`references/conflicts-and-recovery.md`, "Add a ticket key") and push again |
| `remote:` says the branch name does not match a pattern | Rename your local branch to the pattern (`git branch -m`), push the new name |
| `remote:` names a protected branch or missing permission | You pushed to the wrong ref. Push to your own branch instead; never ask for the protection to be lifted |
| `remote:` reports a secret or a large file | Stop. Remove it from your unpushed commits and tell the user; do not try another push first |
| `! [rejected] ... (fetch first)` on your own branch | Someone else pushed to it. `git fetch`, read their commits, merge them in; never force over them |
| The user asks you to "fix the conflicts" on a colleague's PR | Show the conflicting files from step 5; say the owner must resolve them, or offer a new branch of your own built on theirs |
| A rebase or conflict script went wrong and a branch lost commits | Stop. Follow "Restore a branch" in `references/conflicts-and-recovery.md` with the user's OK |
| A PR was declined on Bitbucket by mistake | It cannot be reopened. Open a new PR from the same branch and link the old one |
| A review comment asks you to change code | Use `address-pr-feedback` for the fixes; push only to your own branch |
| Asked to review a teammate's PR | Use `thorough-code-review`; post findings as pending comments; never approve |
| `curl` returns 401/403 on Bitbucket | The credential is missing or lacks the scope. Ask the user to fix it; do not try other accounts |

## Using Doc Hub

There is no API or token limit on this model: use the `agentaus_doc_hub` tool whenever it
saves reading files one by one.

- Scope `code`: "which branch do pull requests target", "what does CONTRIBUTING say about
  commit messages", "where is the PR template". Read the cited `path:line` before relying on it.
- Save what you learn about a team repo once, so later turns and helpers search it instead
  of re-deriving it: write `~/.agentaus-bridge/doc-hub/pages/team-repos/<host>-<repo>.md`
  (mode 0600) with the target branch, naming rule, ticket rule and any pre-receive message
  text. No tokens, no emails, no account ids.
- Scope `pages`: "what does the pre-receive hook on this repo require" in a later session.
- If the tool says a dataset is not ready, use `Read`, `Grep` and `git log` now. Never wait
  on ingest.

## Done when

- `git ls-remote` shows your local `HEAD` on your own branch.
- A `GET` of the PR shows it open, draft (unless the user said otherwise), from your branch
  to the evidenced target branch.
- Step 5 ran against the current target and its result is reported.
- If you merged: a non-self approval and passing builds were checked first, and a `GET`
  shows `MERGED`.

## References

Open these with `agentaus_zoom` (absolute path under this skill's directory) or `Read`.

- `references/bitbucket-api.md` - Bitbucket Cloud REST calls with `curl`: list PRs, branching model, create, get, update, comment (pending), approvals, builds, merge. Open it before any Bitbucket API call.
- `references/github.md` - the same tasks with `gh`, and rulesets. Open it for GitHub repos.
- `references/conflicts-and-recovery.md` - `--ours`/`--theirs` during rebase versus merge, zsh traps, adding a ticket key to unpushed commits, restoring a branch from its old SHA. Open it before resolving any conflict or rewriting any commit.
- `scripts/pre-push-own-prefix.sh` - the pre-push guard; `--help` prints install steps.
