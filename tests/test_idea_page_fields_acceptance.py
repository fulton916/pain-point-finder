# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #152: an idea's own page also gives exact votes, Salesforce's reply, the release and the
idea it was merged into; old databases keep everything; `ideas search` finds reply words; `ideas read` opens only the
unread matches. Everything is made up. No network: the browser is faked, and the page-reader class (opt-in through
PPF_TEST_IDEAS_BROWSER=1) runs headless Chrome with every request answered by the test."""
import csv
import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import collect_ideaexchange as collector
import idea_db
import idea_review
import import_ideaexchange as ie
from common import ROOT
from tests import test_idea_pull_acceptance as pulls

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

NEW = ["update_text", "release", "release_url", "merged_into", "page_read"]
OLD = ["title", "url", "points", "votes", "status", "posted_date", "comments", "substatus", "category",
       "votes_estimated", "text", "text_status"]
RN = "https://help.example.com/notes?release=248"
TARGET = "https://ideas.salesforce.com/s/idea/a0BFAKE00000055AAA"
FIELDS = {"votes": "12619", "update_text": "We built the flibbertigibbet.", "release": "Winter '24",
          "release_url": RN, "merged_into": TARGET, "page_read": "2026-12-23"}


def make_old_database(path, rows):
    """The file as it was before #152: the 12 columns, and a word index over title and text."""
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(f"CREATE TABLE ideas (id INTEGER PRIMARY KEY, {', '.join(c + ' TEXT NOT NULL' for c in OLD)})")
        conn.execute("CREATE VIRTUAL TABLE ideas_fts USING fts5(title, text, content='ideas', content_rowid='id', "
                     "tokenize='porter unicode61')")
        conn.executemany(f"INSERT INTO ideas ({', '.join(OLD)}) VALUES ({', '.join('?' * len(OLD))})",
                         [[r.get(c, "") for c in OLD] for r in rows])
        conn.execute("INSERT INTO ideas_fts (ideas_fts) VALUES ('rebuild')")


def awkward_rows():
    return [
        pulls.row(1, "Sales - Accounts & Contacts", 'He said "no",\nthen =SUM(A1) and naïve café 中', "full page",
                  comments="12", votes="999", votes_estimated=""),
        pulls.row(2, "Slack", "Cut off start...", "cut off", substatus="Partial") | {"status": "Delivered"},
        pulls.row(3, "", "", "", points="", votes="", votes_estimated="", posted_date=""),
        pulls.row(4, "Slack", "Old short text", "full", title="C# & C++ 'support'"),
    ]


class Shared(pulls.Case):
    def old(self, rows):
        make_old_database(self.db, rows)

    def integrity(self):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("INSERT INTO ideas_fts (ideas_fts, rank) VALUES ('integrity-check', 1)")

    def one(self, n):
        return self.saved()[ie.idea_key(pulls.url(n))]

    def page(self, n, **extra):
        return {**pulls.page_card(n, "Slack"), **FIELDS, **extra}


class DoneWhen3OldDatabase(Shared):
    """A copy of the live database keeps every row and every old value after the new columns are added."""

    def check(self, before):
        after = ie.read_rows(self.db)
        self.assertEqual([{c: r[c] for c in OLD} for r in after], before)
        self.assertEqual({r[c] for r in after for c in NEW}, {""})
        self.integrity()

    def test_done_when_3_each_command_that_opens_an_old_database_keeps_every_value(self):
        for command in (["search", "start"], ["status"], ["review"], ["read", "nothingmatchesthis"]):
            with self.subTest(command):
                self.db.unlink(missing_ok=True)
                self.old(awkward_rows())
                before = ie.read_rows(self.db)
                if command == ["review"]:
                    # review may rewrite the list (snippets); only values matter
                    self.cli(*command)
                    after = {r["url"]: {c: r[c] for c in OLD} for r in ie.read_rows(self.db)}
                    self.assertEqual(after, {r["url"]: r for r in before})
                    continue
                self.assertEqual(self.cli(*command)[0], 0)
                self.check(before)

    def test_done_when_3_the_old_words_are_still_found_after_the_upgrade(self):
        self.old(awkward_rows())
        for word in ("naïve", "C#", "start"):
            with self.subTest(word):
                self.assertEqual(idea_review.find_ideas(self.cfg, word)["meta"]["matches"], 1)

    def test_done_when_3_an_upgrade_that_dies_halfway_leaves_the_file_as_it_was(self):
        self.old(awkward_rows())
        real = idea_db._shape

        def die(conn, columns):
            real(conn, columns)
            raise sqlite3.OperationalError("power cut")

        with patch.object(idea_db, "_shape", die), self.assertRaises(sqlite3.OperationalError):
            idea_db.upgrade(self.db, ie.LIST_COLUMNS)
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual([r[1] for r in conn.execute("PRAGMA table_info(ideas)")], ["id", *OLD])
            self.assertEqual([r[1] for r in conn.execute("PRAGMA table_info(ideas_fts)")], ["title", "text"])
        self.integrity()


