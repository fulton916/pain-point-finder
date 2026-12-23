# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Issue #119: the saved ideas in one SQLite file, the move from the old CSV and `ppf.py ideas search`. Made-up ideas
in a temporary folder; no network."""

from __future__ import annotations

import csv
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import idea_db  # noqa: E402
import idea_review as review  # noqa: E402
import import_ideaexchange as ie  # noqa: E402
import ppf  # noqa: E402
from common import load_config  # noqa: E402


def idea(n, title, text="", status="Open", sub="Submitted", category="Sales - Accounts", votes="", points="100", full=True):
    return dict(title=title, url=f"https://ideas.salesforce.com/s/idea/a0B{n:012}AAA", points=points,
                votes=votes or str(int(points) // 10), votes_estimated="" if votes else "yes", status=status, substatus=sub,
                category=category, posted_date="2012-09-18", comments="",
                text=text, text_status=("full page" if full else "cut off") if text else "")


IDEAS = [
    idea(1, "Better alerts", "Tell the admin when a fault stops a flow.\nBy email.", votes="7", points="90"),
    idea(2, "Default email template", "One template for all.", points="900", category="Service - Case Management"),
    idea(3, "Fault emails go to one person", points="50", status="Delivered", sub="Partial"),
    idea(4, "Workflow rules, the rest", "x " * 300 + "needle " + "y " * 300, points="300", status="Delivered",
         sub="Complete", category="Field Service - Case Management", full=False),
    idea(5, "Étape suivante", "A \"quoted\" text...", points="20", category=""),
]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db, self.old = self.dir / "ideas.db", self.dir / "old.csv"
        self.starter = self.dir / "starter.csv"
        self.cfg = load_config()
        self.cfg["ideaexchange"] |= {"csv_path": str(self.starter), "db_path": str(self.db), "local_csv_path": str(self.old)}
        self.enterContext(patch.dict(os.environ, PPF_IE_EXPORTS_DIR=""))
        os.environ.pop("PPF_IE_LOCAL_CSV", None)
        ie.save_rows(self.starter, [dict(IDEAS[0])])

    def save(self, path=None, rows=IDEAS):
        ie.save_rows(path or self.db, [dict(r) for r in rows])

    def find(self, words="", **options):
        return review.find_ideas(self.cfg, words, **options)

    def numbers(self, words="", **options):
        return [int(i["id"][3:]) for i in self.find(words, **options)["ideas"]]

    def cli(self, *argv):
        out = io.StringIO()
        with patch.object(ppf.common, "load_config", return_value=self.cfg), redirect_stdout(out):
            code = ppf.main(["ideas", *argv])
        return code, out.getvalue()


class Move(Base):
    def test_the_old_csv_becomes_the_database_and_its_backup(self):
        self.save(self.old)
        raw, rows = self.old.read_bytes(), ie.read_rows(self.old)
        with self.assertLogs("ppf", "WARNING") as logs:
            self.assertEqual(self.numbers("needle"), [4])
        self.assertIn("moved 5 ideas", logs.output[0])
        self.assertEqual(ie.read_rows(self.db), rows)
        self.assertFalse(self.old.exists())
        (backup,) = (ie.review_dir(self.db) / "backup").iterdir()
        self.assertEqual(backup.read_bytes(), raw)

    def test_an_existing_database_is_never_replaced(self):
        self.save()
        self.save(self.old, IDEAS[:1])
        self.assertEqual(self.find("fault")["meta"]["searched"], 5)
        self.assertTrue(self.old.exists())

    def test_a_csv_in_another_folder_is_left_alone(self):
        self.save(self.old)
        self.cfg["ideaexchange"]["db_path"] = str(self.dir / "elsewhere" / "ideas.db")
        self.assertIn("WARNING", self.find("fault")["meta"]["searched_line"])
        self.assertTrue(self.old.exists())

    def test_a_database_that_differs_from_the_csv_is_thrown_away(self):
        self.save(self.old)
        with patch.object(idea_db, "read", return_value=[]):
            records, why = ie.load(self.cfg)
        self.assertEqual(records, [])
        self.assertIn("does not match", why)
        self.assertEqual({p.name for p in self.dir.iterdir()}, {"old.csv", "starter.csv"})

    def test_a_list_another_command_moved_meanwhile_is_not_replaced(self):
        self.save(self.old)
        real = idea_db.read

        def slow(path):  # the other command finishes while this one checks its own copy
            if not self.db.exists():
                rows = real(path)
                path.with_name("other.db").write_bytes(path.read_bytes())
                path.with_name("other.db").rename(self.db)
                self.old.unlink()
                ie.save_rows(self.db, rows + [idea(9, "Merged by the other one")])
            return real(path)

        with patch.object(idea_db, "read", side_effect=slow):
            ie.move_old_list(self.cfg)
        self.assertEqual(len(ie.read_rows(self.db)), 6)
        self.assertEqual({p.name for p in self.dir.iterdir()}, {"ideas.db", "starter.csv"})

    def test_a_failed_first_write_leaves_no_empty_database(self):
        with self.assertRaises(sqlite3.Error):
            idea_db.write(self.db, [{"title": object()}], ie.LIST_COLUMNS)
        self.assertEqual({p.name for p in self.dir.iterdir()}, {"starter.csv"})

    def test_merge_moves_the_old_list_first_and_keeps_real_votes(self):
        self.save(self.old)
        export = self.dir / "ideaexchange-export-1.csv"
        with export.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, ie.EXPORT_COLUMNS, extrasaction="ignore")
            w.writeheader()
            w.writerows([idea(1, "Better alerts", points="500"), idea(9, "New one")])
        with patch.object(ie, "load_config", return_value=self.cfg), redirect_stdout(io.StringIO()):
            self.assertEqual(ie.main(["--merge", str(export)]), 0)
        rows = {r["title"]: r for r in ie.read_rows(self.db)}
        self.assertEqual(len(rows), 6)
        self.assertEqual((rows["Better alerts"]["votes"], rows["Better alerts"]["points"]), ("7", "500"))
        self.assertTrue(rows["Better alerts"]["text"])


class Search(Base):
    def setUp(self):
        super().setUp()
        self.save()

    def test_title_first_then_text_then_part_of_a_word(self):
        self.save(rows=IDEAS + [idea(6, "Default email footer", points="9000")])
        found = self.find("fault email")
        self.assertEqual([(int(i["id"][3:]), i["matched_in"]) for i in found["ideas"]],
                         [(3, "title"), (1, "text"), (6, "part of a title word"), (2, "part of a title word")])

    def test_word_endings_signs_letter_case_and_quotes(self):
        for words, expect in (("FAULTS", [3, 1]), ("fault & email", [3, 1, 2]), ("ÉTAPE", [5]), ('"quoted"', [5]),
                              ("salesforce needle", [4]), ('a" OR "b', []), ("title:fault", [])):
            with self.subTest(words):
                self.assertEqual(self.numbers(words), expect)

    def test_a_word_with_a_sign_must_be_there_as_typed(self):
        self.save(rows=[idea(1, "Vitamin C"), idea(2, "Vitamin C", "Written in C#."), idea(3, "A C# client"), idea(4, "Net zero")])
        self.assertEqual([(int(i["id"][3:]), i["matched_in"]) for i in self.find("c#?")["ideas"]], [(3, "title"), (2, "text")])
        self.assertEqual((self.numbers(".net"), self.numbers("c++")), ([], []))

    def test_only_signs_find_nothing_and_only_the_topic_word_finds_all(self):
        self.assertEqual(ie.search(None, self.cfg, "???", None), [])
        self.assertEqual(len(ie.search(None, self.cfg, "salesforce", None)), 5)

    def test_the_shortened_text_shows_the_searched_word(self):
        text = "The repository is slow. " + "x " * 400 + "the report fails, then we run it again " + "y " * 200
        self.assertIn("the report fails", review.excerpt(text, ["report"]))
        self.assertIn("we run it", review.excerpt(text, ["running"]))

    def test_filters(self):
        for options, expect in ((dict(categories=["service"]), [2]), (dict(categories=["Serv"]), [2, 4]),
                                (dict(subcategories=["Case Management"]), [2, 4]),
                                (dict(categories=["Service"], subcategories=["case management"]), [2]),
                                (dict(statuses=["delivered"]), [4]), (dict(statuses=["Partial"]), [3]),
                                (dict(statuses=["Partial", "Complete"]), [4, 3])):
            with self.subTest(options):
                self.assertEqual(self.numbers(**options), expect)
        with self.assertRaisesRegex(ValueError, "Choose from: Field Service; Sales; Service"):
            self.find("fault", categories=["Teapots"])
        with self.assertRaisesRegex(ValueError, "Give words"):
            self.find("salesforce")

    def test_the_text_is_shortened_around_the_word_unless_full(self):
        (short,) = self.find("needle")["ideas"]
        self.assertIn("needle", short["text"])
        self.assertLessEqual(len(short["text"]), review.TEXT_CHARS + 6)
        self.assertEqual((short["text_status"], short["text_shortened"], short["text_chars"]), ("cut off", True, len(IDEAS[3]["text"])))
        (full,) = self.find("needle", full=True)["ideas"]
        self.assertEqual((full["text"], full["text_shortened"]), (IDEAS[3]["text"], False))

    def test_command_output_and_wrong_flags(self):
        code, text = self.cli("search", "fault email", "--status", "Open")
        self.assertEqual(code, 0)
        self.assertIn("1. Better alerts\n   7 votes | Open / Submitted | Sales - Accounts | posted 2012-09-18 | found in: text", text)
        self.assertIn("Full text: Tell the admin", text)
        code, text = self.cli("search", "fault", "--format", "json", "--limit", "1")
        self.assertEqual((code, json.loads(text)["meta"]["matches"], json.loads(text)["meta"]["shown"]), (0, 3, 1))
        with self.assertLogs("ppf", "ERROR"):
            for argv in (["review", "fault"], ["refresh", "--category", "Sales"], ["search"], ["search", "x", "--limit", "0"],
                         ["search", "x", "--all"]):
                self.assertEqual(self.cli(*argv)[0], 2, argv)

    def test_a_new_export_is_searched_and_the_database_is_not_written(self):
        before = self.db.read_bytes()
        with (self.dir / "ideaexchange-export-1.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, ie.EXPORT_COLUMNS, extrasaction="ignore")
            w.writeheader()
            w.writerow(idea(9, "Later", "A zeppelin."))
        with patch.dict(os.environ, PPF_IE_EXPORTS_DIR=str(self.dir)):
            self.assertEqual(self.numbers("zeppelin"), [9])
        self.assertEqual(self.db.read_bytes(), before)

    def test_ppf_search_reads_the_text_and_says_so(self):
        info = []
        (record,) = ie.search(None, self.cfg, "needle", None, info=info)
        self.assertEqual((record["title"], record["score"]), ("Workflow rules, the rest", 30))
        self.assertIn("; text: cut off; category:", record["body"])
        self.assertNotIn("needle", record["body"])
        self.assertTrue(any("1 of 1 ideas have a searched word only in their text" in s for s in info), info)

    def test_a_damaged_database_is_a_note_not_a_crash(self):
        self.db.write_bytes(b"not a database, not at all" * 100)
        notes = []
        self.assertEqual(ie.search(None, self.cfg, "fault", None, notes=notes), [])
        self.assertIn("could not read the saved ideas (DatabaseError", notes[0])

    def test_a_failed_write_leaves_the_old_list(self):
        before = ie.read_rows(self.db)
        with self.assertRaises(sqlite3.Error):
            idea_db.write(self.db, [{"title": object()}], ie.LIST_COLUMNS)
        self.assertEqual(ie.read_rows(self.db), before)
        with closing(idea_db.connect(self.db)) as conn:
            self.assertEqual(len(idea_db.find(conn, ["needle"])), 1)


class Review(Base):
    def test_a_review_writes_the_database_and_keeps_the_text_out_of_the_history(self):
        self.save(rows=IDEAS[:4])
        with patch.object(review, "publish"), redirect_stdout(io.StringIO()):
            review.review(self.cfg, self.db, {"Sales": [idea(1, "Better alerts", points="95")]})
        rows = {r["title"]: r for r in ie.read_rows(self.db)}
        self.assertEqual((rows["Better alerts"]["points"], rows["Better alerts"]["votes"]), ("95", "7"))
        self.assertEqual(rows["Workflow rules, the rest"]["text"], IDEAS[3]["text"].strip() + " ")
        for path in (ie.review_dir(self.db) / "history").iterdir():
            self.assertNotIn("needle", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
