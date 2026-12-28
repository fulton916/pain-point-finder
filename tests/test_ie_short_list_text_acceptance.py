# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #150 (IdeaExchange search: short list texts are called Full text but are often only a
part). One class per "Done when" line. Temporary folders only, no network, no browser. The extension's own page and
list behaviour is covered in a real browser by tests/test_ie_idea_text_acceptance.py (skipped where Chromium is
missing); here extract.js is checked by reading its text and by running its status rule in node. Run:
python -m unittest tests.test_ie_short_list_text_acceptance"""

from __future__ import annotations

import re
import shutil
import subprocess
import unittest
from pathlib import Path

import import_ideaexchange as ie
import idea_review as review
from tests.test_idea_database_acceptance import Base, idea

REPO = Path(__file__).resolve().parents[1]
SHORT = "Add a field to the second page."
LONG = "A long text read from the site. " * 12  # over 203 characters
CUT = "A list text that the site cut off after two hundred characters..."
PART = "may be only a part"


class Searches(Base):
    def setUp(self):
        super().setUp()
        self.save([
            idea(1, "Zebra short legacy", SHORT, text_status="full"),
            idea(2, "Zebra short list", SHORT, text_status="list"),
            idea(3, "Zebra cut", CUT, text_status="cut off"),
            idea(4, "Zebra own page", SHORT, text_status="full page"),
            idea(5, "Zebra long legacy", LONG, text_status="full"),
        ])

    def block(self, n):
        code, out = self.cli("ideas", "search", "zebra", "--limit", "10")
        self.assertEqual(code, 0, out)
        parts = re.split(r"\n\n(?=\d+\. )", out)
        return next(p for p in parts if re.match(rf"{n}\. ", p) or f"a0B{n:012}AAA" in p)

    def note(self, n):
        return next(i for i in self.ideas("zebra")["ideas"] if int(i["id"][3:]) == n)


class DoneWhenASearchNeverSaysFullTextForAShortListText(Searches):
    def test_ideas_search_short_legacy_full_text_is_a_part(self):
        b = self.block(1)
        self.assertNotIn("Full text", b)
        self.assertIn("Text from the site's list, may be only a part", b)

    def test_ideas_search_list_status_text_is_a_part(self):
        b = self.block(2)
        self.assertNotIn("Full text", b)
        self.assertIn("Text from the site's list, may be only a part", b)

    def test_ideas_search_cut_off_text_keeps_its_own_note(self):
        b = self.block(3)
        self.assertIn("Text cut off by the site's list", b)
        self.assertNotIn("Full text", b)

    def test_whole_text_refuses_short_full_and_list(self):
        self.assertFalse(ie.whole_text(SHORT, "full"))
        self.assertFalse(ie.whole_text(SHORT, "list"))
        self.assertFalse(ie.whole_text(CUT, "cut off"))
        self.assertFalse(ie.whole_text(LONG, "list"))

    def test_text_note_never_full_for_short_list_text(self):
        for status in ("full", "list"):
            with self.subTest(status=status):
                i = dict(text=SHORT, text_status=status, text_whole=ie.whole_text(SHORT, status),
                         text_shortened=False, text_chars=len(SHORT))
                self.assertEqual(review.text_note(i), "Text from the site's list, may be only a part")

    def test_ppf_search_ie_rows_say_from_the_list_for_a_short_list_text(self):
        records = ie.search(None, self.cfg, "zebra", None)
        bodies = {r["title"]: r["body"] for r in records}
        for title in ("Zebra short legacy", "Zebra short list"):
            with self.subTest(title=title):
                self.assertIn("text: from the list, may be a part", bodies[title])
                self.assertNotIn("text: full", bodies[title])
        self.assertIn("text: cut off", bodies["Zebra cut"])

    def test_json_output_has_no_whole_flag_for_short_list_texts(self):
        for n in (1, 2, 3):
            with self.subTest(n=n):
                self.assertFalse(self.note(n)["text_whole"])


class DoneWhenAnIdeaReadFromItsOwnPageStillSaysFullText(Searches):
    def test_ideas_search_full_page_says_full_text(self):
        self.assertIn("Full text", self.block(4))
        self.assertNotIn(PART, self.block(4))

    def test_ideas_search_long_legacy_full_text_still_says_full_text(self):
        self.assertIn("Full text", self.block(5))

    def test_ppf_search_ie_row_says_text_full_for_full_page(self):
        bodies = {r["title"]: r["body"] for r in ie.search(None, self.cfg, "zebra", None)}
        self.assertIn("text: full", bodies["Zebra own page"])
        self.assertNotIn("from the list", bodies["Zebra own page"])
        self.assertIn("text: full", bodies["Zebra long legacy"])

    def test_whole_text_accepts_full_page_and_long_full(self):
        self.assertTrue(ie.whole_text(SHORT, "full page"))
        self.assertTrue(ie.whole_text(LONG, "full"))

    def test_a_list_text_does_not_replace_a_full_page_text(self):
        row = {"text": LONG, "text_status": "full page"}
        ie.keep_text(row, SHORT, "list")
        self.assertEqual((row["text"], row["text_status"]), (LONG, "full page"))


class DoneWhenTheExtensionStopsMarkingAListTextFull(unittest.TestCase):
    JS = (REPO / "extension" / "extract.js").read_text(encoding="utf-8")

    def test_extension_list_status_rule_never_returns_full(self):
        m = re.search(r"const textStatus = .*", self.JS)
        self.assertIsNotNone(m)
        self.assertNotIn('"full"', m.group(0))
        self.assertIn('"list"', m.group(0))

    @unittest.skipUnless(shutil.which("node"), "node not on this machine")
    def test_extension_list_status_rule_run_in_node(self):
        line = re.search(r"const textStatus = .*", self.JS).group(0)
        script = line + '\nconsole.log(JSON.stringify(["", "Short.", "Cut...", "Cut\\u2026"].map(textStatus)));'
        run = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout.strip(), '["","list","cut off","cut off"]')

    def test_extension_idea_page_is_full_page(self):
        self.assertRegex(self.JS, r'text_status: text \? "full page" : ""')


class DoneWhenTheDocsNoLongerSayAShortListTextIsWhole(unittest.TestCase):
    def read(self, *p):
        return REPO.joinpath(*p).read_text(encoding="utf-8")

    def test_readme_names_the_part_note_and_no_longer_says_full_means_that_is_all(self):
        t = self.read("README.md")
        self.assertIn("may be only a part", t)
        self.assertNotIn("`full` when that is all of it", t)
        self.assertNotIn("(`full` or `cut off`)", t)

    def test_skill_names_the_part_note(self):
        t = self.read("docs", "skill", "references", "salesforce.md")  # moved out of SKILL.md in issue #168
        self.assertIn("may be only a part", t)
        self.assertIn("text: from the list, may be a part", t)

    def test_sources_note_no_longer_says_full_is_whole(self):
        t = self.read("docs", "sources.md")
        self.assertNotIn("(`full` or `cut off`)", t)
        self.assertNotIn("4,885 full.", t)
        self.assertIn("#150", t)

    def test_installed_skill_copy_matches_if_present(self):
        copy = Path.home() / ".claude" / "skills" / "pain-point-finder" / "SKILL.md"
        if not copy.exists():
            self.skipTest("no installed skill copy on this machine")
        self.assertEqual(copy.read_text(encoding="utf-8"), self.read("docs", "skill", "SKILL.md"))


if __name__ == "__main__":
    unittest.main()
