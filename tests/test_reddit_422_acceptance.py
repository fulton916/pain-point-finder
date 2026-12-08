# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #45: the Arctic Shift 422 "Timeout. Maybe slow down a bit" must not fail
a whole Reddit search after 70 seconds of identical retries.

Each test class is named after the "Done when" line it checks. No network: requests.Session.get is
mocked (so common.get_json runs for real), time.sleep and time.monotonic run on a fake clock that also
charges a few seconds per archive request, the store is in memory and .env is never loaded.
"""

import copy
import io
import json
import re
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from unittest import mock

import requests

import collect_reddit
import common
import ppf
from common import ROOT, load_config

TIMEOUT_422 = {"data": None, "error": "Timeout. Maybe slow down a bit"}
DAY = 86400

# Issue #86 raised reddit.slice_budget_seconds from 18 to 45, so "under 30 seconds" (issue #45) became
# "the budget plus one slow request (about 7 seconds)" per subreddit.
WORST_SECONDS = float(load_config()["reddit"]["slice_budget_seconds"]) + 8
REPRO = ["search", "flow", "--sources", "rd", "--subreddits", "salesforceadmin", "--since", "1y", "--refresh"]


def fake_response(status: int, payload: dict) -> mock.Mock:
    resp = mock.Mock()
    resp.status_code = status
    resp.json.return_value = payload
    resp.headers = {}
    resp.text = json.dumps(payload)
    resp.reason = "fake"
    if status >= 400:
        resp.raise_for_status.side_effect = requests.HTTPError(f"HTTP {status}", response=resp)
    else:
        resp.raise_for_status.return_value = None
    return resp


class Clock:
    def __init__(self):
        self.now = 0.0

    def sleep(self, s):
        self.now += max(0.0, float(s))

    def monotonic(self):
        return self.now


class Archive:
    """A fake Arctic Shift posts endpoint, modelled on the probes in the issue.

    refuse(params) -> bool decides whether a keyword search gets the 422. A refusal costs
    `refuse_seconds` on the clock, an answer `answer_seconds`. Answers carry one post dated just
    before the asked window's `before` (or now)."""

    def __init__(self, clock, refuse, refuse_seconds=1.0, answer_seconds=5.0):
        self.clock = clock
        self.refuse = refuse
        self.refuse_seconds = refuse_seconds
        self.answer_seconds = answer_seconds
        self.calls = []

    def __call__(self, url, params=None, **kwargs):
        params = dict(params or {})
        self.calls.append(params)
        if self.refuse(params):
            self.clock.now += self.refuse_seconds
            return fake_response(422, TIMEOUT_422)
        self.clock.now += self.answer_seconds
        before = int(params.get("before") or datetime.now(timezone.utc).timestamp())
        n = len(self.calls)
        post = {"id": f"x{n}", "subreddit": params.get("subreddit", "salesforceadmin"),
                "title": f"Flow fails on save, case {n}", "selftext": "Flow error on every save.",
                "url": "", "score": 12, "num_comments": 3, "created_utc": before - 3600,
                "retrieved_on": before - 3570}
        return fake_response(200, {"data": [post]})


def always(params):
    return "query" in params or "title" in params


def long_windows(params):
    """Refuse any keyword search whose window is longer than ~100 days (no `after` = unbounded)."""
    if "query" not in params and "title" not in params:
        return False
    after = params.get("after")
    if after is None:
        return True
    before = int(params.get("before") or datetime.now(timezone.utc).timestamp())
    return (before - int(after)) > 100 * DAY


def never(params):
    return False


def run_cli(argv, refuse, refuse_seconds=1.0, answer_seconds=5.0):
    cfg = copy.deepcopy(load_config())
    cfg["paths"]["store"] = ":memory:"
    clock = Clock()
    arch = Archive(clock, refuse, refuse_seconds, answer_seconds)
    out = io.StringIO()

    def session_get(self, url, params=None, **kwargs):
        return arch(url, params=params, **kwargs)

    with mock.patch.object(common, "load_config", return_value=cfg), \
         mock.patch.object(common, "load_env"), \
         mock.patch.object(requests.Session, "get", session_get), \
         mock.patch.object(time, "sleep", clock.sleep), \
         mock.patch.object(time, "monotonic", clock.monotonic), redirect_stdout(out):
        rc = ppf.main(argv)
    return rc, out.getvalue(), clock, arch


