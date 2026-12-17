# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #93 (Reddit: fewer skipped subreddits, measured). Offline: reads the notes file,
config.yaml and docs/sources.md, and runs the walk on a fake clock and a fake archive."""

from __future__ import annotations

import re
import subprocess
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import collect_reddit
from common import load_config
from tests.test_reddit_newest_slice import Archive, Clock, cfg, longer_than

ROOT = Path(__file__).resolve().parent.parent
NOTES = ROOT / "docs" / "measurements" / "reddit-refusals-2026-12-17.md"
RUN_ROW = re.compile(r"^\| (\d) \| (today \(retries 2\)|retries 4|first 30 d|both) \| (Q[123]) \|(.*)\|\s*$")


def run_rows():
    rows = []
    for line in NOTES.read_text(encoding="utf-8").splitlines():
        m = RUN_ROW.match(line)
        if m:
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            rows.append((m.group(1), m.group(2), m.group(3), cells))
    return rows


def walk(refuse, since_days, newest_first=True, **reddit):
    clock = Clock()
    arch = Archive(clock, refuse)
    since = datetime.now(timezone.utc) - timedelta(days=since_days)
    with mock.patch.object(collect_reddit, "get_json", side_effect=arch), \
         mock.patch.object(collect_reddit.time, "sleep", side_effect=clock.sleep), \
         mock.patch.object(collect_reddit.time, "monotonic", side_effect=clock.monotonic):
        got = collect_reddit.fetch_subreddit(object(), cfg(**reddit), "flow", since, "s", 100, {},
                                             newest_first=newest_first)
    return got, arch, clock


class NotesFile(unittest.TestCase):
    def test_notes_file_exists(self):
        self.assertTrue(NOTES.is_file())

    def test_36_run_rows_cover_4_settings_3_questions_3_rounds(self):
        rows = run_rows()
        self.assertEqual(len(rows), 36)
        keys = {(r[0], r[1], r[2]) for r in rows}
        self.assertEqual(len(keys), 36)  # no duplicate combination
        self.assertEqual({r[0] for r in rows}, {"1", "2", "3"})
        self.assertEqual({r[1] for r in rows}, {"today (retries 2)", "retries 4", "first 30 d", "both"})
        self.assertEqual({r[2] for r in rows}, {"Q1", "Q2", "Q3"})

    def test_every_run_row_has_rows_skipped_and_wall_time(self):
        for rnd, setting, q, cells in run_rows():
            self.assertEqual(len(cells), 8, (rnd, setting, q))
            self.assertRegex(cells[5], r"^\d+$")             # rd records
            self.assertRegex(cells[6], r"^\d+ of \d+$")      # skipped
            self.assertRegex(cells[7], r"^\d+$")             # wall seconds

    def test_summary_skipped_counts_match_the_run_rows(self):
        skipped, walks = {}, {}
        for _, setting, _, cells in run_rows():
            a, b = map(int, cells[6].split(" of "))
            skipped[setting] = skipped.get(setting, 0) + a
            walks[setting] = walks.get(setting, 0) + b
        self.assertEqual(skipped, {"today (retries 2)": 8, "retries 4": 12, "first 30 d": 12, "both": 11})
        self.assertEqual(set(walks.values()), {21})

    def test_notes_say_no_option_beat_todays_setting(self):
        text = NOTES.read_text(encoding="utf-8")
        self.assertIn("No option beat today's setting", text)
        self.assertIn("slice_retries: 2", text)


class ConfigAndDocs(unittest.TestCase):
    def test_slice_retries_still_2_and_no_first_slice_key(self):
        rd = load_config()["reddit"]
        self.assertEqual(rd["slice_retries"], 2)
        self.assertNotIn("first_slice_days", rd)
        self.assertEqual(rd["slice_budget_seconds"], 45)
        self.assertEqual(rd["slice_days"], 90)

    def test_config_comment_names_issue_93_and_the_figures(self):
        text = (ROOT / "config.yaml").read_text(encoding="utf-8")
        self.assertRegex(text, r"#\s*2 kept after issue #93 \(measured 2026-12-17")
        i = text.index("issue #93")
        block = text[i - 100:i + 600]
        self.assertIn("8 walks", block)

    def test_sources_md_names_the_date_issue_and_figures(self):
        text = (ROOT / "docs" / "sources.md").read_text(encoding="utf-8")
        i = text.index("issue #93")
        near = text[i - 100:i + 500]
        self.assertIn("2026-12-17", near)
        self.assertIn("8 walks", near)
        self.assertIn("reddit-refusals-2026-12-17.md", near)

    def test_collector_and_shared_code_unchanged_vs_main(self):
        # Sweep and the walk code are untouched on this branch (config and docs hold the change).
        try:
            out = subprocess.run(["git", "diff", "--name-only", "origin/main"], cwd=ROOT, capture_output=True,
                                 text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            self.skipTest("git unavailable")
        if out.returncode != 0:
            self.skipTest("no origin/main to compare")
        changed = set(out.stdout.split())
        for name in ("collect_reddit.py", "common.py", "merge_and_score.py", "ppf.py"):
            self.assertNotIn(name, changed)


class WalkBehaviour(unittest.TestCase):
    def test_default_walk_stops_after_3_refusals(self):
        got, arch, _ = walk(lambda p: True, 730, slice_retries=2, slice_budget_seconds=45)
        self.assertIsNone(got)
        self.assertEqual(len(arch.calls), 3)

    def test_4th_refusal_is_asked_when_slice_retries_is_3(self):
        got, arch, _ = walk(lambda p: True, 730, slice_retries=3, slice_budget_seconds=45)
        self.assertIsNone(got)
        self.assertEqual(len(arch.calls), 4)

    def test_4th_slice_that_answers_is_kept_at_retries_3_but_not_at_2(self):
        got3, _, _ = walk(longer_than(12), 730, slice_retries=3, slice_budget_seconds=45)
        got2, _, _ = walk(longer_than(12), 730, slice_retries=2, slice_budget_seconds=45)
        self.assertTrue(got3)
        self.assertIsNone(got2)

    def test_budget_caps_a_long_refusal_walk(self):
        _, arch, clock = walk(lambda p: True, 730, slice_retries=50, slice_budget_seconds=45)
        self.assertLessEqual(clock.now, 45 + 5)
        self.assertLess(len(arch.calls), 50)

    def test_sweep_mode_asks_the_whole_window_first(self):
        calls = []

        def fake(session, url, params=None, **kw):
            calls.append(dict(params))
            return {"data": []}, None

        since = datetime.now(timezone.utc) - timedelta(days=730)
        with mock.patch.object(collect_reddit, "get_json", side_effect=fake):
            collect_reddit.fetch_subreddit(object(), cfg(slice_budget_seconds=45), "flow", since, "s", 100, {},
                                           newest_first=False)
        self.assertEqual(len(calls), 1)
        self.assertNotIn("before", calls[0])
        age = (datetime.now(timezone.utc).timestamp() - calls[0]["after"]) / 86400
        self.assertAlmostEqual(age, 730, delta=1)

    def test_sweep_mode_slices_only_after_a_422_and_counts_it_as_first_refusal(self):
        got, arch, _ = walk(lambda p: True, 730, newest_first=False, slice_retries=2, slice_budget_seconds=45)
        self.assertIsNone(got)
        self.assertEqual(len(arch.calls), 3)  # whole window + 2 slices


if __name__ == "__main__":
    unittest.main()
