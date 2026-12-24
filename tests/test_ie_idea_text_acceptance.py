# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #118: the IdeaExchange extension saves what an idea says, not only its title.

No network, and nothing from data\\ or Downloads: every file lives in a temporary folder, and the environment
variables PPF_IE_LOCAL_CSV and PPF_IE_EXPORTS_DIR point there. The browser tests run the real extension (and its
extract.js) in Chromium on made-up pages written below; every request is answered by the test and host names do
not resolve, so nothing reaches ideas.salesforce.com. They are skipped where node, Playwright or Chromium is
missing (as in CI). Each test is named after the "Done when" line it checks."""

from __future__ import annotations

import csv
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import idea_review as review
import import_ideaexchange as ie
from common import ROOT

CHROMIUM = Path(os.environ.get("PPF_CHROMIUM", "D:/Cache/ms-playwright/chromium-1255/chrome-win64/chrome.exe"))
PLAYWRIGHT = Path("C:/Users/Sean/.claude/tools/node_modules/playwright")
BASE = "https://ideas.salesforce.com/s/idea/"
OLD_HEADER = ["title", "url", "points", "status", "substatus", "posted_date", "category"]


def idea_url(n):
    return f"{BASE}a0B{n:012}AAA"


def export_row(n, title=None, points="450", status="Open", sub="", date="2015-03-05", category="Platform - Lists",
               text="", text_status=""):
    return [title or f"Request {n}", idea_url(n), points, status, sub, date, category, text, text_status]


NASTY = [
    'He said "hi", then left,\nand the second line has a comma, too.',
    "=SUM(A1) is where it starts",
    "+1 and -1 and @here",
    "在庫を並べ替える機能が欲しい。 Größe ändern, naïve café \U0001F600 العربية",
    "Ends in dots...",
    "Ends in a real ellipsis \u2026",
    "line one\r\nline two\r\n\r\nline four",
    "'quoted' start and a tab\there",
    "x" * 100_000,
]


class Folder(unittest.TestCase):
    """A temporary private list, exports folder and starter, with the two environment variables pointed there."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.exports = self.dir / "downloads"
        self.exports.mkdir()
        self.other = self.dir / "elsewhere"
        self.other.mkdir()
        self.local = self.dir / "full.csv"
        self.starter = self.dir / "starter.csv"
        self.cfg = {"topic": "Salesforce", "ideaexchange": {
            "csv_path": str(self.starter), "local_csv_path": str(self.local), "exports_dir": str(self.exports),
            "categories": ["Sales", "Service"], "add_topic_below": 3}}
        self.enterContext(patch.dict(os.environ, PPF_IE_LOCAL_CSV=str(self.local), PPF_IE_EXPORTS_DIR=str(self.exports)))

    def write_export(self, path, header, rows):
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows([header, *rows])
        return path

    def export(self, name, *rows, folder=None):
        return self.write_export((folder or self.other) / f"ideaexchange-export-{name}.csv", ie.EXPORT_COLUMNS, rows)

    def merge(self, *files):
        with redirect_stdout(io.StringIO()):
            ie.merge_exports(self.local, list(files))
        return {ie.idea_key(r["url"]): r for r in ie.read_rows(self.local)}


class Done3OldExports(Folder):
    def test_done3_old_seven_column_export_still_imports(self):
        old = self.write_export(self.other / "ideaexchange-export-1.csv", OLD_HEADER,
                                [export_row(1, points="900", text="")[:7], export_row(2, "Another", points="30")[:7]])
        rows = self.merge(old)
        self.assertEqual(sorted(r["title"] for r in rows.values()), ["Another", "Request 1"])
        self.assertEqual((rows[ie.idea_key(idea_url(1))]["points"], rows[ie.idea_key(idea_url(1))]["text"]), ("900", ""))

    def test_done3_old_export_in_the_downloads_folder_is_searched_and_keeps_the_saved_text_and_real_votes(self):
        ie.save_rows(self.local, [dict(title="Request 1", url=idea_url(1), points="100", votes="12", status="Open",
                                      posted_date="2010-01-01", comments="3", text="All of it", text_status="full")])
        self.write_export(self.exports / "ideaexchange-export-2026-01-01-000001.csv", OLD_HEADER, [export_row(1, points="999")[:7]])
        records, why = ie.load(self.cfg)
        self.assertEqual(why, "")
        self.assertEqual([(r["title"], r["score"]) for r in records], [("Request 1", 12)])
        with redirect_stdout(io.StringIO()):
            ie.merge_exports(self.local, ie.export_files(self.cfg))
        row = ie.read_rows(self.local)[0]
        self.assertEqual((row["points"], row["votes"], row["text"], row["text_status"]), ("999", "12", "All of it", "full"))

    def test_done3_the_old_header_with_a_crlf_and_bom_file_made_by_chrome_imports(self):
        path = self.other / "ideaexchange-export-1.csv"
        path.write_bytes(("\ufeff" + ",".join(OLD_HEADER) + "\r\n" + ",".join(export_row(1)[:7]) + "\r\n").encode("utf-8"))
        self.assertEqual(len(ie.read_export(path)), 1)

    def test_done3_a_header_with_only_one_new_column_or_an_extra_one_is_refused_and_nothing_is_written(self):
        ie.save_rows(self.local, [dict(title="Request 1", url=idea_url(1), points="100", votes="12", status="Open",
                                      posted_date="2010-01-01", comments="3")])
        before = self.local.read_bytes()
        for name, header in (("one", OLD_HEADER + ["text"]), ("author", ie.EXPORT_COLUMNS + ["author"]),
                             ("swapped", OLD_HEADER + ["text_status", "text"])):
            with self.subTest(header=name), self.assertRaises(SystemExit):
                self.merge(self.write_export(self.other / f"ideaexchange-export-{name}.csv", header, [["x"] * len(header)]))
        self.assertEqual(self.local.read_bytes(), before)


