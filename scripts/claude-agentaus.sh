#!/usr/bin/env bash
# Launch Claude Code pointed at the local Agentaus bridge.
#
# Agentaus appears in the /model picker ALONGSIDE the built-in Claude models.
# Switch at any time inside the session with:  /model agentaus
#
# Any argument you pass is forwarded to `claude`, e.g.
#   ./scripts/claude-agentaus.sh --model agentaus
set -euo pipefail

BRIDGE_URL="${BRIDGE_URL:-http://127.0.0.1:8787}"

if ! HEALTH="$(curl -sf -m 3 "${BRIDGE_URL}/healthz")"; then
  echo "The bridge is not answering on ${BRIDGE_URL}." >&2
  echo "Start it first:  ./scripts/start-bridge.sh" >&2
  exit 1
fi
# The window the bridge works to. It is configured in one place,
# agentaus_bridge/config.py (AGENTAUS_CONTEXT_WINDOW), and read from the running bridge
# rather than written here, so the two cannot drift apart.
AGENTAUS_WINDOW="$(printf '%s' "${HEALTH}" | sed -n 's/.*"context_limit": *\([0-9][0-9]*\).*/\1/p')"

# Point Claude Code at the bridge instead of api.anthropic.com.
export ANTHROPIC_BASE_URL="${BRIDGE_URL}"

# Add Agentaus to the /model picker next to Opus / Sonnet / Haiku.
export ANTHROPIC_CUSTOM_MODEL_OPTION="agentaus"
export ANTHROPIC_CUSTOM_MODEL_OPTION_NAME="Agentaus (Trellis Data)"
export ANTHROPIC_CUSTOM_MODEL_OPTION_DESCRIPTION="Sovereign Australian model, served via the local Agentaus bridge"

# Claude Code does not recognise the id `agentaus` and would assume a 1M-token window,
# compacting later than the bridge's window allows. CLAUDE_CODE_MAX_CONTEXT_TOKENS
# corrects that for unrecognised ids only - unless DISABLE_COMPACT is set, when Claude Code
# applies it to every model and Opus or Sonnet would stop at Agentaus's window too. So it is set here,
# for this one session, never in a settings file, and left out when DISABLE_COMPACT is set
# in the shell or named in a settings file the session reads. A value you set yourself wins.
#
# Where Claude Code looks: .claude/settings.json in the folder it starts in, and
# .claude/settings.local.json there or - on macOS and Linux, started below the top of a
# git repository - at the repository's root (the main checkout, for a linked worktree).
# So the local file is checked in all three places; one too many only leaves the window
# to the bridge. scripts/claude-agentaus.ps1 checks the same files.
project_roots() {
  git rev-parse --show-toplevel 2>/dev/null || true
  git worktree list --porcelain 2>/dev/null | sed -n '1s/^worktree //p' || true
}
compact_disabled() {
  case "$(printf '%s' "${DISABLE_COMPACT:-}" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')" in
    1|true|yes|on) return 0 ;;
  esac
  local files=("${CLAUDE_CONFIG_DIR:-${HOME}/.claude}/settings.json"
               .claude/settings.json .claude/settings.local.json)
  local root
  while IFS= read -r root; do
    [ -n "$root" ] && files+=("$root/.claude/settings.local.json")
  done < <(project_roots)
  grep -qs '"DISABLE_COMPACT"' "${files[@]}"
}
if [ -z "${CLAUDE_CODE_MAX_CONTEXT_TOKENS:-}" ]; then
  if compact_disabled; then
    echo "DISABLE_COMPACT is set, so Claude Code is not told Agentaus's context window" \
         "(it would cap Claude models too); the bridge trims long Agentaus conversations instead." >&2
  elif [ -z "${AGENTAUS_WINDOW}" ] || [ "${AGENTAUS_WINDOW}" = 0 ]; then
    echo "The bridge did not report its context window (update and restart it), so Claude Code" \
         "is not told it; the bridge trims long Agentaus conversations instead." >&2
  else
    export CLAUDE_CODE_MAX_CONTEXT_TOKENS="${AGENTAUS_WINDOW}"
  fi
fi

# NOTE: do NOT set CLAUDE_CODE_ATTRIBUTION_HEADER=0 here. Behind a custom
# ANTHROPIC_BASE_URL it also strips the block from auto-mode permission-classifier
# requests, which the API then declines with 401 and auto mode breaks on every
# action. The block is a few dozen tokens; letting it through is the cheap side.

# Deliberately NOT setting ANTHROPIC_AUTH_TOKEN / ANTHROPIC_API_KEY here: leaving
# them unset keeps your claude.ai subscription login active, so Claude models still
# work through the bridge's passthrough while Agentaus is billed to its own key.

exec claude "$@"
