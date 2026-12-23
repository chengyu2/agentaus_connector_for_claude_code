"""Localisation precision: does the model find the right file, and what did it cost?

A resolve rate says whether an answer was right. It says nothing about whether the model
looked in the right place, and the literature is consistent that models favour recall over
precision - retrieving a great deal of code and using little of it. For a bridge whose
whole search design is "aim before you read", that is the number that matters.

Ground truth is this repository, because it is the one codebase whose contents can be
asserted without guessing. Each question has a known answer file and a known symbol, and
the questions are deliberately worded so that the answer shares no vocabulary with them -
which is exactly the case a grep cannot serve and a semantic search must.

FROZEN. This list must not be edited in response to a result. One question was widened
early, correctly - "how does the code find out the real size limit" genuinely has two
answers, and expecting one of them scored a right answer wrong. But that is a door that
only opens one way: every subsequent widening raises the score, and a ground truth tuned
against the answers it receives is not a measurement of anything.

Two questions currently score zero and at least one of them is arguably defensible - "what
happens when one piece of a lookup takes too long" is handled in `tools.py` by splitting
the chunk AND in `upstream_http.py` by refusing to replay a gateway timeout. It stays as it is.
Read the reported F1 as a floor, and read that limitation as inherent to ground truth
written by whoever wrote the code.

The search runs over a copy of the repository without this file, the other suites, the
tests, the docs or the README. They hold the answers - the README quotes the first one -
and a search that finds the key scores on the key.
"""
from __future__ import annotations

import fnmatch
import os
import re
import shutil
import tempfile

QUESTIONS = [
    {
        "q": "Where does this project stop too many background requests running at once?",
        "files": {"agentaus_bridge/gate.py"},
        "symbols": {"_PriorityGate", "max_concurrency", "hold"},
    },
    {
        # Two places genuinely learn a limit from the upstream: upstream_http.py learns the
        # context window from the error that announces it, and tools.py learns the
        # largest prompt the upstream will answer under load. The first version of this
        # question expected only server.py and scored a correct answer as wrong - a flaw
        # in the ground truth, not in the model, and worth recording as one.
        "q": "How does the code find out the real size limit the upstream service will accept?",
        "files": {"agentaus_bridge/upstream_http.py", "agentaus_bridge/tools.py"},
        "symbols": {"_learn_limit_from", "_MAX_MODEL_LEN", "_context_limit",
                    "note_capacity_failure", "effective_chunk_tokens"},
    },
    {
        "q": "What decides whether a turn gets to work out a plan before it answers?",
        "files": {"agentaus_bridge/augment.py"},
        "symbols": {"should_think", "mid_tool_loop"},
    },
    {
        "q": "Where does a Word file get turned into something readable?",
        "files": {"agentaus_bridge/documents.py"},
        "symbols": {"extract", "html_to_text", "soffice"},
    },
    {
        "q": "What happens when one piece of a lookup takes too long to come back?",
        "files": {"agentaus_bridge/tools.py"},
        "symbols": {"note_capacity_failure", "is_capacity_failure", "effective_chunk_tokens"},
    },
    {
        "q": "Where is the older part of a long exchange condensed so it still fits?",
        "files": {"agentaus_bridge/compact.py"},
        "symbols": {"summarise_head", "split_head_tail", "ConversationCompactor"},
    },
    {
        "q": "How does the project avoid asking the same expensive question twice?",
        "files": {"agentaus_bridge/compact.py", "agentaus_bridge/tool_handling.py",
                  "agentaus_bridge/documents.py"},
        "symbols": {"_find_prefix", "_call_signature", "_cache"},
    },
    {
        "q": "What stops a reply that claims something it has no basis for?",
        "files": {"agentaus_bridge/augment.py", "agentaus_bridge/helper_calls.py"},
        "symbols": {"GROUNDING_ONE_PASS_INSTRUCTION", "_check_grounding", "grounding_revision"},
    },
]

SYSTEM = ("You are a code navigator. You answer with locations, not explanations. Use the "
          "tools you are given to find out; never guess a path. Read each file once; never "
          "re-read a file you have already read in this turn.")

PROMPT = """<question>
{question}
</question>

<repository>
{root}
</repository>

<task>
Find where this is handled. Use the tools you are given on the repository path - do not
guess.
</task>

<output_format>
One line per location, exactly: <relative/path.py>:<symbol name>
At most 4 lines. Nothing else.
</output_format>"""


