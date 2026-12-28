# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #81: in search mode Reddit asks each subreddit for its newest slice first,
then the rest of the window, then slices newest first on a refusal; trend lines mark a partial window.

Each test is named after the "Done when" line it checks. No network: collect_reddit.get_json is replaced
by a fake archive holding one post every 5 days for the last 3 years, which refuses (HTTP 422 'Timeout')
any request whose window is longer than `max_days`. time.sleep and time.monotonic run on a fake clock
that charges 5 seconds per request. The store is in memory and .env is never loaded.
"""

import copy
import json
import re
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import requests

import collect_reddit
import common
import ppf
from common import ROOT, load_config

DAY = 86400
TIMEOUT_422 = {"data": None, "error": "Timeout. Maybe slow down a bit"}


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def sleep(self, seconds):
        self.now += float(seconds)

    def monotonic(self):
        return self.now


class FakeArchive:
    """Holds one post every 5 days back 3 years from now. Answers posts in [after, before), newest first,
    up to `limit`; refuses any request whose span is over `max_days` days."""

    def __init__(self, clock, max_days=None, step_days=5):
        self.clock = clock
        self.max_days = max_days
        self.calls = []  # (clock time at start, params)
        now = int(datetime.now(timezone.utc).timestamp())
        self.posts = [{"id": f"x{i}", "subreddit": "x", "title": f"Export keeps failing case {i}",
                       "selftext": "", "url": "", "score": 4, "num_comments": 2,
                       "created_utc": now - 3600 - i * step_days * DAY, "retrieved_on": now - i * step_days * DAY}
                      for i in range(1100 // step_days)]

    def __call__(self, session, url, params=None, **kw):
        p = dict(params or {})
        self.calls.append((self.clock.now, p))
        self.clock.now += 5
        after = int(p.get("after", 0))
        before = int(p.get("before", 2 ** 40))
        if self.max_days is not None and before - after > self.max_days * DAY:
            resp = mock.Mock()
            resp.status_code = 422
            resp.json.return_value = TIMEOUT_422
            raise requests.HTTPError("HTTP 422", response=resp)
        limit = int(p.get("limit", 100))
        hits = [x for x in self.posts if after <= x["created_utc"] < before][:limit]
        return {"data": hits}, None


def make_cfg(**reddit):
    c = copy.deepcopy(load_config())
    c["paths"]["store"] = ":memory:"
    c["reddit"].update(delay_seconds=0, slice_days=90, slice_pause_seconds=6, slice_retries=2,
                       slice_budget_seconds=18, search_limit=100, search_min_score=0)
    c["reddit"].update(reddit)
    return c


def search(since, max_days=None, step_days=5, **reddit):
    clock = FakeClock()
    arch = FakeArchive(clock, max_days, step_days)
    notes, reached = [], {}
    with mock.patch.object(collect_reddit, "get_json", side_effect=arch), \
         mock.patch.object(collect_reddit.time, "sleep", side_effect=clock.sleep), \
         mock.patch.object(collect_reddit.time, "monotonic", side_effect=clock.monotonic):
        recs = collect_reddit.search(object(), make_cfg(**reddit), "export", since, subreddits=["x"],
                                     notes=notes, reached=reached)
    return recs, notes, reached, arch


def answered(arch):
    """Params of the requests the fake archive answered (not refused)."""
    out = []
    for _, p in arch.calls:
        if arch.max_days is None or int(p["before"]) - int(p["after"]) <= arch.max_days * DAY:
            out.append(p)
    return out


class OfflineMockedArchive(unittest.TestCase):
    """Done when: offline tests with a mocked archive."""

    def test_first_posts_request_for_a_24_month_search_is_the_newest_90_day_slice(self):
        now = datetime.now(timezone.utc)
        since = common.parse_since("24m", now)
        _, _, _, arch = search(since)
        first = arch.calls[0][1]
        self.assertIn("before", first, "the first request must have an upper bound, not be the whole window")
        self.assertLessEqual(abs(int(first["before"]) - now.timestamp()), 10)
        self.assertEqual(int(first["before"]) - int(first["after"]), 90 * DAY)
        self.assertGreater(int(first["after"]), int(since.timestamp()), "not the whole 24-month window")

    def test_a_3_month_search_sends_one_request(self):
        since = common.parse_since("3m", datetime.now(timezone.utc))
        recs, notes, reached, arch = search(since)
        self.assertEqual(len(arch.calls), 1, [p for _, p in arch.calls])
        p = arch.calls[0][1]
        self.assertEqual(int(p["after"]), int(since.timestamp()))
        self.assertEqual(notes, [])
        self.assertEqual(reached, {})
        self.assertGreater(len(recs), 0)

    def test_rest_of_window_refused_walks_back_newest_first_stops_at_budget_and_notes_the_date(self):
        since = common.parse_since("24m", datetime.now(timezone.utc))
        budget = 40
        recs, notes, reached, arch = search(since, max_days=100, slice_budget_seconds=budget)
        calls = [p for _, p in arch.calls]
        # 1st: newest slice; 2nd: the rest of the window (refused); then slices walking back.
        self.assertGreaterEqual(len(calls), 3)
        self.assertEqual(int(calls[1]["after"]), int(since.timestamp()), "second request is the rest of the window")
        self.assertEqual(int(calls[1]["before"]), int(calls[0]["after"]))
        walk = calls[2:]
        prev_after = int(calls[0]["after"])
        for p in walk:
            self.assertLessEqual(int(p["before"]), prev_after, "slices must go newest first, no overlap forward")
            prev_after = int(p["after"])
        # Budget: no request starts more than `budget` seconds after the first.
        first_t = arch.calls[0][0]
        for t, _ in arch.calls:
            self.assertLessEqual(t - first_t, budget)
        # It stopped before covering the window, so it is partial and the date is named.
        oldest = min(int(p["after"]) for p in answered(arch))
        self.assertGreater(oldest, int(since.timestamp()))
        self.assertIn("reddit", reached)
        date = reached["reddit"].date()
        self.assertEqual(date, datetime.fromtimestamp(oldest, tz=timezone.utc).date())
        self.assertTrue(any(str(date) in n and "r/x" in n for n in notes), notes)

    def check_covers_whole_window(self, step_days, full_page=False):
        now = datetime.now(timezone.utc)
        since = common.parse_since("24m", now)
        recs, notes, reached, arch = search(since, step_days=step_days)
        ok = answered(arch)
        self.assertEqual(int(ok[1]["after"]), int(since.timestamp()), "second request is the rest of the window")
        self.assertEqual(notes, [], "nothing was refused, so no partial note")
        self.assertEqual(reached, {})
        # The answered windows cover [since, now] without a gap.
        spans = sorted((int(p["after"]), int(p["before"])) for p in ok)
        self.assertEqual(spans[0][0], int(since.timestamp()))
        for (a1, b1), (a2, b2) in zip(spans, spans[1:]):
            self.assertLessEqual(a2, b1, "gap between answered windows")
        self.assertGreaterEqual(spans[-1][1], int(now.timestamp()) - 10)
        if full_page:
            # A full rest-of-window page holds its newest 100 posts, as the old whole-window request did
            # (the module docstring names that cap); the window was asked and answered, so it is not partial.
            return
        # Posts from the old end of the window came back.
        oldest = min(datetime.fromisoformat(r["created_at"].replace("Z", "+00:00")) for r in recs)
        self.assertLess(oldest, since + timedelta(days=30))

    def test_rest_of_window_answered_covers_the_whole_window_and_is_not_partial(self):
        # One post every 10 days: the rest of the window holds about 64 posts, under the 100 limit.
        self.check_covers_whole_window(step_days=10)

    def test_rest_of_window_answered_with_a_full_page_is_not_reported_as_refused(self):
        # One post every 5 days: the rest of the window holds about 126 posts, so the archive answers it
        # (no 422 at all) with a full 100-post page. The issue says an answered rest-of-window request
        # covers the window and is not partial: no carry-on that could run out of budget and then blame a
        # refusal that never happened.
        self.check_covers_whole_window(step_days=5, full_page=True)

    def test_sweep_mode_keeps_the_whole_window_first(self):
        # Issue text: sweep mode is frozen. Not a "Done when" line; checked as an extra.
        since = common.parse_since("24m", datetime.now(timezone.utc))
        clock = FakeClock()
        arch = FakeArchive(clock)
        with mock.patch.object(collect_reddit, "get_json", side_effect=arch), \
             mock.patch.object(collect_reddit.time, "sleep", side_effect=clock.sleep), \
             mock.patch.object(collect_reddit.time, "monotonic", side_effect=clock.monotonic):
            collect_reddit.fetch_posts(object(), make_cfg(), "export", since, ["x"], 100)
        first = arch.calls[0][1]
        self.assertEqual(int(first["after"]), int(since.timestamp()))
        self.assertNotIn("before", first)


class OfflineTrendTests(unittest.TestCase):
    """Done when: a partial source's trend line names the date reached and prints `-` for half-years before
    it, meta.trend_partial has the date; a full source's line is unchanged."""

    def run_search(self, max_days, budget=40):
        clock = FakeClock()
        arch = FakeArchive(clock, max_days)
        with mock.patch.object(collect_reddit, "get_json", side_effect=arch), \
             mock.patch.object(collect_reddit.time, "sleep", side_effect=clock.sleep), \
             mock.patch.object(collect_reddit.time, "monotonic", side_effect=clock.monotonic), \
             mock.patch.object(common, "load_env"):
            result = ppf.run_search(make_cfg(slice_budget_seconds=budget), "export", ["rd"], "24m", True, 30,
                                    None, None, store=ppf.Store(":memory:"), session=object(),
                                    subreddits=["x"], trend=True)
        return result, arch

    def test_partial_line_names_date_dashes_earlier_half_years_and_meta_has_trend_partial(self):
        result, arch = self.run_search(max_days=100)
        meta = result["meta"]
        self.assertIn("trend_partial", meta)
        date = meta["trend_partial"]["reddit"]
        oldest = min(int(p["after"]) for p in answered(arch))
        self.assertEqual(date, datetime.fromtimestamp(oldest, tz=timezone.utc).date().isoformat())
        line = [l for l in ppf.trend_lines(meta) if l.startswith("reddit")][0]
        self.assertTrue(line.startswith(f"reddit (partial: back to {date}): "), line)
        cut = datetime.fromisoformat(date).replace(tzinfo=timezone.utc)
        for label, n in meta["trend"]["reddit"].items():
            shown = re.search(rf"{label} (\S+?)(,|$)", line).group(1)
            if ppf.half_year_end(label) <= cut:
                self.assertEqual(shown, "-", f"{label} ends before {date}: {line}")
            else:
                self.assertEqual(shown, str(n), line)
        self.assertIn(" -", line)
        for text in (ppf.format_md(result), ppf.format_compact(result)):
            self.assertIn(f"reddit (partial: back to {date})", text)
        self.assertEqual(json.loads(ppf.format_json(result))["meta"]["trend_partial"], {"reddit": date})

    def test_full_source_line_is_unchanged(self):
        result, _ = self.run_search(max_days=None)
        meta = result["meta"]
        self.assertNotIn("trend_partial", meta)
        line = [l for l in ppf.trend_lines(meta) if l.startswith("reddit")][0]
        expected = "reddit: " + ", ".join(f"{k} {v}" for k, v in meta["trend"]["reddit"].items())
        self.assertEqual(line, expected)
        self.assertNotIn("-", line.split(": ", 1)[1])
        self.assertNotIn("partial", ppf.format_md(result).split("Trend", 1)[1].split("\n\n")[0])

    def test_full_source_beside_a_partial_one_is_unchanged(self):
        meta = {"trend": {"reddit": {"2025H2": 0, "2026H1": 3, "2026H2": 9},
                          "hackernews": {"2025H2": 0, "2026H1": 2, "2026H2": 1}},
                "trend_outside": {}, "trend_partial": {"reddit": "2026-03-01"}}
        lines = ppf.trend_lines(meta)
        self.assertEqual(lines[0], "reddit (partial: back to 2026-03-01): 2025H2 -, 2026H1 3, 2026H2 9")
        self.assertEqual(lines[1], "hackernews: 2025H2 0, 2026H1 2, 2026H2 1")


