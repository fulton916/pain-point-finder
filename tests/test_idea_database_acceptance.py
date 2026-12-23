# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #119 (IdeaExchange: one searchable database of titles and text), one class per
"Done when" line, plus the work steps (review workbook, no full text in the history) and the edge cases the issue
asks to watch (odd characters, two processes, a search during a write). Every path is in a temporary folder: the real
data/ folder and the downloads folder are never read or written, and nothing touches the network.  Run:
python -m unittest tests.test_idea_database_acceptance"""

from __future__ import annotations

import csv
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import common  # noqa: E402
import idea_db  # noqa: E402
import idea_review as review  # noqa: E402
import import_ideaexchange as ie  # noqa: E402
import ppf  # noqa: E402

STARTER = REPO / "data" / "ideaexchange.csv"
OLD_COLUMNS = ie.REQUIRED_COLUMNS + ie.OPTIONAL_COLUMNS  # what the full list had before issue #118 added text


def idea(n, title, text="", status="Open", sub="Submitted", category="Sales - Accounts", votes="", points="100",
         text_status=None, estimated=None):
    return dict(title=title, url=f"https://ideas.salesforce.com/s/idea/a0B{n:012}AAA", points=points,
                votes=votes or (str(int(points) // 10) if points else ""),
                votes_estimated=("" if votes else "yes") if estimated is None else estimated,
                status=status, substatus=sub, category=category, posted_date="2012-09-18", comments="",
                text=text, text_status=("full page" if text_status is None else text_status) if text else "")


def number(found):
    return int(found["id"][3:])


class Base(unittest.TestCase):
    """A temporary data folder with the database, the old CSV and the starter CSV, and a config that points there."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.data = self.dir / "data"
        self.data.mkdir()
        self.db, self.old, self.starter = self.data / "ideaexchange.db", self.data / "ideaexchange_local.csv", \
            self.dir / "starter.csv"
        self.downloads = self.dir / "downloads"
        self.downloads.mkdir()
        self.cfg = common.load_config()
        self.cfg["ideaexchange"] |= {"csv_path": str(self.starter), "db_path": str(self.db),
                                     "local_csv_path": str(self.old), "exports_dir": str(self.downloads)}
        env = mock.patch.dict(os.environ, PPF_IE_EXPORTS_DIR=str(self.downloads))
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("PPF_IE_LOCAL_CSV", None)  # the config's db_path decides
        ie.save_rows(self.starter, [idea(900, "Starter row about flows", points="1000", votes="99")])

    def save(self, rows, path=None):
        ie.save_rows(path or self.db, [dict(r) for r in rows])

    def write_old_csv(self, rows, columns=OLD_COLUMNS):
        with open(self.old, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, columns, restval="", extrasaction="ignore", lineterminator="\n")
            w.writeheader()
            w.writerows(rows)

    def cli(self, *argv, cfg=None):
        out = io.StringIO()
        with mock.patch.object(ppf.common, "load_config", return_value=cfg or self.cfg), redirect_stdout(out):
            code = ppf.main(list(argv))
        return code, out.getvalue()

    def ideas(self, words="", *flags):
        code, out = self.cli("ideas", "search", *([words] if words else []), *flags, "--format", "json")
        self.assertEqual(code, 0, out)
        return json.loads(out)

    def numbers(self, words="", *flags):
        return [number(i) for i in self.ideas(words, *flags)["ideas"]]


# ---------------------------------------------------------------------------------------------------------------
class SearchFindsAWordThatIsOnlyInTheText(Base):
    """Done when: A search finds an idea by a word that is only in its text."""

    def setUp(self):
        super().setUp()
        self.save([
            idea(1, "Better alerts", "Tell the admin when a fault stops a flow, by carrier pigeon."),
            idea(2, "Default email template", "One template for all."),
            idea(3, "Pigeon holes for records", ""),
        ])

    def test_ideas_search_finds_the_idea_by_a_word_only_in_its_text(self):
        result = self.ideas("carrier")
        self.assertEqual([number(i) for i in result["ideas"]], [1])
        self.assertEqual(result["ideas"][0]["matched_in"], idea_db.TEXT)

    def test_a_title_match_comes_before_a_text_match(self):
        self.assertEqual(self.numbers("pigeon"), [3, 1])

    def test_every_word_must_be_somewhere_in_title_or_text(self):
        self.assertEqual(self.numbers("carrier alerts"), [1])  # one word in each place
        self.assertEqual(self.numbers("carrier template"), [])

    def test_word_endings_are_one_word(self):
        self.assertEqual(self.numbers("pigeons"), [3, 1])

    def test_ppf_search_sources_ie_also_reads_the_text_and_says_so(self):
        code, out = self.cli("search", "carrier", "--sources", "ie", "--format", "json")
        self.assertEqual(code, 0, out)
        result = json.loads(out)
        self.assertEqual([r["best_url"] for r in result["rows"]], [idea(1, "")["url"]])
        self.assertIn("only in their text", result["meta"]["note"])

    def test_text_in_the_title_row_is_not_needed_for_the_old_title_search(self):
        self.assertEqual(self.numbers("alerts"), [1])

    def test_a_word_only_in_the_text_of_a_non_latin_idea(self):
        self.save(self.rows_with(idea(4, "Titre", "フローのエラーメールを送る。Привет мир, ünïcödé 🚀 rocket")))
        self.assertEqual(self.numbers("привет"), [4])
        self.assertEqual(self.numbers("ÜNÏCÖDÉ"), [4])
        code, out = self.cli("ideas", "search", "🚀")  # a lone emoji is no word: a clear refusal, not a crash or every idea
        self.assertEqual(code, 2)
        self.assertNotIn("Traceback", out)

    @staticmethod
    def rows_with(extra):
        return [idea(1, "Better alerts", "carrier pigeon"), extra]