def sources_header(md: str) -> str:
    for line in md.splitlines():
        if line.startswith("Sources:"):
            return line
    raise AssertionError(f"no 'Sources:' header line in:\n{md}")


class DoneWhen1_CauseCheckedAndWrittenWithDate(unittest.TestCase):
    """The cause is checked (shorter after/before window, smaller limit, title= instead of query=) and
    written in a code comment with the date."""

    def setUp(self):
        self.src = (ROOT / "collect_reddit.py").read_text(encoding="utf-8")

    def _issue45_passage(self) -> str:
        i = self.src.find("issue #45")
        self.assertGreaterEqual(i, 0, "no mention of issue #45 in collect_reddit.py")
        return self.src[i:i + 4000]

    def test_comment_names_issue_45_with_a_date(self):
        self.assertRegex(self._issue45_passage()[:300], r"20\d\d-\d\d-\d\d")

    def test_comment_reports_each_alternative_the_issue_names(self):
        text = self._issue45_passage().lower()
        self.assertIn("title=", text)                      # title= instead of query=
        self.assertRegex(text, r"limit \d+|smaller `?limit")  # a smaller limit
        self.assertRegex(text, r"slice|month|window")       # a shorter after/before window
        self.assertIn("no `query`", text)                   # the plain-listing control from the issue

    def test_comment_states_a_conclusion_about_throttle_vs_query_cost(self):
        text = self._issue45_passage().lower()
        self.assertRegex(text, r"costly|cost")
        self.assertIn("429", text)  # how a real rate limit would look, to tell them apart

    def test_config_comment_points_at_the_check_with_its_date(self):
        cfg_text = (ROOT / "config.yaml").read_text(encoding="utf-8")
        self.assertRegex(cfg_text, r"#45[^\n]*20\d\d-\d\d-\d\d")


