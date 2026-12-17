"""The ops skills' bundled scripts, tested offline.

- multi-agent-work-packages: merge_branches.sh and prune_merged_worktrees.sh, in a temporary
  git repository with linked worktrees.
- service-health-monitor: health_snapshot.sh (read-only) against a clean and a dirty checkout.
- launchd-services: make_plist.py writes a plist that `plutil -lint` accepts. It is never
  loaded.
- model-evaluation: wilson_ci.py's numbers, and resumable_runner.py's resume, retry,
  concurrency cap and Doc Hub page copy.

Nothing here touches the user's git config, launchd, or Doc Hub folder.
"""

from __future__ import annotations

import importlib.util
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIBRARY = os.path.join(ROOT, "agentaus_bridge", "skill_library")
MERGE = os.path.join(LIBRARY, "multi-agent-work-packages", "scripts", "merge_branches.sh")
PRUNE = os.path.join(LIBRARY, "multi-agent-work-packages", "scripts",
                     "prune_merged_worktrees.sh")
SNAPSHOT = os.path.join(LIBRARY, "service-health-monitor", "scripts", "health_snapshot.sh")
MAKE_PLIST = os.path.join(LIBRARY, "launchd-services", "scripts", "make_plist.py")
WILSON = os.path.join(LIBRARY, "model-evaluation", "scripts", "wilson_ci.py")
RUNNER = os.path.join(LIBRARY, "model-evaluation", "scripts", "resumable_runner.py")
BASH = shutil.which("bash")
GIT = shutil.which("git")


def load(name: str, path: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


wilson_ci = load("wilson_ci", WILSON)
make_plist = load("make_plist", MAKE_PLIST)


class TempDir(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="ops-skill-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)


@unittest.skipUnless(BASH and GIT, "needs bash and git")
class GitRepo(TempDir):
    """A repository on `main` with a linked worktree per package branch."""

    def setUp(self):
        super().setUp()
        home = os.path.join(self.tmp, "home")
        os.makedirs(home)
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": home,
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
        }
        self.repo = os.path.join(self.tmp, "repo")
        self.git("init", "-q", "-b", "main", self.repo, cwd=self.tmp)
        self.write(self.repo, "shared.txt", "line 1\nline 2\nline 3\n")
        self.commit(self.repo, "base")

    def git(self, *args, cwd=None, check=True):
        return subprocess.run([GIT, *args], cwd=cwd or self.repo, env=self.env, text=True,
                              capture_output=True, check=check)

    def write(self, where, name, text):
        with open(os.path.join(where, name), "w") as handle:
            handle.write(text)

    def commit(self, where, message):
        self.git("add", "-A", cwd=where)
        self.git("commit", "-q", "-m", message, cwd=where)

    def worktree(self, branch, base="main"):
        path = os.path.join(self.tmp, "wt-" + branch.replace("/", "-"))
        self.git("worktree", "add", "-q", "-b", branch, path, base)
        return path

    def script(self, path, *args, cwd=None):
        return subprocess.run([BASH, path, *args], cwd=cwd or self.repo, env=self.env,
                              text=True, capture_output=True)


class MergeBranches(GitRepo):

    def test_merges_in_order_with_merge_commits(self):
        a = self.worktree("pkg/a")
        self.write(a, "a.txt", "a\n")
        self.commit(a, "package a")
        b = self.worktree("pkg/b")
        self.write(b, "b.txt", "b\n")
        self.commit(b, "package b")
        integ = self.worktree("integration")
        done = self.script(MERGE, integ, "pkg/a", "pkg/b")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("merged: pkg/a", done.stdout)
        self.assertIn("merged: pkg/b", done.stdout)
        self.assertTrue(os.path.exists(os.path.join(integ, "a.txt")))
        self.assertTrue(os.path.exists(os.path.join(integ, "b.txt")))
        merges = self.git("rev-list", "--merges", "--count", "HEAD", cwd=integ).stdout.strip()
        self.assertEqual(merges, "2")
        again = self.script(MERGE, integ, "pkg/a")
        self.assertEqual(again.returncode, 0)
        self.assertIn("already merged: pkg/a", again.stdout)

    def test_stops_at_first_conflict_and_names_the_files(self):
        a = self.worktree("pkg/a")
        self.write(a, "shared.txt", "line 1\nA's line 2\nline 3\n")
        self.commit(a, "a edits shared")
        b = self.worktree("pkg/b")
        self.write(b, "shared.txt", "line 1\nB's line 2\nline 3\n")
        self.commit(b, "b edits shared")
        c = self.worktree("pkg/c")
        self.write(c, "c.txt", "c\n")
        self.commit(c, "package c")
        integ = self.worktree("integration")
        done = self.script(MERGE, integ, "pkg/a", "pkg/b", "pkg/c")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("merged: pkg/a", done.stdout)
        self.assertIn("CONFLICT merging pkg/b", done.stdout)
        self.assertIn("  shared.txt", done.stdout)
        self.assertIn("pkg/c", done.stdout.split("Then continue with:")[1])
        self.assertFalse(os.path.exists(os.path.join(integ, "c.txt")))
        self.assertEqual(self.git("rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=integ,
                                  check=False).returncode, 0)
        # The main checkout is untouched.
        self.assertEqual(self.git("status", "--porcelain").stdout, "")

    def test_refuses_the_main_checkout(self):
        a = self.worktree("pkg/a")
        self.write(a, "a.txt", "a\n")
        self.commit(a, "package a")
        done = self.script(MERGE, self.repo, "pkg/a")
        self.assertEqual(done.returncode, 2)
        self.assertIn("main checkout", done.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.repo, "a.txt")))

    def test_refuses_a_dirty_worktree_and_unknown_branch(self):
        integ = self.worktree("integration")
        self.assertEqual(self.script(MERGE, integ, "no-such-branch").returncode, 2)
        self.write(integ, "stray.txt", "x\n")
        done = self.script(MERGE, integ, "main")
        self.assertEqual(done.returncode, 2)
        self.assertIn("uncommitted", done.stderr)


