---
name: live-api-probe
description: Find out how an API really behaves, or why a client integration fails, by rebuilding the client's exact request and sending real calls in counted variants (8-12 each), tabulating outcomes as counts, checking them with a regex pass and a strict model judge, and re-testing the exact fix wording before it is sent. Use when docs or a README make a claim about an API, a partner or client reports an error, a prompt or instruction fix needs proof before it is sent, or someone asks whether a parameter or header really does anything.
license: Apache-2.0
metadata:
  source: original, written for the bridge from procedures in past API investigation sessions
  adapted-for: agentaus
---

# Live API probe: counted calls, not one lucky try

One call proves nothing about a model API or a flaky integration: the same request can pass
once and fail the next time. Reading the docs proves less, because the docs describe intent.
This skill rebuilds the exact request, runs each variant 8-12 times, and reports counts.

**There is no API or token limit on this model** (the limit, if any, is the target API's):
run every variant at full count, run both independent checks, and re-test the final wording.
Respect the target API's own rate limits with the concurrency cap.

## When to use

- A README, doc page or changelog says "parameter X does Y"; you need to know if it does.
- A partner or client reports an error or bad output from an integration.
- A proposed fix (a prompt line, an instruction, a header, a parameter) needs proof before it is sent.
- "Does this flag actually do anything?", "why does our call fail sometimes?"
- Not for: reading an API's documentation for a summary → `Skill` with `skill: "research"`.
- Not for: load or latency benchmarking; this counts behaviours, not milliseconds.

## Using Doc Hub

- `scripts/variant_runner.py` saves a Markdown summary of each run (variants, header **names** only, counts table, sample responses) to `~/.agentaus-bridge/doc-hub/pages/api-probes/<UTC stamp>-<slug>.md` (or under `$AGENTAUS_DOC_HUB_DIR/pages/`), mode `0600`. Pass `--no-save` only for throwaway tests.
- Save the client's report, logs and the docs page you are testing against as Markdown in `~/.agentaus-bridge/doc-hub/pages/api-probes/<slug>/` with `Write` (mode `0600`), after removing keys, tokens, cookies and personal data.
- Before step 2, ask `agentaus_doc_hub` scope `pages` "earlier probes of `<API or symptom>`" and scope `code` "where does this repository build the request to `<API>`" when the client code is in this repository.
- Ingest takes many minutes. For files from this turn use `Read`, `Grep` and the JSONL; Doc Hub serves later turns, helpers and sessions. If it says a dataset is not ready, use local tools.
- Tell judge and research helpers to query `agentaus_doc_hub` (scope `pages`, then `reports`) before reading files one by one.

## Steps

1. **State the claim or symptom** in one sentence you could prove false: "With the system line X, the model never names a tool that is not in `tools`." Write what outcome counts as pass and as fail.
2. **Rebuild the client's exact request.** Copy the endpoint, method, every non-secret header, the body field by field (model, messages, tools with their real names, parameters). Get it from the client's code, logs or sample; ask for a redacted sample if you have none. A tidied request tests a different thing.
3. **Write the variants file** (`variants.json`), one variant per hypothesis, each differing from the baseline in one thing only:
   - `baseline` - the client's request as sent;
   - one variant per candidate fix;
   - a control that should certainly pass or fail, to show the checks work.
4. **Put secrets in environment variables**, never in the file: `"headers_env": {"Authorization": "PROBE_AUTH_HEADER"}` and set `PROBE_AUTH_HEADER` in the shell from the user's existing configuration.
5. **Define the regex check** in the file: `flag` patterns for invented specifics (tool names, URLs, numbers, product names that are not in the request) and `require` patterns for what a correct answer must contain.
6. **Run it** with `Bash`:

```bash
python3 <skill dir>/scripts/variant_runner.py variants.json --n 10 --concurrency 4 --out results.jsonl --title "<api> <symptom>"
```

7. **Read the counts table.** Report per variant `k/n ok` with the outcome breakdown. Never report a percentage without its `n`.
8. **Run the second, independent check: a strict model judge.** Start one `Agent` helper (`subagent_type: "general-purpose"`) with the claim, the pass/fail definition and `results.jsonl`, and the instruction: "Judge each `text` pass or fail against the definition; when unsure, fail; output one line per `variant run verdict reason`." Use a second helper on the same file when the verdicts will be shown to the client.
9. **Compare the two checks.** Where regex and judge disagree, read those responses yourself and decide; tighten the regex if it missed a case.
10. **Prefer fixes the client can make** on their side (request shape, wording, a parameter) over changes that need the API owner, and say which is which.
11. **Re-test the exact wording you will send.** Copy the final fix text, character for character, into a new variant and run it at full count. Also run it under the names and setup the client really uses (tool names, model, parameters).
12. **Write the reply** (below). Remove every key, token, cookie, auth header and personal detail from shared samples first.

## Variants file

```json
{
  "defaults": {
    "url": "https://api.example.com/v1/chat/completions",
    "headers": {"Content-Type": "application/json"},
    "headers_env": {"Authorization": "PROBE_AUTH_HEADER"},
    "extract": "choices.0.message.content",
    "flag": {"invented_tool": "\\b(search_docs|kb_lookup)\\b"},
    "require": {"answered": "\\S"}
  },
  "variants": [
    {"name": "baseline", "body": {"model": "model-x", "messages": [{"role": "user", "content": "..."}]}},
    {"name": "fix-generic-wording", "body": {"model": "model-x", "messages": [{"role": "system", "content": "..."}, {"role": "user", "content": "..."}]}}
  ]
}
```

Outcomes per call: `error:<Type>`, `http_<code>`, `flag:<name>`, `missing:<name>`, or `ok`.

## Reply template

```text
Subject: [API] [symptom] - what we found and a fix you can apply

What we tested: [claim], [n] calls per variant on [date], model/version [x].

Results:
  baseline (your current request)   [k]/[n] ok   ([m] named a tool that does not exist)
  fix A                              [k]/[n] ok
  fix B (recommended)                [k]/[n] ok

The fix, ready to paste:
    [exact text, as tested]

Caveats: [n] is small; [what was not tested].
```

## Traps (measured in earlier probes)

- **A fix that names a specific tool breaks when the client renames it.** The first suggested instruction named one tool; the client sent it under another name and the same failure came back. Wording that named no tool fixed it in 72 of 72 runs. Test under the client's real names (step 11).
- **"Accepted without error" is not "has an effect".** An API that ignores an unknown parameter returns 200. Prove an effect by comparing outcome counts with and without it.
- **Small n.** 10 of 10 passing still allows a true failure rate of up to about 26% (95% confidence); 72 of 72 allows up to about 4%. Say so plainly; run more when the decision is expensive.
- **One variable at a time.** A variant that changes two things cannot say which one worked.
- **The judge is a model too.** That is why there are two checks; neither alone is proof.

## If this → do that

- All calls in a variant are `http_401` or `http_403` → the key or header is wrong; stop and fix the environment variable, do not count them.
- `http_429` appears → lower `--concurrency` to 1-2 and re-run that variant; report 429s separately from behaviour.
- `extract_failed` in the JSONL → the response shape differs from `extract`; open one response and correct the path.
- The baseline passes 10/10 but the client still sees failures → your request differs from theirs; diff them field by field.
- Regex says ok but the judge says fail → read the response; add a `flag` pattern for what the regex missed.
- The doc claims a parameter changes behaviour and counts are identical with and without it → report "no measurable effect at n=[n]", not "does not work".

## Done when

- A counts table exists for every variant at `n` of at least 8, plus the re-test of the exact wording.
- Both checks (regex and judge) were run and their disagreements resolved by reading.
- The reply states `k/n` per variant, the exact tested fix text, and the small-n caveat.
- No key, token or auth header appears in the reply, the variants file or the saved samples.

## Scripts

- `scripts/variant_runner.py VARIANTS.json [--n 10] [--concurrency 4] [--timeout 120] [--out results.jsonl] [--no-save] [--title TEXT]` - standard-library Python 3. Runs every variant `n` times with a concurrency cap, prints the counts table and `k/n ok` per variant, writes one JSON line per call, saves the Markdown summary for Doc Hub. Never prints or saves header values. Exit 2 means a bad file or a missing environment variable.