class DoneWhen2_ReproduceReturnsRowsOrFailsFastWithNote(unittest.TestCase):
    """The reproduce command returns rows, or fails within WORST_SECONDS (30 before issue #86) with a header note that
    names the cause and what to try."""

    def test_archive_refusing_long_windows_still_returns_rows(self):
        rc, out, clock, arch = run_cli(REPRO, long_windows)
        self.assertEqual(rc, 0, out)
        header = sources_header(out)
        self.assertRegex(header, r"reddit \([1-9]\d* records?", header)
        self.assertNotIn("failed", header)
        self.assertLess(clock.now, WORST_SECONDS, f"took {clock.now}s on the fake clock")

    def test_rows_returned_from_slices_carry_a_partial_note_with_date_and_advice_when_window_not_covered(self):
        rc, out, clock, arch = run_cli(REPRO + ["--format", "json"], long_windows)
        self.assertEqual(rc, 0, out)
        result = json.loads(out)
        self.assertGreater(result["meta"]["per_source"]["reddit"]["records"], 0)
        after = min(int(c["after"]) for c in arch.calls if "after" in c)
        since_ts = int(datetime.now(timezone.utc).timestamp()) - 365 * DAY
        covered_whole_year = after <= since_ts + 2 * DAY
        note = result["meta"]["note"]
        if not covered_whole_year:
            self.assertRegex(note, r"\d{4}-\d\d-\d\d", note)  # the date reached
            self.assertIn("--since", note)                    # what to try

    def test_archive_refusing_every_keyword_search_fails_in_under_30_seconds(self):
        rc, out, clock, arch = run_cli(REPRO, always, refuse_seconds=1.0)
        self.assertLess(clock.now, WORST_SECONDS, f"took {clock.now}s on the fake clock; calls={len(arch.calls)}")

    def test_refusals_that_take_seven_seconds_still_fail_in_under_30_seconds(self):
        # The comment says a running query takes up to ~7 s; charge every refusal that much.
        rc, out, clock, arch = run_cli(REPRO, always, refuse_seconds=7.0, answer_seconds=7.0)
        self.assertLess(clock.now, WORST_SECONDS, f"took {clock.now}s on the fake clock; calls={len(arch.calls)}")

    def test_total_failure_header_names_the_cause(self):
        rc, out, clock, arch = run_cli(REPRO, always)
        header = sources_header(out).lower()
        self.assertIn("reddit", header)
        self.assertIn("timeout", header)
        self.assertRegex(header, r"costly|too expensive|query time|cost")

    def test_total_failure_header_says_what_to_try(self):
        rc, out, clock, arch = run_cli(REPRO, always)
        header = sources_header(out)
        self.assertIn("--since", header)
        self.assertRegex(header.lower(), r"try|shorter|fewer|again")

    def test_total_failure_json_error_names_cause_and_advice(self):
        rc, out, clock, arch = run_cli(REPRO + ["--format", "json"], always)
        self.assertEqual(rc, 2, out)
        err = json.loads(out)["meta"]["per_source"]["reddit"]["error"]
        self.assertIn("Timeout", err)
        self.assertIn("--since", err)

    def test_not_only_the_identical_query_is_retried(self):
        rc, out, clock, arch = run_cli(REPRO, always)
        keyword_calls = [c for c in arch.calls if "query" in c or "title" in c]
        windows = {(c.get("after"), c.get("before")) for c in keyword_calls}
        self.assertGreater(len(windows), 1, f"every retry asked the same window: {keyword_calls}")

    def test_answered_first_time_is_one_request_no_note(self):
        rc, out, clock, arch = run_cli(REPRO + ["--format", "json"], never)
        self.assertEqual(rc, 0, out)
        # Issue #81: a 1-year window is asked in two parts, the newest 90-day slice, then the rest at once.
        self.assertEqual(len(arch.calls), 2)
        self.assertEqual(int(arch.calls[0]["before"]) - int(arch.calls[0]["after"]), 90 * DAY)
        self.assertEqual(arch.calls[1]["before"], arch.calls[0]["after"])
        note = json.loads(out)["meta"]["note"].lower()
        self.assertNotIn("not the whole window", note)
        self.assertNotIn("skipped", note)


class DoneWhen3_UnitTestsCoverFallbackAndNote(unittest.TestCase):
    """Unit tests cover the new fallback or note."""

    def test_fallback_slices_are_newest_first_contiguous_and_bounded_by_since(self):
        clock = Clock()
        arch = Archive(clock, long_windows)
        session = mock.Mock()
        session.get.side_effect = arch
        cfg = copy.deepcopy(load_config())
        cfg["reddit"].update(slice_budget_seconds=10_000, slice_pause_seconds=6)
        since = datetime.fromtimestamp(int(datetime.now(timezone.utc).timestamp()) - 365 * DAY, tz=timezone.utc)
        notes = []
        with mock.patch.object(time, "sleep", clock.sleep), mock.patch.object(time, "monotonic", clock.monotonic):
            recs = collect_reddit.search(session, cfg, "flow", since, subreddits=["salesforceadmin"], notes=notes)
        # The answered slices (issue #81: the rest-of-window request after the newest slice is refused here).
        slices = [c for c in arch.calls if "before" in c and not long_windows(c)]
        self.assertGreaterEqual(len(slices), 4)
        for a, b in zip(slices, slices[1:]):
            self.assertEqual(int(b["before"]), int(a["after"]), "slices must touch, newest first")
        self.assertEqual(int(slices[-1]["after"]), int(since.timestamp()))
        self.assertEqual(len(recs), len(slices))
        self.assertEqual(notes, [], "a fully covered window needs no partial note")


if __name__ == "__main__":
    unittest.main()
