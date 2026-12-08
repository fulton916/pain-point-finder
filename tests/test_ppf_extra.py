# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Extra tests for ppf.py output formatting and small helpers. Pure functions, no network."""

import argparse
import unittest
from datetime import datetime, timezone

import ppf


def meta(**over):
    m = {
        "query": "q", "sources": ["hackernews"], "since": "24m", "since_date": "2024-01-01",
        "generated": "2026-01-01T00:00:00+00:00", "requests_sent": 0,
        "per_source": {"hackernews": {"records": 1, "from_cache": False}},
        "records": 1, "rows": 1, "shown": 1, "merges": 0, "dropped": 0, "store_totals": {},
        "note": "NOTE.", "attribution": [],
    }
    m.update(over)
    return m


def row(**over):
    r = {
        "rank": 1, "title": "A title", "best_url": "http://x/1", "source_count": 1, "sources": "hackernews",
        "top_normalized_score": 1.0, "raw_score": 10, "comments": 3, "latest_activity": "2026-01-01",
        "status": "", "evidence_label": "Moderate", "final_score": 1.0, "best_source": "hackernews",
        "snippet": "",
    }
    r.update(over)
    return r


class FormatMdTests(unittest.TestCase):
    def test_brackets_in_title_escaped(self):
        out = ppf.format_md({"meta": meta(), "rows": [row(title="[SOLVED] foo [bar]")]})
        self.assertIn("**[\\[SOLVED\\] foo \\[bar\\]](http://x/1)**", out)

    def test_no_results(self):
        out = ppf.format_md({"meta": meta(rows=0, shown=0), "rows": []})
        self.assertTrue(out.endswith("No results."))

    def test_units_and_multi_source_join(self):
        out = ppf.format_md({"meta": meta(), "rows": [
            row(sources="github;hackernews", best_source="github", raw_score=7, comments=2)]})
        self.assertIn("github + hackernews", out)
        self.assertIn("7 reactions", out)
        self.assertIn("2 comments", out)

    def test_comment_unit_for_stackexchange(self):
        out = ppf.format_md({"meta": meta(), "rows": [
            row(sources="stackexchange", best_source="stackexchange", comments=4)]})
        self.assertIn("4 answers", out)

    def test_blank_score_and_comments_omitted_and_no_date(self):
        out = ppf.format_md({"meta": meta(), "rows": [row(raw_score="", comments="", latest_activity="")]})
        self.assertIn("no date", out)
        self.assertNotIn("points", out)
        self.assertNotIn("comments", out)

    def test_zero_score_still_shown(self):
        out = ppf.format_md({"meta": meta(), "rows": [row(raw_score=0, comments=0)]})
        self.assertIn("0 points", out)
        self.assertIn("0 comments", out)

    def test_unknown_source_unit_defaults_to_score(self):
        out = ppf.format_md({"meta": meta(), "rows": [row(sources="other", best_source="other")]})
        self.assertIn("10 score", out)

    def test_status_and_snippet_and_attribution(self):
        out = ppf.format_md({"meta": meta(attribution=["CC BY-SA."]),
                             "rows": [row(status="Open", snippet="some words")]})
        self.assertIn("Open", out)
        self.assertIn("   some words", out)
        self.assertIn("CC BY-SA.", out)

    def test_trend_section_only_with_trend(self):
        self.assertNotIn(ppf.TREND_HEADING, ppf.format_md({"meta": meta(), "rows": [row()]}))
        m = meta(trend={"hackernews": {"2025H1": 2}}, trend_outside={"hackernews": 1})
        out = ppf.format_md({"meta": m, "rows": [row()]})
        self.assertIn(ppf.TREND_HEADING, out)
        self.assertIn("- hackernews: 2025H1 2, outside the window or undated 1", out)


class FormatCompactTests(unittest.TestCase):
    def test_pipes_and_newlines_in_cells_flattened(self):
        out = ppf.format_compact({"meta": meta(), "rows": [
            row(title="a | b\n  c", status="x|y", best_url="http://x/?a=1|2")]})
        line = out.splitlines()[-1]
        self.assertEqual(line.split(" | ")[5], "a / b c")
        self.assertEqual(line.split(" | ")[4], "x/y")
        self.assertEqual(len(line.split(" | ")), 7)

    def test_missing_fields_become_dash(self):
        out = ppf.format_compact({"meta": meta(), "rows": [row(raw_score="", latest_activity="", status="")]})
        cols = out.splitlines()[-1].split(" | ")
        self.assertEqual(cols[2], "-")
        self.assertEqual(cols[3], "-")
        self.assertEqual(cols[4], "-")

    def test_zero_score_not_dash(self):
        out = ppf.format_compact({"meta": meta(), "rows": [row(raw_score=0)]})
        self.assertEqual(out.splitlines()[-1].split(" | ")[2], "0 points")

    def test_no_rows_has_no_column_header(self):
        out = ppf.format_compact({"meta": meta(), "rows": []})
        self.assertNotIn(ppf.COMPACT_COLUMNS, out)
        self.assertTrue(out.endswith("No results."))

    def test_header_has_column_line_when_rows(self):
        out = ppf.format_compact({"meta": meta(), "rows": [row()]})
        self.assertIn(ppf.COMPACT_COLUMNS, out.splitlines())


