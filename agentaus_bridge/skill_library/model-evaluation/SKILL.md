---
name: model-evaluation
description: Benchmark or A/B-compare models, endpoints, prompts or agent configurations on tasks a script can grade, with a held-out split, isolated repeated runs, a check that each arm really hit the intended model, and a pass rate with a 95% confidence interval. Use when asked to benchmark a model, compare two models or configurations, check whether a change helped or made things worse, run an eval, or fill a model card with numbers. Bundles a Wilson interval calculator and a resumable job runner.
license: Apache-2.0
metadata:
  adapted-for: agentaus
  source: user's Claude Code sessions (procedures mined 17 Dec 2026)
---

# Model evaluation

Most wrong conclusions from an eval come from the setup, not the model: an arm that
silently ran a different model or old code, runs that picked up the user's own settings,
a judge that graded generously, a tuning loop that saw the test set, or a 3-point
difference on 20 tasks reported as a win. This procedure fixes the arms and tasks first,
isolates every run, confirms what actually ran, and reports the noise with the number.

**There is no API or token limit on this model.** Run 3 or more repeats per arm, probe
every endpoint, and hand-check every non-pass; each makes the result more trustworthy.

Paths such as `scripts/wilson_ci.py` are relative to this skill's base directory (the
`Base directory for this skill:` line above). Run them by absolute path.

## When to use

- "Benchmark this model", "is A better than B", "did this change help", "run the evals".
- Comparing endpoints, quantised against full models, prompts, agent settings or harnesses.
- Filling a model card or report with measured numbers.
- Not for: running one long job → `long-running-jobs`; a statistics question about an
  existing dataset → `analyse-data`.

## Using Doc Hub

- **Save every transcript:** run the runner with `--pages eval-<name>`; each run's output
  goes to `~/.agentaus-bridge/doc-hub/pages/eval-<name>/<stamp>-<job id>.md` (mode 0600).
  Do not use it for runs that print keys or tokens.
- **Save the report** (arms, configuration, the table, the hand-check notes) to the same
  folder as `<stamp>-report.md`.
- **Query it later:** `agentaus_doc_hub` with `scope: "pages"`, such as "in eval-retry,
  which tasks did arm B fail and with what error?", instead of opening hundreds of files.
  Give that instruction to helpers that hand-check failures.
- **Code:** `scope: "code"` to find how the harness or endpoint is configured; `Read` the
  cited lines before relying on them.
- **Not ready** (a first ingest takes 20-40 minutes): `Grep` the results JSONL and the
  `--out-dir` files now.

## Steps

### 1. Fix the arms and the tasks

1. Write down each arm exactly: model ID, endpoint, quantisation, reasoning effort,
   `max_tokens`, temperature, system prompt, harness version.
2. Pick tasks a script can grade: unit tests that must pass, answer keys, expected JSON,
   exact-match fields. Write the grader before running anything.
3. Write the job list: one JSON line per (task, arm, repeat), each with a unique `id`.

### 2. Split tuning and held-out

1. Split the tasks into a tuning half and a held-out half, fixed by a seed, before any run.
2. Tune prompts, settings and graders only on the tuning half.
3. Score the held-out half **once**, at the end. If you change anything after seeing
   held-out results, the held-out number is no longer clean: say so in the report.

### 3. Probe each endpoint

Send one small request per arm and record:

- which parameters it accepts (and which it silently ignores or rejects);
- the usage fields it returns (prompt, completion and reasoning tokens);
- the shape of an error (status code and body), so retries can tell transient from fatal.

If a reasoning model returns an empty answer with `finish_reason: length`, its
`max_tokens` was spent on reasoning: raise it before the real run.

### 4. Run, resumably

1. Run the job list with the runner:

   ```bash
   python3 scripts/resumable_runner.py --jobs jobs.jsonl --results results.jsonl \
     --command 'sh run_one.sh {task} {arm} {repeat}' \
     --concurrency 8 --group-by server --group-limit 2 \
     --retries 3 --backoff 10 --retry-on '429|503|timeout|ECONNRESET' \
     --timeout 1800 --out-dir runs/ --pages eval-<name>
   ```

2. Cap in-flight calls per server (`--group-by`), so one arm does not starve or overload
   a shared server.
3. Retry only transient errors (`--retry-on`); every attempt and its reason is recorded.
4. Stop it at any time; running it again skips finished jobs.
5. For anything that takes hours, follow `long-running-jobs` (log, done line, provenance).

### 5. Isolate agent runs

For an agent harness such as Claude Code, each run gets a clean, fresh setup:

1. A fresh directory **outside any git repository**: `run=$(mktemp -d /tmp/eval-run.XXXXXX)`.
   Check `git -C "$run" rev-parse 2>/dev/null` prints nothing. A run inside a repository
   reads that repository's instructions and files.
2. Copy the task fixture into it.
3. A clean `HOME` (`$run/home`) so the user's `~/.claude` settings, skills and hooks do not
   leak in. Pass only the auth variables the arm needs.
