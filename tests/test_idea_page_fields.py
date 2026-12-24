# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""What an idea's own page adds (issue #152): votes, reply, release, merged-into. And `ideas read`. No network, no
Chrome. The page reader itself is tested in test_idea_review_browser.py."""
import io
import sqlite3
import unittest
from contextlib import closing, redirect_stdout
from unittest.mock import patch

import collect_ideaexchange as collector
import idea_db
import idea_review as review
import import_ideaexchange as ie
from tests import test_idea_pull as pulls

OLD_COLUMNS = ie.REQUIRED_COLUMNS + ie.OPTIONAL_COLUMNS + ["text", "text_status"]
PAGE = dict(votes="97", update_text="We shipped the gizmo.", release="Winter '24", release_url="https://help.example.com/rn",
            merged_into="https://ideas.salesforce.com/s/idea/a0B000000000077AAA", page_read="2026-12-23")


def old_database(path, rows):
    """A file as issue #119 made it."""
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(f"CREATE TABLE ideas (id INTEGER PRIMARY KEY, {', '.join(c + ' TEXT NOT NULL' for c in OLD_COLUMNS)})")
        conn.execute("CREATE VIRTUAL TABLE ideas_fts USING fts5(title, text, content='ideas', content_rowid='id', tokenize='porter unicode61')")
        conn.executemany(f"INSERT INTO ideas ({', '.join(OLD_COLUMNS)}) VALUES ({', '.join('?' * len(OLD_COLUMNS))})",
                         [[r.get(c) or "" for c in OLD_COLUMNS] for r in rows])
        conn.execute("INSERT INTO ideas_fts (ideas_fts) VALUES ('rebuild')")


class Site(pulls.Site):
    def read_idea(self, page, url):
        card = super().read_idea(page, url)
        return card and {**card, **PAGE}


