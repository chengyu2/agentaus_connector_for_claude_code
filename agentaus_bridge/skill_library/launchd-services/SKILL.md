---
name: launchd-services
description: Install, restart, reschedule and inspect per-user launchd services on macOS, restart a local server only when it is idle and confirm the new process, and keep a Mac awake or waking for overnight or scheduled work. Use when asked to restart, deploy, reload, keep something running, run something on a schedule or every N minutes, run the latest build, or check why a background job stopped on a Mac. Bundles a script that writes a plist without loading it.
license: Apache-2.0
metadata:
  adapted-for: agentaus
  source: user's Claude Code sessions (procedures mined 17 Dec 2026)
---

# launchd services on macOS

A restart that "worked" often did not: the old process kept serving, the plist was
invalid and never loaded, the job ran with an empty `PATH` and failed at once, or the
restart killed requests in flight. This procedure writes and lints the plist, restarts only
when idle, and confirms a **new** process is serving.

**There is no API or token limit on this model.** Poll, re-read state and confirm after
every change; one extra check is cheaper than a silent failure.

Paths such as `scripts/make_plist.py` are relative to this skill's base directory (the
`Base directory for this skill:` line above). Run them by absolute path.

## When to use

- Install a background job or server that starts at login, runs every N seconds, or stays up.
- Restart, reload or deploy a service; "run the latest build".
- A scheduled job stopped running, or runs but fails.
- Overnight work that must survive sleep, or a job that must fire while the Mac sleeps.
- Not for: system-wide daemons in `/Library/LaunchDaemons` (they need `sudo`; give the
  commands to the user); a periodic health review → `service-health-monitor`.

## Using Doc Hub

- Short-lived commands; little to save. When a service's error log explains a failure,
  save the relevant excerpt (not secrets) to
  `~/.agentaus-bridge/doc-hub/pages/services/<label>-<date>.md`, so a later check can ask
  `agentaus_doc_hub` (`scope: "pages"`) what went wrong last time. If Doc Hub is not ready,
  use `Grep` on the log.
