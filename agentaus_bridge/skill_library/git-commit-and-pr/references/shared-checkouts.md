# Shared checkouts, hooks and authorship

Recipes for the situations in the SKILL.md section "Shared repositories, other hosts and
other agents". Each starts with how to recognise it.

## Contents

1. Git hooks that run tests: clear the inherited git variables
2. Commits that do not count on GitHub (author email)
3. An automated loop or another session owns the checkout
4. Another agent pushed to main while you worked
5. Contributing to a third-party repository

## 1. Git hooks that run tests: clear the inherited git variables

**Recognise it:** a pre-commit or pre-push hook runs the test suite, the tests create
temporary repositories, and afterwards the real repository says
`fatal: this operation must be run in a work tree`, or `git config core.bare` prints `true`.

**Why:** git runs hooks with `GIT_DIR`, `GIT_INDEX_FILE` (and sometimes `GIT_WORK_TREE`)
set. A test that runs `git init` or `git config` in a temporary folder inherits them and
acts on the **real** repository instead - one run set `core.bare=true` on it.

**Fix in the hook**, before it runs the tests:

```bash
unset GIT_DIR GIT_INDEX_FILE GIT_WORK_TREE GIT_PREFIX GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_COMMON_DIR
```

**Fix in test helpers** that call git: pass an environment without those variables
(Python: `env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}`).

**Repair**, with the user's OK (it changes repository config):
`git config --unset core.bare` (or `git config core.bare false`), then `git status` must
work again.

## 2. Commits that do not count on GitHub (author email)

**Recognise it:** the user's contribution graph does not show the commits, or the commit
page shows an unlinked avatar.

1. Check the author email: `git log -5 --format='%h %ae %an' origin/<base>..HEAD`.
2. GitHub links a commit to an account only when the author email is one of that account's
   verified emails (or its `<id>+<login>@users.noreply.github.com` address). Ask the user
   which address to use; do not guess.
3. Fixing future commits needs `git config user.email <address>` in that repository: the
   user's decision, since it changes git config.
4. Fixing existing commits rewrites them. Only on the user's own branch, never the default
   branch, and only with their explicit OK:

   ```bash
   git rebase -r "$(git merge-base HEAD origin/<base>)" --exec 'git commit --amend --no-edit --reset-author'
   git log -5 --format='%h %ae' origin/<base>..HEAD        # every commit shows the new address
   git push --force-with-lease origin <branch>
   ```

   `--reset-author` takes the address from the current `user.email`, so step 3 comes first.

## 3. An automated loop or another session owns the checkout

**Recognise it:** the repository's agent file says a loop or harness runs from this
checkout; `git status` shows changes you did not make; a job log says the source is dirty.

- Do not edit in that checkout. A dirty checkout can stop every job the loop runs.
  Make your own worktree and work there:

  ```bash
  git -C <repo> worktree add <repo>/../<repo>-<task> -b <your-branch> origin/main
  ```

- Changes in the folder that are not yours (another session's uncommitted edits): ask the
  user before any merge, checkout or stash that would touch them. Offer three choices:
  keep them as they are (you work in a worktree), stash them under a named entry
  (`git stash push -u -m "<tag>"`), or merge your work later once they are committed.
- Remove your worktree when done: `git worktree remove <path>`.

## 4. Another agent pushed to main while you worked

**Recognise it:** `git push` is rejected with `fetch first` on a branch several agents push
to directly.

1. `git fetch origin` and list what arrived: `git log --stat HEAD..origin/<branch>`.
2. If any arriving commit touches the files you changed, or a job is running that uses
   those files (a test run, a deploy, a loop), read the incoming changes first and tell the
   user if they conflict in intent, not only in text.
3. Your commits are unpushed, so rebase them: `git pull --rebase origin <branch>`. Resolve
   conflicts file by file (during a rebase `--ours` is the incoming base, `--theirs` is your
   commit).
4. Run the tests again, push, and confirm `git ls-remote` equals local `HEAD`.

## 5. Contributing to a third-party repository

Before the first commit for a repository you do not own (open source, another company):

1. Read `AGENTS.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md` and the PR template, and search
   them for "AI", "LLM", "generated", "Copilot", "agent".
2. Policy forbids AI-generated contributions → tell the user and stop.
3. Policy requires disclosure, a DCO sign-off (`Signed-off-by:`, `git commit -s`), a CLA,
   or an issue first → do exactly that, and tell the user what you did.
4. Follow the repository's own commit style and test commands, not your defaults.