# ---------------------------------------------------------------------------------------------------------------
class SearchCanBeLimitedByCategorySubCategoryAndStatus(Base):
    """Done when: A search can be limited to a category, a sub-category or a status."""

    def setUp(self):
        super().setUp()
        self.save([
            idea(1, "Fault email one", "x", status="Open", sub="On Roadmap", category="Sales - Accounts"),
            idea(2, "Fault email two", "x", status="Delivered", sub="Partial", category="Service - Case Management"),
            idea(3, "Fault email three", "x", status="Delivered", sub="Complete", category="Service - Case Management"),
            idea(4, "Fault email four", "x", status="Open", sub="Submitted", category="Sales - Lead - Scoring"),
            idea(5, "Fault email five", "x", status="Open", sub="Submitted", category=""),
            idea(6, "Fault email six", "x", status="Open", sub="Submitted", category="Sales"),
            idea(7, "Unrelated", "x", status="Open", sub="Submitted", category="Sales - Accounts"),
        ])

    def test_category(self):
        self.assertEqual(self.numbers("fault", "--category", "Service"), [2, 3])
        self.assertEqual(sorted(self.numbers("fault", "--category", "sales")), [1, 4, 6])  # letter case does not matter

    def test_sub_category(self):
        self.assertEqual(self.numbers("fault", "--subcategory", "Case Management"), [2, 3])
        self.assertEqual(self.numbers("fault", "--subcategory", "Accounts"), [1])

    def test_a_category_with_the_separator_twice_splits_at_the_first_one(self):
        result = self.ideas("fault", "--subcategory", "Lead - Scoring")
        self.assertEqual([number(i) for i in result["ideas"]], [4])
        self.assertEqual((result["ideas"][0]["category"], result["ideas"][0]["subcategory"]), ("Sales", "Lead - Scoring"))
        self.assertEqual(sorted(self.numbers("fault", "--category", "Sales")), [1, 4, 6])

    def test_status(self):
        self.assertEqual(sorted(self.numbers("fault", "--status", "Open")), [1, 4, 5, 6])
        self.assertEqual(self.numbers("fault", "--status", "Delivered"), [3])

    def test_a_delivered_idea_with_sub_status_partial_is_found_as_partial(self):
        self.assertEqual(self.numbers("fault", "--status", "Partial"), [2])
        self.assertEqual(self.ideas("fault", "--status", "Partial")["ideas"][0]["status"], "Partial")

    def test_a_sub_status_is_a_status_filter_too(self):
        self.assertEqual(self.numbers("fault", "--status", "On Roadmap"), [1])

    def test_filters_combine_with_and_and_repeat_with_or(self):
        self.assertEqual(self.numbers("fault", "--category", "Service", "--status", "Delivered"), [3])
        self.assertEqual(self.numbers("fault", "--category", "Service", "--category", "Sales", "--status", "Partial"), [2])
        self.assertEqual(sorted(self.numbers("fault", "--status", "Partial", "--status", "On Roadmap")), [1, 2])

    def test_a_filter_alone_without_words_lists_that_part(self):
        self.assertEqual(sorted(self.numbers("", "--category", "Service")), [2, 3])

    def test_a_filter_does_not_leak_ideas_without_a_category(self):
        self.assertNotIn(5, self.numbers("fault", "--category", "Sales"))
        self.assertNotIn(5, self.numbers("fault", "--subcategory", "Accounts"))

    def test_an_unknown_filter_says_what_to_choose_from_and_is_not_a_crash(self):
        for flag in ("--category", "--subcategory", "--status"):
            code, out = self.cli("ideas", "search", "fault", flag, "Nonexistent")
            self.assertEqual(code, 2, flag)
            self.assertNotIn("Traceback", out)

    def test_no_words_and_no_filter_is_refused(self):
        code, _ = self.cli("ideas", "search")
        self.assertEqual(code, 2)

    def test_the_filters_are_named_in_the_answer(self):
        meta = self.ideas("fault", "--category", "Service")["meta"]
        self.assertEqual(meta["filters"], {"category": ["Service"]})
        self.assertEqual(meta["matches"], 2)

    def test_limit_counts_matches_and_shows_only_that_many(self):
        meta = self.ideas("fault", "--limit", "2")
        self.assertEqual((meta["meta"]["matches"], meta["meta"]["shown"], len(meta["ideas"])), (6, 2, 2))
        code, _ = self.cli("ideas", "search", "fault", "--limit", "0")
        self.assertEqual(code, 2)


