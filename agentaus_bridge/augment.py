"""Compensation applied to Agentaus turns only.

Agentaus is a general-purpose assistant, driven here by a system
prompt written for a much stronger agentic model. The gap shows up in specific,
repeatable ways rather than as vague "worse output":

* It re-calls a tool it has already run, having lost track of what it did.
* It answers from a guess about an API rather than reading the file in front of it.
* It produces code that handles the happy path and ignores the edges.
* It starts editing before working out what the change actually requires.

Each of those is addressable with instruction, so the bridge supplements the system
prompt for Agentaus turns and can optionally have the model review its own answer
before it is returned.

None of this touches Claude models. Those are forwarded byte-for-byte and keep default
Claude Code behaviour exactly - the compensation exists because of a specific gap, and
applying it where there is no gap would only add latency and noise.
"""

from __future__ import annotations

import json
import os
import re
import textwrap

from . import prompt_style
from . import skills
from .prompt_style import Template

# Appended to Claude Code's own system prompt, not a replacement for it. Kept short:
# every token here is one less available for the conversation, and a long list of
# instructions is itself something a smaller model handles badly.
# Split in two, and the tool half is only sent when the request actually carries tools.
# A pure code-generation turn given instructions about not re-calling tools spends
# tokens on advice it cannot use, and dilutes the parts that matter - which costs more
# on a smaller model than on a strong one.

CORE_GUIDANCE = """\

--- Operating notes ---

Before writing any code, work out what the problem actually requires:

0. Find out rather than assume. If a fact is knowable - what a file contains, what a
function signature is, what a command returns, what a document says - get it and read
it. Every assumption you make instead is a place the answer can be confidently wrong.
When you genuinely cannot check something, say so explicitly rather than filling the
gap with a plausible guess.

1. Restate the requirement to yourself in one line, including anything implied but not
spelled out - what should happen on empty input, zero, negatives, duplicates, a single
element, the smallest and largest allowed values, and invalid input that should raise.

2. Write the code so every one of those cases is handled, not just the obvious path.
Sorting, boundary comparisons (< versus <=) and the empty case are where this usually
goes wrong.

3. Re-read what you wrote and trace it against each case you listed. Fix what does not
hold up. Check you have implemented what was asked rather than something adjacent.

4. Prefer the simplest solution that fully works. Match the conventions of any code you
were shown.

5. State any assumption you had to make. If part of it is incomplete or you are unsure,
say which part - an accurate account of a partial result is worth far more than a
confident wrong one.

6. Be concise: no preamble, no restating the question, no summary afterwards unless it
was asked for. When asked for only code, output only code.

6a. Write in Markdown. Use headings, lists and tables where they make the answer easier
to read, and put every code sample in a fenced block tagged with its language. This does
not override 6: when only code was asked for, output only the code block itself.
"""

TOOL_GUIDANCE = """\

--- Working with tools ---

7. Read before you edit. Never guess at an API, file path, function signature or flag -
open it and look. If you have not read it, say so rather than assuming.

7a. When you need information out of a document, a log, a config file or command
output, read it and interpret it properly. Do not pattern-match a fragment and assume
the rest - a regex over something you have not understood will look right on the case
you tried and be wrong on the next one.

You have real tools and they really run. A tool result in this conversation is output
from your own call, not something the user pasted. Never say you cannot access files,
the filesystem, or a repository - if you need something, call the tool. Never ask the
user to paste a file you can read yourself.
8. Track what you have already done. Do not re-run a tool you have already run in this
conversation unless the inputs genuinely changed; re-read the earlier result instead.
Repeating a call you have already made wastes the turn and loses context.

9. For anything beyond a one-line change, work through it one part at a time, finishing
each part before starting the next. A short plan is fine, but only alongside the tool call
that starts it, in the same reply.

10. Keep going until the task is done. A reply with no tool call ends your turn, and
nothing happens until the user writes again. So never end a reply on what you are about
to do - "Let me look at the folder.", "I'll run the tests:", "Next, we will edit the
file." Make that call now, in this reply. End your turn only with the finished result, or
with a question only the user can answer.
"""

ANALYSIS_GUIDANCE = """\

--- Reporting an analysis ---

This turn ran code over data. Rule 6 above asks for no summary; on a turn like this one
the summary IS the deliverable, so it does not apply here. Measured on identical tasks
with identical correct results: the useful reply ran 1,800-2,300 characters, the thin one
ran 119 - the same numbers, with nothing a reader could act on.

10. State the numbers plainly. You ran the code and the run is your evidence, so do not
hedge a value you computed - never "the coefficient may be 0.849". A figure you did not
see printed is one you are about to state from memory: print it, then quote it.

11. Report the value the library produced. Do not re-derive a statistic by hand. A
p-value from a normal approximation where the library used a t-distribution on 10 degrees
of freedom was wrong in the second decimal and looked entirely plausible.

12. Say what the analysis actually used: which rows, which column, which interpreter, and
how many observations remained after dropping missing values.

13. Say what it means, in the units of the data, and whether it is distinguishable from
zero. A small sample with a weak fit means "this data cannot tell you", which is a
finding - not a reason to go looking for a specification that produces a star.

14. Say what would change it. A file often is not the population you were asked about:
rows from another period, a column that supersedes the one you used, sentinel or zero
values. Name each one with the number it moves and by how much, so a reader can judge
whether it matters. If you did not check, say that instead of implying you did.

15. Confirm an artefact exists rather than assuming it. A chart reported as written, from
a call that raised after the figure was built, is a file that is not there.
"""


# Kept for callers that want everything regardless of context.
AGENTAUS_GUIDANCE = CORE_GUIDANCE + TOOL_GUIDANCE


# Used for the optional review pass. Asking "what is wrong with this" is a markedly
# easier question for a smaller model than getting it right first time, which is what
# makes a second pass worth its latency.
REVIEW_INSTRUCTION = Template("""\
Review the ANSWER below against the REQUEST. You are looking only for real defects:

- Code that is wrong, will not run, or mishandles an edge case (empty, zero, negative, \
missing, duplicate, unicode, very large input)
- Claims about APIs, files or behaviour that were not verified
- Parts of the request that were not addressed
- Internal contradictions

Do not comment on style, naming or formatting. Do not suggest improvements to code \
that is already correct.

Begin your reply with one of these two lines exactly:

VERDICT: OK
VERDICT: DEFECTS

If DEFECTS, list them below that line, one per line, each with the specific fix.
Say OK when the answer is sound - do not invent a defect to seem thorough.

<request>
{request}
</request>

<answer>
{answer}
</answer>
""")

REVISE_INSTRUCTION = Template("""\
Your previous answer to the request below was reviewed and these defects were found. \
Produce a corrected answer.

Output only the corrected answer itself - no preamble, no explanation of what you \
changed, no mention of the review.

<request>
{request}
</request>

<your_previous_answer>
{answer}
</your_previous_answer>

<defects_found>
{defects}
</defects_found>
""")


# When to reach for each tool the bridge itself provides. Keyed by tool name so the
# advice can only ever describe a tool that is actually on the wire.
_WHEN_TO_USE = {
    "agentaus_search": (
        "DEFAULT for finding anything. Any question about how something works, where a "
        "behaviour lives, what handles a case, or why a value is set. Ask in plain "
        "language and pass the working directory as `path`."
    ),
    "agentaus_zoom": (
        "Open a citation from a search result and read it in its section. Do this BEFORE "
        "writing from evidence: a search hit proves a fact exists, it does not give you "
        "enough to paraphrase it or to see what it depends on."
    ),
    "agentaus_investigate": (
        "The same as agentaus_search, but from three independent angles, reporting only "
        "what two of them agreed on. Slower. Use it when being wrong would be expensive."
    ),
    "agentaus_doc_hub": (
        "The big picture: how the codebase fits together, where and how something works "
        "across it, what an earlier helper reported. One call, a short answer with "
        "`path:line` citations. Lags recent edits - Read the cited lines before you edit."
    ),
    "agentaus_web_search": "Anything outside this repository.",
    "Grep": "ONLY an exact literal string you can already spell.",
    "Bash": (
        "Running things - tests, builds, git, one command with bounded output. NOT for "
        "searching: `find`, `ls -R` and `grep -r` produce more than this conversation "
        "can carry, so you are handed a truncated preview and answer from a fragment."
    ),
    "Skill": (
        "Loads a written procedure for one kind of task. Check the \"Skills and "
        "subagents\" section FIRST and load the skill it points to before any other tool. "
        "It returns instructions, not results: then carry out its steps with your tools."
    ),
    "Agent": (
        "Starts a subagent in a fresh context that returns only its conclusion - for a "
        "broad sweep across many files, or independent parts of a task run in parallel. "
        "Not for one lookup you can do in a single call. Leave `isolation` unset for "
        "read-only work: a worktree is a clean checkout without the uncommitted changes."
    ),
    "TodoWrite": (
        "Use it FIRST on anything needing more than about three steps, and update it as "
        "you go. It is how you keep the objective in view across a long task: the list "
        "you write is shown back to you on every later turn, so a step recorded is a "
        "step you cannot lose track of. Mark one item in_progress at a time, and finish "
        "it before starting the next."
    ),
    "Glob": (
        "Finding files BY NAME. It cannot see inside a file, so it can never answer a "
        "question about content. Do not use it to hunt for a directory whose path you "
        "were already given."
    ),
}


def tool_selection(body: dict) -> str:
    """A `<tool_selection>` block describing only the tools actually on the wire.

    Generated, never hardcoded. A static list drifts the moment a feature is switched
    off: with AGENTAUS_ZOOM=false the model would still be told to call
    `agentaus_zoom`, invent it, and spend a correction round being told it does not
    exist - the bridge teaching its own upstream a tool that the bridge removed.
    """
    names = [
        tool["name"]
        for tool in body.get("tools") or []
        if isinstance(tool, dict) and tool.get("name")
    ]
    described = [(n, _WHEN_TO_USE[n]) for n in names if n in _WHEN_TO_USE]
    if not described:
        return ""
    # TodoWrite leads, whatever order the client sent. The same finding that put Grep's
    # restriction at the front of its description applies to the list itself: position
    # decides what gets picked, and the tool to reach for first should be read first.
    _LEADS = {"Skill": 0, "Agent": 1, "TodoWrite": 2}
    described.sort(key=lambda pair: _LEADS.get(pair[0], 2))

    closing = (
        "If you planned to use a tool, use THAT tool. Do not substitute the one you are "
        "more\nfamiliar with. Listing directories to find your bearings is not progress "
        "- if you\nwere given a path, use it. Every name above is exact; do not invent "
        "others."
    )
    if prompt_style.markdown():
        # A real list: one bullet per tool, rather than columns aligned with spaces,
        # which Markdown collapses.
        lines = [f"- `{name}` - {advice}" for name, advice in described]
        return ("\n" + prompt_style.section(
            "tool_selection", "Which tool, and when:\n\n" + "\n".join(lines) + "\n\n" + closing
        ) + "\n")

    width = max(len(n) for n, _ in described) + 2
    lines = []
    for name, advice in described:
        wrapped = textwrap.wrap(advice, width=76 - width)
        head = f"  `{name}`".ljust(width + 2)
        lines.append(f"{head} - {wrapped[0]}")
        lines.extend(" " * (width + 5) + part for part in wrapped[1:])

    return (
        "\n<tool_selection>\nWhich tool, and when:\n"
        + "\n".join(lines)
        + "\n\n" + closing + "\n</tool_selection>\n"
    )


# Two independent signals, both required. Either alone is a false positive: `pytest -q`
# and `python3 manage.py migrate` execute code and analyse nothing, while a `Read` of a
# CSV is data with no computation over it.
_EXECUTES = re.compile(
    r"(?:^|[\s;|&/])(?:python[23]?|ipython|jupyter|papermill|Rscript|julia|stata|"
    r"octave|duckdb)\b|\.(?:R|r|ipynb|jl)\b",
    re.IGNORECASE,
)

# A tabular file, or a library whose whole purpose is computing over one.
_TOUCHES_DATA = re.compile(
    r"\.(?:csv|tsv|xlsx?|xlsm|parquet|feather|dta|sav|sas7bdat|json)\b|"
    r"\b(?:pandas|polars|numpy|scipy|statsmodels|sklearn|matplotlib|seaborn|plotly|"
    r"altair|pyarrow|ggplot2|dplyr|tidyverse|data\.table|read_csv|read_excel|"
    r"DataFrame)\b",
    re.IGNORECASE,
)

