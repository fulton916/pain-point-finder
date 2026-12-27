# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #165: an idea with no description is not saved as "Points" and counts as read.
No network: the site is faked as in test_idea_pull_acceptance. The two Chrome classes are opt-in
(PPF_TEST_IDEAS_BROWSER=1) and offline."""
import csv
import os
import unittest
from unittest.mock import patch

import collect_ideaexchange as browser
import idea_review
import import_ideaexchange as ie
from common import ROOT
from tests.test_idea_pull_acceptance import Case, page_card, row, url

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

LABELS = ("Points", "points", "POINTS", "Point", "pts", "Points:", " Points ")
OLD_STATUSES = ("list", "full", "")
NO_TEXT = "No description, only a title"


class Base(Case):
    def one(self, n=1):
        return self.saved()[ie.idea_key(url(n))]

    def unreadable(self):
        return idea_review.load_json(ie.review_dir(self.db) / "unreadable.json", [])

    def mark_unreadable(self, *numbers):
        directory = ie.review_dir(self.db)
        directory.mkdir(parents=True, exist_ok=True)
        browser.write_json(directory / "unreadable.json", [url(n) for n in numbers])

    def search(self, words):
        code, out, _ = self.cli("search", words)
        self.assertEqual(code, 0)
        return out


class Done2SavedPointsAndAnEmptyPage(Base):
    """Done when 2: saved as read, not opened again, gone from unreadable.json."""

    def test_pull_saves_it_as_read_and_never_opens_it_again(self):
        for status in OLD_STATUSES:
            with self.subTest(status=status):
                self.save(row(1, "Slack", "Points", status))
                self.mark_unreadable(1)
                self.cards[url(1)] = page_card(1, "Slack", "")
                self.read.clear()
                code, out, _ = self.cli("pull", "Slack", "--restart")
                self.assertEqual((code, self.read), (0, [url(1)]))
                self.assertEqual((self.one()["text"], self.one()["text_status"]), ("", ie.PAGE))
                self.assertEqual(self.unreadable(), [])
                self.assertIn("1 ideas saved, 1 with full text, 0 left", out)
                self.read.clear()
                self.assertEqual(self.cli("pull", "Slack")[0], 0)
                # a later list reading that still holds the label must not bring it back
                self.lists["Slack"] = [row(1, "Slack", "Points", "list")]
                self.assertEqual(self.cli("pull", "Slack", "--restart")[0], 0)
                self.assertEqual(self.read, [])
                self.assertEqual((self.one()["text"], self.one()["text_status"]), ("", ie.PAGE))
                self.lists.clear()

    def test_ideas_read_saves_it_as_read_too(self):
        self.save(row(1, "Slack", "Points", "list"))
        self.mark_unreadable(1)
        self.cards[url(1)] = page_card(1, "Slack", "")
        self.assertEqual(self.cli("read", "Idea 1")[0], 0)
        self.assertEqual((self.one()["text"], self.one()["text_status"]), ("", ie.PAGE))
        self.assertEqual(self.unreadable(), [])
        self.read.clear()
        self.cli("read", "Idea 1")
        self.assertEqual(self.read, [])

    def test_a_csv_list_is_saved_the_same_way(self):
        path = self.dir / "list.csv"
        ie.save_rows(path, [row(1, "Slack", "Points", "full"), row(2, "Slack", "Points", "full")])
        ie.save_idea(path, url(1), page_card(1, "Slack", ""))
        got = {r["url"]: (r["text"], r["text_status"]) for r in ie.read_rows(path)}
        self.assertEqual(got, {url(1): ("", ie.PAGE), url(2): ("Points", "full")})


class Done3RealTextAndAnEmptyPage(Base):
    """Done when 3: still refused and tried again."""

    def test_refused_and_tried_again(self):
        for text, status in (("Short start of it...", "cut off"), ("Points are gone", "list"),
                             ("Points.", "list"), ("Add points", "full"), ("Last paragraph", "")):
            with self.subTest(text=text):
                self.save(row(1, "Slack", text, status))
                self.mark_unreadable()
                self.cards[url(1)] = page_card(1, "Slack", "")
                self.read.clear()
                with patch("time.sleep"):
                    _, out, _ = self.cli("pull", "Slack", "--restart")
                self.assertEqual(self.read, [url(1)] * 2)
                self.assertIn("did not show its text", out)
                self.assertEqual(self.one()["text"], text)
                self.assertNotEqual(self.one()["text_status"], ie.PAGE)  # not counted as read
                self.assertEqual(self.unreadable(), [url(1)])
                self.read.clear()
                with patch("time.sleep"):
                    self.cli("pull", "Slack")
                self.assertEqual(self.read, [url(1)])  # tried again on the next run


class Done4ReallySaysPoints(Base):
    """Done when 4: the idea's own page saying "Points" is its text."""

    def test_the_page_text_is_kept_and_not_opened_again(self):
        for n, (text, status) in enumerate((("Points", "list"), ("", ""), ("Start...", "cut off")), start=1):
            with self.subTest(saved=text):
                # keep the earlier ideas: a list that loses one is refused
                self.save(*(self.saved().values() if self.db.exists() else []), row(n, "Slack", text, status))
                self.cards[url(n)] = page_card(n, "Slack", "Points")
                self.assertEqual(self.cli("pull", "Slack", "--restart")[0], 0)
                self.assertEqual((self.one(n)["text"], self.one(n)["text_status"]), ("Points", ie.PAGE))
                self.read.clear()
                self.lists["Slack"] = [row(n, "Slack", "Points", "list")]
                self.cli("pull", "Slack", "--restart")
                self.cli("pull", "Slack")
                self.assertEqual(self.read, [])
                self.assertEqual((self.one(n)["text"], self.one(n)["text_status"]), ("Points", ie.PAGE))
        self.assertIn("Full text: Points", self.search("Idea 1"))

    def test_an_export_of_the_idea_page_keeps_it(self):
        rows, _, _ = ie.merge_rows([], [row(1, "Slack", "Points", ie.PAGE)])
        self.assertEqual((rows[0]["text"], rows[0]["text_status"]), ("Points", ie.PAGE))
        for status in OLD_STATUSES:  # and nothing from a list changes it
            again, _, _ = ie.merge_rows(rows, [row(1, "Slack", "Points", status)])
            self.assertEqual((again[0]["text"], again[0]["text_status"]), ("Points", ie.PAGE))

    def test_a_later_empty_page_does_not_wipe_it(self):
        self.save(row(1, "Slack", "Points", ie.PAGE))
        ie.save_idea(self.db, url(1), page_card(1, "Slack", ""))
        self.assertEqual((self.one()["text"], self.one()["text_status"]), ("Points", ie.PAGE))


