# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Issue #81: in search mode each subreddit is asked for its newest slice_days slice first, then the rest
of the window as one request, then slices newest first if that is refused; the budget and the refusal
count start at the first request. Trend lines mark a source whose window was cut short."""

from __future__ import annotations

import copy
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import requests

import collect_reddit
import common
import ppf
from common import load_config

TIMEOUT_422 = {"data": None, "error": "Timeout. Maybe slow down a bit"}
DAY = 86400


def http_error(status: int) -> requests.HTTPError:
    resp = mock.Mock()
    resp.status_code = status
    resp.json.return_value = TIMEOUT_422
    return requests.HTTPError(f"HTTP {status}", response=resp)


class Clock:
    def __init__(self):
        self.now = 0.0

    def sleep(self, s):
        self.now += float(s)

    def monotonic(self):
        return self.now


class Archive:
    """get_json stand-in: `refuse(params)` decides the 422; an answer is one post just before `before`.
    Every request costs 5 seconds on the fake clock."""

    def __init__(self, clock, refuse):
        self.clock, self.refuse, self.calls, self.kwargs = clock, refuse, [], []

    def __call__(self, session, url, params=None, **kw):
        self.calls.append(dict(params))
        self.kwargs.append(kw)
        self.clock.now += 5
        if self.refuse(params):
            raise http_error(422)
        n = len(self.calls)
        return {"data": [{"id": f"p{n}", "subreddit": params["subreddit"], "title": f"Flow fails {n}",
                          "selftext": "", "url": "", "score": 3, "num_comments": 1,
                          "created_utc": params["before"] - 60, "retrieved_on": params["before"]}]}, None


def cfg(**reddit):
    c = copy.deepcopy(load_config())
    c["paths"]["store"] = ":memory:"
    c["reddit"].update(delay_seconds=0, slice_days=90, slice_pause_seconds=6, slice_retries=2,
                       slice_budget_seconds=18)
    c["reddit"].update(reddit)
    return c


def longer_than(days):
    return lambda p: p["before"] - p["after"] > days * DAY


def run_search_fn(refuse, since_days, **reddit):
    clock = Clock()
    arch = Archive(clock, refuse)
    since = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=since_days)
    notes, reached = [], {}
    with mock.patch.object(collect_reddit, "get_json", side_effect=arch), \
         mock.patch.object(collect_reddit.time, "sleep", side_effect=clock.sleep), \
         mock.patch.object(collect_reddit.time, "monotonic", side_effect=clock.monotonic):
        records = collect_reddit.search(object(), cfg(**reddit), "flow", since, subreddits=["s"],
                                        notes=notes, reached=reached)
    return records, notes, reached, arch, since, clock


class NewestSliceFirst(unittest.TestCase):
    def test_first_request_of_a_24_month_search_is_the_newest_90_day_slice(self):
        _, _, _, arch, since, _ = run_search_fn(lambda p: False, 730)
        first = arch.calls[0]
        now = int(datetime.now(timezone.utc).timestamp())
        self.assertIn("before", first)
        self.assertLessEqual(abs(first["before"] - now), 5)
        self.assertEqual(first["before"] - first["after"], 90 * DAY)
        self.assertGreater(first["after"], int(since.timestamp()))

    def test_a_3_month_search_sends_one_request(self):
        # --since 3m is 3 calendar months, up to 92 days: still one request, not a 90-day slice and a tail.
        since = common.parse_since("3m", datetime(2026, 12, 7, tzinfo=timezone.utc))
        self.assertEqual((datetime(2026, 12, 7, tzinfo=timezone.utc) - since).days, 91)
        records, notes, reached, arch, since, _ = run_search_fn(lambda p: False, 92)
        self.assertEqual(len(arch.calls), 1)
        self.assertEqual(arch.calls[0]["after"], int(since.timestamp()))
        self.assertEqual(len(records), 1)
        self.assertEqual((notes, reached), ([], {}))

    def test_rest_of_window_answered_covers_the_whole_window_and_is_not_partial(self):
        records, notes, reached, arch, since, _ = run_search_fn(lambda p: False, 730)
        self.assertEqual(len(arch.calls), 2)
        rest = arch.calls[1]
        self.assertEqual(rest["after"], int(since.timestamp()))
        self.assertEqual(rest["before"], arch.calls[0]["after"], "the rest starts where the newest slice ended")
        self.assertEqual(len(records), 2)
        self.assertEqual(notes, [])
        self.assertEqual(reached, {})

    def test_rest_refused_walks_back_newest_first_stops_at_budget_and_names_the_date(self):
        # 5 s per request, 6 s pause: newest slice t=0..5, rest refused t=11..16, slice 2 t=22..27,
        # the next would start at 33 > 30, so it stops there.
        records, notes, reached, arch, since, clock = run_search_fn(longer_than(100), 730, slice_budget_seconds=30)
        self.assertEqual(len(arch.calls), 3)
        newest, rest, back = arch.calls
        self.assertEqual(rest["after"], int(since.timestamp()))
        self.assertEqual(back["before"], newest["after"], "walks back from where the newest slice ended")
        self.assertEqual(back["before"] - back["after"], 90 * DAY, "at the full slice span, not halved")
        self.assertEqual(len(records), 2)
        date = datetime.fromtimestamp(back["after"], tz=timezone.utc)
        self.assertEqual(list(reached), ["reddit"])
        self.assertEqual(int(reached["reddit"].timestamp()), back["after"])
        self.assertEqual(len(notes), 1)
        self.assertIn(f"r/s back to {date.date()}", notes[0])
        self.assertLessEqual(clock.now, 30 + 5)

    def test_budget_and_refusals_start_at_the_first_request(self):
        # Every request refused: slice_retries 2 allows 3 refusals in all, the first one included.
        clock = Clock()
        arch = Archive(clock, lambda p: True)
        since = datetime.now(timezone.utc) - timedelta(days=730)
        with mock.patch.object(collect_reddit, "get_json", side_effect=arch), \
             mock.patch.object(collect_reddit.time, "sleep", side_effect=clock.sleep), \
             mock.patch.object(collect_reddit.time, "monotonic", side_effect=clock.monotonic):
            got = collect_reddit.fetch_subreddit(object(), cfg(slice_budget_seconds=1000), "flow", since, "s", 100,
                                                 {}, newest_first=True)
        self.assertIsNone(got)
        self.assertEqual(len(arch.calls), 3)
        spans = [(c["before"] - c["after"]) // DAY for c in arch.calls]
        self.assertEqual(spans, [90, 45, 22], "a refused newest slice is asked again at half the span")
        # The budget clock starts at the first request too: with 18 s, three 5 s refusals and two 6 s
        # pauses would need 27 s, so the third is never sent.
        clock2 = Clock()
        arch2 = Archive(clock2, lambda p: True)
        with mock.patch.object(collect_reddit, "get_json", side_effect=arch2), \
             mock.patch.object(collect_reddit.time, "sleep", side_effect=clock2.sleep), \
             mock.patch.object(collect_reddit.time, "monotonic", side_effect=clock2.monotonic):
            collect_reddit.fetch_subreddit(object(), cfg(), "flow", since, "s", 100, {}, newest_first=True)
        self.assertEqual(len(arch2.calls), 2)

    def test_first_and_rest_requests_have_usual_retries_walk_back_slices_one_try(self):
        _, _, _, arch, _, _ = run_search_fn(longer_than(100), 730, slice_budget_seconds=1000)
        self.assertNotIn("max_tries", arch.kwargs[0])  # the newest slice
        self.assertNotIn("max_tries", arch.kwargs[1])  # the rest of the window (refused here)
        self.assertEqual(arch.kwargs[2].get("max_tries"), 1)  # a walk-back slice

    def test_a_5xx_on_the_first_request_fails_the_subreddit_like_the_whole_window_did(self):
        with mock.patch.object(collect_reddit, "get_json", side_effect=RuntimeError("gave up: HTTP 502")), \
             mock.patch.object(collect_reddit.time, "sleep"):
            with self.assertRaises(RuntimeError):
                collect_reddit.fetch_subreddit(object(), cfg(), "flow", datetime.now(timezone.utc) - timedelta(days=730),
                                               "s", 100, {}, newest_first=True)

    def test_full_newest_slice_carries_on_from_its_oldest_post(self):
        now = int(datetime.now(timezone.utc).timestamp())
        calls = []

        def archive(session, url, params=None, **kw):
            calls.append(dict(params))
            if len(calls) == 1:  # limit 2, two posts, the oldest 10 days back
                return {"data": [{"id": "a", "subreddit": "s", "title": "t a", "score": 1, "num_comments": 0,
                                  "created_utc": now - DAY},
                                 {"id": "b", "subreddit": "s", "title": "t b", "score": 1, "num_comments": 0,
                                  "created_utc": now - 10 * DAY}]}, None
            return {"data": []}, None

        with mock.patch.object(collect_reddit, "get_json", side_effect=archive), \
             mock.patch.object(collect_reddit.time, "sleep"):
            collect_reddit.fetch_subreddit(object(), cfg(), "flow", datetime.now(timezone.utc) - timedelta(days=730),
                                           "s", 2, {}, newest_first=True)
        self.assertEqual(calls[1]["before"], now - 10 * DAY)

    def test_a_3_month_search_with_a_full_first_page_is_still_one_request(self):
        calls = []
        now = int(datetime.now(timezone.utc).timestamp())

        def full(session, url, params=None, **kw):
            calls.append(dict(params))
            return {"data": [{"id": f"p{i}", "subreddit": "s", "title": f"t {i}", "score": 1, "num_comments": 0,
                              "created_utc": now - i * 3600} for i in range(2)]}, None

        partial: dict = {}
        with mock.patch.object(collect_reddit, "get_json", side_effect=full),              mock.patch.object(collect_reddit.time, "sleep"):
            collect_reddit.fetch_subreddit(object(), cfg(), "flow", common.parse_since("3m"), "s", 2, partial,
                                           newest_first=True)
        self.assertEqual(len(calls), 1)
        self.assertEqual(partial, {})

    def test_rest_request_gets_usual_retries_and_a_failure_keeps_the_newest_slice(self):
        calls = []

        def archive(session, url, params=None, **kw):
            calls.append((dict(params), kw))
            if len(calls) == 1:
                return {"data": []}, None
            raise RuntimeError("gave up after 6 tries: HTTP 503")

        partial: dict = {}
        with mock.patch.object(collect_reddit, "get_json", side_effect=archive),              mock.patch.object(collect_reddit.time, "sleep"):
            got = collect_reddit.fetch_subreddit(object(), cfg(), "flow",
                                                 datetime.now(timezone.utc) - timedelta(days=730), "s", 100,
                                                 partial, newest_first=True)
        self.assertEqual(got, [])
        self.assertNotIn("max_tries", calls[1][1], "the rest-of-window request keeps get_json's retries")
        self.assertEqual(int(partial["s"].timestamp()), calls[0][0]["after"])

    def test_after_a_refused_rest_the_walk_keeps_the_halved_span(self):
        # Newest 90 days refused, 45 days answer, rest refused: the next slice is 45 days, not 90.
        n = {"i": 0}

        def refuse(p):
            n["i"] += 1
            return n["i"] in (1, 3)

        _, _, _, arch, _, _ = run_search_fn(refuse, 730, slice_budget_seconds=1000)
        spans = [(c["before"] - c["after"]) // DAY for c in arch.calls[:4]]
        self.assertEqual(spans[:2], [90, 45])
        self.assertEqual(arch.calls[3]["before"] - arch.calls[3]["after"], 45 * DAY)

    def test_sweep_mode_still_asks_the_whole_window_first(self):
        clock = Clock()
        arch = Archive(clock, lambda p: False)
        arch_calls = []

        def whole(session, url, params=None, **kw):
            arch_calls.append(dict(params))
            return {"data": []}, None

        with mock.patch.object(collect_reddit, "get_json", side_effect=whole), \
             mock.patch.object(collect_reddit.time, "sleep"):
            collect_reddit.fetch_posts(object(), cfg(), "flow", datetime.now(timezone.utc) - timedelta(days=730),
                                       ["s"], 100)
        self.assertEqual(len(arch_calls), 1)
        self.assertNotIn("before", arch_calls[0])


class TrendMarksPartialWindows(unittest.TestCase):
    META = {"trend": {"reddit": {"2025H1": 0, "2025H2": 0, "2026H1": 0, "2026H2": 12},
                      "hackernews": {"2025H1": 3, "2025H2": 0, "2026H1": 4, "2026H2": 5}},
            "trend_outside": {}, "trend_partial": {"reddit": "2026-09-07"}}

    def test_partial_line_names_the_date_and_dashes_the_half_years_before_it(self):
        lines = ppf.trend_lines(self.META)
        self.assertEqual(lines[0], "reddit (partial: back to 2026-09-07): 2025H1 -, 2025H2 -, 2026H1 -, 2026H2 12")

    def test_full_source_line_is_unchanged(self):
        self.assertEqual(ppf.trend_lines(self.META)[1], "hackernews: 2025H1 3, 2025H2 0, 2026H1 4, 2026H2 5")
        meta = dict(self.META, trend_partial={})
        self.assertEqual(ppf.trend_lines(meta)[0], "reddit: 2025H1 0, 2025H2 0, 2026H1 0, 2026H2 12")

    def test_a_half_year_that_ends_on_the_date_reached_is_dashed(self):
        meta = {"trend": {"reddit": {"2026H1": 0, "2026H2": 2}}, "trend_partial": {"reddit": "2026-07-01"}}
        self.assertEqual(ppf.trend_lines(meta), ["reddit (partial: back to 2026-07-01): 2026H1 -, 2026H2 2"])

    def run_trend(self, refuse):
        clock = Clock()
        arch = Archive(clock, refuse)
        with mock.patch.object(collect_reddit, "get_json", side_effect=arch), \
             mock.patch.object(collect_reddit.time, "sleep", side_effect=clock.sleep), \
             mock.patch.object(collect_reddit.time, "monotonic", side_effect=clock.monotonic), \
             mock.patch.object(common, "load_env"):
            return ppf.run_search(cfg(slice_budget_seconds=30), "flow", ["rd"], "24m", True, 30, None, None,
                                  store=ppf.Store(":memory:"), session=object(), subreddits=["s"], trend=True), arch

    def test_meta_trend_partial_has_the_date_and_the_lines_show_it(self):
        result, arch = self.run_trend(longer_than(100))
        date = datetime.fromtimestamp(arch.calls[-1]["after"], tz=timezone.utc).date().isoformat()
        self.assertEqual(result["meta"]["trend_partial"], {"reddit": date})
        md = ppf.format_md(result)
        self.assertIn(f"reddit (partial: back to {date}): ", md)
        self.assertIn(" -,", md)
        compact = ppf.format_compact(result)
        self.assertIn(f"reddit (partial: back to {date}): ", compact)

    def test_full_answer_has_no_trend_partial_and_no_mark(self):
        result, _ = self.run_trend(lambda p: False)
        self.assertNotIn("trend_partial", result["meta"])
        self.assertNotIn("partial: back to", ppf.format_md(result))
        self.assertNotIn("partial_back_to", result["meta"]["per_source"]["reddit"])


if __name__ == "__main__":
    unittest.main()
