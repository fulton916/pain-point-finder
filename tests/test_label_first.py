# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Unit tests for issue #66: label-first order and comment tiers in search mode.
Run:  python -m unittest tests.test_label_first -v"""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import merge_and_score as ms  # noqa: E402
from tests.test_merge_and_score import AS_OF, SCORING, rec  # noqa: E402

S = copy.deepcopy(SCORING)
S["label_caps"] = {"hackernews": "Moderate", "reddit": "Moderate", "bluesky": "Moderate"}
S["source_thresholds"].update({"reddit": {"moderate": 10, "strong": 50}, "bluesky": {"moderate": 10, "strong": 50}})
S["comment_thresholds"] = {"reddit": {"moderate": 20, "strong": 100}, "hackernews": {"moderate": 50, "strong": 150}}


def rd(i, score, comments):
    return rec("reddit", f"https://www.reddit.com/r/x/comments/{i}", f"Reddit post number {i}", score, comments=comments)


class CommentTierTests(unittest.TestCase):
    def label(self, records, scoring=S):
        rows, _ = ms.rank(records, scoring, as_of=AS_OF, mode="search")
        return {r["best_url"]: r["evidence_label"] for r in rows}

    def test_comment_tier_raises_low_score_row(self):
        labels = self.label([rd(1, 2, 25), rd(2, 2, 19)])
        self.assertEqual(labels["https://www.reddit.com/r/x/comments/1"], "Moderate")
        self.assertEqual(labels["https://www.reddit.com/r/x/comments/2"], "Anecdotal")

    def test_cap_still_applies_to_comment_tier(self):
        labels = self.label([rd(1, 0, 500)])
        self.assertEqual(labels["https://www.reddit.com/r/x/comments/1"], "Moderate")

    def test_comment_strong_reaches_strong_when_uncapped(self):
        s = copy.deepcopy(S)
        s["label_caps"] = {}
        labels = self.label([rd(1, 0, 150), rd(2, 0, 150)], s)
        self.assertEqual(set(labels.values()), {"Strong"})

    def test_strong_by_comments_needs_recent_activity(self):
        s = copy.deepcopy(S)
        s["label_caps"] = {}
        old = rec("reddit", "https://www.reddit.com/r/x/comments/9", "Old reddit post", 0, comments=150,
                  created="2020-01-01T00:00:00+00:00")
        self.assertEqual(self.label([old], s)["https://www.reddit.com/r/x/comments/9"], "Moderate")

    def test_source_without_comment_thresholds_uses_score_only(self):
        bs = rec("bluesky", "https://bsky.app/p/1", "Bluesky post one", 1, comments=999)
        self.assertEqual(self.label([bs])["https://bsky.app/p/1"], "Anecdotal")

    def test_missing_table_and_empty_comments_are_fine(self):
        s = copy.deepcopy(S)
        del s["comment_thresholds"]
        self.assertEqual(self.label([rd(1, 2, 25)], s)["https://www.reddit.com/r/x/comments/1"], "Anecdotal")
        self.assertEqual(self.label([rd(2, 2, "")])["https://www.reddit.com/r/x/comments/2"], "Anecdotal")

    def test_sweep_ignores_comment_thresholds(self):
        recs = [rd(i, i, 500) for i in range(1, 11)]
        with_t, _ = ms.rank(recs, S, as_of=AS_OF, mode="sweep")
        s = copy.deepcopy(S)
        del s["comment_thresholds"]
        without, _ = ms.rank(recs, s, as_of=AS_OF, mode="sweep")
        self.assertEqual(with_t, without)

    def test_bad_comment_thresholds_stop_the_run(self):
        for bad in ({"reddit": {"moderate": 20}}, {"reddit": {"moderate": 100, "strong": 20}}, ["reddit"]):
            s = copy.deepcopy(S)
            s["comment_thresholds"] = bad
            with self.assertRaises(SystemExit) as cm:
                ms.rank([rd(1, 1, 1)], s, as_of=AS_OF, mode="search")
            self.assertIn("comment_thresholds", str(cm.exception))


class LabelFirstOrderTests(unittest.TestCase):
    def test_reddit_682_ranks_above_top_bluesky(self):
        # Five weak Bluesky posts: the top one is percentile 1.0 in its source. One strong Reddit post among
        # nine stronger ones sits lower in Reddit's percentiles. By final score alone Bluesky would win.
        bs = [rec("bluesky", f"https://bsky.app/p/{i}", f"Bluesky post {i}", i) for i in range(1, 6)]
        reddit = [rd(i, 682 + i * 100, 200) for i in range(1, 10)] + [rd(99, 682, 97)]
        rows, _ = ms.rank(bs + reddit, S, as_of=AS_OF, mode="search")
        order = [r["best_url"] for r in rows]
        top_bs = order.index("https://bsky.app/p/5")
        self.assertLess(order.index("https://www.reddit.com/r/x/comments/99"), top_bs)
        # By final score alone (what sweep mode sorts on) the Bluesky post would have been first.
        by_score = {r["best_url"]: r["final_score"] for r in rows}
        self.assertGreater(by_score["https://bsky.app/p/5"], by_score["https://www.reddit.com/r/x/comments/99"])

    def test_sweep_order_is_plain_final_score(self):
        bs = [rec("bluesky", f"https://bsky.app/p/{i}", f"Bluesky post {i}", i) for i in range(1, 6)]
        reddit = [rd(i, 682 + i * 100, 200) for i in range(1, 10)] + [rd(99, 682, 97)]
        rows, _ = ms.rank(bs + reddit, S, as_of=AS_OF, mode="sweep")
        scores = [r["final_score"] for r in rows]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_search_rows_sorted_by_label_then_score(self):
        recs = [rd(i, s, c) for i, (s, c) in enumerate([(0, 0), (60, 5), (3, 30), (12, 0), (1, 1), (200, 300)])]
        recs.append(rec("github", "https://github.com/o/r/issues/1", "GitHub issue strong", 25, comments=0))
        rows, _ = ms.rank(recs, S, as_of=AS_OF, mode="search")
        keys = [(-ms.LABELS.index(r["evidence_label"]), -r["final_score"]) for r in rows]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(rows[0]["evidence_label"], "Strong")
        self.assertEqual([r["rank"] for r in rows], list(range(1, len(rows) + 1)))

    def test_sort_key_modes(self):
        a = {"evidence_label": "Strong", "final_score": 0.1, "title": "a", "best_url": "u1"}
        b = {"evidence_label": "Anecdotal", "final_score": 0.9, "title": "b", "best_url": "u2"}
        self.assertEqual(sorted([b, a], key=lambda r: ms.sort_key(r, "search")), [a, b])
        self.assertEqual(sorted([a, b], key=lambda r: ms.sort_key(r, "sweep")), [b, a])


if __name__ == "__main__":
    unittest.main()
