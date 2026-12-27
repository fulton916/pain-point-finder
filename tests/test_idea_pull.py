# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""`ppf.py ideas pull` and `ideas status` (issue #120): resume, time limit, stalls, refusals. No network, no Chrome."""
import io
import os
import tempfile
import unittest
from contextlib import contextmanager, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import collect_ideaexchange as collector
import idea_db
import idea_review as review
import import_ideaexchange as ie
import ppf

LONG = "Agents need this every day. " * 20


def card(n, category="Slack - Alerts", points=None):
    return dict(title=f"Request {n}", url=f"https://ideas.salesforce.com/s/idea/a0B{n:012}AAA", status="Open",
                points=str(1000 - n if points is None else points), substatus="Submitted", category=category,
                posted_date="2020-01-01", text=LONG[:200] + "...", text_status=ie.CUT_OFF)


class Site:
    """Stands in for Chrome and the site. `answers` maps an idea number to what its page does, once per entry."""

    def __init__(self, listed, answers=None, lists=()):
        self.listed, self.answers, self.lists = listed, answers or {}, list(lists)
        self.opened, self.asked, self.chromes = [], [], 0

    @contextmanager
    def browser(self, until=None):
        self.chromes += 1
        collector._run.until = until
        try:
            yield "page"
        finally:
            collector._run.until = None

    def pull(self, page, directory, requested, restart=False):
        self.asked.append(requested)
        if self.lists:
            raise self.lists.pop(0)
        data = collector.Pulled()
        data[requested[0]] = [dict(r) for r in self.listed]
        return data

    def read_idea(self, page, url):
        n = int(url[-15:-3])
        self.opened.append(n)
        answer = self.answers.get(n)
        answer = answer.pop(0) if answer else "ok"
        if isinstance(answer, BaseException):
            raise answer
        if answer == "gone":
            return None
        return {**card(n), "text": "" if answer == "empty" else f"{LONG}\nIdea {n} ends here.",
                "text_status": "" if answer == "empty" else ie.FULL}


