# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for #116 (read past the 2,000-idea limit, mark partial categories). No network, no Chrome."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import collect_ideaexchange as collector
import idea_review as review
import idea_workbook as excel
import import_ideaexchange as ie


def card(n, points=50, sub="Submitted", category="Platform - Lists"):
    return dict(title=f"Request {n}", url=f"https://ideas.salesforce.com/s/idea/a0B{n:012}AAA", snippet="",
                points=str(points), status="Open", substatus=sub, category=category, posted_date="2020-01-01")


def state(rows, more=False, shown=None, total=None, blocked=False, capped=False, empty=False):
    return dict(rows=rows, more=more, shown=len(rows) if shown is None else shown, total=total, empty=empty,
                blocked=blocked, capped=capped)


class FakePage:
    """Answers the page reader (READ) with a queue of states; the last one repeats. Counts every read."""

    url = "https://ideas.salesforce.com/s/search#t=All"

    def __init__(self, *states):
        self.states, self.reads, self.clicks = list(states), 0, 0
        page = self

        class Button:
            def __init__(self):
                self.first = self

            def filter(self, **kw):
                return self

            def count(self):
                return 1

            def is_enabled(self):
                return True

            def click(self):
                page.clicks += 1
                if len(page.states) > 1:
                    page.states.pop(0)

        self.button = Button()

    def locator(self, selector):
        return MagicMock(count=MagicMock(return_value=0))

    def get_by_text(self, pattern):
        return self.button

    def evaluate(self, script):
        self.reads += 1
        return self.states[0]

    def wait_for_timeout(self, ms):
        pass


