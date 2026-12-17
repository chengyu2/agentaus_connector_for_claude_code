# Share scan before the first push of a new repository

Adapted from govbot's "Keep the repo shareable" rule and `scripts/share-scan.py`
(MIT License, govbot contributors), generalised.

A new repository's first push publishes its **whole history**, not only the last commit.
Task A's secret check looks at one diff; this scan looks at every commit about to leave the
machine, for secrets and for details that identify machines, networks or people.

## When to run it

- Before the first push of a repository that has never been pushed, or to a new remote.
- Before making a private repository public.
- Before pushing a branch that imported files from another project or from your home folder.

## What to look for

| Kind | Pattern (extended regex) | Placeholder to use instead |
| --- | --- | --- |
| Private keys | `BEGIN [A-Z ]*PRIVATE KEY` | none - remove the file |
| Cloud and API tokens | `AKIA[0-9A-Z]{16}`, `ghp_[A-Za-z0-9]{20,}`, `github_pat_`, `sk-[A-Za-z0-9_-]{20,}`, `xox[bap]-`, `glpat-` | an environment variable name |
| Passwords in config | `(password|passwd|secret|token)[\"' ]*[:=][\"' ]*[^\"' ]{6,}` | `${VAR}` or a secret manager reference |
| macOS home paths with a real user name | `/Users/[a-z][A-Za-z0-9._-]*` (ignore `/Users/Shared`, `/Users/<you>`) | `~` or `/Users/<you>` |
| Windows home paths | `C:\\Users\\[A-Za-z][A-Za-z0-9._-]*` | `C:\Users\<you>` |
| Linux home paths | `/home/[a-z][a-z0-9._-]*` | `~` or `/home/<you>` |
| Tailnet / CGNAT addresses | `100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.[0-9]+\.[0-9]+` | `100.64.0.x` |
| Tailnet names | `[a-z0-9-]+\.ts\.net` | `<tailnet>.ts.net` |
| Private LAN addresses | `(10|192\.168|172\.(1[6-9]|2[0-9]|3[01]))\.[0-9]+\.[0-9]+` | `192.0.2.x` (documentation range) |
| Real hostnames, user names, account ids | the user's private denylist (below) | `build-worker`, `prod-db`, `<account-id>` |

Private names (machine names, the company's internal domains, customer names) must not be
written into the scan itself, or the scan leaks them. Keep them one regex per line in a file
outside the repository, for example `~/.config/share-denylist.txt`, and ask the user to add
to it.

## Steps

1. Choose the range: a brand-new repository → every commit (`--all`); a new branch on an
   existing remote → `origin/main..HEAD`.
2. Scan the added lines of every commit in the range (bash):

   ```bash
   range="--all"            # or: origin/main..HEAD
   pats='BEGIN [A-Z ]*PRIVATE KEY|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}|github_pat_|sk-[A-Za-z0-9_-]{20,}|xox[bap]-|glpat-|/Users/[a-z][A-Za-z0-9._-]*|/home/[a-z][a-z0-9._-]*|100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.[0-9]+\.[0-9]+|[a-z0-9-]+\.ts\.net'
   git log -p --no-color --format='commit %H' $range \
     | grep -E '^(commit |\+\+\+ b/|\+)' \
     | awk '/^commit /{c=$2} /^\+\+\+ b\//{f=substr($0,7)} /^\+[^+]/{print c" "f": "substr($0,2)}' \
     | grep -E "$pats" | grep -vE '/Users/(Shared|<you>)|share-scan-ok' | head -50
   [ -f ~/.config/share-denylist.txt ] && git log -p --no-color $range | grep -inEf ~/.config/share-denylist.txt | head -50
   ```

3. If `gitleaks` is installed, run it too over the same history
   (`gitleaks git --log-opts="$range" .`, or `gitleaks detect` on older versions).
4. Every hit → decide with the user: a placeholder, a `.gitignore`d local file for the
   real value (for example `local/` or `~/.config/<project>/`), or a documented exception
   marked `share-scan-ok` on that line.
5. A secret already in history is **not** fixed by a new commit that deletes it. Tell the
   user: rotate the secret, and rewrite history before the first push only with their OK.
6. Done when the scan prints nothing (or only accepted exceptions) and gitleaks, if run,
   finds nothing.