class DoneWhen4Refresh(Shared):
    """A refresh after a page read keeps all new fields."""

    def card(self, n, **extra):
        """A list card as the list reader gives it: no page fields."""
        return {"title": f"Idea {n}", "url": pulls.url(n), "points": "200", "status": "Open", "substatus": "",
                "posted_date": "2026-01-01", "category": "Slack", "text": "Short...", "text_status": "cut off", **extra}

    def read_two(self):
        self.old([pulls.cut(1, "Slack"), pulls.cut(2, "Sales - Accounts")])
        self.cards = {pulls.url(n): self.page(n) for n in (1, 2)}
        self.assertEqual(self.cli("read", "Idea")[0], 0)

    def check(self, *numbers):
        for n in numbers:
            row = self.one(n)
            self.assertEqual({c: row[c] for c in FIELDS}, FIELDS, n)
            self.assertEqual(row["votes_estimated"], "", n)
            self.assertIn("Whole text", row["text"])
        self.integrity()

    def test_done_when_4_two_refreshes_with_plain_list_cards(self):
        self.read_two()
        with patch.object(collector, "pull", lambda *a, **k: {"Slack": [self.card(1), self.card(3, release="")]}):
            self.assertEqual(self.cli("refresh", "--categories", "Slack")[0], 0)
            self.assertEqual(self.cli("refresh", "--categories", "Slack")[0], 0)
        self.check(1, 2)  # 2 is in another category, outside the refresh
        self.assertEqual(self.one(1)["points"], "200")

    def test_done_when_4_a_card_with_the_same_release_keeps_the_notes_link(self):
        self.read_two()
        with patch.object(collector, "pull", lambda *a, **k: {"Slack": [self.card(1, release="Winter '24")]}):
            self.cli("refresh", "--categories", "Slack")
        self.check(1, 2)

    def test_done_when_4_old_downloads_merged_after_the_page_read(self):
        """Extension exports with each older header, then `ideas review`."""
        self.read_two()
        downloads = self.dir / "downloads"
        downloads.mkdir()
        for stamp, columns in (("2026-01-01-000000", ie.OLD_EXPORT_COLUMNS),
                               ("2026-01-02-000000", ie.TEXT_EXPORT_COLUMNS),
                               ("2026-01-03-000000", ie.EXPORT_COLUMNS)):
            with open(downloads / f"ideaexchange-export-{stamp}.csv", "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, columns, extrasaction="ignore", restval="")
                writer.writeheader()
                writer.writerow(self.card(1))
        with patch.dict(os.environ, PPF_IE_EXPORTS_DIR=str(downloads)):
            self.assertEqual(self.cli("review")[0], 0)
        self.check(1, 2)


class DoneWhen5ReplySearch(Shared):
    """`ideas search` finds a word that is only in a reply."""

    def setUp(self):
        super().setUp()
        self.save(pulls.full(1, "Slack"), pulls.full(2, "Sales - Accounts"))
        ie.save_idea(self.db, pulls.url(1), self.page(1, release="Winter '24"))

    def test_done_when_5_the_command_finds_it_and_says_where(self):
        code, out, _ = self.cli("search", "flibbertigibbet")
        self.assertEqual(code, 0)
        for part in ("Idea 1", "found in: Salesforce's reply", "We built the flibbertigibbet.", "Winter '24", RN, TARGET):
            self.assertIn(part, out)
        self.assertNotIn("Idea 2", out)

    def test_done_when_5_json_filters_stemming_and_title_plus_reply(self):
        for args in (["flibbertigibbets"], ["flibbertigibbet", "--category", "slack"], ["Idea flibbertigibbet"]):
            with self.subTest(args):
                found = json.loads(self.cli("search", *args, "--format", "json")[1])["ideas"]
                self.assertEqual([(i["matched_in"], i["merged_into"]) for i in found], [("Salesforce's reply", TARGET)])
        self.assertIn("0 ideas match", self.cli("search", "flibbertigibbet", "--category", "Sales")[1])

    def test_done_when_5_it_stays_offline(self):
        self.cli("search", "flibbertigibbet")
        self.assertEqual((self.opens, self.read), ([], []))

    def test_done_when_5_with_a_new_download_waiting(self):
        """A pending export makes search build the list in memory; the reply must still be searched."""
        downloads = self.dir / "downloads"
        downloads.mkdir()
        with open(downloads / "ideaexchange-export-2026-12-23-000000.csv", "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, ie.EXPORT_COLUMNS, extrasaction="ignore", restval="")
            writer.writeheader()
            writer.writerow(self.page(3, update_text="Only the zyzzyva knows."))
        with patch.dict(os.environ, PPF_IE_EXPORTS_DIR=str(downloads)):
            self.assertIn("Idea 3", self.cli("search", "zyzzyva")[1])


class DoneWhen6Read(Shared):
    """`ideas read "<words>" --limit 3` opens 3 pages at most, skips ideas already read, prints "read X of Y"."""

    def setUp(self):
        super().setUp()
        rows = [pulls.row(n, "Slack", "gadget...", "cut off", points=str(n * 100), votes=str(n * 10)) for n in range(1, 7)]
        rows[5].update(text="gadget whole", text_status="full page", page_read="2026-12-01")  # 6 is already read
        self.save(*rows)
        self.cards = {pulls.url(n): self.page(n, text=f"gadget page {n}", votes=str(n * 11)) for n in range(1, 6)}

    def test_done_when_6_three_most_voted_unread(self):
        code, out, _ = self.cli("read", "gadget", "--limit", "3")
        self.assertEqual(code, 0)
        self.assertEqual(self.read, [pulls.url(n) for n in (5, 4, 3)])
        self.assertIn("6 ideas match", out)
        self.assertIn("Opening 3", out)
        self.assertIn("about 33 seconds", out)
        self.assertIn("read 3 of 3", out)
        self.assertEqual((self.one(5)["votes"], self.one(5)["votes_estimated"], self.one(5)["points"]), ("55", "", "500"))

    def test_done_when_6_a_second_run_takes_the_next_ones(self):
        self.cli("read", "gadget", "--limit", "3")
        self.read.clear()
        out = self.cli("read", "gadget", "--limit", "3")[1]
        self.assertEqual(self.read, [pulls.url(2), pulls.url(1)])
        self.assertIn("read 2 of 2", out)

    def test_done_when_6_a_removed_page_is_counted_as_not_read(self):
        self.cards[pulls.url(5)] = None
        out = self.cli("read", "gadget", "--limit", "3")[1]
        self.assertEqual(len(self.read), 3)
        self.assertIn("read 2 of 3", out)
        self.assertIn("Not readable", out)

    def test_done_when_6_time_limit_ctrl_c_and_refusal_keep_what_was_saved(self):
        for stop, code in ((collector.TimeUp(), 0), (KeyboardInterrupt(), 130), (collector.Refused("No."), 2)):
            with self.subTest(type(stop).__name__):
                self.setUp()
                self.cards[pulls.url(4)] = stop
                got, out, _ = self.cli("read", "gadget", "--limit", "3", "--hours", "1")
                self.assertEqual(got, code)
                self.assertIn("read 1 of 3", out)
                self.assertEqual(self.read, [pulls.url(5), pulls.url(4)])
                self.assertEqual(self.one(5)["release"], "Winter '24")

    def test_done_when_6_no_match_opens_no_chrome(self):
        code, out, _ = self.cli("read", "nosuchword", "--limit", "3")
        self.assertEqual((code, self.opens), (0, []))
        self.assertIn("read 0 of 0", out)

    def test_done_when_6_a_filter_alone_and_a_wrong_filter(self):
        self.assertIn("read 1 of 1", self.cli("read", "--category", "Slack", "--limit", "1")[1])
        self.assertEqual(self.cli("read", "gadget", "--status", "Nope")[0], 2)
        self.assertEqual(self.cli("read", "gadget", "--categories", "Slack")[0], 2)
        self.assertEqual(len(self.read), 1)

    def test_done_when_6_a_page_that_loses_its_known_text_is_not_marked_read(self):
        """The list had given a start of the text, so an empty page is a failed load: tried once more, not saved."""
        self.cards[pulls.url(5)] = self.page(5, text="")
        out = self.cli("read", "gadget", "--limit", "1")[1]
        self.assertEqual(self.read, [pulls.url(5)] * 2)
        self.assertIn("read 0 of 1", out)
        self.assertEqual((self.one(5)["page_read"], self.one(5)["text"]), ("", "gadget..."))


def shadow_page(script):
    return ('<!doctype html><html><body><main></main><script>'
            'const put=(h,x)=>{h.attachShadow({mode:"open"}).innerHTML=x;return h.shadowRoot};'
            f'const main=document.querySelector("main");{script}</script></body></html>')


NAMES = ("Quentin Staffer", "Priya Poster", "Carlos Commenter", "Tagged Tina")
COMMENT = "COMMENTWORDS"
MENTION = '<a href="https://ideas.salesforce.com/s/profile/005x">@Tagged Tina</a>'
COMMENTS = (f'<section><h2>Comments</h2><a href="/s/profile/005c">Carlos Commenter</a><div class="idx-body">{COMMENT}</div>'
            f'<p>{COMMENT} merged into another idea: <a href="/s/idea/a0BFAKE00000077AAA/no">no</a></p>'
            '<button>View More</button></section>')


def side(votes, points, status, sub, release=""):
    return (f'<aside><div class="idx-points">{points} Points</div><div class="idx-votes">{votes} Votes</div>'
            f'<div class="status-container"><div class="primary">{status}</div><div class="secondary">{sub}</div></div>'
            f'{release}<div class="posted-date">Posted 3/4/2020 by Priya Poster</div></aside>')


def pinned(words):
    return ('<div class="idx-idea-pinned-post"><h2>Update from Salesforce</h2><span>Quentin Staffer</span>'
            f'<span>3 years ago</span><div class="idx-body">{words}</div></div>')


def record(title, extra):
    return (f'<h1 class="idx-record-detail-title">{title}</h1>'
            f'<div class="idx-record-detail-body"><p>Please do {title}.</p></div>{extra}')


RELEASE = ('<div class="release-info"><span>Release</span><span class="release-name">Winter \u201924</span></div>'
           f'<div class="release-url"><a href="{RN}">Release notes</a></div>')
# Light DOM, no components at all.
DELIVERED = shadow_page("main.innerHTML=" + json.dumps(
    record("alpha thing", pinned(f"<p>Shipped part of it.</p><ul><li>Thanks {MENTION}</li></ul>"))
    + side("12,619", "125,570", "Delivered", "Partial", RELEASE) + COMMENTS) + ";")
# The notice sits three shadow roots deep, the link is absolute with a query, the reply is in its own component.
MERGED = shadow_page(
    'main.innerHTML="<c-a></c-a><c-b></c-b>";'
    'const a=put(main.querySelector("c-a"),"<c-inner></c-inner>");'
    'const i=put(a.querySelector("c-inner"),"<div><span>This idea has been merged into another idea.</span><c-link></c-link></div>");'
    f'put(i.querySelector("c-link"),\'<a href="{TARGET}?sort=1">View it</a>\');'
    'const b=put(main.querySelector("c-b"),' + json.dumps(
        record("beta thing", "<c-pin></c-pin>") + side("2,345", "23,390", "Archived", "Merged") + COMMENTS) + ');'
    'put(b.querySelector("c-pin"),' + json.dumps(pinned("<p>Vote on the other one.</p>")) + ');')
BARE = shadow_page("main.innerHTML=" + json.dumps(
    record("gamma thing", '<div class="idx-idea-pinned-post"><span>Quentin Staffer</span></div>'
                          '<div class="release-url"></div>')
    + side("7", "70", "Open", "Submitted") + COMMENTS) + ";")


@unittest.skipUnless(sync_playwright and os.getenv("PPF_TEST_IDEAS_BROWSER"), "opt-in simulated Chrome tests")
class DoneWhen1And2PageReader(unittest.TestCase):
    """The real read_idea() and saveIdea() on made-up pages, then into a database."""
    PAGES = {"a0BFAKE00000001AAA": DELIVERED, "a0BFAKE00000002AAA": MERGED, "a0BFAKE00000003AAA": BARE}

    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        chrome = cls.playwright.chromium.launch(channel="chrome", headless=True,
                                                args=["--host-resolver-rules=MAP * ~NOTFOUND"])
        cls.addClassCleanup(chrome.close)
        page = chrome.new_page(service_workers="block", accept_downloads=True)
        page.route("**/*", lambda r: r.fulfill(body=cls.PAGES[r.request.url.rsplit("/", 1)[1]], content_type="text/html"))
        page.set_default_timeout(5000)
        cls.ideas, cls.exports = {}, {}
        with patch.object(collector, "DELAY", 0), patch.object(collector, "TIMEOUT", 6), \
                patch.object(collector, "SETTLE", 0.8), tempfile.TemporaryDirectory() as tmp:
            for n, key in enumerate(cls.PAGES, start=1):
                address = f"https://ideas.salesforce.com/s/idea/{key}"
                cls.ideas[n] = collector.read_idea(page, address)
                page.add_script_tag(content=(ROOT / "extension/extract.js").read_text(encoding="utf-8"))
                with page.expect_download() as download:
                    page.evaluate("() => ideaExport.saveIdea(document, location.href)")
                path = Path(tmp) / f"{n}.csv"
                download.value.save_as(path)
                cls.exports[n] = ie.read_export(path)

    def stored(self, n, through):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "list.db"
            url = self.ideas[n]["url"]
            seed = {"title": self.ideas[n]["title"], "url": url, "points": "10", "votes": "1", "votes_estimated": "yes"}
            ie.save_rows(db, [seed])
            if through == "page":
                ie.save_idea(db, url, self.ideas[n])
            else:
                ie.save_rows(db, ie.merge_rows(ie.read_rows(db), self.exports[n])[0])
            return ie.read_rows(db)[0]

    def check(self, n, **expected):
        for through in ("page", "export"):
            with self.subTest(through=through):
                row = self.stored(n, through)
                self.assertEqual({c: row[c] for c in expected}, expected)
                self.assertRegex(row["page_read"], r"^\d{4}-\d\d-\d\d$")
                self.assertEqual(row["votes_estimated"], "")
                for word in (*NAMES, COMMENT, "3 years ago"):
                    self.assertNotIn(word, "\n".join(map(str, row.values())))

    def test_done_when_1_delivered_partial_idea(self):
        self.check(1, votes="12619", update_text="Shipped part of it.\nThanks", release="Winter '24", release_url=RN,
                   merged_into="")

    def test_done_when_1_archived_merged_idea(self):
        self.check(2, votes="2345", update_text="Vote on the other one.", release="", release_url="", merged_into=TARGET)

    def test_done_when_2_no_reply_release_or_notice(self):
        self.check(3, votes="7", update_text="", release="", release_url="", merged_into="")


if __name__ == "__main__":
    unittest.main()
