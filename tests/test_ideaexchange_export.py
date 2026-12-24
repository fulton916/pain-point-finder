# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Issue #102: the Chrome extension's export, the import of its files and the add-topic header line. No network:
the browser test runs the extension on a made-up page and needs Chromium (skipped where it is missing, as in CI)."""

from __future__ import annotations

import csv
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest import mock
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import import_ideaexchange as ie  # noqa: E402
import ppf  # noqa: E402
from common import ROOT, load_config  # noqa: E402

CHROMIUM = Path(os.environ.get("PPF_CHROMIUM", "D:/Cache/ms-playwright/chromium-1255/chrome-win64/chrome.exe"))
PLAYWRIGHT = Path("C:/Users/Sean/.claude/tools/node_modules/playwright")
BASE = "https://ideas.salesforce.com/s/idea/"
REAL = ["Report limit on rows", BASE + "a0BMADEUP000001AAA", "1000", "120", "Open", "2010-01-02", "5", "Submitted"]


def export_row(n, title, points="450", status="Open", sub="", date="2015-03-05", category="Platform - Lists", tail=""):
    return [title, f"{BASE}a0BMADEUP00000{n}AAA{tail}", points, status, sub, date, category]


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.csv = self.dir / "ideaexchange.csv"
        self.cfg = {"topic": "Salesforce", "ideaexchange": {"csv_path": str(self.csv), "exports_dir": str(self.dir),
                                                             "add_topic_below": 3}}
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("PPF_IE_EXPORTS_DIR", None)
        os.environ["PPF_IE_LOCAL_CSV"] = ""
        self.write(self.csv, ie.REQUIRED_COLUMNS + ["substatus"], [REAL])

    def write(self, path, header, rows):
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows([header, *rows])
        return path

    def export(self, stamp, *rows):
        return self.write(self.dir / f"ideaexchange-export-{stamp}.csv", ie.EXPORT_COLUMNS, rows)

    def merge(self, *files):
        with redirect_stdout(io.StringIO()) as out:
            ie.merge_exports(self.csv, list(files))
        with open(self.csv, encoding="utf-8", newline="") as f:
            return {r["url"][-4]: r for r in csv.DictReader(f)}, out.getvalue()


class MergeTests(Folder):
    def test_real_votes_stay_and_the_rest_follows_the_export(self):
        rows, _ = self.merge(self.export("1", export_row(1, "Report limit on rows", "2000", "Delivered", "Complete", tail="/a-slug?x=1")))
        self.assertEqual(len(rows), 1)
        row = rows["1"]
        self.assertEqual((row["votes"], row["votes_estimated"], row["comments"], row["posted_date"]), ("120", "", "5", "2010-01-02"))
        self.assertEqual((row["points"], row["status"], row["substatus"], row["category"]), ("2000", "Delivered", "Complete", "Platform - Lists"))

    def test_new_rows_are_estimated_deduped_and_refreshed(self):
        rows, out = self.merge(self.export("1", export_row(2, "New", "450"), export_row(2, "New", "450")),
                               self.export("2", export_row(2, "New", "985", sub="Submitted")))
        self.assertEqual(sorted(rows), ["1", "2"])
        self.assertEqual((rows["2"]["votes"], rows["2"]["votes_estimated"], rows["2"]["comments"]), ("98", "yes", ""))
        self.assertIn("2 of about 48,803 ideas", out)

    def text_of(self, *texts):
        """The text and its status after merging one export per (text, status), oldest first."""
        files = [self.export(str(i), export_row(2, "New") + list(t)) for i, t in enumerate(texts)]
        row = self.merge(*files)[0]["2"]
        return row["text"], row["text_status"]

    def test_the_text_is_kept_and_a_cut_off_one_never_replaces_a_full_one(self):
        cut, longer, full = ("The start...", "cut off"), ("The new start...", "cut off"), ("The start\nand the end", "full")
        self.assertEqual(self.text_of(cut), cut)
        self.assertEqual(self.text_of(cut, longer), longer)
        self.assertEqual(self.text_of(cut, full), full)
        self.assertEqual(self.text_of(full, cut), full)
        self.assertEqual(self.text_of(full, ("", "")), full)
        self.assertEqual(self.text_of(full, ("The start and the end", "full")), full, "lost its line breaks")
        self.assertEqual(self.text_of(full, ("Rewritten", "full")), ("Rewritten", "full"))

    def test_an_export_made_before_the_text_columns_still_imports_and_keeps_the_text(self):
        self.text_of(("All of it", "full"))
        old = self.write(self.dir / "ideaexchange-export-9.csv", ie.OLD_EXPORT_COLUMNS, [export_row(2, "New", "990"), export_row(3, "Newer")])
        rows, _ = self.merge(old)
        self.assertEqual((rows["2"]["points"], rows["2"]["text"], rows["2"]["text_status"]), ("990", "All of it", "full"))
        self.assertEqual((rows["3"]["text"], rows["3"]["text_status"]), ("", ""))

    def test_merging_twice_changes_nothing(self):
        f = self.export("1", export_row(2, "New"))
        self.merge(f)
        before = self.csv.read_bytes()
        self.merge(f)
        self.assertEqual(self.csv.read_bytes(), before)

    def test_empty_cells_change_nothing_and_no_points_means_no_votes(self):
        rows, _ = self.merge(self.export("1", export_row(1, "Report limit on rows", "", "", "", "", ""), export_row(2, "New", "")))
        self.assertEqual((rows["1"]["points"], rows["1"]["status"], rows["1"]["votes"]), ("1000", "Open", "120"))
        self.assertEqual((rows["2"]["votes"], rows["2"]["votes_estimated"]), ("", ""))

    def test_formula_mark_is_removed_and_foreign_links_are_left_out(self):
        bad = ["Elsewhere", "https://ideas.salesforce.com.evil.example/s/idea/a0BMADEUP000009AAA", "9", "Open", "", "", ""]
        with self.assertLogs("ppf", "WARNING"):
            rows, _ = self.merge(self.export("1", export_row(2, "'=SUM(A1)"), export_row(3, "'quoted' title"), bad))
        self.assertEqual((rows["2"]["title"], rows["3"]["title"], len(rows)), ("=SUM(A1)", "'quoted' title", 3))

    def test_a_file_that_is_no_export_stops_the_merge_and_leaves_the_csv(self):
        before = self.csv.read_bytes()
        with self.assertRaises(SystemExit):
            self.merge(self.export("1", export_row(2, "New")), self.write(self.dir / "other.csv", ["a", "b"], [["1", "2"]]))
        self.assertEqual(self.csv.read_bytes(), before)


class SearchTests(Folder):
    def search(self, query):
        info, notes = [], []
        return ie.search(None, self.cfg, query, None, info=info, notes=notes), info, notes

    def test_a_new_export_is_searched_without_a_command_and_the_csv_is_not_written(self):
        before = self.csv.read_bytes()
        self.assertEqual(len(self.search("report")[0]), 1)
        self.export("1", export_row(2, "Increase report size", "45540"))
        rows, info, _ = self.search("salesforce report")
        self.assertEqual([r["score"] for r in rows], [4554, 120])
        self.assertIn("votes estimated (points / 10)", rows[0]["body"])
        self.assertNotIn("estimated", rows[1]["body"])
        self.assertTrue(any("estimated (points / 10) for 1 of 2 ideas" in s for s in info))
        self.assertEqual(self.csv.read_bytes(), before)

    def test_a_broken_export_is_left_out_not_fatal(self):
        self.write(self.dir / "ideaexchange-export-1.csv", ["a"], [["1"]])
        self.assertEqual(len(self.search("report")[0]), 1)

    def test_no_exports_setting_or_folder_is_fine(self):
        for folder in (None, str(self.dir / "missing")):
            self.cfg["ideaexchange"]["exports_dir"] = folder
            self.assertEqual(ie.export_files(self.cfg), [])


class AddTopicTests(Folder):
    def test_below_the_threshold_gives_one_line_with_an_encoded_link(self):
        line = ie.add_topic_note(self.cfg, "Salesforce report & row limit", 1)
        self.assertIn("ideaexchange: 1 match in 1 saved ideas (of about 48,803).", line)
        self.assertIn("https://ideas.salesforce.com/s/search#q=report%20%26%20row%20limit&t=All&sort=relevancy", line)
        self.assertNotIn("\n", line)

    def test_at_or_above_the_threshold_gives_none(self):
        self.assertEqual([bool(ie.add_topic_note(self.cfg, "report", n)) for n in (0, 2, 3, 9)], [True, True, False, False])
        self.assertEqual(load_config()["ideaexchange"]["add_topic_below"], 3)

    def test_only_an_asked_source_that_answered_gets_the_line(self):
        for info, n in (({"records": 0}, 1), ({"records": 0, "skipped": True}, 0), ({"records": 0, "error": "x"}, 0)):
            self.assertEqual(len(ppf.add_topic_lines(self.cfg, "report", {"ideaexchange": info})), n)
        self.assertEqual(ppf.add_topic_lines(self.cfg, "report", {"hackernews": {"records": 0}}), [])

    def test_the_line_prints_in_both_text_formats_and_json(self):
        cfg = load_config()
        cfg["ideaexchange"] |= self.cfg["ideaexchange"]
        cfg["paths"]["store"] = str(self.dir / "e.db")
        with mock.patch("common.load_env"):
            result = ppf.run_search(cfg, "report limit", ["ie"], "24m", False, 10, None, None)
        self.assertEqual(len(result["meta"]["add_topic"]), 1)
        for text in (ppf.format_md(result), ppf.format_compact(result)):
            self.assertEqual(text.count("To add this topic, open https://ideas.salesforce.com/s/search#q="), 1)
            self.assertIn("report limit", unquote(text))


class FullListTests(Folder):
    """Issue #102 (Sean, 2026-12-20): the full list lives on this PC only; every search says how many ideas it
    searched, and warns when the full list is missing; Partial is its own status."""

    def search(self, query="report"):
        info = []
        records = ie.search(None, self.cfg, query, None, info=info, notes=[])
        return records, info

    def test_without_a_full_list_setting_the_line_gives_the_count_and_no_warning(self):
        _, info = self.search()
        self.assertIn("IdeaExchange: searched 1 of about 48,803 ideas.", info)

    def test_a_missing_full_list_warns_on_every_search(self):
        os.environ["PPF_IE_LOCAL_CSV"] = str(self.dir / "full.csv")
        records, info = self.search("nothing-matches-this")
        self.assertEqual(records, [])
        line = next(i for i in info if i.startswith("IdeaExchange: searched 1 of"))
        self.assertIn("WARNING: the full list (full.csv) is missing", line)
        self.assertIn("python import_ideaexchange.py --merge", line)

    def test_the_full_list_replaces_the_starter_rows_when_it_exists(self):
        full = self.dir / "full.csv"
        os.environ["PPF_IE_LOCAL_CSV"] = str(full)
        self.write(full, ie.REQUIRED_COLUMNS + ["substatus"], [REAL, export_row(2, "Report two", "5000")[:4] + ["", "Open", "2011-01-01", "", ""]])
        records, info = self.search()
        self.assertEqual(len(records), 2)
        self.assertIn("IdeaExchange: searched 2 of about 48,803 ideas.", info)

    def test_merge_starts_the_full_list_from_the_starter_rows_and_leaves_them_alone(self):
        full = self.dir / "full.csv"
        os.environ["PPF_IE_LOCAL_CSV"] = str(full)
        before = self.csv.read_bytes()
        files = [self.export("1", export_row(2, "Report two", "5000"))]
        with mock.patch.object(ie, "load_config", return_value={**self.cfg, "paths": {"raw_dir": str(self.dir)}}), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(ie.main(["--merge", *map(str, files)]), 0)
        self.assertEqual(self.csv.read_bytes(), before, "--merge changed the committed starter rows")
        with open(full, encoding="utf-8", newline="") as f:
            rows = {r["url"][-4]: r for r in csv.DictReader(f)}
        self.assertEqual(sorted(rows), ["1", "2"])
        self.assertEqual(rows["1"]["votes"], "120", "the starter row's real votes were lost")

    def test_partial_is_its_own_status_and_complete_stays_delivered(self):
        self.write(self.csv, ie.REQUIRED_COLUMNS + ["substatus"], [
            ["Report one", BASE + "a0BMADEUP000001AAA", "9000", "900", "Delivered", "2010-01-02", "", "Partial"],
            ["Report two", BASE + "a0BMADEUP000002AAA", "9000", "900", "Delivered", "2010-01-02", "", "Complete"]])
        records, _ = self.search()
        self.assertEqual(sorted(r["status"] for r in records), ["Delivered", "Partial"])

    def test_partial_weighs_more_than_delivered_and_can_be_strong(self):
        import merge_and_score
        scoring = load_config()["scoring"]
        self.assertEqual(merge_and_score.status_weight("Partial", scoring), 0.5)
        self.assertEqual(merge_and_score.status_weight("Delivered", scoring), 0.25)
        self.assertIn("partial", merge_and_score.OPEN_STATUSES)

    def test_doctor_reports_the_count(self):
        import doctor
        self.assertEqual(doctor.check_ie(None, self.cfg), "can search 1 of about 48,803 ideas.")


class ExtensionTests(unittest.TestCase):
    def test_manifest_reaches_one_site_and_only_runs_on_click(self):
        m = json.loads((ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(m["host_permissions"], ["https://ideas.salesforce.com/*"])
        self.assertEqual(m["permissions"], ["scripting"])
        for key in ("content_scripts", "background", "optional_permissions", "optional_host_permissions", "externally_connectable"):
            self.assertNotIn(key, m)

    def test_code_makes_no_request_and_the_columns_match_the_import(self):
        code = "".join((ROOT / "extension" / f).read_text(encoding="utf-8") for f in ("extract.js", "popup.js"))
        for call in ("fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket", "window.open", "location.href", "tabs.create",
                     "tabs.update", "/s/sfsites/", "aura"):
            self.assertNotIn(call, code)
        self.assertIn(f"const COLUMNS = {json.dumps(ie.EXPORT_COLUMNS)};", code)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_row_parsing(self):
        cases = [
            (["T", "Sales - Data.com", "80 points", "Open"],
             ["80", "Open", "", "", "Sales - Data.com"]),
            (["T", "Sales - Teapots", "16 November 2006", "Points: 1,234", "In Development • Building"],
             ["1234", "In Development", "Building", "2006-11-16", "Sales - Teapots"]),
            (["T", "45.5K", "Points", "2/30/2020", "I got 12 points today", "Opened"], ["", "", "", "", ""]),
            (["T", "7", "Comments", "0", "points", "Status: Open"], ["0", "Open", "", "", ""]),
            # The real page, read 2026-12-20: date and poster on one line, status in capitals, release below.
            (["T", "Tableau & Analytics - Lightning Reports & Dashboards", "The new report subscription feature...",
              "Posted 03/05/2015 by", "JP Recabarren", "95,080", "Points", "IN DEVELOPMENT", "Building", "Winter '24"],
             ["95080", "In Development", "Building", "2015-03-05", "Tableau & Analytics - Lightning Reports & Dashboards"]),
            (["T", "Posted 11/16/2006 by Orsolya Mate"], ["", "", "", "2006-11-16", ""]),
        ]
        js = ("const x=require(process.argv[1]);console.log(JSON.stringify(JSON.parse(process.argv[2]).map("
              "t=>{const r=x.parseRow('T',t);return [r.points,r.status,r.substatus,r.posted_date,r.category]})))")
        out = subprocess.run(["node", "-e", js, str(ROOT / "extension" / "extract.js"), json.dumps([c[0] for c in cases])],
                             capture_output=True, text=True, encoding="utf-8", check=True).stdout
        self.assertEqual(json.loads(out), [c[1] for c in cases])

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_an_idea_is_not_saved_while_the_page_still_shows_another_one(self):
        at = "/s/idea/a0BMADEUP000001AAA"
        cases = [("Link a single Contact to Multiple Accounts", at + "/link-a-single-contact-to-multiple-accounts", True),
                 ("Allow more columns in dashboards", at + "/allow-sorting-of-related-lists", False),
                 ("Don't log R&D time: 1,000 rows", at + "/don-t-log-r-d-time-1-000-rows", True),
                 ("Créer une étape", at + "/creer-une-etape", True),
                 ("ダッシュボード", at + "/x", True), ("Any title", at, True), ("Any title", at + "/", True)]
        js = ("const x=require(process.argv[1]);console.log(JSON.stringify(JSON.parse(process.argv[2]).map("
              "c=>x.fitsAddress(c[0],c[1]))))")
        out = subprocess.run(["node", "-e", js, str(ROOT / "extension" / "extract.js"), json.dumps(cases)],
                             capture_output=True, text=True, encoding="utf-8", check=True).stdout
        self.assertEqual(json.loads(out), [c[2] for c in cases])

    @unittest.skipUnless(shutil.which("node") and CHROMIUM.exists() and PLAYWRIGHT.exists(), "Chromium or Playwright not on this machine")
    def test_the_extension_exports_the_made_up_page_and_the_import_reads_it(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run = subprocess.run(["node", str(ROOT / "tests" / "extension" / "browser_check.mjs"), str(CHROMIUM), tmp],
                                 capture_output=True, text=True, encoding="utf-8", timeout=120)
            self.assertEqual(run.returncode, 0, run.stderr)
            got = json.loads(run.stdout)
            rows = ie.read_export(Path(got["shown"]["path"]))
            seven = ie.read_export(Path(got["seven"]["path"]))
            all_twenty = ie.read_export(Path(got["tooMany"]["path"]))
            idea_csv = Path(got["idea"]["path"]).read_text(encoding="utf-8-sig")
            idea = ie.read_export(Path(got["idea"]["path"]))
        self.assertEqual([(r["url"][-4], r["points"], r["status"], r["substatus"], r["posted_date"], r["category"]) for r in rows], [
            ("1", "125570", "Delivered", "Partial", "2006-11-16", "Platform - Lists"),
            ("2", "980", "In Development", "Building", "2015-03-05", "Sales - Teapots"),
            ("3", "40", "Open", "Submitted", "2009-01-08", "Service - Umbrellas"),
            ("4", "7", "Archived", "", "", "Tableau & Analytics - Kites"),
            ("5", "0", "Open", "Not Planned", "2020-02-02", "")])
        self.assertEqual(rows[0]["title"], 'Made-up: sort the sock drawer, "by color"')
        self.assertEqual(rows[1]["title"], "=Made-up title that starts like a formula")
        self.assertEqual([r["text_status"] for r in rows], ["list", "list", "cut off", "list", "list"])
        self.assertTrue(rows[0]["text"].startswith("I have 12 points to make"))
        self.assertTrue(rows[2]["text"].startswith("-- cut") and rows[2]["text"].endswith("..."), "the text or its first sign was lost")
        # An idea page (issue #118): one click saves that idea with its full text, and nothing people wrote under it.
        self.assertEqual(got["ideaPopup"], {"want": False, "button": "Save this idea"})
        self.assertEqual(idea, [{
            "title": "Made-up: sort the sock drawer", "url": BASE + "a0BMADEUP000001AAA", "points": "64360",
            "status": "Delivered", "substatus": "Complete", "posted_date": "2007-01-24", "category": "Sales - Socks & Drawers",
            "text": "- Today every sock is on its own.\nSorting takes, by hand, an hour.\n"
                    + "Please add a sort button. " * 11 + "Please add a sort button.\nby color\nby size", "text_status": "full page",
            "votes": "6582", "update_text": "Hi all, sorting shipped.\nSee the socks guide.", "release": "Summer '16",
            "release_url": "https://help.example.com/release-notes?release=200", "merged_into": "",
            "page_read": f"{datetime.now():%Y-%m-%d}"}])
        for private in ("Person", "I want this", "COMMENT-TEXT", "3 years ago"):
            self.assertNotIn(private, idea_csv)
        self.assertRegex(got["idea"]["name"], r"^ideaexchange-export-\d{4}-\d\d-\d\d-\d{6}\.csv$")
        self.assertTrue(got["idea"]["pageUnchanged"] and got["idea"]["address"])
        self.assertIn("Full text: ", got["idea"]["message"])
        self.assertIn("not shown yet", got["ideaNotShown"])
        self.assertRegex(got["shown"]["name"], r"^ideaexchange-export-\d{4}-\d\d-\d\d-\d{6}\.csv$")
        self.assertTrue(got["pageUnchanged"], "an export of the ideas shown changed the page")
        # A number: "Show more" is clicked until the list holds it, then exactly that many are saved, in page order.
        self.assertEqual([r["url"][-9:-3] for r in seven], [f"{n:06d}" for n in range(1, 8)])
        self.assertEqual(got["clicksForSeven"], 10, "more than one Show more click for 7 ideas")
        self.assertEqual(len(all_twenty), 20)
        self.assertIn("The list ended at 20 ideas, fewer than 40.", got["tooMany"]["message"])
        self.assertIn("Loading: 10 ideas of 40", got["progress"])
        self.assertIn("Stopped at 10 ideas.", got["stopped"]["message"])
        self.assertIn("whole number", got["badNumber"])
        self.assertIn('No "View more results" button was found, so only the 5 ideas shown were saved.', got["noButton"])
        self.assertIn("not an IdeaExchange list page", got["otherSite"])
        self.assertTrue(got["otherSiteDisabled"])
        self.assertIn("No ideas found", got["empty"])
        for state, summary in got["ui"].items():
            with self.subTest(popup=state):
                self.assertEqual({k: v for k, v in summary.items() if v and k != "contrastSkippedDisabled"}, {})

if __name__ == "__main__":
    unittest.main()
