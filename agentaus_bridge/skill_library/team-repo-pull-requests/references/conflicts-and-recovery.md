# Conflicts, rewrites and recovery

## Contents

1. `--ours` and `--theirs` flip during a rebase
2. Resolving conflicts on your own branch
3. zsh traps in git and API scripts
4. Add a ticket key to unpushed commits
5. Restore a branch from its old SHA

## 1. `--ours` and `--theirs` flip during a rebase

| Operation in progress | `--ours` / `:2:` is | `--theirs` / `:3:` is |
| --- | --- | --- |
| `git merge origin/dev` on your branch | your branch | `origin/dev` |
| `git rebase origin/dev` on your branch | `origin/dev` plus the commits already replayed (the **base**) | **your commit** being replayed |
| `git cherry-pick <sha>` | the current branch | the picked commit |

A script that assumed merge semantics during a rebase took "ours" to mean "my change". It
kept the base side for every conflict: one PR's commits were replayed as empty, and two
other PRs filled with changes that reverted their own work. So:

1. Before resolving, run `git status`: it names the operation (`rebase in progress`,
   `You have unmerged paths` during a merge).
2. Never script `git checkout --ours/--theirs` over many files. Resolve file by file and
   read the result (`git diff --cached <file>`).
3. After a rebase, compare the branch with its old tip:
   `git diff <old tip> HEAD -- . ':!<files the base changed>'` should be empty, and
   `git log --oneline origin/<target>..HEAD` should list every original commit.
4. On a branch others have pulled, merge the base in instead of rebasing.

## 2. Resolving conflicts on your own branch

1. `git fetch origin` and `git merge origin/<target>` on your branch.
2. For each conflicted file (`git diff --name-only --diff-filter=U`): open it, keep both
   intents, remove every marker. `grep -n '^<<<<<<<\|^=======\|^>>>>>>>' <file>` must print nothing.
3. Run the project's tests. Commit the merge with the default message. Push (fast-forward).
4. If a conflict is in code you do not understand → stop and ask the user, naming the
   file, both sides, and the commits that introduced them (`git log --merge -p <file>`).

## 3. zsh traps in git and API scripts

The user's shell is often zsh, which differs from bash:

- `$var:r`, `$var:h`, `$var:t`, `$var:e` are **modifiers** in zsh. `git push origin "$old:refs/heads/x"`
  becomes `$old` with its "extension" removed, followed by `efs/heads/x`. Always brace:
  `"${old}:refs/heads/x"`.
- Unquoted `$list` is **not** split on spaces in zsh, so `set -- $list` and
  `for x in $list` loop once over the whole string. Use an array (`items=(a b c)`;
  `for x in "${items[@]}"`) or run the script with `bash`.
- `!` inside double quotes can trigger history expansion in an interactive zsh.
- Inline JSON in `curl -d '{"a": "..."}'` broke on quotes and `$`. Write the JSON to a file
  with a quoted heredoc (`<<'EOF'`) or `jq -n`, and send it with `--data @file`.
- When a snippet must run the same everywhere, put it in a file with `#!/usr/bin/env bash`
  and run it with `bash file.sh`.

## 4. Add a ticket key to unpushed commits

Only for commits that are yours, on your branch, and not yet pushed. Ask the user first:
this rewrites the commits.

```bash
git log --oneline origin/<target>..HEAD          # the commits to reword; none may be on the remote
git rebase "$(git merge-base HEAD origin/<target>)" --exec 'msg=$(git log -1 --format=%B); case "$msg" in ABC-123*) ;; *) git commit --amend -m "ABC-123 $msg" ;; esac'
git log --format=%s origin/<target>..HEAD        # every subject now starts with the key
```

Replace `ABC-123` with the real key. Rebasing onto the merge base rewords the commits without moving them onto a newer base. If any of these commits were already pushed, stop:
that needs a force-push of a shared branch, which is the user's call.

## 5. Restore a branch from its old SHA

When a branch was damaged (commits lost, wrong force-push, emptied by a bad rebase):

1. Stop all further pushes. Tell the user what happened and which branch.
2. Find the last good SHA, in this order:
   - your own `git reflog` / `git reflog show origin/<branch>` (the remote-tracking ref
     remembers what it pointed to before your push);
   - the PR page or API: the PR's previous source commit, or the commit list of the PR;
   - a teammate's clone (`git rev-parse origin/<branch>` on their machine).
3. Check it: `git log --oneline -5 <good sha>` shows the expected commits.
4. With the user's OK (and the branch owner's, if it is not yours), push it back only if
   the branch still points at the bad SHA you expect:

   ```bash
   git push --force-with-lease=refs/heads/<branch>:<bad sha> origin "<good sha>:refs/heads/<branch>"
   ```

5. Confirm: `git ls-remote origin refs/heads/<branch>` prints the good SHA, and the PR's
   diff is back to what it was.
