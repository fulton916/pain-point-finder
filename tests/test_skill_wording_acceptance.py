# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.
"""Acceptance tests for issue #77: five plain lines added to the skill, wording only.

Each test is named after the issue's "Done when" line (or "What" point) it checks. The checks look for
the key ideas, case-insensitive, not for exact sentences.
"""

import re
import unittest
from pathlib import Path

from common import ROOT

SKILL = ROOT / "docs" / "skill" / "SKILL.md"
INSTALLED = Path.home() / ".claude" / "skills" / "pain-point-finder" / "SKILL.md"

# Every heading line of docs/skill/SKILL.md at 78efa5b, in order (structure to keep).
BASE_HEADINGS = [
    "# Pain Point Finder: evidence for research questions",
    "## When to use it",
    "### Choosing the intent",
    "## The command",
    "### Writing the words",
    "### Flags",
    "## Reading the compact output",
    "## What people complain about or ask for (complaint, 2 of 2 rows)",
    "## What people use (adoption, 1 of 1 rows)",
    "## The other formats",  # issue #168 moved the markdown and JSON sections to references/output.md
    "## Rules for using what comes back",
    "## What was already asked",
    "## When something goes wrong",
]


OUTPUT = SKILL.parent / "references" / "output.md"


def skill_text() -> str:
    return SKILL.read_text(encoding="utf-8")


QUOTING = (SKILL.parent / "references" / "sources.md").read_text(encoding="utf-8").split(
    "## Quoting each source's rows", 1)[1].split("\n## ", 1)[0]


def lines_matching(*patterns: str, text: str | None = None) -> list[str]:
    """Lines (paragraphs or bullets) that match every pattern, case-insensitive."""
    text = skill_text() if text is None else text
    return [l for l in text.splitlines() if all(re.search(p, l, re.I) for p in patterns)]


def section(heading: str) -> str:
    """The text under one `## `/`### ` heading, up to the next heading of the same or higher level."""
    text = skill_text()
    level = heading.split(" ", 1)[0]
    start = text.index("\n" + heading + "\n")
    rest = text[start + len(heading) + 2:]
    stop = re.search(r"^#{1,%d} " % len(level), rest, re.M)
    return rest[: stop.start()] if stop else rest


