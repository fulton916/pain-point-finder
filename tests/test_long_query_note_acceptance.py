# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #97: the long-question note and the skill rule. No network: the sources are
faked with the harness in tests/test_intents.py."""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import common  # noqa: E402
from tests.test_intents import DEFAULT_RUNS, GOLDEN, run_cli  # noqa: E402

SIX = "alpha beta gamma delta epsilon zeta"
THREE = "alpha beta gamma"


def note_lines(text):
    return [ln for ln in text.splitlines() if ln.startswith("note: ")]


def run(query, sources, fmt):
    code, text, called = run_cli(["search", query, "--refresh", "--sources", sources, "--format", fmt])
    assert code == 0
    return text, called


class SixWordSearchPrintsNote(unittest.TestCase):
    def test_6_word_search_with_sources_se_prints_the_note(self):
        for fmt in ("md", "compact"):
            with self.subTest(format=fmt):
                text, called = run(SIX, "se", fmt)
                self.assertEqual(called, ["se"])
                self.assertEqual(note_lines(text), [
                    "note: 6 words; se match titles that contain every word, so long questions find little. "
                    "Try 2 to 4 words."])
                # In the header, before the first result block.
                self.assertLess(text.index("note: 6 words"), text.index("## "))

    def test_3_word_search_does_not_print_the_note(self):
        for fmt in ("md", "compact"):
            with self.subTest(format=fmt):
                text, _ = run(THREE, "se", fmt)
                self.assertEqual(note_lines(text), [])
                self.assertNotIn("long questions", text)

    def test_6_word_search_with_sources_rd_bs_does_not_print_the_note(self):
        for fmt in ("md", "compact"):
            with self.subTest(format=fmt):
                text, called = run(SIX, "rd,bs", fmt)
                self.assertEqual(sorted(called), ["bs", "rd"])
                self.assertEqual(note_lines(text), [])
                self.assertNotIn("long questions", text)


class NoteDetails(unittest.TestCase):
    def test_note_names_only_the_title_only_sources_asked_in_order(self):
        for fmt in ("md", "compact"):
            with self.subTest(format=fmt):
                text, _ = run(SIX, "hn,rd,se,bs,yt", fmt)
                self.assertEqual(note_lines(text), [
                    "note: 6 words; hn, se match titles that contain every word, so long questions find little. "
                    "Try 2 to 4 words."])

    def test_all_four_title_only_sources_named(self):
        text, _ = run(SIX, "hn,gh,gd,se", "compact")
        self.assertIn("6 words; hn, gh, gd, se match titles", text)

    def test_four_words_is_not_long_and_five_is(self):
        self.assertEqual(note_lines(run("a1 b2 c3 d4", "se", "compact")[0]), [])
        self.assertEqual(len(note_lines(run("a1 b2 c3 d4 e5", "se", "compact")[0])), 1)

    def test_topic_word_is_not_counted(self):
        topic = common.load_config()["topic"]
        self.assertTrue(topic)
        for fmt in ("md", "compact"):
            with self.subTest(format=fmt):
                # 4 other words plus the topic word: not long.
                text, _ = run(f"{topic} a1 b2 c3 d4", "se", fmt)
                self.assertEqual(note_lines(text), [])
                # 5 other words plus the topic word: long, counted as 5.
                text, _ = run(f"a1 {topic.lower()} b2 c3 d4 e5", "se", fmt)
                self.assertEqual(len(note_lines(text)), 1)
                self.assertIn("note: 5 words;", text)
        # Case does not matter.
        text, _ = run(f"{topic.upper()} a1 b2 c3 d4", "se", "compact")
        self.assertEqual(note_lines(text), [])

    def test_note_does_not_change_the_search(self):
        # Same sources asked, same rows, with and without the note's condition being met by the words.
        short, called_short = run("alpha beta", "hn,se", "compact")
        long_, called_long = run(SIX, "hn,se", "compact")
        self.assertEqual(called_short, called_long)
        body = lambda t: [ln for ln in t.splitlines() if " | " in ln]  # noqa: E731
        self.assertEqual(body(short), body(long_))

    def test_json_has_the_note_only_when_long(self):
        long_meta = json.loads(run(SIX, "se", "json")[0])["meta"]
        self.assertIn("note: 6 words; se match titles", long_meta.get("long_query", ""))
        short_meta = json.loads(run(THREE, "se", "json")[0])["meta"]
        self.assertNotIn("long_query", short_meta)


class GoldenFilesStayIdentical(unittest.TestCase):
    def test_output_without_the_notes_condition_is_byte_identical_to_golden(self):
        for name, argv in DEFAULT_RUNS.items():
            with self.subTest(format=name):
                code, text, _ = run_cli(argv)
                self.assertEqual(code, 0)
                self.assertEqual(text, (GOLDEN / f"{name}.txt").read_text(encoding="utf-8"))


class SkillRuleAndDocs(unittest.TestCase):
    def test_skill_rule_is_in_the_reporting_rules(self):
        skill = (ROOT / "docs" / "skill" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("from memory, not checked", skill)
        i = skill.index("from memory, not checked")
        # Under the reporting rules: after the "Separate facts from interpretation" rule, same list.
        self.assertGreater(i, skill.index("Separate facts from interpretation"))
        rule = skill[skill.rindex("\n- ", 0, i):i + 60]
        for word in ("source link", "official limits", "prices", "release notes", "PPF"):
            self.assertIn(word, rule)

    def test_installed_copy_matches_the_source(self):
        installed = Path.home() / ".claude" / "skills" / "pain-point-finder" / "SKILL.md"
        if not installed.exists():
            self.fail(f"installed skill missing: {installed}")
        # The worktree's docs/skill is the source; the installed copy must equal it byte for byte.
        self.assertEqual(installed.read_bytes(), (ROOT / "docs" / "skill" / "SKILL.md").read_bytes())

    def test_scoring_md_lists_the_new_header_line(self):
        doc = (ROOT / "docs" / "scoring.md").read_text(encoding="utf-8")
        self.assertIn("note: N words; hn, se match titles that contain every word, so long questions find "
                      "little. Try 2 to 4 words.", doc)


if __name__ == "__main__":
    unittest.main()
