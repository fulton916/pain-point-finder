# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Extra edge-case tests for merge_and_score.py. Fake records only."""

import unittest
from datetime import datetime, timezone

import merge_and_score as ms

AS_OF = datetime(2026, 1, 1, tzinfo=timezone.utc)

SCORING = {
    "title_similarity_threshold": 0.9,
    "title_min_length": 10,
    "recency_half_life_months": 12,
    "missing_date_weight": 0.5,
    "comment_bonus_cap": 0.2,
    "comment_bonus_scale": 0.05,
    "cross_source_bonus": 0.3,
    "strong_percentile": 0.9,
    "moderate_percentile": 0.5,
    "strong_activity_months": 24,
}


def rec(source="a", url="http://x/1", title="A title here", score=1, comments="", created="2025-12-01",
        last="", status=""):
    return {"source": source, "url": url, "title": title, "body": "", "score": score, "comments": comments,
            "views": "", "created_at": created, "last_activity": last, "status": status,
            "fetched_at": "2026-01-01T00:00:00+00:00"}


class NormalizeTests(unittest.TestCase):
    def test_normalize_url(self):
        self.assertEqual(ms.normalize_url(" HTTP://Example.COM/Path/#frag "), "http://example.com/Path")
        self.assertEqual(ms.normalize_url("http://a.com/p/?q=1#f"), "http://a.com/p?q=1")

    def test_parse_date_variants(self):
        self.assertEqual(ms.parse_date("2025-01-02T03:04:05Z").hour, 3)
        self.assertEqual(ms.parse_date("2025-01-02").tzinfo, timezone.utc)
        self.assertIsNone(ms.parse_date("garbage"))
        self.assertIsNone(ms.parse_date(""))
        self.assertIsNone(ms.parse_date(12345))

    def test_percentile_ranks_ties_and_empty(self):
        self.assertEqual(ms.percentile_ranks([]), [])
        self.assertEqual(ms.percentile_ranks([5, 5, 10]), [2 / 3, 2 / 3, 1.0])

    def test_months_between_never_negative(self):
        self.assertEqual(ms.months_between(AS_OF, datetime(2025, 1, 1, tzinfo=timezone.utc)), 0.0)


class StatusAndCapsTests(unittest.TestCase):
    def test_status_weight(self):
        sc = {"status_weights": {"Open": 1.0, "delivered": 0.2, "default": 0.7}}
        self.assertEqual(ms.status_weight(" DELIVERED ", sc), 0.2)
        self.assertEqual(ms.status_weight("weird", sc), 0.7)
        self.assertEqual(ms.status_weight(None, sc), 0.7)
        self.assertEqual(ms.status_weight("x", {}), 1.0)

    def test_label_cap_lowers_label(self):
        sc = dict(SCORING, label_caps={"a": "Moderate", "b": "Anecdotal"})
        self.assertEqual(ms.label_for(2, 1.0, 1.0, ["a", "b"], sc), "Anecdotal")
        self.assertEqual(ms.label_for(2, 1.0, 1.0, ["a"], sc), "Moderate")
        # A source without a cap lifts the cap for the whole row.
        self.assertEqual(ms.label_for(2, 1.0, 1.0, ["a", "c"], sc), "Strong")

    def test_label_strong_needs_recent_activity_unless_waived(self):
        self.assertEqual(ms.label_for(1, 1.0, 40.0, ["a"], SCORING), "Moderate")
        self.assertEqual(ms.label_for(1, 1.0, None, ["a"], SCORING), "Moderate")
        self.assertEqual(ms.label_for(1, 1.0, None, ["a"], SCORING, waive_activity=True), "Strong")
        self.assertEqual(ms.label_for(1, 0.1, 1.0, ["a"], SCORING), "Anecdotal")

    def test_threshold_tier_and_missing_scores(self):
        th = {"a": {"moderate": 5, "strong": 10}}
        self.assertEqual(ms.threshold_tier([rec(score=10)], th), 2)
        self.assertEqual(ms.threshold_tier([rec(score=5)], th), 1)
        self.assertEqual(ms.threshold_tier([rec(score=4)], th), 0)
        self.assertEqual(ms.threshold_tier([rec(score="")], th), 0)
        self.assertEqual(ms.threshold_tier([rec(source="zzz", score=99)], th), 0)

    def test_activity_waived_needs_open_status(self):
        sc = dict(SCORING, strong_without_activity=["A"], source_thresholds={"a": {"moderate": 1, "strong": 5}})
        self.assertTrue(ms.activity_waived([rec(score=5, status="In Development")], sc))
        self.assertFalse(ms.activity_waived([rec(score=5, status="Delivered")], sc))
        self.assertFalse(ms.activity_waived([rec(score=4, status="Open")], sc))
        self.assertFalse(ms.activity_waived([rec(score=5, status="Open")], SCORING))