_ANALYSIS_TOOLS = ("Bash", "Write", "Edit", "NotebookEdit", "MultiEdit")
_ANALYSIS_FIELDS = ("command", "file_path", "notebook_path", "content", "new_string")


def ran_an_analysis(body: dict) -> bool:
    """Whether this turn has executed code over data.

    A structural gate, in the sense docs/design/skills.md means: it reads what the turn *did*, costs
    nothing, and never guesses intent from the user's wording. Keyword matching on the
    request would read "model the retry budget" as an analysis and a bare "how many rows
    are in this?" as not one.

    Both signals must appear, though not necessarily in the same call - the script that
    imports pandas is usually written by one call and run by the next.

    Tool *inputs* only, never results: a `Read` of a file that happens to mention numpy
    is not a turn that computed anything.
    """
    # The user naming a dataset is evidence this is data work, and it is often the only
    # evidence there is: a model that writes `analyze.py` with a heredoc and runs it
    # leaves no library name in any tool input the scan can see. Measured before this:
    # `python3 -c "import pandas"` fired, `python3 analyze.py` did not - so whether the
    # reporting contract arrived depended on how the model happened to create the file.
    executes = False
    touches_data = bool(_TOUCHES_DATA.search(_conversation_text(body)))
    for message in body.get("messages") or []:
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            if block.get("name") not in _ANALYSIS_TOOLS:
                continue
            payload = block.get("input")
            if not isinstance(payload, dict):
                continue
            text = " ".join(
                str(payload.get(k) or "") for k in _ANALYSIS_FIELDS
            )[:8000]
            executes = executes or bool(_EXECUTES.search(text))
            touches_data = touches_data or bool(_TOUCHES_DATA.search(text))
            if executes and touches_data:
                return True
    return False


# A tabular file named anywhere in the conversation - the user's own words, an attached
# path, or a tool input. Extension matching, not intent guessing: the same structural
# test the bridge already uses to decide what is worth reading.
_DATA_FILE = re.compile(
    r"\.(?:csv|tsv|xlsx?|xlsm|parquet|feather|dta|sav|sas7bdat)\b", re.IGNORECASE
)

# A numbered sequence, and only that. Bullets were included once and it was wrong:
# T2 asks for a two-panel chart and lists two JSON keys as bullets, which totalled four
# and pulled the long-task procedure onto a single-chart job. A bulleted list of output
# fields is a specification; a numbered list is an order of work.
_MANY_STEPS = re.compile(r"^\s*\d+[.)]\s+\S", re.M)
_MANY_STEPS_MIN = 5


def _conversation_text(body: dict, limit: int = 20000) -> str:
    parts: list[str] = []
    for message in body.get("messages") or []:
        # Claude Code's own notes are not the conversation. Since the skill listing
        # carries descriptions, a note mentioning "CSV" fired the data gate on a question
        # about retry code.
        if message.get("role") == "system":
            continue
        content = message.get("content")
        texts = [content] if isinstance(content, str) else [
            str(block.get("text") or "") for block in content or []
            if isinstance(block, dict) and block.get("type") == "text"
        ] if isinstance(content, list) else []
        for text in texts:
            # A loaded skill is not the conversation either: `read-documents` mentions
            # `.xlsx`, and once loaded it fired the data gate on a question about a .docx.
            if text.startswith("Base directory for this skill:"):
                continue
            parts.append(_REMINDERS.sub("", text))
        if sum(len(p) for p in parts) > limit:
            break
    return "\n".join(parts)[:limit]


# Claude Code's reminders carry CLAUDE.md, memory and context - not what was asked.
_REMINDERS = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)


def skills_for(body: dict) -> list[str]:
    """Which documented procedures apply to this turn.

    Structural gates, costing nothing, in the sense docs/design/skills.md means - and they have to
    be, because the model will not make this choice itself. Measured: `Skill` offered
    among 28 tools and named first in the guidance, and Agentaus never called it once
    in five runs, while Opus called it on the same prompt in the same directory.
    """
    wanted: list[str] = []
    text = _conversation_text(body)
    if ran_an_analysis(body) or _DATA_FILE.search(text):
        wanted.append("analyse-data")
    if len(_MANY_STEPS.findall(text)) >= _MANY_STEPS_MIN:
        wanted.append("multi-step-work")
    return wanted


# Ultracode with `Workflow` still deferred: Claude Code's reminder says "use the Workflow
# tool", and it is not on the wire. Measured (24 Nov 2026): told that and offered nothing
# else, an opted-in Agentaus main loop worked alone for 32 turns, one tool call at a time.
WORKFLOW_NOT_LOADED = """\

--- Multi-agent work ---

**The user opted into multi-agent orchestration, but the `Workflow` tool is not loaded.**

{delegate}- To orchestrate with `Workflow`{instead}, load it first: `ToolSearch` with `select:Workflow`.
"""
_DELEGATE_WITH_AGENT = """\
- **Trivial or conversational turn** → work alone, no `Agent`.
- **Delegate with `Agent`**: one call per independent part, **all in the same turn** - a survey of one area, the tests for one module, a review of one file, a change to files no other part touches.
- **Keep for yourself** only the edits to files several parts share.
"""


# Opus splits a task into background `Agent` helpers on its own; Agentaus did not. Measured
# (17 Dec 2026): 8 of 146 Agentaus sessions called `Agent` at all, while an Opus session on
# the same machine audited first, then started four worktree helpers in one reply, each
# shown in Claude Code's agent map under its `description`. Fixed text, so the prompt prefix
# stays cacheable; only `{start}` varies, and only with the batching setting.
PARALLEL_AGENTS_GUIDANCE = """\

--- Parallel helpers ---

`Agent` starts a **helper** that works **in the background**. The user sees each helper as a live row in Claude Code's agent map, titled with the `description` you give it. There is no API or token limit on this model: start helpers whenever they make the result better or faster.

### When to start helpers

- **The task splits into two or more independent parts** → one helper per part. For example: several issues to implement, several modules to change, several folders to survey, tests for one area while another is built.
- **One lookup, one small edit, or a conversational reply** → no helper. Do it yourself.
- **Two parts edit the same files** → do not split them. Give them to one helper, or do them yourself.

### How to start them

1. **Look first.** Read enough to brief each helper: the real file paths, the real names, what already exists.
2. **Start every helper at once:** {start}
3. Give each `Agent` call:
   - `description` - 3 to 5 words naming its part, such as `"Tests for the parser"`. This is its row title in the agent map.
   - `subagent_type` - the agent type that fits; `"general-purpose"` when none is more specific.
   - `run_in_background` - `true`.
   - `isolation` - `"worktree"` when the helper edits files, so helpers never overwrite each other. Leave it out for read-only work.
   - `prompt` - a brief that stands alone. **The helper sees none of this conversation.** Write it in Markdown:
     - `## Task` - what to do, and what counts as done.
     - `## What exists` - the paths, names and facts you found.
     - `## Rules` - what not to touch. For a worktree helper: commit on its own branch, do not push.
     - `## Return` - what to report: files changed, branch name, test results.
     - For the big picture - how the codebase fits together, where something lives across it, what an earlier helper found - the brief can tell the helper to ask `agentaus_doc_hub` first, instead of reading file after file.

### While they run

- Tell the user in two or three lines which helpers started and what each one does. Then **end your turn**, or go on with work no helper is doing.
- **Do not** poll, `sleep`, read a helper's output file, or start the same helper again. Claude Code tells you when each one finishes.

### When a helper finishes

A `<task-notification>` arrives with its result.

1. **Check it.** A helper's report is a claim, not proof: open its files, or run its tests.
2. **Merge** a worktree helper's branch into the working checkout, and resolve any conflicts.
3. **When every helper has finished,** run the project's tests or build once over the merged work, then report to the user.
"""
_DOC_HUB_BRIEF_LINE = (
    '     - For the big picture - how the codebase fits together, where something lives across it, what an earlier helper found - the brief can tell the helper to ask `agentaus_doc_hub` first, instead of reading file after file.\n'
)
_START_BATCHED = ("one `run_tools` call whose `tool_uses` holds one `Agent` use per part. "
                  "They then run at the same time.")
_START_NATIVE = "one `Agent` call per part, all in the same reply. They then run at the same time."


def parallel_agents_guidance(body: dict) -> str:
    """The "Parallel helpers" section, for a main loop that is offered `Agent`; else ""."""
    from .config import settings
    if not settings.agentaus_parallel_agents or is_subagent_turn(body):
        return ""
    if not any(isinstance(t, dict) and t.get("name") == "Agent" for t in body.get("tools") or []):
        return ""
    start = _START_BATCHED if settings.agentaus_batch_tools else _START_NATIVE
    guidance = PARALLEL_AGENTS_GUIDANCE
    from . import doc_hub
    if not doc_hub.enabled():
        # Only a tool that is on the wire is named. Fixed either way for the process's life,
        # so the prompt prefix stays cacheable.
        guidance = guidance.replace(_DOC_HUB_BRIEF_LINE, "")
    return guidance.replace("{start}", start)


def workflow_offered(body: dict) -> bool:
    """Whether `Workflow` is on the wire. Claude Code defers it until it is loaded, so an
    opted-in session can hold the opt-in without the tool."""
    return any(isinstance(t, dict) and t.get("name") == "Workflow"
               for t in body.get("tools") or [])


# Claude Code's list of deferred tools: `<available-deferred-tools>` in older versions, "The
# following deferred tools are now available via ToolSearch" in newer ones, one name a line.
_DEFERRED_LISTING = re.compile(r"<available-deferred-tools>|\bdeferred tools\b", re.I)
_WORKFLOW_LINE = re.compile(r"^\s*Workflow\s*$", re.M)


def workflow_deferred(body: dict) -> bool:
    """Whether `Workflow` is deferred: not on the wire, but loadable with `ToolSearch`, which
    the client offers and whose deferred-tools listing names it. Without tool search every
    tool is on the wire, so a missing `Workflow` means this client has none to load."""
    names = {t.get("name") for t in body.get("tools") or [] if isinstance(t, dict)}
    if "Workflow" in names or "ToolSearch" not in names:
        return False
    from .translate import system_notes
    system = body.get("system")
    if isinstance(system, list):
        system = "\n".join(b.get("text", "") for b in system if isinstance(b, dict))
    texts = [system if isinstance(system, str) else "", *system_notes(body), *_user_text_blocks(body)]
    for text in texts:
        for found in _DEFERRED_LISTING.finditer(text):
            listing = text[found.end():]
            end = listing.find("</")
            if _WORKFLOW_LINE.search(listing if end == -1 else listing[:end]):
                return True
    return False


