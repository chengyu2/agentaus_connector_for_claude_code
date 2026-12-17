#!/usr/bin/env python3
"""Collect the facts about a submitted git repository that a reviewer should not have to guess.

    python3 repo_facts.py <repo> [--brief-sent 2026-12-01T09:00+11:00]
        [--deadline 2026-12-08T17:00+11:00] [--json]

Prints Markdown (or JSON with --json):

- authors (name and commit count; addresses are left out unless --emails),
- commit count, first and last commit dates,
- commits dated before the brief was sent (work that predates the task),
- commits dated after the deadline (late), by author date and by committer date,
- files that ever existed in history and look like secrets (`.env`, keys, credentials),
- added lines anywhere in history that look like a key or token - file and commit only,
  never the value,
- the current tree: file count by extension, README, tests, lock files.

Read only: it runs `git log`, `git ls-tree` and `git rev-list`, never checkout or fetch.
Commit dates are written by the committer's machine and can be set to anything; a
hosting site's push time is the stronger evidence for lateness.
"""

from __future__ import annotations

import argparse
import collections
import datetime
import json
import os
import re
import subprocess
import sys

SECRET_NAMES = re.compile(
    r"(^|/)(\.env(\.[\w-]+)?|id_rsa|id_ed25519|.*\.pem|.*\.p12|.*\.pfx|.*\.key|"
    r"credentials(\.json)?|service[-_]account.*\.json|secrets?\.(ya?ml|json|toml)|"
    r"\.npmrc|\.pypirc|\.netrc)$", re.I)
SAFE_NAMES = re.compile(r"\.env\.(example|sample|template|dist)$", re.I)
SECRET_LINES = [
    ("AWS access key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("API key (sk-...)", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}")),
    ("assigned secret", re.compile(
        r"(?i)\b(api[_-]?key|secret|token|password|passwd)\b\s*[:=]\s*['\"][^'\"\s]{12,}['\"]")),
]
MAX_PATCH_BYTES = 50 * 1024 * 1024


def git(repo: str, *args: str) -> str:
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True,
                          check=True, errors="replace").stdout


def parse_when(text: str | None) -> datetime.datetime | None:
    if not text:
        return None
    when = datetime.datetime.fromisoformat(text)
    return when if when.tzinfo else when.replace(tzinfo=datetime.timezone.utc)


def commits(repo: str) -> list[dict]:
    out = git(repo, "log", "--all", "--format=%H%x1f%an%x1f%ae%x1f%aI%x1f%cI%x1f%s")
    rows = []
    for line in out.splitlines():
        sha, name, mail, adate, cdate, subject = (line.split("\x1f") + [""] * 6)[:6]
        rows.append({"sha": sha, "author": name, "email": mail,
                     "authored": datetime.datetime.fromisoformat(adate),
                     "committed": datetime.datetime.fromisoformat(cdate), "subject": subject})
    return rows


def secret_files(repo: str) -> list[str]:
    names = set()
    for line in git(repo, "rev-list", "--all", "--objects").splitlines():
        parts = line.split(" ", 1)
        if len(parts) == 2 and SECRET_NAMES.search(parts[1]) and not SAFE_NAMES.search(parts[1]):
            names.add(parts[1])
    return sorted(names)


def secret_lines(repo: str) -> list[dict]:
    """(kind, file, commit) for added lines that look like secrets. Never the value."""
    proc = subprocess.Popen(["git", "-C", repo, "log", "--all", "-p", "--no-color",
                             "--format=commit %H", "--no-ext-diff"],
                            stdout=subprocess.PIPE, text=True, errors="replace")
    found, seen, sha, path, size = [], set(), "", "", 0
    assert proc.stdout is not None
    for line in proc.stdout:
        size += len(line)
        if size > MAX_PATCH_BYTES:
            found.append({"kind": "scan stopped at 50 MB of history", "file": "", "commit": ""})
            break
        if line.startswith("commit "):
            sha = line.split()[1]
        elif line.startswith("+++ "):
            path = line[6:].strip() if line.startswith("+++ b/") else line[4:].strip()
        elif line.startswith("+") and not line.startswith("+++"):
            for kind, pattern in SECRET_LINES:
                if pattern.search(line):
                    key = (kind, path)
                    if key not in seen:
                        seen.add(key)
                        found.append({"kind": kind, "file": path, "commit": sha[:10]})
    proc.stdout.close()
    proc.kill()
    proc.wait()
    return found


