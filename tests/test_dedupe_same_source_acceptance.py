# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #44: title dedupe must not merge different posts from the same source.

Each test is named after the issue's "Done when" line it checks. No network.
"""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import merge_and_score as ms  # noqa: E402
from common import make_record  # noqa: E402

SCORING = {
    "recency_half_life_months": 12,
    "missing_date_weight": 0.5,
    "comment_bonus_scale": 0.02,
    "comment_bonus_cap": 0.10,
    "cross_source_bonus": 0.25,
    "title_similarity_threshold": 0.95,
    "title_min_length": 25,
    "strong_percentile": 0.90,
    "moderate_percentile": 0.75,
    "strong_activity_months": 24,
    "label_caps": {"hackernews": "Moderate"},
    "source_thresholds": {
        "github": {"moderate": 5, "strong": 20},
        "github_discussions": {"moderate": 5, "strong": 20},
        "hackernews": {"moderate": 50, "strong": 150},
    },
    "status_weights": {"default": 1.0, "closed": 0.5, "Delivered": 0.25},
    "drop_title_patterns": ["^Show HN:"],
}
AS_OF = datetime(2026, 11, 24, tzinfo=timezone.utc)
MODES = ("sweep", "search")


def rec(source, url, title, score=1):
    return make_record(
        source=source, url=url, title=title, score=score, comments="", status="",
        created_at="2026-06-01T00:00:00+00:00", last_activity="", fetched_at="2026-11-24T00:00:00+00:00",
    )


def dark_mode(n=25):
    return [rec("github_discussions", f"https://github.com/owner{i}/repo{i}/discussions/{i}", "Dark mode", i)
            for i in range(1, n + 1)]


class DoneWhenDarkModeReproTests(unittest.TestCase):
    """Done when: the reproduce command reports far fewer merges, and the distinct "Dark mode"
    discussions from different repos appear as separate rows. The live command is not run here;
    this is the offline equivalent with 25 mocked discussions."""

    def test_distinct_dark_mode_discussions_from_25_repos_stay_separate(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                rows, log = ms.rank(dark_mode(), SCORING, AS_OF, mode=mode)
                self.assertEqual(len(rows), 25)
                self.assertEqual(len({r["best_url"] for r in rows}), 25)
                self.assertEqual([m for m in log if m["reason"].startswith("title")], [])
                self.assertTrue(all(r["source_count"] == 1 for r in rows))


class DoneWhenUrlAndCrossSourceStillMergeTests(unittest.TestCase):
    """Done when: exact URL duplicates and cross-source title matches still merge."""

    def test_exact_url_duplicates_same_source_still_merge(self):
        a = rec("github_discussions", "https://github.com/o/r/discussions/1", "Dark mode", 3)
        b = rec("github_discussions", "https://github.com/o/r/discussions/1#top", "Dark mode please", 9)
        for mode in MODES:
            with self.subTest(mode=mode):
                rows, log = ms.rank([a, b], SCORING, AS_OF, mode=mode)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["raw_score"], 9)
                self.assertEqual(len(log), 1)

    def test_exact_url_duplicates_across_sources_still_merge(self):
        a = rec("github", "https://github.com/o/r/issues/5", "Export fails on large reports", 4)
        b = rec("hackernews", "https://github.com/o/r/issues/5", "Ask HN: export bug", 80)
        rows, log = ms.rank([a, b], SCORING, AS_OF)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source_count"], 2)
        self.assertEqual(len(log), 1)

    def test_cross_source_exact_title_still_merges_with_bonus_and_log(self):
        a = rec("github", "https://github.com/o/r/issues/1", "Dark mode", 4)
        b = rec("hackernews", "https://news.ycombinator.com/item?id=1", "Dark mode!", 80)
        for mode in MODES:
            with self.subTest(mode=mode):
                rows, log = ms.rank([a, b], SCORING, AS_OF, mode=mode)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["source_count"], 2)
                self.assertEqual(rows[0]["sources"], "github;hackernews")
                self.assertEqual(rows[0]["evidence_label"], "Strong")
                self.assertEqual([m["reason"] for m in log], ["title_exact"])

    def test_cross_source_similar_title_still_merges(self):
        a = rec("github", "https://github.com/o/r/issues/1", "Flow builder crashes when saving large flows", 4)
        b = rec("hackernews", "https://news.ycombinator.com/item?id=2", "Flow builder crashes when saving large flow", 80)
        rows, log = ms.rank([a, b], SCORING, AS_OF)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source_count"], 2)
        self.assertEqual([m["reason"] for m in log], ["title_similar"])

    def test_same_title_in_two_repos_and_one_other_source(self):
        """Two same-source posts stay apart; the other source's copy joins one of them, not both."""
        recs = [
            rec("github_discussions", "https://github.com/a/x/discussions/1", "Dark mode", 3),
            rec("github_discussions", "https://github.com/b/y/discussions/2", "Dark mode", 7),
            rec("hackernews", "https://news.ycombinator.com/item?id=3", "Dark mode", 60),
        ]
        rows, log = ms.rank(recs, SCORING, AS_OF)
        self.assertEqual(len(rows), 2)
        self.assertEqual(sorted(r["source_count"] for r in rows), [1, 2])
        self.assertEqual(len(log), 1)
        self.assertEqual(log[0]["merged_source"] if log[0]["kept_source"] == "github_discussions"
                         else log[0]["kept_source"], "hackernews")


class DoneWhenUnitTestSameSourceDifferentRepoTests(unittest.TestCase):
    """Done when: a unit test: two same-source records with the same title and different repo URLs
    are not merged."""

    def test_two_same_source_same_title_different_repo_urls_not_merged(self):
        a = rec("github_discussions", "https://github.com/alpha/app/discussions/10", "Dark mode", 5)
        b = rec("github_discussions", "https://github.com/beta/tool/discussions/10", "Dark mode", 2)
        for mode in MODES:
            with self.subTest(mode=mode):
                rows, log = ms.rank([a, b], SCORING, AS_OF, mode=mode)
                self.assertEqual(len(rows), 2)
                self.assertEqual({r["best_url"] for r in rows}, {a["url"], b["url"]})
                self.assertEqual(log, [])

    def test_dedupe_directly_keeps_two_groups(self):
        a = rec("github", "https://github.com/alpha/app/issues/1", "Dark mode", 5)
        b = rec("github", "https://github.com/beta/tool/issues/1", "Dark mode", 2)
        log: list[dict] = []
        groups = ms.dedupe([a, b], SCORING, log)
        self.assertEqual(len(groups), 2)
        self.assertEqual(log, [])

    def test_same_source_similar_long_titles_not_merged(self):
        a = rec("github", "https://github.com/alpha/app/issues/1", "Add a dark mode option to the settings page", 5)
        b = rec("github", "https://github.com/beta/tool/issues/1", "Add a dark mode option to the settings pages", 2)
        rows, log = ms.rank([a, b], SCORING, AS_OF)
        self.assertEqual(len(rows), 2)
        self.assertEqual(log, [])


if __name__ == "__main__":
    unittest.main()
