# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Issue #93: the refusal cap (`reddit.slice_retries`) in search mode's newest-first walk. A refused slice is
asked again at half the span, so slice_retries 2 stops at 22 days, 3 asks an 11-day slice and 4 reaches the
7-day floor; the budget caps the walk whatever the cap. Measured 2026-12-17: raising the cap skipped more
subreddits, not fewer, so config.yaml keeps 2 (docs/sources.md)."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import collect_reddit
from tests.test_reddit_newest_slice import DAY, Archive, Clock, cfg, longer_than


def spans(arch):
    return [round((c["before"] - c["after"]) / DAY) for c in arch.calls]


def always(_params):
    return True


def walk(refuse, since_days, **reddit):
    """Search mode's walk for one subreddit on the fake clock: (posts, reached, archive, clock)."""
    clock = Clock()
    arch = Archive(clock, refuse)
    since = datetime.now(timezone.utc) - timedelta(days=since_days)
    with mock.patch.object(collect_reddit, "get_json", side_effect=arch), \
         mock.patch.object(collect_reddit.time, "sleep", side_effect=clock.sleep), \
         mock.patch.object(collect_reddit.time, "monotonic", side_effect=clock.monotonic):
        posts, reached = collect_reddit.fetch_in_slices(object(), cfg(**reddit), "flow", since, "s", 100, 0.0,
                                                        refused=0, rest_after_first=True)
    return posts, reached, arch, clock


class RefusalCap(unittest.TestCase):
    def test_slice_retries_2_stops_after_3_refusals_at_22_days(self):
        posts, reached, arch, _ = walk(always, 730, slice_retries=2, slice_budget_seconds=45)
        self.assertIsNone(reached)
        self.assertEqual(spans(arch), [90, 45, 22])

    def test_slice_retries_3_asks_a_4th_refusal_at_11_days(self):
        posts, reached, arch, _ = walk(always, 730, slice_retries=3, slice_budget_seconds=45)
        self.assertIsNone(reached)
        self.assertEqual(spans(arch), [90, 45, 22, 11])

    def test_slice_retries_4_reaches_the_7_day_floor(self):
        posts, reached, arch, _ = walk(always, 730, slice_retries=4, slice_budget_seconds=45)
        self.assertIsNone(reached)
        self.assertEqual(spans(arch), [90, 45, 22, 11, 7])

    def test_a_4th_slice_that_answers_is_kept(self):
        # 90, 45 and 22 days refused, 11 answers: rows come back instead of a skipped subreddit.
        posts, reached, arch, _ = walk(longer_than(12), 730, slice_retries=3, slice_budget_seconds=45)
        self.assertEqual(spans(arch)[:4], [90, 45, 22, 11])
        self.assertTrue(posts)
        self.assertIsNotNone(reached)

    def test_the_budget_still_caps_a_longer_refusal_walk(self):
        _, _, arch, clock = walk(always, 730, slice_retries=10, slice_budget_seconds=45)
        self.assertEqual(spans(arch)[:5], [90, 45, 22, 11, 7])
        # Each request costs 5 s and 6 s pause: no request starts later than 45 s after the first.
        self.assertLessEqual(clock.now, 45 + 5)


if __name__ == "__main__":
    unittest.main()