class Done5OldExports(Base):
    """Done when 5: "Points" from an old export is not saved."""

    def test_merge_rows_drops_it(self):
        for status in OLD_STATUSES:
            for label in LABELS:
                with self.subTest(status=status, label=label):
                    new, added, _ = ie.merge_rows([], [row(1, "Slack", label, status)])
                    self.assertEqual((added, new[0].get("text", "")), (1, ""))
                    self.assertNotEqual(new[0].get("text_status"), ie.PAGE)
                    for have in (row(1, "Slack"), row(1, "Slack", "Real text", "list"), row(1, "Slack", "", ie.PAGE),
                                 row(1, "Slack", "Whole text", ie.PAGE)):
                        got, _, _ = ie.merge_rows([have], [row(1, "Slack", label, status)])
                        self.assertEqual((got[0]["text"], got[0]["text_status"]),
                                         (have["text"], have["text_status"]))

    def test_the_old_snippet_name_is_dropped_too(self):
        card = row(1, "Slack") | {"snippet": "Points"}
        del card["text"], card["text_status"]
        rows, _, _ = ie.merge_rows([], [card])
        self.assertEqual(rows[0].get("text", ""), "")

    def export(self, folder, status):
        path = folder / "ideaexchange-export-2026-12-20-000000.csv"
        with open(path, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, ie.TEXT_EXPORT_COLUMNS, extrasaction="ignore")
            w.writeheader()
            w.writerow(row(1, "Slack", "Points", status))
        return path

    def test_merge_command_drops_it(self):
        for status in OLD_STATUSES:
            with self.subTest(status=status):
                target = self.dir / f"merged{status}.db"
                ie.merge_exports(target, [self.export(self.dir, status)])
                (got,) = ie.read_rows(target)
                self.assertEqual((got["url"], got["text"] or ""), (url(1), ""))

    def test_ideas_review_drops_it_and_a_pull_then_reads_the_page(self):
        folder = self.dir / "exports"
        folder.mkdir()
        self.export(folder, "full")
        self.save(row(2, "Slack", "Real text", "list"))
        with patch.dict(os.environ, PPF_IE_EXPORTS_DIR=str(folder)):
            self.assertEqual(self.cli("review")[0], 0)
            self.assertEqual(self.one()["text"] or "", "")
            self.assertEqual(idea_review.last_snapshot(self.db)["ideas"][ie.idea_key(url(1))]["snippet"], "")
            self.cards[url(1)] = page_card(1, "Slack", "")
            self.cards[url(2)] = page_card(2, "Slack")
            self.assertEqual(self.cli("pull", "Slack", "--restart")[0], 0)
            self.assertEqual(self.cli("review")[0], 0)
        self.assertEqual((self.one()["text"], self.one()["text_status"]), ("", ie.PAGE))


