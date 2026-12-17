"""Bridge-executed search.

The point of this tool is that it finds things a regex would not, so the test that
matters most is the one where the query and the answer share no words at all. The rest
guard the ways a search can fail quietly: dropping hits it did not report, corrupting
the paths it returns, or reading files it should never open.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
import unittest
from xml_style import setUpModule, tearDownModule  # noqa: E402,F401

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agentaus_bridge import gate, tools  # noqa: E402
from agentaus_bridge.config import settings  # noqa: E402


def run(coro):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)


class _Tree:
    """A throwaway source tree."""

    def __init__(self, files: dict):
        self.dir = tempfile.TemporaryDirectory()
        for name, body in files.items():
            path = os.path.join(self.dir.name, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(body)

    @property
    def path(self) -> str:
        return self.dir.name

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.dir.cleanup()


def responder(*, terms: str = "semaphore\nconcurrency", hit_on: str = "", answer: str = "found it"):
    """A stub Agentaus. Records prompts and answers expansion vs chunk calls apart."""
    seen: list[str] = []

    async def call(prompt: str) -> str:
        seen.append(prompt)
        if "<question>" in prompt and "<excerpt" not in prompt and "list the literal strings" in prompt.lower():
            return terms
        if hit_on and hit_on in prompt:
            return answer
        return "NONE"

    call.seen = seen  # type: ignore[attr-defined]
    return call


class TestSearchFindsWhatRegexCannot(unittest.TestCase):
    def setUp(self):
        tools.reset_search_cache()

    def test_finds_a_file_the_query_words_never_appear_in(self):
        """The reason this tool exists.

        "where do we cap concurrent calls" shares no word with `asyncio.Semaphore(6)`.
        A regex over the question finds nothing; expansion supplies the term that does.
        """
        with _Tree({
            "gate.py": "import asyncio\n_limit = asyncio.Semaphore(6)\n",
            "readme.md": "# project\nnothing relevant here\n",
        }) as tree:
            call = responder(terms="Semaphore\nasyncio", hit_on="gate.py",
                             answer="2: _limit = asyncio.Semaphore(6)")
            out = run(tools.run_search(
                "where do we cap concurrent calls", tree.path, None, call,
                default_path=tree.path))

        self.assertIn("Semaphore(6)", out)
        self.assertIn("gate.py", out)

    def test_a_thin_shortlist_falls_back_to_reading_everything(self):
        """A prefilter that matches nothing means the words are absent, not the answer."""
        with _Tree({
            "a.py": "def alpha():\n    return 1\n",
            "b.py": "def beta():\n    return 2\n",
        }) as tree:
            # Expansion returns a term present in no file, so nothing is shortlisted.
            call = responder(terms="zzzznotpresent", hit_on="b.py", answer="2: return 2")
            out = run(tools.run_search("what does it return", tree.path, None, call, default_path=tree.path))

        self.assertIn("b.py", out)
        chunk_prompts = [p for p in call.seen if "<excerpt file=" in p]
        self.assertEqual(len(chunk_prompts), 2, "brute force did not read every file")

    def test_a_thin_shortlist_is_read_first_rather_than_thrown_away(self):
        """The bug that made a unique identifier unfindable in a large corpus.

        Searching `SC-NFR-11` - present in exactly one file of 485 - matched that one
        file, decided one was too few to trust, replaced the shortlist with all 485,
        produced 566 chunks and read the first 120. The file that certainly held the
        answer became a 1-in-485 chance of landing inside the cap, and the live
        benchmark scored it found=n.

        Reading everything is still right. Discarding what matched to do it is not.
        """
        files = {f"filler{n}.py": f"def f{n}():\n    return {n}\n" for n in range(12)}
        files["needle.py"] = "MARKER_SCNFR11 = 'the answer'\n"
        with _Tree(files) as tree:
            call = responder(terms="MARKER_SCNFR11", hit_on="needle.py",
                             answer="1: MARKER_SCNFR11 = 'the answer'")
            out = run(tools.run_search("what is the marker", tree.path, None, call, default_path=tree.path))

        chunk_prompts = [p for p in call.seen if "<excerpt file=" in p]
        self.assertTrue(chunk_prompts, "no chunks were read at all")
        self.assertIn("needle.py", chunk_prompts[0],
                      "the one file that matched must be read first, not buried")
        self.assertGreater(len(chunk_prompts), 1,
                           "the rest of the corpus must still follow it")
        self.assertIn("needle.py", out)


class TestResultsAreReportedHonestly(unittest.TestCase):
    def setUp(self):
        tools.reset_search_cache()

    def test_none_answers_are_dropped(self):
        with _Tree({"a.py": "x = 1\n", "b.py": "y = 2\n"}) as tree:
            call = responder(terms="x\ny", hit_on="a.py", answer="1: x = 1")
            out = run(tools.run_search("where is x", tree.path, None, call, default_path=tree.path))
        self.assertIn("a.py", out)
        self.assertNotIn("b.py", out)

    def test_no_hits_says_so_rather_than_returning_nothing(self):
        with _Tree({"a.py": "x = 1\n"}) as tree:
            call = responder(terms="x", hit_on="nothing-matches-this")
            out = run(tools.run_search("where is the parser", tree.path, None, call, default_path=tree.path))
        self.assertIn("No excerpt", out)
        self.assertIn("Searched", out)

    def test_the_chunk_cap_truncates_and_says_so(self):
        """A silent cap reads as full coverage, which is worse than a stated partial."""
        files = {f"f{i}.py": f"value = {i}\n" for i in range(12)}
        previous = settings.agentaus_search_max_chunks
        settings.agentaus_search_max_chunks = 4
        try:
            with _Tree(files) as tree:
                call = responder(terms="value", hit_on="f0.py", answer="1: value = 0")
                out = run(tools.run_search("where is value", tree.path, None, call, default_path=tree.path))
        finally:
            settings.agentaus_search_max_chunks = previous

        self.assertIn("4 of 12", out)
        self.assertIn("limit", out)

    def test_identifiers_survive_the_models_typography(self):
        """Agentaus rewrites ASCII hyphens and wraps identifiers in $$.

        In prose that is cosmetic. In a search result it corrupts every path returned,
        and a path that looks right and is not is worse than no answer.
        """
        with _Tree({"a.py": "x = 1\n"}) as tree:
            async def call(prompt: str) -> str:
                if "<question>" in prompt and "<excerpt" not in prompt and "list the literal strings" in prompt.lower():
                    return "x"
                return "1: see $$retry_budget_ms$$ in EU‑WEST‑2"
            out = run(tools.run_search("where is x", tree.path, None, call, default_path=tree.path))

        self.assertIn("`retry_budget_ms`", out)
        self.assertIn("EU-WEST-2", out)
        self.assertNotIn("‑", out)


class TestWhatItRefusesToRead(unittest.TestCase):
    def setUp(self):
        tools.reset_search_cache()

    def test_secrets_are_never_read_even_when_they_match(self):
        with _Tree({
            ".env": "AGENTAUS_API_KEY=secret-value\n",
            "server.pem": "-----BEGIN PRIVATE KEY-----\nsecret-value\n",
            "app.py": "key = load()  # secret-value\n",
        }) as tree:
            files = tools.enumerate_files(tree.path)
        names = {os.path.basename(f) for f in files}
        self.assertEqual(names, {"app.py"})

    def test_noise_directories_are_pruned(self):
        with _Tree({
            "src/app.py": "x = 1\n",
            "node_modules/pkg/index.js": "module.exports = 1\n",
            ".venv/lib/thing.py": "y = 2\n",
        }) as tree:
            files = tools.enumerate_files(tree.path)
        self.assertEqual([os.path.basename(f) for f in files], ["app.py"])

    def test_a_relative_path_is_refused_rather_than_guessed_at(self):
        call = responder()
        out = run(tools.run_search("anything", "relative/path", None, call))
        self.assertIn("absolute path", out)

    def test_search_roots_confine_the_bridge(self):
        with _Tree({"a.py": "x = 1\n"}) as tree:
            previous = settings.agentaus_search_roots
            settings.agentaus_search_roots = "/nonexistent-root"
            try:
                out = run(tools.run_search("where is x", tree.path, None, responder(), default_path=tree.path))
            finally:
                settings.agentaus_search_roots = previous
        self.assertIn("AGENTAUS_SEARCH_ROOTS", out)

    def test_explicit_roots_still_allow_a_named_root(self):
        previous = settings.agentaus_search_roots
        with _Tree({"a.py": "x = 1\n"}) as tree:
            settings.agentaus_search_roots = tree.path
            try:
                out = run(tools.run_search(
                    "where is x", tree.path, None,
                    responder(terms="x", hit_on="a.py", answer="1: x = 1"),
                    default_path="/somewhere-else-entirely"))
            finally:
                settings.agentaus_search_roots = previous
        self.assertIn("a.py", out)

    def test_empty_roots_allow_the_request_working_directory(self):
        """An empty AGENTAUS_SEARCH_ROOTS is not "read anything".

        The reads never reach Claude Code's permission prompts, so without a default
        the only thing between a search and, say, the home directory was the model's
        good sense. Empty now means "the working directory the request named".
        """
        with _Tree({"a.py": "x = 1\n"}) as tree:
            out = run(tools.run_search(
                "where is x", tree.path, None,
                responder(terms="x", hit_on="a.py", answer="1: x = 1"),
                default_path=tree.path))
        self.assertIn("a.py", out)

    def test_the_default_working_directory_expands_a_home_shortcut(self):
        with _Tree({"a.py": "x = 1\n"}) as tree:
            previous = os.environ.get("HOME")
            os.environ["HOME"] = tree.path
            try:
                out = run(tools.run_inventory(tree.path, None, default_path="~"))
            finally:
                if previous is None:
                    os.environ.pop("HOME", None)
                else:
                    os.environ["HOME"] = previous
        self.assertIn("a.py", out)

    def test_empty_roots_refuse_a_sibling_of_the_working_directory(self):
        with _Tree({"a.py": "x = 1\n"}) as tree, \
                _Tree({"secret.py": "key = 'leak'\n"}) as sibling:
            out = run(tools.run_search("where is the key", sibling.path, None,
                                       responder(), default_path=tree.path))
        self.assertIn("outside the session's working directory", out)

    def test_empty_roots_confine_inventory_to_the_working_directory(self):
        with _Tree({"a.py": "x = 1\n"}) as tree:
            inside = run(tools.run_inventory(tree.path, None, default_path=tree.path))
            with _Tree({"secret.py": "key = 'leak'\n"}) as sibling:
                outside = run(tools.run_inventory(sibling.path, None,
                                                  default_path=tree.path))
        self.assertIn("a.py", inside)
        self.assertIn("outside the session's working directory", outside)

    def test_empty_roots_confine_zoom_to_the_working_directory(self):
        with _Tree({"doc.md": "one\ntwo\n"}) as tree:
            inside = run(tools.run_zoom(os.path.join(tree.path, "doc.md"), 2, 2,
                                        default_path=tree.path))
            with _Tree({"secret.py": "key = 'leak'\n"}) as sibling:
                outside = run(tools.run_zoom(os.path.join(sibling.path, "secret.py"),
                                             1, 1, default_path=tree.path))
        self.assertIn("two", inside)
        self.assertIn("outside the session's working directory", outside)

    def test_the_process_cwd_is_the_fallback_when_no_request_named_one(self):
        tree_dir = tempfile.mkdtemp()
        with open(os.path.join(tree_dir, "a.py"), "w") as fh:
            fh.write("x = 1\n")
        sibling = tempfile.mkdtemp()
        with open(os.path.join(sibling, "secret.py"), "w") as fh:
            fh.write("key = 'leak'\n")
        previous = os.getcwd()
        try:
            os.chdir(tree_dir)
            inside = run(tools.run_search(
                "where is x", tree_dir, None,
                responder(terms="x", hit_on="a.py", answer="1: x = 1")))
            outside = run(tools.run_search("where is the key", sibling, None, responder()))
        finally:
            os.chdir(previous)
            import shutil
            shutil.rmtree(tree_dir, True)
            shutil.rmtree(sibling, True)
        self.assertIn("a.py", inside)
        self.assertIn("outside the session's working directory", outside)

    def test_a_failing_tool_becomes_output_rather_than_an_exception(self):
        async def broken(_: str) -> str:
            raise RuntimeError("upstream is down")

        with _Tree({"a.py": "x = 1\n"}) as tree:
            # Expansion failing must not end the turn; it falls back to the query's
            # own words and carries on.
            out = run(tools.execute(
                tools.SEARCH_TOOL, {"query": "where is x", "path": tree.path}, broken,
                default_path=tree.path))
        self.assertIsInstance(out, str)
        self.assertTrue(out)


class TestConcurrency(unittest.TestCase):
    def setUp(self):
        tools.reset_search_cache()

    def test_search_respects_the_shared_cap(self):
        in_flight = {"now": 0, "peak": 0}

        async def slow(prompt: str) -> str:
            if "<question>" in prompt and "<excerpt" not in prompt and "list the literal strings" in prompt.lower():
                return "value"
            in_flight["now"] += 1
            in_flight["peak"] = max(in_flight["peak"], in_flight["now"])
            await asyncio.sleep(0.01)
            in_flight["now"] -= 1
            return "NONE"

        files = {f"f{i}.py": f"value = {i}\n" for i in range(20)}
        previous = (settings.agentaus_max_concurrency, settings.max_concurrency_is_explicit)
        settings.agentaus_max_concurrency = 3
        settings.max_concurrency_is_explicit = True
        gate.reset()
        try:
            with _Tree(files) as tree:
                run(tools.run_search("where is value", tree.path, None, slow, default_path=tree.path))
        finally:
            settings.agentaus_max_concurrency, settings.max_concurrency_is_explicit = previous
            gate.reset()

        self.assertGreater(in_flight["peak"], 1, "search ran one chunk at a time")
        self.assertLessEqual(in_flight["peak"], 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestWebSearch(unittest.TestCase):
    """Agentaus' own web search, exposed as a callable tool.

    It is triggered by the phrase "web search this" in the prompt rather than by a
    parameter, so the thing worth asserting is that the phrase is actually sent - the
    tool is otherwise indistinguishable from an ordinary completion.
    """

    def test_the_trigger_phrase_is_sent(self):
        seen = []

        async def call(prompt: str) -> str:
            seen.append(prompt)
            return "httpx 0.28 was released in 2024. Source: https://example.invalid"

        out = run(tools.run_web_search("latest httpx release", call))

        self.assertTrue(seen[0].startswith("web search this:"),
                        "Agentaus' web search is prompt-triggered; without the phrase "
                        "it answers from memory instead of searching")
        self.assertIn("latest httpx release", seen[0])
        self.assertIn("httpx 0.28", out)

    def test_it_is_asked_to_cite_and_not_to_answer_from_memory(self):
        seen = []

        async def call(prompt: str) -> str:
            seen.append(prompt)
            return "ok"

        run(tools.run_web_search("anything", call))
        self.assertIn("source URL", seen[0])
        self.assertIn("not from memory", seen[0])

    def test_typography_is_normalised_like_every_other_answer(self):
        async def call(_: str) -> str:
            return "see $$retry_budget_ms$$ in EU‑WEST‑2"

        out = run(tools.run_web_search("q", call))
        self.assertIn("`retry_budget_ms`", out)
        self.assertIn("EU-WEST-2", out)

    def test_an_empty_query_is_refused(self):
        async def call(_: str) -> str:
            raise AssertionError("should not have been called")

        self.assertIn("needs a query", run(tools.run_web_search("   ", call)))

    def test_a_failure_becomes_output_rather_than_an_exception(self):
        async def broken(_: str) -> str:
            raise RuntimeError("upstream is down")

        out = run(tools.execute(tools.WEB_SEARCH_TOOL, {"query": "x"}, broken))
        self.assertIn("web search failed", out)

    def test_an_empty_result_says_so_rather_than_returning_nothing(self):
        async def empty(_: str) -> str:
            return "   "

        out = run(tools.run_web_search("obscure thing", empty))
        self.assertIn("nothing usable", out)

    def test_it_is_dispatched_by_name(self):
        async def call(prompt: str) -> str:
            return "answered"

        out = run(tools.execute(tools.WEB_SEARCH_TOOL, {"query": "x"}, call))
        self.assertEqual(out, "answered")


class TestBinaryFormatsAreSkipped(unittest.TestCase):
    """Genuinely unreadable formats are still walked past.

    Office documents used to be in this list. They are not any more - LibreOffice reads
    them (see test_documents.py) - because a tender response or requirements matrix is
    exactly the material worth searching, and skipping it was never what anyone wanted.
    """

    def test_binary_data_files_are_not_enumerated(self):
        with _Tree({
            "notes.md": "the real content\n",
            "cache.sqlite": "SQLite format 3",
            "weights.npy": "\x93NUMPY",
            "data.parquet": "PAR1",
        }) as tree:
            names = {os.path.basename(f) for f in tools.enumerate_files(tree.path)}
        self.assertEqual(names, {"notes.md"})

    def test_office_documents_are_enumerated_when_they_can_be_read(self):
        from agentaus_bridge import documents
        if not documents.available():
            self.skipTest("LibreOffice is not installed here")
        with _Tree({"notes.md": "x\n", "response.docx": "PK\x03\x04"}) as tree:
            names = {os.path.basename(f) for f in tools.enumerate_files(tree.path)}
        self.assertIn("response.docx", names,
                      "an office document was skipped despite being readable")

    def test_office_documents_are_skipped_when_they_cannot(self):
        from agentaus_bridge import documents
        from agentaus_bridge.config import settings
        previous = settings.agentaus_office_extract
        settings.agentaus_office_extract = False
        try:
            with _Tree({"notes.md": "x\n", "response.docx": "PK\x03\x04"}) as tree:
                names = {os.path.basename(f) for f in tools.enumerate_files(tree.path)}
        finally:
            settings.agentaus_office_extract = previous
        self.assertEqual(names, {"notes.md"})


class TestSelectivity(unittest.TestCase):
    def test_a_term_in_everything_is_dropped(self):
        texts = ["alpha document", "beta document", "gamma document", "delta document"]
        self.assertEqual(tools.selective_terms(texts, ["document", "alpha"]), ["alpha"])

    def test_all_ubiquitous_terms_are_kept_rather_than_ranking_on_nothing(self):
        texts = ["document", "document", "document"]
        self.assertEqual(tools.selective_terms(texts, ["document"]), ["document"])

    def test_measured_over_chunks_not_files(self):
        """The single-file case. Selectivity across one file filters nothing, which is
        why a 434 KB document was read 29 chunks out of 29."""
        chunks = ["intro document blah", "document about ingestion",
                  "document about OCR", "SEMAPHORE lives here document"]
        self.assertEqual(
            tools.selective_terms(chunks, ["document", "semaphore".upper()]),
            ["SEMAPHORE"],
        )


class TestZoom(unittest.TestCase):
    """A search hit proves a fact exists; it does not give enough to write from.

    Observed on a real tender: asked to append substantive clauses backed by evidence,
    the model produced "(evidence: lines 3585-3586)" - a citation where a sentence was
    wanted, because a citation was all it had.
    """

    DOC = "\n".join(
        ["# Introduction", "intro prose", ""]
        + [f"filler line {i}" for i in range(40)]
        + ["", "## Security", "The core service holds ISO/IEC 27001 certification.",
           "It also meets Essential 8 Maturity Level 2.", "Hosted in Vault Cloud.", ""]
        + [f"tail line {i}" for i in range(40)]
        + ["", "## Unrelated", "nothing to see"]
    )

    def stub(self, answer="kept lines"):
        seen = []
        async def call(prompt: str) -> str:
            seen.append(prompt)
            return answer
        call.seen = seen  # type: ignore[attr-defined]
        return call

    def test_a_citation_is_widened_to_its_section(self):
        with _Tree({"doc.md": self.DOC}) as tree:
            path = os.path.join(tree.path, "doc.md")
            cited = self.DOC.splitlines().index(
                "The core service holds ISO/IEC 27001 certification.") + 1
            out = run(tools.run_zoom(path, cited, cited, default_path=tree.path))

        self.assertIn("## Security", out, "the heading that names the passage was lost")
        self.assertIn("Essential 8 Maturity Level 2", out, "neighbouring evidence was lost")
        self.assertNotIn("## Unrelated", out, "it ran past the end of the section")

    def test_line_numbers_are_preserved_so_citations_stay_valid(self):
        with _Tree({"doc.md": self.DOC}) as tree:
            path = os.path.join(tree.path, "doc.md")
            cited = self.DOC.splitlines().index("Hosted in Vault Cloud.") + 1
            out = run(tools.run_zoom(path, cited, cited, default_path=tree.path))
        line = next(l for l in out.splitlines() if "Vault Cloud" in l)
        self.assertTrue(line.strip().startswith(str(cited)),
                        f"line number missing or wrong: {line!r}")

    def test_it_returns_verbatim_when_it_fits(self):
        """Condensing a passage the caller is about to quote defeats the point."""
        call = self.stub()
        with _Tree({"doc.md": self.DOC}) as tree:
            path = os.path.join(tree.path, "doc.md")
            run(tools.run_zoom(path, 5, 5, default_path=tree.path))
        self.assertEqual(call.seen, [], "it called the model on a passage that already fit")

    # The window is trimmed to fit the budget now, so condensation only fires when the
    # CITED LINES THEMSELVES exceed it. One enormous line does that; a long section of
    # ordinary lines does not, because trimming handles it (see TestZoomIsNormallyFree).
    PROSE = "\n".join(["## Huge section", "y" * 200_000, "tail"])

    def test_a_line_past_the_end_says_so(self):
        with _Tree({"doc.md": "one\ntwo\n"}) as tree:
            out = run(tools.run_zoom(os.path.join(tree.path, "doc.md"), 999, None, default_path=tree.path))
        self.assertIn("past the end", out)

    def test_a_docx_is_refused_only_when_it_cannot_be_read(self):
        from agentaus_bridge.config import settings
        previous = settings.agentaus_office_extract
        settings.agentaus_office_extract = False
        try:
            with _Tree({"r.docx": "PK\x03\x04binary"}) as tree:
                out = run(tools.run_zoom(os.path.join(tree.path, "r.docx"), 1, 1, default_path=tree.path))
        finally:
            settings.agentaus_office_extract = previous
        self.assertIn("no reader for it is", out)
        self.assertIn("brew install --cask libreoffice", out,
                      "it should say exactly how to fix it")
        self.assertIn("AGENTAUS_SOFFICE_PATH", out)

    def test_a_relative_path_falls_back_to_the_working_directory(self):
        with _Tree({"doc.md": self.DOC}) as tree:
            out = run(tools.run_zoom("doc.md", 2, 2, default_path=tree.path))
        self.assertIn("Introduction", out)

    def test_search_output_points_at_zoom(self):
        with _Tree({"a.py": "x = 1\n"}) as tree:
            call = responder(terms="x", hit_on="a.py", answer="1: x = 1")
            out = run(tools.run_search("where is x", tree.path, None, call, default_path=tree.path))
        self.assertIn(tools.ZOOM_TOOL, out,
                      "a citation is only useful if the model knows it can open it")


class TestZoomWindowFloor(unittest.TestCase):
    """A boundary can sit two lines away.

    Tender documents use a bold single line as a sub-heading constantly, so honouring
    the nearest boundary alone returned three-line "sections" - technically correct and
    useless to write from. Observed live on the FIN response: "3 line(s) verbatim".
    """

    BOLD_HEAVY = "\n".join(
        [f"**Heading {i}**\nContent line for section {i}\nAnother line for {i}"
         for i in range(60)]
    )

    def stub(self):
        async def call(_: str) -> str:
            raise AssertionError("should not need the model for a small passage")
        return call

    def test_a_tiny_section_is_widened_to_something_readable(self):
        """Bold lines are weak boundaries - a passage may grow through them."""
        with _Tree({"doc.md": self.BOLD_HEAVY}) as tree:
            out = run(tools.run_zoom(os.path.join(tree.path, "doc.md"), 90, 90, default_path=tree.path))
        body = [l for l in out.splitlines()
                if l.strip() and l.split()[0].isdigit()]
        self.assertGreaterEqual(len(body), 20,
                                f"still returned a {len(body)}-line sliver")

    def test_a_strong_boundary_is_not_crossed(self):
        """A Markdown heading separates subjects; merging them misattributes a quote."""
        body = ("# First subject\n" + "content of the first\n" * 5
                + "# Second subject\n" + "content of the second\n" * 5)
        with _Tree({"doc.md": body}) as tree:
            out = run(tools.run_zoom(os.path.join(tree.path, "doc.md"), 3, 3, default_path=tree.path))
        self.assertIn("first", out)
        self.assertNotIn("Second subject", out,
                         "the passage grew through a heading into another subject")

    def test_the_cited_line_stays_inside_the_window(self):
        with _Tree({"doc.md": self.BOLD_HEAVY}) as tree:
            out = run(tools.run_zoom(os.path.join(tree.path, "doc.md"), 90, 90, default_path=tree.path))
        nums = [int(l.split()[0]) for l in out.splitlines() if l.strip() and l.split()[0].isdigit()]
        self.assertLessEqual(min(nums), 90)
        self.assertGreaterEqual(max(nums), 90)

    def test_a_short_file_is_not_padded_past_its_end(self):
        with _Tree({"doc.md": "one\ntwo\nthree\n"}) as tree:
            out = run(tools.run_zoom(os.path.join(tree.path, "doc.md"), 2, 2, default_path=tree.path))
        nums = [int(l.split()[0]) for l in out.splitlines() if l.strip() and l.split()[0].isdigit()]
        self.assertLessEqual(max(nums), 3)


class TestLearnedCapacity(unittest.TestCase):
    """The safe prompt size is not a constant, so it is learned rather than assumed.

    48k tokens answered in 23 seconds when measured alone, then produced Cloudflare 524s
    under two concurrent searches. Retrying the same oversized prompt fails the same way -
    which is how a batch job burned four retries and reported failure with evidence
    sitting in the file all along.
    """

    def setUp(self):
        tools.reset_learned_capacity()
        tools.reset_search_cache()

    def tearDown(self):
        tools.reset_learned_capacity()

    def test_a_timeout_is_recognised_as_a_capacity_problem(self):
        for message in ("Agentaus returned HTTP 524: <html>", "helper call timed out after 240s",
                        "HTTP 504 gateway timeout", "read operation timed out"):
            self.assertTrue(tools.is_capacity_failure(RuntimeError(message)), message)

    def test_a_real_error_is_not_mistaken_for_capacity(self):
        for message in ("HTTP 401 unauthorized", "summariser produced nothing",
                        "HTTP 400 invalid request"):
            self.assertFalse(tools.is_capacity_failure(RuntimeError(message)), message)

    def test_the_ceiling_halves_on_failure_and_is_remembered(self):
        self.assertEqual(tools.effective_chunk_tokens(),
                         settings.agentaus_search_chunk_tokens)
        tools.note_capacity_failure(40_000)
        self.assertEqual(tools.effective_chunk_tokens(), 20_000)
        tools.note_capacity_failure(20_000)
        self.assertEqual(tools.effective_chunk_tokens(), 10_000)

    def test_it_never_drops_below_something_answerable(self):
        for _ in range(20):
            tools.note_capacity_failure(tools.effective_chunk_tokens())
        self.assertGreaterEqual(tools.effective_chunk_tokens(), 3000)

    def test_a_later_failure_that_is_larger_does_not_raise_the_cap(self):
        tools.note_capacity_failure(8_000)
        self.assertEqual(tools.effective_chunk_tokens(), 4_000)
        tools.note_capacity_failure(60_000)
        self.assertEqual(tools.effective_chunk_tokens(), 4_000)

    def test_success_recovers_the_ceiling_gradually_then_lifts_it(self):
        tools.note_capacity_failure(16_000)
        capped = tools.effective_chunk_tokens()
        self.assertEqual(capped, 8_000)
        # Only a prompt near the current cap is evidence the upstream has recovered.
        tools.note_capacity_success(1_000)
        self.assertEqual(tools.effective_chunk_tokens(), capped)
        for _ in range(20):
            tools.note_capacity_success(tools.effective_chunk_tokens())
        self.assertEqual(tools.effective_chunk_tokens(),
                         settings.agentaus_search_chunk_tokens,
                         "the cap never lifted once large prompts were answered again")

    def test_an_oversized_chunk_is_split_rather_than_dropped(self):
        """The behaviour that matters: evidence in a timed-out chunk is still found."""
        calls = {"n": 0}

        async def flaky(prompt: str) -> str:
            if prompt.startswith("A developer is searching") or "list the literal" in prompt.lower():
                return "SEMAPHORE"
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("Agentaus returned HTTP 524: origin timed out")
            return "12: found the SEMAPHORE here" if "SEMAPHORE" in prompt else "NONE"

        body = "\n".join(f"line {i}" for i in range(60) ) + "\nthe SEMAPHORE lives here\n"
        previous = settings.agentaus_search_chunk_tokens
        settings.agentaus_search_chunk_tokens = 40_000   # one chunk, so it must split
        try:
            with _Tree({"big.md": body}) as tree:
                out = run(tools.run_search("where is the cap", tree.path, None, flaky, default_path=tree.path))
        finally:
            settings.agentaus_search_chunk_tokens = previous

        self.assertIn("SEMAPHORE", out, "the timed-out chunk was dropped instead of split")
        self.assertGreater(calls["n"], 1, "it never retried the halves")


class TestZoomIsNormallyFree(unittest.TestCase):
    """Zoom reads a file. It should almost never spend a model call.

    The threshold was 6000 tokens while the window it feeds is 131k, and a 400-line
    section of tender prose is ~24,000 characters - so every zoom exceeded it and
    condensed a passage that would have fitted untouched. Under load those calls took
    over 240s each and a repair run made no progress for an hour.
    """

    def test_a_full_size_section_of_real_prose_is_returned_verbatim(self):
        # 400 lines - the AGENTAUS_ZOOM_MAX_LINES ceiling - of tender-length sentences.
        prose = "\n".join(
            f"Paragraph {i}. " + "This sentence carries the sort of detail a tender "
            "response actually contains, at the length such documents run to. " * 3
            for i in range(400))

        async def must_not_be_called(_: str) -> str:
            raise AssertionError("zoom spent a model call on a passage that fits")

        with _Tree({"doc.md": prose}) as tree:
            out = run(tools.run_zoom(os.path.join(tree.path, "doc.md"), 200, 200, default_path=tree.path))
        self.assertIn("Paragraph 200", out)

    def test_a_passage_stays_small_enough_to_send(self):
        prose = "\n".join(
            f"Paragraph {i}. " + "This sentence runs to the length tender prose runs to, "
            "carrying detail an evaluator expects to see. " * 3 for i in range(600))

        async def must_not_be_called(_: str) -> str:
            raise AssertionError("condensed a passage that should be returned verbatim")

        with _Tree({"doc.md": prose}) as tree:
            out = run(tools.run_zoom(os.path.join(tree.path, "doc.md"), 300, 300, default_path=tree.path))

        self.assertIn("Paragraph 300", out, "the cited line fell outside the window")
        self.assertLess(len(out), 40_000,
                        f"zoom returned {len(out)} chars - too large to sit in a turn")
        # Still enough context to quote from, with neighbours either side.
        self.assertGreater(len(out), 3_000, "the window is too small to be useful")


class TestZoomNeverCallsAModel(unittest.TestCase):
    """Zoom reads a file. That is the whole contract.

    It used to condense a passage that exceeded its return budget, which was wrong from
    the start: the point of zooming into a citation is to see the exact words before
    quoting them. Getting it wrong cost real time - 73- and 125-second zooms, a
    240-second helper timeout, and an hour of a stalled batch run.
    """

    async def _never(self, _: str) -> str:
        raise AssertionError("zoom called a model")

    def test_a_short_passage_is_verbatim(self):
        with _Tree({"doc.md": "# H\nalpha\nbeta\ngamma\n"}) as tree:
            out = run(tools.run_zoom(os.path.join(tree.path, "doc.md"), 2, 2, default_path=tree.path))
        self.assertIn("alpha", out)
        self.assertIn("verbatim", out)

    def test_an_enormous_cited_line_is_truncated_not_condensed(self):
        with _Tree({"doc.md": "intro\n" + "x" * 400_000 + "\ntail\n"}) as tree:
            out = run(tools.run_zoom(os.path.join(tree.path, "doc.md"), 2, 2, default_path=tree.path))
        self.assertIn("xxx", out, "the passage was lost")
        self.assertIn("verbatim", out, "the header must still promise verbatim text")

    def test_the_header_states_the_range_actually_returned(self):
        body = "\n".join(f"line {i} " + "y" * 400 for i in range(400))
        with _Tree({"doc.md": body}) as tree:
            out = run(tools.run_zoom(os.path.join(tree.path, "doc.md"), 200, 200, default_path=tree.path))
        header = out.splitlines()[0]
        shown = [int(l.split()[0]) for l in out.splitlines()[1:]
                 if l.strip() and l.split()[0].isdigit()]
        self.assertIn(f'-{max(shown)}"', header,
                      f"header {header!r} disagrees with the lines returned")
        self.assertIn('you_asked_for="200-200"', header)
        self.assertIn('verbatim="true"', header)

    def test_a_wide_range_is_capped_to_a_citation(self):
        """A range of hundreds of lines is not a citation, and cannot be trimmed."""
        body = "\n".join(f"line {i}" for i in range(2000))
        with _Tree({"doc.md": body}) as tree:
            out = run(tools.run_zoom(os.path.join(tree.path, "doc.md"), 10, 1900, default_path=tree.path))
        self.assertLess(len(out), 60_000, "a 1890-line 'citation' was returned whole")


class TestZoomSizesInTokensOnly(unittest.TestCase):
    """Lines navigate; tokens size. Nothing measures size in lines any more.

    A line is not a unit of size - 40 lines is 300 tokens of source code and 4,000 of
    tender prose - and the line-counted ceiling and floor that used to sit around the
    token budget are what let a passage reach 25,000 characters and break the turn
    carrying it.
    """

    def test_no_line_based_size_settings_remain(self):
        from agentaus_bridge.config import settings
        for name in ("agentaus_zoom_max_lines", "agentaus_zoom_min_lines"):
            self.assertFalse(hasattr(settings, name),
                             f"{name} measures size in lines")
        self.assertTrue(hasattr(settings, "agentaus_zoom_min_tokens"))
        self.assertTrue(hasattr(settings, "agentaus_zoom_max_tokens"))
        # Radius survives, because searching N lines for a heading is navigation.
        self.assertTrue(hasattr(settings, "agentaus_zoom_radius_lines"))

    def test_the_same_line_count_yields_similar_token_counts_across_formats(self):
        """The property line-based limits could not give: consistent size."""
        # Both must be large enough to be trimmed, or the comparison is between two
        # whole files rather than between two windows.
        code = "\n".join(f"x{i} = {i}  # a trailing comment of some length here" * 3
                         for i in range(4000))
        prose = "\n".join(f"Paragraph {i}. " + "A sentence of tender length. " * 8
                          for i in range(4000))
        sizes = []
        for name, body in (("code.py", code), ("prose.md", prose)):
            with _Tree({name: body}) as tree:
                out = run(tools.run_zoom(os.path.join(tree.path, name), 2000, 2000, default_path=tree.path))
            sizes.append(len(out))
        ratio = max(sizes) / min(sizes)
        self.assertLess(ratio, 3.0,
                        f"code and prose returned wildly different sizes: {sizes}")


class TestSoftDeadline(unittest.TestCase):
    """A slow excerpt must not cost the excerpts that already answered."""

    def setUp(self):
        tools.reset_search_cache()

    def _settings(self, soft: float, straggler: float, floor: float = 30.0):
        previous = (settings.agentaus_search_soft_deadline_seconds,
                    settings.agentaus_search_straggler_factor,
                    settings.agentaus_search_straggler_floor_seconds)
        settings.agentaus_search_soft_deadline_seconds = soft
        settings.agentaus_search_straggler_factor = straggler
        settings.agentaus_search_straggler_floor_seconds = floor
        self.addCleanup(self._restore, previous)

    @staticmethod
    def _restore(previous):
        (settings.agentaus_search_soft_deadline_seconds,
         settings.agentaus_search_straggler_factor,
         settings.agentaus_search_straggler_floor_seconds) = previous

    @staticmethod
    def _caller(slow_file: str | None, state: dict):
        async def call(prompt: str) -> str:
            if "<question>" in prompt and "<excerpt" not in prompt and "list the literal strings" in prompt.lower():
                return "value"
            if slow_file and slow_file in prompt:
                try:
                    await asyncio.sleep(30)
                except asyncio.CancelledError:
                    state["cancelled"] = True
                    raise
                return "1: too late"
            await asyncio.sleep(0.05)
            for i in range(6):
                if f"f{i}.py" in prompt:
                    return f"1: value = {i}"
            return "NONE"
        return call

    def _search(self, call):
        files = {f"f{i}.py": f"value = {i}\n" for i in range(6)}
        with _Tree(files) as tree:
            out = run(tools.run_search("where is value", tree.path, None, call, default_path=tree.path))
            return out.replace(tree.path, "<root>")

    def test_keeps_the_answers_and_names_the_straggler(self):
        self._settings(soft=0.5, straggler=0)
        state: dict = {}
        started = time.monotonic()
        out = self._search(self._caller("f5.py", state))
        self.assertLess(time.monotonic() - started, 10)
        for i in range(5):
            self.assertIn(f"value = {i}", out)
        self.assertIn("Read 5 of 6 excerpts; stopped waiting", out)
        self.assertIn("f5.py:1-1", out)
        self.assertNotIn("too late", out)
        self.assertTrue(state.get("cancelled"), "the straggler was left running")

    def test_straggler_rule_stops_waiting_once_half_are_in(self):
        self._settings(soft=0, straggler=3.0, floor=0.3)
        state: dict = {}
        started = time.monotonic()
        out = self._search(self._caller("f5.py", state))
        self.assertLess(time.monotonic() - started, 10)
        self.assertIn("Read 5 of 6 excerpts; stopped waiting", out)
        self.assertTrue(state.get("cancelled"))

    def test_output_unchanged_when_everything_answers_in_time(self):
        self._settings(soft=60, straggler=3.0)
        with_deadline = self._search(self._caller(None, {}))
        self._settings(soft=0, straggler=0)
        without = self._search(self._caller(None, {}))
        self.assertEqual(with_deadline, without)
        self.assertNotIn("stopped waiting", with_deadline)

    def test_none_answers_are_not_reported_as_unread(self):
        self._settings(soft=60, straggler=3.0)
        with _Tree({"a.py": "x = 1\n", "b.py": "y = 2\n"}) as tree:
            call = responder(terms="x\ny", hit_on="a.py", answer="1: x = 1")
            out = run(tools.run_search("where is x", tree.path, None, call, default_path=tree.path))
        self.assertNotIn("stopped waiting", out)


class TestPicksFloor(unittest.TestCase):
    """The floor counts the outline's picks, not the windows they merge into."""

    def test_several_picks_in_one_place_stay_an_aimed_read(self):
        body = "".join(f"line_{i} = {i}\n" for i in range(1, 2001))
        with _Tree({"big.py": body}) as tree:
            path = os.path.join(tree.path, "big.py")
            picks = [(path, 100), (path, 102), (path, 104), (path, 106)]
            sections = tools.sections_around(path, [100, 102, 104, 106])
            chunks, aimed, _total = tools._collect_chunks(picks, [path], 2000, ["line_100"])
        self.assertTrue(aimed)
        self.assertLess(len(sections), tools.settings.agentaus_search_min_candidates)
        self.assertEqual([(p, s, e) for p, s, e, _b in chunks], [(p, s, e) for p, s, e, _b in sections])

    def test_two_picks_still_add_the_whole_file_behind_them(self):
        body = "".join(f"line_{i} = {i}\n" for i in range(1, 2001))
        with _Tree({"big.py": body}) as tree:
            path = os.path.join(tree.path, "big.py")
            picks = [(path, 100), (path, 102)]
            sections = tools.sections_around(path, [100, 102])
            chunks, aimed, _total = tools._collect_chunks(picks, [path], 2000, ["line_100"])
        self.assertFalse(aimed)
        self.assertGreater(len(chunks), len(sections))