class SourceLineTests(unittest.TestCase):
    def test_failed_cached_and_note(self):
        m = meta(per_source={
            "reddit": {"records": 0, "from_cache": False, "error": "HTTP 500"},
            "hackernews": {"records": 4, "from_cache": True, "note": "Searched r/x."},
        })
        line = ppf.source_line(m)
        self.assertIn("reddit (failed: HTTP 500)", line)
        self.assertIn("hackernews (4 records, cache; Searched r/x)", line)


class HelperTests(unittest.TestCase):
    def test_parse_sources_aliases_dedupe_order(self):
        self.assertEqual(ppf.parse_sources("github, HN,hackernews,,reddit"), ["gh", "hn", "rd"])

    def test_parse_sources_errors(self):
        with self.assertRaises(ValueError):
            ppf.parse_sources("nope")
        with self.assertRaises(ValueError):
            ppf.parse_sources(" , ")

    def test_snippet_collapses_whitespace_and_truncates(self):
        self.assertEqual(ppf.snippet("a \n\n b", 50), "a b")
        self.assertEqual(ppf.snippet(None, 5), "")
        out = ppf.snippet("word " * 20, 20)
        self.assertLessEqual(len(out), 20)
        self.assertTrue(out.endswith("..."))

    def test_half_year_boundaries(self):
        utc = timezone.utc
        self.assertEqual(ppf.half_year(datetime(2025, 6, 30, tzinfo=utc)), "2025H1")
        self.assertEqual(ppf.half_year(datetime(2025, 7, 1, tzinfo=utc)), "2025H2")

    def test_half_years_spans_year_end(self):
        utc = timezone.utc
        got = ppf.half_years(datetime(2024, 11, 1, tzinfo=utc), datetime(2025, 8, 1, tzinfo=utc))
        self.assertEqual(got, ["2024H2", "2025H1", "2025H2"])

    def test_trend_buckets_outside_and_undated(self):
        utc = timezone.utc
        since, now = datetime(2025, 1, 1, tzinfo=utc), datetime(2025, 12, 1, tzinfo=utc)
        recs = [
            {"source": "s", "created_at": "2025-02-01", "last_activity": ""},
            {"source": "s", "created_at": "", "last_activity": "2025-09-01"},
            {"source": "s", "created_at": "2020-01-01", "last_activity": "2025-09-01"},
            {"source": "s", "created_at": "", "last_activity": ""},
        ]
        buckets, outside = ppf.trend_buckets(recs, ["s", "t"], since, now)
        self.assertEqual(buckets["s"], {"2025H1": 1, "2025H2": 1})
        self.assertEqual(outside, {"s": 2, "t": 0})
        self.assertEqual(buckets["t"], {"2025H1": 0, "2025H2": 0})

    def test_trend_lines_omit_zero_outside(self):
        lines = ppf.trend_lines({"trend": {"a": {"2025H1": 1}}, "trend_outside": {"a": 0}})
        self.assertEqual(lines, ["a: 2025H1 1"])
        self.assertEqual(ppf.trend_lines({}), [])

    def test_format_history(self):
        self.assertEqual(ppf.format_history([]), "No searches stored yet.")
        out = ppf.format_history([{"fetched_at": "t", "query": "q", "sources": ["a", "b"], "since": "", "records": 3}])
        self.assertEqual(out.splitlines()[1], "t | q | a,b | - | 3")

    def test_positive_int(self):
        self.assertEqual(ppf.positive_int("3"), 3)
        with self.assertRaises(argparse.ArgumentTypeError):
            ppf.positive_int("0")

    def test_search_scope_defaults_and_overrides(self):
        cfg = {"github": {"search_repos": ["a/b"]}, "hacker_news": {"title_only": False}}
        self.assertEqual(ppf.search_scope(cfg, "24m", None, None),
                         "since=24m|repos=a/b|title_only=False|site=auto|subreddits=auto|apps=auto|hn_retry=off|se_match=terms|no_fallback|gr_desc_max=1000")
        s = ppf.search_scope(cfg, "1y", ["x/y"], True, site="cooking", subreddits=["a", "b"], apps=["1"])
        self.assertIn("repos=x/y|title_only=True|site=cooking|subreddits=a,b|apps=1", s)
        # An explicit empty list is different from "auto".
        self.assertIn("subreddits=|", ppf.search_scope(cfg, "1y", None, None, subreddits=[]))

    def test_build_parser_rejects_both_title_flags(self):
        with self.assertRaises(SystemExit):
            ppf.build_parser().parse_args(["search", "q", "--title-only", "--no-title-only"])


if __name__ == "__main__":
    unittest.main()
