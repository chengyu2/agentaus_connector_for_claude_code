#!/usr/bin/env python3
"""Run one command per job from a JSONL job list, with a concurrency cap, retries and a
results file that makes the run resumable.

Usage:
    resumable_runner.py --jobs jobs.jsonl --results results.jsonl \
        --command 'python3 solve.py --task {task} --model {arm} --seed {seed}' \
        [--concurrency 4] [--group-by server --group-limit 2] \
        [--retries 2] [--backoff 5] [--retry-on 'timeout|429|503|connection'] \
        [--timeout 1800] [--out-dir runs/] [--pages TOPIC] [--skip-failed] [--dry-run]

Job list: one JSON object per line, each with a unique "id". Every `{field}` in the command
template is filled from the job (`{id}` too). The template is split like a shell line
(`shlex.split`) and run without a shell, so values need no quoting; wrap the command in
`sh -c '...'` if you need pipes or redirects.

Results: one JSON line appended per finished job, flushed at once: id, ok, exit_code,
seconds, attempts (each with its reason), start and finish times, the tails of stdout and
stderr, and file paths. On a restart, jobs that already have an ok line are skipped
(with --skip-failed, any recorded job is skipped). Stop it at any time; nothing finished
is lost.

- `--group-by FIELD --group-limit N`: at most N jobs in flight per value of FIELD, such as
  one server or endpoint, on top of the overall `--concurrency`.
- `--retries N`: run a failed job up to N more times, waiting `--backoff` seconds doubled
  each time. With `--retry-on REGEX`, retry only when the output matches (transient errors);
  other failures are recorded at once.
- `--out-dir DIR`: write each job's full stdout and stderr to DIR/<id>.out and DIR/<id>.err.
- `--pages TOPIC`: also save each job's output as Markdown (mode 0600) under
  <doc hub dir>/pages/<TOPIC>/, where the Agentaus bridge indexes it for agentaus_doc_hub
  (scope pages). The doc hub dir is $AGENTAUS_DOC_HUB_DIR or ~/.agentaus-bridge/doc-hub.
  Do not use it for output that may contain credentials.

Exit status: 0 if every job is ok, 1 if any failed, 2 on bad input. Standard library only.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time

TAIL = 2000
PAGE_CAP = 200_000


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def slugify(text: str, limit: int = 60) -> str:
    slug = "-".join(re.findall(r"[a-z0-9]+", str(text).lower()))[:limit].strip("-")
    return slug or "job"


def load_jobs(path: str) -> list[dict]:
    jobs, seen = [], set()
    with open(path, encoding="utf-8") as handle:
        for number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                job = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"{path}:{number}: not JSON ({error})") from None
            if not isinstance(job, dict) or "id" not in job:
                raise ValueError(f"{path}:{number}: each line needs an object with an \"id\"")
            key = str(job["id"])
            if key in seen:
                raise ValueError(f"{path}:{number}: duplicate id {key!r}")
            seen.add(key)
            jobs.append(job)
    return jobs


def done_ids(path: str, skip_failed: bool = False) -> set[str]:
    done: set[str] = set()
    if not os.path.exists(path):
        return done
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue  # a line cut short by a crash: that job runs again
            if isinstance(record, dict) and "id" in record and (skip_failed or record.get("ok")):
                done.add(str(record["id"]))
    return done


def render(template: list[str], job: dict) -> list[str]:
    values = {key: value if isinstance(value, str) else json.dumps(value)
              for key, value in job.items()}
    values["id"] = str(job["id"])
    try:
        return [token.format_map(values) for token in template]
    except KeyError as error:
        raise ValueError(f"job {job['id']!r} has no field {error} used in --command") from None


def fence(text: str) -> str:
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}text\n{text}\n{ticks}"


def save_page(directory: str, topic: str, job_id: str, argv: list[str], record: dict,
              stdout: str, stderr: str) -> str:
    folder = os.path.join(directory, "pages", slugify(topic))
    os.makedirs(folder, mode=0o700, exist_ok=True)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = os.path.join(folder, f"{stamp}-{slugify(job_id)}.md")
    base, n = path[:-3], 2
    while os.path.exists(path):
        path = f"{base}-{n}.md"
        n += 1
    lines = [f"# Job {job_id}", "",
             f"- Command: `{shlex.join(argv)}`",
             f"- Finished: {record['finished']}",
             f"- Result: {'ok' if record['ok'] else 'failed'}, exit {record['exit_code']}, "
             f"{record['seconds']} s, {len(record['attempts'])} attempt(s)", "",
             "## stdout", fence(stdout[-PAGE_CAP:]), "",
             "## stderr", fence(stderr[-PAGE_CAP:]), ""]
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))
    return path


class Runner:
    def __init__(self, opts: argparse.Namespace, template: list[str]):
        self.opts = opts
        self.template = template
        self.lock = threading.Lock()
        self.groups: dict[str, threading.BoundedSemaphore] = {}
        self.retry_on = re.compile(opts.retry_on) if opts.retry_on else None
        self.doc_hub = os.path.expanduser(os.environ.get("AGENTAUS_DOC_HUB_DIR")
                                          or os.path.join("~", ".agentaus-bridge", "doc-hub"))

    def group(self, job: dict) -> threading.BoundedSemaphore | None:
        if not self.opts.group_by:
            return None
        key = str(job.get(self.opts.group_by, ""))
        with self.lock:
            if key not in self.groups:
                self.groups[key] = threading.BoundedSemaphore(self.opts.group_limit)
            return self.groups[key]

    def attempt(self, argv: list[str]) -> tuple[int, str, str, str]:
        try:
            done = subprocess.run(argv, capture_output=True, text=True, errors="replace",
                                  timeout=self.opts.timeout, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired as error:
            out = error.stdout or ""
            err = error.stderr or ""
            out = out.decode(errors="replace") if isinstance(out, bytes) else out
            err = err.decode(errors="replace") if isinstance(err, bytes) else err
            return -1, out, err, f"timeout after {self.opts.timeout} s"
        except OSError as error:
            return -1, "", str(error), f"could not start: {error}"
        reason = "ok" if done.returncode == 0 else f"exit {done.returncode}"
        return done.returncode, done.stdout, done.stderr, reason

    def run(self, job: dict) -> dict:
        job_id = str(job["id"])
        argv = render(self.template, job)
        gate = self.group(job)
        if gate:
            gate.acquire()
        try:
            started, clock = now_iso(), time.monotonic()
            attempts = []
            for number in range(self.opts.retries + 1):
                t0 = time.monotonic()
                code, out, err, reason = self.attempt(argv)
                attempts.append({"exit_code": code, "seconds": round(time.monotonic() - t0, 2),
                                 "reason": reason})
                if code == 0 or number == self.opts.retries:
                    break
                if self.retry_on and not self.retry_on.search(out + "\n" + err + "\n" + reason):
                    break
                time.sleep(self.opts.backoff * (2 ** number))
        finally:
            if gate:
                gate.release()
        record = {"id": job["id"], "ok": code == 0, "exit_code": code,
                  "seconds": round(time.monotonic() - clock, 2), "attempts": attempts,
                  "started": started, "finished": now_iso(),
                  "stdout_tail": out[-TAIL:], "stderr_tail": err[-TAIL:]}
        if self.opts.out_dir:
            os.makedirs(self.opts.out_dir, exist_ok=True)
            for suffix, text in (("out", out), ("err", err)):
                path = os.path.join(self.opts.out_dir, f"{slugify(job_id)}.{suffix}")
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(text)
                record[f"std{suffix}_file"] = path
        if self.opts.pages:
            record["page"] = save_page(self.doc_hub, self.opts.pages, job_id, argv, record,
                                       out, err)
        with self.lock:
            with open(self.opts.results, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")
                handle.flush()
            status = "ok" if record["ok"] else f"FAILED ({attempts[-1]['reason']})"
            print(f"{job_id}: {status} in {record['seconds']} s", flush=True)
        return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Resumable, concurrency-capped job runner.")
    parser.add_argument("--jobs", required=True, help="JSONL job list; each line has an id")
    parser.add_argument("--results", required=True, help="JSONL results file (appended)")
    parser.add_argument("--command", required=True, help="command template with {field}s")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--group-by", help="job field to cap in-flight jobs by")
    parser.add_argument("--group-limit", type=int, default=1)
    parser.add_argument("--retries", type=int, default=0)
    parser.add_argument("--backoff", type=float, default=5.0)
    parser.add_argument("--retry-on", help="regex; retry only when the output matches it")
    parser.add_argument("--timeout", type=float, help="seconds per attempt")
    parser.add_argument("--out-dir", help="write full stdout/stderr per job here")
    parser.add_argument("--pages", metavar="TOPIC", help="save output to the Doc Hub pages folder")
    parser.add_argument("--skip-failed", action="store_true",
                        help="also skip jobs whose recorded result failed")
    parser.add_argument("--dry-run", action="store_true", help="print the commands only")
    opts = parser.parse_args(argv)
    if opts.concurrency < 1 or opts.group_limit < 1 or opts.retries < 0:
        print("resumable_runner: --concurrency and --group-limit must be at least 1, "
              "--retries at least 0", file=sys.stderr)
        return 2
    try:
        template = shlex.split(opts.command)
        jobs = load_jobs(opts.jobs)
        for job in jobs:
            render(template, job)  # fail on a missing field before anything runs
        if opts.retry_on:
            re.compile(opts.retry_on)
    except (ValueError, OSError, re.error) as error:
        print(f"resumable_runner: {error}", file=sys.stderr)
        return 2

    done = done_ids(opts.results, opts.skip_failed)
    todo = [job for job in jobs if str(job["id"]) not in done]
    print(f"{len(jobs)} jobs, {len(jobs) - len(todo)} already done, {len(todo)} to run",
          flush=True)
    if opts.dry_run:
        for job in todo:
            print(f"{job['id']}: {shlex.join(render(template, job))}")
        return 0

    runner = Runner(opts, template)
    failed = 0
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=opts.concurrency)
    try:
        futures = [pool.submit(runner.run, job) for job in todo]
        for future in concurrent.futures.as_completed(futures):
            if not future.result()["ok"]:
                failed += 1
    except KeyboardInterrupt:
        pool.shutdown(wait=False, cancel_futures=True)
        print("Interrupted: finished jobs are recorded; run again to resume.", flush=True)
        return 1
    pool.shutdown()
    print(f"Done: {len(todo) - failed} ok, {failed} failed, {len(jobs) - len(todo)} skipped",
          flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