class AlsoSearchNotes(Base):
    def test_read_and_empty_says_only_a_title_and_never_read_says_no_text(self):
        self.save(row(1, "Slack", "Points", "list"), row(2, "Slack"))
        self.cards[url(1)] = page_card(1, "Slack", "")
        self.assertIn("No text saved", self.search("Idea 2"))
        self.assertNotIn(NO_TEXT, self.search("Idea 2"))
        self.assertEqual(self.cli("read", "Idea 1")[0], 0)
        out = self.search("Idea 1")
        self.assertIn(NO_TEXT, out)
        self.assertNotIn("No text saved", out)
        self.assertIn("No text saved", self.search("Idea 2"))


@unittest.skipUnless(sync_playwright and os.getenv("PPF_TEST_IDEAS_BROWSER"), "opt-in simulated Chrome tests")
class ChromeParserAndPage(unittest.TestCase):
    """Done when 1 and 4: the extension's list parser and idea page reader, in an offline headless Chrome."""

    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        cls.chrome = cls.playwright.chromium.launch(channel="chrome", headless=True,
                                                    args=["--host-resolver-rules=MAP * ~NOTFOUND"])
        cls.addClassCleanup(cls.chrome.close)

    def setUp(self):
        self.page = self.chrome.new_page(service_workers="block")
        self.addCleanup(self.page.close)
        self.page.route("**/*", lambda route: route.abort())

    def rows(self, *cards):
        """Each card is what follows its title link; cards are built like the site's list, one idea per box."""
        html = "".join(f'<section><div class="idea-result-description__container"><h3><a href="/s/idea/a0B{n:012d}AAA">'
                       f'Idea number {n}</a></h3><span>Posted 3/12/2020 by Test Person</span></div>{body}</section>'
                       for n, body in enumerate(cards, start=1))
        self.page.set_content(f"<main>{html}</main>")
        browser.add_parser(self.page)
        return self.page.evaluate("() => ideaExport.extractPage(document).rows")

    def test_a_card_with_no_description_gives_an_empty_text(self):
        cards = [f"<b>10</b><p>{label}</p><span>Open</span>" for label in LABELS]
        cards += ["<p>Points</p><b>20</b><span>Open</span>",                        # label before the number
                  "<b>1,234</b><p>Points</p><span>Open</span>",
                  "<b>0</b><p><span>Points</span></p><span>Open</span>",
                  '<b>30</b><p>Points</p><span>Open</span><p class="idea-result-description__content"> </p>']
        rows = self.rows(*cards)
        self.assertEqual(len(rows), len(cards))
        for card, got in zip(cards, rows):
            with self.subTest(card=card):
                self.assertEqual((got["text"], got["text_status"]), ("", ""))
                self.assertTrue(got["points"])

    def test_real_text_after_the_label_is_still_read(self):
        rows = self.rows("<b>10</b><p>Points</p><span>Open</span><p>Points are hard to see.</p>",
                         '<b>10</b><p>Points</p><span>Open</span><p class="idea-result-description__content">Do it</p>')
        self.assertEqual([r["text"] for r in rows], ["Points are hard to see.", "Do it"])

    def test_the_description_box_that_says_points_keeps_it(self):
        (got,) = self.rows('<b>30</b><p>Points</p><span>Open</span>'
                           '<div class="idea-result-description__content">Points</div>')
        self.assertEqual((got["text"], got["text_status"]), ("Points", "list"))
        # as the done-when note says, the database waits for the idea's own page
        merged, _, _ = ie.merge_rows([], [{**got, "category": ""}])
        self.assertEqual(merged[0].get("text", ""), "")

    def test_the_idea_page_that_says_points_or_nothing(self):
        address = "https://ideas.salesforce.com/s/idea/a0B000000000001AAA"
        source = (ROOT / "tests/extension/idea_page.html").read_text(encoding="utf-8")
        start = source.index('put(detail.querySelector("lightning-rich")')
        end = source.index('put(record.querySelector("c-pinned"),')
        for body, expected in (("<p>Points</p>", ("Points", ie.PAGE)), ("", ("", ""))):
            with self.subTest(body=body):
                html = f'{source[:start]}put(detail.querySelector("lightning-rich"), `{body}`);\n{source[end:]}'
                self.page.unroute("**/*")
                self.page.route("**/*", lambda route: route.fulfill(body=html, content_type="text/html"))
                with patch.object(browser, "DELAY", 0), patch.object(browser, "SETTLE", 0.3):
                    card = browser.read_idea(self.page, address)
                self.assertEqual((card["text"], card["text_status"]), expected)


if __name__ == "__main__":
    unittest.main()
