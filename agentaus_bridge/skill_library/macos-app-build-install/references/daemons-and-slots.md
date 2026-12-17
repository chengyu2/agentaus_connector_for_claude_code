# Background helpers that keep running an old build

Some apps ship a helper: a launch agent, a login item, or a daemon that a supervisor
restarts. Replacing the files at the same path is not always enough.

## Why the old binary keeps running

- A supervisor (launchd, the app's own watchdog) restarts a helper only when it exits; an
  old helper that never exits keeps serving the old code.
- Some supervisors and caches key on the **path**: they notice a new build only when the
  path they launch changes. Overwriting the file in place leaves them running (or
  re-launching) what they already resolved.
- macOS privacy grants attach to the signed identity of the binary that asks; an unsigned or
  ad-hoc helper asks again after each rebuild even when the main app does not.

## Two alternating slots

When a helper only picks up a build whose path changed:

1. Keep two install folders, for example
   `~/Library/Application Support/<Product>/helper-a/` and `.../helper-b/`.
2. Record the active slot in a small file (`.../active-slot`).
3. Install the new helper into the **inactive** slot, sign it with the same identity and
   identifier as the app.
4. Point the supervisor at the new slot (rewrite the launch agent's `ProgramArguments`, or
   the app's setting that names the helper path), then restart it:
   `launchctl kickstart -k gui/$(id -u)/<label>`.
5. Check: `pgrep -lf <helper name>` shows the new slot's path, and its `ps -o lstart` is
   after the install.
6. Flip `active-slot`. The old slot is overwritten on the next build.

## Checks

- `launchctl print gui/$(id -u)/<label> | grep -E 'program|state|pid'` shows what launchd will run.
- `ps -o pid,lstart,comm -p $(pgrep -d, <helper name>)` shows every running copy and its start time.
- `codesign -dr - <helper binary>` must name the same certificate as the app.
- Never `launchctl bootout` or delete another app's launch agent; change only the app you built.