class Pull(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.db = root / "list.db"
        starter = root / "starter.csv"
        ie.save_rows(starter, [dict(card(900, "Service - Knowledge"), votes="12")])
        self.cfg = {"ideaexchange": {"csv_path": str(starter), "db_path": str(self.db)}}
        self.enterContext(patch.dict(os.environ, PPF_IE_LOCAL_CSV=str(self.db), PPF_IE_EXPORTS_DIR=""))
        self.enterContext(patch.object(collector, "DELAY", 0))
        self.enterContext(patch.object(review, "publish"))
        self.enterContext(patch.object(review, "runtime"))
        self.enterContext(patch.object(ppf.common, "load_config", return_value=self.cfg))

    def run_on(self, site, *words):
        out = io.StringIO()
        with patch.object(collector, "browser", site.browser), patch.object(collector, "pull", site.pull), \
                patch.object(collector, "read_idea", site.read_idea), redirect_stdout(out):
            code = ppf.main(["ideas", *words])
        return code, out.getvalue()

    def full(self):
        return {int(r["url"][-15:-3]) for r in ie.read_rows(self.db) if r["text_status"] == ie.PAGE}

    def test_one_command_gets_the_list_and_every_text(self):
        site = Site([card(1), card(2), dict(card(3), text=LONG, text_status=ie.FULL)])
        code, out = self.run_on(site, "pull", "Slack")
        self.assertEqual((code, site.opened, self.full()), (0, [1, 2], {1, 2}))
        self.assertIn("Slack: 3 ideas saved, 3 with full text, 0 left.", out)
        self.assertIn("3 new ideas, 2 full texts", out)
        self.assertNotIn("Agents need", out)

    def test_each_text_is_saved_at_once_and_a_rerun_opens_only_the_rest(self):
        first = Site([card(n) for n in range(1, 5)], {3: [KeyboardInterrupt()]})
        self.assertEqual(self.run_on(first, "pull", "Slack")[0], 130)
        self.assertEqual(self.full(), {1, 2})
        second = Site([])
        code, out = self.run_on(second, "pull", "slack")
        self.assertEqual((code, second.asked, second.opened), (0, [], [3, 4]))
        self.assertIn("not read again", out)
        third = Site([card(n) for n in range(1, 6)])
        self.run_on(third, "pull", "Slack", "--restart")
        self.assertEqual((third.asked, third.opened), ([["Slack"]], [5]))

    def test_a_saved_text_can_be_found_by_a_word_far_down(self):
        self.run_on(Site([card(1), card(2)]), "pull", "Slack")
        with patch("sys.stdout", io.StringIO()):
            found = review.find_ideas(self.cfg, "ends here")
        self.assertEqual(found["meta"]["matches"], 2)
        conn = idea_db.sqlite3.connect(self.db)
        self.addCleanup(conn.close)
        conn.execute("INSERT INTO ideas_fts (ideas_fts, rank) VALUES ('integrity-check', 1)")  # raises when out of step

    def test_time_limit_ends_cleanly_between_two_ideas(self):
        site, clock = Site([card(1), card(2), card(3)]), [0.0]
        read = site.read_idea

        def slow(page, url):
            clock[0] += 1800
            return read(page, url)

        site.read_idea = slow
        with patch.object(collector.time, "monotonic", side_effect=lambda: clock[0]):
            code, out = self.run_on(site, "pull", "Slack", "--hours", "1")
        self.assertEqual((code, self.full()), (0, {1, 2}))
        self.assertIn("time limit of 1 hours", out)
        self.assertIn("1 left", out)

    def test_a_refusal_stops_at_once(self):
        site = Site([card(1), card(2), card(3)], {2: [collector.Refused("Too many requests.")]})
        code, out = self.run_on(site, "pull", "Slack")
        self.assertEqual((code, site.opened, site.chromes, self.full()), (2, [1, 2], 2, {1}))
        self.assertIn("STOPPED: Too many requests.", out)

    def test_a_refused_list_stops_at_once(self):
        site = Site([card(1)], lists=[collector.Refused("Access denied.")])
        self.assertEqual(self.run_on(site, "pull", "Slack")[0], 2)
        self.assertEqual((len(site.asked), site.opened), (1, []))

    def test_a_stall_restarts_chrome_and_tries_the_idea_again_later(self):
        site = Site([card(1), card(2), card(3)], {1: [collector.Incomplete("Browser interrupted.")]},
                    lists=[collector.Incomplete("Browser interrupted.")])
        code, out = self.run_on(site, "pull", "Slack")
        self.assertEqual((code, site.opened, self.full()), (0, [1, 2, 3, 1], {1, 2, 3}))
        self.assertIn("restarted 2 times", out)

    def test_ideas_that_never_load_end_the_run(self):
        site = Site([card(n) for n in range(1, 9)], {n: [collector.Incomplete("No idea.")] * 9 for n in range(1, 9)})
        code, out = self.run_on(site, "pull", "Slack")
        self.assertEqual((code, site.opened), (2, [1, 2, 3]))
        self.assertIn("no progress after 3 tries", out)

    def test_three_dead_ideas_at_the_top_do_not_block_the_next_run(self):
        dead = {n: [collector.Incomplete("No idea.")] * 9 for n in (1, 2, 3)}
        self.assertEqual(self.run_on(Site([card(n) for n in range(1, 6)], dead), "pull", "Slack")[0], 2)
        site = Site([], dead)
        code, out = self.run_on(site, "pull", "Slack")
        self.assertEqual((code, site.opened, self.full()), (0, [4, 5, 1, 2, 3], {4, 5}))
        self.assertIn("Not readable on the site (3)", out)

    def test_new_marks_and_points_stay_for_the_review(self):
        self.run_on(Site([card(1)]), "pull", "Slack")
        site = Site([card(1), card(2, points=500)])
        self.run_on(site, "pull", "Slack", "--restart")  # the page of idea 2 shows other points than the list
        with redirect_stdout(io.StringIO()):
            review.review(self.cfg, self.db)
        idea = review.last_snapshot(self.db)["ideas"][ie.idea_key(card(2)["url"])]
        self.assertEqual((idea["points"], idea["new"]), ("500", True))

    def test_dead_and_empty_ideas_do_not_hold_up_the_rest(self):
        site = Site([card(1), card(2), dict(card(3), text="", text_status=""), card(4)],
                    {1: ["gone"], 2: [collector.Incomplete("No idea.")] * 2, 3: ["empty"]})
        code, out = self.run_on(site, "pull", "Slack")
        self.assertEqual((code, site.opened, self.full()), (0, [1, 2, 3, 4, 2], {3, 4}))
        self.assertIn("Not readable on the site (2)", out)

    def test_an_idea_with_a_title_only_is_read_once(self):
        # Until #165 the list's "Points" label was saved as the text of an idea with no description.
        site = Site([dict(card(1), text="Points", text_status=ie.LIST), card(2)], {1: ["empty"], 2: ["empty"] * 2})
        ie.save_rows(self.db, [dict(card(1), text="Points", text_status=ie.FULL)])
        failures = ie.review_dir(self.db) / "unreadable.json"
        failures.parent.mkdir(parents=True, exist_ok=True)
        collector.write_json(failures, [card(1)["url"]])
        code, out = self.run_on(site, "pull", "Slack", "--restart")
        self.assertEqual((code, self.full()), (0, {1}))
        self.assertEqual(sorted(site.opened), [1, 2, 2])  # 2 has a real list text, so its empty page is refused
        self.assertIn("2 ideas saved, 1 with full text, 1 left", out)
        row = next(r for r in ie.read_rows(self.db) if r["url"] == card(1)["url"])
        self.assertEqual((row["text"], row["text_status"]), ("", ie.PAGE))
        self.assertEqual(review.load_json(failures, []), [card(2)["url"]])
        self.assertIn("No description, only a title", review.format_ideas(review.find_ideas(self.cfg, "Request 1")))
        again = Site([])
        self.run_on(again, "pull", "Slack")
        self.assertNotIn(1, again.opened)

    def test_the_points_label_does_not_stay_in_the_review(self):
        key = ie.idea_key(card(1)["url"])
        self.run_on(Site([card(1)]), "refresh", "--categories", "Slack")
        before = review.last_snapshot(self.db)
        before["ideas"][key]["snippet"] = "Points"  # as saved before #165
        ie.save_rows(self.db, [dict(r, text="", text_status=ie.PAGE) for r in ie.read_rows(self.db)])
        with patch.object(review, "last_snapshot", return_value=before):
            after = review.review(self.cfg, self.db, {"Slack": [dict(card(1), text="", text_status="")]})
        self.assertEqual((after or review.last_snapshot(self.db))["ideas"][key]["snippet"], "")

    def test_the_points_label_is_a_text_only_on_the_ideas_own_page(self):
        for text, status, kept in (("Points", ie.LIST, ""), ("points:", ie.FULL, ""), ("Points", "", ""),
                                   ("Points", ie.PAGE, "Points"), ("Points are gone", ie.LIST, "Points are gone")):
            row = {}
            ie.keep_text(row, text, status)
            self.assertEqual(row.get("text", ""), kept, (text, status))
        row = {"text": "Points", "text_status": ie.LIST}  # a description added later replaces the label
        ie.keep_text(row, "A description added later...", ie.CUT_OFF)
        self.assertEqual((row["text"], row["text_status"]), ("A description added later...", ie.CUT_OFF))

    def test_a_sub_category_is_pulled_on_its_own(self):
        self.run_on(Site([card(1, "Service - Knowledge"), card(2, "Service - Mobile")]), "refresh", "--categories", "Service")
        site = Site([])
        code, out = self.run_on(site, "pull", "Service - knowledge")
        self.assertEqual((code, site.asked, sorted(site.opened)), (0, [], [1, 900]))
        site = Site([card(1, "Service - Knowledge")])
        self.run_on(site, "pull", "Service - Knowledge", "--restart")
        state = review.last_snapshot(self.db)
        self.assertEqual((list(state["coverage"]), list(state["subcoverage"])), (["Service"], ["Service - Knowledge"]))

    def test_a_bare_sub_category_name_is_explained_without_opening_chrome(self):
        ie.save_rows(self.db, [card(1, "Service - Knowledge")])
        site = Site([])
        with self.assertLogs("ppf", "ERROR") as logs:
            self.assertEqual(self.run_on(site, "pull", "Knowledge")[0], 2)
        self.assertIn("Service - Knowledge", logs.output[0])
        self.assertEqual(site.chromes, 0)
        site = Site([card(2, "Knowledge - Articles")])
        self.assertEqual(self.run_on(site, "pull", "Knowledge", "--restart")[0], 0)
        self.assertEqual(site.opened, [2])

    def test_status_shows_done_and_left_per_category(self):
        ie.save_rows(self.db, [card(1), dict(card(2), text="Short.", text_status=ie.PAGE), card(3, "Service - Knowledge"),
                               dict(card(4, "Service - Mobile"), text="Short.", text_status=ie.FULL), dict(card(5, ""), text="", text_status="")])
        code, out = self.run_on(Site([]), "status")
        table = {line[:14].strip(): line[14:].split()[:3] for line in out.splitlines()[1:]}
        self.assertEqual((code, table), (0, {"Slack": ["2", "1", "1"], "Service": ["2", "0", "2"],
                                             "(no category)": ["1", "0", "1"], "Total": ["5", "1", "4"]}))
        self.assertIn("Service - Mobile", self.run_on(Site([]), "status", "service")[1])

    def test_options_of_other_commands_are_turned_down(self):
        for words in (["pull"], ["pull", "Slack", "--hours", "0"], ["refresh", "--hours", "2"], ["status", "--restart"]):
            with self.subTest(words), self.assertLogs("ppf", "ERROR"):
                self.assertEqual(self.run_on(Site([]), *words)[0], 2)


class Texts(unittest.TestCase):
    def test_a_short_list_text_is_opened_and_never_replaces_the_page_text(self):
        row = {"text": "Please do!", "text_status": ie.FULL}
        self.assertFalse(review.has_text(row))
        page = f"{LONG}\nPlease do!"
        ie.keep_text(row, page, ie.PAGE)
        for text, state in (("Please do!", ie.FULL), (page[:200] + "...", ie.CUT_OFF), (" ".join(page.split()), ie.FULL)):
            ie.keep_text(row, text, state)
            self.assertEqual(row, {"text": page, "text_status": ie.PAGE})
        ie.keep_text(row, page + " Edited.", ie.PAGE)
        self.assertIn("Edited", row["text"])

    def test_a_short_idea_is_done_once_its_page_was_read(self):
        row = {"text": "Please do!", "text_status": ie.FULL}
        ie.keep_text(row, "Please do!", ie.PAGE)
        self.assertTrue(review.has_text(row))

    def test_a_text_the_extension_saved_from_the_page_survives_a_list(self):
        row = {"text": LONG, "text_status": ie.FULL}
        ie.keep_text(row, "Please do!", ie.FULL)
        self.assertEqual(row["text"], LONG)


class Names(unittest.TestCase):
    def test_a_sub_category_name_matches_the_address_form(self):
        self.assertTrue(collector.same_place("Sales - Accounts & Contacts", "sales - accounts and contacts"))
        self.assertEqual(collector.plain("accounts-contacts"), collector.plain("Accounts & Contacts"))
        self.assertFalse(collector.same_place("Service - Mobile", "Service - Knowledge"))
        self.assertTrue(collector.same_place("Service - Mobile", "service"))
        self.assertEqual(collector.resolve({"Service": None}, ["service - Knowledge"]), ["Service - Knowledge"])


if __name__ == "__main__":
    unittest.main()