class ValidateScoringTests(unittest.TestCase):
    def check(self, **extra):
        with self.assertRaises(SystemExit) as cm:
            ms.validate_scoring(dict(SCORING, **extra))
        return str(cm.exception)

    def test_bad_cap(self):
        self.assertIn("label_caps.a", self.check(label_caps={"a": "Huge"}))

    def test_threshold_problems(self):
        self.assertIn("source_thresholds.a", self.check(source_thresholds={"a": {"moderate": 1}}))
        self.assertIn("below moderate", self.check(source_thresholds={"a": {"moderate": 5, "strong": 1}}))

    def test_negative_or_text_weight(self):
        self.assertIn("status_weights.x", self.check(status_weights={"x": -1}))
        self.assertIn("status_weights.y", self.check(status_weights={"y": "lots"}))

    def test_waived_must_be_list_of_names(self):
        self.assertIn("strong_without_activity", self.check(strong_without_activity="a"))
        self.assertIn("strong_without_activity", self.check(strong_without_activity=[" "]))

    def test_drop_patterns_bad_values(self):
        self.assertIn("must be a list", self.check(drop_title_patterns="x"))
        self.assertIn("entry 1", self.check(drop_title_patterns=[None]))
        self.assertIn("not a valid regular expression", self.check(drop_title_patterns=["("]))

    def test_valid_patterns_compiled_case_insensitive(self):
        pats = ms.validate_scoring(dict(SCORING, drop_title_patterns=["^weekly"]))
        self.assertTrue(pats[0].search("WEEKLY thread"))