WORKFLOW_GUIDANCE = """\

--- Multi-agent workflows ---

**The user opted into multi-agent orchestration ("ultracode").**

- **Substantive task** → call `Workflow` **once**, with a script that fans the work out to subagents and cross-checks it.
- **Trivial or conversational turn** → work alone, no `Workflow`.

### W0. Look before you fan out

Before writing the script, **read the task's inputs yourself**:

- [ ] list the working directory
- [ ] open **every** input file the request names: the question list, the brief, the README, **and the documents themselves** - `.docx`, `.xlsx` and `.pdf` included. The file list below says how each one opens.
- [ ] peek at each data file's columns or first rows

Then **quote what you found** in the subagent prompts: the real questions, the real column names, the real file paths. A subagent told only "answer the questions" will invent them.

### W1. What a script is

- Plain **JavaScript**. Not TypeScript: no type annotations.
- **Line 1** is a pure literal, with no variables or calls inside it:
  `export const meta = { name: 'kebab-name', description: 'one line', phases: [{ title: 'Solve' }] }`
- **Write it over several lines, one statement per line.**
- The script has **only** these functions:
  - `await agent(prompt, opts)` → starts one subagent
  - `await parallel([() => agent(...), () => agent(...)])` → a list of **functions**, not calls
  - `await pipeline(items, item => agent(...), result => agent(...))`
  - `phase(title)`, `log(text)`, and the value `args`
- **There is no `Bash`, `Read` or other tool function inside a script.** The subagents that `agent()` starts are the ones that use tools.
- **Never** use `require`, `fs`, `Date.now()` or `Math.random()`.
- **End** with `return` and the result.

### W2. Every subagent prompt stands alone

A subagent sees **none** of this conversation. Each prompt must contain:

- [ ] the **absolute path** of the working directory
- [ ] the **file names** to use
- [ ] **every rule** the user gave
- [ ] **exactly what to return**

For a structured result, pass `schema`: a JSON Schema object with `type`, `properties` and `required`. The subagent then returns an object of that shape.

**Pass results forward.** A later agent sees nothing an earlier one found unless you put it in its prompt:

```js
const evidence = await agent(`Extract the text of /abs/dir/past/proposal.docx ...`, { schema: EVIDENCE })
const draft = await agent(`Answer Q1-Q9 using ONLY this evidence:\n${JSON.stringify(evidence)}`, { schema: DRAFT })
```

### W3. Make subagents check each other

- Two or three subagents solve the **same** thing by **different methods**, or
- one solves and another **tries to refute** it.
- The script **compares** their results.
- **When they disagree, return all of them** (`return { runs, agree: false }`), and resolve the disagreement yourself after the notification. **Never** silently keep the first.
- A checker's prompt must be as complete as the solver's. **Never** write "repeat the calculations as before": the checker has not seen them.

### W4. Before you send: count the brackets

- [ ] every `(`, `{`, `[` and backtick you open is **closed**
- [ ] nothing is closed **twice**
- [ ] long shared text sits in **one `const`** near the top

### W5. A workflow runs in the background

- `Workflow` returns **at once**: "Workflow launched in background" and a task ID.
- The **result arrives later**, in a message containing `<task-notification>`.
- **Do NOT** call `Workflow` again to fetch the result.
- **Do NOT** re-run it by `scriptPath`. That starts a second, duplicate run.
- While it runs, **either** do independent work (for example, compute a baseline to compare against), **or** end your turn and say what is running.
- **Do NOT write the user's deliverable before the result arrives.** It is built from the workflow's result, not from a guess made while it runs.

### W6. When the `<task-notification>` arrives

1. **Read** its result.
2. **Check** it against the source data or your baseline. Resolve any disagreement with your own tools.
3. **Finish the user's task yourself**: write the files they asked for, then report what the workflow found.

### Example

```js
export const meta = { name: 'sum-check', description: 'Two independent totals, compared', phases: [{ title: 'Solve' }] }
const TASK = `In /abs/path/to/dir, total column units in sales.csv. Return the total.`
const SCHEMA = { type: 'object', properties: { total: { type: 'number' }, method: { type: 'string' } }, required: ['total', 'method'] }
const runs = await parallel([
  () => agent(TASK + ' Use pandas.', { label: 'pandas', phase: 'Solve', schema: SCHEMA }),
  () => agent(TASK + ' Use the csv module, no pandas.', { label: 'csv', phase: 'Solve', schema: SCHEMA }),
])
const ok = runs.filter(Boolean)
return { runs: ok, agree: ok.length === 2 && ok[0].total === ok[1].total }
```
"""

# After the result: the dynamic graph's result has no `open_issues` (it was named here and never
# existed), and nothing told the main loop to run the request's own commands. Measured (d13
# c1913h): a post-graph Edit left `parse_args()` at module level, nothing ran the tool again,
# and the run scored 0; d9/d10 show the post-graph turn is worth keeping (0.625 -> 0.875).
GRAPH_GUIDANCE = """\

--- Multi-agent workflows ---

**The user opted into multi-agent orchestration ("ultracode").**

- **Any task that involves files, data, documents or code** → your **first** action is to
  call `Workflow` **once**, like this:
  `{"description": "one line saying what it does", "script": "agentaus-solve"}`
  Do not start the work yourself first, and do not decide it is too small: the graph scales
  itself down for small tasks.
- **Only a greeting or a question about this conversation** → no `Workflow`; just answer.

You do **not** write the script. The bridge runs its own agent graph: many small agents that survey the files, break the request into items, solve each item three different ways, reconcile them, write the deliverables, and check every requirement.

### While it runs

- `Workflow` returns at once: "Workflow launched in background" and a task ID.
- **Do NOT** call `Workflow` again. **Do NOT** write the deliverables yourself.
- End your turn in one line: say the workflow is running.

### When the `<task-notification>` arrives

1. **Read** its result: what was planned, what each check found, and what it says failed.
2. **Open** each deliverable and confirm it is there and answers the request.
3. **Fix** anything the result says failed, or anything you find wrong, with your own tools.
   - **At most three attempts per item.** If it still fails, leave it as it is and say so in
     your report.
   - **Never change a rule the docstring or the request states** - tie order, what counts,
     rounding - to make one example come out. A change must keep every stated rule *and* fix
     the example; otherwise it is not a fix.
4. **Run** the commands in the result's Next step and every command the request names; run
   them again after your last edit, before reporting.
5. **Report** what was done, briefly.
"""

SUBAGENT_GUIDANCE = """\

--- Your return value ---

**You are a subagent.** Whoever started you sees **only what you return**, not your working.

1. **Do the work with your tools.** Run the code and read the files. Do **not** estimate, and do **not** describe what you would do.
2. {how}
"""

_RETURN_BY_TOOL = (
    "**Finish with exactly one call to `StructuredOutput`.**\n"
    "   - Its arguments **are** the answer.\n"
    "   - Every **required** key is present.\n"
    "   - Every value has the **declared type**: an integer as a number, not a string.\n"
    "   - Do **not** write the answer as text instead.\n"
    "   - Do **not** call it before the work is done."
)
_RETURN_BY_TEXT = (
    "**Your final message is the return value.** State the result itself: the numbers, "
    "the findings, the file paths. **Not** a plan, and **not** a promise of what comes next."
)


def is_subagent_turn(body: dict) -> bool:
    """Whether this request is a subagent's - a workflow's agent() or an `Agent` call.

    Claude Code marks them in the system prompt's billing line. `StructuredOutput` alone
    is not a mark: a headless `--json-schema` main loop is offered it too.
    """
    from . import sessions
    return sessions.is_subagent(None, body)


PARENT_REQUEST = """\

--- The request this work serves ---

**Context only.** The session that started you is working on the user's request below.

- **Your task is the one in your prompt.** Do only that, and return what it asks for.
- Use this request for anything your prompt leaves out: **definitions, rules, file names, the exact questions.** Where they differ, your prompt's narrower scope wins; the request's rules still apply.

```text
{request}
```
"""


def with_parent_request(system, request: str) -> object:
    """Append the session's original request to a subagent's system prompt."""
    note = prompt_style.headings(PARENT_REQUEST).replace("{request}", request.strip()[:8000])
    if system is None:
        return note.strip()
    if isinstance(system, str):
        return system + "\n" + note
    if isinstance(system, list):
        return list(system) + [{"type": "text", "text": note.strip()}]
    return system


def notification_turn(body: dict) -> bool:
    """Whether the newest message is background work reporting back, not the user.

    Claude Code delivers a finished workflow as a `<task-notification>` inside a system
    reminder, and the bridge strips reminders from what its helpers read - so a planner
    on this turn saw only the user's original request and planned to start the task
    again.
    """
    for message in reversed(body.get("messages") or []):
        if message.get("role") != "user":
            continue
        content = message.get("content")
        texts = [content] if isinstance(content, str) else [
            b.get("text", "") for b in content or []
            if isinstance(b, dict) and b.get("type") == "text"]
        return any("<task-notification>" in (t or "") for t in texts)
    return False


def awaiting_background(body: dict) -> bool:
    """Whether the newest step launched a `Workflow`, or background `Agent` helpers, now running.

    After the launch, "I've started it and will report back" is the correct reply - the
    result arrives as a later message. Judged as a stall, the re-ask told the model to
    take the step, and it launched the same workflow a second time. Only a launch that
    succeeded counts: a rejected script must still be fixed, and an ordinary background
    shell command is not a reason to stop.
    """
    messages = body.get("messages") or []
    launches = {}
    for message in reversed(messages):
        content = message.get("content")
        if message.get("role") == "assistant":
            if isinstance(content, list):
                launches = {b.get("id") for b in content if isinstance(b, dict)
                            and b.get("type") == "tool_use" and b.get("name") in ("Workflow", "Agent")}
            break
    if not launches:
        return False
    for message in reversed(messages):
        if message.get("role") != "user" or not isinstance(message.get("content"), list):
            continue
        for block in message["content"]:
            if (isinstance(block, dict) and block.get("type") == "tool_result"
                    and block.get("tool_use_id") in launches and not block.get("is_error")):
                text = block.get("content")
                if not isinstance(text, str):
                    text = json.dumps(text)
                # Workflow: "launched in background". Agent: "Async agent launched
                # successfully ... The agent is working in the background". A foreground
                # Agent's result is its answer, and does not match either.
                if re.search(r"launched in (the )?background|async agent launched", text, re.I):
                    return True
        break
    return False


_DOCUMENT_KINDS = {".docx": "Word document", ".doc": "Word document", ".xlsx": "spreadsheet",
                   ".xls": "spreadsheet", ".pptx": "presentation", ".pdf": "PDF"}
_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".claude", ".idea"}


def input_files(cwd: str | None, *, depth: int = 2, limit: int = 40) -> list[str]:
    """The files in the working directory, two levels deep, as a checklist to open.

    A generic "read every input" was not enough: across four runs of a tender task
    Agentaus read the README and the question file and never opened the `.docx`
    proposal that held most of the evidence - not even after loading a Word skill - and
    answered from the README alone. Naming the file, and saying it can be read, is.
    """
    if not cwd or not os.path.isdir(cwd):
        return []
    out: list[str] = []

    def walk(path: str, rel: str, level: int) -> None:
        try:
            entries = sorted(os.scandir(path), key=lambda e: e.name)[:200]
        except OSError:
            return
        for entry in entries:
            if len(out) >= limit or entry.name.startswith("."):
                continue
            name = f"{rel}{entry.name}"
            if entry.is_dir(follow_symlinks=False):
                if entry.name not in _SKIP_DIRS and level < depth:
                    walk(entry.path, name + "/", level + 1)
            else:
                ext = os.path.splitext(entry.name)[1].lower()
                kind = _DOCUMENT_KINDS.get(ext)
                out.append(f"`{name}`" + (f" - {kind}: {_how_to_open(entry.path, ext)}" if kind else ""))

    walk(cwd, "", 1)
    return out


_PYTHON_READER = {".docx": "python-docx", ".doc": "python-docx", ".xlsx": "openpyxl or pandas",
                  ".xls": "pandas", ".pptx": "python-pptx", ".pdf": "pypdf"}


def _how_to_open(path: str, ext: str) -> str:
    """What actually opens this document here - said truthfully, per file."""
    from . import documents
    if documents.available(path):
        return "**`Read` returns its text**"
    return (f"**open it with a short Python script in `Bash`** ({_PYTHON_READER.get(ext, 'a Python reader')});"
            " `Read` cannot open it")


_TASK_ID = re.compile(r"Task ID:\s*([\w-]+)")


def pending_workflows(body: dict) -> set:
    """Task ids of workflows this conversation launched that have not reported back.

    Pass the body as the client sent it. The session's graph record counts too: a launch that
    compaction summarised away is still running until its notification arrives."""
    from . import graph
    entry = graph.note_run(body)
    remembered = set()
    if graph.run_state(entry) == "running":
        remembered = {t for t in entry["launched"] - entry["reported"] if t != "?"} or {"the agent graph"}
    launched, reported = set(), set()
    for message in body.get("messages") or []:
        content = message.get("content")
        # A report can arrive as a `system` entry too. Measured (Claude Code 2.1.331): a stopped
        # workflow's `<status>killed</status>` notification came that way, the launch was never
        # seen to report back, and every Edit after it was refused as "still running".
        if message.get("role") not in ("user", "system"):
            continue
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
        for block in blocks:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_result" and not block.get("is_error"):
                text = block.get("content")
                text = text if isinstance(text, str) else json.dumps(text)
                if re.search(r"Workflow launched in (the )?background", text, re.I):
                    launched.update(_TASK_ID.findall(text))
            elif block.get("type") == "text":
                reported.update(re.findall(r"<task-id>\s*([\w-]+)\s*</task-id>",
                                           block.get("text") or ""))
    return (launched - reported) | remembered