# A location as a model writes it: a .py path, optionally followed by :symbol or :line.
_LOCATION = re.compile(r"([\w./\\-]+\.py)(?::(\w[\w.]*))?")


def _relative(path: str, root: str) -> str:
    """A named path as ground truth spells it, relative to the repository.

    The prompt shows the repository's absolute path, so an answer that repeats it is
    right, not wrong. `lstrip("./")` used to do this and also ate the leading dot of any
    hidden directory.
    """
    path = path.replace("\\", "/")
    if root:
        # Both spellings of the root: Glob and Grep print resolved paths, and on macOS a
        # temporary folder resolves from /var/folders to /private/var/folders.
        for base in {root.rstrip("/") + "/", os.path.realpath(root).rstrip("/") + "/"}:
            if path.startswith(base):
                path = path[len(base):]
                break
    while path.startswith("./"):
        path = path[2:]
    return path.lstrip("/")


def score(reply: str, expected_files: set, expected_symbols: set, root: str = "") -> dict:
    """Precision and recall over the files named, plus whether a right symbol was named.

    A symbol counts only where the answer gives it as a location (`path.py:symbol`).
    Matching it anywhere in the reply credited generic words - "hold", "extract",
    "_cache" - that turn up in any explanation.
    """
    named, symbols = set(), set()
    for path, symbol in _LOCATION.findall(reply or ""):
        named.add(_relative(path, root))
        if symbol:
            symbols.update(part.lower() for part in symbol.split("."))
    hit = named & expected_files
    precision = len(hit) / len(named) if named else 0.0
    recall = len(hit) / len(expected_files) if expected_files else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    symbol_hit = any(s.lower() in symbols for s in expected_symbols)
    return {"named": sorted(named), "precision": precision, "recall": recall,
            "f1": f1, "symbol": symbol_hit}


# Left out of the searched copy: everything that states an answer, what no question is
# about, and anything holding a secret. Top-level Markdown goes too - the README quotes
# answers, and the API document holds a key. So does .env, which a model could otherwise
# Read and quote into a reply that is saved to the run file.
_HELD_BACK = {"benchmarks", "tests", "abbench", "docs", ".git", ".venv", "venv",
              "node_modules", "__pycache__", ".pytest_cache", ".env", ".env.*"}


def searchable_copy(root: str) -> str:
    """A temporary copy of `root` without the answer key. The caller removes it."""
    target = tempfile.mkdtemp(prefix="bench-retrieval-")
    for name in os.listdir(root):
        source = os.path.join(root, name)
        if (any(fnmatch.fnmatch(name, held) for held in _HELD_BACK)
                or (os.path.isfile(source) and name.endswith(".md"))):
            continue
        if os.path.isdir(source):
            shutil.copytree(source, os.path.join(target, name), symlinks=True,
                            ignore=shutil.ignore_patterns(*_HELD_BACK))
        else:
            shutil.copy2(source, target)
    return target


def run(model: str, limit: int | None, ask, totals, log=print, root: str | None = None) -> dict:
    import harness

    repo = os.path.abspath(root or os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    # Resolved, so the root in the prompt matches the paths Glob and Grep print.
    copy = os.path.realpath(searchable_copy(repo))
    rows = QUESTIONS[:limit] if limit else QUESTIONS
    cases = []
    try:
        for index, case in enumerate(rows, 1):
            reply = ask(model, PROMPT.format(question=case["q"], root=copy),
                        system=SYSTEM, tools=harness.FILE_TOOLS, max_tokens=512, root=copy)
            totals.add(reply)
            if not reply.ok:
                cases.append(harness.record(reply, q=case["q"]))
                log(f"  [{index}/{len(rows)}] CALL FAILED  {reply.error[:70]}")
                continue
            result = score(reply.text, case["files"], case["symbols"], copy)
            cases.append(harness.record(reply, q=case["q"], **result))
            log(f"  [{index}/{len(rows)}] P={result['precision']:.2f} "
                f"R={result['recall']:.2f} F1={result['f1']:.2f} "
                f"sym={'y' if result['symbol'] else 'n'} {reply.seconds:5.1f}s  "
                f"{','.join(result['named'])[:52]}")
    finally:
        shutil.rmtree(copy, ignore_errors=True)

    scored = harness.answered(cases)

    def mean(key):
        return sum(c[key] for c in scored) / max(1, len(scored))

    return {"suite": "retrieval", "n": len(rows), "answered": len(scored),
            "precision": mean("precision"), "recall": mean("recall"), "f1": mean("f1"),
            "symbol_rate": mean("symbol"), "cases": cases}