class Fields(pulls.Pull):
    def row(self, n):
        return next(r for r in ie.read_rows(self.db) if r["url"] == pulls.card(n)["url"])

    def save(self, *numbers):
        ie.save_rows(self.db, ie.merge_rows([], [pulls.card(n) for n in numbers])[0])

    def check_index(self):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("INSERT INTO ideas_fts (ideas_fts, rank) VALUES ('integrity-check', 1)")

    def test_an_old_database_gets_the_columns_and_keeps_every_value(self):
        rows = [dict(pulls.card(n), votes=str(n), comments="", votes_estimated="yes") for n in range(1, 6)]
        old_database(self.db, rows)
        before = ie.read_rows(self.db)
        self.assertEqual(self.run_on(Site([]), "status")[0], 0)
        after = ie.read_rows(self.db)
        self.assertEqual([{c: r[c] for c in OLD_COLUMNS} for r in after], before)
        self.assertEqual({r[c] for r in after for c in ie.PAGE_COLUMNS}, {""})
        self.check_index()

    def test_a_page_saved_into_an_old_database_loses_nothing(self):
        old_database(self.db, [pulls.card(1)])
        ie.save_idea(self.db, pulls.card(1)["url"], {**pulls.card(1), **PAGE})
        self.assertEqual({c: self.row(1)[c] for c in PAGE}, PAGE)
        self.check_index()

    def test_a_refresh_and_a_review_keep_the_page_fields_and_the_marks(self):
        self.run_on(Site([pulls.card(1)]), "pull", "Slack")
        self.run_on(Site([pulls.card(1), pulls.card(2, points=500)]), "pull", "Slack", "--restart")
        with redirect_stdout(io.StringIO()):
            review.review(self.cfg, self.db)
        idea = review.last_snapshot(self.db)["ideas"][ie.idea_key(pulls.card(2)["url"])]
        self.assertTrue(idea["new"], "the exact votes were taken for a change to the idea")
        self.run_on(Site([pulls.card(1), pulls.card(2, points=700)]), "refresh", "--categories", "Slack")
        self.assertEqual({c: self.row(2)[c] for c in PAGE}, PAGE)
        self.assertEqual((self.row(2)["points"], self.row(2)["votes_estimated"]), ("700", ""))

    def test_a_list_brings_a_new_release_and_drops_the_link_of_the_old_one(self):
        row = {**pulls.card(1), **PAGE}
        ie.keep_page(row, {"release": "Winter '24"})
        self.assertEqual(row["release_url"], PAGE["release_url"])
        ie.keep_page(row, {"release": "Summer '23"})  # an old export merged late
        self.assertEqual((row["release"], row["release_url"]), ("Winter '24", PAGE["release_url"]))
        ie.keep_page(row, {"release": "Spring '27"})
        self.assertEqual((row["release"], row["release_url"], row["votes"]), ("Spring '27", "", "97"))

    def test_an_older_page_reading_never_replaces_a_newer_one(self):
        row = {**pulls.card(1), **PAGE}
        ie.keep_page(row, {**PAGE, "votes": "5", "release": "Spring '20", "update_text": "Old.", "page_read": "2026-01-01"})
        self.assertEqual({c: row[c] for c in PAGE}, PAGE)

    def test_a_word_only_in_the_reply_is_found_by_ideas_search_and_not_by_the_evidence_search(self):
        self.save(1, 2)
        ie.save_idea(self.db, pulls.card(1)["url"], {**pulls.card(1), **PAGE})
        found = review.find_ideas(self.cfg, "gizmo")
        self.assertEqual([i["matched_in"] for i in found["ideas"]], [idea_db.REPLY])
        text = review.format_ideas(found)
        for part in ("found in: Salesforce's reply", "Salesforce's reply: We shipped the gizmo.", "Release: Winter '24 | https",
                     f"Merged into: {PAGE['merged_into']}", "97 votes"):
            self.assertIn(part, text)
        self.assertEqual(ie.search(None, self.cfg, "gizmo", None), [])
        with closing(ie.open_saved(self.cfg)) as conn:
            for words, place in ((["request"], "title"), (["agents"], "text"), (["agents", "gizmo"], idea_db.REPLY)):
                self.assertEqual(idea_db.find(conn, words, reply=True)[0]["matched_in"], place)

    def test_read_opens_the_most_voted_unread_matches_up_to_the_limit(self):
        self.save(*range(1, 7))
        site = Site([])
        code, out = self.run_on(site, "read", "agents", "--limit", "3")
        self.assertEqual((code, site.asked, site.opened), (0, [], [1, 2, 3]))
        self.assertIn("6 ideas match. 0 already read. Opening 3 of the 6 not read yet, most votes first, about 21 seconds.", out)
        self.assertIn("read 3 of 3. 3 matching ideas are still not read.", out)
        site = Site([])
        self.assertIn("read 3 of 3. 0 matching", self.run_on(site, "read", "agents", "--status", "open")[1])
        self.assertEqual(site.opened, [4, 5, 6])
        site = Site([])
        self.assertIn("read 0 of 0.", self.run_on(site, "read", "agents")[1])
        self.assertEqual(site.chromes, 0)

    def test_read_stops_on_a_refusal_and_says_what_it_did(self):
        self.save(1, 2, 3)
        code, out = self.run_on(Site([], {2: [collector.Refused("Too many requests.")]}), "read", "agents")
        self.assertEqual(code, 2)
        self.assertIn("read 1 of 3.", out)
        self.assertIn("STOPPED: Too many requests.", out)

    def test_read_needs_a_question_and_a_full_list(self):
        for words in (["read", "agents"], ["read"], ["read", "agents", "--limit", "0"], ["read", "agents", "--full"]):
            with self.subTest(words), self.assertLogs("ppf", "ERROR"):
                self.assertEqual(self.run_on(Site([]), *words)[0], 2)
            self.save(1)

    def test_an_estimate_of_the_time(self):
        self.assertEqual([review.about(s) for s in (8, 600, 7200)], ["about 8 seconds", "about 10 minutes", "about 2.0 hours"])

    def test_the_page_is_given_time_until_what_it_must_show_is_there(self):
        full = {"text": "x", "votes": "1", "status": "Open", "substatus": "", "release": "", "merged_into": ""}
        self.assertTrue(collector.all_there(full))
        for missing in ({"text": ""}, {"votes": ""}, {"status": "Delivered"}, {"substatus": "Merged"}):
            self.assertFalse(collector.all_there({**full, **missing}), missing)
        self.assertEqual([collector.patience(i) for i in ({**full, "update_text": "Yes."}, full, {**full, "votes": ""})],
                         [collector.STEADY, collector.REPLY_WAIT, collector.SETTLE])
        self.assertEqual((collector.REPLY_WAIT, collector.SETTLE), (1.5, 5))  # issue #157


for name in [n for n in vars(pulls.Pull) if n.startswith("test_")]:
    setattr(Fields, name, None)  # the inherited pull tests run once, in their own file

if __name__ == "__main__":
    unittest.main()