4. Run with a bare environment and project-only settings:

   ```bash
   env -i HOME="$run/home" PATH=/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin \
     <auth and base-URL variables for this arm> \
     claude -p "$(cat "$run/prompt.md")" --model <arm model> \
       --output-format json --setting-sources project > "$run/result.json"
   ```

5. Put a `PreToolUse` hook in `$run/.claude/settings.json` that blocks side effects
   (sending mail, `git push`, publishing, posting to the web). A hook that exits with
   status 2 blocks the call:

   ```json
   {"hooks": {"PreToolUse": [{"matcher": "Bash",
     "hooks": [{"type": "command", "command": "python3 .claude/block.py"}]}]}}
   ```

   `block.py` reads the tool call as JSON on stdin and exits 2 when the command matches
   `git push|sendmail|osascript|curl .*-X (POST|PUT)`.
6. Check the JSON's per-model usage (`modelUsage`): every model listed must be one the arm
   intends. Subagents can run on another model without saying so.

### 6. Repeat and record

1. Run each (task, arm) at least 3 times.
2. Record per arm: pass rate, median wall time, error count, empty-answer count, tokens.

### 7. Confirm each arm hit the intended model

1. Read the server's log for routing lines: which model or upstream served each request.
2. Compare each server process's start time (`ps -o lstart= -p <pid>`) with the source or
   build modification time. A process older than the code still serves the old code.
3. An arm that did not hit its intended model is void: fix it and re-run that arm.

### 8. Grade

1. Grade by script first.
2. Use a model judge only for what a script cannot grade, with a written rubric.
3. Hand-check **every** non-pass: grader bug, harness error, or real model failure? Fix
   grader bugs and re-grade everything; report harness errors separately from failures.

### 9. Report

1. For each arm: `python3 scripts/wilson_ci.py <passes> <n>` → rate and 95% interval.
2. Compare two arms: `python3 scripts/wilson_ci.py <passes A> <n A> --vs <passes B> <n B>`.
   Overlapping intervals → report "no change detected", not a win.
3. Report n, score, 95% interval, median time, errors and empty answers per arm, and the
   held-out result separately from the tuning result.
4. Record the configuration customers actually get (model ID, quantisation, server flags,
   effort, `max_tokens`), not only the one that scored best.
5. Say plainly when a target was not met.

## Report template

```text
## <eval name> - <date>
Tasks: <n> held-out (<n> tuning), <k> repeats; graded by <script | script + judge>.

| Arm | n | Pass | 95% CI | Median s | Errors | Empty |
| --- | --- | --- | --- | --- | --- | --- |
| A <model, settings> | 60 | 41 (68.3%) | 55.8-78.7% | 94 | 2 | 0 |
| B <model, settings> | 60 | 44 (73.3%) | 61.0-82.9% | 101 | 1 | 1 |

Verdict: <no change detected | B higher> (<reason>).
Confirmed: <how each arm was checked to hit its model and current code>.
Configuration shipped to users: <exact settings>.
Not met: <target and the gap> | none.
```

## If this → do that

- Many empty answers from one arm → check `finish_reason` and reasoning tokens; raise
  `max_tokens`, then re-run that arm.
- An agent run edited files in the eval repository itself → the run directory was inside a
  repository; move runs to `mktemp -d` outside it.
- Results differ between your machine and a clean one → settings leaked from `~/.claude`;
  use a clean `HOME` and `--setting-sources project`.
- `modelUsage` lists a model you did not choose → subagents ran on another model; pin it
  in the arm's settings and re-run.
- A 70% vs 75% difference on 40 tasks → `wilson_ci.py 28 40 --vs 30 40` → intervals overlap
  → "no change detected".
- Tempted to tweak the prompt after seeing held-out failures → tweak on the tuning half
  only; if you already looked, say so and treat the held-out number as tuned.
- The server answered but its process started before the last code change → restart it
  (`launchd-services`), confirm the new PID, re-run that arm.

## Done when

- Every arm was probed, confirmed against server logs and process start times, and run at
  least 3 times per task.
- Every non-pass was hand-checked and labelled.
- The report gives n, pass rate, 95% interval and a verdict per comparison, the held-out
  result, and the configuration users get.
- Transcripts and the report are saved in the pages folder (or the reason they are not).

## Scripts

- `scripts/wilson_ci.py <passes> <n> [--vs <passes B> <n B>] [--confidence 0.95]` - Wilson
  interval, and a "within noise" verdict between two arms.
- `scripts/resumable_runner.py --jobs <jsonl> --results <jsonl> --command '<template>'` -
  runs one command per job with `--concurrency`, `--group-by`/`--group-limit`, `--retries`
  with `--retry-on`, `--timeout`, `--out-dir` and `--pages`; appends a result line per job
  and skips finished jobs on restart. Run it with `--help` for every option.
