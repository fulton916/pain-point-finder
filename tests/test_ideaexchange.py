# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Tests for import_ideaexchange.py search and the substatus column (issue #31).  Run:  python -m unittest -v"""

from __future__ import annotations

import csv
import os
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timezone
from pathlib import Path

os.environ["PPF_IE_EXPORTS_DIR"] = ""  # never read the real exports on this machine (issue #102)
os.environ["PPF_IE_LOCAL_CSV"] = ""  # nor the full list kept on this machine (issue #102)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import import_ideaexchange as ie  # noqa: E402
import ppf  # noqa: E402
from common import ROOT, make_record, write_jsonl  # noqa: E402

SINCE_2024 = datetime(2024, 11, 27, tzinfo=timezone.utc)


def idea(url, title, votes, created="2007-04-19", status="Open", body=""):
    return make_record(
        source="ideaexchange", url=url, title=title, body=body, score=votes, comments="", views="",
        created_at=created, last_activity="", status=status, fetched_at="2026-11-27T00:00:00+00:00",
    )


def write_csv(path, rows):
    """rows: (title, url, points, votes, status, posted_date, comments, substatus)"""
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(ie.REQUIRED_COLUMNS + ie.OPTIONAL_COLUMNS)
        w.writerows(rows)


class SearchTests(unittest.TestCase):
    """search() reads the CSV at cfg ideaexchange.csv_path (issue #47); an absolute path keeps the test away
    from the real file, and raw_dir points at an empty folder so no JSONL exists."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.csv_path = Path(self.tmp.name) / "ideaexchange.csv"
        self.cfg = {"paths": {"raw_dir": str(Path(self.tmp.name) / "raw")}, "topic": "Salesforce",
                    "ideaexchange": {"csv_path": str(self.csv_path)}}
        write_csv(self.csv_path, [
            ("Schedule Reports as Attachments", "https://ideas.example.com/1", "93080", "9376", "Delivered", "2009-01-08", "", ""),
            ("Increase the limit on the number of reports", "https://ideas.example.com/2", "95040", "9608", "In Development",
             "2015-03-05", "", "Building"),
            ("Inline Editing for Related Lists", "https://ideas.example.com/3", "90380", "9060", "Open", "2007-10-05", "", ""),
        ])

    def tearDown(self):
        self.tmp.cleanup()

    def test_since_is_ignored_rows_posted_before_the_window_are_returned(self):
        rows = ie.search(None, self.cfg, "reports", SINCE_2024)
        self.assertEqual([r["score"] for r in rows], [9608, 9376])

    def test_info_sentence_says_rows_are_not_date_filtered(self):
        info: list[str] = []
        ie.search(None, self.cfg, "reports", SINCE_2024, info=info, notes=[])
        self.assertEqual(info[1:], ["IdeaExchange rows are not date-filtered (the CSV has posted dates only)."])
        self.assertRegex(info[0], r"^IdeaExchange: searched \d+ of about 48,803 ideas\.$")

    def test_topic_word_is_skipped_so_salesforce_reports_means_reports(self):
        rows = ie.search(None, self.cfg, "salesforce reports", SINCE_2024)
        self.assertEqual(len(rows), 2)
        self.assertEqual(ie.search(None, dict(self.cfg, topic="Other"), "salesforce reports", SINCE_2024), [])

    def test_every_other_word_must_still_match(self):
        self.assertEqual(ie.search(None, self.cfg, "reports attachments", SINCE_2024)[0]["score"], 9376)
        self.assertEqual(ie.search(None, self.cfg, "reports nowhere", SINCE_2024), [])

    def test_missing_jsonl_is_fine_rows_come_from_the_csv(self):
        """Issue #47: a fresh clone has no data/raw/ideaexchange.jsonl; search still answers, writes no file."""
        self.assertFalse((Path(self.tmp.name) / "raw" / "ideaexchange.jsonl").exists())
        notes: list[str] = []
        rows = ie.search(None, self.cfg, "reports", SINCE_2024, notes=notes)
        self.assertEqual(len(rows), 2)
        self.assertEqual(notes, [])
        self.assertEqual(rows[0]["source"], "ideaexchange")
        self.assertEqual(rows[0]["body"], "points: 95040; sub-status: Building")
        self.assertEqual(rows[0]["status"], "In Development")
        self.assertFalse((Path(self.tmp.name) / "raw").exists())

    def test_a_stale_jsonl_is_ignored(self):
        """An old imported file must never answer instead of the CSV."""
        raw = Path(self.tmp.name) / "raw"
        raw.mkdir()
        write_jsonl(str(raw / "ideaexchange.jsonl"), [idea("https://ideas.example.com/9", "Old reports row", 1)])
        self.assertEqual([r["url"] for r in ie.search(None, self.cfg, "reports", SINCE_2024)],
                         ["https://ideas.example.com/2", "https://ideas.example.com/1"])

    def test_an_edit_to_the_csv_shows_up_on_the_next_search(self):
        self.assertEqual(len(ie.search(None, self.cfg, "dashboards", SINCE_2024)), 0)
        write_csv(self.csv_path, [("Dynamic Dashboards for everyone", "https://ideas.example.com/7", "", "500", "Open",
                                   "2008-01-01", "", "")])
        rows = ie.search(None, self.cfg, "dashboards", SINCE_2024)
        self.assertEqual([r["score"] for r in rows], [500])

    def test_ppf_never_serves_ie_from_the_cache_so_an_edit_shows_on_the_next_search(self):
        """Issue #47: a plain search (no --refresh) within cache_hours still reads the CSV again."""
        from common import load_config
        from store import Store
        cfg = load_config()
        cfg["paths"]["raw_dir"] = self.cfg["paths"]["raw_dir"]
        cfg["ideaexchange"]["csv_path"] = str(self.csv_path)
        self.assertTrue(ie.LOCAL)
        store = Store(":memory:")
        try:
            def run():
                return ppf.run_search(cfg, "dashboards", ["ie"], "24m", refresh=False, limit=30, repos=None, title_only=None,
                                      store=store, session=object())
            first = run()
            self.assertEqual(first["rows"], [])
            write_csv(self.csv_path, [("Dynamic Dashboards for everyone", "https://ideas.example.com/7", "", "500",
                                       "Open", "2008-01-01", "", "")])
            second = run()
            self.assertEqual([r["best_url"] for r in second["rows"]], ["https://ideas.example.com/7"])
            self.assertFalse(second["meta"]["per_source"]["ideaexchange"]["from_cache"])
        finally:
            store.close()

    def test_missing_csv_returns_nothing_and_says_why_in_notes_not_info(self):
        info: list[str] = []
        notes: list[str] = []
        cfg = dict(self.cfg, ideaexchange={"csv_path": "data/none.csv"})
        self.assertEqual(ie.search(None, cfg, "reports", SINCE_2024, info=info, notes=notes), [])
        self.assertEqual(info, [])
        self.assertEqual(notes, ["ideaexchange skipped: data/none.csv not found; make it by hand (see README)."])

    def test_csv_missing_a_column_is_a_note_not_a_crash(self):
        with open(self.csv_path, "w", encoding="utf-8", newline="") as f:
            f.write("title,url\nA reports idea,https://ideas.example.com/1\n")
        notes: list[str] = []
        self.assertEqual(ie.search(None, self.cfg, "reports", SINCE_2024, notes=notes), [])
        self.assertEqual(len(notes), 1)
        self.assertIn("missing columns", notes[0])

    def test_a_csv_that_cannot_be_read_is_a_note_not_a_crash(self):
        """Excel locks an open file on Windows; a search must still answer from the other sources."""
        notes: list[str] = []
        with mock.patch("builtins.open", side_effect=PermissionError(13, "Permission denied")):
            self.assertEqual(ie.search(None, self.cfg, "reports", SINCE_2024, notes=notes), [])
        self.assertEqual(len(notes), 1)
        self.assertIn("could not read", notes[0])
        self.assertIn("PermissionError", notes[0])

    def test_import_csv_still_stops_on_a_missing_column(self):
        with open(self.csv_path, "w", encoding="utf-8", newline="") as f:
            f.write("title,url\n")
        with self.assertRaises(SystemExit):
            ie.import_csv(self.csv_path, str(Path(self.tmp.name) / "out.jsonl"))


