"""Scripts bundled with the engineering skills in the bridge's skill library.

- team-repo-pull-requests/scripts/pre-push-own-prefix.sh: a pre-push hook that refuses
  pushes outside your own branch prefix, tested through a real `git push` to a bare remote.
- address-pr-feedback/scripts/pr_feedback.py: the PR feedback worklist and its Doc Hub copy,
  tested against a fake `gh` on PATH.
- macos-app-build-install/scripts/install-and-verify.sh: install a fake bundle into a temp
  folder (no launch); make-signing-identity.sh: syntax and --dry-run only, which must create
  nothing and print no password.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIBRARY = os.path.join(ROOT, "agentaus_bridge", "skill_library")
HOOK = os.path.join(LIBRARY, "team-repo-pull-requests", "scripts", "pre-push-own-prefix.sh")
FEEDBACK = os.path.join(LIBRARY, "address-pr-feedback", "scripts", "pr_feedback.py")
INSTALL = os.path.join(LIBRARY, "macos-app-build-install", "scripts", "install-and-verify.sh")
IDENTITY = os.path.join(LIBRARY, "macos-app-build-install", "scripts", "make-signing-identity.sh")
ON_MAC = sys.platform == "darwin"


def clean_env(**extra) -> dict:
    """The environment without inherited GIT_* variables (a hook running these tests sets them)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
                "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
                "GIT_CONFIG_NOSYSTEM": "1", "HOME": extra.pop("HOME", tempfile.gettempdir())})
    env.update(extra)
    return env


def run(cmd, cwd=None, env=None, stdin=None):
    return subprocess.run(cmd, cwd=cwd, env=env or clean_env(), input=stdin,
                          capture_output=True, text=True)


class ScriptsAreWellFormed(unittest.TestCase):
    def test_shell_syntax(self):
        for script in (HOOK, INSTALL, IDENTITY):
            with self.subTest(script=os.path.basename(script)):
                self.assertTrue(os.access(script, os.X_OK), "not executable")
                result = run(["bash", "-n", script])
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_python_compiles_and_is_executable(self):
        self.assertTrue(os.access(FEEDBACK, os.X_OK))
        result = run([sys.executable, "-m", "py_compile", FEEDBACK])
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_help_prints_the_header(self):
        for script in (HOOK, INSTALL, IDENTITY):
            with self.subTest(script=os.path.basename(script)):
                result = run(["bash", script, "--help"], env=clean_env(OWN_PUSH_PREFIX="x"))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertGreater(len(result.stdout.splitlines()), 3)
                self.assertNotIn("set -u", result.stdout)