# ---------------------------------------------------------------------------------------------------------------
class ResultsSayIfTheTextIsFullOrCutOffAndLongTextIsShortened(Base):
    """Done when: Results say whether the text is full or cut off, and long text is shortened so a search stays cheap
    to read."""

    LONG = ("Intro words here. " + "filler " * 600 + "the zebra paragraph is deep inside. " + "tail " * 600).strip()

    def setUp(self):
        super().setUp()
        self.save([
            idea(1, "Full idea", "A short whole text about zebras.", text_status="full page"),
            idea(2, "Cut idea", "The list page showed this much of zebras and then...", text_status="cut off"),
            idea(3, "Long idea", self.LONG, text_status="full"),
            idea(4, "No text idea about zebras", ""),
            idea(5, "Unknown idea", "Zebras, with no flag saved.", text_status=""),
            idea(6, "Multiline", "line one\nline two zebras\n\n\nline three", text_status="full"),
        ])

    def by_number(self, *flags):
        return {number(i): i for i in self.ideas("zebra", *flags)["ideas"]}

    def test_json_says_full_or_cut_off_for_every_idea(self):
        ideas = self.by_number()
        self.assertEqual(ideas[1]["text_status"], "full page")
        self.assertEqual(ideas[2]["text_status"], "cut off")
        self.assertEqual(ideas[5]["text_status"], "")
        self.assertEqual(ideas[4]["text"], "")

    def test_text_output_says_it_in_words(self):
        code, out = self.cli("ideas", "search", "zebra")
        self.assertEqual(code, 0, out)
        self.assertIn("Full text: A short whole text about zebras.", out)
        self.assertIn("Text cut off by the site's list", out)
        self.assertIn("No text saved", out)
        self.assertIn("Text, not known if full", out)
        # A short text marked "full" before #150 came from the list and is often a later paragraph only.
        self.assertIn("Text from the site's list, may be only a part: line one", out)

    def test_long_text_is_shortened_and_says_so(self):
        long = self.by_number()[3]
        self.assertTrue(long["text_shortened"])
        self.assertLessEqual(len(long["text"]), 260)
        self.assertGreater(long["text_chars"], 5000)  # the size of what is saved is still told
        self.assertIn("zebra", long["text"].lower())  # the shortened text is cut around the word, not at the start
        self.assertFalse(self.by_number()[1]["text_shortened"])

    def test_text_output_says_how_much_was_left_out(self):
        _, out = self.cli("ideas", "search", "zebra")
        self.assertRegex(out, r"Full text, part of [\d,]+ saved characters: ")
        self.assertLess(len(out), 3000)  # six matches, one of them 7,000 characters, stay cheap to read

    def test_full_prints_everything_saved(self):
        long = self.by_number("--full")[3]
        self.assertEqual(long["text"], self.LONG)
        self.assertFalse(long["text_shortened"])
        _, out = self.cli("ideas", "search", "zebra", "--full")
        self.assertGreater(len(out), len(self.LONG))

    def test_a_multi_line_text_is_one_line_when_shortened_and_unchanged_with_full(self):
        self.assertEqual(self.by_number("--full")[6]["text"], "line one\nline two zebras\n\n\nline three")

    def test_the_excerpt_follows_a_word_that_is_not_latin(self):
        text = "начало " * 400 + "ключевое слово здесь " + "конец " * 400
        self.save([idea(1, "Заголовок", text)])
        found = self.ideas("ключевое")["ideas"][0]
        self.assertIn("ключевое", found["text"])
        self.assertLessEqual(len(found["text"]), 260)

    def test_ppf_search_row_says_the_text_status_early_in_the_snippet(self):
        code, out = self.cli("search", "zebra", "--sources", "ie", "--format", "json")
        self.assertEqual(code, 0, out)
        snippets = {r["title"]: r["snippet"] for r in json.loads(out)["rows"]}
        self.assertIn("text: full", snippets["Full idea"])
        self.assertIn("text: cut off", snippets["Cut idea"])
        self.assertIn("text: from the list, may be a part", snippets["Multiline"])
        self.assertNotIn("text:", snippets["No text idea about zebras"])


