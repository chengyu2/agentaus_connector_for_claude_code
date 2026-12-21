---
name: model-fingerprinting
description: Fingerprint a model endpoint or compare two deployments of the same model - sample the API, score the outputs against a reference bank with a detector such as lmfpd, respect per-server concurrency limits, run with the same reasoning effort the user uses, and report top-match counts with mean, SD and confidence intervals. Use when asked to fingerprint a model, compare two endpoints or servers, check what a production model is most similar to, or verify a model's identity from its outputs.
license: Apache-2.0
metadata:
  adapted-for: agentaus
  source: user's Claude Code sessions (procedures mined 21 Dec 2026 from Desktop-Comms model fingerprinting)
---

# Fingerprinting a model endpoint

A fingerprint run answers "what is this model most similar to?" by sampling its outputs and
scoring them against a reference bank. It goes wrong in the same few ways: the run uses a
different reasoning effort than the user's manual runs, so the numbers do not match their
experience; it hammers the server past its concurrency limit and gets 429s; it reports
partial results as final; or it blames the model when the detector's reference bank changed.
This procedure fixes the parameters first, caps the load, and separates "production changed"
from "detector changed".

There is no API or token limit on this model. Run enough rounds for stable means and SDs,
and re-score with both detector versions when the reference bank may have moved.

## When to use

- "Fingerprint agentaus.com.au", "compare rnd-02 with production", "what is this model most
  similar to", "is the deployment still the same model".
- Verifying a model's identity from its outputs, or checking whether a deployment changed.
- Not for: grading task outputs or A/B evals → `model-evaluation`. A long batch run →
  `long-running-jobs` (this procedure assumes you have read it).

## Rules

- **Never print API keys or tokens.** Read keys from env files into shell variables; redact
  them in any output, log or report.
- **Match the user's parameters.** If the user ran the detector by hand with
  `reasoning_effort: high`, the automated run must set it explicitly on every endpoint.
  An unset parameter lets each server use its own default, which is how two deployments of
  the "same" model come out different.
- **Respect per-server concurrency.** Find the limit (ask, or test with a few calls) and
  never exceed it. Cap each worker through a local proxy so the total per server holds even
  with several workers.
- **Smoke test before the full run.** One round per endpoint first. A 406 or 401 in the
  smoke test is a request-format or key problem, not a model difference.
- **A detector's streaming header can be rejected.** If the CLI sends a header the API
  rejects with 406, run it through a local proxy that strips or rewrites that header.
- **Partial results are labelled partial.** The detector may only write results when a
  process exits. To snapshot early, stop a worker (it saves completed rounds), analyse, and
  restart it for the rounds it still owes. Say "n rounds so far", never imply it is final.
- **Separate "production changed" from "detector changed".** Re-score the saved rounds with
  both the old and new detector versions. If the scores agree, the change is in the
  deployment, not the reference bank.
- **Report the uncertainty.** Give n, mean, SD, and mean ± 1 and 2 SD. At n=2 or 3, say the
  numbers are a first look, not a result. Clamp confidence percentages to 0-100%.
- **Check against the user's experience.** If the user says the result does not match what
  they see by hand, the first suspects are parameters (reasoning effort, temperature,
  streaming), not the model.

## Steps

### 1. Understand the detector

1. Read how the detector works: what it samples, what it scores, what its output means (for
   example, a list of candidate models each with a confidence).
2. Note the reference bank version. If a newer detector exists, note that too: the bank may
   have gained or lost models between runs.
3. If the detector has a CLI, prefer it over clicking a UI: it is repeatable and can run
   many rounds.

### 2. Find the endpoints and keys

1. Find each endpoint's base URL and key. Look in the project's `.env`, the user's config
   files, or ask. Never print the keys.
2. Test each key against its own endpoint. A key for one server may 401 on another.
3. Check CORS or direct-call options only if the detector needs them; prefer the CLI.

### 3. Smoke test

1. Run one round per endpoint with the exact parameters the full run will use.
2. On failure, read the status code and body: 401 is the key, 406 is the request format,
   429 is the load. Fix the cause, not the symptom.
3. If the CLI's request is rejected, run it through a local proxy that forwards to the
   endpoint with the offending header removed or rewritten. Verify the proxy with one round.

### 4. Run the full batch

1. Decide the sample size (for example 50 rounds per endpoint) and the parameters
   (`reasoning_effort`, temperature, max tokens) explicitly.
2. Run workers through the proxy, capped so each server stays at or under its concurrency
   limit. Two workers per server, each capped at half the limit, is a safe shape.
3. Follow `long-running-jobs`: log to a file, write results only on completion, and make the
   run resumable (a worker that skips already-finished rounds).
4. Do not start the analysis until the run is done, unless the user asks for a snapshot.

### 5. Analyse

1. For each endpoint, compute per round: the top match, its score, and its confidence.
2. Report, per endpoint: rounds scored, how often the top match was model X (count and
   percentage), and the score as mean ± SD with n.
3. Build the comparison table the user asked for: per metric, per endpoint, with n, mean,
   SD, mean ± 1 SD, mean ± 2 SD, and the 95% CI of the mean (clamped to valid range).
4. If the user asks "is it model X?", answer directly: how many rounds matched, the score
   mean ± SD, and the family match (for example DeepSeek) as a separate row.

### 6. Check what changed

1. If a newer detector version exists, re-score the saved rounds with both versions.
2. If the scores agree within tolerance, the deployment changed; if they differ, the
   detector's reference bank changed. Say which, with the numbers.
3. If the user's manual runs disagree with the automated ones, list the parameter
   differences (reasoning effort is the usual one) and re-run with the user's settings.

## If this → do that

| You see | Do |
| --- | --- |
| HTTP 406 on both endpoints | The request format is rejected; strip or rewrite the offending header via a local proxy |
| HTTP 401 on one endpoint | Wrong key for that server; find the right one, do not reuse the other's |
| One sample produced fewer numbers than the rest | Investigate that round before averaging it in |
| The user says "that is not what I see by hand" | Compare parameters first; re-run with the user's exact settings |
| A newer detector version exists | Re-score saved rounds with both versions before concluding the model changed |
| Results at n=2 or 3 | Label them a first look; the CI will be wider than the range of the data |