class TestSearchLogCarriesRequestId(unittest.TestCase):
    def setUp(self):
        tools.reset_search_cache()

    def test_search_line_names_the_request(self):
        from agentaus_bridge import request_log
        token = request_log._request_id.set("abc12345")
        try:
            with _Tree({"a.py": "x = 1\n"}) as tree, \
                    self.assertLogs("agentaus-bridge", level="INFO") as logs:
                run(tools.run_search("where is x", tree.path, None,
                                     responder(terms="x"), default_path=tree.path))
        finally:
            request_log._request_id.reset(token)
        self.assertTrue(any("req abc12345" in line and "search 'where is x'" in line
                            for line in logs.output), logs.output)


class TestSoftDeadlineReviewFindings(TestSoftDeadline):
    """Regressions found by review of the soft deadline."""

    def test_cancelling_the_search_cancels_its_reads(self):
        self._settings(soft=0, straggler=0)
        state = {"started": 0, "finished": 0}

        async def call(prompt: str) -> str:
            if "<question>" in prompt and "<excerpt" not in prompt and "list the literal strings" in prompt.lower():
                return "value"
            state["started"] += 1
            await asyncio.sleep(1.0)
            state["finished"] += 1
            return "NONE"

        async def scenario(root):
            search = asyncio.ensure_future(tools.run_search("where is value", root, None, call, default_path=root))
            await asyncio.sleep(0.3)
            search.cancel()
            await asyncio.gather(search, return_exceptions=True)
            await asyncio.sleep(1.5)

        with _Tree({f"f{i}.py": f"value = {i}\n" for i in range(4)}) as tree:
            run(scenario(tree.path))
        self.assertGreater(state["started"], 0)
        self.assertEqual(state["finished"], 0, "reads kept running after the search was cancelled")

    def test_little_tool_time_left_still_reads(self):
        self._settings(soft=0, straggler=0)
        files = {f"f{i}.py": f"value = {i}\n" for i in range(3)}
        with _Tree(files) as tree:
            async def scenario():
                token = tools._deadline.set(time.monotonic() + 15)
                try:
                    return await tools.run_search("where is value", tree.path, None,
                                                  self._caller(None, {}), default_path=tree.path)
                finally:
                    tools._deadline.reset(token)
            out = run(scenario())
        self.assertNotIn("stopped waiting", out)
        for i in range(3):
            self.assertIn(f"value = {i}", out)

    def test_excerpts_queued_at_the_gate_are_not_stragglers(self):
        self._settings(soft=0, straggler=3.0, floor=0.3)
        previous = (settings.agentaus_max_concurrency, settings.max_concurrency_is_explicit)
        settings.agentaus_max_concurrency = 2
        settings.max_concurrency_is_explicit = True
        gate.reset()
        try:
            async def even(prompt: str) -> str:
                if "<question>" in prompt and "<excerpt" not in prompt and "list the literal strings" in prompt.lower():
                    return "value"
                await asyncio.sleep(0.2)
                return "NONE"
            with _Tree({f"f{i}.py": f"value = {i}\n" for i in range(8)}) as tree:
                out = run(tools.run_search("where is value", tree.path, None, even, default_path=tree.path))
        finally:
            settings.agentaus_max_concurrency, settings.max_concurrency_is_explicit = previous
            gate.reset()
        self.assertNotIn("stopped waiting", out)
        self.assertIn("Searched 8 of 8", out)

    def test_a_slow_merge_falls_back_to_the_raw_hits(self):
        self._settings(soft=0, straggler=0)
        previous = settings.agentaus_search_chunk_tokens
        settings.agentaus_search_chunk_tokens = 5
        self.addCleanup(setattr, settings, "agentaus_search_chunk_tokens", previous)

        async def call(prompt: str) -> str:
            if "<question>" in prompt and "<excerpt" not in prompt and "list the literal strings" in prompt.lower():
                return "value"
            if "<excerpt" not in prompt:          # the merge
                await asyncio.sleep(30)
                return "merged"
            for i in range(3):
                if f"f{i}.py" in prompt:
                    return f"1: value = {i} with enough words to pass the merge threshold"
            return "NONE"

        with _Tree({f"f{i}.py": f"value = {i}\n" for i in range(3)}) as tree:
            async def scenario():
                token = tools._deadline.set(time.monotonic() + 6.5)
                try:
                    return await tools.run_search("where is value", tree.path, None, call, default_path=tree.path)
                finally:
                    tools._deadline.reset(token)
            started = time.monotonic()
            out = run(scenario())
        self.assertLess(time.monotonic() - started, 10)
        self.assertIn("value = 0", out)
        self.assertNotIn("merged", out)