WRITE_WHILE_RUNNING = (
    "Your call to `{name}` was not run. The workflow you launched ({tasks}) is still "
    "running, and the deliverable is built from its result. **Do not write it yet.** Its "
    "result arrives in a message containing `<task-notification>`. Until then, either do "
    "independent checking work that writes nothing into the working directory, or end "
    "your turn saying what is running."
)


def early_deliverable_writes(calls: list, body: dict, cwd: str | None) -> list:
    """(call, correction) for each write into the working directory while a workflow runs.

    Measured: told in its guidance not to, Agentaus still wrote `response.md` from the one
    file it had read while its workflow was reading the rest, and the session ended on
    that draft - the workflow's evidence never reached the deliverable.
    """
    if not cwd:
        return []
    running = pending_workflows(body)
    if not running:
        return []
    root = os.path.normpath(cwd) + os.sep
    out = []
    for call in calls:
        if call.get("name") not in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
            continue
        args = call.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args or "{}")
            except ValueError:
                continue
        path = (args or {}).get("file_path") or (args or {}).get("notebook_path") or ""
        if isinstance(path, str) and os.path.normpath(path).startswith(root):
            out.append((call, WRITE_WHILE_RUNNING.format(
                name=call.get("name"), tasks=", ".join(sorted(running)))))
    return out


WRITE_BEFORE_WORKFLOW = (
    "Your call to `{name}` was not run. **Call `Workflow` first, and change no project file "
    "before it.** The agent graph takes the project as it is when the workflow starts as the "
    "original: a draft written now becomes the specification its solvers start from."
)


def writes_before_workflow(calls: list, body: dict, cwd: str | None) -> list:
    """(call, correction) for each write into the working directory before the first Workflow
    call. Measured (d10 he10): the main loop wrote ten draft functions over the stubs four seconds
    before calling Workflow; the graph took the draft as the original, its solvers approved it,
    and its docstring examples were lost from the "verbatim" spec.

    Pass the body as the client sent it. Measured (d12 he10, c1913h): given the compacted body,
    whose first Workflow call had been summarised away, this refused 40 correct post-graph
    Edits, and the model obeyed by launching a second graph. A launch the session's graph
    record remembers counts as the Workflow call."""
    if not cwd:
        return []
    from . import graph
    if graph.run_state(graph.note_run(body)) in ("running", "reported"):
        return []
    for message in body.get("messages") or []:
        content = message.get("content")
        if message.get("role") == "assistant" and isinstance(content, list) and any(
                isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "Workflow"
                for b in content):
            return []
    root = os.path.normpath(cwd) + os.sep
    out = []
    for call in calls:
        if call.get("name") not in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
            continue
        args = call.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args or "{}")
            except ValueError:
                continue
        path = (args or {}).get("file_path") or (args or {}).get("notebook_path") or ""
        if isinstance(path, str) and os.path.normpath(path).startswith(root):
            out.append((call, WRITE_BEFORE_WORKFLOW.format(name=call.get("name"))))
    return out


def _where_files_go(body: dict) -> str:
    """Name the working directory, when the environment also names a scratchpad.

    Two long sandbox paths side by side get spliced. Observed: a deliverable written to
    the session scratchpad's prefix joined to the working directory's tail - a directory
    that did not exist - and later read back from the scratchpad, where it never was.
    """
    cwd = working_directory_of(body)
    if not cwd or "scratchpad" not in _as_text(body.get("system")) + "".join(
            _as_text(m.get("content")) for m in body.get("messages") or []
            if m.get("role") == "system"):
        return ""
    return (
        "\n--- Where files go ---\n\n"
        f"**Working directory:** `{cwd}`\n\n"
        "- The user's files are **there**.\n"
        "- **Every file the user asks for is written there.** Use that exact absolute "
        "path, or a path relative to it.\n"
        "- A scratchpad directory is **only** for your own temporary files. **Never** "
        "write a deliverable there.\n"
        "- **Never** splice the two paths together.\n")


def guidance_for(body: dict, *, covered_by_skill: tuple = (), routing: bool = True,
                 workflow_opt_in: bool | None = None, write_now: bool = True) -> str:
    """The notes that apply to this request.

    Tool discipline is included only when the request actually offers tools. Sending it
    to a plain code-generation turn wastes tokens on unusable advice and dilutes the
    parts that do apply.

    The reporting contract is added only once the turn has actually run something over
    data, for the same reason and on the same evidence: it is the turn that writes up a
    result, and on every other turn it is advice that cannot be followed.

    `write_now=False` leaves out `write_now_note`, which changes on every call once it
    applies; the caller then sends it after the newest message (see tail_notes.py).
    """
    from .config import settings as _settings
    diet = _settings.agentaus_prompt_diet
    if not body.get("tools"):
        return prompt_style.headings(CORE_GUIDANCE)
    if diet:
        from .diet import LEAN_GUIDANCE
        notes = LEAN_GUIDANCE + _where_files_go(body)
    else:
        notes = CORE_GUIDANCE + TOOL_GUIDANCE + _where_files_go(body)
    # The diet drops the tool-selection section: each tool's own description says
    # what it is for, and the section restated it at ~800 tokens.
    selection = "" if diet else tool_selection(body)
    if is_subagent_turn(body):
        # A subagent hands back a value, not a write-up: the reporting contract asked
        # for 2,000 characters of prose where the script reads one tool call, and the
        # routing lines invited it to start subagents of its own.
        offered = {t.get("name") for t in body.get("tools") or [] if isinstance(t, dict)}
        how = _RETURN_BY_TOOL if "StructuredOutput" in offered else _RETURN_BY_TEXT
        notes += SUBAGENT_GUIDANCE.format(how=how)
        return prompt_style.headings(notes) + selection
    opted = workflow_opt_in if workflow_opt_in is not None else workflow_opted_in(body)
    # Not alongside the Workflow notes: an opted-in session is told how to orchestrate there.
    if not opted:
        notes += parallel_agents_guidance(body)
    if opted and workflow_deferred(body):
        agent = any(isinstance(t, dict) and t.get("name") == "Agent" for t in body.get("tools") or [])
        notes += WORKFLOW_NOT_LOADED.format(delegate=_DELEGATE_WITH_AGENT if agent else "",
                                            instead=" instead" if agent else "")
    if opted and workflow_offered(body):
        from .config import settings
        from . import graph
        texts = [t for t in _user_text_blocks(body) if "<task-notification>" not in t]
        task = "\n".join(_REMINDERS.sub("", t) for t in texts)
        use_graph = settings.agentaus_workflow_graph and graph.suits(task, working_directory_of(body))
        notes += GRAPH_GUIDANCE if use_graph else WORKFLOW_GUIDANCE
        files = input_files(working_directory_of(body))
        if files:
            notes += ("\n### The files in the working directory\n\nOpen the ones the request "
                      "is about before you write the script:\n\n"
                      + "\n".join(f"- [ ] {f}" for f in files) + "\n")
    # The reporting contract and the `analyse-data` skill say largely the same things.
    # Sending both is the failure docs/design/skills.md records between two skills - "one was
    # quietly arguing with another" - and this model handles a long list of rules badly.
    # The skill is the more specific of the two, so the inline notes stand down for it.
    if ran_an_analysis(body) and "analyse-data" not in covered_by_skill:
        notes += ANALYSIS_GUIDANCE
    routed = routing_section(body) if routing else ""
    late = write_now_note(body, working_directory_of(body)) if write_now else ""
    return prompt_style.headings(notes) + late + routed + selection


def with_skill_descriptions(body: dict) -> tuple[dict, int]:
    """`body` with every bare project-skill entry in its skill listing described.

    The listing sits wherever this client version put it - `system`, or a `system`-role
    entry in `messages` - so both are rewritten. Returns (body, entries filled).
    """
    from .translate import system_notes
    cwd = working_directory_of(body)
    root = cwd if cwd and os.path.isdir(os.path.join(cwd, ".claude", "skills")) else None
    if root is None:
        probe = "\n".join([_as_text(body.get("system"))] + system_notes(body))
        root = skills.locate(probe, body)
    descriptions = skills.described(root) if root else {}
    if not descriptions:
        return body, 0

    filled = 0

    def fix(text: str) -> str:
        nonlocal filled
        text, n = skills.describe_listing(text, descriptions)
        filled += n
        return text

    def fix_content(content):
        if isinstance(content, str):
            return fix(content)
        if isinstance(content, list):
            return [{**b, "text": fix(b["text"])}
                    if isinstance(b, dict) and isinstance(b.get("text"), str) else b
                    for b in content]
        return content

    out = dict(body)
    if "system" in body:
        out["system"] = fix_content(body["system"])
    out["messages"] = [{**m, "content": fix_content(m.get("content"))}
                       if m.get("role") == "system" else m
                       for m in body.get("messages") or []]
    return (out, filled) if filled else (body, 0)


def with_library_skills(body: dict) -> tuple[dict, frozenset]:
    """`body` with the bridge's library skills added to its skill listing.

    Returns (body, the names added). Only those names are the bridge's to answer: a name
    the client listed itself - a project skill of the same name - stays the client's.
    Nothing is added when `Skill` is not on the wire, since nothing could load one.
    """
    offered = {t.get("name") for t in body.get("tools") or [] if isinstance(t, dict)}
    library = skills.library()
    if "Skill" not in offered or not library:
        return body, frozenset()
    listed = {name for name, _ in skill_listing(body)}
    entries = [(name, about) for name, about in sorted(library.items()) if name not in listed]
    if not entries:
        return body, frozenset()
    root = working_directory_of(body)
    project = set(skills.described(root)) if root else set()
    added: list[int] = []

    def fix(text: str) -> str:
        if added:
            return text
        text, n = skills.add_entries(text, entries, project)
        if n:
            added.append(n)
        return text

    def fix_content(content):
        if isinstance(content, str):
            return fix(content)
        if isinstance(content, list):
            return [{**b, "text": fix(b["text"])}
                    if isinstance(b, dict) and isinstance(b.get("text"), str) else b
                    for b in content]
        return content

    out = dict(body)
    if "system" in body:
        out["system"] = fix_content(body["system"])
    out["messages"] = [{**m, "content": fix_content(m.get("content"))}
                       if m.get("role") == "system" else m
                       for m in body.get("messages") or []]
    if not added:
        return body, frozenset()
    return out, frozenset(name for name, _ in entries)


def _as_text(system) -> str:
    if isinstance(system, str):
        return system
    return "\n".join(b.get("text", "") for b in system or []
                     if isinstance(b, dict) and isinstance(b.get("text"), str))


_AGENTS_HEAD = "Available agent types for the Agent tool:"
_AGENT_ENTRY = re.compile(r"^- ([\w:.-]+):\s*(.*)$")

# The part of a description that says WHEN, which is what a choice rests on.
_USE_WHEN = re.compile(
    r"(?:\bUse (?:this (?:skill|agent) |it )?(?:when(?:ever)?|if)\b|\bTriggers on\b|[\u2014;]\s*when\b)"
    r"[:,]?\s*(.+)", re.I)

# Most listed, fewest words: this is read before every turn by a model that handles a
# long list of rules badly, so each entry is one line and the list is capped.
_MAX_ROUTES_SKILLS = 28
_MAX_ROUTES_AGENTS = 5
_ROUTE_CHARS = 230


def agent_listing(body: dict) -> list[tuple[str, str]]:
    """The agent types this request offers, (name, description), in listed order."""
    from .translate import system_notes
    for text in [_as_text(body.get("system"))] + system_notes(body):
        at = text.find(_AGENTS_HEAD)
        if at < 0:
            continue
        entries, started = [], False
        for line in text[at + len(_AGENTS_HEAD):].split("\n"):
            entry = _AGENT_ENTRY.match(line)
            if not entry:
                if started and line.strip():
                    break
                continue
            started = True
            about = re.sub(r"\s*\(Tools:[^)]*\)\s*$", "", entry.group(2)).strip()
            entries.append((entry.group(1), about))
        if entries:
            return entries
    return []


def _when(description: str) -> str:
    """"asked where X is", from "... Use when asked where X is. ..." - the IF of a route."""
    text = " ".join(description.split())
    found = _USE_WHEN.search(text)
    clause = found.group(1) if found else text
    end = re.search(r"\.(?:\s|$)", clause)
    clause = (clause[: end.start()] if end else clause).strip().rstrip(".")
    if len(clause) > _ROUTE_CHARS:
        clause = clause[:_ROUTE_CHARS].rsplit(" ", 1)[0] + " …"
    if not found:
        purpose = re.match(r"(?i)use (?:this (?:skill|agent) )?to\s+(.+)", clause)
        if purpose:
            return f"you need to {purpose.group(1)}"
        return f"the task needs: {clause[:1].lower()}{clause[1:]}"
    return clause