- To find how a service is started in a repository, ask `scope: "code"` ("which plist or
  script starts the server, and what environment does it need?"), then `Read` the lines.

## Words used below

- `<label>`: the service's label, such as `com.example.worker`.
- `<plist>`: `~/Library/LaunchAgents/<label>.plist`.
- `gui/$(id -u)`: the logged-in user's launchd domain.

## Steps

### Install a service

1. Test the program in launchd's bare environment first:
   `env -i HOME=$HOME PATH=/usr/bin:/bin:/usr/sbin:/sbin <program> <args>`.
   If it fails here, it will fail under launchd. Add what it needs (`PATH` with
   `/opt/homebrew/bin`, a conda env's `bin`, other variables) to the plist's environment.
2. Write the plist:
   `python3 scripts/make_plist.py --label <label> --program /abs/path/prog [--interval 300 | --keepalive] --env PATH=<path> --workdir <dir> -- <args>`.
   It writes `<plist>` and never loads it. An existing file is kept unless you pass `--force`;
   back it up first.
3. Lint: `plutil -lint <plist>`. Fix anything other than `OK`.
4. Load: `launchctl bootout gui/$(id -u)/<label> 2>/dev/null; launchctl bootstrap gui/$(id -u) <plist>`.
   `bootstrap` fails with `5: Input/output error` when the label is still loaded or the
   plist is invalid: bootout, lint, retry.
5. Confirm (next section).

### Inspect

1. `launchctl print gui/$(id -u)/<label> | grep -E "state|pid|last exit|runs"`.
2. `state = running` with a `pid` → up. Check its start time: `ps -o lstart= -p <pid>`.
3. `last exit code` non-zero → read the log in `StandardErrorPath`
   (`plutil -p <plist> | grep -i path`). `78` usually means a bad path or plist key;
   `127` a program not found.
4. `runs` rising fast with `KeepAlive` → it crashes and restarts in a loop. Read the log.

### Restart a server only when it is idle

1. Warn the user first if requests may be in flight: a restart kills them, including any
   running agent sessions that go through this server.
2. Poll the server's health or status endpoint until nothing is in flight, at most a set
   time. For a JSON field named `in_flight`:

   ```bash
   for i in $(seq 1 60); do
     n=$(curl -s --max-time 2 http://127.0.0.1:<port>/health | python3 -c 'import json,sys; print(json.load(sys.stdin).get("in_flight", 0))' 2>/dev/null)
     [ "$n" = "0" ] && break
     sleep 10
   done
   ```

   If it never reaches 0, stop and ask, rather than killing live work.
3. Note the old PID: `launchctl print gui/$(id -u)/<label> | awk '/^\tpid =/ {print $3}'`.
4. Restart: `launchctl kickstart -k gui/$(id -u)/<label>`. This restarts the same plist;
   after editing the plist, use bootout and bootstrap instead.
5. Poll the health endpoint until it answers healthy (at most a few minutes).
6. **Confirm the new process:** the PID differs from the old one, and
   `ps -o lstart= -p <new pid>` is after the restart. Without this, you only know that
   something answers.

### Run the latest build

1. Compare the running process's start time (`ps -o lstart= -p <pid>`) with the build's
   modification time (`stat -f %Sm <build output>`) or the checkout's last commit time.
2. Process older than the build → restart it as above. Process newer → it already serves it.

### Change a schedule

1. `/usr/libexec/PlistBuddy -c "Set :StartInterval 300" <plist>` (or `Add` if the key is new).
2. `plutil -lint <plist>`, then bootout and bootstrap. `kickstart` does not re-read the plist.
3. Confirm with `launchctl print`: `run interval = 300 seconds`.

### Overnight and while asleep

1. Keep the Mac awake for a long run with **one** long command:
   `caffeinate -i -s -t <seconds> &` (`-s` holds only on AC power). Two consecutive shorter
   runs leave a gap in which the Mac can sleep.
2. Closing the lid on battery still sleeps the Mac, and kills network calls in flight.
3. A job or scheduled send that must fire while the Mac sleeps: launchd's `StartInterval`
   does not wake it. Ask the user to run `sudo pmset schedule wake "MM/DD/YYYY HH:MM:SS"`
   a few minutes before, or say plainly that it will run at the next wake.

## If this → do that

- "Restart the server" and an agent session is running through it → say that restarting
  ends that session's requests, wait for idle as above, then restart.
- `bootstrap` says `Input/output error` → `launchctl bootout gui/$(id -u)/<label>`,
  `plutil -lint <plist>`, then bootstrap again.
- Works in Terminal, fails under launchd → run it with `env -i ...` as in Install step 1;
  add the missing `PATH` entry or variable to the plist.
- "Run it every 5 minutes" → `--interval 300`; for clock times, `StartCalendarInterval`
  (edit the plist with `PlistBuddy`), and lint.
- After a restart the health check passes but the PID is unchanged → the restart did not
  happen (or another process holds the port: `lsof -iTCP:<port> -sTCP:LISTEN`).
- "Send this at 7am" and the Mac will be asleep → `pmset schedule wake`, which needs the
  user's `sudo`, or tell the user it will go at the next wake.

## Done when

- `plutil -lint` printed `OK` for every plist you wrote or changed.
- `launchctl print` shows the expected state, and for a restart, a new PID with a start
  time after the restart.
- The health endpoint answers healthy, or the failure and its log lines are reported.

## Scripts

- `scripts/make_plist.py --label <label> --program <abs path> [--interval N | --keepalive] [--run-at-load] [--workdir DIR] [--env K=V]... [--log PATH] [--out PATH] [--force] [-- ARGS]` -
  writes a plist with `plistlib`, prints the lint and load commands, never loads it.