# ---------------------------------------------------------------------------------------------------------------
class EveryIdeaInTheOldListIsInTheDatabaseWithRealVotesUnchanged(Base):
    """Done when: Every idea in the old list is in the database, with real vote counts unchanged."""

    HARD = [
        idea(1, 'He said "stop", then left, ok?', "Quote \"inside\", comma, and a line\r\nbreak.\nAnd another.",
             votes="9608", points="95040", estimated=""),
        idea(2, "Émoji 🚀 title, with comma", "Ünïcödé text with emoji 😀 and 日本語 and العربية", votes="", points="500",
             estimated="yes"),
        idea(3, "Dependent page layouts - data rules to show, hide, or make fields/sections req'd", "", votes="12619",
             points="125570", estimated=""),
        idea(4, "Real votes lower than points/10", "", votes="7", points="5000", estimated=""),
        idea(5, "=SUM(1,2) formula looking title", "'quoted start", votes="0", points="0", estimated=""),
        idea(6, "Étape suivante", "", votes="", points="", estimated="", category=""),
        idea(7, "Twin title", "first", votes="3", points="30", estimated=""),
        idea(8, "Twin title", "second", votes="4", points="40", estimated=""),
    ]

    def test_every_row_is_in_the_database_exactly_as_it_was_written(self):
        self.write_old_csv(self.HARD)
        before = ie.read_rows(self.old)
        raw = self.old.read_bytes()
        with self.assertLogs("ppf", "WARNING"):
            self.assertEqual(self.ideas("title")["meta"]["searched"], 8)
        after = ie.read_rows(self.db)
        self.assertEqual(len(after), len(before))
        self.assertEqual(after, [{c: r.get(c) or "" for c in ie.LIST_COLUMNS} for r in before])
        (backup,) = (self.data / "ideaexchange" / "backup").iterdir()
        self.assertEqual(backup.read_bytes(), raw)
        self.assertFalse(self.old.exists())

    def test_the_search_scores_are_the_old_lists_scores(self):
        self.write_old_csv(self.HARD)
        old_scores = {r["url"]: (r["score"], r["status"], r["created_at"]) for r in ie.read_csv(self.old)}
        records, why = ie.load(self.cfg)
        self.assertEqual(why, "")
        self.assertEqual({r["url"]: (r["score"], r["status"], r["created_at"]) for r in records}, old_scores)
        self.assertEqual(old_scores[idea(1, "")["url"]][0], 9608)
        self.assertEqual(old_scores[idea(4, "")["url"]][0], 7)  # real votes beat points / 10

    def test_real_and_estimated_votes_are_told_apart_in_the_answer(self):
        self.write_old_csv(self.HARD)
        found = {number(i): i for i in self.ideas("", "--status", "Open")["ideas"]}
        self.assertEqual((found[1]["votes"], found[1]["votes_estimated"]), (9608, False))
        self.assertEqual((found[2]["votes"], found[2]["votes_estimated"]), (50, True))
        self.assertEqual((found[4]["votes"], found[4]["votes_estimated"]), (7, False))
        self.assertEqual((found[5]["votes"], found[5]["votes_estimated"]), (0, False))
        self.assertEqual(found[6]["votes"], "")  # no number is made up

    def test_the_committed_starter_list_moves_with_every_row_and_vote(self):
        shutil.copy2(STARTER, self.old)
        before = ie.read_rows(self.old)
        self.assertGreater(len(before), 20)
        old_scores = {r["url"]: r["score"] for r in ie.read_csv(self.old)}
        with self.assertLogs("ppf", "WARNING"):
            self.assertEqual(self.ideas("", "--status", "Open")["meta"]["searched"], len(before))
        self.assertEqual([r["url"] for r in ie.read_rows(self.db)], [r["url"] for r in before])
        records, _ = ie.load(self.cfg)
        self.assertEqual({r["url"]: r["score"] for r in records}, old_scores)
        self.assertEqual(len(old_scores), len(before))

    def test_an_old_list_that_already_has_text_columns_keeps_its_text(self):
        self.write_old_csv([idea(1, "With text", "Whole\ntext", text_status="full")], ie.LIST_COLUMNS)
        found = self.ideas("whole")["ideas"]
        self.assertEqual([(number(i), i["text_status"]) for i in found], [(1, "full")])

    def test_the_move_happens_once_and_never_overwrites_a_newer_database(self):
        self.write_old_csv(self.HARD[:2])
        self.ideas("title")
        self.save([idea(50, "Newer database row")])
        self.write_old_csv(self.HARD[:1])  # an old file appears again
        self.assertEqual(self.ideas("newer")["meta"]["searched"], 1)
        self.assertTrue(self.old.exists())

    def test_a_missing_old_list_and_database_is_a_note_and_the_starter_rows_answer(self):
        code, out = self.cli("search", "starter", "--sources", "ie", "--format", "json")
        self.assertEqual(code, 0, out)
        result = json.loads(out)
        self.assertEqual(len(result["rows"]), 1)
        self.assertIn("WARNING: the full list", result["meta"]["note"])
        self.assertFalse(self.db.exists())  # a search never creates an empty database

    def test_a_search_never_writes_a_new_export_into_the_database(self):
        self.save([idea(1, "Old idea")])
        before = self.db.read_bytes()
        export = self.downloads / "ideaexchange-export-2026-01-01-100000.csv"
        with open(export, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, ie.EXPORT_COLUMNS, extrasaction="ignore")
            w.writeheader()
            w.writerow(idea(2, "Brand new export idea", "export text", votes="", points="400"))
        self.assertEqual(self.numbers("export"), [2])
        self.assertEqual(self.db.read_bytes(), before)

    def test_merge_keeps_real_votes_and_adds_estimates_for_new_rows(self):
        self.write_old_csv(self.HARD[:1] + self.HARD[3:4])
        export = self.dir / "ideaexchange-export-2026-01-02-100000.csv"
        with open(export, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, ie.EXPORT_COLUMNS, extrasaction="ignore")
            w.writeheader()
            w.writerows([idea(1, "x", points="99999"), idea(4, "y", points="88888"), idea(30, "New one", points="700")])
        with mock.patch.object(ie, "load_config", return_value=self.cfg), redirect_stdout(io.StringIO()):
            self.assertEqual(ie.main(["--merge", str(export)]), 0)
        rows = {ie.idea_key(r["url"]): r for r in ie.read_rows(self.db)}
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[ie.idea_key(idea(1, "")["url"])]["votes"], "9608")
        self.assertEqual(rows[ie.idea_key(idea(4, "")["url"])]["votes"], "7")
        self.assertEqual(rows[ie.idea_key(idea(30, "")["url"])]["votes"], "70")
        self.assertEqual(rows[ie.idea_key(idea(30, "")["url"])]["votes_estimated"], "yes")


# ---------------------------------------------------------------------------------------------------------------
def make_clone(tmp: Path, rows_csv: list[dict] | None = None, with_db: list[dict] | None = None) -> Path:
    """The committed code, config and starter list copied to a temporary folder, as a fresh clone."""
    root = tmp / "clone"
    (root / "data").mkdir(parents=True)
    for py in REPO.glob("*.py"):
        shutil.copy2(py, root / py.name)
    shutil.copy2(REPO / "config.yaml", root / "config.yaml")
    shutil.copy2(STARTER, root / "data" / "ideaexchange.csv")
    if with_db is not None:
        ie.save_rows(root / "data" / "ideaexchange.db", [dict(r) for r in with_db])
    if rows_csv is not None:
        with open(root / "data" / "ideaexchange_local.csv", "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, OLD_COLUMNS + ie.TEXT_COLUMNS, restval="", extrasaction="ignore", lineterminator="\n")
            w.writeheader()
            w.writerows(rows_csv)
    return root


def offline_env(tmp: Path) -> dict:
    """An environment where any socket connection fails with a clear message, and no variable points at real data."""
    guard = tmp / "guard"
    guard.mkdir(exist_ok=True)
    (guard / "sitecustomize.py").write_text(textwrap.dedent("""
        import socket
        def _blocked(*a, **k):
            raise OSError("NETWORK BLOCKED BY THE TEST")
        socket.socket.connect = _blocked
        socket.socket.connect_ex = _blocked
        socket.create_connection = _blocked
        socket.getaddrinfo = _blocked
    """), encoding="utf-8")
    exports = tmp / "no-downloads"
    exports.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k not in ("PPF_IE_LOCAL_CSV", "PYTHONPATH")}
    env.update(PPF_IE_EXPORTS_DIR=str(exports), PYTHONPATH=str(guard), PYTHONIOENCODING="")
    env.pop("PYTHONIOENCODING")
    return env