def tree(repo: str) -> dict:
    try:
        files = git(repo, "ls-tree", "-r", "--name-only", "HEAD").splitlines()
    except subprocess.CalledProcessError:
        files = []
    exts = collections.Counter(os.path.splitext(f)[1].lower() or "(none)" for f in files)
    lower = [f.lower() for f in files]
    return {
        "files": len(files),
        "extensions": dict(exts.most_common(8)),
        "readme": any(os.path.basename(f).startswith("readme") for f in lower),
        "tests": any(re.search(r"(^|/)(tests?|__tests__|spec)(/|$)|_test\.|\.test\.|test_", f)
                     for f in lower),
        "lock_files": sorted(f for f in files if os.path.basename(f) in (
            "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock",
            "Pipfile.lock", "Cargo.lock", "go.sum")),
    }


def facts(repo: str, brief_sent: str | None = None, deadline: str | None = None,
          emails: bool = False) -> dict:
    rows = commits(repo)
    sent, due = parse_when(brief_sent), parse_when(deadline)
    authors = collections.Counter(
        f"{r['author']} <{r['email']}>" if emails else r["author"] for r in rows)
    result = {
        "repo": os.path.abspath(repo),
        "head": git(repo, "rev-parse", "--short", "HEAD").strip() if rows else None,
        "commits": len(rows),
        "authors": dict(authors.most_common()),
        "first_commit": min((r["authored"] for r in rows), default=None),
        "last_commit": max((r["committed"] for r in rows), default=None),
        "before_brief": [], "late_authored": [], "late_committed": [],
        "secret_files_in_history": secret_files(repo) if rows else [],
        "secret_like_lines": secret_lines(repo) if rows else [],
        "tree": tree(repo),
    }
    for r in rows:
        line = f"{r['sha'][:10]} {r['authored'].isoformat()} {r['subject'][:70]}"
        if sent and r["authored"] < sent:
            result["before_brief"].append(line)
        if due and r["authored"] > due:
            result["late_authored"].append(line)
        if due and r["committed"] > due:
            result["late_committed"].append(
                f"{r['sha'][:10]} committed {r['committed'].isoformat()} {r['subject'][:70]}")
    for key in ("first_commit", "last_commit"):
        if result[key] is not None:
            result[key] = result[key].isoformat()
    return result


def markdown(f: dict) -> str:
    out = [f"# Repository facts: {os.path.basename(f['repo'].rstrip('/'))}", "",
           f"- Path: `{f['repo']}`", f"- HEAD: `{f['head']}`", f"- Commits: {f['commits']}",
           f"- First commit: {f['first_commit']}", f"- Last commit: {f['last_commit']}",
           "- Authors: " + (", ".join(f"{a} ({n})" for a, n in f["authors"].items()) or "none"),
           ""]
    for key, title in (("before_brief", "Commits dated before the brief was sent"),
                       ("late_authored", "Commits authored after the deadline"),
                       ("late_committed", "Commits committed after the deadline")):
        out.append(f"## {title}: {len(f[key])}")
        out.extend(f"- {line}" for line in f[key][:30])
        if len(f[key]) > 30:
            out.append(f"- ... and {len(f[key]) - 30} more")
        out.append("")
    out.append(f"## Secret-like files ever in history: {len(f['secret_files_in_history'])}")
    out.extend(f"- `{p}`" for p in f["secret_files_in_history"])
    out.append("")
    out.append(f"## Secret-like added lines: {len(f['secret_like_lines'])} (values not shown)")
    out.extend(f"- {s['kind']} in `{s['file']}` at `{s['commit']}`" for s in f["secret_like_lines"])
    out.append("")
    t = f["tree"]
    out += ["## Current tree", f"- Files: {t['files']}",
            "- By extension: " + ", ".join(f"{e} {n}" for e, n in t["extensions"].items()),
            f"- README: {'yes' if t['readme'] else 'no'}", f"- Tests: {'yes' if t['tests'] else 'no'}",
            "- Lock files: " + (", ".join(t["lock_files"]) or "none"), "",
            "Commit dates are set by the committer's machine; a hosting site's push time is "
            "stronger evidence of lateness.", ""]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repo")
    parser.add_argument("--brief-sent", help="ISO time the brief or key was sent")
    parser.add_argument("--deadline", help="ISO time submissions closed")
    parser.add_argument("--emails", action="store_true", help="include author addresses")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if not os.path.isdir(os.path.join(args.repo, ".git")) and not os.path.isfile(
            os.path.join(args.repo, "HEAD")):
        print(f"NOT A GIT REPOSITORY {args.repo}", file=sys.stderr)
        return 2
    try:
        result = facts(args.repo, args.brief_sent, args.deadline, args.emails)
    except (subprocess.CalledProcessError, ValueError) as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2) if args.json else markdown(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