class PruneMergedWorktrees(GitRepo):

    def test_removes_only_merged_clean_worktrees(self):
        merged = self.worktree("pkg/merged")
        self.write(merged, "m.txt", "m\n")
        self.commit(merged, "merged package")
        unmerged = self.worktree("pkg/unmerged")
        self.write(unmerged, "u.txt", "u\n")
        self.commit(unmerged, "unmerged package")
        dirty = self.worktree("pkg/dirty")  # no commits: an ancestor of main, but dirty
        self.write(dirty, "wip.txt", "work in progress\n")
        self.git("merge", "-q", "--ff-only", "pkg/merged")

        dry = self.script(PRUNE, "--dry-run")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn("[dry run]", dry.stdout)
        self.assertTrue(os.path.isdir(merged))

        done = self.script(PRUNE)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(os.path.exists(merged))
        self.assertTrue(os.path.isdir(unmerged))
        self.assertTrue(os.path.isdir(dirty))
        self.assertTrue(os.path.exists(os.path.join(dirty, "wip.txt")))
        branches = self.git("branch", "--format=%(refname:short)").stdout.split()
        self.assertNotIn("pkg/merged", branches)
        self.assertIn("pkg/unmerged", branches)
        self.assertIn("pkg/dirty", branches)
        self.assertIn("1 commit(s) not in main", done.stdout)
        self.assertIn("refused", done.stdout)

    def test_custom_base(self):
        merged = self.worktree("pkg/x")
        self.write(merged, "x.txt", "x\n")
        self.commit(merged, "x")
        self.git("branch", "release", "pkg/x")
        self.assertEqual(self.script(PRUNE, "--base", "release").returncode, 0)
        self.assertFalse(os.path.exists(merged))
        self.assertEqual(self.script(PRUNE, "--base", "nope").returncode, 2)