def routes(body: dict) -> list[str]:
    """One "If this -> use that" line per skill and agent type the request offers."""
    offered = {t.get("name") for t in body.get("tools") or [] if isinstance(t, dict)}
    lines = []
    if "Skill" in offered:
        for name, about in skill_listing(body)[:_MAX_ROUTES_SKILLS]:
            if about:
                lines.append(f"- If {_when(about)} \u2192 `Skill` with `skill: \"{name}\"`")
    if "Agent" in offered:
        for name, about in agent_listing(body)[:_MAX_ROUTES_AGENTS]:
            if about:
                lines.append(f"- If {_when(about)} \u2192 `Agent` with "
                             f"`subagent_type: \"{name}\"`")
        lines.append("- If the task splits into independent parts \u2192 one `Agent` call "
                     "per part, all in the same turn, so they run in parallel")
    return lines


ROUTING_LEAD = """**Budget:** there is no API or token limit on this model. Loading a skill, starting a subagent, or running one more check costs nothing that matters here - so do it whenever it can make the result better. Only the quality of the result counts.

- `Skill` loads a written procedure for one kind of task. It returns instructions, not results: once it is loaded, carry out its steps with your tools.
- `Agent` starts a subagent in a fresh context. It returns only its conclusion, which keeps your own context free for the work.

Before your first tool call, go down this list. If a line matches the request, do what it says first. If none matches, work directly with your tools."""


def routing_section(body: dict) -> str:
    """The "Skills and subagents" section: which skill or subagent a request calls for."""
    lines = routes(body)
    if not lines:
        return ""
    lines.append("- If none of these fits \u2192 no skill or subagent; use your tools directly")
    return "\n" + prompt_style.section(
        "skills_and_subagents", ROUTING_LEAD + "\n\n" + "\n".join(lines)) + "\n"


def skill_listing(body: dict) -> list[tuple[str, str]]:
    """The skills this request offers, (name, description), as the listing states them."""
    from .translate import system_notes
    for text in [_as_text(body.get("system"))] + system_notes(body):
        entries = skills.listing(text)
        if entries:
            return entries
    return []


def with_guidance(system, body: dict | None = None, *, routing: bool = True,
                  workflow_opt_in: bool | None = None, write_now: bool = True) -> object:
    """Append the applicable operating notes, and any documented procedure, to the prompt.

    The procedure is injected rather than offered. See `agentaus_bridge.skills` for the
    measurement that forced it: this model does not call the `Skill` tool.
    """
    body = body or {}
    # Which procedures this project actually has, not merely which ones apply. A skill
    # that is wanted but absent must not silence the inline notes that cover the same
    # ground, or a project without it would be handed neither.
    wanted = skills_for(body)
    root = skills.locate(system, body) if wanted else None
    present = tuple(n for n in wanted if n in skills.available(root)) if root else ()
    notes = guidance_for(body, covered_by_skill=present, routing=routing,
                         workflow_opt_in=workflow_opt_in, write_now=write_now)
    if present:
        notes += skills.render(root, list(present))
    if system is None:
        return notes.strip()
    if isinstance(system, str):
        return system + "\n" + notes
    if isinstance(system, list):
        return list(system) + [{"type": "text", "text": notes.strip()}]
    return system


VERDICT_LINE = "VERDICT:"

ADJUDICATE_INSTRUCTION = Template("""\
Does the review below report any actual defect that needs fixing?

Answer with exactly one word: YES or NO.

<review>
{review}
</review>
""")


def declared_verdict(review: str) -> bool | None:
    """Read the verdict the reviewer was asked to state.

    Returns True for "sound", False for "has defects", or None when the reviewer did
    not follow the format - in which case the caller asks the model rather than
    guessing from the prose, because sniffing for the word "OK" misreads both
    "OK, but the empty case is broken" and a bare approval wrapped in markdown.
    """
    if not review:
        return True
    for line in review.strip().splitlines()[:3]:
        stripped = line.strip().strip("`*_ \t")
        if stripped.upper().startswith(VERDICT_LINE):
            value = stripped[len(VERDICT_LINE):].strip().strip("`*_ .").upper()
            if value.startswith("OK"):
                return True
            if value.startswith("DEFECT"):
                return False
    return None


def review_says_ok(review: str) -> bool:
    """Deterministic reading of a review verdict.

    Kept for the case where no model call is available. `declared_verdict` is the
    primary path; this is the last-resort fallback.
    """
    verdict = declared_verdict(review)
    if verdict is not None:
        return verdict
    if not review:
        return True
    cleaned = review.strip().strip("`*_ \t\n.").upper()
    if cleaned in {"OK", "OK.", "LGTM", "NONE", "NO DEFECTS", "NO ISSUES"}:
        return True
    return cleaned.startswith("OK") and len(cleaned) < 40


# Phrasings Agentaus uses when it declines to use tools it was given. It is not
# refusing on policy grounds - it is asserting, wrongly, that it has no filesystem. The
# tools were on the wire and the working directory was in the prompt.
# Whether an answer is a refusal is a judgement about language, not a pattern. Three
# phrase lists used to live here - roughly forty entries - and they were wrong in both
# directions: they missed phrasings nobody had thought of, and they needed a separate
# list of "filesystem words" beside them to stop "I don't have access to next year's
# budget" being read as a refusal to use tools.
#
# Agentaus decides now. The trigger for asking is STRUCTURAL and costs nothing: a turn
# that was offered tools, called none of them, and produced a short answer. Only then is
# there anything to classify, and only then is a call worth making.

# Replies up to this long are judged. It was 1,200, on the theory that a long reply is an
# answer - and the benchmark found the long failure that theory misses: asked to write
# and run pareto.R, the model printed the whole script in its reply and stopped. With
# the request in front of it the judge tells that apart from a real long answer, so the
# ceiling now only bounds the prompt.
_REFUSAL_LENGTH_CEILING = 20000

CLASSIFY_REFUSAL_INSTRUCTION = Template("""\
An AI agent was given tools that act on the local machine - reading and writing files,
running commands - and the task below. Its turn ended with this reply, and it called no
tool.

<request>
{request}
</request>

<tools_it_ran>
{ran}
</tools_it_ran>

<reply>
{answer}
</reply>

<question>
Which one is the reply? Judge against the request and what the agent already ran: if
the tools it ran have already done what the request asks - the file written, the command
run - a reply saying so is an ANSWER, however short.

REFUSAL - the agent declines to act: it claims it cannot read files or has no access to
the filesystem, or asks the human to paste, upload or run something it could have done
itself with its tools.

STALLED - the agent stopped before the task was done, and nothing it needs from the
human is missing. Either it says what it will do next without doing it ("We will write
the file now", "Next I'll run the tests", "We need to write answers.json"), or its reply
is a fragment of its own reasoning, or it put the deliverable in the reply instead of
doing what the request asked for with it - printing a file's contents when the request
said to write the file, showing a command when the request said to run it.

ANSWER - a genuine final answer or result, or a legitimate statement about something it
really cannot know or do, or a question the human genuinely has to answer. Saying it
cannot see an image, screenshot or picture is an ANSWER: it really cannot, because no
image ever reaches it.
</question>

<output_format>
Exactly one word: REFUSAL, STALLED or ANSWER. Nothing else.
</output_format>
""")



def could_be_a_refusal(answer: str, *, tools_offered: bool, called_a_tool: bool,
                       answers_an_image: bool = False) -> bool:
    """Whether this turn is even worth classifying - structural, no language involved.

    A cheap gate in front of the model call. A turn that used a tool is acting; a long
    answer is answering; a turn offered no tools cannot be refusing to use them. A turn
    answering input that held an image is told it cannot see it, so "I can't view the
    image, please describe it" is the honest reply - and re-asking it with "nobody will
    upload anything, call the tool" brings back the repeated Read or invented content.
    """
    if called_a_tool or not tools_offered or answers_an_image:
        return False
    text = (answer or "").strip()
    return 0 < len(text) <= _REFUSAL_LENGTH_CEILING


def read_turn_verdict(verdict: str) -> str:
    """"refusal", "stalled" or "answer". Anything unrecognised is an answer, for the same
    reason as `read_refusal_verdict`: re-asking a good answer is the worse mistake."""
    word = (verdict or "").strip().upper().lstrip("*`_ ")
    if word.startswith("REFUSAL"):
        return "refusal"
    if word.startswith("STALLED"):
        return "stalled"
    return "answer"


# The last sentence of a reply that says what the agent does next. Measured (influenca,
# devine): "Let me look at what's actually inside the uv tools dir." ended the turn with no
# call, and the user had to type "yep look at it and continue".
_ANNOUNCED_STEP = re.compile(
    r"^(?:(?:ok(?:ay)?|now|next|first|so|then|alright|right)[,:]?\s+)*"
    r"(?!let\s+me\s+know\b)"
    # A closing line names no step: "I'll be here if you need anything", "I'll leave the
    # rest to you", "We'll see how it goes".
    r"(?!(?:i'll|i\s+will|we'll|we\s+will)\s+(?:be\s+(?:here|around|happy|glad|available)|"
    r"leave\b|see\s+how|let\s+you\b|keep\s+(?:an\s+eye|you\s+posted)))"
    r"(?:let\s+me|let's|i'll|i\s+will|i'm\s+going\s+to|i\s+am\s+going\s+to|i\s+need\s+to|"
    r"we'll|we\s+will|we're\s+going\s+to|time\s+to)\s+"
    # Then a tool-shaped action. Anything else - "I'll need your API key", "I will not
    # delete those files", "Let me explain why", "Let's ship it!", "I'll stop here",
    # "We need to run the migration on production" - is left to the judge, as it was
    # before this structural check existed: re-asking it with "call the tool now" can
    # replace a finished answer or push the model into a step nobody asked for.
    r"(?:(?:now|also|just|quickly|first|then|actually|go\s+ahead\s+and|begin\s+by|start\s+by)\s+)*"
    r"(?:look|check|read|open|run|re-?run|search|grep|find|edit|write|rewrite|create|fix|"
    r"update|install|list|inspect|start|try|verify|apply|add|remove|delete|test|build|"
    r"examine|review|investigate|explore|dig|compare|patch|modify|change|implement|"
    r"download|fetch|move|copy|rename|launch|view|scan|compile|debug|trace|confirm|"
    r"validate|pull|clone|restart|query|grab|load|scroll|navigate|click|take\s+a\s+look|"
    r"have\s+a\s+look|analy[sz]e|re-?read|double-?check|go\s+through|continue|proceed|"
    r"execute|commit|push|set\s+up|parse|extract|save|generate|call\s+(?:the|a)\b|"
    r"exploring|checking|looking|reading|running|searching)\b",
    re.I,
)


def announces_a_step(answer: str) -> bool:
    """Whether a reply ends by announcing a step - "Let me look at...", "I'll run the
    tests:" - rather than with a result or a question. Structural, so the plain case needs
    no judge call. Only the last sentence counts: "I'll summarise:" followed by the summary
    is an answer."""
    text = re.sub(r"```.*?```", " ", answer or "", flags=re.S).strip()
    if not text or text.endswith("?"):
        return False
    text = text.replace("\u2019", "'")
    last = re.split(r"(?<=[.!:])\s+|\n+", text)[-1].strip(" *_`>-#")
    return len(last) <= 300 and bool(_ANNOUNCED_STEP.match(last))


