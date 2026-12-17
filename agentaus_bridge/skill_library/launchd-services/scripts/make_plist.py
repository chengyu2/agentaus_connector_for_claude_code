#!/usr/bin/env python3
"""Write a per-user launchd agent plist. It never loads it.

Usage:
    make_plist.py --label com.example.worker --program /abs/path/to/program
                  [--interval SECONDS | --keepalive] [--run-at-load]
                  [--workdir DIR] [--env KEY=VALUE]... [--log PATH]
                  [--out PATH] [-- ARG ...]

- `--interval N` runs the program every N seconds (`StartInterval`).
- `--keepalive` restarts it whenever it exits (`KeepAlive`), with a 10-second throttle.
- With neither, the job runs only when started (`launchctl kickstart`) or at load with
  `--run-at-load`.
- Arguments after `--` are passed to the program.
- launchd gives a job almost no environment: pass `--env PATH=...` and anything else the
  program needs. Test it first with `env -i HOME=$HOME PATH=... program`.
- `--log` sets both StandardOutPath and StandardErrorPath (default
  ~/Library/Logs/<label>.log).
- `--out` defaults to ~/Library/LaunchAgents/<label>.plist. An existing file is not
  overwritten unless `--force` is given.

After writing, it prints the commands to lint and load the plist. Run them yourself.
Standard library only.
"""

from __future__ import annotations

import argparse
import os
import plistlib
import re
import sys

LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def build(label: str, program: str, args: list[str], interval: int | None = None,
          keepalive: bool = False, run_at_load: bool = False, workdir: str | None = None,
          env: dict[str, str] | None = None, log: str | None = None) -> dict:
    """The plist dictionary. Raises ValueError on an invalid combination."""
    if not LABEL_RE.match(label):
        raise ValueError(f"label {label!r}: use letters, digits, '.', '_' and '-' "
                         "(reverse-DNS style, such as com.example.worker)")
    if not os.path.isabs(program):
        raise ValueError(f"program {program!r} must be an absolute path; launchd does not "
                         "search PATH")
    if interval is not None and keepalive:
        raise ValueError("choose --interval or --keepalive, not both")
    if interval is not None and interval < 1:
        raise ValueError("--interval must be at least 1 second")
    plist: dict = {"Label": label, "ProgramArguments": [program, *args]}
    if interval is not None:
        plist["StartInterval"] = int(interval)
    if keepalive:
        plist["KeepAlive"] = True
        plist["ThrottleInterval"] = 10
    if run_at_load or keepalive:
        plist["RunAtLoad"] = True
    if workdir:
        plist["WorkingDirectory"] = workdir
    if env:
        plist["EnvironmentVariables"] = dict(env)
    log = log or os.path.expanduser(f"~/Library/Logs/{label}.log")
    plist["StandardOutPath"] = log
    plist["StandardErrorPath"] = log
    return plist


def parse_env(pairs: list[str]) -> dict[str, str]:
    env = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise ValueError(f"--env {pair!r}: use KEY=VALUE")
        env[key] = value
    return env


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    extra: list[str] = []
    if "--" in argv:
        cut = argv.index("--")
        argv, extra = argv[:cut], argv[cut + 1:]
    parser = argparse.ArgumentParser(description="Write a per-user launchd agent plist.")
    parser.add_argument("--label", required=True)
    parser.add_argument("--program", required=True, help="absolute path of the executable")
    parser.add_argument("--interval", type=int, help="StartInterval in seconds")
    parser.add_argument("--keepalive", action="store_true", help="restart whenever it exits")
    parser.add_argument("--run-at-load", action="store_true")
    parser.add_argument("--workdir")
    parser.add_argument("--env", action="append", default=[], metavar="KEY=VALUE")
    parser.add_argument("--log", help="stdout and stderr file")
    parser.add_argument("--out", help="where to write the plist")
    parser.add_argument("--force", action="store_true", help="overwrite an existing file")
    opts = parser.parse_args(argv)
    try:
        plist = build(opts.label, opts.program, extra, opts.interval, opts.keepalive,
                      opts.run_at_load, opts.workdir, parse_env(opts.env), opts.log)
    except ValueError as error:
        print(f"make_plist: {error}", file=sys.stderr)
        return 2
    out = os.path.abspath(os.path.expanduser(
        opts.out or f"~/Library/LaunchAgents/{opts.label}.plist"))
    if os.path.exists(out) and not opts.force:
        print(f"make_plist: {out} exists; back it up and pass --force to overwrite",
              file=sys.stderr)
        return 2
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "wb") as handle:
        plistlib.dump(plist, handle)
    print(f"Wrote {out}")
    print("Next (not run by this script):")
    print(f"  plutil -lint {out}")
    print(f"  launchctl bootout gui/$(id -u)/{opts.label} 2>/dev/null")
    print(f"  launchctl bootstrap gui/$(id -u) {out}")
    print(f"  launchctl print gui/$(id -u)/{opts.label} | grep -E 'state|last exit|runs|pid'")
    return 0


if __name__ == "__main__":
    sys.exit(main())
