"""The graph's snapshot and scratch stay small for a project with large build output."""
import os
import subprocess

from agentaus_bridge import graph


def _project(tmp_path):
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.py").write_text("def f():\n    return 1\n")
    (root / ".gitignore").write_text("target/\n")
    (root / "target" / "debug").mkdir(parents=True)
    (root / "target" / "debug" / "big.bin").write_bytes(b"x" * 5_000_000)
    wt = root / ".claude" / "worktrees" / "w" / "target"
    wt.mkdir(parents=True)
    (wt / "big.bin").write_bytes(b"x" * 5_000_000)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return str(root)


def test_snapshot_skips_build_output_and_worktrees(tmp_path, monkeypatch):
    monkeypatch.setattr(graph, "_SNAPSHOT_BYTES", 1_000_000)  # the 10 MB of junk would exceed this
    cwd = _project(tmp_path)
    files = graph._project_files(cwd)
    assert "src/a.py" in files
    assert not [f for f in files if f.startswith(("target/", ".claude/worktrees/"))]
    dest = graph._snapshot(cwd, files, str(tmp_path / "pristine"))
    assert dest and os.path.isfile(os.path.join(dest, "src", "a.py"))
    assert not os.path.exists(os.path.join(dest, "target"))
    assert not os.path.exists(os.path.join(dest, ".claude"))


def test_non_git_project_skips_rust_target(tmp_path):
    root = tmp_path / "p"
    (root / "target").mkdir(parents=True)
    (root / "Cargo.toml").write_text("[package]\n")
    (root / "target" / "x.bin").write_bytes(b"x")
    (root / "main.rs").write_text("fn main(){}")
    files = graph._project_files(str(root))
    assert files == ["Cargo.toml", "main.rs"]


def test_set_aside_drops_repo_copies_and_caps_size(tmp_path, monkeypatch):
    scratch = tmp_path / "x-dyn"
    (scratch / "s1" / "1" / "repo").mkdir(parents=True)
    (scratch / "s1" / "1" / "repo" / "big").write_bytes(b"x" * 2_000_000)
    (scratch / "s1" / "1" / "answer.md").write_text("keep")
    graph._set_aside(str(scratch))
    prev = [p for p in tmp_path.iterdir() if ".prev" in p.name][0]
    assert (prev / "s1" / "1" / "answer.md").exists()
    assert not (prev / "s1" / "1" / "repo").exists()
    monkeypatch.setenv("AGENTAUS_SCRATCH_MAX_GB", "0")
    scratch.mkdir()
    (scratch / "f").write_text("data")
    graph._set_aside(str(scratch))
    assert not [p for p in tmp_path.iterdir() if ".prev" in p.name]
