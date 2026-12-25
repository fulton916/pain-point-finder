# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify, or distribute this software without written permission.

"""Direct tests for small functions of the ideas commands. Made-up ideas in a temporary folder, no network."""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import idea_review as review
import idea_workbook as excel
import import_ideaexchange as ie


def card(n, category):
    return dict(title=f"Request {n}", url=f"https://ideas.salesforce.com/s/idea/a0B{n:012}AAA",
                points="10", status="Open", category=category)


class WorkbookValues(unittest.TestCase):
    def test_number_keeps_whole_values_whole_and_fractions_as_they_are(self):
        for value, expected in (("3", 3), ("3.0", 3), ("-2", -2), ("1.5", 1.5)):
            with self.subTest(value=value):
                result = excel.number(value)
                self.assertEqual((result, type(result)), (expected, type(expected)))

    def test_number_is_none_for_what_excel_cannot_hold(self):
        for value in ("nan", "inf", "-inf", "", "abc", None):
            with self.subTest(value=value):
                self.assertIsNone(excel.number(value))

    def test_priority_puts_sales_then_service_then_every_other_product(self):
        self.assertEqual([excel.priority(p) for p in ("Sales", "Service", "Slack", "Unknown", "", "sales")],
                         [0, 1, 2, 2, 2, 2])


class Hours(unittest.TestCase):
    def test_no_limit_or_a_positive_number_is_accepted(self):
        for hours in (None, 0.5, 2):
            with self.subTest(hours=hours):
                self.assertIsNone(review.check_hours(hours))

    def test_zero_negative_and_endless_are_refused(self):
        for hours in (0, -1, float("inf"), float("nan")):
            with self.subTest(hours=hours), self.assertRaisesRegex(ValueError, "--hours must be more than 0"):
                review.check_hours(hours)


class ReadMatchesArguments(unittest.TestCase):
    def test_bad_limit_and_hours_are_refused_before_the_list_is_looked_for(self):
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "list.db"
            for options, message in (({"limit": 0}, "--limit must be 1 or more"),
                                     ({"hours": 0}, "--hours must be more than 0"),
                                     ({"hours": -1}, "--hours must be more than 0")):
                with self.subTest(options), self.assertRaisesRegex(ValueError, message):
                    review.read_matches({}, local, "request", **options)
            self.assertEqual(list(Path(tmp).iterdir()), [])


class StatusListLastRead(unittest.TestCase):
    def test_last_read_column_shows_the_date_partial_or_not_on_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "list.db"
            ie.save_rows(local, [card(1, "Sales - Accounts"), card(2, "Service - Cases"), card(3, "Slack - Alerts")])
            history = ie.review_dir(local) / "history"
            history.mkdir(parents=True)
            coverage = {"Sales": {"date": "2026-01-02T03:04:05+00:00", "partial": ""},
                        "Service": {"date": "2026-02-03T04:05:06+00:00", "partial": "made-up reason"}}
            (history / "1.json").write_text(json.dumps({"coverage": coverage}), encoding="utf-8")
            out = io.StringIO()
            with patch.dict(os.environ, PPF_IE_LOCAL_CSV=str(local), PPF_IE_EXPORTS_DIR=""), redirect_stdout(out):
                review.status({"ideaexchange": {"csv_path": str(Path(tmp) / "starter.csv")}}, local)
        lines = {line.split()[0]: line for line in out.getvalue().splitlines()}
        self.assertTrue(lines["Sales"].endswith("  2026-01-02"), lines["Sales"])
        self.assertTrue(lines["Service"].endswith("  2026-02-03 (partial)"), lines["Service"])
        self.assertTrue(lines["Slack"].endswith("  not on record"), lines["Slack"])


if __name__ == "__main__":
    unittest.main()