class DocsDescribeNewOrderAndTrendMark(unittest.TestCase):
    """Done when: docs/sources.md (the rd row, the Arctic Shift rate-limit paragraph), docs/scoring.md (Output),
    README, config.yaml comments on the slice keys and the skill describe the new order and the trend mark."""

    @staticmethod
    def read(name):
        return (ROOT / name).read_text(encoding="utf-8")

    def line_starting(self, text, prefix):
        found = [l for l in text.splitlines() if l.startswith(prefix)]
        self.assertTrue(found, prefix)
        return found[0]

    def test_sources_md_rd_row_describes_newest_slice_then_rest(self):
        row = self.line_starting(self.read("docs/sources.md"), "| `rd` |")
        self.assertRegex(row, r"newest (90-day|`?slice_days`?) slice first")
        self.assertIn("rest of the window", row)

    def test_sources_md_rate_limit_paragraph_describes_newest_slice_then_rest(self):
        para = self.line_starting(self.read("docs/sources.md"), "Rate limits as checked")
        arctic = para[para.index("Arctic Shift"):]
        self.assertRegex(arctic, r"newest")
        self.assertIn("rest of the window", arctic)
        self.assertRegex(arctic, r"from the first request|first request")

    def test_scoring_md_output_describes_trend_mark(self):
        out = self.line_starting(self.read("docs/scoring.md"), "5. **Output.**")
        self.assertIn("partial: back to", out)
        self.assertIn("trend_partial", out)

    def test_readme_describes_new_order_and_trend_mark(self):
        text = self.read("README.md")
        self.assertRegex(text, r"newest 90 days first")
        self.assertIn("rest of the window", text)
        self.assertIn("partial: back to", text)
        self.assertIn("trend_partial", text)

    def test_config_yaml_slice_comments_describe_new_order_and_trend_mark(self):
        text = self.read("config.yaml")
        start = text.index("reddit:")
        key = re.search(r"^\s*slice_budget_seconds\s*:", text[start:], re.M)
        block = text[start:start + key.end()]
        comments = "\n".join(l for l in block.splitlines() if l.strip().startswith("#"))
        self.assertRegex(comments, r"newest slice_days slice first")
        self.assertIn("rest of the window", comments)
        self.assertIn("partial: back to", comments)

    def test_skill_describes_new_order_and_trend_mark(self):
        # The trend lines moved from SKILL.md to references/output.md in issue #168 (checked below).
        text = self.read("docs/skill/references/sources.md")
        self.assertRegex(text, r"newest 90 days first")
        self.assertIn("rest of the window", text)
        text = self.read("docs/skill/references/output.md")
        self.assertIn("partial: back to", text)
        self.assertIn("trend_partial", text)


if __name__ == "__main__":
    unittest.main()
