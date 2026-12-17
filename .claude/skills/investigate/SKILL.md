---
name: investigate
description: Cross-check a finding from several angles before acting on it, so a confident guess is not mistaken for a fact. Use when being wrong would be expensive - before a refactor, when tracing a cause, when a claim will go into a document someone signs, or when the first answer looks too clean. Reports only what independent passes agree on.
---

# Being sure, as distinct from sounding sure

## The failure this exists to stop

A single pass produces one story about the evidence, and a fluent story is
indistinguishable from a correct one once it is written down. In this project that
shipped four proposed tender rows asserting **real certifications** — with nothing behind
them. Nobody was lying; one pass simply never had to disagree with itself.

## When it is worth it

Run **two or three independent passes** over the same question, as parallel `Agent`
helpers, and treat a fact as confirmed only when more than one pass finds it. That costs
more than one search, so spend it where being wrong is expensive:

| Situation | Why |
| --- | --- |
| Before changing shared code | The blast radius is the thing you cannot see from one angle |
| Tracing a cause | The first plausible cause is the one that stops the search |
| A claim going into a deliverable | Someone will rely on it who cannot check it |
| The answer looks unusually clean | Real systems have exceptions; one pass tends to miss them |

Not worth it for: locating one thing (**`find-in-code`**), taking inventory
(**`repo-survey`**), or covering an "all" question (**`search-exhaustively`**).

## The script

**1. Ask one question, not three.** "Where is X and how is it called and what breaks?" is
three investigations sharing a budget; each gets a third of the attention. Ask the one
whose answer you would act on.

**2. Start the passes together, each by a different method.** In one reply, start one
`Agent` helper per pass (`subagent_type: "Explore"` or `"general-purpose"`,
`run_in_background: true`, a short `description` such as `"Pass 1: trace callers"`).
Give every helper the same question and a different way in, for example:

- **Pass 1, from the code outward:** `agentaus_search`, then `agentaus_zoom` on each hit.
- **Pass 2, from the usage inward:** `Grep` for the exact names, then `Read` each caller.
- **Pass 3, the big picture:** `agentaus_doc_hub` (when the codebase is indexed), or the
  tests and docs that describe the behaviour.

Tell each helper to return findings as `path:line` with one line of evidence each. Do
**not** tell a helper what the other passes are looking for, or what you expect to find.

**3. Compare the passes when they report.** Sort every finding into **agreed** (two or
more passes found it) and **one pass only**. That division is the entire product: a
summary that flattens it is the single-pass answer again with extra steps.

**4. Confirmed and unconfirmed are different kinds of thing.**

- **Confirmed** — state it, cite `path:line`.
- **Unconfirmed** — state it *as* unconfirmed, or verify it yourself with `agentaus_zoom`
  before using it. Never promote it silently by dropping the qualifier.

**5. Disagreement is a finding.** If passes conflict, that usually means the code has two
paths, an exception, or a stale comment. Report the conflict and where it comes from.
"Two of three said X" is more useful than a clean sentence that hides it.

**6. Zoom on anything you are about to quote.** Agreement says a fact is there. It does
not give you the words.

## Rules

- Do not launch an investigation you will summarise into one sentence anyway. If a search
  would do, search.
- Do not re-investigate the same question hoping for a cleaner answer. The disagreement
  is the signal.
- Never write an unconfirmed item into a deliverable as fact. If it cannot be confirmed,
  the honest line is *"no evidence found for this"*.