class SkillHasEachOfTheFivePoints(unittest.TestCase):
    """Done when: docs/skill/SKILL.md has each of the five points."""

    def test_point1_leave_vs_out_of_the_search_words(self):
        hits = lines_matching(r"\bvs\b", r"hoka", r"brooks")
        self.assertTrue(hits, "no line about leaving 'vs' out (hoka brooks, not hoka vs brooks)")
        line = hits[0]
        self.assertRegex(line, r"(leave|drop|omit|without|not|don't|do not).*\bvs\b|\bvs\b.*\bout\b",
                         "the 'vs' line should say to leave it out")
        self.assertRegex(line, r"hoka brooks", "the line should show the word list without 'vs'")
        self.assertRegex(line, r"hoka vs\.? brooks", "the line should show the form to avoid")
        # It belongs where a caller chooses words.
        self.assertRegex(section("### Writing the words"), r"(?i)hoka vs\.? brooks")

    def test_point2_browser_extension_no_as_use_gh_gd_rd_with_repos_or_subreddits(self):
        hits = lines_matching(r"browser extension|no app store app|without an app store app")
        self.assertTrue(hits, "no line about browser extensions / products without an App Store app")
        self.assertRegex(" ".join(hits), r"(do not|don't|never|avoid|skip|leave out)[^.]*`as`")
        self.assertIn("`references/flags.md`", " ".join(hits))
        # The full line moved to references/flags.md in issue #169; SKILL.md keeps "do not use `as`" and the pointer.
        full = lines_matching(r"browser extension|no app store app|without an app store app", r"--sources",
                              text=(SKILL.parent / "references" / "flags.md").read_text(encoding="utf-8"))
        self.assertTrue(full, "references/flags.md has no full line about products without an App Store app")
        line = " ".join(full)
        self.assertRegex(line, r"(do not|don't|never|avoid|skip|leave out)[^.]*`as`",
                         "the line should say not to use `as`")
        self.assertRegex(line, r"--sources\s+gh,gd,rd", "the line should pass --sources gh,gd,rd")
        self.assertIn("--repos", line)
        self.assertIn("--subreddits", line)
        # It sits before the flags table, where sources are chosen (in "When to use it" / "The command").
        idx_line = skill_text().index(hits[0])
        self.assertLess(idx_line, skill_text().index("\n### Flags\n"),
                        "the browser-extension line should come before the caller reaches the flags table")

    def test_point3_very_high_youtube_likes_read_as_unverified_promotional(self):
        # The per-source quoting rules moved to references/sources.md in issue #169; SKILL.md says when to read them.
        self.assertRegex(skill_text(), r"Read \"Quoting each source's rows\" in `references/sources\.md` before you quote one")
        hits = lines_matching(r"youtube", r"unverified|not verified|verify|suspect|caution", text=QUOTING)
        hits = [l for l in hits if re.search(r"promot|advert|spam|self-promo", l, re.I)]
        self.assertTrue(hits, "no line saying very high YouTube likes are unverified because promotional "
                              "comments can rank at the top")
        self.assertRegex(" ".join(hits), r"(?i)high|top|many|large")

    def test_point4_reddit_counts_change_when_window_cut_short_compare_only_full_runs(self):
        self.assertRegex(skill_text(), r"(?i)or compare two runs' Reddit counts")
        hits = lines_matching(r"reddit", r"compare", text=QUOTING)  # moved to references/sources.md in issue #169
        hits = [l for l in hits if re.search(r"partial|cut[s]? .*short|short", l, re.I)]
        self.assertTrue(hits, "no line saying Reddit counts change when the archive cuts a window short")
        line = " ".join(hits)
        self.assertRegex(line, r"(?i)header", "the line should point at the header note")
        self.assertRegex(line, r"(?i)neither|both|only when|only between|full run",
                         "the line should say to compare runs only when neither was partial")
        self.assertRegex(line, r"(?i)differ|change|vary", "the line should say the counts can change")

    def test_point5_trend_github_outside_window_is_mostly_issues_created_before(self):
        # The trend lines moved to references/output.md in issue #168; SKILL.md says when to read them.
        self.assertRegex(skill_text(), r"With `--trend`, read [^\n]*`references/output\.md`")
        output = OUTPUT.read_text(encoding="utf-8").split("### Trend lines in short", 1)[1]
        hits = lines_matching(r"outside the window", r"github|`gh`", text=output)
        self.assertTrue(hits, "no line about the GitHub issues trend line's 'outside the window' count")
        line = " ".join(hits)
        self.assertRegex(line, r"(?i)created before|before the window|older", "it should say they were "
                                                                              "created before the window")
        self.assertRegex(line, r"(?i)active|activity", "it should say they are still active inside the window")
        # It should be near the --trend explanation.
        trend_idx = output.index("With `--trend`")
        self.assertLess(abs(output.index(hits[0]) - trend_idx), 1500,
                        "the trend line note should sit next to the --trend explanation")


class StructureKept(unittest.TestCase):
    """What: keep the skill's structure; add lines, don't rewrite sections."""

    def test_every_existing_heading_still_present_in_order(self):
        # A subsequence check, so a later issue may add a heading without breaking this test.
        headings = iter(l for l in skill_text().splitlines() if re.match(r"#{1,6} ", l))
        missing = [h for h in BASE_HEADINGS if h not in headings]
        self.assertEqual(missing, [], "headings of the skill were removed, renamed or reordered")

    def test_frontmatter_kept(self):
        self.assertTrue(skill_text().startswith("---\nname: pain-point-finder\n"))


class InstalledCopyIdentical(unittest.TestCase):
    """Done when: ~/.claude/skills/pain-point-finder/SKILL.md is byte-identical to docs/skill/SKILL.md."""

    @unittest.skipUnless(INSTALLED.exists(), "installed skill copy not present on this machine (CI has none)")
    def test_installed_copy_is_byte_identical(self):
        self.assertEqual(INSTALLED.read_bytes(), SKILL.read_bytes(),
                         "docs/skill/SKILL.md and the ~/.claude/skills copy differ")


if __name__ == "__main__":
    unittest.main()