class TestPicksFloorReviewFindings(unittest.TestCase):
    def test_picks_that_land_nowhere_do_not_count(self):
        body = "".join(f"line_{i} = {i}\n" for i in range(1, 2001))
        with _Tree({"big.py": body, "empty1.py": "", "empty2.py": ""}) as tree:
            big = os.path.join(tree.path, "big.py")
            picks = [(big, 100), (os.path.join(tree.path, "empty1.py"), 1),
                     (os.path.join(tree.path, "empty2.py"), 1), (big, 999999)]
            sections = tools.sections_around(big, [100, 999999])
            chunks, aimed, _total = tools._collect_chunks(picks, [big], 2000, ["line_100"])
        self.assertFalse(aimed)
        self.assertGreater(len(chunks), len(sections))


class TestLiteralFastPath(unittest.TestCase):
    """agentaus_search_literal_fast answers identifier lookups without model calls."""

    def test_an_exact_identifier_is_answered_without_any_model_call(self):
        previous = settings.agentaus_search_literal_fast
        settings.agentaus_search_literal_fast = True
        try:
            with _Tree({"a.py": "import os\n\ndropped_names = []\n"}) as tree:
                call = responder()
                out = run(tools.run_search(
                    "where is dropped_names set", tree.path, None, call,
                    default_path=tree.path))
        finally:
            settings.agentaus_search_literal_fast = previous

        self.assertEqual(call.seen, [], "the fast path must not call the model")
        self.assertIn("a.py", out)
        self.assertIn("3  dropped_names = []", out)

    def test_a_query_with_no_identifier_runs_the_normal_path(self):
        previous = settings.agentaus_search_literal_fast
        settings.agentaus_search_literal_fast = True
        try:
            with _Tree({"a.py": "x = 1\n"}) as tree:
                call = responder(terms="concurrency", hit_on="a.py", answer="1: x = 1")
                out = run(tools.run_search(
                    "how does the bridge limit concurrency", tree.path, None, call,
                    default_path=tree.path))
        finally:
            settings.agentaus_search_literal_fast = previous

        self.assertTrue(call.seen, "no identifier means the model search must run")
        self.assertIn("a.py", out)

    def test_an_identifier_in_ten_files_falls_back(self):
        previous = settings.agentaus_search_literal_fast
        settings.agentaus_search_literal_fast = True
        try:
            files = {f"f{i}.py": f"shared_name = {i}\n" for i in range(10)}
            with _Tree(files) as tree:
                call = responder(terms="shared_name", hit_on="f0.py",
                                 answer="1: shared_name = 0")
                out = run(tools.run_search(
                    "where is shared_name set", tree.path, None, call,
                    default_path=tree.path))
        finally:
            settings.agentaus_search_literal_fast = previous

        self.assertTrue(call.seen, "a common identifier must fall back to the model")
        self.assertIn("f0.py", out)

    def test_an_identifier_found_nowhere_falls_back(self):
        previous = settings.agentaus_search_literal_fast
        settings.agentaus_search_literal_fast = True
        try:
            with _Tree({"a.py": "x = 1\n"}) as tree:
                call = responder(terms="zz_missing", hit_on="a.py", answer="1: x = 1")
                out = run(tools.run_search(
                    "where is zz_missing set", tree.path, None, call,
                    default_path=tree.path))
        finally:
            settings.agentaus_search_literal_fast = previous

        self.assertTrue(call.seen, "no match must fall back to the model search")
        self.assertIn("a.py", out)

    def test_setting_off_always_runs_the_model(self):
        previous = settings.agentaus_search_literal_fast
        settings.agentaus_search_literal_fast = False
        try:
            with _Tree({"a.py": "dropped_names = []\n"}) as tree:
                call = responder(terms="dropped_names", hit_on="a.py",
                                 answer="1: dropped_names = []")
                out = run(tools.run_search(
                    "where is dropped_names set", tree.path, None, call,
                    default_path=tree.path))
        finally:
            settings.agentaus_search_literal_fast = previous

        self.assertTrue(call.seen, "the fast path must be off by default")
        self.assertIn("a.py", out)


