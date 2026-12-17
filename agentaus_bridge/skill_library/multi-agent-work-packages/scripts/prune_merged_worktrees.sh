#!/usr/bin/env bash
# Remove linked git worktrees (and their branches) whose branch is already contained in a
# base branch. Anything else is kept and listed with the reason.
#
# Usage:
#   prune_merged_worktrees.sh [--dry-run] [--base main] [--repo DIR]
#
# Kept, never removed:
#   - the main checkout, and the worktree you run this from;
#   - a worktree on a detached HEAD, or on the base branch itself;
#   - a worktree whose branch has commits the base does not contain;
#   - a worktree with uncommitted or untracked files, or a locked one
#     (`git worktree remove` without --force refuses both).
#
# Exit status: 0 on success (including "nothing to remove"); 2 bad usage.

set -u

dry_run=0
base=main
repo=.
while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) dry_run=1 ;;
        --base) base=${2:?--base needs a branch}; shift ;;
        --repo) repo=${2:?--repo needs a directory}; shift ;;
        -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
        *) echo "prune_merged_worktrees: unknown argument $1" >&2; exit 2 ;;
    esac
    shift
done

git -C "$repo" rev-parse -q --verify "$base^{commit}" >/dev/null \
    || { echo "prune_merged_worktrees: no such base branch: $base" >&2; exit 2; }
here=$(git -C "$repo" rev-parse --show-toplevel 2>/dev/null)
here_real=$( [ -n "$here" ] && cd "$here" && pwd -P )

[ $dry_run -eq 1 ] || git -C "$repo" worktree prune

removed=0
kept=0
first=1
path=""
branch=""
locked=0

consider() {
    # Decide for the worktree block just read: $path, $branch, $locked.
    [ -n "$path" ] || return 0
    if [ $first -eq 1 ]; then
        first=0
        echo "keep    $path (main checkout)"
        return 0
    fi
    local real
    real=$(cd "$path" 2>/dev/null && pwd -P)
    if [ -z "$real" ]; then
        echo "keep    $path (directory missing; 'git worktree prune' clears it)"
        kept=$((kept + 1)); return 0
    fi
    if [ "$real" = "$here_real" ]; then
        echo "keep    $path (you are running from it)"
        kept=$((kept + 1)); return 0
    fi
    if [ -z "$branch" ]; then
        echo "keep    $path (detached HEAD)"
        kept=$((kept + 1)); return 0
    fi
    if [ "$branch" = "$base" ]; then
        echo "keep    $path (on $base itself)"
        kept=$((kept + 1)); return 0
    fi
    if ! git -C "$repo" merge-base --is-ancestor "refs/heads/$branch" "$base"; then
        echo "keep    $path ($branch has $(git -C "$repo" rev-list --count "$base..refs/heads/$branch") commit(s) not in $base)"
        kept=$((kept + 1)); return 0
    fi
    if [ $locked -eq 1 ]; then
        echo "keep    $path ($branch is merged, but the worktree is locked)"
        kept=$((kept + 1)); return 0
    fi
    if [ $dry_run -eq 1 ]; then
        echo "remove  $path ($branch is merged into $base) [dry run]"
        removed=$((removed + 1)); return 0
    fi
    if out=$(git -C "$repo" worktree remove "$path" 2>&1); then
        git -C "$repo" branch -D "$branch" >/dev/null
        echo "removed $path and branch $branch"
        removed=$((removed + 1))
    else
        echo "keep    $path (merged, but git refused to remove it: $(echo "$out" | head -1))"
        kept=$((kept + 1))
    fi
}

while IFS= read -r line; do
    case "$line" in
        "worktree "*) path=${line#worktree } ;;
        "branch refs/heads/"*) branch=${line#branch refs/heads/} ;;
        locked*) locked=1 ;;
        "")
            consider
            path=""; branch=""; locked=0 ;;
    esac
done < <(git -C "$repo" worktree list --porcelain; echo)

if [ $dry_run -eq 1 ]; then
    echo "Dry run: would remove $removed, keep $kept (besides the main checkout)."
else
    echo "Removed $removed, kept $kept (besides the main checkout)."
fi