class Done4Previews(Folder):
    def local_rows(self):
        rows = []
        for n in range(1, 31):
            row = dict(title=f"Request {n}", url=idea_url(n), points=str(n * 100), votes=str(n * 7), status="Open",
                       posted_date="2010-01-01", comments=str(n), substatus="Submitted", category="Sales - Accounts")
            if n % 3 == 0:  # an estimate from an earlier list export
                row.update(votes=str(n * 10), votes_estimated="yes")
            rows.append(row)
        return rows

    def test_done4_previews_land_in_the_list_and_no_real_vote_count_changes(self):
        ie.save_rows(self.local, self.local_rows())
        before = {ie.idea_key(r["url"]): r for r in ie.read_rows(self.local)}
        previews = [export_row(n, f"Request {n}", points=str(n * 100 + 5), status="Open", sub="Submitted",
                               category="Sales - Accounts", text=f"Preview of idea {n}, with a comma. " + "w" * 160 + "...",
                               text_status="cut off") for n in range(1, 21)]  # 20 of the 30 ideas
        after = self.merge(self.export("1", *previews))
        self.assertEqual(len(after), 30)
        for key, old in before.items():
            new = after[key]
            n = int(old["title"].split()[1])
            if n <= 20:
                self.assertEqual((new["text_status"], new["text"].startswith(f"Preview of idea {n},")), ("cut off", True), key)
            else:
                self.assertEqual(new, {**old, "text": "", "text_status": ""}, "an idea outside the export changed")
            if not old.get("votes_estimated"):
                self.assertEqual((new["votes"], new["votes_estimated"]), (old["votes"], ""), f"real votes of {key} changed")

    def test_done4_a_full_text_from_an_idea_page_then_a_later_preview_keeps_the_full_text_and_the_votes(self):
        ie.save_rows(self.local, self.local_rows())
        full = "The whole idea, line one.\nLine two, with \"quotes\"."
        n = 5
        self.merge(self.export("1", export_row(n, f"Request {n}", points="500", text=full, text_status="full")))
        after = self.merge(self.export("2", export_row(n, f"Request {n}", points="777", text=full[:20] + "...", text_status="cut off")))
        row = after[ie.idea_key(idea_url(n))]
        self.assertEqual((row["text"], row["text_status"], row["points"], row["votes"], row["votes_estimated"]),
                         (full, "full", "777", "35", ""))

    def test_done4_a_preview_then_the_idea_page_replaces_the_preview(self):
        ie.save_rows(self.local, self.local_rows())
        n = 7
        self.merge(self.export("1", export_row(n, f"Request {n}", text="The start...", text_status="cut off")))
        row = self.merge(self.export("2", export_row(n, f"Request {n}", text="The start of it, and then the end...", text_status="full")))[ie.idea_key(idea_url(n))]
        self.assertEqual((row["text"], row["text_status"]), ("The start of it, and then the end...", "full"))

    def test_done4_an_author_text_that_ends_in_dots_is_kept_as_cut_off_until_the_idea_page_says_full(self):
        row = {}
        ie.keep_text(row, "I wish it just worked...", "")  # no status: ends in dots
        self.assertEqual((row["text"], row["text_status"]), ("I wish it just worked...", "cut off"))
        ie.keep_text(row, "I wish it just worked...", "full")  # the idea page proved it whole
        self.assertEqual(row["text_status"], "full")
        ie.keep_text(row, "I wish it just worked...", "cut off")  # the list shows it again
        self.assertEqual((row["text"], row["text_status"]), ("I wish it just worked...", "full"))

    def test_done4_keep_text_edges(self):
        for text, status, expect in (("abc", "FULL", ("abc", "full")), ("abc...", "", ("abc...", "cut off")),
                                     ("abc", "garbage", ("abc", "full")), ("  spaced  ", "full", ("spaced", "full")),
                                     ("abc\u2026", "", ("abc\u2026", "cut off"))):
            row = {}
            ie.keep_text(row, text, status)
            self.assertEqual((row["text"], row["text_status"]), expect, (text, status))
        for text in ("", "   ", "\n\t", None):
            row = {"text": "kept", "text_status": "full"}
            ie.keep_text(row, text, "full")
            self.assertEqual(row, {"text": "kept", "text_status": "full"}, repr(text))
            empty = {}
            ie.keep_text(empty, text, "full")
            self.assertEqual(empty, {}, repr(text))

    def test_done4_nasty_texts_survive_the_export_the_merge_the_local_list_and_a_second_merge(self):
        ie.save_rows(self.local, self.local_rows())
        files = []
        for i, text in enumerate(NASTY):
            n = i + 1
            files.append(export_row(n, f"Request {n}", text=text, text_status="full"))
        merged = self.merge(self.export("1", *files))
        again = self.merge(self.export("2", *files))
        self.assertEqual(merged, again, "importing the same texts twice changed the list")
        for i, text in enumerate(NASTY):
            row = merged[ie.idea_key(idea_url(i + 1))]
            self.assertEqual(row["text"], text.strip(), f"text {i} was changed")
            self.assertEqual(row["votes"], "45" if (i + 1) % 3 == 0 else str((i + 1) * 7), "votes changed")  # an estimate follows the new points

    def test_done4_search_and_scoring_still_read_a_list_with_text_columns(self):
        ie.save_rows(self.local, [dict(title="Report limit on rows", url=idea_url(1), points="1000", votes="120", status="Open",
                                      posted_date="2010-01-01", comments="5", text="Line one\nLine two, \"x\"", text_status="full")])
        records, why = ie.load(self.cfg)
        self.assertEqual(why, "")
        self.assertEqual([(r["title"], r["score"], r["status"]) for r in records], [("Report limit on rows", 120, "Open")])
        self.assertEqual(ie.search(None, self.cfg, "report limit", None)[0]["score"], 120)