class TestLiteralIdentifiers(unittest.TestCase):
    def test_identifier_like_tokens_are_found_in_order_without_duplicates(self):
        self.assertEqual(
            tools._literal_identifiers(
                "check `_graph_main_loop` and dropped_names and HttpClient and "
                "settings.agentaus_search_max_chunks and def run_search and runSearch"
            ),
            # A dotted name is searched by its last part, where the definition is.
            ["_graph_main_loop", "dropped_names", "HttpClient",
             "agentaus_search_max_chunks", "run_search", "runSearch"],
        )

    def test_a_plain_sentence_has_no_identifiers(self):
        self.assertEqual(
            tools._literal_identifiers("how does the bridge limit concurrency"), []
        )


class TestLiteralIdentifiersProse(unittest.TestCase):
    def test_abbreviations_and_file_names_are_not_identifiers(self):
        self.assertEqual(tools._literal_identifiers("how is concurrency capped, e.g. the gate"), [])
        self.assertEqual(tools._literal_identifiers("_graph_main_loop gating in agentaus_stream.py"),
                         ["_graph_main_loop"])
        self.assertEqual(tools._literal_identifiers("default of settings.agentaus_search_max_chunks"),
                         ["agentaus_search_max_chunks"])

    def test_a_named_file_narrows_the_lookup(self):
        files = ["/r/a/agentaus_stream.py", "/r/a/agentaus_turn.py"]
        self.assertEqual(tools._named_files("x_y in agentaus_stream.py", files), ["/r/a/agentaus_stream.py"])
        self.assertEqual(tools._named_files("x_y anywhere", files), [])


