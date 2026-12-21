# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #47 (IdeaExchange broken in every fresh clone or worktree), one class per
"Done when" line plus one for the issue #31 behaviour that must be kept. No network: the ie source is a
local CSV, and every test points the config at temp files, so the real data/ideaexchange.csv is never
written and no data/raw folder is made in the repo.  Run:  python -m unittest -v"""

from __future__ import annotations

import csv
import os
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

os.environ["PPF_IE_EXPORTS_DIR"] = ""  # never read the real exports on this machine (issue #102)
os.environ["PPF_IE_LOCAL_CSV"] = ""  # nor the full list kept on this machine (issue #102)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import common  # noqa: E402
import import_ideaexchange as ie  # noqa: E402
import ppf  # noqa: E402
from store import Store  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
REAL_CSV = REPO / "data" / "ideaexchange.csv"
HEADER = ["title", "url", "points", "votes", "status", "posted_date", "comments", "substatus"]
SINCE_2025 = datetime(2025, 6, 1, tzinfo=timezone.utc)

FLOW_ROWS = [
    ["Flow debug logs should show variable values", "https://ideas.example.com/f1", "12000", "1200", "Open",
     "2012-05-01", "40", "On Roadmap"],
    ["Allow Flow to run in system context", "https://ideas.example.com/f2", "6000", "600", "Delivered",
     "2010-02-03", "", ""],
    ["Mass edit list views", "https://ideas.example.com/m1", "30000", "3000", "Open", "2008-01-01", "", ""],
]


def write_csv(path: Path, rows) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        w.writerows(rows)


def temp_cfg(tmp: Path, csv_path: Path) -> dict:
    """The real config, with the CSV, raw_dir and store moved into a temp folder."""
    cfg = common.load_config()
    cfg["paths"]["raw_dir"] = str(tmp / "raw")
    cfg["paths"]["store"] = str(tmp / "evidence.db")
    cfg["ideaexchange"]["csv_path"] = str(csv_path)
    return cfg


def cli_json(cfg: dict, argv: list[str]) -> dict:
    """`python ppf.py <argv> --format json` in-process with the given config; returns the parsed JSON."""
    out = io.StringIO()
    with mock.patch.object(ppf.common, "load_config", return_value=cfg), redirect_stdout(out):
        rc = ppf.main(argv + ["--format", "json"])
    if rc != 0:
        raise AssertionError(f"ppf.main returned {rc}: {out.getvalue()}")
    return json.loads(out.getvalue())


class FreshWorktreeReturnsRowsWithoutTheImporter(unittest.TestCase):
    """Done when: In a fresh worktree with no data/raw/, `python ppf.py search "flow" --sources ie --refresh`
    returns the IdeaExchange row(s) without running the importer first."""

    @classmethod
    def setUpClass(cls):
        # A "fresh clone": the committed code, config and CSV only. No data/raw, no .env, no evidence.db.
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name) / "clone"
        (cls.root / "data").mkdir(parents=True)
        for py in REPO.glob("*.py"):
            shutil.copy2(py, cls.root / py.name)
        shutil.copy2(REPO / "config.yaml", cls.root / "config.yaml")
        shutil.copy2(REAL_CSV, cls.root / "data" / "ideaexchange.csv")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_cli(self, *args: str) -> tuple[subprocess.CompletedProcess, dict]:
        proc = subprocess.run([sys.executable, "ppf.py", "search", *args, "--format", "json"], cwd=self.root,
                              env={**os.environ, "PPF_IE_EXPORTS_DIR": "", "PPF_IE_LOCAL_CSV": "data/ideaexchange_local.csv"},
                              capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc, json.loads(proc.stdout)

    def test_fresh_clone_search_flow_sources_ie_refresh_returns_rows(self):
        self.assertFalse((self.root / "data" / "raw").exists())
        _, result = self.run_cli("flow", "--sources", "ie", "--refresh")
        self.assertGreaterEqual(len(result["rows"]), 1)
        self.assertTrue(all("flow" in r["title"].lower() for r in result["rows"]))
        self.assertTrue(all(r["best_source"] == "ideaexchange" for r in result["rows"]))
        self.assertTrue(all(r["best_url"].startswith("https://ideas.salesforce.com/") for r in result["rows"]))

    def test_fresh_clone_header_has_no_run_the_importer_note(self):
        _, result = self.run_cli("flow", "--sources", "ie", "--refresh")
        note = result["meta"]["note"] + json.dumps(result["meta"]["per_source"])
        self.assertNotIn("not found", note)
        # Issue #102: a fresh clone has no full list, so the header warns and says how to rebuild it with
        # --merge; it never asks for the old import step (issue #47).
        self.assertNotRegex(note, r"import_ideaexchange(?!\.py --merge)")
        self.assertIn("WARNING: the full list (ideaexchange_local.csv) is missing", note)
        self.assertNotIn("error", result["meta"]["per_source"]["ideaexchange"])

    def test_fresh_clone_search_does_not_need_or_make_the_jsonl(self):
        self.run_cli("flow", "--sources", "ie", "--refresh")
        self.assertFalse((self.root / "data" / "raw" / "ideaexchange.jsonl").exists())

    def test_in_process_search_with_no_raw_dir_returns_the_csv_rows(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            csv_path = tmp / "ideaexchange.csv"
            write_csv(csv_path, FLOW_ROWS)
            cfg = temp_cfg(tmp, csv_path)
            with mock.patch.object(ie, "import_csv") as imp, mock.patch.object(ie, "main") as imp_main:
                result = cli_json(cfg, ["search", "flow", "--sources", "ie", "--refresh"])
            imp.assert_not_called()
            imp_main.assert_not_called()
            self.assertEqual(sorted(r["best_url"] for r in result["rows"]),
                             ["https://ideas.example.com/f1", "https://ideas.example.com/f2"])
            self.assertFalse((tmp / "raw").exists())


class CsvEditIsPickedUpOnTheNextSearch(unittest.TestCase):
    """Done when: Editing the CSV is picked up on the next search (no stale JSONL)."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmp_dir.name)
        self.csv_path = self.tmp / "ideaexchange.csv"
        write_csv(self.csv_path, FLOW_ROWS)
        self.cfg = temp_cfg(self.tmp, self.csv_path)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_plain_search_without_refresh_sees_an_added_row(self):
        first = cli_json(self.cfg, ["search", "flow debug", "--sources", "ie"])
        self.assertEqual([r["best_url"] for r in first["rows"]], ["https://ideas.example.com/f1"])
        write_csv(self.csv_path, FLOW_ROWS + [["Flow debug in production orgs", "https://ideas.example.com/f3",
                                               "2000", "200", "Open", "2014-01-01", "", ""]])
        second = cli_json(self.cfg, ["search", "flow debug", "--sources", "ie"])  # within cache_hours, no --refresh
        self.assertEqual(sorted(r["best_url"] for r in second["rows"]),
                         ["https://ideas.example.com/f1", "https://ideas.example.com/f3"])
        self.assertFalse(second["meta"]["per_source"]["ideaexchange"]["from_cache"])

    def test_plain_search_without_refresh_sees_a_changed_vote_count_and_status(self):
        cli_json(self.cfg, ["search", "flow debug", "--sources", "ie"])
        edited = [list(r) for r in FLOW_ROWS]
        edited[0][3] = "4321"
        edited[0][4] = "Delivered"
        write_csv(self.csv_path, edited)
        second = cli_json(self.cfg, ["search", "flow debug", "--sources", "ie"])
        self.assertEqual(second["rows"][0]["raw_score"], 4321)
        self.assertEqual(second["rows"][0]["status"], "Delivered")

    def test_plain_search_without_refresh_drops_a_removed_row(self):
        cli_json(self.cfg, ["search", "flow", "--sources", "ie"])
        write_csv(self.csv_path, FLOW_ROWS[1:])
        second = cli_json(self.cfg, ["search", "flow", "--sources", "ie"])
        self.assertEqual([r["best_url"] for r in second["rows"]], ["https://ideas.example.com/f2"])

    def test_a_stale_jsonl_in_raw_dir_never_answers(self):
        raw = self.tmp / "raw"
        raw.mkdir()
        stale = common.make_record(source="ideaexchange", url="https://ideas.example.com/stale",
                                   title="Flow debug stale row", body="", score=99999, comments="", views="",
                                   created_at="2007-01-01", last_activity="", status="Open",
                                   fetched_at="2026-01-01T00:00:00+00:00")
        common.write_jsonl(str(raw / "ideaexchange.jsonl"), [stale])
        result = cli_json(self.cfg, ["search", "flow debug", "--sources", "ie", "--refresh"])
        self.assertEqual([r["best_url"] for r in result["rows"]], ["https://ideas.example.com/f1"])

    def test_edit_in_a_fresh_clone_subprocess_shows_without_refresh(self):
        """The real command twice in a copied clone, with its on-disk store and 24-hour cache."""
        root = self.tmp / "clone"
        (root / "data").mkdir(parents=True)
        for py in REPO.glob("*.py"):
            shutil.copy2(py, root / py.name)
        shutil.copy2(REPO / "config.yaml", root / "config.yaml")
        clone_csv = root / "data" / "ideaexchange.csv"
        write_csv(clone_csv, FLOW_ROWS)

        def run():
            # An inherited empty variable can disappear on Windows, exposing real Downloads to the clone.
            env = {**os.environ, "PPF_IE_EXPORTS_DIR": str(root / "downloads"),
                   "PPF_IE_LOCAL_CSV": str(root / "data" / "ideaexchange_local.csv")}
            p = subprocess.run([sys.executable, "ppf.py", "search", "flow debug", "--sources", "ie", "--format",
                                "json"], cwd=root, env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)

        self.assertEqual(len(run()["rows"]), 1)
        write_csv(clone_csv, FLOW_ROWS + [["Flow debug for screen flows", "https://ideas.example.com/f4", "",
                                           "70", "Open", "2016-01-01", "", ""]])
        self.assertEqual(sorted(r["best_url"] for r in run()["rows"]),
                         ["https://ideas.example.com/f1", "https://ideas.example.com/f4"])


