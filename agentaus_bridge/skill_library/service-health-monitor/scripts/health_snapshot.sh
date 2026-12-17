#!/usr/bin/env bash
# Read-only health snapshot of a machine running a long-lived service or agent fleet,
# printed as a Markdown table. It changes nothing.
#
# Usage:
#   health_snapshot.sh [--checkout DIR]... [--label LAUNCHD_LABEL]... [--disk PATH]
#                      [--save TOPIC]
#
#   --checkout DIR   a live checkout a service runs from; `git status --porcelain` must be empty
#   --label LABEL    a per-user launchd service to report (state, pid, last exit, runs)
#   --disk PATH      the volume to report (default /System/Volumes/Data, else /)
#   --save TOPIC     also write the table as Markdown (mode 0600) to
#                    <doc hub dir>/pages/<TOPIC>/<UTC stamp>-health.md, so later turns and
#                    helpers can search past snapshots with agentaus_doc_hub (scope pages).
#                    The doc hub dir is $AGENTAUS_DOC_HUB_DIR or ~/.agentaus-bridge/doc-hub.
#
# Status column: ok, WARN or FAIL. Exit status 1 if any row is FAIL, else 0.

set -u

checkouts=()
labels=()
disk=""
save=""
while [ $# -gt 0 ]; do
    case "$1" in
        --checkout) checkouts+=("${2:?--checkout needs a directory}"); shift ;;
        --label) labels+=("${2:?--label needs a launchd label}"); shift ;;
        --disk) disk=${2:?--disk needs a path}; shift ;;
        --save) save=${2:?--save needs a topic name}; shift ;;
        -h|--help) sed -n '2,19p' "$0"; exit 0 ;;
        *) echo "health_snapshot: unknown argument $1" >&2; exit 2 ;;
    esac
    shift
done

rows=""
failed=0
row() {  # row <check> <value> <status>
    rows="${rows}| $1 | $2 | $3 |
"
    [ "$3" = "FAIL" ] && failed=1
    return 0
}

# --- processes --------------------------------------------------------------------------
uid=$(id -u)
nproc=$(ps -U "$uid" -o pid= 2>/dev/null | wc -l | tr -d ' ')
limit=$(sysctl -n kern.maxprocperuid 2>/dev/null || ulimit -u)
case "$limit" in ''|*[!0-9]*) limit="" ;; esac
if [ -n "$limit" ] && [ "$limit" -gt 0 ]; then
    pct=$((nproc * 100 / limit))
    status=ok
    [ $pct -ge 70 ] && status=WARN
    [ $pct -ge 90 ] && status=FAIL
    row "User processes" "$nproc of $limit allowed ($pct%)" "$status"
else
    row "User processes" "$nproc (limit unknown)" ok
fi

# --- zombies ----------------------------------------------------------------------------
zombie_parents=$(ps -axo ppid=,stat= 2>/dev/null | awk '$2 ~ /Z/ {print $1}' | sort | uniq -c | sort -rn)
if [ -z "$zombie_parents" ]; then
    row "Zombie processes" "0" ok
else
    total=$(echo "$zombie_parents" | awk '{s += $1} END {print s}')
    detail=$(echo "$zombie_parents" | head -5 | while read -r count ppid; do
        name=$(ps -o comm= -p "$ppid" 2>/dev/null | sed 's#.*/##')
        printf '%s x%s (parent %s), ' "${name:-gone}" "$count" "$ppid"
    done)
    status=WARN
    [ "$total" -ge 100 ] && status=FAIL
    row "Zombie processes" "$total: ${detail%, }" "$status"
fi

# --- disk -------------------------------------------------------------------------------
if [ -z "$disk" ]; then
    disk=/System/Volumes/Data
    [ -d "$disk" ] || disk=/
fi
read -r size used avail capacity < <(df -h "$disk" 2>/dev/null | awk 'NR==2 {print $2, $3, $4, $5}')
if [ -n "${capacity:-}" ]; then
    used_pct=${capacity%\%}
    status=ok
    [ "$used_pct" -ge 85 ] && status=WARN
    [ "$used_pct" -ge 95 ] && status=FAIL
    row "Disk $disk" "$capacity used, $avail free of $size" "$status"
else
    row "Disk $disk" "df failed" WARN
fi

# --- live checkouts ---------------------------------------------------------------------
for dir in ${checkouts[@]+"${checkouts[@]}"}; do
    if ! changes=$(git -C "$dir" status --porcelain 2>/dev/null); then
        row "Checkout $dir" "not a git checkout" FAIL
        continue
    fi
    head=$(git -C "$dir" log -1 --format='%h %cr' 2>/dev/null)
    if [ -z "$changes" ]; then
        row "Checkout $dir" "clean, HEAD $head" ok
    else
        n=$(echo "$changes" | wc -l | tr -d ' ')
        first=$(echo "$changes" | head -3 | sed 's/^...//' | tr '\n' ' ')
        row "Checkout $dir" "$n changed path(s): $first" FAIL
    fi
done

# --- launchd services -------------------------------------------------------------------
for label in ${labels[@]+"${labels[@]}"}; do
    if ! info=$(launchctl print "gui/$uid/$label" 2>/dev/null); then
        row "Service $label" "not loaded" FAIL
        continue
    fi
    state=$(echo "$info" | awk -F' = ' '/^\tstate = / {print $2; exit}')
    pid=$(echo "$info" | awk -F' = ' '/^\tpid = / {print $2; exit}')
    last=$(echo "$info" | awk -F' = ' '/last exit code = / {print $2; exit}')
    runs=$(echo "$info" | awk -F' = ' '/^\truns = / {print $2; exit}')
    started=""
    [ -n "$pid" ] && started=$(ps -o lstart= -p "$pid" 2>/dev/null | sed 's/  */ /g; s/ *$//')
    status=ok
    case "$last" in ''|0|"(never exited)") ;; *) status=WARN ;; esac
    row "Service $label" "state ${state:-?}, pid ${pid:-none}${started:+ since $started}, last exit ${last:-?}, runs ${runs:-?}" "$status"
done

stamp=$(date -u +%Y-%m-%dT%H:%M:%SZ)
report="## Health snapshot ($stamp)

| Check | Value | Status |
| --- | --- | --- |
${rows}"
printf '%s' "$report"

if [ -n "$save" ]; then
    topic=$(echo "$save" | tr 'A-Z' 'a-z' | tr -c 'a-z0-9-\n' '-' | sed 's/^-*//; s/-*$//')
    hub=${AGENTAUS_DOC_HUB_DIR:-$HOME/.agentaus-bridge/doc-hub}
    dir="$hub/pages/${topic:-health}"
    mkdir -p "$dir" && chmod 700 "$dir"
    file="$dir/$(date -u +%Y%m%dT%H%M%SZ)-health.md"
    (umask 077; printf '%s' "$report" > "$file")
    echo
    echo "Saved: $file"
fi

exit $failed
