# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.
"""Acceptance tests for issue #106: skill looks up IdeaExchange ideas by web search. Offline, reads docs only."""
import csv
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HEADING = "# Salesforce questions: look the ideas up too"  # in references/salesforce.md since issue #168


def flat(text):
    return re.sub(r"\s+", " ", text).lower()


def skill_text():
    return (ROOT / "docs" / "skill" / "references" / "salesforce.md").read_text(encoding="utf-8")


def skill_section():
    text = skill_text()
    start = text.index(HEADING)
    m = re.search(r"^## ", text[start + len(HEADING):], re.M)
    end = start + len(HEADING) + m.start() if m else len(text)
    return text[start:end]


def route_section():
    text = (ROOT / "docs" / "sources.md").read_text(encoding="utf-8")
    start = text.index("Route 7")
    nxt = text.find("\n**", start + 5)
    return text[start:nxt if nxt != -1 else len(text)]


class TestSkillStep(unittest.TestCase):
    def test_salesforce_question_also_runs_web_search_limited_to_domain_with_2_wordings(self):
        s = flat(skill_section())
        for fact in ("every question about salesforce", "web search", "ideas.salesforce.com",
                     "at least 2 wordings", "ie"):
            self.assertIn(fact, s)

    def test_ideas_listed_apart_with_link_and_votes_not_checked(self):
        s = flat(skill_section())
        for fact in ("apart from the ranked rows", "votes not checked", "https://ideas.salesforce.com/s/idea/"):
            self.assertIn(fact, s)

    def test_never_an_evidence_label(self):
        s = flat(skill_section())
        self.assertIn("never give these ideas an evidence label", s)
        for label in ("strong", "moderate", "anecdotal"):
            self.assertIn(label, s)

    def test_csv_votes_shown_when_idea_in_csv(self):
        s = flat(skill_section())
        self.assertIn("the csv's votes", s)
        self.assertIn("select-string", s)

    def test_example_ids_and_votes_match_the_real_csv(self):
        with open(ROOT / "data" / "ideaexchange.csv", newline="", encoding="utf-8") as f:
            rows = {r["url"].rsplit("/", 1)[-1]: r for r in csv.DictReader(f)}
        row = rows["a0B8W00000Gdn8WUAR"]
        self.assertEqual(row["votes"], "9608")
        self.assertIn("9,608 votes", skill_section())
        self.assertIn("a0B8W00000GdlpwUAB", rows)

    def test_never_open_idea_pages_to_read_points(self):
        s = flat(skill_section())
        self.assertIn("do not open an idea page", s)
        self.assertIn("points", s)

    def test_missing_or_empty_search_is_said_in_the_answer(self):
        s = flat(skill_section())
        self.assertIn("no web search tool", s)
        self.assertIn("not available in this session", s)
        self.assertIn("no matching idea", s)

    def test_no_contradiction_with_a_second_source_or_fetch_instruction(self):
        s = flat(skill_section())
        self.assertIn("never count them as a second source", s)
        # nothing in the step tells Claude to fetch or open an idea page
        self.assertNotRegex(s, r"(?<!not )(?<!never )(web ?fetch|open) the idea page")


class TestSourcesDoc(unittest.TestCase):
    def test_route_limits_and_date(self):
        s = flat(route_section())
        for fact in ("2026-12-20", "ideas.salesforce.com", "no points, votes or status",
                     "at most 10 links", "unknown", "only inside a claude session", "python ppf.py"):
            self.assertIn(fact, s)


if __name__ == "__main__":
    unittest.main()