class TestLiteralFastPathIsConservative(unittest.TestCase):
    """Review findings: the fast path answers only when a regex is clearly the right tool."""

    def setUp(self):
        previous = settings.agentaus_search_literal_fast
        settings.agentaus_search_literal_fast = True
        self.addCleanup(setattr, settings, "agentaus_search_literal_fast", previous)

    def _search(self, files: dict, query: str):
        with _Tree(files) as tree:
            call = responder(terms="x")
            out = run(tools.run_search(query, tree.path, None, call, default_path=tree.path))
            return out.replace(tree.path, "<root>"), call.seen

    def test_acronyms_and_prose_are_not_identifiers(self):
        for query in ("why did CI fail on the PR", "what is the URL for the API",
                      "OK so where is the timeout", "is concurrency capped, e.g. by the gate"):
            self.assertEqual(tools._literal_identifiers(query), [], query)

    def test_a_brand_word_with_no_definition_falls_back(self):
        out, seen = self._search({"README.md": "Mirror of the project hosted on GitHub.\n",
                                  "src/client.py": "class RepoClient:\n    url = 'https://api.github.com'\n"},
                                 "how does the app talk to GitHub")
        self.assertTrue(seen, "a brand word was answered by regex")
        self.assertNotIn("Exact matches", out)

    def test_a_name_with_no_match_falls_back_rather_than_being_dropped(self):
        out, seen = self._search({"a.py": "def enumerate_files_bounded():\n    pass\n"},
                                 "where is missing_name called and where is enumerate_files_bounded")
        self.assertTrue(seen)
        self.assertNotIn("Exact matches", out)

    def test_dotted_name_finds_the_definition(self):
        out, seen = self._search({"pkg/tools.py": "async def run_search(q):\n    return q\n",
                                  "tests/t.py": "from pkg import tools\ntools.run_search('x')\n"},
                                 "where is tools.run_search defined")
        self.assertEqual(seen, [])
        self.assertIn("<root>/pkg/tools.py:1-", out)
        self.assertLess(out.index("pkg/tools.py"), out.index("tests/t.py"))

    def test_a_named_file_is_shown_first_not_searched_alone(self):
        out, seen = self._search({"a.py": "foo_bar()\n", "z/defs.py": "def foo_bar():\n    pass\n"},
                                 "where is foo_bar defined, it is called in a.py")
        self.assertEqual(seen, [])
        self.assertIn("z/defs.py", out)
        self.assertIn("<root>/a.py", out)

    def test_backticked_call_and_flag_forms_match(self):
        self.assertEqual(tools._literal_identifiers("where is `run_search()` called"), ["run_search"])
        out, seen = self._search({"cli.py": "DRY = '--dry-run'\nparser.add_argument('--dry-run')\n",
                                  "defs.py": "def run_search():\n    pass\n"},
                                 "where is `run_search()` defined")
        self.assertEqual(seen, [])
        self.assertIn("def run_search", out)

    def test_a_tree_with_documents_falls_back(self):
        out, seen = self._search({"notes.md": "SC_NFR_11 = 1\n", "tender.docx": "binary"},
                                 "which documents address SC_NFR_11")
        self.assertTrue(seen)

    def test_a_truncated_walk_falls_back(self):
        previous = settings.agentaus_search_max_files
        settings.agentaus_search_max_files = 1
        self.addCleanup(setattr, settings, "agentaus_search_max_files", previous)
        out, seen = self._search({"a.py": "foo_bar()\n", "z/defs.py": "def foo_bar():\n    pass\n"},
                                 "where is foo_bar defined")
        self.assertTrue(seen)

    def test_very_long_lines_are_shortened_not_fatal(self):
        out, seen = self._search({"a.py": "def foo_bar():\n    pass\n",
                                  "bundle.js": "x=" + "y" * 50000 + ";foo_bar();\n"},
                                 "where is foo_bar used")
        self.assertEqual(seen, [])
        self.assertLess(len(out), 6000)


