# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for #159 (stop the second list where the two meet; index on url). No network, no Chrome.
The real collect(), read_part() and pull() run against a fake page that serves batches."""
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import collect_ideaexchange as collector
import idea_db
import import_ideaexchange as ie

ROOT = Path(__file__).resolve().parent.parent
SEARCH = "https://ideas.salesforce.com/s/search"
BATCH, LIMIT = 5, 20


def card(n, points=None, status="Submitted", day=None):
    return dict(title=f"Request {n}", url=f"https://ideas.salesforce.com/s/idea/a0B{n:012}AAA", snippet="",
                points=str(n * 10 if points is None else points), status="Open", substatus=status,
                category="Platform - Lists", posted_date=day or f"2020-01-{n % 28 + 1:02}")


def numbers(rows):
    return {int(r["title"].split()[1]) for r in rows}


class SitePage:
    """A fake search page: shows one list BATCH cards at a time, and at most `limits[order]` cards of it."""

    def __init__(self, ideas, limits=None, sort="honoured"):
        self.ideas, self.sort = ideas, sort
        self.limits = {"desc": LIMIT, "asc": LIMIT} | (limits or {})
        self.url, self.opened, self.reads, self.rows = SEARCH, [], 0, []
        self.fail_after = None  # clicks left before "Chrome closed"
        page = self

        class Button:
            first = property(lambda self: self)

            def filter(self, **kw):
                return self

            def count(self):
                return 1

            def is_enabled(self):
                return True

            def click(self):
                if page.fail_after is not None:
                    if not page.fail_after:
                        raise collector.Incomplete("Chrome closed.")
                    page.fail_after -= 1
                page.loaded = min(page.loaded + BATCH, len(page.rows))
                page.opened[-1]["loaded"] = page.loaded

        self.button = Button()

    def open(self, page=None, filters=""):
        query = {k: v[0] for k, v in parse_qs(urlsplit(filters).fragment).items()}
        order, field = query.get("sortOrder", "desc"), query.get("sortField", "points")
        rows = self.ideas
        if "statuses" in query:
            rows = [r for r in rows if r["substatus"].lower().replace(" ", "-") in query["statuses"].split(",")]
        key = (lambda r: int(r["points"])) if field == "points" else (lambda r: r["posted_date"])
        if self.sort == "honoured":
            rows = sorted(rows, key=key, reverse=order == "desc")
        elif self.sort == "always highest first":
            rows = sorted(rows, key=key, reverse=True)
        limit = self.limits[order]
        self.truncated = len(rows) > limit
        self.rows = rows[:limit]
        self.loaded = min(BATCH, len(self.rows))
        self.url = SEARCH + (filters or "#categories=platform%7Clists")
        self.opened.append(dict(order=order, field=field, loaded=self.loaded, filters=filters))

    def evaluate(self, script):
        self.reads += 1
        rows = self.rows[:self.loaded]
        end = self.loaded >= len(self.rows)
        return dict(rows=rows, more=not end, shown=len(rows), total=None, empty=not rows, blocked=False,
                    capped=end and self.truncated)

    def locator(self, selector):
        return MagicMock(count=MagicMock(return_value=0))

    def get_by_text(self, pattern):
        return self.button

    def wait_for_timeout(self, ms):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.printed = []
        self.enterContext(patch("builtins.print", lambda *a, **k: self.printed.append(" ".join(map(str, a)))))
        self.enterContext(patch.object(collector, "DELAY", 0))

    def read(self, site, sorts=("points",)):
        with patch.object(collector, "open_list", site.open):
            return collector.read_part(site, "Platform", self.folder / "1-lists", "platform|lists", sorts=sorts,
                                       part=" / lists")

    def checkpoint(self, order, field="points"):
        return json.loads((self.folder / f"1-lists-{field}-{order}.json").read_text(encoding="utf-8"))


class Line1ListsThatMeet(Base):
    def test_line1_complete_and_lowest_first_stops_at_the_meeting_batch(self):
        site = SitePage([card(n) for n in range(1, 33)])  # highest first holds 13..32
        found, whole = self.read(site)
        self.assertTrue(whole)
        self.assertEqual(numbers(found.values()), set(range(1, 33)))
        self.assertEqual([(o["order"], o["loaded"]) for o in site.opened], [("desc", 20), ("asc", 15)])
        self.assertIn("Platform / lists: the two lists meet at 15 ideas, so the rest is not read.", self.printed)

    def test_line1_a_batch_that_only_touches_does_not_stop_the_list(self):
        site = SitePage([card(n) for n in range(1, 30)])  # highest first 10..29; batch 2 ends exactly at 10
        found, whole = self.read(site)
        self.assertEqual(site.opened[1]["loaded"], 15)
        self.assertTrue(whole)
        self.assertEqual(numbers(found.values()), set(range(1, 30)))

    def test_line1_a_sub_category_over_the_limit_through_a_whole_pull(self):
        site = SitePage([card(n) for n in range(1, 33)])
        with patch.object(collector, "filter_options", return_value={"Platform": None}), \
                patch.object(collector, "choose", lambda controls, name, page: site.open()), \
                patch.object(collector, "open_list", site.open):
            data = collector.pull(site, self.folder, ["Platform"])
        self.assertEqual(numbers(data["Platform"]), set(range(1, 33)))
        self.assertEqual(len(data["Platform"]), 32)
        self.assertEqual(data.partial, {})
        self.assertEqual([o["loaded"] for o in site.opened], [20, 20, 15])

    def test_line1_the_date_sort_stops_where_it_meets_too(self):
        ideas = [card(n, points=10, day=f"2020-01-{n:02}") for n in range(1, 29)]
        site = SitePage(ideas)
        found, whole = self.read(site, sorts=("points", "createdDate"))
        self.assertTrue(whole)
        self.assertEqual(numbers(found.values()), set(range(1, 29)))
        self.assertEqual([(o["field"], o["order"], o["loaded"]) for o in site.opened],
                         [("points", "desc", 20), ("points", "asc", 20),
                          ("createdDate", "desc", 20), ("createdDate", "asc", 10)])


class Line2ListsThatDoNotMeet(Base):
    def assert_read_to_the_limit(self, site, expected):
        found, whole = self.read(site)
        self.assertEqual([o["loaded"] for o in site.opened], [20, 20], "lowest first was not read to the limit")
        self.assertFalse(whole, "a list that proves nothing was called complete")
        self.assertEqual(numbers(found.values()), expected)
        self.assertEqual(len(self.checkpoint("asc")["rows"]), LIMIT)
        self.assertFalse(any("meet at" in line for line in self.printed))

    def test_line2_equal_values_at_the_border(self):
        site = SitePage([card(n, points=10) for n in range(1, 46)])
        self.assert_read_to_the_limit(site, set(range(1, 21)))

    def test_line2_equal_values_only_at_the_border(self):
        # Highest first ends at the value 100, and lowest first never rises above it.
        ideas = [card(n, points=n if n <= 5 else 100 if n <= 40 else 1000 + n) for n in range(1, 51)]
        site = SitePage(ideas)
        self.assert_read_to_the_limit(site, set(range(1, 21)) | set(range(41, 51)) | set(range(6, 16)))

    def test_line2_a_sort_order_the_site_ignored(self):
        site = SitePage([card(n) for n in range(1, 33)], sort="always highest first")
        self.assert_read_to_the_limit(site, set(range(13, 33)))

    def test_line2_a_sort_ignored_altogether_gives_the_sites_own_order(self):
        # Both addresses show the same unsorted list: points 100 first, 150 fifth, 40 twentieth. Read to the limit,
        # the second list equals the first, so it can never prove anything (100 > 40 is not "lowest first").
        points = [100, 90, 80, 70, 150, 60, 55, 54, 53, 52, 51, 50, 49, 48, 47, 46, 45, 44, 43, 40] + [5] * 10
        site = SitePage([card(n, points=p) for n, p in enumerate(points, start=1)], sort="ignored")
        self.assert_read_to_the_limit(site, set(range(1, 21)))


class Line3Rerun(Base):
    def test_line3_a_rerun_does_not_open_the_stopped_list_again(self):
        ideas = [card(n) for n in range(1, 33)]
        first, _ = self.read(SitePage(ideas))
        saved = self.checkpoint("asc")
        self.assertEqual((saved["done"], saved["capped"], len(saved["rows"])), (False, True, 15))
        site = SitePage([])
        found, whole = self.read(site)
        self.assertEqual((site.opened, site.reads), ([], 0))
        self.assertTrue(whole)
        self.assertEqual(found, first)

    def test_line3_a_read_stopped_before_the_meeting_resumes_and_then_stays_stopped(self):
        ideas = [card(n) for n in range(1, 33)]
        site = SitePage(ideas)
        real = site.open

        def open_and_fail_on_the_second_list(page, filters=""):
            real(page, filters)
            if "sortOrder=asc" in filters:
                site.fail_after = 1  # 10 ideas of lowest first are saved, not yet meeting

        with patch.object(collector, "open_list", open_and_fail_on_the_second_list):
            with self.assertRaisesRegex(collector.Incomplete, "Chrome closed"):
                collector.read_part(site, "Platform", self.folder / "1-lists", "platform|lists")
        self.assertEqual(len(self.checkpoint("asc")["rows"]), 10)
        again = SitePage(ideas)
        found, whole = self.read(again)
        self.assertEqual([(o["order"], o["loaded"]) for o in again.opened], [("asc", 15)])
        self.assertTrue(whole)
        self.assertEqual(numbers(found.values()), set(range(1, 33)))
        third = SitePage([])
        self.read(third)
        self.assertEqual((third.opened, third.reads), ([], 0))


class Line4ListThatEndsByItself(Base):
    def test_line4_ends_before_the_two_meet(self):
        # Equal points never meet; lowest first is not cut off and ends after 23 cards.
        site = SitePage([card(n, points=10) for n in range(1, 24)], limits={"asc": 100})
        found, whole = self.read(site)
        self.assertEqual([o["loaded"] for o in site.opened], [20, 23])
        self.assertTrue(whole)
        self.assertEqual(numbers(found.values()), set(range(1, 24)))
        saved = self.checkpoint("asc")
        self.assertTrue(saved["done"])
        self.assertNotIn("capped", saved)

    def test_line4_ends_on_the_very_batch_where_they_would_meet(self):
        site = SitePage([card(n) for n in range(1, 23)])
        site.limits["asc"] = 100
        ideas = site.ideas
        real = site.open

        def short_second_list(page=None, filters=""):
            site.ideas = ideas[:5] if "sortOrder=asc" in filters else ideas
            real(page, filters)

        site.open = short_second_list
        found, whole = self.read(site)
        self.assertTrue(whole)
        self.assertEqual(numbers(found.values()), set(range(1, 23)))
        self.assertTrue(self.checkpoint("asc")["done"])
        self.assertFalse(any("meet at" in line for line in self.printed))


def rows_for_db(n=50):
    return [{c: "" for c in ie.LIST_COLUMNS} | {"title": f"Request {i} reports", "votes": str(i), "points": str(i * 10),
                                                "url": card(i)["url"], "status": "Open", "text": f"words {i} "}
            for i in range(1, n + 1)]


def indexed(path):
    with closing(sqlite3.connect(path)) as conn:
        return [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'ideas' AND sql LIKE '%(url)%'")]


def without_index(path, rows):
    idea_db.create(path, rows, ie.LIST_COLUMNS)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DROP INDEX ideas_url")


class DbBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "ideaexchange.db"


class Line5Index(DbBase):
    def test_line5_a_new_database_has_the_index(self):
        idea_db.create(self.path, rows_for_db(), ie.LIST_COLUMNS)
        self.assertEqual(indexed(self.path), ["ideas_url"])

    def test_line5_a_write_to_a_missing_file_and_a_rewrite_keep_it(self):
        idea_db.write(self.path, rows_for_db(), ie.LIST_COLUMNS)
        idea_db.write(self.path, rows_for_db(3), ie.LIST_COLUMNS)
        self.assertEqual(indexed(self.path), ["ideas_url"])

    def test_line5_the_list_in_memory_has_it(self):
        with closing(idea_db.memory(rows_for_db(), ie.LIST_COLUMNS)) as conn:
            self.assertTrue(conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'ideas_url'").fetchone())

    def test_line5_an_older_database_gets_it_on_the_first_save_with_rows_unchanged(self):
        without_index(self.path, rows_for_db())
        self.assertEqual(indexed(self.path), [])
        before = idea_db.read(self.path)
        url = before[6]["url"]
        ie.save_idea(self.path, url, {"url": url, "text": "the whole page text", "page_read": "2026-12-24"})
        self.assertEqual(indexed(self.path), ["ideas_url"])
        after = idea_db.read(self.path)
        self.assertEqual([r for r in after if r["url"] != url], [r for r in before if r["url"] != url])
        self.assertEqual(len(after), len(before))

    def test_line5_the_upgrade_alone_changes_no_row_and_keeps_the_word_index(self):
        without_index(self.path, rows_for_db())
        before = idea_db.read(self.path)
        idea_db.upgrade(self.path, ie.LIST_COLUMNS)
        self.assertEqual(indexed(self.path), ["ideas_url"])
        self.assertEqual(idea_db.read(self.path), before)
        with closing(idea_db.connect(self.path)) as conn:
            self.assertEqual(len(idea_db.find(conn, ["report"])), 50)


class Line6FindByLink(DbBase):
    def plan(self, sql, args=()):
        with closing(sqlite3.connect(self.path)) as conn:
            return " ".join(r[-1] for r in conn.execute("EXPLAIN QUERY PLAN " + sql, args))

    def test_line6_the_lookup_names_the_index(self):
        idea_db.create(self.path, rows_for_db(), ie.LIST_COLUMNS)
        self.assertIn("ideas_url", self.plan("SELECT id FROM ideas WHERE url = ?", ("x",)))

    def test_line6_the_lookup_change_really_runs_uses_it(self):
        without_index(self.path, rows_for_db())
        idea_db.upgrade(self.path, ie.LIST_COLUMNS)
        seen, real = [], sqlite3.connect

        def traced(*args, **kw):
            conn = real(*args, **kw)
            conn.set_trace_callback(seen.append)
            return conn

        with patch.object(idea_db.sqlite3, "connect", traced):
            idea_db.change(self.path, card(3)["url"], lambda row: row)
        lookups = [s for s in seen if s.startswith("SELECT id FROM ideas WHERE url")]
        self.assertEqual(len(lookups), 1)
        self.assertIn("ideas_url", self.plan(lookups[0]))


class Line7Docs(unittest.TestCase):
    def test_line7_sources_md_describes_both(self):
        text = (ROOT / "docs" / "sources.md").read_text(encoding="utf-8")
        for words in ("#159", "the two lists meet at N ideas", "a rerun does not read it again", "`ideas_url`"):
            self.assertIn(words, text)


if __name__ == "__main__":
    unittest.main()