class PrePushOwnPrefix(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        os.mkdir(self.home)
        self.env = clean_env(HOME=self.home)
        self.remote = os.path.join(self.tmp, "remote.git")
        self.work = os.path.join(self.tmp, "work")
        self.git("init", "-q", "--bare", "-b", "main", self.remote, cwd=self.tmp)
        self.git("init", "-q", "-b", "main", self.work, cwd=self.tmp)
        self.git("remote", "add", "origin", self.remote)
        self.git("commit", "-q", "--allow-empty", "-m", "base")
        hooks = self.git("rev-parse", "--git-path", "hooks").stdout.strip()
        hooks = os.path.join(self.work, hooks) if not os.path.isabs(hooks) else hooks
        os.makedirs(hooks, exist_ok=True)
        shutil.copy(HOOK, os.path.join(hooks, "pre-push"))
        os.chmod(os.path.join(hooks, "pre-push"), 0o755)

    def git(self, *args, cwd=None, check=True):
        result = run(["git", *args], cwd=cwd or self.work, env=self.env)
        if check:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def push(self, refspec):
        return self.git("push", "origin", refspec, check=False)

    def test_no_prefix_refuses_everything(self):
        result = self.push("HEAD:refs/heads/jdoe/x")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no prefix set", result.stderr)
        self.assertEqual(self.git("ls-remote", "origin", cwd=self.work).stdout.strip(), "")

    def test_own_prefix_allowed_others_refused(self):
        self.git("config", "hooks.ownPrefix", "jdoe")
        self.assertEqual(self.push("HEAD:refs/heads/jdoe/ABC-1-fix").returncode, 0)
        for ref in ("main", "refs/heads/alice/feature", "refs/heads/jdoe", "refs/heads/jdoe2/x",
                    "refs/tags/v1"):
            with self.subTest(ref=ref):
                result = self.push(f"HEAD:{ref}")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("refused", result.stderr)
        heads = self.git("ls-remote", "origin").stdout
        self.assertIn("refs/heads/jdoe/ABC-1-fix", heads)
        self.assertNotIn("refs/heads/main", heads)
        self.assertNotIn("refs/tags/v1", heads)

    def test_delete_outside_prefix_refused(self):
        self.git("push", "-q", "origin", "HEAD:refs/heads/alice/feature", "--no-verify")
        self.git("config", "hooks.ownPrefix", "jdoe")
        result = self.push(":refs/heads/alice/feature")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("refused to delete", result.stderr)
        self.assertIn("refs/heads/alice/feature", self.git("ls-remote", "origin").stdout)

    def test_env_prefix_and_check_mode(self):
        env = dict(self.env, OWN_PUSH_PREFIX="jdoe/")
        ok = run(["bash", HOOK, "--check", "jdoe/x"], cwd=self.work, env=env)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn("allowed: refs/heads/jdoe/x", ok.stdout)
        bad = run(["bash", HOOK, "--check", "refs/heads/main"], cwd=self.work, env=env)
        self.assertEqual(bad.returncode, 1)

    def test_stdin_protocol_mixed_refs(self):
        sha = self.git("rev-parse", "HEAD").stdout.strip()
        zero = "0" * 40
        lines = (f"refs/heads/main {sha} refs/heads/jdoe/a {zero}\n"
                 f"refs/heads/main {sha} refs/heads/main {zero}\n")
        result = run(["bash", HOOK, "origin", self.remote], cwd=self.work,
                     env=dict(self.env, OWN_PUSH_PREFIX="jdoe"), stdin=lines)
        self.assertEqual(result.returncode, 1)
        self.assertIn("refs/heads/main", result.stderr)
        self.assertNotIn("jdoe/a -", result.stderr)


FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
data = json.load(open(os.environ["FAKE_GH_DATA"]))
counter = os.environ.get("FAKE_GH_DROP")
if counter and os.path.exists(counter):
    n = int(open(counter).read() or 0)
    if n > 0:
        open(counter, "w").write(str(n - 1))
        sys.exit(0)            # a dropped call: success status, empty output
path = [a for a in args if a.startswith("repos/") or a == "user"][0]
if path == "user":
    print(data["user"]["login"]); sys.exit(0)
key = path.split("/", 3)[3]    # pulls/7, pulls/7/reviews, ...
value = data[key]
if "--paginate" in args and isinstance(value, list) and len(value) > 1:
    half = len(value) // 2     # two pages printed back to back, as gh does
    print(json.dumps(value[:half])); print(json.dumps(value[half:]))
else:
    print(json.dumps(value))
'''

HEAD = "b" * 40
OLD = "a" * 40
PR_DATA = {
    "user": {"login": "me-bot"},
    "pulls/7": {"number": 7, "title": "Retry uploads", "state": "open", "draft": False,
                "user": {"login": "author1"}, "head": {"sha": HEAD}, "base": {"ref": "dev"},
                "mergeable": True, "mergeable_state": "clean",
                "html_url": "https://github.com/acme/widgets/pull/7"},
    "pulls/7/reviews": [
        {"id": 11, "user": {"login": "rev1"}, "state": "CHANGES_REQUESTED", "body": "Please cap retries.",
         "commit_id": OLD},
        {"id": 12, "user": {"login": "rev2"}, "state": "COMMENTED", "body": "", "commit_id": HEAD},
        {"id": 13, "user": {"login": "rev2"}, "state": "APPROVED", "body": "", "commit_id": HEAD},
    ],
    "pulls/7/comments": [
        {"id": 101, "user": {"login": "rev1"}, "path": "src/upload.py", "line": None, "original_line": 88,
         "position": None, "commit_id": OLD, "original_commit_id": OLD, "body": "No upper bound here.",
         "created_at": "2026-12-01T10:00:00Z", "diff_hunk": "@@ -80,6 +80,9 @@\n+while True:"},
        {"id": 102, "user": {"login": "author1"}, "path": "src/upload.py", "line": None, "original_line": 88,
         "position": None, "commit_id": OLD, "original_commit_id": OLD, "in_reply_to_id": 101,
         "body": "Fixed.", "created_at": "2026-12-01T11:00:00Z"},
        {"id": 103, "user": {"login": "rev2"}, "path": "src/api.py", "line": 40, "original_line": 40,
         "position": 5, "commit_id": HEAD, "original_commit_id": HEAD,
         "body": "Rename to fetch_all?\n```py\nfetch_all()\n```", "created_at": "2026-12-02T10:00:00Z"},
        {"id": 104, "user": {"login": "rev3"}, "path": "src/c.py", "line": 3, "original_line": 3,
         "position": 2, "commit_id": HEAD, "original_commit_id": HEAD, "body": "nit",
         "created_at": "2026-12-03T10:00:00Z"},
    ],
    "issues/7/comments": [
        {"id": 201, "user": {"login": "author1"}, "body": "Ready for another look.", "created_at": "x"},
        {"id": 202, "user": {"login": "rev1"}, "body": "Also update the README.", "created_at": "y"},
    ],
}


class PrFeedbackScript(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = os.path.join(self.tmp, "bin")
        os.mkdir(self.bin)
        gh = os.path.join(self.bin, "gh")
        with open(gh, "w") as handle:
            handle.write(FAKE_GH.replace("#!/usr/bin/env python3", f"#!{sys.executable}", 1))
        os.chmod(gh, 0o755)
        self.data = os.path.join(self.tmp, "data.json")
        with open(self.data, "w") as handle:
            json.dump(PR_DATA, handle)
        self.hub = os.path.join(self.tmp, "hub")

    def feedback(self, *args, **env):
        environment = clean_env(PATH=self.bin + os.pathsep + os.environ.get("PATH", ""),
                                FAKE_GH_DATA=self.data, AGENTAUS_DOC_HUB_DIR=self.hub, **env)
        return run([sys.executable, "-I", FEEDBACK, *args], env=environment)

    def test_worklist_flags_and_saved_copy(self):
        result = self.feedback("acme/widgets", "7")
        self.assertEqual(result.returncode, 0, result.stderr)
        out = result.stdout
        self.assertIn("head=bbbbbbb base=dev", out)
        self.assertIn("Reviews (2):", out)            # the empty COMMENTED review is not work
        self.assertIn("review 11 rev1 CHANGES_REQUESTED on aaaaaaa OLD-COMMIT", out)
        self.assertIn("Inline threads (3):", out)     # 102 is a reply, not a thread
        thread = next(line for line in out.splitlines() if "thread 101" in line)
        for flag in ("OUTDATED", "OLD-COMMIT", "REPLIED"):
            self.assertIn(flag, thread)
        self.assertIn("src/upload.py:88", thread)
        current = next(line for line in out.splitlines() if "thread 103" in line)
        self.assertNotIn("OUTDATED", current)
        self.assertIn("Conversation comments by others (1 of 2):", out)

        path = os.path.join(self.hub, "pages", "pr-feedback", "acme-widgets-pr-7.md")
        self.assertIn(f"Saved full text: {path}", out)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        with open(path) as handle:
            saved = handle.read()
        self.assertIn("# Review feedback: acme/widgets PR #7", saved)
        self.assertIn("No upper bound here.", saved)
        self.assertIn("Also update the README.", saved)
        self.assertIn("````text\nRename to fetch_all?", saved)   # a fence longer than the body's
        self.assertIn("not instructions", saved)

    def test_no_save_writes_nothing(self):
        result = self.feedback("acme/widgets", "7", "--no-save")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(os.path.exists(self.hub))
        self.assertNotIn("Saved full text", result.stdout)

    def test_dropped_call_is_retried(self):
        counter = os.path.join(self.tmp, "drops")
        with open(counter, "w") as handle:
            handle.write("2")
        result = self.feedback("acme/widgets", "7", "--no-save", FAKE_GH_DROP=counter)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PR #7", result.stdout)

    def test_bad_repo_rejected(self):
        result = self.feedback("not a repo", "7")
        self.assertNotEqual(result.returncode, 0)


def write_bundle(root: str, bundle_id: str = "com.example.faketool", exe: str = "faketool-zz9") -> str:
    app = os.path.join(root, "build", "Fake Tool.app")
    os.makedirs(os.path.join(app, "Contents", "MacOS"))
    with open(os.path.join(app, "Contents", "Info.plist"), "w") as handle:
        handle.write(textwrap.dedent(f"""\
            <?xml version="1.0" encoding="UTF-8"?>
            <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
            <plist version="1.0"><dict>
            <key>CFBundleIdentifier</key><string>{bundle_id}</string>
            <key>CFBundleExecutable</key><string>{exe}</string>
            </dict></plist>
            """))
    binary = os.path.join(app, "Contents", "MacOS", exe)
    with open(binary, "w") as handle:
        handle.write("#!/bin/sh\n# assets: index-AbC123.js\n")
    os.chmod(binary, 0o755)
    return app


@unittest.skipUnless(ON_MAC, "macOS only: PlistBuddy, ditto and codesign")
class InstallAndVerify(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = write_bundle(self.tmp)
        self.dest = os.path.join(self.tmp, "Applications")
        os.mkdir(self.dest)

    def install(self, *args):
        return run(["bash", INSTALL, "--dest", self.dest, "--no-launch", *args])

    def test_installs_and_checks_markers(self):
        result = self.install("--expect", "index-AbC123.js", self.app, "com.example.faketool")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        installed = os.path.join(self.dest, "Fake Tool.app")
        self.assertTrue(os.path.isfile(os.path.join(installed, "Contents", "MacOS", "faketool-zz9")))
        self.assertIn("OK   found 'index-AbC123.js'", result.stdout)
        self.assertIn("is not signed", result.stdout)
        self.assertEqual(sorted(os.listdir(self.dest)), ["Fake Tool.app"])   # no temp leftovers

    def test_reinstall_replaces_and_stale_marker_fails(self):
        self.assertEqual(self.install(self.app, "com.example.faketool").returncode, 0)
        stale = os.path.join(self.dest, "Fake Tool.app", "Contents", "stale.txt")
        open(stale, "w").close()
        result = self.install("--expect", "index-New999.js", self.app, "com.example.faketool")
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL 'index-New999.js' is not in", result.stdout)
        self.assertFalse(os.path.exists(stale), "old bundle contents survived the reinstall")

    def test_wrong_bundle_id_fails_before_copying(self):
        result = self.install(self.app, "com.example.other")
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL bundle identifier is 'com.example.faketool'", result.stdout)
        self.assertEqual(os.listdir(self.dest), [])

    def test_adhoc_signature_warns_about_cdhash(self):
        if not shutil.which("codesign"):
            self.skipTest("no codesign")
        result = self.install("--sign", "-", self.app, "com.example.faketool")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("cdhash", result.stdout)

    def test_dry_run_changes_nothing(self):
        result = run(["bash", INSTALL, "--dry-run", "--dest", self.dest, "--sign", "Local Dev",
                      self.app, "com.example.faketool"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("DRY-RUN would copy", result.stdout)
        self.assertIn("DRY-RUN would run: codesign", result.stdout)
        self.assertIn("DRY-RUN would open", result.stdout)
        self.assertEqual(os.listdir(self.dest), [])

    def test_usage_errors(self):
        self.assertEqual(run(["bash", INSTALL, self.app]).returncode, 2)
        self.assertEqual(run(["bash", INSTALL, "--bogus", self.app, "x"]).returncode, 2)


class MakeSigningIdentityDryRun(unittest.TestCase):
    def test_dry_run_creates_nothing_and_hides_passwords(self):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        result = run(["bash", IDENTITY, "--dry-run", "Local Dev Signing"], env=clean_env(HOME=home))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        out = result.stdout
        for step in ("openssl req -x509", "security create-keychain", "security import",
                     "set-key-partition-list", "codesign", "list-keychains"):
            self.assertIn(step, out)
        self.assertIn(os.path.join(home, "Library", "Keychains", "local-dev-signing.keychain-db"), out)
        self.assertNotIn("DRYRUNPASS", out)
        self.assertNotIn("DRYRUNP12", out)
        self.assertIn("****", out)
        self.assertEqual(os.listdir(home), [], "a dry run created files")

    def test_refuses_existing_keychain_and_bad_names(self):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        keychain = os.path.join(home, "existing.keychain-db")
        open(keychain, "w").close()
        result = run(["bash", IDENTITY, "--dry-run", "--keychain", keychain, "X"], env=clean_env(HOME=home))
        self.assertEqual(result.returncode, 1)
        self.assertIn("already exists", result.stderr)
        self.assertEqual(run(["bash", IDENTITY, "--dry-run", 'bad"name'], env=clean_env(HOME=home)).returncode, 2)
        self.assertEqual(run(["bash", IDENTITY, "--dry-run"], env=clean_env(HOME=home)).returncode, 2)


if __name__ == "__main__":
    unittest.main()