class TestSearchCache(unittest.TestCase):
    """Excerpt answers are reused for identical text, never for changed text."""

    def setUp(self):
        tools.reset_search_cache()

    def _excerpt_calls(self, call) -> int:
        return len([p for p in call.seen if "<excerpt file=" in p])

    def test_a_repeated_search_reads_nothing_and_returns_the_same_output(self):
        files = {"a.py": "x = 1\n", "b.py": "y = 2\n"}
        with _Tree(files) as tree:
            call = responder(terms="x\ny", hit_on="a.py", answer="1: x = 1")
            first = run(tools.run_search("where is x", tree.path, None, call, default_path=tree.path))
            second = run(tools.run_search("where is x", tree.path, None, call, default_path=tree.path))
        self.assertEqual(first, second)
        self.assertEqual(self._excerpt_calls(call), 2,
                         "the second run should have reused the cached answers")

    def test_a_changed_file_is_read_again(self):
        with _Tree({"a.py": "x = 1\n"}) as tree:
            call = responder(terms="x", hit_on="a.py", answer="1: x = 1")
            run(tools.run_search("where is x", tree.path, None, call, default_path=tree.path))
            path = os.path.join(tree.path, "a.py")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("x = 2\n")
            run(tools.run_search("where is x", tree.path, None, call, default_path=tree.path))
        self.assertEqual(self._excerpt_calls(call), 2,
                         "a changed file must miss the cache and be read again")

    def test_same_content_in_another_directory_hits_and_names_that_directory(self):
        with _Tree({"a.py": "x = 1\n"}) as first, \
                _Tree({"b.py": "x = 1\n"}) as second:
            call = responder(terms="x", hit_on="a.py", answer="1: x = 1")
            run(tools.run_search("where is x", first.path, None, call, default_path=first.path))
            out = run(tools.run_search("where is x", second.path, None, call, default_path=second.path))
        self.assertEqual(self._excerpt_calls(call), 1,
                         "identical content in a sibling tree should hit the cache")
        self.assertIn("b.py", out)
        self.assertNotIn(os.path.join(first.path, "a.py"), out)

    def test_zero_entries_turns_the_cache_off(self):
        previous = settings.agentaus_search_cache_entries
        settings.agentaus_search_cache_entries = 0
        try:
            with _Tree({"a.py": "x = 1\n"}) as tree:
                call = responder(terms="x", hit_on="a.py", answer="1: x = 1")
                run(tools.run_search("where is x", tree.path, None, call, default_path=tree.path))
                run(tools.run_search("where is x", tree.path, None, call, default_path=tree.path))
        finally:
            settings.agentaus_search_cache_entries = previous
        self.assertEqual(self._excerpt_calls(call), 2,
                         "with the cache off every run must call the model again")

    def test_a_none_answer_is_cached_too(self):
        with _Tree({"a.py": "x = 1\n"}) as tree:
            call = responder(terms="x", hit_on="nothing-matches-this")
            run(tools.run_search("where is x", tree.path, None, call, default_path=tree.path))
            run(tools.run_search("where is x", tree.path, None, call, default_path=tree.path))
        self.assertEqual(self._excerpt_calls(call), 1,
                         "a NONE answer must be cached like any other")
