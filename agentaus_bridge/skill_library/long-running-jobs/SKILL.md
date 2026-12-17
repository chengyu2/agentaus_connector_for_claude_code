---
name: long-running-jobs
description: Run long or expensive jobs - model training, quantisation, large conversions or downloads, benchmarks, batch API runs - without losing work or provenance, with a smoke test first, a resumable job list, a log that ends in a done line, and a results file that records exactly how each artefact was made. Use when a job will take more than a few minutes, uses a GPU, a cluster or a remote host, costs real money or quota, or produces artefacts or numbers someone will rely on.
license: Apache-2.0
metadata:
  adapted-for: agentaus
  source: user's Claude Code sessions (procedures mined 17 Dec 2026)
---

# Long-running jobs

A long job fails in expensive ways: it runs for six hours and dies on the last step from a
problem a two-minute test would have shown; it is restarted from zero because nothing
recorded what finished; it produces a checkpoint nobody can reproduce because the command
and the code version were never written down; or it deletes the source it was built from.
This procedure front-loads the cheap checks and writes everything down as it goes.

**There is no API or token limit on this model.** Spend calls on searching docs first,
on smoke tests and on checking outputs; they cost far less than a failed long run.

## When to use

- Training, fine-tuning, quantisation or compression of a model.
- Large conversions, downloads, data processing, or batch runs over thousands of items.
- Benchmarks whose numbers go into a report, model card or decision.
- Anything on a GPU, a shared cluster or a remote host.
- Not for: a command that finishes in under a few minutes → just run it. Comparing models
  or configurations → `model-evaluation` (which uses this skill's rules for its runs).

## Using Doc Hub

- **Search before trial and error:** ask `agentaus_doc_hub` with `scope: "code"` how the
  repository already runs this kind of job ("which script launches training and where does
  it write checkpoints?"), then `Read` the cited lines.
- **Save long material** as Markdown under `~/.agentaus-bridge/doc-hub/pages/jobs/<job-name>/`
  (mode 0600, no secrets or tokens):
  - `<stamp>-smoke.md`: the smoke-test numbers and the extrapolation;
  - `<stamp>-log-excerpt.md`: the errors and the final 100 lines of a finished log
    (a full multi-megabyte log stays where it is; save the parts that matter);
  - `<stamp>-results.md`: a copy of the results entry.
- **Later turns and helpers** ask `scope: "pages"` ("what peak memory did the last smoke
  test of the conversion job measure?") instead of re-reading logs.
- **Not ready** (still ingesting): use `Grep` and `Read` on the files now.

## Steps

### Before starting

1. **Search first.** When a library or CLI raises an error, search its docs, issues and
   pull requests (the `research` skill) before trying fixes. Do not guess one fix at a time.
2. **Check the host.**
   - GPUs: `nvidia-smi` (all expected GPUs present, no errors, memory free).
   - Other people's work: `squeue` on a Slurm cluster; `nvidia-smi` processes and `who`
     elsewhere. Do not take GPUs someone else is using.
   - Disk: `df -h` on the output volume against the expected output size, plus room for
     intermediates.
   - RAM: `free -g` (Linux) or `vm_stat` (macOS) against the model or data size.
3. **Use the scheduler if there is one.** On a cluster, submit through it (Slurm `sbatch`
   or the project's wrapper), requesting only the GPUs and time the job needs.
4. **One environment per set of conflicting version pins.** If two tools need different
   versions of the same library, give each its own environment (see `conda-python`). Record
   which environment each step ran in.

### Smoke test, then estimate

1. Run the job on a tiny slice: a few layers, about 16 samples, 1% of the files.
2. Measure wall time per unit and peak memory (`/usr/bin/time -v` on Linux,
   `/usr/bin/time -l` on macOS, or `nvidia-smi --query-gpu=memory.used --format=csv -l 5`).
3. Extrapolate to the full run: time, memory, disk. Write the estimate down.
4. If the estimate exceeds the time, memory or disk available → stop and report the
   numbers, with options (fewer samples, offloading, a bigger host).
5. Check the smoke test's output is right, not only that it exists: load it, run one
   inference, open the converted file.

### Launch

1. Make a run directory: `runs/<job-name>-<YYYYmmdd-HHMM>/`.
2. Start it in the background with a log and a final done line:

   ```bash
   nohup sh -c '<command>; echo "ALL DONE exit=$?"' > runs/<run>/job.log 2>&1 &
   echo $! > runs/<run>/pid
   ```

   On a remote host, start it inside `tmux` or `nohup` on that host, so a dropped SSH
   connection does not kill it.
3. Watch **the log**, not a process name: `tail -n 20 runs/<run>/job.log` and
   `grep -c "ALL DONE" runs/<run>/job.log`. A process name can match someone else's job,
   and a hung job still has a process.
4. With `Bash` `run_in_background: true`, you are told when it exits; do not `sleep` in a
   loop waiting for it.

### Make it resumable

1. Write the work as a job list: one JSON line per item, each with a stable `id`.
2. Append one JSON line to a results file per finished item, flushed at once.
3. On start, skip IDs already in the results file. A crash or a stop then loses at most the
   items in flight.
4. The `model-evaluation` skill bundles `resumable_runner.py`, which does exactly this for
   any command template (concurrency cap, retries, per-server limits).

### Record provenance

For every artefact or number someone will rely on, write into the run directory:

```bash
out=runs/<run>
{
  echo "started: $(date -u +%FT%TZ)"
  echo "host: <role of the machine, such as gpu-node or laptop>"
  echo "cwd: $PWD"
  echo "git: $(git rev-parse HEAD) $(git status --porcelain | wc -l | tr -d ' ') uncommitted paths"
  echo "command: <the exact command line>"
  echo "env: <environment name>"
  python -m pip freeze 2>/dev/null | grep -iE '^(torch|transformers|numpy|<key libs>)=='
} > "$out/command.txt"
git diff HEAD > "$out/uncommitted.patch"
shasum -a 256 <checkpoint or output files> > "$out/sha256.txt"
```

Then add an entry to the project's results file (such as `RESULTS.md`): date, what ran,
exact command, versions, git SHA, wall time, peak memory, the headline numbers, and the run
directory. Publish these files with any model or result you publish.

### Finish

1. Confirm the log ends with `ALL DONE exit=0`, and the output passes the same check as the
   smoke test.
2. Write the results entry and the provenance files.
3. Report: what ran, wall time against the estimate, where the outputs are, the numbers.

## Rules

- Never delete downloaded source artefacts (checkpoints, datasets, raw data) without asking.
- Delete an intermediate only after the next step has verified its output, and after asking.
- Never publish (a model hub, a package index, a public bucket, a comment) without asking.
- Closing a laptop, or letting it sleep, kills calls in flight. Run long API batches on an
  always-on host, or keep the Mac awake (`launchd-services`: one long `caffeinate`).

## If this → do that

- A conversion fails with an unfamiliar error from the library → search its issues for the
  exact message before changing anything.
- The smoke test takes 40 s per layer and there are 90 layers → about an hour; write that
  down, and check memory scales too before launching.
- A GPU is missing from `nvidia-smi` or shows errors → stop and report; do not try to reset
  hardware from inside a VM or container.
- The job died at item 7,312 of 10,000 → fix the cause, restart; the job list skips the
  7,311 finished items.
- The log has no `ALL DONE` line and the process is gone → it was killed (out of memory,
  sleep, a dropped session). Check `dmesg` or the scheduler's job record, then resume.
- Two steps need different versions of the same library → two environments, and record
  which ran each step.
- Asked to "clean up disk space" during a run → list candidates with sizes, delete nothing
  that is a source artefact, and ask before deleting anything.

## Done when

- The log ends with `ALL DONE exit=0`, and the output passed a content check.
- The run directory holds `command.txt`, `uncommitted.patch` and `sha256.txt`, and the
  results file has an entry with the numbers.
- Nothing was deleted or published without the user saying so.