class SubstatusTests(unittest.TestCase):
    def row(self, **extra):
        base = {"title": "Dupe Alerts", "url": "https://ideas.example.com/13", "points": "67200", "votes": "6818",
                "status": "Delivered", "posted_date": "2006-10-05", "comments": ""}
        base.update(extra)
        return base

    def test_substatus_goes_into_the_body_after_points(self):
        rec = ie.row_to_record(self.row(substatus="Partial"), "2026-11-27T00:00:00+00:00", 2)
        self.assertEqual(rec["body"], "points: 67200; sub-status: Partial")
        self.assertEqual(rec["status"], "Delivered")

    def test_substatus_alone_when_points_are_missing(self):
        rec = ie.row_to_record(self.row(points="", substatus="Not Planned"), "2026-11-27T00:00:00+00:00", 2)
        self.assertEqual(rec["body"], "sub-status: Not Planned")

    def test_no_substatus_column_or_empty_cell_leaves_the_body_as_before(self):
        self.assertEqual(ie.row_to_record(self.row(), "2026-11-27T00:00:00+00:00", 2)["body"], "points: 67200")
        self.assertEqual(ie.row_to_record(self.row(substatus="  "), "2026-11-27T00:00:00+00:00", 2)["body"], "points: 67200")

    def test_substatus_is_optional_not_required(self):
        self.assertNotIn("substatus", ie.REQUIRED_COLUMNS)
        self.assertIn("substatus", ie.OPTIONAL_COLUMNS)

    def test_substatus_prints_under_the_row_in_markdown(self):
        result = {
            "meta": {"query": "dupe", "since": "24m", "since_date": "2024-11-27", "records": 1, "rows": 1, "merges": 0,
                     "dropped": 0, "shown": 1, "requests_sent": 0, "generated": "2026-11-27T00:00:00+00:00",
                     "note": "", "per_source": {"ideaexchange": {"records": 1, "from_cache": False}}},
            "rows": [{"rank": 1, "title": "Dupe Alerts", "best_url": "https://ideas.example.com/13",
                      "best_source": "ideaexchange", "source_count": 1, "sources": "ideaexchange",
                      "top_normalized_score": 1.0, "raw_score": 6818, "comments": "", "latest_activity": "2006-10-05",
                      "status": "Delivered", "evidence_label": "Moderate", "final_score": 0.1,
                      "snippet": "points: 67200; sub-status: Partial"}],
        }
        md = ppf.format_md(result)
        self.assertIn("**Moderate** · ideaexchange · 6818 votes · date 2006-10-05 · Delivered", md)
        self.assertIn("   points: 67200; sub-status: Partial", md)


