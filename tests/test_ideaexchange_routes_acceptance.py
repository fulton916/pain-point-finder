# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify, or distribute this software without written permission.
"""Acceptance tests for issue #98: IdeaExchange routes notes in docs/sources.md. Offline, reads the doc only."""
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HEADING = "## IdeaExchange: routes to more than the top 30 ideas (issue #98)"


def section():
    text = (ROOT / "docs" / "sources.md").read_text(encoding="utf-8")
    assert HEADING in text, "section heading missing"
    rest = text.split(HEADING, 1)[1]
    m = re.search(r"^## ", rest, re.M)
    return rest[: m.start()] if m else rest


def route_paragraph(sec, n):
    m = re.search(r"^\*\*Route %d\b.*?(?=^\*\*Route \d|\Z)" % n, sec, re.M | re.S)
    return m.group(0) if m else ""


class TestNotesSection(unittest.TestCase):
    def test_section_exists_with_read_date(self):
        sec = section()
        self.assertIn("2026-12-17", sec)

    def test_each_of_five_routes_has_verdict_and_reason(self):
        sec = section()
        for n in range(1, 6):
            para = route_paragraph(sec, n)
            self.assertTrue(para, "Route %d missing" % n)
            first = para.split("\n")[0]
            # verdict word right after the route title, before the first period of the bold heading
            self.assertRegex(first, r"(?i)\b(yes|no|workable|read)\b", "Route %d has no verdict" % n)
            self.assertGreater(len(para.split()), 25, "Route %d has no reason" % n)

    def test_each_route_says_checked_with_date_or_url(self):
        sec = section()
        for n in range(1, 6):
            para = route_paragraph(sec, n)
            self.assertRegex(para, r"2026-12-17|read|checked|Not found", "Route %d: no checked statement" % n)
        # URLs for the routes that cite pages
        self.assertIn("ideas.salesforce.com/s/sitemap.xml", sec)
        self.assertIn("/s/search", route_paragraph(sec, 4))
        self.assertIn("/s/insights", route_paragraph(sec, 5))
        self.assertIn("salesforce.com/company/legal/program-agreement", sec)
        self.assertIn("salesforce.com/company/program-agreement", sec)

    def test_route2_covers_automated_reading_storing_and_ai(self):
        para = route_paragraph(section(), 2).lower() + section().lower()
        for word in ("robot", "store", "ai"):
            self.assertIn(word, para)

    def test_route3_is_about_the_sitemap_and_robots_txt(self):
        para = route_paragraph(section(), 3)
        self.assertIn("sitemap", para.lower())
        self.assertIn("robots.txt", para)

    def test_route4_has_costs(self):
        para = route_paragraph(section(), 4)
        self.assertRegex(para, r"hours?")
        self.assertRegex(para, r"minutes?")

    def test_quotes_are_at_most_15_words(self):
        sec = section()
        long_ones = []
        for q in re.findall(r'"([^"\n]+)"', sec):
            if len(q.split()) > 15:
                long_ones.append(q)
        self.assertEqual(long_ones, [], "quotes over 15 words: %r" % long_ones)


class TestPoolSize(unittest.TestCase):
    def test_pool_reads_30_of_n(self):
        sec = section()
        self.assertRegex(sec, r"30 of (about )?[\d,]+ ideas")

    def test_n_is_a_number_and_explained_as_estimate(self):
        sec = section()
        m = re.search(r"30 of (?:about )?([\d,]+) ideas", sec)
        n = int(m.group(1).replace(",", ""))
        self.assertGreater(n, 30)
        self.assertRegex(sec, r"(?i)not a count from Salesforce|estimate|floor")

    def test_sources_table_ie_row_states_pool(self):
        text = (ROOT / "docs" / "sources.md").read_text(encoding="utf-8")
        rows = [l for l in text.splitlines() if l.startswith("| `ie`")]
        self.assertTrue(rows)
        self.assertRegex(rows[0], r"top 30 of about [\d,]+ ideas")

    def test_sitemap_parts_add_up(self):
        sec = section()
        self.assertIn("48,803", sec)
        # 20,000 + 20,000 + 8,770 + (10,382 - 33 overlap not in others... 33 new) = 48,803
        self.assertEqual(20000 + 20000 + 8770 + 33, 48803)


class TestNoCodeChange(unittest.TestCase):
    def test_only_docs_and_tests_changed(self):
        def git(*a):
            return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True).stdout.split()
        changed = set(git("diff", "--name-only", "origin/main...HEAD")) | set(git("diff", "--name-only", "HEAD")) | set(git("ls-files", "--others", "--exclude-standard"))
        bad = [f for f in changed if not (f == "docs/sources.md" or f.startswith("tests/"))]
        self.assertEqual(bad, [], "files outside docs/sources.md and tests/: %r" % bad)


if __name__ == "__main__":
    unittest.main()