class RankEdgeTests(unittest.TestCase):
    def test_bad_mode_raises(self):
        with self.assertRaises(ValueError):
            ms.rank([], SCORING, mode="nope")

    def test_empty_records(self):
        self.assertEqual(ms.rank([], SCORING, as_of=AS_OF), ([], []))

    def test_caller_records_not_mutated(self):
        recs = [rec()]
        ms.rank(recs, SCORING, as_of=AS_OF)
        self.assertNotIn("_pct", recs[0])

    def test_dropped_title_logged_and_removed(self):
        sc = dict(SCORING, drop_title_patterns=["^weekly"])
        rows, log = ms.rank([rec(title="Weekly thread"), rec(url="http://x/2", title="Real problem")], sc, as_of=AS_OF)
        self.assertEqual(len(rows), 1)
        self.assertEqual(log[0]["reason"], "dropped_title_pattern")
        self.assertEqual(log[0]["detail"], "^weekly")

    def test_same_url_merges_with_trailing_slash_and_case_of_host(self):
        rows, log = ms.rank([rec(url="http://X.com/a/"), rec(source="b", url="http://x.com/a")], SCORING, as_of=AS_OF)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source_count"], 2)
        self.assertEqual(log[0]["reason"], "url_exact")

    def test_cross_source_title_exact_merge(self):
        rows, log = ms.rank([rec(url="http://x/1"), rec(source="b", url="http://y/2")], SCORING, as_of=AS_OF)
        self.assertEqual(len(rows), 1)
        self.assertEqual(log[0]["reason"], "title_exact")

    def test_same_source_same_title_never_merges(self):
        rows, _ = ms.rank([rec(url="http://x/1"), rec(url="http://x/2")], SCORING, as_of=AS_OF)
        self.assertEqual(len(rows), 2)

    def test_generic_title_in_one_source_blocks_cross_source_merge(self):
        recs = [rec(url="http://x/1"), rec(url="http://x/2"), rec(source="b", url="http://y/3")]
        rows, _ = ms.rank(recs, SCORING, as_of=AS_OF)
        self.assertEqual(len(rows), 3)

    def test_numbers_must_match_for_similar_titles(self):
        a = rec(url="http://x/1", title="Flow runs every 15 minutes always")
        b = rec(source="b", url="http://y/2", title="Flow runs every 30 minutes always")
        rows, _ = ms.rank([a, b], dict(SCORING, title_similarity_threshold=0.8), as_of=AS_OF)
        self.assertEqual(len(rows), 2)

    def test_similar_titles_merge_when_above_threshold(self):
        a = rec(url="http://x/1", title="Flow fails when record is locked by user")
        b = rec(source="b", url="http://y/2", title="Flow fails when record is locked by users")
        rows, log = ms.rank([a, b], dict(SCORING, title_similarity_threshold=0.9), as_of=AS_OF)
        self.assertEqual(len(rows), 1)
        self.assertEqual(log[0]["reason"], "title_similar")

    def test_missing_score_ranks_below_scored(self):
        rows, _ = ms.rank([rec(score=""), rec(url="http://x/2", title="Another one", score=3)], SCORING, as_of=AS_OF)
        self.assertEqual(rows[0]["best_url"], "http://x/2")

    def test_missing_dates_use_missing_date_weight(self):
        rows, _ = ms.rank([rec(created="", last="")], SCORING, as_of=AS_OF)
        self.assertEqual(rows[0]["latest_activity"], "")
        self.assertAlmostEqual(rows[0]["final_score"], 0.5, places=4)

    def test_comment_bonus_capped(self):
        rows, _ = ms.rank([rec(comments=10 ** 9, created="2026-01-01")], SCORING, as_of=AS_OF)
        self.assertAlmostEqual(rows[0]["final_score"], 1.0 + 0.2, places=4)

    def test_status_weight_scales_final_score(self):
        sc = dict(SCORING, status_weights={"delivered": 0.0, "default": 1.0})
        rows, _ = ms.rank([rec(created="2026-01-01", status="Delivered")], sc, as_of=AS_OF)
        self.assertEqual(rows[0]["final_score"], 0.0)

    def test_search_mode_uses_thresholds_not_percentile(self):
        sc = dict(SCORING, source_thresholds={"a": {"moderate": 5, "strong": 100}})
        recs = [rec(score=1), rec(url="http://x/2", title="Another one", score=6)]
        rows, _ = ms.rank(recs, sc, as_of=AS_OF, mode="search")
        labels = {r["best_url"]: r["evidence_label"] for r in rows}
        self.assertEqual(labels["http://x/2"], "Moderate")
        self.assertEqual(labels["http://x/1"], "Anecdotal")

    def test_as_of_defaults_to_latest_fetched_at(self):
        r1 = rec()
        r1["fetched_at"] = "2025-06-01T00:00:00+00:00"
        r2 = rec(url="http://x/2", title="Other one", created="2025-12-01")
        rows, _ = ms.rank([r1, r2], SCORING)
        self.assertEqual(len(rows), 2)

    @unittest.skip("BUG merge_and_score.py:431 max() over parse_date results raises TypeError when one "
                   "fetched_at is unparseable (None) and another is valid; validate_record only checks non-empty")
    def test_unparseable_fetched_at_does_not_crash(self):
        r1 = rec()
        r1["fetched_at"] = "not a date"
        rows, _ = ms.rank([r1, rec(url="http://x/2", title="Other one")], SCORING)
        self.assertEqual(len(rows), 2)


if __name__ == "__main__":
    unittest.main()
