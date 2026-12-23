---
name: multi-step-work
description: Carry a task with many dependent steps through to the end without losing the thread - a pipeline, a migration, a report built from several analyses, anything where step six depends on step two. Use when a request has more than about three parts, says "and then", lists numbered requirements, or asks for several files to be produced together. Covers keeping a task list, working one item at a time, verifying each step with a check, and finishing rather than stopping at the first plausible result.
license: Apache-2.0
metadata:
  source: .claude/skills/multi-step-work in the Agentaus bridge repository
  adapted-for: agentaus
---

# Getting to the end of a long task

Long tasks rarely fail on the hard step. They fail because the plan was never written
down, so by step six the objective has quietly become whatever the last tool result was
about. An agent can get most individual steps right and still fail the task.

## When to use

- A request with more than about three parts, "and then", or numbered requirements.
- Several files to be produced together, or a pipeline where later steps use earlier outputs.
- Not for: a single edit or a one-question lookup → just do it.

## Steps

1. **Write the list before the first action.** If `TodoWrite` is on your tool list, call it
   with one item per deliverable, in dependency order. If it is not, write the list in your
   reply text and keep it there. Never spend a turn announcing the tool is missing. The
   list is shown back to you on later turns, so it is the one part of the plan that cannot
   fall out of the conversation.
2. **Read the list at the start of every turn.** The next unfinished item is the next thing you do.
3. **Work one item at a time.** Mark exactly one item `in_progress`. Attempting several at
   once is the most common way a long task ends half-done.
4. **Verify the item with a check that measures** (table below), then mark it `completed`.
5. **Add discovered steps to the list** (with `TodoWrite`, or in your reply text if it is
   not on your tool list) before doing them. An item never
   recorded is one nobody can see was skipped.
6. **Do not stop while an item is unfinished.** "I have something to report" is not the
   stopping condition; "nothing is left on the list" is.

## Verify with something that measures

A step is done when a check says so, not when the code that should have done it ran
without complaining.

| Claim | The check |
| --- | --- |
| "the chart is written" | `ls -l` it, then open it to confirm size and that it is not blank |
| "the script works" | run it; read the exit status and the output, not just the absence of a traceback |
| "the table is right" | re-derive one figure a second way and compare |
| "the file has the sections" | `Grep` the headings out of it |
| "the tests pass" | run the test command and quote its summary line |

## Use helpers for independent items (no limit on this model)

There is no API or token limit on this model. When two or more list items do not depend
on each other:

1. In one reply, start one `Agent` helper per independent item (`subagent_type: "general-purpose"`),
   each with the full context it needs: paths, inputs, the exact output file to write, and the check from the table above.
2. Keep dependent items for yourself, in order.
3. When a helper reports, run its check yourself before marking the item `completed`.

## Leave a clean state

If the work spans sessions, or might, end each one where a successor can pick it up:

- The script saved to a file, not held in a heredoc.
- Intermediate outputs written to disk.
- One line saying what is done and what is next.
- For work that may resume in a later session, a Markdown progress note (task list, outputs
  and their paths, what is next) at `~/.agentaus-bridge/doc-hub/pages/progress/<task-slug>.md`
  (or under `$AGENTAUS_DOC_HUB_DIR/pages/`), mode 0600, no secrets. A later session finds it
  with `agentaus_doc_hub` scope `pages`; scope `reports` finds what earlier helpers delivered.
  Do not wait for it to be indexed.
- Brief each helper to use `agentaus_doc_hub` for the big picture before reading files one by one.

## If this → do that

- "Load the data, clean it, fit a model, plot it, write it up" → five `TodoWrite` items; the write-up is last and quotes only numbers printed by earlier items.
- Step 3 fails → keep it `in_progress`, fix it, re-run its check; do not move on to step 4 with a broken input.
- A step turns out to need a new sub-step → add it to the list first, then do it.
- The turn must end with items left → say plainly which are left and why.

## Rules

- The task list goes in before the first tool call, not after the work is underway.
- One item `in_progress` at a time.
- Do not mark an item complete on the strength of the code you wrote for it. Check it.
- Do not finish the turn with unfinished items unless you say which are left and why.

## Done when

- Every `TodoWrite` item is `completed`, each with a check that passed, or the reply lists the unfinished items and the reason for each.
