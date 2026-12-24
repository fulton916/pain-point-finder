# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Lists longer than the site shows (issue #116): split by sub-category, both ends, status. No network."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import collect_ideaexchange as collector
from import_ideaexchange import idea_key

CAP = 10


def idea(n, sub="Lists", points=None, status="Submitted", day=None):
    return dict(title=f"Request {n}", url=f"https://ideas.salesforce.com/s/idea/a0B{n:012}AAA", snippet="",
                points=str(n * 10 if points is None else points), status="Open", substatus=status,
                category=f"Platform - {sub}", posted_date=day or f"2020-01-{n % 28 + 1:02}")


class Site:
    """Stands in for the browser: answers each list address from `ideas`, at most CAP of them."""

    def __init__(self, ideas, address="#categories=platform%7Clists%2Cplatform%7Capi"):
        self.ideas, self.address, self.opened, self.query = ideas, address, [], None
        self.ignore_sort = False

    def open_list(self, page, filters=""):
        self.opened.append(filters)
        self.query = {k: v[0] for k, v in parse_qs(urlsplit(filters).fragment).items()}

    def collect(self, page, name, path, part="", enough=None):
        assert name == "Platform", f"the page reader compares cards with {name!r}"
        saved = json.loads(path.read_text()) if path.exists() else None
        if saved:
            if saved["done"]:
                return saved["rows"]
            raise collector.Capped(saved["rows"], saved["address"])
        q = self.query or {}
        rows = [r for r in self.ideas if "categories" not in q
                or r["category"].partition(" - ")[2].lower() in [c.partition("|")[2] for c in q["categories"].split(",")]]
        if "statuses" in q:
            rows = [r for r in rows if r["substatus"].lower().replace(" ", "-") in q["statuses"].split(",")]
        field = {"points": lambda r: int(r["points"]), "createdDate": lambda r: r["posted_date"]}[q.get("sortField", "points")]
        rows = sorted(rows, key=field, reverse=self.ignore_sort or q.get("sortOrder", "desc") == "desc")
        done = len(rows) <= CAP
        rows = rows[:CAP]
        collector.write_json(path, {"done": done, "capped": not done, "rows": rows, "address": self.address})
        if not done:
            raise collector.Capped(rows, self.address)
        return rows


