---
name: service-health-monitor
description: Run a periodic health check on a long-running autonomous service or agent fleet - deploy state, process table, zombie processes, disk space, a clean live checkout, and the results since the last check - then fix config or data, file precise issues for code, and report in a few lines with numbers. Use when asked how is it going, for an hourly or daily status, to check on a bot, service or agent loop, or when work has silently stopped. Bundles a read-only snapshot script that prints the numbers as Markdown.
license: Apache-2.0
metadata:
  adapted-for: agentaus
  source: user's Claude Code sessions (procedures mined 17 Dec 2026)
---

# Service health monitor

A service that runs on its own fails quietly: jobs pile up as failures, the process table
fills with zombies, the disk fills until the agent cannot write its own temp files. A check
that only asks "is the process up?" misses all of it. This procedure reads the numbers,
ranks the failures, fixes what is safe to fix, and files the rest precisely.

**There is no API or token limit on this model.** Read every log since the last check, and
cross-check a root cause from a second angle before acting on it.

Paths such as `scripts/health_snapshot.sh` are relative to this skill's base directory (the
`Base directory for this skill:` line above). Run them by absolute path.

## When to use

- "How's it going?", "status?", an hourly or daily check on a bot, service or agent fleet.
- Work has stopped, no new results, the queue is not moving.
- Not for: installing or restarting the service → `launchd-services`; diagnosing the
  Agentaus bridge itself → `bridge-diagnose`.

## Using Doc Hub

- **Save each check:** run the snapshot with `--save <service>-health`. It writes the table
  to `~/.agentaus-bridge/doc-hub/pages/<service>-health/<UTC stamp>-health.md`.
- **Save the ranked failures** and the issue texts you filed as Markdown in the same folder
  (`<stamp>-failures.md`, mode 0600, no tokens, keys or customer data from the logs).
- **Next check:** ask `agentaus_doc_hub` with `scope: "pages"`, such as "how many failures
  did the last three health checks of the queue service report, and for what reasons?",
  instead of re-reading old logs. Use it to say whether a number is rising.
- **Code questions:** `scope: "code"` for "where is the dirty-checkout check implemented?"
  before filing an issue; then `Read` the cited lines.
- **Not ready** (still ingesting): use `Grep` over the saved pages and logs now.

## Steps

1. **Find the time of the last check.** Look for your previous report in this conversation
   or in the saved pages. Without one, use the last hour.
2. **Deploy state.** Find which build is live and whether a newer candidate exists:
   - the live checkout's `git log -1 --oneline` against `main` or the release tag;
   - any candidate, canary or rollback markers the service keeps (state files, log lines
     such as `rolled back`, `promoted`);
   - the process start time (`ps -o lstart= -p <pid>`) against the build's modification
     time. An older process is still serving old code.
3. **Snapshot the machine** (read-only):
   `bash scripts/health_snapshot.sh --checkout <live checkout> --label <launchd label> --save <service>-health`.
   It reports:
   - user processes against `sysctl kern.maxprocperuid`;
   - zombies and their parents (`ps -axo ppid,stat | awk '$2 ~ /Z/'`);
   - `df -h /System/Volumes/Data`;
   - `git status --porcelain` of the live checkout, which **must be empty**;
   - each launchd service's state, PID, start time, last exit code and run count.
4. **Read the results since the last check.** Open the service's result log or results
   file. Count outcomes. Group failures by reason (normalise IDs, paths and times out of the
   message first) and rank the reasons by count.
5. **Investigate every reason that failed 3 or more times.**
   - Find the root cause, not the symptom: read the full error of one example.
   - Check it against the **live** state before acting: the running process, the actual
     config file, the actual disk. A log line can be about an earlier state.
   - Before killing anything that looks duplicated, check each process's command line and
     working directory: `ps -o pid,lstart,command -p <pid>` and
     `lsof -a -p <pid> -d cwd`. "Duplicate" loops may be loops for different projects.
6. **Fix what is config or data.**
   - Back up first: `cp <file> <file>.bak.$(date +%Y%m%d%H%M%S)`.
   - Make the smallest change; record what you changed and why.
   - Never edit, format or run tools that write in the live checkout.
7. **File an issue for anything in code.** Include:
   - the symptom with counts and the time range;
   - one full example error;
   - the root cause, with `path:line`;
   - the exact edit (current lines and replacement) and the test that would prove it.
8. **Report in 3-6 lines**, using the template below. Numbers, not adjectives.

## Report template

```text
<service>: <OK | DEGRADED | DOWN> - <n> jobs since <time>, <ok> ok, <failed> failed.
Top failures: <reason> x<n>, <reason> x<n>.
Machine: <procs>/<limit> processes, <z> zombies, disk <pct>% used, checkout clean|DIRTY.
Fixed: <what you changed, with the backup path> | none.
Filed: <issue link or title> | none.
```

## If this → do that

- The live checkout shows modified files → something wrote into it (a formatter, a helper,
  a manual edit). Find what, save the diff (`git diff > /tmp/live-diff.patch`), and ask
  before discarding it. Jobs that refuse a dirty tree will all fail until it is clean.
- Every job fails with the same "dirty working tree" reason and process starts spike →
  the same cause; a retry loop on a dirty tree once made ~2,000 starts an hour and hit a
  `forkpty` failure. Clean the tree first, then the process count falls.
- Processes near `kern.maxprocperuid` → find the parent with the most children
  (`ps -axo ppid= | sort | uniq -c | sort -rn | head`), read what it is, then decide.
- Zombies piling up under one parent → the parent is not reaping its children; restarting
  that parent clears them. File the code issue too.
- Disk over 95% and the agent fails with `ENOSPC` → delete only build caches that no
  running build uses: `target/`, `incremental/`, `.pytest_cache`, `node_modules/.cache`.
  Check with `lsof +D <dir>` or the process list first. Never delete data, results or logs
  you have not read.
- A cleanup command fails with `zsh: no matches found` → the glob matched nothing and zsh
  aborted the whole command. Use `find <dir> -name '<pattern>' -prune` and act on its output.
- No results since the last check, and the service shows `running` → the loop is stuck:
  read the last 50 log lines and the process's CPU time (`ps -o time= -p <pid>`) twice, a
  minute apart.
- The service is down with last exit code 78 or 127 → a config or path problem; read its
  error log before restarting it.

## Done when

- The snapshot ran, and its numbers are in the report.
- Every failure reason with 3 or more occurrences has a cause, a fix, or a filed issue.
- Every config change has a backup path.
- The report is 3-6 lines with counts and a time range.

## Scripts

- `scripts/health_snapshot.sh [--checkout DIR]... [--label LABEL]... [--disk PATH] [--save TOPIC]` -
  read-only Markdown table with `ok`, `WARN` or `FAIL` per row; exit 1 if any row is `FAIL`.
  `--save` also writes the table into the Doc Hub pages folder (mode 0600).