class RealCsvTests(unittest.TestCase):
    """The checked-in CSV: 30 hand-read rows, a substatus column, no new ideas (issue #31)."""

    def setUp(self):
        with open(ROOT / "data" / "ideaexchange.csv", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            self.fieldnames = reader.fieldnames
            self.rows = list(reader)

    def test_header_is_the_documented_columns_plus_substatus(self):
        self.assertEqual(self.fieldnames, (ie.REQUIRED_COLUMNS + ie.OPTIONAL_COLUMNS)[:len(self.fieldnames)])

    def test_still_thirty_rows_with_the_main_status_in_status(self):
        self.assertEqual(len(self.rows), 30)
        self.assertTrue({r["status"] for r in self.rows} <= {"Open", "In Development", "Delivered", "Archived"})
        self.assertTrue(all(r["url"].startswith("https://ideas.salesforce.com/") for r in self.rows))

    def test_substatus_values_are_the_sites_second_status_line(self):
        allowed = {"Partial", "Complete", "Building", "Submitted", "Not Planned", "Never", "On Roadmap", "Beta Testing", ""}
        self.assertTrue({r["substatus"] for r in self.rows} <= allowed)
        self.assertIn("Partial", {r["substatus"] for r in self.rows})
        self.assertIn("Not Planned", {r["substatus"] for r in self.rows})

    def test_the_whole_file_imports_with_substatus_in_every_body(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = str(Path(tmp) / "ie.jsonl")
            self.assertEqual(ie.import_csv(ROOT / "data" / "ideaexchange.csv", out), 30)
            from common import read_jsonl
            bodies = [r["body"] for r in read_jsonl(out)]
        self.assertTrue(all("sub-status: " in b for b in bodies))


if __name__ == "__main__":
    unittest.main()