class UnitTestCoversMissingJsonl(unittest.TestCase):
    """Done when: A unit test covers the missing-JSONL case."""

    def test_search_with_raw_dir_absent_returns_csv_rows_and_no_note(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            csv_path = tmp / "ideaexchange.csv"
            write_csv(csv_path, FLOW_ROWS)
            cfg = {"topic": "Salesforce", "paths": {"raw_dir": str(tmp / "raw")},
                   "ideaexchange": {"csv_path": str(csv_path)}}
            info, notes = [], []
            rows = ie.search(None, cfg, "flow", SINCE_2025, info=info, notes=notes)
            self.assertEqual([r["url"] for r in rows], ["https://ideas.example.com/f1", "https://ideas.example.com/f2"])
            self.assertEqual(notes, [])
            self.assertFalse((tmp / "raw").exists())


class Issue31BehaviourIsKept(unittest.TestCase):
    """Kept from issue #31: --since not applied and the header says so; topic word skipped; substatus in the
    snippet; a missing CSV is a header note, not a crash. Config path from ideaexchange.csv_path."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmp_dir.name)
        self.csv_path = self.tmp / "ideaexchange.csv"
        write_csv(self.csv_path, FLOW_ROWS)
        self.cfg = temp_cfg(self.tmp, self.csv_path)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_since_is_not_applied_and_the_header_says_so(self):
        result = cli_json(self.cfg, ["search", "flow", "--sources", "ie", "--since", "1m", "--refresh"])
        self.assertEqual(len(result["rows"]), 2)  # posted 2010 and 2012
        self.assertIn(ie.NOT_DATE_FILTERED, result["meta"]["note"])

    def test_topic_word_salesforce_is_skipped(self):
        result = cli_json(self.cfg, ["search", "salesforce flow debug", "--sources", "ie", "--refresh"])
        self.assertEqual([r["best_url"] for r in result["rows"]], ["https://ideas.example.com/f1"])

    def test_substatus_is_in_the_snippet(self):
        result = cli_json(self.cfg, ["search", "flow debug", "--sources", "ie", "--refresh"])
        self.assertIn("sub-status: On Roadmap", result["rows"][0]["snippet"])

    def test_missing_csv_is_a_header_note_not_a_crash(self):
        self.cfg["ideaexchange"]["csv_path"] = str(self.tmp / "nope.csv")
        result = cli_json(self.cfg, ["search", "flow", "--sources", "ie", "--refresh"])
        self.assertEqual(result["rows"], [])
        self.assertIn("nope.csv not found", result["meta"]["note"])
        self.assertNotIn("error", result["meta"]["per_source"]["ideaexchange"])

    def test_csv_path_comes_from_config(self):
        other = self.tmp / "other.csv"
        write_csv(other, [["Flow builder dark mode", "https://ideas.example.com/o1", "", "10", "Open",
                           "2015-01-01", "", ""]])
        self.cfg["ideaexchange"]["csv_path"] = str(other)
        result = cli_json(self.cfg, ["search", "flow", "--sources", "ie", "--refresh"])
        self.assertEqual([r["best_url"] for r in result["rows"]], ["https://ideas.example.com/o1"])

    def test_real_csv_is_left_unchanged_by_a_search(self):
        before = REAL_CSV.read_bytes()
        self.cfg["ideaexchange"]["csv_path"] = str(REAL_CSV)
        cli_json(self.cfg, ["search", "flow", "--sources", "ie", "--refresh"])
        self.assertEqual(REAL_CSV.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