class HealthSnapshot(GitRepo):

    def test_clean_and_dirty_checkout(self):
        clean = self.script(SNAPSHOT, "--checkout", self.repo)
        self.assertIn("## Health snapshot", clean.stdout)
        self.assertIn("| User processes |", clean.stdout)
        self.assertIn("| Zombie processes |", clean.stdout)
        self.assertIn("| Disk ", clean.stdout)
        self.assertRegex(clean.stdout, r"\| Checkout .* \| clean, HEAD \w+ .* \| ok \|")

        self.write(self.repo, "shared.txt", "reformatted\n")
        dirty = self.script(SNAPSHOT, "--checkout", self.repo)
        self.assertEqual(dirty.returncode, 1)
        self.assertRegex(dirty.stdout, r"\| Checkout .* \| 1 changed path\(s\): shared.txt .*\| FAIL \|")
        # Read-only: the file is still modified, nothing staged or reverted.
        self.assertEqual(self.git("status", "--porcelain").stdout.strip(), "M shared.txt")

    def test_save_writes_a_private_page(self):
        hub = os.path.join(self.tmp, "hub")
        self.env["AGENTAUS_DOC_HUB_DIR"] = hub
        done = self.script(SNAPSHOT, "--save", "Fleet Health")
        saved = done.stdout.strip().splitlines()[-1].removeprefix("Saved: ")
        self.assertTrue(saved.startswith(os.path.join(hub, "pages", "fleet-health")), saved)
        self.assertTrue(saved.endswith("-health.md"))
        self.assertEqual(os.stat(saved).st_mode & 0o777, 0o600)
        with open(saved) as handle:
            self.assertIn("| Check | Value | Status |", handle.read())

    def test_unknown_argument(self):
        self.assertEqual(self.script(SNAPSHOT, "--bogus").returncode, 2)


class MakePlist(TempDir):

    def run_script(self, *args):
        return subprocess.run([sys.executable, MAKE_PLIST, *args], text=True,
                              capture_output=True)

    def test_interval_plist_lints_and_round_trips(self):
        out = os.path.join(self.tmp, "com.example.worker.plist")
        done = self.run_script("--label", "com.example.worker", "--program", "/bin/echo",
                               "--interval", "300", "--env", "PATH=/usr/bin:/bin",
                               "--log", os.path.join(self.tmp, "w.log"), "--out", out,
                               "--", "hello", "world")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("launchctl bootstrap gui/$(id -u)", done.stdout)
        with open(out, "rb") as handle:
            plist = plistlib.load(handle)
        self.assertEqual(plist["Label"], "com.example.worker")
        self.assertEqual(plist["ProgramArguments"], ["/bin/echo", "hello", "world"])
        self.assertEqual(plist["StartInterval"], 300)
        self.assertNotIn("KeepAlive", plist)
        self.assertEqual(plist["EnvironmentVariables"], {"PATH": "/usr/bin:/bin"})
        self.assertEqual(plist["StandardOutPath"], plist["StandardErrorPath"])
        plutil = shutil.which("plutil")
        if plutil:
            lint = subprocess.run([plutil, "-lint", out], capture_output=True, text=True)
            self.assertEqual(lint.returncode, 0, lint.stdout + lint.stderr)
        # Refuses to overwrite without --force.
        again = self.run_script("--label", "com.example.worker", "--program", "/bin/echo",
                                "--out", out)
        self.assertEqual(again.returncode, 2)
        self.assertEqual(self.run_script("--label", "com.example.worker", "--program",
                                         "/bin/echo", "--out", out, "--force").returncode, 0)

    def test_keepalive(self):
        plist = make_plist.build("com.example.server", "/usr/bin/true", [], keepalive=True,
                                 log="/tmp/x.log")
        self.assertIs(plist["KeepAlive"], True)
        self.assertIs(plist["RunAtLoad"], True)
        self.assertEqual(plist["ThrottleInterval"], 10)

    def test_rejects_bad_input(self):
        with self.assertRaises(ValueError):
            make_plist.build("com.example.x", "relative/prog", [])
        with self.assertRaises(ValueError):
            make_plist.build("com.example.x", "/bin/echo", [], interval=60, keepalive=True)
        with self.assertRaises(ValueError):
            make_plist.build("bad label", "/bin/echo", [])
        with self.assertRaises(ValueError):
            make_plist.parse_env(["NOEQUALS"])