class Reading(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.enterContext(patch("builtins.print"))

    def test_too_many_requests_message_stops_the_read_and_is_not_retried(self):
        page = FakePage(state([card(1)], blocked=True))
        path = self.folder / "list.json"
        with self.assertRaisesRegex(collector.Incomplete, "too many requests"):
            collector.collect(page, "Platform", path)
        self.assertEqual(page.reads, 1)
        self.assertEqual(page.clicks, 0)
        self.assertFalse(path.exists(), "a blocked list must not be saved as finished")

    def test_blocked_page_after_some_ideas_still_stops_and_keeps_the_finished_part_unfinished(self):
        page = FakePage(state([card(1), card(2)], more=True), state([card(1), card(2)], blocked=True))
        path = self.folder / "list.json"
        with self.assertRaisesRegex(collector.Incomplete, "too many requests"):
            collector.collect(page, "Platform", path)
        saved = json.loads(path.read_text())
        self.assertFalse(saved["done"])
        self.assertEqual(len(saved["rows"]), 2)
        self.assertFalse(saved.get("capped"))

    def test_blocked_split_is_not_turned_into_a_partial_category(self):
        calls = []

        def collect(page, name, path, part="", enough=None):
            calls.append(path.name)
            if len(calls) == 1:
                raise collector.Capped([card(1)], "#categories=platform%7Clists")
            raise collector.Incomplete("The site says there are too many requests or to try again later.")

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(collector, "filter_options", return_value={"Platform": None}), \
                patch.object(collector, "choose"), patch.object(collector, "open_list"), \
                patch.object(collector, "collect", collect):
            with self.assertRaisesRegex(collector.Incomplete, "Platform incomplete.*too many requests"):
                collector.pull(MagicMock(), Path(tmp), ["Platform"])
            self.assertEqual(len(calls), 2, "no retry after the message")
            self.assertEqual(list(Path(tmp, "checkpoints").glob("*/0.json")), [])

    def test_a_list_the_site_cuts_off_is_saved_and_raised_as_capped(self):
        rows = [card(n) for n in range(1, 6)]
        page = FakePage(state(rows, capped=True))
        path = self.folder / "list.json"
        with self.assertRaises(collector.Capped) as caught:
            collector.collect(page, "Platform", path)
        self.assertEqual(len(caught.exception.rows), 5)
        saved = json.loads(path.read_text())
        self.assertTrue(saved["capped"] and not saved["done"])
        self.assertEqual(saved["address"], page.url)

    def test_a_list_that_stops_at_a_round_thousand_without_a_total_is_treated_as_cut_off(self):
        page = FakePage(state([card(n) for n in range(1, 1001)]))
        with self.assertRaises(collector.Capped):
            collector.collect(page, "Platform", self.folder / "list.json")

    def test_a_list_under_the_limit_is_read_through_view_more_and_finished(self):
        first = [card(n) for n in range(1, 4)]
        page = FakePage(state(first, more=True), state(first + [card(4), card(5)], total=5))
        path = self.folder / "list.json"
        rows = collector.collect(page, "Platform", path)
        self.assertEqual([r["title"] for r in rows], [f"Request {n}" for n in range(1, 6)])
        self.assertTrue(json.loads(path.read_text())["done"])
        self.assertEqual(page.clicks, 1)

    def test_a_finished_list_is_returned_from_its_file_without_touching_the_page(self):
        path = self.folder / "list.json"
        collector.write_json(path, {"done": True, "rows": [card(1)]})
        page = FakePage(state([]))
        self.assertEqual(collector.collect(page, "Platform", path), [card(1)])
        self.assertEqual(page.reads, 0)

    def test_a_saved_cut_off_list_is_not_read_again(self):
        path = self.folder / "list.json"
        collector.write_json(path, {"done": False, "capped": True, "rows": [card(1)], "address": "#x"})
        page = FakePage(state([]))
        with self.assertRaises(collector.Capped):
            collector.collect(page, "Platform", path)
        self.assertEqual(page.reads, 0)


class PullShape(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.enterContext(patch("builtins.print"))

    def run_pull(self, collect, names=("Platform",)):
        with patch.object(collector, "filter_options", return_value={n: None for n in names}), \
                patch.object(collector, "choose"), patch.object(collector, "open_list"), \
                patch.object(collector, "collect", collect):
            return collector.pull(MagicMock(), self.directory, list(names))

    def test_categories_under_the_limit_are_never_split_and_have_no_partial_entry(self):
        opened = []

        def collect(page, name, path, part="", enough=None):
            opened.append(name)
            return [card(1), card(2)]

        with patch.object(collector, "split", side_effect=AssertionError("split a short list")):
            data = self.run_pull(collect, ("Platform", "Sales"))
        self.assertEqual(sorted(data), ["Platform", "Sales"])
        self.assertEqual(data.partial, {})
        self.assertIsInstance(data, dict)

    def test_a_partial_category_checkpoint_keeps_rows_and_reason(self):
        def collect(page, name, path, part="", enough=None):
            raise collector.Capped([card(1), card(2)], "#t=All")

        data = self.run_pull(collect)
        checkpoint = json.loads(next(self.directory.glob("checkpoints/*/0.json")).read_text())
        self.assertTrue(checkpoint["done"])
        self.assertEqual(len(checkpoint["rows"]), 2)
        self.assertEqual(checkpoint["partial"], data.partial["Platform"])
        self.assertTrue(checkpoint["partial"])


class Reporting(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.local = root / "full.csv"
        self.starter = root / "starter.csv"
        self.cfg = {"ideaexchange": {"csv_path": str(self.starter), "local_csv_path": str(self.local),
                                     "exports_dir": str(root), "categories": ["Sales", "Service"]}}
        self.enterContext(patch.dict(os.environ, PPF_IE_LOCAL_CSV=str(self.local), PPF_IE_EXPORTS_DIR=str(root)))
        ie.save_rows(self.starter, [dict(card(1, category="Sales - A"), votes="12")])
        self.publish = self.enterContext(patch.object(review, "publish"))
        self.book = root / "book.xlsx"

    def review(self, data):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            review.review(self.cfg, self.local, data)
        return self.publish.call_args.args[1], out.getvalue()

    def pulled(self, **partial):
        data = collector.Pulled()
        data["Sales"] = [card(n, category="Sales - A") for n in range(10, 13)]
        data["Service"] = [card(n, category="Service - B") for n in range(20, 22)]
        data.partial.update(partial)
        return data

    def coverage_column(self, state):
        excel.publish(self.book, state)
        with ZipFile(self.book) as book:
            strings = [si.findtext(".//{*}t") for si in ET.fromstring(book.read("xl/sharedStrings.xml")).findall("{*}si")]
            sheet = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
            header = next(c for c in sheet.findall(".//{*}c") if c.get("t") == "s" and strings[int(c.findtext("{*}v"))] == "Coverage")
            col, header_row = header.get("r").rstrip("0123456789"), int(header.get("r").lstrip("ABCDEFGHIJ"))
            names = {}
            for row in sheet.findall(".//{*}row"):
                cells = {c.get("r").rstrip("0123456789"): c for c in row.findall("{*}c")}
                first = cells.get("A")
                if int(row.get("r")) > header_row and first is not None and first.get("t") == "s":
                    value = cells.get(col)
                    text = ""
                    if value is not None and value.get("t") == "s":
                        text = strings[int(value.findtext("{*}v"))]
                    names[strings[int(first.findtext("{*}v"))]] = text
        return names

    def test_partial_shows_in_the_command_output_and_names_the_reason(self):
        _, out = self.review(self.pulled(Sales="the site cut off lists"))
        self.assertIn("PARTIAL: Sales", out)
        self.assertIn("the site cut off lists", out)
        self.assertNotIn("PARTIAL: Service", out)

    def test_a_full_pull_prints_no_partial_line(self):
        _, out = self.review(self.pulled())
        self.assertNotIn("PARTIAL", out)

    def test_overview_coverage_column_says_partial_full_or_blank(self):
        state, _ = self.review(self.pulled(Sales="the site cut off lists"))
        self.assertTrue(state["coverage"]["Sales"]["partial"])
        self.assertFalse(state["coverage"]["Service"]["partial"])
        columns = [name for name, _ in excel.OVERVIEW_COLUMNS]
        self.assertEqual(columns[-1], "Coverage")
        state["coverage"].pop("Service")
        state["coverage"]["Other"] = {"date": state["coverage"]["Sales"]["date"], "count": 1, "partial": ""}
        found = self.coverage_column(state)
        self.assertEqual(found.get("Sales"), "Partial")
        self.assertEqual(found.get("Other"), "Full")

    def test_a_later_full_pull_clears_the_partial_mark(self):
        self.review(self.pulled(Sales="x"))
        state, out = self.review(self.pulled())
        self.assertFalse(state["coverage"]["Sales"]["partial"])
        self.assertEqual(self.coverage_column(state).get("Sales"), "Full")

    def test_a_plain_dict_of_results_still_works_and_counts_as_full(self):
        state, out = self.review({"Sales": [card(10, category="Sales - A")]})
        self.assertFalse(state["coverage"]["Sales"]["partial"])
        self.assertNotIn("PARTIAL", out)

    def test_partial_ideas_are_saved_not_dropped(self):
        state, _ = self.review(self.pulled(Sales="x"))
        self.assertTrue({ie.idea_key(card(n)["url"]) for n in range(10, 13)} <= set(state["ideas"]))


if __name__ == "__main__":
    unittest.main()