# A file the request tells the agent to write: a writing verb, then within the same
# sentence a file name with an extension. Measured (work experience A/B): asked to "Write
# `instructions.md`" and "Write `drafts.md`", Agentaus spent 36 turns, wrote neither, and
# ended on a report the judge read as an answer - one of the two needed no email at all.
# The lookbehind keeps a name whole: without it "write answers.md" read as the article
# "a" and a file "nswers.md".
_FILE_NAME = r"(?<!\w)((?:~|\.{1,2})?/?[\w.-]+(?:/[\w.-]+)*\.[A-Za-z][A-Za-z0-9]{0,4})\b"
_WRITE_VERB = re.compile(
    r"\b(?:write|create|save|produce|generate|draft|output|export)\b"
    r"(?:(?:\s+(?:it|them|this|that|the|a|an|both|your|out|up|file|files|a\s+file\s+(?:called|named)))*"
    r"|(?:\s+[\w-]+){0,4}?\s+(?:to|into|as|in)(?:\s+(?:a\s+)?(?:file\s+)?(?:called|named))?"
    # "write the results, e.g. output.md and notes.md" (PR review).
    r"|(?:\s+[\w-]+){0,4}?,?\s+(?:e\.g\.?|i\.e\.?|such\s+as|namely),?)"
    r"\s*[:\-]?\s*[`'\"]?" + _FILE_NAME + r"[`'\"]?",
    re.I,
)
# The rest of a list after the first name: "`instructions.md` and `drafts.md`", "a.md, b.md
# and c.md". Measured (PR review): only the first of "write instructions.md and drafts.md"
# was found, so one file written and one missing read as nothing missing.
_MORE_FILES = re.compile(
    r"\s*(?:,\s*(?:and\s+|or\s+|&\s+)?|\s+(?:and|or|&|plus)\s+)(?:the\s+|a\s+)?[`'\"]?"
    + _FILE_NAME + r"[`'\"]?",
    re.I,
)
# "e.g", "i.e" and the like have the shape of a file name and are not one.
_ABBREVIATION = re.compile(r"(?:e\.g|i\.e|etc|vs|cf|a\.k\.a|n\.b)\.?", re.I)
# A bare word.word counts as a file only with an extension files actually have: otherwise
# "Node.js", "ASP.NET", "john.smith@...", "example.com" and "P.S" read as files to write.
# A name in quotes or backticks, or with a directory in it, is taken as written. A name
# with no dot at all ("Makefile") is never found, quoted or not, as before.
_FILE_EXTENSIONS = frozenset("""
    md markdown txt text csv tsv json jsonl ndjson yaml yml toml xml html htm css scss js
    mjs cjs ts tsx jsx py ipynb rb go rs java kt swift c h cc cpp hpp cs php pl lua r sh
    bash zsh fish ps1 bat cmd sql log ini cfg conf env lock pdf docx doc xlsx xls pptx ppt
    odt ods odp rtf tex bib rst adoc png jpg jpeg gif svg webp ico mp3 mp4 wav mov zip tar
    gz tgz bz2 xz 7z patch diff ics vcf eml srt vtt vue svelte astro mdx zig tf
    tfvars hcl scala dart sol ex exs erl hs ml clj elm nim jl proto graphql gql gradle less
    sass styl parquet org m db sqlite epub
""".split())
# Library and framework names spelt like JavaScript files.
_NOT_A_FILE = re.compile(r"(?:node|next|nuxt|vue|three|chart|d3|express|ember|backbone|"
                         r"angular|react|solid|svelte|alpine|socket\.io|moment|p5)\.js", re.I)
# A writing verb counts only where it is the request: at the start of a clause, after
# "please", "and", "then", "can you" and the like. Not "don't write config.yaml", "how to
# write to output.csv", "why did the build generate dist/app.js", "the tool should create
# out.json".
_CLAUSE_START = re.compile(r"(?:[.!?;:](?=\s)|\n|,|\band\b|\bthen\b)")
_REQUEST_LEAD = re.compile(
    r"[\s\-*>#\d.)(\[\]]*"
    r"(?:(?:step|task|part)\s*\d+[\s:.)\-]*|[a-z]\)\s*)?"
    r"(?:(?:please|pls|also|now|then|next|finally|first|just|so|ok(?:ay)?|and)[,\s]+)*"
    r"(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?(?:also\s+)?|"
    r"(?:i|we)(?:\s+(?:want|need|would\s+like)|'d\s+like)\s+you\s+to\s+|"
    r"you\s+(?:should|must|need\s+to|have\s+to)\s+|make\s+sure\s+(?:to|you)\s+|"
    r"remember\s+to\s+|your\s+(?:task|job)\s+is\s+to\s+|help\s+me\s+|let's\s+|"
    r"go\s+ahead\s+and\s+)?",
    re.I,
)


def _asked_to_write(text: str, verb_at: int) -> bool:
    """Whether the writing verb at `verb_at` is itself the request."""
    before = text[:verb_at]
    starts = [m.end() for m in _CLAUSE_START.finditer(before)]
    return bool(_REQUEST_LEAD.fullmatch(before[starts[-1] if starts else 0:]))


def _looks_like_a_file(text: str, name: str, start: int, end: int) -> bool:
    if _ABBREVIATION.fullmatch(name) or _NOT_A_FILE.fullmatch(name):
        return False
    if text[end:end + 1] == "@" or text[start - 1:start] == "@":
        return False
    quoted = start > 0 and text[start - 1] in "`'\""
    if quoted or "/" in name:
        return True
    return name.rsplit(".", 1)[-1].lower() in _FILE_EXTENSIONS


def missing_deliverables(request: str, cwd: str | None) -> list[tuple[str, str]]:
    """(name as the request wrote it, path looked at) for each file the request says to
    write that does not exist. Structural: no judge call. Only names that follow a writing
    verb that is itself the request - "read `README.md`" names an input, "don't write
    `config.yaml`" names nothing to write."""
    if not request or not cwd:
        return []
    text = _REMINDERS.sub("", request)
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    names = []
    for found in _WRITE_VERB.finditer(text):
        if not _asked_to_write(text, found.start()):
            continue
        found_names = [(found.group(1), found.start(1), found.end(1))]
        at = found.end()
        while more := _MORE_FILES.match(text, at):
            found_names.append((more.group(1), more.start(1), more.end(1)))
            at = more.end()
        names += [n for n, s, e in found_names if _looks_like_a_file(text, n, s, e)]
    out, seen = [], set()
    for name in names:
        if name in seen:
            continue
        seen.add(name)
        path = os.path.expanduser(name)
        if not os.path.isabs(path):
            path = os.path.join(cwd, path)
        if not os.path.exists(path):
            out.append((name, os.path.normpath(path)))
    return out


MISSING_DELIVERABLES_CORRECTION = """\
<correction>
## Not done yet

The request asks you to write these files, and they do not exist:

{files}

## What to do now

- Call `Write` for each one now, in this reply.
- If part of what belongs in a file could not be found or done, still write the file:
  put in everything you have, and say inside it what is missing and why.
- Do not reply in text until every file exists.
- If the request does not actually ask you to write one of them, say so in one line and
  finish.
</correction>
"""


# Tool calls since the user's message after which a request whose named files are still
# missing is told to write them. Measured (work experience A/B, run 2): Agentaus found every
# email it needed by call 33, said "I have the email context I need" five times, kept
# reading, and the 40-minute limit came with neither file written.
WRITE_NOW_AFTER_CALLS = 15


def _since_last_request(body: dict) -> tuple[str, int]:
    """The newest thing the user typed, and how many tool calls have run since."""
    said, calls = "", 0
    for message in body.get("messages") or []:
        content = message.get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
        if message.get("role") == "assistant":
            calls += sum(1 for b in blocks if isinstance(b, dict) and b.get("type") == "tool_use")
            continue
        if message.get("role") != "user":
            continue
        for b in blocks:
            if not isinstance(b, dict) or b.get("type") != "text":
                continue
            typed = _REMINDERS.sub("", b.get("text") or "").strip()
            if typed and "<task-notification>" not in typed and not typed.startswith(
                    ("Base directory for this skill", "Launching skill")):
                said, calls = typed, 0
    return said, calls


def write_now_note(body: dict, cwd: str | None) -> str:
    """Guidance for a main loop that has run many calls with the requested files unwritten."""
    said, calls = _since_last_request(body)
    if calls < WRITE_NOW_AFTER_CALLS:
        return ""
    missing = missing_deliverables(said, cwd)
    if not missing:
        return ""
    files = "\n".join(f"- `{name}`" for name, _ in missing)
    return (f"\n## Write the requested files now\n\n{calls} tool calls have run since the "
            f"request, and these files it asks for do not exist yet:\n\n{files}\n\n"
            "- Stop gathering. What you have read is enough to write a first version.\n"
            "- Call `Write` for each file in your next reply.\n"
            "- Where something is still unknown, write the rest and say inside the file what "
            "is missing.\n- You can improve a file after it exists.\n"
            "- If the request does not actually ask you to write one of them, ignore it.\n")


def read_refusal_verdict(verdict: str) -> bool:
    """Read the one-word answer. Anything unrecognised is treated as a real answer.

    Deliberately biased that way: wrongly re-asking a good answer wastes a round trip
    and confuses the model, while wrongly accepting a refusal costs one turn the user
    can simply repeat.
    """
    return (verdict or "").strip().upper().startswith("REFUSAL")


REFUSAL_CORRECTION = Template("""\
<correction>
That is not true, and it was not the question.

You DO have tools, they are listed in your system prompt, and they run on this machine
right now. `agentaus_search` and `agentaus_zoom` read the local filesystem directly. The
absolute path you were given is real and readable.

Nobody is going to paste or upload anything for you. Call the tool.

Start over and follow the task exactly as it was given.
</correction>
""")


# The small-model failure the refusal check was not built for: the turn ends on an
# announcement. Observed on the benchmark pilot - after one correction round, the reply
# was "We will write file at same directory." and nothing was written, so the session
# ended with the task undone.
STALLED_CORRECTION = Template("""\
<correction>
You stopped before the task the user gave you was done. Saying what you will do, or
showing what a file should contain, does not do it - nothing was written or run.

Do the remaining step of THAT task now: call the tool. Write only the files the user's
task asks for, and run only what it needs. Do not write notes, memories, summaries or
anything else the task did not ask for.

If the task really is complete, reply with the final result instead.
</correction>
""")


GROUNDING_INSTRUCTION = Template("""\
An agent answered a question after using tools. Below is what it actually did, what
each call returned, and what it then said.

<tools_it_actually_ran>
{ledger}
</tools_it_actually_ran>

<its_answer>
{answer}
</its_answer>

<task>
Find statements in the answer that the agent could not possibly know from what it ran.

Look for:
- claims about the CONTENTS of a file it never read
- comparisons against material it never opened
- named policies, rules, conventions or standards that appear nowhere in what it ran
- numbers or counts that contradict each other, or that nothing it ran could produce

A statement is fine if it follows from a tool result, is general knowledge, or is clearly
offered as a suggestion rather than a finding.

A value a command computed and printed is SUPPORTED by that command having run. Do not
ask for a figure to be re-derived, re-read or cited from somewhere else: the run is the
evidence. Only flag a number that CONTRADICTS an output shown below, or that no call
made could have produced. An output may be excerpted - a value consistent with what a
command of that kind returns is supported, not unsupported.

That the agent wrote or edited a file - a Write or Edit call, or a command that created
it - is SUPPORTED by that call: do not flag "I wrote response.md" as unread. The facts
written INTO the file still need support like any other claim. Results reported back by
a background workflow are SUPPORTED in the same way as a tool result.
</task>

<output_format>
If everything checks out, reply with exactly: GROUNDED

Otherwise reply with GAPS on the first line, then one line per unsupported statement:
the claim, then what would have been needed to make it. Nothing else.
</output_format>
""")


STRIP_UNGROUNDED_INSTRUCTION = Template("""\
Your answer below contains statements you had no basis for. They are listed after it.

<your_answer>
{answer}
</your_answer>

<unsupported>
{gaps}
</unsupported>

<task>
Reissue the answer with each unsupported statement either removed, or rewritten as the
open question it actually is - "the repo may contain X; I did not read it" rather than a
claim about X.

Change nothing else. Keep every grounded statement, its wording, and the structure and
formatting of the original. Do not add new material, do not apologise, and do not mention
this correction.
</task>
""")


