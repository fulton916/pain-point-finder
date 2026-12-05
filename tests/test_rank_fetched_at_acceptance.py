# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #56: rank() must not crash when a record's fetched_at cannot be parsed.
Unparseable values are ignored when picking the reference time; when none parse, the reference is now.
Fake records only, no network."""

import unittest
from datetime import datetime, timezone
from unittest import mock

import merge_and_score as ms

SCORING = {
    "title_similarity_threshold": 0.95,
    "title_min_length": 25,
    "recency_half_life_months": 12,
    "missing_date_weight": 0.5,
    "comment_bonus_cap": 0.2,
    "comment_bonus_scale": 0.05,
    "cross_source_bonus": 0.3,
    "strong_percentile": 0.9,
    "moderate_percentile": 0.5,
    "strong_activity_months": 24,
    "source_thresholds": {"a": {"moderate": 5, "strong": 50}},
}

EARLY = "2025-06-01T00:00:00+00:00"
LATEST = "2026-03-01T00:00:00+00:00"
BAD_VALUES = ["not a date", "2099-13-45", "yesterday", None, 12345]


def rec(url, title, fetched_at, source="a", score=10, last="2025-01-01"):
    return {"source": source, "url": url, "title": title, "body": "", "score": score, "comments": "",
            "views": "", "created_at": last, "last_activity": last, "status": "", "fetched_at": fetched_at}


def capture_as_of(records, mode):
    """Run rank() and return (rows, the reference time it handed to score_group)."""
    seen = []
    real = ms.score_group

    def spy(g, scoring, as_of, mode="sweep"):
        seen.append(as_of)
        return real(g, scoring, as_of, mode)

    with mock.patch.object(ms, "score_group", side_effect=spy):
        rows, _ = ms.rank(records, SCORING, mode=mode)
    return rows, seen


class FormerlySkippedTestRuns(unittest.TestCase):
    """Done when: test_unparseable_fetched_at_does_not_crash runs (skip removed) and passes."""

    def test_formerly_skipped_test_has_no_skip_and_passes(self):
        from tests import test_merge_and_score_extra as extra
        cls = next(c for c in vars(extra).values()
                   if isinstance(c, type) and hasattr(c, "test_unparseable_fetched_at_does_not_crash"))
        method = getattr(cls, "test_unparseable_fetched_at_does_not_crash")
        self.assertFalse(getattr(method, "__unittest_skip__", False), "the test is still marked skip")
        self.assertFalse(getattr(cls, "__unittest_skip__", False), "the test's class is marked skip")
        result = unittest.TestResult()
        unittest.defaultTestLoader.loadTestsFromName("test_unparseable_fetched_at_does_not_crash", cls).run(result)
        self.assertEqual(result.testsRun, 1)
        self.assertEqual(result.skipped, [])
        self.assertEqual(result.errors, [])
        self.assertEqual(result.failures, [])


class OneBadAmongGood(unittest.TestCase):
    """Fix: one bad fetched_at among good ones; the latest good one is the reference time."""

    def _check(self, mode):
        for bad in BAD_VALUES:
            with self.subTest(mode=mode, bad=bad):
                records = [
                    rec("http://x/1", "First distinct problem title", EARLY),
                    rec("http://x/2", "Second distinct problem title", bad),
                    rec("http://x/3", "Third distinct problem title", LATEST),
                ]
                rows, seen = capture_as_of(records, mode)
                self.assertEqual(len(rows), 3)
                self.assertTrue(seen)
                expected = datetime(2026, 3, 1, tzinfo=timezone.utc)
                for as_of in seen:
                    self.assertEqual(as_of, expected)

    def test_search_mode_uses_latest_good_fetched_at(self):
        self._check("search")

    def test_sweep_mode_uses_latest_good_fetched_at(self):
        self._check("sweep")

    def test_bad_value_first_in_list(self):
        # max() order matters for the old crash: put the bad one first and last too.
        for mode in ("search", "sweep"):
            for order in (["bad", "good"], ["good", "bad"]):
                with self.subTest(mode=mode, order=order):
                    vals = {"bad": "garbage", "good": LATEST}
                    records = [rec(f"http://x/{i}", f"Distinct problem title number {i}", vals[k])
                               for i, k in enumerate(order)]
                    rows, seen = capture_as_of(records, mode)
                    self.assertEqual(len(rows), 2)
                    self.assertEqual(set(seen), {datetime(2026, 3, 1, tzinfo=timezone.utc)})

    def test_recency_measured_from_latest_good_fetched_at(self):
        # Last activity exactly 12 months (one half-life) before the reference: final score = pct * 0.5.
        # One record alone has percentile 1.0, so final_score is 0.5 only if the reference is LATEST.
        ref = datetime(2026, 3, 1, tzinfo=timezone.utc)
        last = datetime.fromtimestamp(ref.timestamp() - 12 * 86400 * 30.4375, tz=timezone.utc).isoformat()
        for mode in ("search", "sweep"):
            with self.subTest(mode=mode):
                records = [rec("http://x/1", "Only problem title in this source", LATEST, last=last),
                           rec("http://x/2", "Different source problem title", "nope", source="b", last=last)]
                rows, _ = ms.rank(records, SCORING, mode=mode)
                for r in rows:
                    self.assertAlmostEqual(r["final_score"], 0.5, places=3)


class AllBadFallsBackToNow(unittest.TestCase):
    """Fix: when no fetched_at parses, the reference time is now."""

    def _check(self, mode):
        records = [rec(f"http://x/{i}", f"Distinct problem title number {i}", bad)
                   for i, bad in enumerate(BAD_VALUES)]
        before = datetime.now(timezone.utc)
        rows, seen = capture_as_of(records, mode)
        after = datetime.now(timezone.utc)
        self.assertEqual(len(rows), len(BAD_VALUES))
        self.assertTrue(seen)
        for as_of in seen:
            self.assertIsNotNone(as_of.tzinfo)
            self.assertTrue(before <= as_of <= after, f"{as_of} not between {before} and {after}")

    def test_search_mode_all_bad_uses_now(self):
        self._check("search")

    def test_sweep_mode_all_bad_uses_now(self):
        self._check("sweep")


class ExplicitAsOfUnchanged(unittest.TestCase):
    """Regression guard: an explicit as_of still wins over fetched_at, bad or good."""

    def test_explicit_as_of_is_used(self):
        given = datetime(2020, 1, 1, tzinfo=timezone.utc)
        seen = []
        real = ms.score_group
        with mock.patch.object(ms, "score_group", side_effect=lambda g, s, a, m="sweep": (seen.append(a), real(g, s, a, m))[1]):
            ms.rank([rec("http://x/1", "Some distinct problem title", "bad")], SCORING, as_of=given, mode="search")
        self.assertEqual(seen, [given])


if __name__ == "__main__":
    unittest.main()