class Done5NoNamesNoComments(Folder):
    def test_done5_the_columns_have_room_for_no_poster_and_no_comment(self):
        for column in ie.EXPORT_COLUMNS + ie.REQUIRED_COLUMNS + ie.OPTIONAL_COLUMNS:
            self.assertNotRegex(column, r"(?i)author|poster|user|name|comment_text|reply|body")
        self.assertEqual(ie.EXPORT_COLUMNS, OLD_HEADER + ["text", "text_status", "votes", "update_text", "release", "release_url",
                                                          "merged_into", "page_read"])  # issue #152
        ie.save_rows(self.local, [dict(title="T", url=idea_url(1), points="1", votes="1", status="Open", posted_date="2010-01-01",
                                      comments="3", author="Jane Poster", poster="Jane Poster", text="x", text_status="full")])
        self.assertNotIn("Jane Poster", self.local.read_text(encoding="utf-8"))
        self.assertEqual(self.local.read_text(encoding="utf-8").splitlines()[0],
                         ",".join(ie.REQUIRED_COLUMNS + ie.OPTIONAL_COLUMNS + ie.TEXT_COLUMNS))


# --- The review (python ppf.py ideas review) ---------------------------------------------------------------------


class Review(Folder):
    def setUp(self):
        super().setUp()
        ie.save_rows(self.starter, [dict(title="Request 1", url=idea_url(1), points="50", votes="5", status="Open",
                                         posted_date="2012-01-01", comments="0", category="Sales - Accounts"),
                                    dict(title="Request 2", url=idea_url(2), points="40", votes="4", status="Open",
                                         posted_date="2012-01-02", comments="0", category="Sales - Accounts")])
        self.publish = self.enterContext(patch.object(review, "publish"))
        self.history = ie.review_dir(self.local) / "history"
        self.clock = 0

    def drop(self, *rows):
        """A new export into the downloads folder; the name carries the time, so later ones are newer."""
        self.clock += 1
        self.write_export(self.exports / f"ideaexchange-export-2026-01-01-1500{self.clock:02}.csv", ie.EXPORT_COLUMNS, rows)

    def run_review(self, results=None):
        with redirect_stdout(io.StringIO()):
            review.review(self.cfg, self.local, results)
        return self.publish.call_args.args[1]

    def snapshots(self):
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(self.history.glob("*.json"))]