class WilsonCI(unittest.TestCase):

    def test_known_values(self):
        p, low, high = wilson_ci.wilson(5, 10)
        self.assertAlmostEqual(p, 0.5)
        self.assertAlmostEqual(low, 0.2366, places=3)
        self.assertAlmostEqual(high, 0.7634, places=3)
        _, low, high = wilson_ci.wilson(0, 10)
        self.assertEqual(low, 0.0)
        self.assertAlmostEqual(high, 0.2775, places=3)
        _, low, high = wilson_ci.wilson(10, 10)
        self.assertAlmostEqual(low, 0.7225, places=3)
        self.assertEqual(high, 1.0)

    def test_verdict(self):
        self.assertIn("no change", wilson_ci.verdict((7, 10), (6, 10)))
        self.assertIn("A is higher", wilson_ci.verdict((95, 100), (50, 100)))
        self.assertIn("B is higher", wilson_ci.verdict((10, 100), (60, 100)))

    def test_rejects_bad_counts(self):
        for passes, n in ((1, 0), (11, 10), (-1, 10)):
            with self.assertRaises(ValueError):
                wilson_ci.wilson(passes, n)

    def test_command_line(self):
        done = subprocess.run([sys.executable, WILSON, "5", "10"], capture_output=True,
                              text=True)
        self.assertEqual(done.returncode, 0)
        self.assertIn("5/10 = 50.0% (95% CI 23.7% to 76.3%)", done.stdout)
        done = subprocess.run([sys.executable, WILSON, "7", "10", "--vs", "6", "10"],
                              capture_output=True, text=True)
        self.assertIn("Verdict: no change detected", done.stdout)
        self.assertEqual(subprocess.run([sys.executable, WILSON, "3", "2"],
                                        capture_output=True).returncode, 2)


