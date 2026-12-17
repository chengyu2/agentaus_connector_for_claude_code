#!/usr/bin/env bash
# Merge work-package branches, in order, into the integration branch checked out in a
# separate worktree. Stops at the first conflict and prints the conflicted files.
#
# Usage:
#   merge_branches.sh <integration-worktree> <branch> [<branch> ...]
#
# Rules it enforces:
#   - never runs in the repository's main checkout (the first entry of `git worktree list`),
#     which may be serving a live process;
#   - the integration worktree must be clean and not already mid-merge;
#   - each branch is merged with `git merge --no-ff --no-edit`, so each package stays one
#     merge commit; a branch already contained in HEAD is skipped.
#
# Exit status: 0 all merged; 1 a conflict or failed merge (left in progress for you to
# resolve in the integration worktree); 2 bad usage or a refused precondition.

set -u

die() { echo "merge_branches: $*" >&2; exit 2; }

[ $# -ge 2 ] || die "usage: merge_branches.sh <integration-worktree> <branch> [<branch> ...]"
wt=$1
shift
[ -d "$wt" ] || die "no such directory: $wt"

top=$(git -C "$wt" rev-parse --show-toplevel 2>/dev/null) || die "not a git worktree: $wt"
main_wt=$(git -C "$wt" worktree list --porcelain | sed -n '1s/^worktree //p')
top_real=$(cd "$top" && pwd -P)
main_real=$(cd "$main_wt" && pwd -P)
if [ "$top_real" = "$main_real" ]; then
    die "refusing to merge in the main checkout ($main_wt). Make an integration worktree:
  git worktree add <path> -b integration/<name> main"
fi
if git -C "$wt" rev-parse -q --verify MERGE_HEAD >/dev/null; then
    die "a merge is already in progress in $wt; finish it (git commit) or abort it first"
fi
if [ -n "$(git -C "$wt" status --porcelain)" ]; then
    die "the integration worktree has uncommitted changes:
$(git -C "$wt" status --short)"
fi

current=$(git -C "$wt" branch --show-current)
echo "Integration worktree: $top"
echo "Integration branch:   ${current:-(detached HEAD)}"

remaining=("$@")
for branch in "$@"; do
    remaining=("${remaining[@]:1}")
    git -C "$wt" rev-parse -q --verify "$branch^{commit}" >/dev/null \
        || die "no such branch or commit: $branch"
    if git -C "$wt" merge-base --is-ancestor "$branch" HEAD; then
        echo "already merged: $branch"
        continue
    fi
    if output=$(git -C "$wt" merge --no-ff --no-edit "$branch" 2>&1); then
        echo "merged: $branch ($(git -C "$wt" rev-parse --short HEAD))"
        continue
    fi
    conflicted=$(git -C "$wt" diff --name-only --diff-filter=U)
    if [ -n "$conflicted" ]; then
        echo "CONFLICT merging $branch. Conflicted files:"
        echo "$conflicted" | sed 's/^/  /'
        echo "Resolve them in $top keeping both sides' intent, run the tests, then 'git commit'."
    else
        echo "FAILED merging $branch (no conflicted files; git said):"
        echo "$output" | sed 's/^/  /'
    fi
    if [ ${#remaining[@]} -gt 0 ]; then
        echo "Then continue with: $0 $wt ${remaining[*]}"
    fi
    exit 1
done
echo "All ${#} branch(es) merged. Now run the full gate in $top."