class PastTheLimit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)

    def pull(self, site):
        site.query = None
        with patch.object(collector, "filter_options", return_value={"Platform": None}), \
                patch.object(collector, "choose"), patch.object(collector, "open_list", site.open_list), \
                patch.object(collector, "collect", site.collect), patch("builtins.print"):
            return collector.pull(MagicMock(), self.directory, ["Platform"])

    def ids(self, rows):
        found = [idea_key(r["url"]) for r in rows]
        self.assertEqual(len(found), len(set(found)), "an idea was saved twice")
        return set(found)

    def check(self, site, whole=True):
        data = self.pull(site)
        if whole:
            self.assertEqual(self.ids(data["Platform"]), {idea_key(r["url"]) for r in site.ideas})
            self.assertEqual(data.partial, {})
        return data

    def test_a_short_category_is_read_once_and_not_split(self):
        site = Site([idea(n) for n in range(1, 8)])
        self.check(site)
        self.assertEqual(site.opened, [])

    def test_a_long_category_is_read_by_sub_category(self):
        site = Site([idea(n, "Lists" if n % 2 else "API") for n in range(1, 17)])
        self.check(site)
        self.assertEqual(len(site.opened), 2)

    def test_a_long_sub_category_is_read_from_both_ends(self):
        site = Site([idea(n) for n in range(1, 19)])
        self.check(site)
        self.assertEqual([("asc" in a) for a in site.opened], [False, True, False])
        self.assertFalse(any("statuses" in a for a in site.opened))

    def test_ends_that_only_touch_are_split_by_status(self):
        # 10 highest and 10 lowest of 24: the middle is unread until the statuses are read one by one.
        kinds = ("Submitted", "Building", "Complete", "Never")
        site = Site([idea(n, status=kinds[n % 4]) for n in range(1, 25)])
        self.check(site)
        self.assertEqual(sum("statuses" in a for a in site.opened), 4)

    def test_dates_finish_a_list_full_of_equal_points(self):
        site = Site([idea(n, points=10 if n < 17 else n) for n in range(1, 19)])
        self.check(site)
        self.assertTrue(any("createdDate" in a for a in site.opened))

    def test_what_cannot_be_read_is_saved_and_marked_partial(self):
        data = self.check(Site([idea(n, day="2020-01-01", points=10) for n in range(1, 40)]), whole=False)
        self.assertEqual(len(self.ids(data["Platform"])), CAP)
        self.assertIn("lists", data.partial["Platform"])

    def test_a_sort_the_site_ignores_is_not_proof(self):
        site = Site([idea(n) for n in range(1, 19)])
        site.ignore_sort = True
        self.assertIn("Platform", self.check(site, whole=False).partial)

    def test_an_unknown_status_is_partial(self):
        site = Site([idea(n, status="Brand New" if n > 20 else "Submitted") for n in range(1, 25)])
        self.assertIn("Platform", self.check(site, whole=False).partial)

    def test_ideas_in_no_sub_category_list_are_kept_and_marked(self):
        site = Site([idea(n, "Elsewhere" if n == 16 else "Lists" if n % 2 else "API") for n in range(1, 17)])
        data = self.check(site, whole=False)
        self.assertEqual(len(self.ids(data["Platform"])), 16)
        self.assertIn("1 ideas are in no sub-category", data.partial["Platform"])

    def test_no_sub_categories_in_the_address_is_partial(self):
        data = self.check(Site([idea(n) for n in range(1, 20)], address="#t=All"), whole=False)
        self.assertEqual(len(data["Platform"]), CAP)
        self.assertIn("Platform", data.partial)

    def test_a_stopped_pull_continues_without_reading_finished_lists_again(self):
        site = Site([idea(n, "Lists" if n % 2 else "API") for n in range(1, 17)])
        real, calls = site.collect, []

        def stops(page, name, path, part="", enough=None):
            calls.append(name)
            if len(calls) == 3:
                raise collector.Incomplete("Chrome closed.")
            return real(page, name, path, part)

        site.collect = stops
        with self.assertRaisesRegex(collector.Incomplete, "Platform incomplete"):
            self.pull(site)
        site.collect, site.opened = real, []
        self.check(site)
        self.assertEqual(len(site.opened), 1)
        self.assertIn("api", site.opened[0])

    def test_a_finished_partial_category_stays_partial_on_resume(self):
        ideas = [idea(n, day="2020-01-01", points=10) for n in range(1, 40)]
        first = self.pull(Site(ideas))
        site = Site(ideas)
        second = self.pull(site)
        self.assertEqual((dict(second), second.partial, site.opened), (dict(first), first.partial, []))


class Ends(unittest.TestCase):
    def test_equal_or_missing_values_do_not_count_as_overlap(self):
        def rows(*points):
            return [dict(points=str(p)) for p in points]
        value = collector.SORTS["points"]
        self.assertTrue(collector.ends_meet(rows(9, 5), rows(1, 6), value))
        self.assertFalse(collector.ends_meet(rows(9, 5), rows(1, 5), value))
        self.assertFalse(collector.ends_meet(rows(9, 5), rows(1, 4), value))
        self.assertFalse(collector.ends_meet(rows("", ""), rows(1, 4), value))

    def test_a_list_still_being_read_must_be_in_order_all_the_way(self):
        """Issue #159: an early stop asks more than two whole lists do, so an unsorted list never looks finished."""
        def rows(*points):
            return [dict(points=str(p)) for p in points]
        value = collector.SORTS["points"]
        self.assertTrue(collector.met_early(rows(9, 7, 7, 5), rows(1, 1, 6), value))
        self.assertTrue(collector.met_early(rows(9, "", 5), rows(1, "", 6), value))  # a card without points is passed over
        self.assertFalse(collector.met_early(rows(9, 5), rows(1, 5), value))  # equal values prove nothing
        self.assertFalse(collector.met_early(rows(9, 5, 7, 4), rows(1, 6), value))  # the first list is out of order
        self.assertFalse(collector.met_early(rows(9, 5), rows(1, 3, 2, 6), value))  # the second is
        self.assertFalse(collector.met_early(rows(9, 5), rows(6, 7), value))  # the second does not start at the bottom
        self.assertFalse(collector.met_early(rows(6, 5), rows(1, 9), value))  # the first does not start at the top
        self.assertFalse(collector.met_early(rows(100, 90, 150, 40), rows(100, 90, 150), value))  # the site's own order


if __name__ == "__main__":
    unittest.main()