class ResumableRunner(TempDir):

    def setUp(self):
        super().setUp()
        self.jobs = os.path.join(self.tmp, "jobs.jsonl")
        self.results = os.path.join(self.tmp, "results.jsonl")
        self.env = dict(os.environ, AGENTAUS_DOC_HUB_DIR=os.path.join(self.tmp, "hub"))

    def write_jobs(self, jobs):
        with open(self.jobs, "w") as handle:
            for job in jobs:
                handle.write(json.dumps(job) + "\n")

    def results_lines(self):
        with open(self.results) as handle:
            return [json.loads(line) for line in handle]

    def run_runner(self, *args):
        return subprocess.run([sys.executable, RUNNER, "--jobs", self.jobs,
                               "--results", self.results, *args],
                              capture_output=True, text=True, env=self.env)

    def helper(self, body):
        path = os.path.join(self.tmp, "job.py")
        with open(path, "w") as handle:
            handle.write(body)
        return path

    def test_runs_skips_done_and_reruns_failures(self):
        script = self.helper(
            "import sys, os\n"
            "flag = os.path.join(sys.argv[3], 'fixed')\n"
            "if sys.argv[1] == 'bad' and not os.path.exists(flag):\n"
            "    print('broken', file=sys.stderr); sys.exit(3)\n"
            "print('answer for', sys.argv[1], sys.argv[2])\n")
        self.write_jobs([{"id": "a", "x": "1"}, {"id": "bad", "x": "two words"},
                         {"id": 3, "x": 3}])
        command = f"{sys.executable} {script} {{id}} {{x}} {self.tmp}"
        first = self.run_runner("--command", command, "--concurrency", "2")
        self.assertEqual(first.returncode, 1, first.stderr)
        lines = {str(r["id"]): r for r in self.results_lines()}
        self.assertTrue(lines["a"]["ok"])
        self.assertIn("answer for a 1", lines["a"]["stdout_tail"])
        self.assertIn("answer for 3 3", lines["3"]["stdout_tail"])
        self.assertFalse(lines["bad"]["ok"])
        self.assertEqual(lines["bad"]["exit_code"], 3)
        self.assertEqual(lines["bad"]["attempts"][0]["reason"], "exit 3")

        # A restart with --skip-failed runs nothing.
        skip = self.run_runner("--command", command, "--skip-failed")
        self.assertIn("3 already done, 0 to run", skip.stdout)

        # A plain restart runs only the failed job.
        open(os.path.join(self.tmp, "fixed"), "w").close()
        second = self.run_runner("--command", command)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertIn("2 already done, 1 to run", second.stdout)
        records = self.results_lines()
        self.assertEqual(len(records), 4)
        self.assertTrue(records[-1]["ok"])
        self.assertIn("answer for bad two words", records[-1]["stdout_tail"])

    def test_retries_transient_errors_only(self):
        counter = os.path.join(self.tmp, "count")
        script = self.helper(
            "import sys\n"
            f"path = {counter!r}\n"
            "try: n = int(open(path).read())\n"
            "except FileNotFoundError: n = 0\n"
            "open(path, 'w').write(str(n + 1))\n"
            "if sys.argv[1] == 'flaky' and n < 2:\n"
            "    print('HTTP 503 upstream busy', file=sys.stderr); sys.exit(1)\n"
            "if sys.argv[1] == 'wrong':\n"
            "    print('assertion failed', file=sys.stderr); sys.exit(1)\n")
        self.write_jobs([{"id": "flaky"}])
        done = self.run_runner("--command", f"{sys.executable} {script} {{id}}",
                               "--retries", "3", "--backoff", "0", "--retry-on", "503|429")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        record = self.results_lines()[0]
        self.assertTrue(record["ok"])
        self.assertEqual([a["reason"] for a in record["attempts"]], ["exit 1", "exit 1", "ok"])

        os.remove(self.results)
        self.write_jobs([{"id": "wrong"}])
        done = self.run_runner("--command", f"{sys.executable} {script} {{id}}",
                               "--retries", "3", "--backoff", "0", "--retry-on", "503|429")
        self.assertEqual(done.returncode, 1)
        self.assertEqual(len(self.results_lines()[0]["attempts"]), 1)

    def test_group_limit_caps_in_flight_jobs(self):
        log = os.path.join(self.tmp, "events")
        script = self.helper(
            "import sys, time, os\n"
            f"log = {log!r}\n"
            "with open(log, 'a') as f: f.write(f'start {sys.argv[1]} {time.monotonic()}\\n')\n"
            "time.sleep(0.3)\n"
            "with open(log, 'a') as f: f.write(f'end {sys.argv[1]} {time.monotonic()}\\n')\n")
        jobs = [{"id": f"s{i}", "server": "one" if i < 3 else "two"} for i in range(6)]
        self.write_jobs(jobs)
        done = self.run_runner("--command", f"{sys.executable} {script} {{server}}",
                               "--concurrency", "6", "--group-by", "server",
                               "--group-limit", "1")
        self.assertEqual(done.returncode, 0, done.stderr)
        events = []
        with open(log) as handle:
            for line in handle:
                kind, server, stamp = line.split()
                events.append((float(stamp), 0 if kind == "end" else 1, server))
        in_flight = {"one": 0, "two": 0}
        peak = {"one": 0, "two": 0}
        for _, delta, server in sorted(events):
            in_flight[server] += 1 if delta else -1
            peak[server] = max(peak[server], in_flight[server])
        self.assertEqual(peak, {"one": 1, "two": 1})

    def test_timeout_and_pages_copy(self):
        script = self.helper("import time\nprint('```partial```', flush=True)\ntime.sleep(5)\n")
        self.write_jobs([{"id": "Slow Job/1"}])
        done = self.run_runner("--command", f"{sys.executable} {script}", "--timeout", "0.5",
                               "--pages", "Eval Run")
        self.assertEqual(done.returncode, 1)
        record = self.results_lines()[0]
        self.assertEqual(record["attempts"][0]["reason"], "timeout after 0.5 s")
        page = record["page"]
        self.assertTrue(page.startswith(os.path.join(self.tmp, "hub", "pages", "eval-run")))
        self.assertTrue(page.endswith("-slow-job-1.md"))
        self.assertEqual(os.stat(page).st_mode & 0o777, 0o600)
        with open(page) as handle:
            text = handle.read()
        self.assertIn("# Job Slow Job/1", text)
        self.assertIn("````text", text)  # fence longer than the backticks inside

    def test_bad_input_fails_before_running(self):
        self.write_jobs([{"id": "a"}])
        done = self.run_runner("--command", "echo {missing}")
        self.assertEqual(done.returncode, 2)
        self.assertIn("no field", done.stderr)
        self.assertFalse(os.path.exists(self.results))
        with open(self.jobs, "w") as handle:
            handle.write('{"id": "a"}\n{"id": "a"}\n')
        self.assertIn("duplicate id", self.run_runner("--command", "echo").stderr)

    def test_dry_run(self):
        self.write_jobs([{"id": "a", "q": "it's quoted"}])
        done = self.run_runner("--command", "echo {q}", "--dry-run")
        self.assertEqual(done.returncode, 0)
        self.assertIn("a: echo 'it'\"'\"'s quoted'", done.stdout)
        self.assertFalse(os.path.exists(self.results))


if __name__ == "__main__":
    unittest.main()