CLONE_IDEAS = [
    idea(1, "Better alerts", "Tell the admin when a fault stops a flow, by carrier pigeon.", votes="7", points="90"),
    idea(2, "Émoji 🚀 title", "日本語 and Привет", points="900", category="Service - Case Management",
         status="Delivered", sub="Partial"),
    idea(3, "Plain", "", points="50", category=""),
]


class AnyProjectCanRunItOfflineAsTextOrJson(unittest.TestCase):
    """Done when: Any project can run it offline, as text or JSON."""

    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls.tmp_dir.name)
        cls.root = make_clone(cls.tmp, with_db=CLONE_IDEAS)
        cls.elsewhere = cls.tmp / "some other project"
        cls.elsewhere.mkdir()
        cls.env = offline_env(cls.tmp)

    @classmethod
    def tearDownClass(cls):
        cls.tmp_dir.cleanup()

    def run_ppf(self, *args, cwd=None, root=None):
        return subprocess.run([sys.executable, str((root or self.root) / "ppf.py"), *args], cwd=cwd or self.elsewhere,
                              env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=120)

    def test_the_test_itself_blocks_the_network(self):
        proc = subprocess.run([sys.executable, "-c", "import socket; socket.create_connection(('127.0.0.1', 9))"],
                              env=self.env, capture_output=True, text=True)
        self.assertIn("NETWORK BLOCKED BY THE TEST", proc.stderr)

    def test_json_from_another_folder_with_the_network_cut(self):
        proc = self.run_ppf("ideas", "search", "carrier", "--format", "json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual([i["title"] for i in result["ideas"]], ["Better alerts"])
        self.assertEqual({"meta", "ideas"}, set(result))
        self.assertTrue({"query", "filters", "searched", "matches", "shown", "searched_line", "note"} <= set(result["meta"]))
        self.assertTrue({"title", "url", "votes", "status", "category", "subcategory", "text", "text_status",
                         "text_chars", "text_shortened", "matched_in"} <= set(result["ideas"][0]))
        self.assertEqual(result["meta"]["searched"], 3)
        self.assertNotIn("WARNING", result["meta"]["searched_line"])
        self.assertNotIn("NETWORK BLOCKED", proc.stderr)

    def test_text_from_another_folder_with_the_network_cut(self):
        proc = self.run_ppf("ideas", "search", "carrier")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("1. Better alerts", proc.stdout)
        self.assertIn("Full text", proc.stdout)
        self.assertIn("7 votes", proc.stdout)
        self.assertNotIn("Traceback", proc.stderr)

    def test_non_latin_and_emoji_survive_a_pipe(self):
        for fmt in ("text", "json"):
            proc = self.run_ppf("ideas", "search", "", "--category", "Service", "--format", fmt)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("Émoji 🚀 title", proc.stdout if fmt == "text" else json.loads(proc.stdout)["ideas"][0]["title"])

    def test_filters_work_from_another_folder(self):
        proc = self.run_ppf("ideas", "search", "--status", "Partial", "--subcategory", "Case Management", "--format", "json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual([i["title"] for i in json.loads(proc.stdout)["ideas"]], ["Émoji 🚀 title"])

    def test_ppf_search_sources_ie_from_another_folder_offline(self):
        proc = self.run_ppf("search", "carrier", "--sources", "ie", "--format", "json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(json.loads(proc.stdout)["rows"]), 1)

    def test_the_clone_folder_is_not_needed_as_the_current_folder(self):
        here = self.run_ppf("ideas", "search", "carrier", "--format", "json", cwd=self.root)
        there = self.run_ppf("ideas", "search", "carrier", "--format", "json")
        self.assertEqual(json.loads(here.stdout), json.loads(there.stdout))
        self.assertEqual(list(self.elsewhere.iterdir()), [])  # nothing written into the other project's folder

    def test_a_search_does_not_write_the_database(self):
        db = self.root / "data" / "ideaexchange.db"
        before = db.read_bytes()
        self.run_ppf("ideas", "search", "carrier")
        self.assertEqual(db.read_bytes(), before)

    def test_a_search_of_a_clone_without_any_list_uses_the_starter_rows_and_warns(self):
        with tempfile.TemporaryDirectory() as t:
            root = make_clone(Path(t))
            proc = self.run_ppf("ideas", "search", "page", "--format", "json", root=root)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            result = json.loads(proc.stdout)
            self.assertGreaterEqual(result["meta"]["matches"], 1)
            self.assertIn("WARNING", result["meta"]["searched_line"])
            self.assertFalse((root / "data" / "ideaexchange.db").exists())

    def test_the_old_csv_in_a_clone_moves_on_the_first_search_from_any_folder(self):
        with tempfile.TemporaryDirectory() as t:
            root = make_clone(Path(t), rows_csv=CLONE_IDEAS)
            proc = self.run_ppf("ideas", "search", "carrier", "--format", "json", root=root)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["meta"]["matches"], 1)
            self.assertTrue((root / "data" / "ideaexchange.db").exists())
            self.assertFalse((root / "data" / "ideaexchange_local.csv").exists())
            self.assertEqual(len(list((root / "data" / "ideaexchange" / "backup").iterdir())), 1)


# ---------------------------------------------------------------------------------------------------------------
class TheDatabaseStaysOutOfGit(unittest.TestCase):
    """Done when: The database stays out of Git."""

    def ignored(self, path):
        return subprocess.run(["git", "check-ignore", "-q", path], cwd=REPO).returncode == 0

    def test_the_database_and_its_side_files_are_ignored(self):
        for name in ("ideaexchange.db", "ideaexchange.db-wal", "ideaexchange.db-shm", "ideaexchange.db-journal",
                     "ideaexchange.db.1234.tmp"):
            self.assertTrue(self.ignored(f"data/{name}"), name)

    def test_the_configured_database_path_is_ignored(self):
        self.assertTrue(self.ignored(common.load_config()["ideaexchange"]["db_path"]))

    def test_the_backup_and_history_folder_and_the_old_list_are_ignored(self):
        self.assertTrue(self.ignored("data/ideaexchange/backup/ideaexchange_local-before-database-20261221-101010.csv"))
        self.assertTrue(self.ignored("data/ideaexchange/history/2026.json"))
        self.assertTrue(self.ignored("data/ideaexchange_local.csv"))

    def test_the_starter_rows_stay_tracked_and_no_database_is_tracked(self):
        files = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True).stdout.split()
        self.assertIn("data/ideaexchange.csv", files)
        self.assertEqual([f for f in files if f.endswith((".db", ".db-wal", ".sqlite"))], [])

    def test_the_committed_starter_rows_hold_no_idea_text(self):
        with open(STARTER, encoding="utf-8-sig", newline="") as f:
            header = next(csv.reader(f))
        self.assertNotIn("text", header)  # the repo is public; the texts stay in the private database


# ---------------------------------------------------------------------------------------------------------------
class WorkStepsTheReviewWorkbookAndTheHistory(Base):
    """Work step 3: the review workbook keeps working, and the full text is not copied into every history snapshot."""

    LONG_MARK = "UNIQUEMARKERWORD"

    def setUp(self):
        super().setUp()
        long = "Intro sentence. " + "padding words go here. " * 60 + self.LONG_MARK + " " + "more padding. " * 60
        self.save([idea(n, f"Request {n}", long, votes=str(n), points=str(n * 10)) for n in range(1, 21)])
        self.history = self.data / "ideaexchange" / "history"

    def export(self, *rows):
        path = self.downloads / "ideaexchange-export-2026-01-03-101010.csv"
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, ie.EXPORT_COLUMNS, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)

    def test_review_makes_a_workbook_and_keeps_every_text_in_the_database(self):
        out = io.StringIO()
        with redirect_stdout(out):
            review.review(self.cfg, self.db)
        book = self.data / "ideaexchange" / review.WORKBOOK
        self.assertTrue(book.exists())
        with zipfile.ZipFile(book) as z:
            self.assertIsNone(z.testzip())
        self.assertIn("20 saved ideas", out.getvalue())
        self.assertTrue(all(self.LONG_MARK in r["text"] for r in ie.read_rows(self.db)))

    def test_history_snapshots_hold_a_short_preview_not_the_whole_text(self):
        with redirect_stdout(io.StringIO()):
            review.review(self.cfg, self.db)
            self.export(idea(21, "Request 21", "New export text", points="400"))
            review.review(self.cfg, self.db)
        snaps = sorted(self.history.glob("*.json"))
        self.assertGreaterEqual(len(snaps), 2)
        for snap in snaps:
            raw = snap.read_text(encoding="utf-8")
            self.assertNotIn(self.LONG_MARK, raw)  # the marker is far beyond the 200-character preview
            for card in json.loads(raw)["ideas"].values():
                self.assertLessEqual(len(card.get("snippet", "")), 203)
            self.assertLess(len(raw), 20 * 3000)  # 20 ideas of 2,000+ characters each would be over 40,000 alone

    def test_a_review_with_a_new_export_writes_it_into_the_database_with_texts_kept(self):
        self.export(idea(21, "Request 21", "New export text", points="400"),
                    idea(3, "Request 3", "", points="99999"))
        with redirect_stdout(io.StringIO()):
            review.review(self.cfg, self.db)
        rows = {ie.idea_key(r["url"]): r for r in ie.read_rows(self.db)}
        self.assertEqual(len(rows), 21)
        old = rows[ie.idea_key(idea(3, "")["url"])]
        self.assertEqual(old["votes"], "3")  # a real count is never replaced by points / 10
        self.assertEqual(old["points"], "99999")
        self.assertIn(self.LONG_MARK, old["text"])  # an empty export text does not wipe the saved one
        new = rows[ie.idea_key(idea(21, "")["url"])]
        self.assertEqual((new["votes"], new["votes_estimated"], new["text"]), ("40", "yes", "New export text"))

    def test_the_search_after_a_review_still_finds_the_text(self):
        with redirect_stdout(io.StringIO()):
            review.review(self.cfg, self.db)
        self.assertEqual(len(self.numbers(self.LONG_MARK.lower())), 20)


