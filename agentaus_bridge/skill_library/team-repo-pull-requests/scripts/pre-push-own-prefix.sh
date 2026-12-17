#!/usr/bin/env bash
# pre-push hook: refuse any push whose destination is not a branch under your own prefix.
#
# Install (in the repository you work in; ask first if a pre-push hook already exists):
#   hooks=$(git rev-parse --git-path hooks)
#   cp pre-push-own-prefix.sh "$hooks/pre-push" && chmod +x "$hooks/pre-push"
#   git config hooks.ownPrefix "<your-prefix>"        # e.g. jdoe -> only refs/heads/jdoe/... may be pushed
#
# The prefix comes from $OWN_PUSH_PREFIX if set, else from `git config hooks.ownPrefix`.
# With no prefix set, every push is refused: a hook that silently allows everything protects nothing.
#
# git runs a pre-push hook with two arguments (remote name, remote URL) and one stdin line per ref:
#   <local ref> <local sha> <remote ref> <remote sha>
# A delete has an all-zero local sha; it is checked like any other push.
#
# Test without pushing:
#   pre-push-own-prefix.sh --check refs/heads/jdoe/ABC-1-fix      # exit 0 = allowed, 1 = refused
#
# Exit 0 = every ref allowed; 1 = at least one ref refused (git then pushes nothing).

set -u

usage() { awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "$0"; }

prefix=${OWN_PUSH_PREFIX:-}
if [ -z "$prefix" ]; then
  prefix=$(git config --get hooks.ownPrefix 2>/dev/null || true)
fi
prefix=${prefix%/}

case "${1:-}" in
  -h|--help) usage; exit 0 ;;
esac

if [ -z "$prefix" ]; then
  echo "pre-push-own-prefix: no prefix set. Run: git config hooks.ownPrefix <your-prefix>" >&2
  echo "pre-push-own-prefix: (or set OWN_PUSH_PREFIX). Refusing the push." >&2
  exit 1
fi

allowed() {
  case "$1" in
    "refs/heads/$prefix/"?*) return 0 ;;
    *) return 1 ;;
  esac
}

if [ "${1:-}" = "--check" ]; then
  ref=${2:-}
  case "$ref" in refs/*) ;; *) ref="refs/heads/$ref" ;; esac
  if allowed "$ref"; then echo "allowed: $ref"; exit 0; fi
  echo "refused: $ref is outside refs/heads/$prefix/" >&2
  exit 1
fi

status=0
while read -r local_ref local_sha remote_ref remote_sha; do
  [ -n "${remote_ref:-}" ] || continue
  if allowed "$remote_ref"; then
    continue
  fi
  case "$local_sha" in
    *[!0]*) what="push to" ;;
    *) what="delete" ;;
  esac
  echo "pre-push-own-prefix: refused to $what $remote_ref - only refs/heads/$prefix/... may be pushed from here." >&2
  status=1
done

if [ "$status" -ne 0 ]; then
  echo "pre-push-own-prefix: someone else's branch, the default branch and tags are changed through a pull request or by their owner, not by this push." >&2
fi
exit "$status"
