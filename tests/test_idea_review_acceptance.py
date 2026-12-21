# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for #110. Private files, checkpoints and images live in a temporary folder."""
import csv
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import collect_ideaexchange as collector
import idea_review as review
import idea_workbook as excel
import import_ideaexchange as ie
import ppf


def card(n, points=50, status="Open", sub="Submitted", category="Sales"):
    return dict(title=f"Request {n}", url=f"https://ideas.salesforce.com/s/idea/a0B{n:012}AAA",
                points=str(points), status=status, substatus=sub, category=category + " - Accounts",
                posted_date="2012-09-18", snippet="Short description.")


def key(n):
    return ie.idea_key(card(n)["url"])


class Review(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.local = root / "full.csv"
        self.private = ie.review_dir(self.local)
        self.starter = root / "starter.csv"
        self.cfg = {"ideaexchange": {"csv_path": str(self.starter), "local_csv_path": str(self.local),
                                     "exports_dir": str(root), "categories": ["Sales", "Service"]}}
        self.enterContext(patch.dict(os.environ, PPF_IE_LOCAL_CSV=str(self.local), PPF_IE_EXPORTS_DIR=str(root)))
        ie.save_rows(self.starter, [dict(card(1), votes="12"), dict(card(2, category="Service"), votes="5")])
        self.publish = self.enterContext(patch.object(review, "publish"))
        self.book = self.private / review.WORKBOOK
        self.download = root / "ideaexchange-export-2026-01-01-151500.csv"

    def export(self, *rows):
        with self.download.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, ie.EXPORT_COLUMNS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)

    def refresh(self, data=None):
        review.review(self.cfg, self.local, data)
        return self.publish.call_args.args[1]

    def test_default_and_explicit_review_stay_offline(self):
        with patch.object(collector, "browser", side_effect=AssertionError("went online")):
            for command in (["ideas"], ["ideas", "review"]):
                self.assertEqual(review.run(ppf.build_parser().parse_args(command), self.cfg), 0)
        self.assertFalse(self.local.exists(), "starter rows must not suppress the missing full list warning")

    def test_categories_opens_browser_directly_without_saving(self):
        output = io.StringIO()
        with patch.object(collector, "browser", autospec=True) as launch, \
                patch.object(collector, "filter_options", return_value={"Sales": None, "Service": None}) as options, \
                redirect_stdout(output):
            args = ppf.build_parser().parse_args(["ideas", "categories"])
            self.assertEqual(review.run(args, self.cfg), 0)
        launch.assert_called_once_with()
        options.assert_called_once_with(launch.return_value.__enter__.return_value)
        self.assertEqual(output.getvalue().splitlines(), ["Sales", "Service"])
        self.assertFalse(self.private.exists())
        self.publish.assert_not_called()

    def test_sales_service_defaults_and_arbitrary_or_all_products(self):
        with patch.object(collector, "browser", autospec=True) as launch, patch.object(review, "runtime"), \
                patch.object(collector, "pull", return_value={}) as pull:
            for flags, expected in [([], ["Sales", "Service"]), (["--categories", "Another product"], ["Another product"]),
                                    (["--all"], None)]:
                args = ppf.build_parser().parse_args(["ideas", "refresh", *flags])
                self.assertEqual(review.run(args, self.cfg), 0)
                launch.assert_called_with()
                self.assertEqual(pull.call_args.args[2], expected)
        self.assertEqual(collector.resolve(["Sales", "Other"], ["sales", "SALES"]), ["Sales"])
        self.assertEqual(collector.resolve(["Sales", "Other"], None), ["Sales", "Other"])
        with self.assertRaisesRegex(ValueError, "Unknown category"):
            collector.resolve(["Sales"], ["Something else"])

    def test_5001_ideas_dedup_real_votes_stale_download_and_snapshot_history(self):
        original = self.starter.read_bytes()
        self.export(card(1), card(3))
        first = self.refresh()
        self.assertTrue(first["baseline"])
        self.assertFalse(any(r["new"] for r in first["ideas"].values()))
        current = [card(i, 70) for i in range(3, 5003)]
        current.append(card(1, 75, "Delivered", "Partial"))
        current.append(dict(current[-1], url=current[-1]["url"][:-3]))
        saved = self.refresh({"Sales": current})
        self.assertEqual(len(saved["ideas"]), 5002)
        self.assertEqual(saved["coverage"]["Sales"]["count"], 5001)
        self.assertEqual(saved["ideas"][key(1)]["votes"], "12")
        self.assertEqual(saved["ideas"][key(1)]["prior_status"], "Open")
        self.assertEqual(saved["ideas"][key(1)]["substatus"], "Partial")
        self.assertEqual(saved["ideas"][key(1)]["prior_points"], "50")
        self.assertEqual(saved["ideas"][key(3)]["votes_estimated"], "yes")
        self.assertFalse(saved["ideas"][key(2)]["seen"])
        self.assertTrue(saved["ideas"][key(4)]["new"])
        self.assertEqual(saved["ideas"][key(4)]["snippet"], "Short description.")
        self.assertEqual(ie.export_files(self.cfg), [])
        rec = next(r for r in ie.load(self.cfg)[0] if ie.idea_key(r["url"]) == key(1))
        self.assertIn("points: 75", rec["body"])
        self.assertEqual(self.refresh(), saved)  # re-render without resetting changes
        self.assertEqual(len(list((self.private / "history").glob("*.json"))), 2)
        self.assertEqual(self.starter.read_bytes(), original)
        self.export(card(1, 95))
        self.assertEqual(ie.export_files(self.cfg), [self.download])
        self.assertEqual(self.refresh()["ideas"][key(1)]["points"], "95")

    def test_first_refresh_compares_saved_ideas_and_blocks_accidental_empty_pull(self):
        data = self.refresh({"Sales": [card(1, 90), card(3)]})
        self.assertEqual(data["ideas"][key(1)]["prior_points"], "50")
        self.assertTrue(data["ideas"][key(3)]["new"])
        old = self.local.read_bytes()
        with self.assertRaisesRegex(ValueError, "no ideas"):
            self.refresh({"Sales": []})
        self.assertEqual(self.local.read_bytes(), old)

    def test_incomplete_lists_do_not_publish(self):
        for shown, count, total in [(None, 4, None), (10, 10, 15), (5000, 5000, None)]:
            with self.assertRaises(collector.Incomplete):
                collector.check_end({"total": total, "shown": shown}, count, False)
        with patch.object(collector, "browser"), patch.object(review, "runtime"), \
                patch.object(collector, "pull", side_effect=collector.Incomplete("Service incomplete")):
            args = ppf.build_parser().parse_args(["ideas", "refresh"])
            with self.assertLogs("ppf", "ERROR"):
                self.assertEqual(review.run(args, self.cfg), 2)
        self.assertFalse(self.local.exists())
        self.publish.assert_not_called()

    def test_invalid_export_does_not_replace_local_data(self):
        self.export(card(1))
        self.refresh()
        old = self.local.read_bytes()
        self.download.write_text("wrong header\nbad\n")
        with self.assertRaisesRegex(ValueError, "not an export"):
            self.refresh()
        self.assertEqual(self.local.read_bytes(), old)

    def test_a_blank_field_on_the_page_keeps_the_saved_value(self):
        self.refresh({"Sales": [card(1)]})
        blank = dict(card(1, ""), status="", substatus="", category="")
        idea = self.refresh({"Sales": [blank]})["ideas"][key(1)]
        self.assertEqual([idea[c] for c in ("points", "status", "substatus", "category")],
                         ["50", "Open", "Submitted", "Sales - Accounts"])

    def test_odd_notes_and_links_survive_a_rebuild(self):
        state = self.refresh()
        state["ideas"][key(1)]["url"] += '?q="x"'
        edits = {key(1): ["Pass", "a\r\nb _x000D_ c"], key(2): ["", " =1+1 "]}
        excel.render(self.book, state, edits)
        self.assertEqual(excel.reviews(self.book), edits)
        with ZipFile(self.book) as book:
            self.assertNotIn("?q=", book.read("xl/worksheets/sheet2.xml").decode())

    def test_refreshing_one_product_keeps_the_changes_of_another(self):
        self.refresh({"Sales": [card(1, 90, "Delivered", "Complete"), card(3)]})
        ideas = self.refresh({"Service": [card(2, 60, category="Service")]})["ideas"]
        self.assertEqual((ideas[key(1)]["prior_points"], ideas[key(1)]["prior_status"]), ("50", "Open"))
        self.assertTrue(ideas[key(3)]["new"])
        self.assertEqual(ideas[key(2)]["prior_points"], "50")
        ideas = self.refresh({"Sales": [card(1, 90, "Delivered", "Complete"), card(3)]})["ideas"]
        self.assertEqual(ideas[key(1)]["prior_points"], "90")
        self.assertFalse(ideas[key(3)]["new"])

    def test_unfinished_pull_is_resumed_only_within_a_day(self):
        self.private.mkdir()
        for hours, expected in ((1, ["old"]), (25, ["fresh"])):
            job = str(collector.time.time_ns() - hours * 3600 * 10**9)
            collector.write_json(self.private / "pending.json", {"categories": ["Sales"], "id": job})
            folder = self.private / "checkpoints" / job
            folder.mkdir(parents=True)
            collector.write_json(folder / "0.json", {"done": True, "rows": ["old"]})
            with patch.object(collector, "filter_options", return_value={"Sales": None}), \
                    patch.object(collector, "choose"), patch.object(collector, "collect", return_value=["fresh"]):
                self.assertEqual(collector.pull(None, self.private, ["Sales"]), {"Sales": expected})

    def test_an_impossible_date_leaves_the_cell_empty(self):
        self.assertIsNone(excel.day("2012-02-31"))
        self.assertEqual(excel.day("2012-02-29T10:00:00-05:00").day, 29)

    def test_the_full_text_stays_in_the_list_and_out_of_the_history(self):
        """Issue #118. A text added later is not a change, so it must not reset an idea's comparison."""
        self.refresh({"Sales": [card(1, 90), card(3)]})
        rows = ie.read_rows(self.local)
        for row in rows:
            row["text"], row["text_status"] = "word " * 100 + "end", "full"
        ie.save_rows(self.local, rows)
        state = self.refresh()
        idea = state["ideas"][key(1)]
        self.assertEqual((idea["prior_points"], idea["seen"], state["ideas"][key(3)]["new"]), ("50", False, True))
        self.assertEqual(len(idea["snippet"]), 203)
        self.assertNotIn("text", idea)
        self.assertEqual(self.refresh(), state, "a rebuild without new data made another snapshot")
        self.refresh({"Sales": [card(1, 95), card(3)]})  # the list's own short text comes back
        saved = {ie.idea_key(r["url"]): r for r in ie.read_rows(self.local)}
        self.assertTrue(saved[key(2)]["text"].endswith("end"))
        self.assertEqual((saved[key(1)]["points"], saved[key(1)]["votes"]), ("95", "12"))

    def test_repeated_download_with_new_timestamp_does_not_erase_changes(self):
        self.refresh()
        self.export(card(3))
        second = self.refresh()
        self.assertTrue(second["ideas"][key(3)]["new"])
        another = self.download.with_name("ideaexchange-export-2026-01-01-151600.csv")
        another.write_bytes(self.download.read_bytes())
        self.assertEqual(ie.export_files(self.cfg), [])
        self.assertEqual(self.refresh(), second)

    def test_excel_roundtrip_and_changes_after_reorder(self):
        data = self.refresh()
        actual = excel.reviews
        edits = {key(2): ["Pass", "Wait for next release"], key(1): ["Shortlist", "Ask R&D\nabout this."]}
        # Simulate the editable cells in a user-saved workbook. The renderer verifies the real output on disk.
        self.book.write_bytes(b"placeholder")
        with patch.object(excel, "reviews", side_effect=lambda path: edits if path == self.book else actual(path)):
            excel.publish(self.book, data)
        self.assertEqual(actual(self.book), edits)
        updated = self.refresh({"Sales": [card(1, 80, "Delivered", "Partial"), dict(card(3, 900), title="=1+1")]})
        excel.publish(self.book, updated)
        self.assertEqual(actual(self.book), {**edits, key(3):["Unreviewed", ""]})
        with ZipFile(self.book) as book:
            overview = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
            ideas = ET.fromstring(book.read("xl/worksheets/sheet2.xml"))
            self.assertIsNotNone(ideas.find(".//{*}dataValidation"))
            self.assertIsNotNone(ideas.find(".//{*}pane"))
            self.assertIsNone(ideas.find(".//{*}c[@r='A5']/{*}f"))
            self.assertEqual(ideas.findtext(".//{*}c[@r='D6']/{*}v"), "30")
            self.assertIn("=1+1", "".join(book.read("xl/sharedStrings.xml").decode()))
            for col in "CDEF":
                self.assertEqual(overview.findtext(f".//{{*}}c[@r='{col}5']/{{*}}v"), "1", col)
            self.assertFalse(ideas.findall(".//{*}c[@t='e']"))
            self.assertFalse(overview.findall(".//{*}c[@t='e']"))
        self.book.write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError, "Could not build or verify"):
            excel.publish(self.book, data)
        self.assertEqual(self.book.read_bytes(), b"broken")