# ---------------------------------------------------------------------------------------------------------------
class EdgeCases(Base):
    """What the issue asked to watch: odd search words, a search while a merge writes, two processes at the start,
    and files that are missing or damaged."""

    def setUp(self):
        super().setUp()
        self.save([
            idea(1, "Alpha idea", "red OR blue near the NEAR word, column title:zebra and text:zebra", votes="5"),
            idea(2, "Beta idea", "plain text with 100% and C++ and a-b-c and what's up"),
            idea(3, 'Gamma "quoted" title', "He said \"hello\" *star* ^caret ~tilde (paren) {brace}"),
        ])

    def test_odd_search_words_never_crash(self):
        odd = ['"', "'", "*", "-", "--", "OR", "AND", "NOT", "NEAR", "NEAR/2", "title:", "text:", "title:alpha", "text:zebra",
               "(", ")", "a(b", '"hello', 'hello"', "^caret", "foo*", "-red", "+red", "{brace}", "col:umn", "100%", "c++",
               "what's", "a-b-c", "\\", "%", "_", "\x01", ";--", "'; DROP TABLE ideas; --", "ideas_fts", "rowid", "é", "🚀",
               "NEAR(red blue)", "red OR", "OR red", "title : alpha", "*:*"]
        for word in odd:
            for query in (word, f"alpha {word}", f"{word} alpha"):
                try:
                    review.find_ideas(self.cfg, query)
                except ValueError as e:  # "give words or a filter" for a query of only signs is an answer, not a crash
                    self.assertIn("Give words", str(e), query)
                except Exception as e:  # noqa: BLE001
                    self.fail(f"{query!r} raised {type(e).__name__}: {e}")
        self.assertEqual(len(ie.read_rows(self.db)), 3)  # and the table is still there

    def test_odd_words_are_literal_words_and_not_search_syntax(self):
        # "title:alpha" must not be read as a column filter: the idea has alpha in its title only by the word alpha
        self.assertLessEqual(set(self.numbers("title:zebra")), {1})  # never an idea without the word
        self.assertNotIn(2, self.numbers("OR"))
        self.assertEqual(self.numbers("red OR blue"), [1])  # all three words, the idea has them all
        self.assertEqual(self.numbers("alpha OR gamma"), [])  # OR is not a way to widen: every word must be there
        self.assertEqual(self.numbers("NEAR"), [1])
        self.assertEqual(self.numbers('"hello"'), [3])
        self.assertEqual(self.numbers("*star*"), [3])
        self.assertEqual(self.numbers("what's"), [2])

    def test_a_search_of_only_signs_is_a_clear_refusal_not_every_idea(self):
        for query in ("*", "-", '"', "&", "- *"):
            code, out = self.cli("ideas", "search", query)
            self.assertEqual(code, 2, query)
            self.assertNotIn("Traceback", out)

    def test_a_question_with_the_topic_word_means_the_other_words(self):
        self.assertEqual(self.numbers("salesforce beta"), [2])

    def test_a_very_long_question_is_an_answer_not_a_crash(self):
        for n in (60, 300):
            query = " ".join(["alpha"] * n)
            self.assertEqual(self.numbers(query), [1])

    def test_an_idea_with_no_category_and_no_text_prints_in_both_formats(self):
        self.save([idea(1, "Bare idea", "", category="", status="", sub="")])
        code, out = self.cli("ideas", "search", "bare")
        self.assertEqual(code, 0, out)
        self.assertIn("no category", out)
        self.assertIn("no status", out)
        self.assertIn("No text saved", out)
        found = self.ideas("bare")["ideas"][0]
        self.assertEqual((found["category"], found["subcategory"], found["text"]), ("", "", ""))

    def test_an_empty_database_file_and_a_damaged_one_are_notes_not_crashes(self):
        for content in (b"", b"this is not a database at all" * 50):
            self.db.write_bytes(content)
            notes = []
            self.assertEqual(ie.search(None, self.cfg, "alpha", None, notes=notes), [])
            self.assertEqual(len(notes), 1, content[:10])
            self.assertIn("ideaexchange skipped", notes[0])
            code, out = self.cli("ideas", "search", "alpha")
            self.assertEqual(code, 2)
            self.assertNotIn("Traceback", out)

    def test_merge_onto_a_damaged_database_says_what_to_do_and_is_not_a_traceback(self):
        self.db.write_bytes(b"this is not a database at all" * 50)
        export = self.dir / "ideaexchange-export-2026-03-03-100000.csv"
        with open(export, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, ie.EXPORT_COLUMNS, extrasaction="ignore")
            w.writeheader()
            w.writerow(idea(40, "New one"))
        with mock.patch.object(ie, "load_config", return_value=self.cfg), redirect_stdout(io.StringIO()):
            try:
                code = ie.main(["--merge", str(export)])
            except SystemExit as e:  # the importer's own way to refuse with a sentence
                code = e.code
            except Exception as e:  # noqa: BLE001
                self.fail(f"--merge onto a damaged database raised {type(e).__name__}: {e}")
        self.assertNotEqual(code, 0)

    def test_a_search_while_a_merge_writes_sees_the_old_list_or_the_new_one(self):
        self.maxDiff = None
        small = [idea(n, f"Alpha {n}", "x") for n in range(1, 41)]
        large = [idea(n, f"Alpha {n}", "x") for n in range(1, 91)]
        self.save(small)
        done = threading.Event()
        errors, seen = [], set()

        def writer():
            try:
                for i in range(25):
                    self.save(large if i % 2 == 0 else small)
            except Exception as e:  # noqa: BLE001
                errors.append(f"writer {type(e).__name__}: {e}")
            finally:
                done.set()

        def reader():
            while not done.is_set():
                notes = []
                try:
                    rows = ie.search(None, self.cfg, "alpha", None, notes=notes)
                except Exception as e:  # noqa: BLE001
                    errors.append(f"reader {type(e).__name__}: {e}")
                    return
                if notes:
                    errors.append(f"reader skipped: {notes}")
                seen.add(len(rows))

        threads = [threading.Thread(target=writer)] + [threading.Thread(target=reader) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=90)
        self.assertEqual(errors, [])
        self.assertLessEqual(seen, {40, 90}, "a reader saw a half-written list")
        self.assertTrue(seen)

    def test_a_database_written_for_the_first_time_is_never_seen_empty_by_a_search(self):
        """save_rows makes the file before it fills it. A search in between must not report 'no such table'."""
        target = self.data / "fresh.db"
        self.cfg["ideaexchange"]["db_path"] = str(target)
        done, errors = threading.Event(), []
        rows = [idea(n, f"Alpha {n}", "x" * 200) for n in range(1, 400)]

        def writer():
            idea_db_rows = [dict(r) for r in rows]
            ie.save_rows(target, idea_db_rows)
            done.set()

        def reader():
            while not done.is_set():
                if not target.exists():
                    continue
                notes = []
                found = ie.search(None, self.cfg, "alpha", None, notes=notes)
                if notes:
                    errors.append(notes[0])
                elif len(found) not in (len(rows), 1):  # 1: the starter row is not "alpha", so only a full list answers
                    errors.append(f"{len(found)} rows")

        t = [threading.Thread(target=writer), threading.Thread(target=reader)]
        for x in t:
            x.start()
        for x in t:
            x.join(timeout=60)
        self.assertEqual(errors[:3], [])

    def test_a_csv_named_by_the_environment_variable_is_still_read_as_a_csv(self):
        csv_list = self.dir / "mine.csv"
        self.save([idea(1, "CSV only idea", "csv text word")], csv_list)
        with mock.patch.dict(os.environ, PPF_IE_LOCAL_CSV=str(csv_list)):
            self.assertEqual(self.numbers("csv"), [1])

    def test_an_empty_environment_variable_means_no_full_list(self):
        self.save([idea(1, "Db only idea")])
        with mock.patch.dict(os.environ, PPF_IE_LOCAL_CSV=""):
            records, why = ie.load(self.cfg)
            self.assertEqual(why, "")
            self.assertEqual([r["title"] for r in records], ["Starter row about flows"])

    def test_an_export_with_a_changed_status_shows_in_a_search_without_writing_the_database(self):
        self.save([idea(1, "Alpha idea", "text", status="Open")])
        with open(self.downloads / "ideaexchange-export-2026-02-02-120000.csv", "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, ie.EXPORT_COLUMNS, extrasaction="ignore")
            w.writeheader()
            w.writerow(idea(1, "Alpha idea", "", status="Delivered", sub="Complete"))
        found = self.ideas("alpha")["ideas"][0]
        self.assertEqual(found["status"], "Delivered")
        self.assertEqual(found["text"], "text")  # the export had no text: the saved one stays


class TwoProcessesStartTheMoveAtTheSameMoment(unittest.TestCase):
    """The old list is moved on the first command. Two commands started together (two Claude sessions) must both
    answer, and must leave one database that holds every idea."""

    ROWS = 1500
    PROCESSES = 4
    ROUNDS = 3

    def test_simultaneous_first_searches_all_answer_and_the_move_happens_once(self):
        self.maxDiff = None
        rows = [idea(n, f"Request number {n}", ("text of idea %d " % n) * 40, points=str(n * 10), votes=str(n))
                for n in range(1, self.ROWS + 1)]
        failures = []
        for round_no in range(self.ROUNDS):
            with tempfile.TemporaryDirectory() as t:
                tmp = Path(t)
                root = make_clone(tmp, rows_csv=rows)
                env = offline_env(tmp)
                driver = tmp / "driver.py"
                driver.write_text(textwrap.dedent("""
                    import sys, time
                    sys.path.insert(0, sys.argv[1])
                    import ppf
                    wait = float(sys.argv[2]) - time.time()
                    if wait > 0:
                        time.sleep(wait)
                    sys.exit(ppf.main(sys.argv[3:]))
                """), encoding="utf-8")
                start = time.time() + 4
                procs = [subprocess.Popen([sys.executable, str(driver), str(root), str(start), "ideas", "search",
                                           "request", "--limit", "1", "--format", "json"], cwd=tmp, env=env,
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
                         for _ in range(self.PROCESSES)]
                for p in procs:
                    out, err = p.communicate(timeout=120)
                    if p.returncode != 0:
                        failures.append(f"round {round_no}: exit {p.returncode}: {err.strip()[-300:]}")
                        continue
                    searched = json.loads(out)["meta"]["searched"]
                    if searched != self.ROWS:
                        failures.append(f"round {round_no}: searched {searched}, expected {self.ROWS}")
                data = root / "data"
                self.assertTrue((data / "ideaexchange.db").exists(), round_no)
                self.assertEqual(len(ie.read_rows(data / "ideaexchange.db")), self.ROWS)
                backups = list((data / "ideaexchange" / "backup").iterdir())
                if len(backups) != 1:
                    failures.append(f"round {round_no}: {len(backups)} backups, expected 1")
                self.assertFalse((data / "ideaexchange_local.csv").exists(), round_no)
                self.assertEqual([p.name for p in data.iterdir() if p.name.endswith(".tmp")], [], round_no)
        self.assertEqual(failures, [])


if __name__ == "__main__":
    unittest.main()