class ReviewTests(Review):
    LONG = "Paragraph one is here, with a \"quote\".\n" + "Second paragraph, " * 40 + "\nTHE-VERY-END-MARKER"

    def test_review_keeps_the_full_text_in_the_local_csv_and_out_of_the_history_snapshots(self):
        self.drop(export_row(1, text=self.LONG, text_status="full"), export_row(2, text="Preview...", text_status="cut off"))
        state = self.run_review()
        saved = {ie.idea_key(r["url"]): r for r in ie.read_rows(self.local)}
        self.assertEqual(saved[ie.idea_key(idea_url(1))]["text"], self.LONG)
        self.assertEqual(saved[ie.idea_key(idea_url(1))]["text_status"], "full")
        self.assertEqual(saved[ie.idea_key(idea_url(2))]["text_status"], "cut off")
        self.assertEqual(saved[ie.idea_key(idea_url(1))]["votes"], "5", "a real vote count changed")
        files = sorted(self.history.glob("*.json"))
        self.assertTrue(files)
        for path in files:
            raw = path.read_text(encoding="utf-8")
            self.assertNotIn("THE-VERY-END-MARKER", raw, f"{path.name} holds the full text")
            self.assertNotIn("Second paragraph, Second paragraph, Second paragraph, Second paragraph, Second paragraph, "
                             "Second paragraph, Second paragraph, Second paragraph, Second paragraph, Second paragraph, "
                             "Second paragraph, Second paragraph, Second paragraph, Second paragraph, Second paragraph, "
                             "Second paragraph, Second paragraph, Second paragraph, Second paragraph, Second paragraph, "
                             "Second paragraph", raw)
            for idea in json.loads(raw)["ideas"].values():
                self.assertNotIn("text", idea)
                self.assertLessEqual(len(idea["snippet"]), 203)
        self.assertEqual(state["ideas"][ie.idea_key(idea_url(1))]["snippet"], ie.preview(self.LONG))

    def test_review_never_loses_a_saved_text_when_a_later_export_has_none_or_only_a_preview(self):
        self.drop(export_row(1, text=self.LONG, text_status="full"))
        self.run_review()
        self.drop(export_row(1, points="60"), export_row(2, text="Start of two...", text_status="cut off"))
        self.run_review()
        self.drop(export_row(1, points="61", text=self.LONG[:30] + "...", text_status="cut off"))
        self.run_review()
        saved = {ie.idea_key(r["url"]): r for r in ie.read_rows(self.local)}
        self.assertEqual((saved[ie.idea_key(idea_url(1))]["text"], saved[ie.idea_key(idea_url(1))]["text_status"]), (self.LONG, "full"))
        self.assertEqual(saved[ie.idea_key(idea_url(1))]["points"], "61")
        self.assertEqual(saved[ie.idea_key(idea_url(2))]["text"], "Start of two...")

    def test_review_does_not_count_an_added_text_as_a_change(self):
        # Snapshot 1 baseline, snapshot 2 a real change (idea 1 gains 30 points), then only a text arrives by --merge.
        self.drop(export_row(1, points="50"), export_row(2, points="40"))
        self.run_review()
        self.drop(export_row(1, points="80"))
        second = self.run_review()
        one, two = ie.idea_key(idea_url(1)), ie.idea_key(idea_url(2))
        self.assertEqual((second["ideas"][one]["points"], second["ideas"][one]["prior_points"]), ("80", "50"))
        marked = {k: second["ideas"][k] for k in (one, two)}
        count = len(list(self.history.glob("*.json")))
        # Review again with nothing new: no new snapshot.
        self.run_review()
        self.assertEqual(len(list(self.history.glob("*.json"))), count, "a review with nothing new wrote a snapshot")
        # The idea page's export is merged into the private list (python import_ideaexchange.py --merge <file>).
        self.merge(self.export("page", export_row(1, points="80", text="Now the full text.\nSecond line.", text_status="full"),
                               export_row(2, points="40", text="Idea two says this...", text_status="cut off")))
        third = self.run_review()
        self.assertEqual(len(list(self.history.glob("*.json"))), count + 1, "the new text was not recorded")
        for key in (one, two):
            after, before = third["ideas"][key], marked[key]
            self.assertTrue(after["snippet"], key)
            self.assertFalse(after["seen"], f"{key} was marked seen only because a text was added")
            for field in ("points", "status", "substatus", "prior_points", "prior_status", "prior_substatus", "new", "last", "first"):
                self.assertEqual(after[field], before[field], f"{field} of {key} changed only because a text was added")
        self.assertEqual(third["ideas"][one]["snippet"], "Now the full text. Second line.")
        # And the same state again writes nothing more.
        self.run_review()
        self.assertEqual(len(list(self.history.glob("*.json"))), count + 1)

    def test_review_with_a_browser_pull_keeps_text_under_either_key_name(self):
        pulled = {"Sales": [dict(title="Request 1", url=idea_url(1), points="55", status="Open", substatus="", category="Sales - Accounts",
                                 posted_date="2012-01-01", snippet="Old pull name for the preview..."),
                            dict(title="Request 2", url=idea_url(2), points="45", status="Open", substatus="", category="Sales - Accounts",
                                 posted_date="2012-01-02", text="New pull name", text_status="full")]}
        self.drop(export_row(1), export_row(2))
        self.run_review()
        self.run_review(pulled)
        saved = {ie.idea_key(r["url"]): r for r in ie.read_rows(self.local)}
        self.assertEqual((saved[ie.idea_key(idea_url(1))]["text"], saved[ie.idea_key(idea_url(1))]["text_status"]),
                         ("Old pull name for the preview...", "cut off"))
        self.assertEqual(saved[ie.idea_key(idea_url(2))]["text"], "New pull name")
        self.assertEqual(saved[ie.idea_key(idea_url(2))]["votes"], "4")
        for path in self.history.glob("*.json"):
            self.assertNotIn('"text"', path.read_text(encoding="utf-8"))


