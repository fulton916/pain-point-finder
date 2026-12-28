# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #157: the wait for a late reply on an IdeaExchange idea page is 1.5 seconds.

One class per "Done when" line. No network, no Chrome: the page and the clock are fakes.
"""
import os
import re
import statistics
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import collect_ideaexchange as collector
import idea_review as review
import import_ideaexchange as ie
from common import ROOT
from tests import test_idea_pull as pulls

SKIP_DIRS = {".venv", ".claude", ".git", "__pycache__", "node_modules"}
URL = pulls.card(1)["url"]
FULL = dict(url=URL, text="All of it.", votes="97", status="Open", substatus="Submitted", release="",
            merged_into="", update_text="")
MEASUREMENT = ROOT / "docs" / "measurements" / "ideaexchange-idea-pages-2026-12-24.md"


def text_of(name):
    return (ROOT / name).read_text(encoding="utf-8")


class Page:
    """A fake idea page on a fake clock. `shows` is a list of (seconds after the load, idea)."""

    def __init__(self, shows):
        self.shows, self.now, self.loaded, self.waits, self.url = shows, 100.0, None, [], URL

    def wait_for_timeout(self, ms):
        self.waits.append((ms, self.loaded is not None))
        self.now += ms / 1000

    def goto(self, url, wait_until=None):
        self.loaded = self.now
        return SimpleNamespace(status=200, ok=True)

    def evaluate(self, script):
        if script != collector.READ_IDEA:
            return None  # the parser being added
        age = self.now - self.loaded + 1e-9
        return {"idea": dict([idea for at, idea in self.shows if at <= age][-1]), "blocked": False}

    def read(self):
        clock = SimpleNamespace(monotonic=lambda: self.now, time=lambda: self.now, time_ns=lambda: int(self.now * 1e9))
        with patch.object(collector, "time", clock), patch.object(collector._run, "refused", ""):
            idea = collector.read_idea(self, URL)
        return idea, self.now - self.loaded


class Line1NoReplyIsTakenAfterOneAndAHalfSeconds(unittest.TestCase):
    def test_line1_a_page_with_text_votes_and_no_reply_is_taken_after_1_5_seconds(self):
        idea, took = Page([(0, FULL)]).read()
        self.assertEqual(idea, FULL)
        self.assertGreaterEqual(took, 1.5 - 1e-6)
        self.assertLess(took, 1.5 + 0.4)  # the page is checked every 0.4 seconds

    def test_line1_the_wait_counts_from_the_last_change_and_a_reply_in_time_is_kept(self):
        replied = {**FULL, "update_text": "We are on it."}
        idea, took = Page([(0, FULL), (1.2, replied)]).read()
        self.assertEqual(idea, replied)
        self.assertGreaterEqual(took, 1.2 + 1.5 - 1e-6)


class Line2APageThatLacksSomethingWaitsFiveSeconds(unittest.TestCase):
    def test_line2_missing_text_votes_merge_link_or_release_waits_5_seconds(self):
        for name, change in (("text", {"text": ""}), ("votes", {"votes": ""}),
                             ("merged link", {"substatus": "Merged"}), ("release", {"status": "Delivered"})):
            for reply in ("", "Yes."):
                with self.subTest(missing=name, reply=reply):
                    shown = {**FULL, **change, "update_text": reply}
                    idea, took = Page([(0, shown)]).read()
                    self.assertEqual(idea, shown)
                    self.assertGreaterEqual(took, 5 - 1e-6)
                    self.assertLess(took, 5.4)


class Line3ThePauseBeforeEachPageStays(unittest.TestCase):
    def test_line3_the_pause_before_each_idea_page_is_3_seconds(self):
        page = Page([(0, FULL)])
        page.read()
        page.read()
        self.assertEqual([ms for ms, loaded in page.waits if not loaded], [3000])
        self.assertEqual(page.waits.count((3000, True)), 1)  # the second page's pause, after the first load


class Line4ReadPrintsSevenSecondsAnIdea(pulls.Pull):
    def test_line4_ideas_read_estimates_7_seconds_an_idea(self):
        ie.save_rows(self.db, ie.merge_rows([], [pulls.card(n) for n in range(1, 7)])[0])
        for limit, seconds in (("1", 7), ("3", 21)):
            with self.subTest(limit=limit):
                code, out = self.run_on(pulls.Site([]), "read", "agents", "--limit", limit)
                self.assertEqual(code, 0)
                self.assertIn(f"most votes first, about {seconds} seconds.", out)
        self.assertEqual(review.SECONDS_PER_IDEA, 7)


for _name in [n for n in vars(pulls.Pull) if n.startswith("test_")]:
    setattr(Line4ReadPrintsSevenSecondsAnIdea, _name, None)  # the inherited pull tests run in their own file


class Line5DocsGiveTheNewFigures(unittest.TestCase):
    def test_line5_the_docs_give_the_new_wait_and_estimate(self):
        readme, sources, skill = text_of("README.md"), text_of("docs/sources.md"), text_of("docs/skill/references/salesforce.md")
        self.assertIn("about 7 seconds", readme)
        self.assertIn("from 3 seconds to 1.5", readme)
        self.assertIn("stayed the same for 1.5 seconds, with or without a reply", sources)
        self.assertIn("7 seconds an idea", sources)
        self.assertIn("about 7 seconds an idea", skill)

    def test_line5_no_file_still_gives_the_old_figures(self):
        old = re.compile(r"\b(?:11|eleven)[ -](?:s|sec|seconds?)\s+(?:an|a|per|each)\s+(?:idea|page)"
                         r"|SECONDS_PER_IDEA\s*=\s*11\b|REPLY_WAIT\s*=\s*3\b"
                         r"|\b3\s+(?:seconds\s+)?(?:while|when)\s+it\s+shows\s+no\s+reply"
                         r"|\bup\s+to\s+3\s+(?:more\s+)?(?:seconds\s+)?(?:to\s+wait\s+)?for\s+a\s+(?:late\s+)?reply", re.I)
        found, read = [], 0
        for folder, dirs, files in os.walk(ROOT):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for file in files:
                path = Path(folder, file)
                name = path.relative_to(ROOT).as_posix()
                if path.suffix not in (".py", ".md", ".js") or name in ("extension/extract.js",
                                                                        "tests/test_reply_wait_acceptance.py"):
                    continue
                read += 1
                found += [f"{name}: {m.group(0)}" for m in old.finditer(path.read_text(encoding="utf-8"))]
        self.assertGreater(read, 50)
        self.assertEqual(found, [])

    def test_line5_the_extension_keeps_its_own_wait(self):
        self.assertIn("(row.update_text ? 1000 : 3000)", text_of("extension/extract.js"))


class Line6TheTimingTestIsKept(unittest.TestCase):
    def test_line6_the_measurement_has_its_method_numbers_and_limits(self):
        doc = MEASUREMENT.read_text(encoding="utf-8")
        for part in ("## Result", "## Method", "## Summary", "## Each page", "## Limits", "20 of 20 pages"):
            self.assertIn(part, doc)

    def test_line6_the_numbers_agree_with_the_table(self):
        doc = MEASUREMENT.read_text(encoding="utf-8")
        rows = [[c.strip() for c in line.strip("|").split("|")] for line in doc.splitlines()
                if re.match(r"\| \d+ \|", line)]
        self.assertEqual([int(r[0]) for r in rows], list(range(1, 21)))
        replies = [float(r[6]) for r in rows if r[6] != "-"]
        self.assertEqual((len(replies), min(replies), max(replies)), (10, 0.1, 0.5))
        self.assertAlmostEqual(statistics.median(float(r[10]) for r in rows), 7.4, delta=0.051)
        for with_reply, stated in ((True, 6.2), (False, 7.5)):
            self.assertAlmostEqual(statistics.median(float(r[10]) for r in rows if (r[6] != "-") == with_reply),
                                   stated, delta=0.051)


class Line7TheInstalledSkillMatches(unittest.TestCase):
    def test_line7_docs_skill_and_the_installed_copy_are_identical(self):
        installed = Path.home() / ".claude" / "skills" / "pain-point-finder"
        if not installed.is_dir():
            self.skipTest("the skill is not installed on this machine")
        source = ROOT / "docs" / "skill"

        def files(root):
            return {p.relative_to(root).as_posix(): p.read_bytes().replace(b"\r\n", b"\n")
                    for p in root.rglob("*") if p.is_file()}

        mine, theirs = files(source), files(installed)
        self.assertEqual(sorted(mine), sorted(theirs))
        self.assertEqual([n for n in mine if mine[n] != theirs[n]], [])


if __name__ == "__main__":
    unittest.main()
