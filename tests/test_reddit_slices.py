# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Issue #45: the Arctic Shift archive refuses a costly keyword search with 422 "Timeout. Maybe slow
down a bit". The posts search then asks again in narrower time slices, within a time budget, and the
header says how far back it got, or why it got nothing and what to try."""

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

# Issue #86 raised reddit.slice_budget_seconds from 18 to 45, so "under 30 seconds" (issue #45) became
# "the budget plus one slow request (about 7 seconds)" per subreddit.
WORST_SECONDS = float(load_config()["reddit"]["slice_budget_seconds"]) + 8


def http_error(status: int, payload: dict) -> requests.HTTPError:
    resp = mock.Mock()
    resp.status_code = status
    resp.json.return_value = payload
    return requests.HTTPError(f"HTTP {status}", response=resp)


def post(sub: str, ts: int, pid: str) -> dict:
    return {"id": pid, "subreddit": sub, "title": f"Flow fails {pid}", "selftext": "", "url": "",
            "score": 3, "num_comments": 1, "created_utc": ts, "retrieved_on": ts + 30}


class Clock:
    """A fake clock: time.sleep advances it, time.monotonic reads it, and every archive request costs
    `request_seconds`, so a test can measure how long a search would take against the real archive."""

    def __init__(self, request_seconds: float = 5.0):
        self.now = 0.0
        self.request_seconds = request_seconds

    def sleep(self, s):
        self.now += float(s)

    def monotonic(self):
        return self.now


class FakeArchive:
    """get_json stand-in. `refuse(params, n)` decides whether request n (0-based) gets the 422; the
    others get one post dated inside the asked window."""

    def __init__(self, clock: Clock, refuse):
        self.clock = clock
        self.refuse = refuse
        self.calls: list[dict] = []

    def __call__(self, session, url, params=None, **kw):
        n = len(self.calls)
        self.calls.append(dict(params or {}))
        self.clock.now += self.clock.request_seconds
        if self.refuse(params, n):
            raise http_error(422, TIMEOUT_422)
        before = params.get("before") or int(datetime.now(timezone.utc).timestamp())
        return {"data": [post(params["subreddit"], before - 60, f"p{n}")]}, None


def cfg_with(**reddit) -> dict:
    cfg = copy.deepcopy(load_config())
    cfg["reddit"].update(delay_seconds=5, **reddit)
    return cfg


def whole_window(params, n=0) -> bool:
    return "before" not in params


class SlicesAfterRefusal(unittest.TestCase):
    def run_fetch(self, refuse, since_days=365, budget=None, **reddit):
        clock = Clock()
        archive = FakeArchive(clock, refuse)
        cfg = cfg_with(**reddit)
        if budget is not None:
            cfg["reddit"]["slice_budget_seconds"] = budget
        since = datetime.now(timezone.utc) - timedelta(days=since_days)
        partial: dict = {}
        with mock.patch.object(collect_reddit, "get_json", side_effect=archive), \
             mock.patch.object(collect_reddit.time, "sleep", side_effect=clock.sleep), \
             mock.patch.object(collect_reddit.time, "monotonic", side_effect=clock.monotonic):
            got = collect_reddit.fetch_subreddit(object(), cfg, "flow", since, "salesforceadmin", 100, partial)
        return got, partial, archive.calls, since, clock

    def test_whole_window_answered_means_one_request_and_no_slices(self):
        got, partial, calls, _, _ = self.run_fetch(lambda p, n: False)
        self.assertEqual(len(calls), 1)
        self.assertNotIn("before", calls[0])
        self.assertEqual(len(got), 1)
        self.assertEqual(partial, {})

    def test_refused_whole_window_is_asked_again_in_contiguous_slices_newest_first(self):
        got, partial, calls, since, _ = self.run_fetch(whole_window, since_days=200,
                                                       budget=1000, slice_days=90)
        slices = calls[1:]
        self.assertEqual(len(slices), 3)  # 90 + 90 + 20 days
        for a, b in zip(slices, slices[1:]):
            self.assertEqual(b["before"], a["after"], "slices must meet without a gap")
            self.assertLess(b["after"], a["after"], "newest first")
        self.assertEqual(slices[-1]["after"], int(since.timestamp()))
        self.assertTrue(all(s["query"] == "flow" for s in slices))
        self.assertEqual(len(got), 3)
        self.assertEqual(partial, {}, "the whole window was covered, so nothing is partial")

    def test_refused_slice_is_asked_again_and_coverage_continues(self):
        # whole window refused, first slice refused once, then everything answers
        got, partial, calls, _, _ = self.run_fetch(lambda p, n: n in (0, 1), since_days=100,
                                                   budget=1000, slice_days=90)
        self.assertEqual(calls[1]["before"], calls[2]["before"], "the refused slice is asked again from the same end")
        self.assertEqual(calls[1]["before"] - calls[2]["after"], 45 * DAY, "at half the span")
        self.assertEqual(len(got), 3)  # 45 + 45 + 10 days
        self.assertEqual(partial, {})

    def test_halving_stops_at_seven_days(self):
        got, partial, calls, _, _ = self.run_fetch(lambda p, n: n < 5, since_days=100, budget=1000,
                                                   slice_days=90, slice_retries=10)
        spans = [(c["before"] - c["after"]) // DAY for c in calls[1:5]]
        self.assertEqual(spans, [90, 45, 22, 11])
        self.assertEqual((calls[5]["before"] - calls[5]["after"]) // DAY, 7)

    def test_slice_retries_zero_means_no_slices(self):
        got, partial, calls, _, _ = self.run_fetch(lambda p, n: True, budget=1000, slice_retries=0)
        self.assertIsNone(got)
        self.assertEqual(len(calls), 1)

    def test_full_slice_continues_from_its_oldest_post_without_a_gap(self):
        clock = Clock()
        now = int(datetime.now(timezone.utc).timestamp())
        calls = []

        def archive(session, url, params=None, **kw):
            calls.append(dict(params))
            if "before" not in params:
                raise http_error(422, TIMEOUT_422)
            if len(calls) == 2:  # first slice is full: 2 posts with limit 2, oldest 10 days ago
                return {"data": [post("s", now - DAY, "a"), post("s", now - 10 * DAY, "b")]}, None
            return {"data": []}, None

        cfg = cfg_with(slice_days=90, slice_budget_seconds=1000)
        since = datetime.now(timezone.utc) - timedelta(days=100)
        with mock.patch.object(collect_reddit, "get_json", side_effect=archive),              mock.patch.object(collect_reddit.time, "sleep", side_effect=clock.sleep),              mock.patch.object(collect_reddit.time, "monotonic", side_effect=clock.monotonic):
            collect_reddit.fetch_subreddit(object(), cfg, "flow", since, "s", 2, {})
        self.assertEqual(calls[2]["before"], now - 10 * DAY, "next slice starts at the full slice's oldest post")

    def test_slice_requests_get_one_try_and_a_short_timeout(self):
        clock = Clock()
        archive = FakeArchive(clock, whole_window)
        with mock.patch.object(collect_reddit, "get_json", side_effect=archive) as gj,              mock.patch.object(collect_reddit.time, "sleep", side_effect=clock.sleep),              mock.patch.object(collect_reddit.time, "monotonic", side_effect=clock.monotonic):
            collect_reddit.fetch_subreddit(object(), cfg_with(), "flow",
                                           datetime.now(timezone.utc) - timedelta(days=30), "s", 100, {})
        self.assertEqual(gj.call_args_list[1].kwargs.get("max_tries"), 1)
        self.assertLessEqual(gj.call_args_list[1].kwargs.get("timeout"), 15)

    def test_server_error_in_a_slice_keeps_the_slices_already_fetched(self):
        clock = Clock()
        answers = [http_error(422, TIMEOUT_422), ({"data": [post("s", 1764000000, "a")]}, None),
                   RuntimeError("gave up after 1 tries: HTTP 502")]
        partial: dict = {}
        with mock.patch.object(collect_reddit, "get_json", side_effect=answers),              mock.patch.object(collect_reddit.time, "sleep", side_effect=clock.sleep),              mock.patch.object(collect_reddit.time, "monotonic", side_effect=clock.monotonic):
            got = collect_reddit.fetch_subreddit(object(), cfg_with(slice_budget_seconds=1000), "flow",
                                                 datetime.now(timezone.utc) - timedelta(days=365), "s", 100, partial)
        self.assertEqual(len(got), 1)
        self.assertIn("s", partial)

    def test_refusals_in_a_row_stop_the_slices_and_name_the_date_reached(self):
        # whole window refused, slice 1 answers, then every slice is refused
        got, partial, calls, since, _ = self.run_fetch(lambda p, n: n != 1, budget=1000,
                                                       slice_days=90, slice_retries=2)
        self.assertEqual(len(got), 1)
        self.assertIn("salesforceadmin", partial)
        reached = partial["salesforceadmin"]
        self.assertGreater(reached, since)
        self.assertEqual(int(reached.timestamp()), calls[1]["after"])
        self.assertEqual(len(calls), 1 + 1 + 3, "slice_retries=2 allows 3 refusals in a row after a success")

    def test_nothing_gets_through_is_none_after_slice_retries_plus_one_refusals(self):
        got, partial, calls, _, _ = self.run_fetch(lambda p, n: True, budget=1000, slice_retries=2)
        self.assertIsNone(got)
        self.assertEqual(partial, {})
        self.assertEqual(len(calls), 3, "the whole-window refusal counts as the first of 3 in a row")

    def test_budget_stops_slices_before_a_late_request(self):
        got, partial, calls, _, clock = self.run_fetch(whole_window, since_days=3650, budget=18,
                                                       slice_pause_seconds=6, slice_days=90)
        # t=5 whole window refused; +6 pause, +5 slice (t=16); 16 + 6 > 18, stop.
        self.assertEqual(len(calls), 2)
        self.assertIn("salesforceadmin", partial)
        self.assertLessEqual(clock.now, 18 + clock.request_seconds)

    def test_other_errors_in_a_slice_are_raised(self):
        clock = Clock()
        answers = [http_error(422, TIMEOUT_422), http_error(400, {"error": "bad field"})]
        with mock.patch.object(collect_reddit, "get_json", side_effect=answers), \
             mock.patch.object(collect_reddit.time, "sleep", side_effect=clock.sleep):
            with self.assertRaises(requests.HTTPError):
                collect_reddit.fetch_subreddit(object(), cfg_with(), "flow",
                                               datetime.now(timezone.utc) - timedelta(days=365),
                                               "salesforceadmin", 100)

    def test_config_has_the_slice_settings(self):
        rd = load_config()["reddit"]
        for key in ("slice_days", "slice_pause_seconds", "slice_retries", "slice_budget_seconds"):
            self.assertIn(key, rd)


class ReproduceCommand(unittest.TestCase):
    """`ppf.py search "flow" --sources rd --subreddits salesforceadmin --since 1y --refresh` through
    ppf.run_search, against a fake archive and a fake clock (5 seconds per request)."""

    def run_search(self, refuse, request_seconds=5.0, **reddit):
        clock = Clock(request_seconds)
        archive = FakeArchive(clock, refuse)
        cfg = cfg_with(**reddit)
        with mock.patch.object(collect_reddit, "get_json", side_effect=archive), \
             mock.patch.object(collect_reddit.time, "sleep", side_effect=clock.sleep), \
             mock.patch.object(collect_reddit.time, "monotonic", side_effect=clock.monotonic), \
             mock.patch.object(common, "load_env"):
            result = ppf.run_search(cfg, "flow", ["rd"], "1y", True, 30, None, None,
                                    store=ppf.Store(":memory:"), session=object(),
                                    subreddits=["salesforceadmin"])
        return result, clock, archive.calls

    def test_archive_that_always_refuses_fails_in_under_30_seconds_with_cause_and_advice(self):
        result, clock, calls = self.run_search(lambda p, n: True)
        self.assertLess(clock.now, WORST_SECONDS, f"took {clock.now}s of archive time")
        err = result["meta"]["per_source"]["reddit"]["error"]
        self.assertIn("Timeout. Maybe slow down a bit", err)
        self.assertIn("too costly", err)
        self.assertIn("--since", err)
        header = ppf.format_md(result)
        self.assertIn("reddit (failed:", header)
        self.assertIn("--since", header)

    def test_worst_case_with_slow_requests_stays_under_30_seconds(self):
        # every slice answers but each request takes 7 seconds; the budget still bounds the time
        result, clock, _ = self.run_search(whole_window, request_seconds=7.0)
        self.assertLess(clock.now, WORST_SECONDS, f"took {clock.now}s of archive time")
        self.assertGreater(result["meta"]["per_source"]["reddit"]["records"], 0)

    def test_partial_window_returns_rows_and_a_note_with_the_date_and_advice(self):
        # Issue #81: search mode asks the newest slice first, so the refusal that cuts the window short is
        # the one for the rest of it (any window over 100 days here). At 18 s the budget runs out before the
        # 90-day walk covers the year; at the 45 s set in issue #86 the walk would cover all of it.
        result, clock, calls = self.run_search(lambda p, n: p["before"] - p["after"] > 100 * DAY,
                                               slice_budget_seconds=18)
        self.assertLess(clock.now, 30)
        self.assertGreater(result["meta"]["per_source"]["reddit"]["records"], 0)
        note = result["meta"]["per_source"]["reddit"]["note"]
        self.assertIn("r/salesforceadmin back to ", note)
        self.assertIn("Timeout. Maybe slow down a bit", note)
        self.assertIn("--since", note)
        self.assertIn("r/salesforceadmin back to ", result["meta"]["note"])
        self.assertIn("back to", ppf.format_md(result).split("\n")[2])

    def test_whole_window_answered_has_no_partial_note(self):
        result, _, calls = self.run_search(lambda p, n: False)
        self.assertEqual(len(calls), 2, "issue #81: the newest slice, then the rest of the 1-year window")
        self.assertNotIn("back to", result["meta"]["per_source"]["reddit"].get("note", ""))

    def test_skipped_subreddit_note_says_what_to_try(self):
        clock = Clock()
        archive = FakeArchive(clock, lambda p, n: p["subreddit"] == "salesforce")
        notes: list[str] = []
        with mock.patch.object(collect_reddit, "get_json", side_effect=archive), \
             mock.patch.object(collect_reddit.time, "sleep", side_effect=clock.sleep), \
             mock.patch.object(collect_reddit.time, "monotonic", side_effect=clock.monotonic):
            collect_reddit.search(object(), cfg_with(), "flow", datetime.now(timezone.utc) - timedelta(days=365),
                                  subreddits=["salesforce", "salesforceadmin"], notes=notes)
        text = " ".join(notes)
        self.assertIn("skipped r/salesforce", text)
        self.assertIn("--since", text)


if __name__ == "__main__":
    unittest.main()