# --- The extension in a browser ----------------------------------------------------------------------------------

IDEA_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Made-up</title></head><body><main>
<div id="detail"><h1 class="idx-record-detail-title">{title}</h1>
<div class="cloud-and-category-text"><span>Sales</span> / <span>Accounts &amp; Contacts</span></div>
<div class="idx-description-container"><div class="idx-record-detail-body">{body}</div></div><button>Follow</button></div>
<div id="update" class="idx-idea-pinned-post"><h2>Update from Salesforce</h2><a href="/s/user-profile?userid=1">Staff Person</a>
<div class="idx-body">STAFF-UPDATE-TEXT is not the idea.</div></div>
<aside><div class="idx-points">1,234 Points</div><div class="idx-votes">99 Votes</div>
<div class="status-container"><div class="primary">In Development</div><div class="secondary">Building</div><div>Winter '27</div></div>
<div class="posted-date">{posted}</div><a href="/s/user-profile?userid=3">Poster Person</a></aside>
<section id="comments"><h2>Comments</h2><a href="/s/user-profile?userid=2">Comment Person</a>
<p>COMMENT-TEXT 77 Points</p><div class="posted-date">Posted March 3, 2020</div><div class="idx-points">9 Points</div></section>
</main></body></html>"""

POSTED = "Posted January 24, 2007"

IDEA_CASES = {
    "mixed": ('<p>Line one, with "quotes" and commas.</p><p>=1+1 starts a line</p><p>+cmd|\' /C calc\'!A0</p><p>@SUM(1)</p><p>- a dash</p>',
              'Line one, with "quotes" and commas.\n=1+1 starts a line\n+cmd|\' /C calc\'!A0\n@SUM(1)\n- a dash'),
    "formula_start": ('<p>=HYPERLINK("http://x.example","click")</p><p>second</p>', '=HYPERLINK("http://x.example","click")\nsecond'),
    "non_english": ("<p>在庫を並べ替える機能が欲しい。</p><p>Größe ändern \u2014 naïve café \U0001F600 العربية</p>",
                    "在庫を並べ替える機能が欲しい。\nGröße ändern \u2014 naïve café \U0001F600 العربية"),
    "ends_in_dots": ("<p>I wish it would just work...</p>", "I wish it would just work..."),
    "empty": ("", ""),
    "hidden": ('<p>Visible</p><p style="display:none">HIDDEN-TEXT</p><script>var x = "SCRIPT-TEXT"</script><style>.a{}</style>', "Visible"),
    "inline_poster": ("<p>Plain</p>", "Plain"),
    "spaces": ("<p>a\tb&nbsp;c   d</p>", "a b c d"),
    "angle": ("<p>&lt;b&gt;not bold&lt;/b&gt; &amp; &lt;script&gt;x&lt;/script&gt;</p>", "<b>not bold</b> & <script>x</script>"),
    "long": ("".join(f"<p>Paragraph {i}, with words and a comma.</p>" for i in range(1, 801)),
             "\n".join(f"Paragraph {i}, with words and a comma." for i in range(1, 801))),
}


def list_card(n, title, content, container=True):
    inner = (f'<span>Sales - Accounts</span><span>Posted 03/05/2015 by </span><a href="/s/user-profile?userid=9">Jane Poster</a>{content}')
    holder = f'<div class="idea-result-description__container">{inner}</div>' if container else inner
    return (f'<div class="card"><a href="/s/idea/a0BMADEUP0000{n:02d}AAA/slug">{title}</a>{holder}'
            f'<b>1,200</b><span>Points</span><span>OPEN</span></div>')


def content(text):
    return f'<div class="idea-result-description__content">{text}</div>'


LIST_CASES = {  # name -> (card html pieces, expected text, expected status)
    "exactly200": (content("e" * 200), "e" * 200, "list"),
    "cut": (content("c" * 200 + "..."), "c" * 200 + "...", "cut off"),
    "short": (content("Please add it."), "Please add it.", "list"),
    "short_dots": (content("It should just work..."), "It should just work...", "cut off"),
    "none": ("", "", ""),
    "ellipsis_char": (content("Cut here\u2026"), "Cut here\u2026", "cut off"),
    "csv_chars": (content('He said "hi", then left'), 'He said "hi", then left', "list"),
    "formula": (content("=SUM(A1)+1 is how it starts"), "=SUM(A1)+1 is how it starts", "list"),
    "non_english": (content("在庫を並べ替える機能 \U0001F600 العربية"), "在庫を並べ替える機能 \U0001F600 العربية", "list"),
    "starts_created": (content("Created reports by hand take hours"), "Created reports by hand take hours", "list"),
    "starts_submitted": (content("Submitted requests by users are slow"), "Submitted requests by users are slow", "list"),
    "same_as_title": (content("Same words as the title"), "Same words as the title", "list"),
    "paragraph_outside_container": ("<p>A plain paragraph, outside any box.</p>", "A plain paragraph, outside any box.", "list"),
}

# Texts the list reader drops today: a first word that looks like the poster line, or the title repeated.
DROPPED = ("starts_created", "starts_submitted", "same_as_title")

RUNNER = r"""
import { createRequire } from "module";
import { readFileSync } from "fs";
import { join } from "path";
const { chromium } = createRequire("C:/Users/Sean/.claude/tools/package.json")("playwright");
const [exe, ext, out, casesFile] = process.argv.slice(2);
const cases = JSON.parse(readFileSync(casesFile, "utf8"));
const extractJs = readFileSync(join(ext, "extract.js"), "utf8");
const ctx = await chromium.launchPersistentContext(join(out, "profile"), {
  headless: false, executablePath: exe, acceptDownloads: true,
  args: ["--window-position=-2400,-2400", `--disable-extensions-except=${ext}`, `--load-extension=${ext}`,
         "--host-resolver-rules=MAP * ~NOTFOUND"],
});
const answer = { ideas: {}, lists: {} };
let html = "";
try {
  await ctx.route(/^https?:/, (r) => r.fulfill({ contentType: "text/html", body: html }));
  const admin = await ctx.newPage();
  await admin.goto("chrome://extensions");
  const id = await admin.evaluate(() => chrome.developerPrivate.getExtensionsInfo().then((x) => x[0].id));
  const page = ctx.pages()[0];
  const popup = await ctx.newPage();
  await popup.addInitScript(() => {
    const real = chrome.tabs.query.bind(chrome.tabs);
    chrome.tabs.query = async () => (await real({})).filter((t) => !(t.url || "").startsWith("chrome")).slice(0, 1);
  });
  for (const c of cases.ideas) {
    html = c.html;
    await page.goto(c.url);
    await popup.goto(`chrome-extension://${id}/popup.html`);
    await popup.waitForTimeout(300);
    const [file] = await Promise.all([page.waitForEvent("download", { timeout: 60000 }), popup.click("#export")]);
    await popup.waitForFunction(() => !document.getElementById("export").disabled);
    const path = join(out, `${c.name}.csv`);
    await file.saveAs(path);
    answer.ideas[c.name] = { path, name: file.suggestedFilename(), message: await popup.textContent("#result") };
  }
  html = cases.list;
  await page.goto("https://example.com/list");
  await page.addScriptTag({ content: extractJs });
  answer.lists = await page.evaluate(() => { const r = ideaExport.extractPage(document); return { rows: r.rows, csv: ideaExport.toCsv(r.rows), missing: r.missing }; });
  answer.listPage = await page.evaluate(() => ({
    notAnIdea: ideaExport.readIdea(document, "https://ideas.salesforce.com/s/search?q=1"),
    noBox: ideaExport.readIdea(document, "https://ideas.salesforce.com/s/idea/a0BMADEUP000001AAA"),
  }));
} finally {
  await ctx.close();
}
console.log(JSON.stringify(answer));
"""


@unittest.skipUnless(shutil.which("node") and CHROMIUM.exists() and PLAYWRIGHT.exists(), "Chromium or Playwright not on this machine")
class BrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.tmp.cleanup)
        out = Path(cls.tmp.name)
        ideas = []
        for name, (body, _) in IDEA_CASES.items():
            posted = "Posted 01/24/2007 by Poster Person" if name == "inline_poster" else POSTED
            ideas.append({"name": name, "url": f"{BASE}a0BMADEUP000001AAA/made-up-slug?tab=1",
                          "html": IDEA_PAGE.format(title='Made-up, "title"', body=body, posted=posted)})
        cards = [list_card(i, f"Made-up title {i}", html, container="outside" not in name)
                 for i, (name, (html, _, _)) in enumerate(LIST_CASES.items(), start=1)]
        # "same_as_title" repeats its own title as the text.
        index = list(LIST_CASES).index("same_as_title") + 1
        cards[index - 1] = list_card(index, "Same words as the title", content("Same words as the title"))
        page = f'<!doctype html><html><head><meta charset="utf-8"></head><body><main><div id="list">{"".join(cards)}</div></main></body></html>'
        (out / "cases.json").write_text(json.dumps({"ideas": ideas, "list": page}), encoding="utf-8")
        (out / "run.mjs").write_text(RUNNER, encoding="utf-8")
        run = subprocess.run(["node", str(out / "run.mjs"), str(CHROMIUM), str(ROOT / "extension"), str(out), str(out / "cases.json")],
                             capture_output=True, text=True, encoding="utf-8", timeout=240)
        if run.returncode:
            raise AssertionError(run.stderr)
        cls.got = json.loads(run.stdout)
        cls.raw = {n: Path(v["path"]).read_text(encoding="utf-8-sig") for n, v in cls.got["ideas"].items()}
        cls.read = {n: ie.read_export(Path(v["path"])) for n, v in cls.got["ideas"].items()}

    def test_done2_one_click_saves_title_link_category_status_points_date_and_full_text_for_every_nasty_text(self):
        for name, (_, expected) in IDEA_CASES.items():
            with self.subTest(case=name):
                self.assertEqual(len(self.read[name]), 1)
                row = self.read[name][0]
                self.assertEqual(row["title"], 'Made-up, "title"')
                self.assertEqual(row["url"], BASE + "a0BMADEUP000001AAA")
                self.assertEqual(row["category"], "Sales - Accounts & Contacts")
                self.assertEqual((row["status"], row["substatus"]), ("In Development", "Building"))
                self.assertEqual(row["points"], "1234", "the comment's own points were read")
                self.assertEqual(row["posted_date"], "2007-01-24")
                self.assertEqual(row["text"], expected)
                self.assertEqual(row["text_status"], "full page" if expected else "")
                self.assertRegex(self.got["ideas"][name]["name"], r"^ideaexchange-export-\d{4}-\d\d-\d\d-\d{6}\.csv$")

    def test_done2_the_file_has_the_new_header_one_data_row_and_a_bom(self):
        for name in IDEA_CASES:
            with self.subTest(case=name):
                path = Path(self.got["ideas"][name]["path"])
                self.assertTrue(path.read_bytes().startswith(b"\xef\xbb\xbf"))
                with open(path, encoding="utf-8-sig", newline="") as f:
                    rows = list(csv.reader(f))
                self.assertEqual(rows[0], ie.EXPORT_COLUMNS)
                self.assertEqual(len(rows), 2)

    def test_done2_a_text_that_starts_like_a_formula_is_marked_in_the_file_and_the_mark_is_removed_on_import(self):
        raw = list(csv.DictReader(io.StringIO(self.raw["formula_start"])))[0]
        self.assertTrue(raw["text"].startswith("'=HYPERLINK("), raw["text"])
        self.assertTrue(self.read["formula_start"][0]["text"].startswith("=HYPERLINK("))

    def test_done2_the_idea_page_text_is_never_marked_cut_off_even_when_it_ends_in_dots(self):
        self.assertEqual(self.read["ends_in_dots"][0]["text_status"], "full page")

    def test_done2_an_empty_idea_text_saves_empty_text_and_empty_status(self):
        row = self.read["empty"][0]
        self.assertEqual((row["text"], row["text_status"], row["title"]), ("", "", 'Made-up, "title"'))

    def test_done5_no_names_or_comments_in_any_idea_file_and_the_reply_only_in_its_own_column(self):
        # Until issue #152 Salesforce's reply stayed out. Now its words are saved, and still not who wrote them.
        for name, raw in self.raw.items():
            with self.subTest(case=name):
                for private in ("Person", "COMMENT-TEXT", "Comments", "Update from Salesforce", "user-profile",
                                "HIDDEN-TEXT", "SCRIPT-TEXT"):
                    self.assertNotIn(private, raw)
                self.assertEqual(self.read[name][0]["update_text"], "STAFF-UPDATE-TEXT is not the idea.")
                self.assertNotIn("STAFF", self.read[name][0]["text"])

    def test_done2_the_popup_names_what_it_saved_and_what_it_left_empty(self):
        self.assertIn("Full text: ", self.got["ideas"]["mixed"]["message"])
        self.assertIn("idea text", self.got["ideas"]["empty"]["message"], "an empty text was not reported as left empty")
        self.assertNotIn("Full text", self.got["ideas"]["empty"]["message"])

    def test_done2_a_saved_idea_page_file_imports_with_its_full_text_and_its_exact_votes(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            local = Path(tmp) / "full.csv"
            ie.save_rows(local, [dict(title="Made-up", url=BASE + "a0BMADEUP000001AAA", points="900", votes="88", status="Open",
                                      posted_date="2007-01-24", comments="2", text="Old start...", text_status="cut off")])
            with redirect_stdout(io.StringIO()):
                ie.merge_exports(local, [Path(self.got["ideas"][n]["path"]) for n in ("mixed", "non_english")])
            row = ie.read_rows(local)[0]
        self.assertEqual((row["text"], row["text_status"], row["votes"], row["votes_estimated"], row["points"]),
                         (IDEA_CASES["non_english"][1], "full page", "99", "", "1234"))  # the page's own count, issue #152

    # --- the list export ---------------------------------------------------------------------------------------

    def test_done1_every_list_idea_has_its_text_marked_full_or_cut_off(self):
        rows = {r["title"]: r for r in self.got["lists"]["rows"]}
        self.assertEqual(len(rows), len(LIST_CASES), f"missing ideas: {self.got['lists']['missing']}")
        for i, (name, (_, text, status)) in enumerate(LIST_CASES.items(), start=1):
            title = "Same words as the title" if name == "same_as_title" else f"Made-up title {i}"
            if name in DROPPED:
                continue
            with self.subTest(case=name):
                self.assertEqual((rows[title]["text"], rows[title]["text_status"]), (text, status))

    def test_done1_a_text_is_kept_even_when_it_starts_like_the_posted_by_line_or_repeats_the_title(self):
        rows = {r["title"]: r for r in self.got["lists"]["rows"]}
        for i, (name, (_, text, status)) in enumerate(LIST_CASES.items(), start=1):
            title = "Same words as the title" if name == "same_as_title" else f"Made-up title {i}"
            if name in DROPPED:
                with self.subTest(case=name):
                    self.assertEqual((rows[title]["text"], rows[title]["text_status"]), (text, status))

    def test_done1_the_list_csv_round_trips_through_the_import(self):
        path = Path(self.tmp.name) / "list.csv"
        path.write_text(self.got["lists"]["csv"], encoding="utf-8")
        read = ie.read_export(path)
        self.assertEqual(len(read), len(LIST_CASES))
        by_title = {r["title"]: r for r in read}
        for i, (name, (_, text, status)) in enumerate(LIST_CASES.items(), start=1):
            title = "Same words as the title" if name == "same_as_title" else f"Made-up title {i}"
            if name in DROPPED:
                continue
            with self.subTest(case=name):
                self.assertEqual((by_title[title]["text"], by_title[title]["text_status"]), (text, status))

    def test_done5_no_poster_name_in_the_list_export(self):
        self.assertNotIn("Jane", self.got["lists"]["csv"])
        self.assertNotIn("Poster", self.got["lists"]["csv"])

    def test_done1_a_cut_off_list_text_is_never_labelled_full(self):
        for row in self.got["lists"]["rows"]:
            if row["text"].endswith(("...", "\u2026")):
                self.assertEqual(row["text_status"], "cut off", row["title"])

    def test_done2_readIdea_returns_nothing_on_a_list_page_or_an_address_that_is_no_idea(self):
        self.assertIsNone(self.got["listPage"]["notAnIdea"])
        self.assertIsNone(self.got["listPage"]["noBox"])


if __name__ == "__main__":
    unittest.main()
