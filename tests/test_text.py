"""Repairing typography a model applied to something that is not prose.

Observed in a live answer: a table of real documents where every filename carried
U+2011, the non-breaking hyphen. It renders identically to a hyphen and is not one, so
those paths could not be copied, clicked or searched for - and a citation check
correctly reported that none of the files existed.
"""

import unittest

from agentaus_bridge.text import normalise_for_display, normalise_identifiers


class IdentifiersAreRepaired(unittest.TestCase):
    def test_the_non_breaking_hyphen_that_broke_a_real_filename(self):
        self.assertEqual(
            normalise_for_display("See FIN‑2025‑26‑00616.pdf"),
            "See FIN-2025-26-00616.pdf")

    def test_the_plain_unicode_hyphen_too(self):
        self.assertEqual(normalise_for_display("a‐b"), "a-b")

    def test_non_breaking_spaces_become_spaces(self):
        self.assertEqual(normalise_for_display("Non breaking here"),
                         "Non breaking here")

    def test_a_code_span_gets_the_full_treatment(self):
        """Inside backticks everything is an identifier, so em dashes go too."""
        self.assertEqual(normalise_for_display("Call `plan—turn` now."),
                         "Call `plan-turn` now.")


class ProseIsLeftAlone(unittest.TestCase):
    """The narrower rule exists because the wider one damages readable text.

    `normalise_identifiers` flattens em dashes, which is right for a summary the model
    will re-read and wrong for a sentence a person is about to read.
    """

    def test_em_dashes_survive_in_a_sentence(self):
        sentence = "The bridge — which caps at 6 — is fine."
        self.assertEqual(normalise_for_display(sentence), sentence)

    def test_en_dashes_survive_in_a_range(self):
        self.assertEqual(normalise_for_display("A range of 5–10 items."),
                         "A range of 5–10 items.")

    def test_smart_quotes_survive(self):
        quoted = "He said “no” and meant it."
        self.assertEqual(normalise_for_display(quoted), quoted)

    def test_empty_and_none_are_safe(self):
        self.assertEqual(normalise_for_display(""), "")
        self.assertIsNone(normalise_for_display(None))


class SummariesKeepTheirIdentifiers(unittest.TestCase):
    """`normalise_identifiers`: identifiers must survive summarisation byte-for-byte.

    Observed from Agentaus while building the compaction layer: `EU-WEST-2` came back
    with U+2011 hyphens and `retry_budget_ms` as `$$retry_budget_ms$$`. In a summary a
    coding agent reads back and acts on, that is corruption - a region code or path with
    a typographic hyphen looks right and is not.
    """

    def test_every_unicode_dash_becomes_ascii(self):
        for dash in "‐‑‒–—−":
            self.assertIn("EU-WEST-2", normalise_identifiers(f"EU{dash}WEST{dash}2"),
                          f"U+{ord(dash):04X} not normalised")

    def test_math_wrapped_identifiers_are_unwrapped(self):
        self.assertEqual(normalise_identifiers("$$retry_budget_ms$$"), "`retry_budget_ms`")

    def test_smart_quotes_become_ascii(self):
        out = normalise_identifiers("the “config” file and it’s path")

        self.assertIn('"config"', out)
        self.assertIn("it's", out)

    def test_non_breaking_space_becomes_a_space(self):
        self.assertEqual(normalise_identifiers("40 req/min"), "40 req/min")

    def test_plain_text_is_untouched(self):
        text = "The bridge listens on port 9473; config at /etc/agentaus/bridge.toml"

        self.assertEqual(normalise_identifiers(text), text)

    def test_code_punctuation_is_preserved(self):
        """Normalisation must not damage legitimate code."""
        code = "x = a - b; y = {'k': [1,2]}; path = '/a/b-c_d.py'; flag = '--no-cache'"

        self.assertEqual(normalise_identifiers(code), code)

    def test_empty_and_none_are_safe(self):
        self.assertEqual(normalise_identifiers(""), "")
        self.assertIsNone(normalise_identifiers(None))

    def test_a_realistic_mangled_summary_recovers_every_identifier(self):
        mangled = (
            "**Configuration**\n- Bridge port: 9473\n"
            "- Config file: /etc/agentaus/bridge.toml\n"
            "- Tuning knob: $$retry_budget_ms$$\n"
            "- Up‑stream rate‑limit: 40 req/min\n"
            "- Data residency rule: deploy to EU‑WEST‑2\n"
            "- Chose exponential back‑off with a 12‑second ceiling\n"
        )
        out = normalise_identifiers(mangled)

        for needle in ("9473", "/etc/agentaus/bridge.toml", "retry_budget_ms",
                       "40 req/min", "EU-WEST-2", "12-second"):
            self.assertIn(needle, out, f"{needle} did not survive normalisation")


class ItReachesTheClient(unittest.TestCase):
    def test_a_buffered_answer_is_repaired_on_the_way_out(self):
        from agentaus_bridge.translate import agentaus_response_to_anthropic
        message = agentaus_response_to_anthropic(
            {"choices": [{"message": {"content": "Open FIN‑2025.pdf"}}], "usage": {}},
            model="agentaus")
        text = "".join(b.get("text", "") for b in message.get("content", [])
                       if b.get("type") == "text")
        self.assertIn("FIN-2025.pdf", text)
        self.assertNotIn("‑", text)


if __name__ == "__main__":
    unittest.main()