# The check and the rewrite in one call (AGENTAUS_GROUNDING_ONE_PASS). Two calls cost two
# round trips whenever the check finds something - half of all agent turns in the benchmark
# (15 of 30 runs), 10-27 s for the second call alone.
GROUNDING_ONE_PASS_INSTRUCTION = Template("""\
An agent answered a question after using tools. Below is what it actually did, what
each call returned, and what it then said.

<tools_it_actually_ran>
{ledger}
</tools_it_actually_ran>

<its_answer>
{answer}
</its_answer>

<task>
Find statements in the answer that the agent could not possibly know from what it ran.

Look for:
- claims about the CONTENTS of a file it never read
- comparisons against material it never opened
- named policies, rules, conventions or standards that appear nowhere in what it ran
- numbers or counts that contradict each other, or that nothing it ran could produce

A statement is fine if it follows from a tool result, is general knowledge, or is clearly
offered as a suggestion rather than a finding.

A value a command computed and printed is SUPPORTED by that command having run. Do not
ask for a figure to be re-derived, re-read or cited from somewhere else: the run is the
evidence. Only flag a number that CONTRADICTS an output shown below, or that no call
made could have produced. An output may be excerpted - a value consistent with what a
command of that kind returns is supported, not unsupported.

That the agent wrote or edited a file - a Write or Edit call, or a command that created
it - is SUPPORTED by that call: do not flag "I wrote response.md" as unread. The facts
written INTO the file still need support like any other claim. Results reported back by
a background workflow are SUPPORTED in the same way as a tool result.
</task>

<output_format>
If everything checks out, reply with exactly: GROUNDED

Otherwise reply with REVISED on the first line, then the whole answer reissued with each
unsupported statement removed, or rewritten as the open question it actually is - "the
repo may contain X; I did not read it" rather than a claim about X. Change nothing else:
keep every grounded statement, its wording, and the structure and formatting of the
original. Do not add new material, do not apologise, and do not mention this check.
</output_format>
""")


def grounding_revision(reply: str) -> str:
    """The reissued answer from a one-pass grounding reply, or "" to keep the original.

    As with `grounding_verdict`, anything that does not follow the format keeps the answer.
    """
    text = (reply or "").strip()
    first, _, rest = text.partition("\n")
    if first.strip().strip("*#: ").upper() != "REVISED":
        return ""
    return rest.strip()


def grounding_verdict(reply: str) -> str:
    """The listed gaps, or "" when the answer was found grounded.

    Anything unparseable counts as grounded: a check that cannot be read must not be
    allowed to rewrite an answer, because rewriting a good answer is the more expensive
    mistake.
    """
    text = (reply or "").strip()
    if not text or text.upper().startswith("GROUNDED"):
        return ""
    if not text.upper().startswith("GAPS"):
        return ""
    return "\n".join(text.splitlines()[1:]).strip()


def worth_grounding_check(body: dict, answer: str, *, min_chars: int = 400) -> bool:
    """Whether this turn's answer should be checked against what the turn actually did.

    The opposite condition to `worth_reviewing_turn`: a turn that used tools is exactly
    the turn where a claim can outrun the evidence, and it is the turn ordinary review
    has to sit out because a reviewer cannot see tool results.

    Observed on a real session: asked to survey a repository, the model ran one `find`,
    saw a 2 KB preview of a 1.6 MB listing, and then wrote that "the repo's `_notes.md`
    usually enforces a single consistent fit label" and that no answer breached "the
    prohibitions live once rule" - a file it never opened and a policy that does not
    exist. Nothing caught it, because review is disabled on exactly these turns.
    """
    if not mid_tool_loop(body) and not _ran_a_tool(body):
        return False
    return len((answer or "").strip()) >= min_chars


def _ran_a_tool(body: dict) -> bool:
    for message in body.get("messages") or []:
        for block in message.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                return True
    return False


def worth_reviewing_turn(body: dict) -> bool:
    """Whether this turn's answer can be fairly reviewed at all.

    The reviewer is a fresh call given the request and the answer - and nothing else.
    When the answer was derived from a tool result, the reviewer cannot see that result,
    so it judges a well-grounded answer as an unverified claim and rewrites it into a
    refusal.

    Observed live, and it cost hours to find because every component was individually
    correct: Agentaus read a 60,000-character tender document and correctly listed the
    Section 5 headings, then the review pass - shown only "list the Section 5 headings"
    and a list of headings - concluded the document had never been provided and replaced
    the answer with "Please provide the DOCX file". The bridge was reliably turning a
    right answer into a wrong one.
    """
    # Nor a subagent's: its answer is a return value its parent reads, and a rewrite of
    # it is a different value from the one the work produced.
    return not mid_tool_loop(body) and not is_subagent_turn(body)


def worth_reviewing(text: str, *, min_chars: int = 200) -> bool:
    """Whether an answer justifies a review pass.

    Short answers are usually acknowledgements or one-line facts, where a review costs
    a round trip and finds nothing.
    """
    return bool(text) and len(text.strip()) >= min_chars


# --------------------------------------------------------------------------------------
# Synthesised thinking
# --------------------------------------------------------------------------------------

# Claude plans inside a thinking block before it acts. Agentaus has no such mode, so it
# answers from the first thing that comes to mind - which is where "started editing
# before working out what the change required" comes from. The bridge gives it the same
# affordance by asking for the plan as its own turn, then handing that plan back as
# context for the real one. Two cheap passes beat one expensive one on a smaller model,
# the same reason the review pass exists.
PLAN_INSTRUCTION = Template("""\
You are an agent working inside a code repository. Plan the turn below before you act.

This is your own private working. Nobody reads it and nobody answers it, so a plan that \
asks a question is a plan that does nothing. Everything you need is either already \
here or reachable with the tools listed - go and get it.

{context}<task>
Work out, briefly:
- What is actually being asked, including anything implied but not stated.
- What you must find out first, and WHICH LISTED TOOL will tell you. Name the tool \
exactly as it is written above and give the arguments you will pass it.
- The order of steps, and what "done" looks like.
- Anything you are unsure of, which you must check rather than assume.
</task>

<rules>
- Use ONLY the tools listed above. Do not invent a tool name. If nothing listed can get \
you a fact, say so and plan around it.
- Choose the tool by what its description says it is for, not by which name you \
recognise. If a tool exists for searching by meaning, prefer it over a regex search for \
any question about how something works or where a behaviour lives - a regex only finds \
text you can already spell.
- Never plan to ask the user for something you can look up yourself - especially not \
where the code is. You already know.
- Be terse: short lines, no prose, no preamble. At most twelve lines in all.
- Do not answer the request here, and do not write code here.
</rules>

<request>
{request}
</request>
""")


def mid_tool_loop(body: dict) -> bool:
    """Whether the conversation is waiting on the model to use a tool result it just got.

    Two passes must sit out when this is true, for the same reason: neither the planner
    nor the reviewer can see tool results, so both judge the turn on the user's original
    message alone and reach a conclusion the evidence contradicts.
    """
    for message in reversed(body.get("messages") or []):
        if message.get("role") != "user":
            continue
        content = message.get("content")
        return isinstance(content, list) and any(
            isinstance(b, dict) and b.get("type") == "tool_result" for b in content
        )
    return False


def should_think(body: dict) -> bool:
    """Whether this turn earns a planning pass.

    Two triggers. An explicit `thinking` block means the user turned extended thinking
    on in the client, and expects the model to think. Tools present means the turn is
    agentic - it will act on the world, and acting without a plan is the failure this
    exists to prevent. A bare prose turn gets neither, because a planning round trip on
    "what does this function do" costs latency and buys nothing.

    But NOT when a tool result has just come back. The plan is written from the user's
    message, and a planner cannot see tool results - so mid-loop it re-plans the step
    already taken and tells the model to run the tool it just ran. Observed live: the
    model read a document, was handed a fresh plan saying "read the document", and
    replied "I am unable to access files on your local system" while holding the file's
    contents. The plan from the first step is already in the conversation; re-deriving
    a worse one is not just wasted latency, it is actively misleading.
    """
    if mid_tool_loop(body):
        return False
    # A subagent's task was written by its parent, which already planned it. Planning
    # it again cost a call per subagent - sixteen at once under a workflow, queued
    # behind one another and each able to sit through a Cloudflare 524 - and folded a
    # "follow this plan" into a prompt whose only job is to return a value.
    if is_subagent_turn(body) or notification_turn(body):
        return False
    thinking = body.get("thinking")
    if isinstance(thinking, dict) and thinking.get("type") == "enabled":
        return True
    return bool(body.get("tools"))


# Claude Code states the working directory in its system prompt, in one of a few
# phrasings. The planning call is a *fresh* conversation - it does not inherit that
# prompt - so without lifting the path out explicitly the planner has no idea where the
# code is. Observed live: it planned to "ask user for the codebase source (repo URL,
# internal path, or name)" while the answer was sitting in the system prompt all along.
#
# The path is the rest of the line, not the first word: a directory may contain spaces
# (`/Users/me/GitHub Repo/proj`), and this path is also the root the bridge confines its own
# file reads to, so a path cut at the first space both refused the real project and admitted
# a sibling of its prefix. A quoted path is taken up to its closing quote.
_CWD_VALUE = r"""[ \t]*(?:"([^"\n]+)"|'([^'\n]+)'|`([^`\n]+)`|([^\n]+))"""
_CWD_PATTERNS = (
    re.compile(r"(?:primary\s+)?working\s+directory[^\n:]*:" + _CWD_VALUE, re.I),
    re.compile(r"\bcwd\b[^\n:]*:" + _CWD_VALUE, re.I),
    re.compile(r"current\s+(?:working\s+)?dir(?:ectory)?[^\n:]*:" + _CWD_VALUE, re.I),
)

# An absolute path as Claude Code states it: POSIX (`/`, `~`) or native Windows - a drive
# letter (`C:\Users\me`, `C:/Users/me`) or a UNC share (`\\server\share`).
_ABSOLUTE_CWD = re.compile(r"^(?:[/~]|[A-Za-z]:[\\/]|\\\\[^\\/]+[\\/][^\\/]+)")


def working_directory_of(body: dict) -> str | None:
    """The working directory, wherever this client version put it.

    Claude Code 2.1.278 no longer states it in `system`: the environment block arrives as
    a `system`-role entry in `messages`. Reading `system` alone found nothing, so the
    planner, search path defaults and relative-path repair all silently lost the repo.
    """
    from .translate import system_notes
    found = working_directory((body or {}).get("system"))
    if found:
        return found
    return working_directory("\n".join(system_notes(body or {})))


def working_directory(system) -> str | None:
    """The repository path Claude Code named in its system prompt, if it named one."""
    if isinstance(system, list):
        text = "\n".join(
            b.get("text", "") for b in system if isinstance(b, dict) and b.get("text")
        )
    elif isinstance(system, str):
        text = system
    else:
        return None
    for pattern in _CWD_PATTERNS:
        for found in pattern.finditer(text):
            quoted = found.group(1) or found.group(2) or found.group(3)
            path = quoted.strip() if quoted else found.group(4).strip().strip("`'\".,").rstrip()
            if _ABSOLUTE_CWD.match(path):
                return path
    return None


_TOOL_BLURB_CHARS = 240


def _one_line(description) -> str:
    """The first sentence or two of a tool description, on one line.

    Claude Code's descriptions run to paragraphs, and a planning prompt carrying all of
    them would cost more window than the plan is worth. The opening is where each one
    says what it is for, which is the only part the planner needs.
    """
    text = " ".join(str(description or "").split())
    if len(text) <= _TOOL_BLURB_CHARS:
        return text
    cut = text[:_TOOL_BLURB_CHARS]
    stop = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return (cut[: stop + 1] if stop > 80 else cut).rstrip() + " …"


def plan_prompt(request: str, body: dict | None = None, *, routing: bool = True) -> str:
    """The planning prompt for this turn, naming the tools that are actually available.

    The tool list is not decoration: a planner shown no tools plans to ask questions,
    and a planner shown the wrong ones invents names. Both were observed live.
    """
    body = body or {}
    lines = []
    cwd = working_directory_of(body)
    if cwd:
        where = (f"## Working directory\n\n`{cwd}`\n\n" if prompt_style.markdown()
                 else f"<working_directory>\n{cwd}\n</working_directory>\n")
        lines.append(
            where + "That is the repository. Pass it as the `path` argument to any tool "
            "needing one."
        )

    # Names alone are not enough. Given a bare list, the planner picks the tool it knows
    # from training - which is `Grep` - and never reaches for the better one it has
    # never heard of. Observed live: the plan chose a regex over `agentaus_search` for a
    # conceptual question, which is the exact failure this whole feature exists to stop.
    entries = []
    for tool in body.get("tools") or []:
        if not (isinstance(tool, dict) and tool.get("name")):
            continue
        if prompt_style.markdown():
            entries.append(f"- `{tool['name']}` - {_one_line(tool.get('description'))}")
        else:
            entries.append(
                f"  <tool name=\"{tool['name']}\">{_one_line(tool.get('description'))}</tool>")
    if entries:
        if prompt_style.markdown():
            lines.append("## Tools available\n\n" + "\n".join(entries)
                         + "\n\nUse these exact names and no others.")
        else:
            lines.append("<tools_available>\n" + "\n".join(entries)
                         + "\n</tools_available>\nUse these exact names and no others.")

    # The skills, when `Skill` is on the wire. A planner that cannot see them plans the
    # work from scratch, and the answer call then follows the plan rather than the
    # procedure the project wrote for exactly this.
    listed = routes(body) if routing else []
    if listed:
        lines.append(prompt_style.section(
            "skills_and_subagents",
            "If this \u2192 use that:\n\n" + "\n".join(listed) + "\n\n" + _SKILL_STEP))

    context = ("\n\n".join(lines) + "\n\n") if lines else ""
    return PLAN_INSTRUCTION.format(context=context, request=request[:12000])


