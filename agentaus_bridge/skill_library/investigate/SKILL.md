---
name: investigate
description: Cross-check a finding from several independent angles, with parallel helpers, before acting on it, so a confident guess is not mistaken for a fact. Use when being wrong would be expensive - before a refactor or a change to shared code, when tracing the cause of a bug, when a claim will go into a document someone signs or submits, or when the first answer looks too clean. Reports only what independent passes agree on, and names where they disagree.
license: Apache-2.0
metadata:
  source: .claude/skills/investigate in the Agentaus bridge repository
  adapted-for: agentaus
---

# Being sure, as distinct from sounding sure

A single pass produces one story about the evidence, and a fluent story is
indistinguishable from a correct one once it is written down. One real review proposed
four rows asserting certifications the company does hold, with nothing in the evidence
behind them. Nobody was lying; one pass simply never had to disagree with itself.

## When to use

Run two or three independent passes over the same question, as parallel `Agent` helpers,
and treat a fact as confirmed only when more than one pass finds it. There is no API or
token limit on this model, so spend the passes wherever being wrong is expensive:

| Situation | Why |
| --- | --- |
| Before changing shared code | The blast radius is what one angle cannot see |
| Tracing a cause | The first plausible cause is the one that stops the search |
| A claim going into a deliverable | Someone will rely on it who cannot check it |
| The answer looks unusually clean | Real systems have exceptions; one pass tends to miss them |

- Not for: locating one thing → `find-in-code` skill.
- Not for: taking inventory of a tree → `repo-survey` skill.
- Not for: covering an "all" question → `search-exhaustively` skill.

## Steps

1. **Ask one question, not three.** "Where is X, how is it called, and what breaks?" is
   three investigations sharing one budget. Ask the one whose answer you would act on.
2. **Start the passes together, each by a different method.** In one reply, make one
   `Agent` call per pass, with `subagent_type: "Explore"` (read-only) or `"general-purpose"`,
   `run_in_background: true`, and a short `description` such as `"Pass 1: trace callers"`.
   Give every helper the same question, the absolute repository path, and a different way in:
   - **Pass 1, from the code outward:** `agentaus_search`, then `agentaus_zoom` on each hit.
   - **Pass 2, from the usage inward:** `Grep` for the exact names, then `Read` each caller.
   - **Pass 3, the big picture:** `agentaus_doc_hub` (if the codebase is indexed), or the tests and docs that describe the behaviour.
3. **Brief each helper blind.** Tell it to return findings as `path:line` with one line of
   evidence each. Do not tell it what the other passes look for, or what you expect to find.
4. **Sort the findings when they report** into **agreed** (two or more passes) and **one pass only**.
   That split is the whole product; a summary that flattens it is the single-pass answer again.
5. **Treat the two kinds differently.**
   - Confirmed → state it and cite `path:line`.
   - One pass only → state it as unconfirmed, or verify it yourself with `agentaus_zoom` or `Read` before using it. Never drop the qualifier silently.
6. **Report disagreement as a finding.** Conflicting passes usually mean two code paths, an
   exception, or a stale comment. "Two of three passes said X; pass 3 found Y at `path:line`"
   is more useful than a clean sentence that hides it.
7. **Read anything you are about to quote.** Agreement says a fact is there; it does not give you the words.

## Using Doc Hub

- **Brief helpers to start with it:** tell every helper "use `agentaus_doc_hub` scope `code`
  for the big picture before reading files one by one, then quote only what you read".
- **Pass 3's tool:** `agentaus_doc_hub` scope `code` for how the behaviour works across the
  repository; scope `pages` when the claim rests on saved documents or web captures.
- **Earlier work:** scope `reports` finds what helpers in earlier turns already concluded.
  Treat a report as one more pass, not as confirmation on its own.
- **Save:** for an investigation that will be cited later, write the agreed and unconfirmed
  findings with `path:line` to `~/.agentaus-bridge/doc-hub/pages/investigations/<slug>.md`
  (or under `$AGENTAUS_DOC_HUB_DIR/pages/`), mode 0600 (`install -m 600`). No secrets.
- **Not ready:** do not wait for ingest; the other passes use local tools now.

## Fallbacks

- `agentaus_search` or `agentaus_zoom` not offered → pass 1 uses `Grep` with synonyms and `Read`.
- `agentaus_doc_hub` not offered, or the codebase is not indexed yet → pass 3 reads the tests (`Glob` `**/test*`) and the docs (`Glob` `**/*.md`).
- `Agent` not offered → run the passes yourself one after another, writing each pass's findings down before starting the next, and do not reuse a pass's conclusions as the next pass's starting point.

## If this → do that

- "Is it safe to rename `load_config`?" → pass 1 searches by meaning for config loading, pass 2 `Grep`s `load_config` and reads every caller, pass 3 reads the tests. Report callers found by two or more passes, and flag dynamic uses (strings, `getattr`) any single pass found.
- "Why do uploads fail after 30 seconds?" → passes trace from the timeout setting, from the error message, and from the logs or tests. Report the cause only if two passes reach it.
- "Confirm we are ISO 27001 certified for this bid" → passes search the evidence corpus, past submissions and certificates. No pass finds a certificate → the answer is "no evidence found", not "yes".

## Rules

- Do not launch an investigation you will summarise into one sentence anyway. If one search would do, search.
- Do not re-run the investigation hoping for a cleaner answer. The disagreement is the signal.
- Never write an unconfirmed item into a deliverable as fact. If it cannot be confirmed, the honest line is "no evidence found for this".

## Done when

- Every finding in the answer is labelled confirmed (with `path:line`) or unconfirmed.
- Every disagreement between passes is reported with where it comes from.