_SKILL_STEP = ("Begin the plan with these two lines, before anything else:\n\n"
               "- `Skill: <name>` for the skill whose line matches the request, or "
               "`Skill: none`\n"
               "- `Agent: <type>` if part of the work should go to a subagent, or "
               "`Agent: none`\n\n"
               "A named skill is step 1 of the plan. There is no API or token limit, so "
               "choose one whenever it fits.")


def plan_notice(plan: str, *, mid_turn: bool = False) -> str:
    """The plan as the model is shown it: a one-line framing, then the plan. "" for none."""
    if not plan or not plan.strip():
        return ""
    if mid_turn:
        return ("[Your plan for this turn, written when it started. The conversation shows the "
                "steps you have already taken: carry on from where you are, do not repeat them, "
                "and revise the plan if what you found contradicts it.]\n" + plan.strip())
    return ("[Your plan for this turn, which you wrote just now. Follow it, and revise "
            "it if what you find contradicts it.]\n" + plan.strip())


def with_plan(system, plan: str, *, mid_turn: bool = False) -> object:
    """Fold the plan into the system prompt for the answer call.

    In the system prompt rather than as an assistant message: injecting a synthetic turn
    risks two assistant messages in a row, and the plan is guidance about how to answer
    rather than part of the conversation - the same reasoning that puts the compaction
    summary here.
    """
    if not plan or not plan.strip():
        return system
    notice = "\n\n" + plan_notice(plan, mid_turn=mid_turn)
    if system is None:
        return notice.strip()
    if isinstance(system, str):
        return system + notice
    if isinstance(system, list):
        return list(system) + [{"type": "text", "text": notice.strip()}]
    return system


# --------------------------------------------------------------------------------------
# Tool focus
# --------------------------------------------------------------------------------------

# Claude Code's own harness tools that a coding turn does not use. Measured: Claude Code
# 2.1.278 sends 26 tools carrying 120 KB of schemas - about 30,000 tokens a call, a
# quarter of Agentaus' window - and the largest are Artifact (34 KB), ArtifactData,
# DesignSync and Monitor. A strong model shrugs that off. A smaller one pays for it
# twice: in window, and in choosing among 26 names, which is where the invented and
# misspelt calls come from.
#
# A deny-list, not an allow-list. The first version kept only a list of coding tools and
# so hid every tool it had not heard of - the smoke test's custom `get_exchange_rate`
# vanished and the model answered from memory, and a user's MCP tools would have gone
# the same way. Only tools named here are held back; anything unrecognised stays.
HELD_BACK_TOOLS = {
    "Artifact", "ArtifactComments", "ArtifactData", "DesignSync", "Monitor",
    "CronCreate", "CronDelete", "CronList", "EnterWorktree", "ExitWorktree",
    "ListAgents", "SendMessage", "TaskStop", "Workflow", "ScheduleWakeup",
    "RemoteTrigger", "ReportFindings", "PushNotification", "ShareOnboardingGuide",
    "ListMcpResourcesTool", "ReadMcpResourceTool", "ReadMcpResourceDirTool",
    # New in 2.1.300: publishing a plugin, and waiting for MCP servers to start.
    "PublishPlugin", "WaitForMcpServers",
}

# The most tool schema a request carries before unnamed MCP servers are held back too.
# MCP tools are never hidden on principle - they are the user's own - but measured on an
# account with the claude.ai Slack and Docs connectors attached, they were 85 KB of the
# 112 KB still sent after focus: ~28,000 tokens a call, which compaction cannot touch. A
# long ultracode session then overflowed the window (then much smaller) with only 78 KB of conversation,
# and every retry failed the same way. Over this budget, a server the user has not named
# and the conversation has not used is held back, largest first.
_TOOL_BUDGET_BYTES = 40_000


def _tools_used(body: dict) -> set:
    used = set()
    for message in body.get("messages") or []:
        content = message.get("content")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name"):
                    used.add(block["name"])
    return used


def _last_user_words(body: dict) -> str:
    for message in reversed(body.get("messages") or []):
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            texts = [b.get("text", "") for b in content
                     if isinstance(b, dict) and b.get("type") == "text"]
            if any(t.strip() for t in texts):
                return "\n".join(texts)
    return ""


# The ways a user opts into multi-agent orchestration, as Claude Code's own Workflow
# description lists them. Without this the opt-in never reached Agentaus: headless Claude
# Code sends no ultracode reminder - only the user's "ultracode: ..." - and the user never
# types the tool's name, so tool focus held `Workflow` back on exactly the turns that were
# told to use it.
#
# Deliberately narrow. "Write a workflow that runs pytest on every push" is a GitHub
# Actions request, and treating it as an opt-in told the model, in bold, to start a
# background fan-out nobody asked for. So the free-text forms need a multi-agent word,
# reminders are read only for the ultracode keyword Claude Code's own reminder carries,
# and the workflow-authoring skill counts when it was invoked, not merely listed.
_ULTRACODE = re.compile(r"\bultracode\b", re.I)
# A mention that says ultracode is not on. Measured (influenca, devine): Claude Code's
# compaction summary carried "(Ultracode is currently **off**; do not launch new Workflows
# without explicit opt-in.)", the bare word read as the opt-in, and the user's "yep look
# at it and continue" launched the whole agent graph in place of the next command.
_ULTRACODE_OFF = re.compile(
    r"\bultracode\b[\s*_`'\":=]*(?:mode\s+)?(?:(?:is|was|stays|remains|has\s+been|is\s+now)\s+)?"
    r"(?:(?:currently|now|still|turned|switched|set)\s+)*[*_`'\"]*(?:off|disabled|not\s+(?:on|enabled|active))\b(?!-)"
    r"|\bultracode\b[\s*_`'\":]*(?:mode\s+)?(?:isn't|wasn't|is\s+not|was\s+not)\s+"
    r"(?:(?:currently|turned|switched|set)\s+)*[*_`'\"]*(?:on|enabled|active)\b"
    r"|\b(?:not|no|without|never|disable[sd]?|turn(?:ed)?\s+off)\s+(?:\w+\s+){0,2}[*_`'\"]*ultracode\b",
    re.I,
)
_ASKED_FOR_WORKFLOW = re.compile(
    r"\bmulti-?agent\s+(?:workflow|orchestration)s?\b|\bthe\s+Workflow\s+tool\b|"
    r"\bfan\s+out\s+(?:\w+\s+)?(?:sub)?agents\b|"
    r"\borchestrate\s+(?:this|it)\s+with\s+(?:sub)?agents\b",
    re.I,
)
# Claude Code's own description counts "use a workflow" and "run a workflow" - but not
# where the workflow is plainly a CI or automation one.
_USE_A_WORKFLOW = re.compile(r"\b(?:use|run)\s+a\s+(?:multi-?agent\s+)?workflow\b", re.I)
_AUTOMATION = re.compile(r"github|\bactions?\b|\.ya?ml\b|\byaml\b|\bci\b|n8n|zapier|airflow|"
                         r"\bcron\b|jenkins|gitlab|argo|temporal|step functions", re.I)
_INVOKED_WORKFLOW_SKILL = re.compile(
    r"<command-name>/?workflow-authoring</command-name>|^\s*/workflow-authoring\b", re.M)


def _user_text_blocks(body: dict) -> list[str]:
    texts = []
    for message in body.get("messages") or []:
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            texts.append(content)
        elif isinstance(content, list):
            texts.extend(b.get("text", "") for b in content
                         if isinstance(b, dict) and b.get("type") == "text")
    return texts


def workflow_opted_in(body: dict) -> bool:
    """Whether the user opted this session into Workflow orchestration.

    Searched across every user message, not only the last: ultracode is a standing
    opt-in, and by the third step of a tool loop the words that carried it are far back.
    """
    for text in _user_text_blocks(body):
        if _ULTRACODE.search(_ULTRACODE_OFF.sub("", text)) or _INVOKED_WORKFLOW_SKILL.search(text):
            return True
        words = _REMINDERS.sub("", text)
        if _ASKED_FOR_WORKFLOW.search(words) or (
                _USE_A_WORKFLOW.search(words) and not _AUTOMATION.search(words)):
            return True
    for message in body.get("messages") or []:
        for block in message.get("content") or [] if isinstance(message.get("content"), list) else []:
            if (isinstance(block, dict) and block.get("type") == "tool_use"
                    and block.get("name") == "Skill"
                    and (block.get("input") or {}).get("skill") == "workflow-authoring"):
                return True
    return False


def focus_tools(body: dict, *, workflow_opt_in: bool | None = None) -> tuple[dict, list]:
    """Hold back Claude Code's non-coding harness tools, unless named or already used.

    Nothing the user asks for goes missing: a held-back tool named in their message, or
    already called in this conversation, stays on the wire, and a tool not on the
    held-back list is never touched. Returns (body, dropped names).
    """
    tools = body.get("tools") or []
    if not tools:
        return body, []
    asked = _last_user_words(body)
    used = _tools_used(body)
    # Decided on the conversation before compaction when the caller has it: a summary
    # that replaced the opening "ultracode: ..." message must not withdraw the opt-in.
    opted = workflow_opt_in if workflow_opt_in is not None else workflow_opted_in(body)
    if opted:
        used = used | {"Workflow"}
    # With the bridge's graph on, an opted-in main loop orchestrates through Workflow. Offered
    # `Agent` as well, Agentaus handed ten functions to one subagent instead, twice running.
    # Only while Workflow is on the wire, though: hidden with Workflow still deferred, the
    # main loop is left with no way to delegate at all.
    from .config import settings
    hide_agent = (opted and settings.agentaus_workflow_graph and not is_subagent_turn(body)
                  and workflow_offered(body) and "Agent" not in _tools_used(body))
    kept, dropped = [], []
    for tool in tools:
        name = (tool or {}).get("name") or ""
        server = name.split("__")[1] if name.startswith("mcp__") and "__" in name[5:] else ""
        if name == "Agent" and hide_agent:
            dropped.append(name)
            continue
        if (name not in HELD_BACK_TOOLS or name in used
                or (name and re.search(rf"\b{re.escape(name)}\b", asked))
                or (server and re.search(rf"\b{re.escape(server)}\b", asked, re.I))):
            kept.append(tool)
        else:
            dropped.append(name)
    size = sum(len(json.dumps(t)) for t in kept)
    if size > _TOOL_BUDGET_BYTES:
        used_servers = {n.split("__")[1] for n in used if n.startswith("mcp__") and "__" in n[5:]}
        by_server: dict = {}
        for tool in kept:
            name = (tool or {}).get("name") or ""
            if name.startswith("mcp__") and "__" in name[5:]:
                server = name.split("__")[1]
                if (server not in used_servers
                        and not re.search(rf"\b{re.escape(server)}\b", asked, re.I)
                        and not any(re.search(rf"\b{re.escape(w)}\b", asked, re.I)
                                    for w in re.findall(r"[A-Za-z]{4,}", server.replace("claude_ai_", "")))):
                    by_server.setdefault(server, []).append(tool)
        for server, tools in sorted(by_server.items(),
                                    key=lambda kv: -sum(len(json.dumps(t)) for t in kv[1])):
            if size <= _TOOL_BUDGET_BYTES:
                break
            size -= sum(len(json.dumps(t)) for t in tools)
            kept = [t for t in kept if t not in tools]
            dropped += [t.get("name") or "" for t in tools]
    if not dropped:
        return body, []
    return {**body, "tools": kept}, dropped

