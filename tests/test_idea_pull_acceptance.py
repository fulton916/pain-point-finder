# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #120: `ppf.py ideas pull "<category>" [--hours N] [--restart]` and `ppf.py ideas status`.
No network and no Chrome: the browser, the list reader and the idea reader are faked, the private list is a
temporary database, and Excel is switched off."""
import contextlib
import io
import logging
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import collect_ideaexchange as collector
import idea_db
import idea_review
import import_ideaexchange as ie
import ppf

BASE = "https://ideas.salesforce.com/s/idea/087Ho00000"


def url(n):
    return f"{BASE}{n:05d}AAA"


def row(n, category, text="", status="", **extra):
    """One saved idea. `text` empty and `status` empty is an idea saved by a list page with no text at all."""
    base = {"title": f"Idea {n}", "url": url(n), "points": "100", "votes": "10", "status": "Under Review",
            "posted_date": "2026-01-01", "comments": "", "substatus": "", "category": category,
            "votes_estimated": "yes", "text": text, "text_status": status}
    return {**base, **extra}


def cut(n, category):
    return row(n, category, f"Short start of idea {n}...", "cut off")


def full(n, category):
    return row(n, category, f"Whole text of idea {n}", "full page")


def short_full(n, category):
    """A short list text the site marks full: often only the idea's last paragraph (rule of 2026-12-21)."""
    return row(n, category, f"Last paragraph of idea {n}", "full")


def long_full(n, category):
    """A text saved in full by the extension from an idea page: longer than any list shows (203 characters)."""
    return row(n, category, f"Idea {n} " + "word " * 50, "full")


def page_card(n, category, text=None):
    """What read_idea returns for an idea page."""
    return {"title": f"Idea {n}", "url": url(n), "points": "100", "status": "Under Review", "substatus": "",
            "posted_date": "2026-01-01", "category": category,
            "text": f"Whole text of idea {n} with the extra word zebra{n}" if text is None else text,
            "text_status": "full" if (text is None or text) else ""}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db = self.dir / "list.db"
        starter = self.dir / "starter.csv"
        starter.write_text(",".join(ie.REQUIRED_COLUMNS) + "\n", encoding="utf-8")
        self.cfg = {"ideaexchange": {"csv_path": str(starter), "categories": ["Sales"]}}
        self.enterContext(patch.dict(os.environ, PPF_IE_LOCAL_CSV=str(self.db), PPF_IE_EXPORTS_DIR=""))
        self.enterContext(patch.object(ppf.common, "load_config", return_value=self.cfg))
        self.enterContext(patch.object(idea_review, "runtime"))
        self.publish = self.enterContext(patch.object(idea_review, "publish"))
        self.enterContext(patch.object(collector, "DELAY", 0))
        self.opens = []          # one entry per browser opened
        self.read = []           # urls read_idea was asked for, in order
        self.listed = []         # category names collector.pull was asked for
        self.cards = {}          # url -> card, or an exception to raise, or None
        self.lists = {}          # category name asked -> the cards the list step returns
        self.list_error = None
        self.enterContext(patch.object(collector, "browser", self.fake_browser))
        self.enterContext(patch.object(collector, "pull", self.fake_pull))
        self.enterContext(patch.object(collector, "read_idea", self.fake_read))

    @contextlib.contextmanager
    def fake_browser(self, until=None):
        self.opens.append(until)
        collector._run.until, collector._run.refused = until, ""
        try:
            yield "page"
        finally:
            collector._run.until = None

    def fake_pull(self, page, directory, names, restart=False):
        self.listed.append(list(names))
        if self.list_error:
            raise self.list_error
        # the site lists what the list already holds for the place, and what is new
        have = [r for r in ie.read_rows(self.db) if collector.same_place(r["category"], names[0])] if self.db.exists() else []
        return {n: have + list(self.lists.get(n, [])) for n in names}

    def fake_read(self, page, address):
        self.read.append(address)
        value = self.cards.get(address, "default")
        if isinstance(value, BaseException):
            raise value
        if value == "default":
            raise AssertionError(f"no fake page for {address}")
        return value

    def save(self, *rows):
        ie.save_rows(self.db, [dict(r) for r in rows])

    def saved(self):
        return {ie.idea_key(r["url"]): r for r in ie.read_rows(self.db)}

    def cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertLogs(level="DEBUG") as logs:
            logging.getLogger().debug("keep assertLogs happy")
            code = ppf.main(["ideas", *argv])
        return code, out.getvalue(), "\n".join(logs.output)

    def done(self, n):
        return self.saved()[ie.idea_key(url(n))]["text_status"] == ie.PAGE


class OneCommand(Case):
    """Done when: One command gets a category's ideas and their full text."""

    def test_one_command_gets_the_ideas_and_their_full_text(self):
        self.save(cut(1, "Slack"), row(2, "Slack"), cut(3, "Slack"), full(4, "Slack"), cut(5, "Sales - Accounts"))
        self.lists["Slack"] = [page_card(6, "Slack", "Brand new idea...") | {"text_status": "cut off"}]
        for n in (1, 2, 3, 6):
            self.cards[url(n)] = page_card(n, "Slack")
        code, out, _ = self.cli("pull", "Slack")
        self.assertEqual(code, 0)
        self.assertEqual(self.listed, [["Slack"]])          # the existing refresh got the missing ideas
        self.assertEqual(sorted(self.read), sorted(url(n) for n in (1, 2, 3, 6)))
        saved = self.saved()
        for n in (1, 2, 3, 4, 6):
            self.assertEqual(saved[ie.idea_key(url(n))]["text_status"], ie.PAGE, n)
        self.assertIn("zebra1", saved[ie.idea_key(url(1))]["text"])
        self.assertEqual(saved[ie.idea_key(url(6))]["title"], "Idea 6")  # the new idea is in the list
        # another category is left alone
        self.assertEqual(saved[ie.idea_key(url(5))]["text"], "Short start of idea 5...")
        self.assertNotIn(url(5), self.read)
        # the text is searchable at once
        with contextlib.closing(sqlite3.connect(self.db)) as conn:
            hits = conn.execute("SELECT count(*) FROM ideas_fts WHERE ideas_fts MATCH 'zebra3'").fetchone()[0]
            old = conn.execute("SELECT count(*) FROM ideas_fts WHERE ideas_fts MATCH 'Short'").fetchone()[0]
        self.assertEqual(hits, 1)
        self.assertEqual(old, 1)  # only the other category's snippet is still there

    def test_ends_with_a_short_summary(self):
        self.save(*(cut(n, "Slack") for n in range(1, 31)))
        for n in range(1, 31):
            self.cards[url(n)] = page_card(n, "Slack")
        code, out, _ = self.cli("pull", "Slack")
        self.assertEqual(code, 0)
        lines = [l for l in out.splitlines() if l.strip()]
        self.assertLessEqual(len(lines), 12, out)
        self.assertRegex(out, r"30 ideas saved, 30 with full text, 0 left")
        self.assertNotIn("Whole text", out)           # no idea text in the summary
        self.assertNotIn("zebra", out)

    def test_empty_name_is_an_error_and_opens_nothing(self):
        self.save(cut(1, "Slack"))
        for argv in (["pull"], ["pull", "   "]):
            code, _, _ = self.cli(*argv)
            self.assertNotEqual(code, 0, argv)
        self.assertEqual(self.opens, [])

    def test_a_missing_start_list_does_not_crash_a_pull_of_a_known_name(self):
        # the site's list step returns nothing for an unknown category: the list reader's ValueError ends the
        # run with an error code and a message, not a traceback
        self.save(cut(1, "Slack"))
        self.list_error = ValueError("Unknown category 'Nope'. Available: Slack")
        code, _, logs = self.cli("pull", "Nope")
        self.assertNotEqual(code, 0)
        self.assertIn("Unknown category", logs)
        self.assertEqual(self.read, [])


class SubCategory(Case):
    """Done when: A sub-category can be pulled on its own."""

    def setUp(self):
        super().setUp()
        self.save(cut(1, "Service - Knowledge"), cut(2, "Service - Knowledge"), cut(3, "Service - Cases"),
                  cut(4, "Service - Knowledge Base"), cut(5, "Sales - Knowledge"), cut(6, "Service"))
        for n in range(1, 7):
            self.cards[url(n)] = page_card(n, "x")

    def test_only_the_sub_category_is_asked_for_and_opened(self):
        code, _, _ = self.cli("pull", "Service - Knowledge")
        self.assertEqual(code, 0)
        self.assertEqual(self.listed, [["Service - Knowledge"]])
        self.assertEqual(sorted(self.read), sorted([url(1), url(2)]))
        for n in (1, 2):
            self.assertTrue(self.done(n))
        for n in (3, 4, 5, 6):
            self.assertFalse(self.done(n), n)

    def test_spelling_and_case_and_ampersand_forms_find_the_same_place(self):
        self.save(cut(1, "Accounts & Contacts - Lists"), cut(2, "Accounts and Contacts - Lists"),
                  cut(3, "Accounts & Contacts - Other"))
        for n in (1, 2, 3):
            self.cards[url(n)] = page_card(n, "x")
        code, _, _ = self.cli("pull", "accounts and contacts - LISTS")
        self.assertEqual(code, 0)
        self.assertEqual(sorted(self.read), sorted([url(1), url(2)]))

    def test_the_whole_product_covers_every_sub_category(self):
        code, _, _ = self.cli("pull", "Service")
        self.assertEqual(code, 0)
        self.assertEqual(sorted(self.read), sorted(url(n) for n in (1, 2, 3, 4, 6)))
        self.assertNotIn(url(5), self.read)

    def test_a_bare_sub_category_name_is_refused_with_a_hint(self):
        code, _, logs = self.cli("pull", "Knowledge")
        self.assertNotEqual(code, 0)
        self.assertIn("Service - Knowledge", logs)
        self.assertEqual(self.opens, [])

    def test_sub_category_list_step_failure_names_the_sub_category(self):
        self.list_error = ValueError("Unknown sub-category 'Nope' of Service. Available: Knowledge, Cases")
        code, _, logs = self.cli("pull", "Service - Nope")
        self.assertNotEqual(code, 0)
        self.assertIn("Unknown sub-category", logs)
        self.assertEqual(self.read, [])


class Resume(Case):
    """Done when: A stopped run carries on without opening finished ideas again."""

    def setUp(self):
        super().setUp()
        self.save(*(cut(n, "Slack") for n in range(1, 9)), full(20, "Slack"))
        for n in range(1, 9):
            self.cards[url(n)] = page_card(n, "Slack")

    def test_each_text_is_saved_before_the_next_idea_is_opened(self):
        seen = []
        original = self.fake_read

        def spy(page, address):
            seen.append(sum(1 for r in self.saved().values() if r["text_status"] == ie.PAGE))
            return original(page, address)

        with patch.object(collector, "read_idea", spy):
            self.cli("pull", "Slack")
        # the full one (20) is there from the start; one more is saved before each following read
        self.assertEqual(seen, list(range(1, 9)))

    def test_stopped_with_ctrl_c_then_rerun_opens_only_the_rest(self):
        self.cards[url(4)] = KeyboardInterrupt()
        code, out, _ = self.cli("pull", "Slack")
        self.assertEqual(code, 130)
        self.assertEqual(self.read, [url(n) for n in (1, 2, 3, 4)])
        self.assertEqual({n for n in range(1, 9) if self.done(n)}, {1, 2, 3})
        self.read.clear()
        self.listed.clear()
        self.cards[url(4)] = page_card(4, "Slack")
        code, out, _ = self.cli("pull", "Slack")
        self.assertEqual(code, 0)
        self.assertEqual(self.read, [url(n) for n in (4, 5, 6, 7, 8)])   # 1-3 and 20 never again
        self.assertEqual(self.listed, [])        # the list is less than 24 hours old: not read again
        self.assertRegex(out, r"9 ideas saved, 9 with full text, 0 left")

    def test_restart_reads_the_list_again_but_never_a_finished_idea(self):
        self.cli("pull", "Slack")
        self.read.clear()
        self.listed.clear()
        code, _, _ = self.cli("pull", "Slack", "--restart")
        self.assertEqual(code, 0)
        self.assertEqual(self.listed, [["Slack"]])
        self.assertEqual(self.read, [])

    def test_a_refused_run_resumes_too(self):
        self.cards[url(3)] = collector.Refused("nope")
        self.assertEqual(self.cli("pull", "Slack")[0], 2)
        self.read.clear()
        self.cards[url(3)] = page_card(3, "Slack")
        self.assertEqual(self.cli("pull", "Slack")[0], 0)
        self.assertEqual(self.read, [url(n) for n in range(3, 9)])

    def test_a_page_without_text_counts_as_done_and_is_not_opened_again(self):
        self.cards[url(2)] = page_card(2, "Slack", text="")
        self.save(row(2, "Slack"))      # no text at all
        self.cards[url(1)] = page_card(1, "Slack")
        self.save(*(r for r in self.saved().values()))
        self.cli("pull", "Slack")
        self.read.clear()
        self.cli("pull", "Slack")
        self.assertNotIn(url(2), self.read)
        self.assertTrue(self.done(2))

    def test_a_cut_off_text_is_never_wiped_by_a_page_that_shows_no_text(self):
        self.cards[url(1)] = page_card(1, "Slack", text="")
        self.cli("pull", "Slack")
        saved = self.saved()[ie.idea_key(url(1))]
        self.assertEqual(saved["text"], "Short start of idea 1...")
        self.assertEqual(saved["text_status"], "cut off")

    def test_an_idea_gone_from_the_site_is_reported_and_does_not_stop_the_rest(self):
        self.cards[url(2)] = None
        code, out, _ = self.cli("pull", "Slack")
        self.assertEqual(code, 0)
        self.assertIn(url(2), out)
        self.assertFalse(self.done(2))
        self.assertTrue(all(self.done(n) for n in (1, 3, 4, 5, 6, 7, 8)))
        self.assertRegex(out, r"9 ideas saved, 8 with full text, 1 left")


class TimeLimit(Case):
    """Done when: A time limit ends the run cleanly."""

    def setUp(self):
        super().setUp()
        self.save(*(cut(n, "Slack") for n in range(1, 13)))
        self.slow_cards()

    def slow_cards(self):
        def slow(page, address):
            self.read.append(address)
            time.sleep(0.25)
            n = int(address[len(BASE):len(BASE) + 5])
            return page_card(n, "Slack")
        self.enterContext(patch.object(collector, "read_idea", slow))

    def test_the_limit_stops_between_ideas_saves_them_and_exits_cleanly(self):
        code, out, _ = self.cli("pull", "Slack", "--hours", "0.0004")     # 1.44 seconds
        self.assertEqual(code, 0)
        done = [n for n in range(1, 13) if self.done(n)]
        self.assertTrue(0 < len(done) < 12, done)
        self.assertEqual(len(done), len(self.read))          # every idea that was opened was saved
        self.assertRegex(out, r"(?i)time limit")
        self.assertRegex(out, rf"{12 - len(done)} left")
        self.assertIsNotNone(self.opens[-1])                  # the limit was handed to the browser
        self.assertIsNone(collector._run.until)               # and cleared again

    def test_a_limit_already_over_opens_no_idea(self):
        code, out, _ = self.cli("pull", "Slack", "--hours", "0.0000001")
        self.assertEqual(code, 0)
        self.assertEqual(self.read, [])
        self.assertRegex(out, r"(?i)time limit")

    def test_the_rerun_carries_on_after_a_limit(self):
        self.cli("pull", "Slack", "--hours", "0.0004")
        first = list(self.read)
        self.read.clear()
        self.assertEqual(self.cli("pull", "Slack")[0], 0)
        self.assertEqual(sorted(first + self.read), sorted(url(n) for n in range(1, 13)))
        self.assertEqual(len(set(first) & set(self.read)), 0)

    def test_no_limit_means_no_deadline(self):
        self.cli("pull", "Slack")
        self.assertTrue(all(o is None for o in self.opens))

    def test_the_limit_is_in_hours(self):
        before = time.monotonic()
        self.cli("pull", "Slack", "--hours", "2")
        self.assertAlmostEqual(self.opens[0] - before, 7200, delta=60)

    def test_bad_limits_are_errors_and_open_nothing(self):
        for bad in ("0", "-1", "nan", "inf", "abc"):
            with contextlib.redirect_stderr(io.StringIO()):
                try:
                    code = self.cli("pull", "Slack", "--hours", bad)[0]
                except SystemExit as exc:  # argparse's own refusal
                    code = exc.code
            self.assertNotEqual(code, 0, bad)
        self.assertEqual(self.opens, [])

    def test_hours_belongs_to_pull_only(self):
        self.assertNotEqual(self.cli("status", "--hours", "1")[0], 0)

    def test_check_time_raises_after_the_limit_only(self):
        self.addCleanup(setattr, collector._run, "until", None)
        collector._run.until = time.monotonic() - 1
        with self.assertRaises(collector.TimeUp):
            collector.check_time()
        collector._run.until = time.monotonic() + 100
        collector.check_time()
        collector._run.until = None
        collector.check_time()


class RealBrowserLimit(unittest.TestCase):
    """collector.browser itself (with a mocked Playwright) keeps the limit while open and drops it after."""

    def test_limit_set_while_open_and_cleared_after(self):
        real = collector.browser.__wrapped__ if hasattr(collector.browser, "__wrapped__") else None
        self.assertIsNotNone(real)
        driver = MagicMock()  # CI has no Playwright, so the whole module is a stand-in
        api = SimpleNamespace(sync_playwright=driver, Error=type("Error", (Exception,), {}))
        with patch.dict(sys.modules, {"playwright": SimpleNamespace(sync_api=api), "playwright.sync_api": api}):
            chrome = driver.return_value.__enter__.return_value.chromium.launch.return_value
            chrome.new_browser_cdp_session.return_value.send.return_value = {"processInfo": []}
            until = time.monotonic() + 50
            with collector.browser(until) as page:
                self.assertEqual(collector._run.until, until)
                self.assertIs(page, chrome.new_page.return_value)
            self.assertIsNone(collector._run.until)
            chrome.close.assert_called_once_with()
            with self.assertRaises(RuntimeError):
                with collector.browser(until):
                    raise RuntimeError("boom")
            self.assertIsNone(collector._run.until)


class Refusal(Case):
    """Done when: A refusal or "too many requests" stops the run."""

    def setUp(self):
        super().setUp()
        self.save(*(cut(n, "Slack") for n in range(1, 7)))
        for n in range(1, 7):
            self.cards[url(n)] = page_card(n, "Slack")

    def test_a_refusal_on_an_idea_stops_at_once_with_no_retry_and_no_restart(self):
        self.cards[url(3)] = collector.Refused("The site answered 429 for it.")
        code, out, _ = self.cli("pull", "Slack")
        self.assertNotEqual(code, 0)
        self.assertEqual(self.read, [url(1), url(2), url(3)])      # the refused one once, none after
        self.assertEqual(len(self.opens), 2)                        # list step + one reading browser, no restart
        self.assertIn("STOPPED", out)
        self.assertTrue(self.done(1) and self.done(2))             # what was read is kept
        self.assertFalse(self.done(3))
        self.assertRegex(out, r"6 ideas saved, 2 with full text, 4 left")

    def test_a_refusal_in_the_list_step_stops_the_run_and_opens_no_idea(self):
        self.list_error = collector.Refused("The site says there are too many requests.")
        code, out, _ = self.cli("pull", "Slack")
        self.assertNotEqual(code, 0)
        self.assertEqual(len(self.listed), 1)
        self.assertEqual(len(self.opens), 1)
        self.assertEqual(self.read, [])
        self.assertIn("too many requests", out)

    def test_a_refusal_before_any_idea_is_not_retried_at_the_next_command_for_free(self):
        # a rerun is Sean's choice: the command itself does not loop
        self.cards[url(1)] = collector.Refused("no")
        self.cli("pull", "Slack")
        self.assertEqual(self.read, [url(1)])

    def test_a_stalled_chrome_restarts_by_itself_and_the_run_finishes(self):
        calls = {"n": 0}
        good = dict(self.cards)

        def flaky(page, address):
            calls["n"] += 1
            self.read.append(address)
            if calls["n"] == 3:
                raise collector.Incomplete("Browser interrupted.")
            return good[address]

        with patch.object(collector, "read_idea", flaky), patch("time.sleep"):
            code, out, _ = self.cli("pull", "Slack")
        self.assertEqual(code, 0)
        self.assertEqual(len(self.opens), 3)          # list + first reading browser + the restart
        self.assertTrue(all(self.done(n) for n in range(1, 7)))
        self.assertRegex(out, r"6 ideas saved, 6 with full text, 0 left")
        self.assertRegex(out, r"Chrome restarted [1-9]")

    def test_a_chrome_that_always_stalls_gives_up_instead_of_looping(self):
        def stall(page, address):
            self.read.append(address)
            raise collector.Incomplete("Browser interrupted.")

        with patch.object(collector, "read_idea", stall), patch("time.sleep"):
            self.cli("pull", "Slack")
        self.assertLessEqual(len(self.opens), 12)
        self.assertLessEqual(len(self.read), 24)
        self.assertFalse(any(self.done(n) for n in range(1, 7)))

    def test_refused_is_not_something_the_restart_code_may_catch(self):
        self.assertTrue(issubclass(collector.Refused, collector.Incomplete))
        self.assertFalse(issubclass(collector.TimeUp, collector.Incomplete))


class FakePage:
    """Just enough of a Playwright page for read_idea. `states` are what the page's script returns in turn."""

    def __init__(self, status=200, states=(), address=None, redirect=None, ok=None):
        self.events = []
        self.status = status
        self.ok = (status is not None and 200 <= status < 300) if ok is None else ok
        self.states = list(states)
        self.url = address or ""
        self.redirect = redirect
        self.last = None

    def wait_for_timeout(self, ms):
        self.events.append(("wait", ms))
        time.sleep(0.001)

    def goto(self, address, **kw):
        self.events.append(("goto", address))
        self.url = self.redirect or address
        if self.status is None:
            return None
        return SimpleNamespace(status=self.status, ok=self.ok, url=self.url)

    def evaluate(self, script, *a):
        if "ideaExport.readIdea" in script:
            self.events.append(("read",))
            if len(self.states) > 1:
                return self.states.pop(0)
            return self.states[0] if self.states else None
        self.events.append(("parser",))
        return None


class ReadIdea(unittest.TestCase):
    """The idea reader on its own, with a fake page."""

    ADDRESS = url(1) + "/some-title"

    def setUp(self):
        self.enterContext(patch.object(collector, "SETTLE", 0))
        self.enterContext(patch.object(collector, "TIMEOUT", 0.6))
        collector._run.refused, collector._run.beat = "", 0.0
        self.addCleanup(setattr, collector._run, "refused", "")

    def idea(self, **kw):
        return {**page_card(1, "Slack"), **kw}

    def page(self, state, **kw):
        return FakePage(states=[state], address=self.ADDRESS, **kw)

    def test_returns_the_idea(self):
        page = self.page({"idea": self.idea(), "blocked": False})
        self.assertEqual(collector.read_idea(page, self.ADDRESS)["title"], "Idea 1")

    def test_waits_at_least_three_seconds_before_every_page(self):
        self.assertGreaterEqual(collector.DELAY, 3)
        with patch.object(collector, "DELAY", collector.__dict__["DELAY"]):
            page = self.page({"idea": self.idea(), "blocked": False})
            collector.read_idea(page, self.ADDRESS)
            collector.read_idea(page, self.ADDRESS)
        gotos = [i for i, e in enumerate(page.events) if e[0] == "goto"]
        self.assertEqual(len(gotos), 2)
        for i in gotos:
            self.assertEqual(page.events[i - 1][0], "wait", page.events[:i + 1])
            self.assertGreaterEqual(page.events[i - 1][1], 3000)

    def test_the_wait_comes_even_when_the_page_is_refused(self):
        page = self.page(None, status=429)
        with self.assertRaises(collector.Refused):
            collector.read_idea(page, self.ADDRESS)
        self.assertEqual(page.events[0], ("wait", collector.DELAY * 1000))

    def test_http_429_and_403_and_5xx_are_refusals(self):
        for status in (429, 403, 401, 500, 503):
            page = self.page({"idea": self.idea(), "blocked": False}, status=status)
            with self.assertRaises(collector.Refused, msg=status):
                collector.read_idea(page, self.ADDRESS)
            self.assertNotIn(("parser",), page.events)       # nothing was read from a refused page

    def test_no_answer_at_all_is_a_refusal(self):
        page = self.page(None, status=None)
        with self.assertRaises(collector.Refused):
            collector.read_idea(page, self.ADDRESS)

    def test_a_missing_idea_is_none_not_a_refusal(self):
        for status in (404, 410):
            self.assertIsNone(collector.read_idea(self.page(None, status=status), self.ADDRESS))

    def test_a_redirect_to_a_login_or_another_site_is_a_refusal(self):
        for target in ("https://ideas.salesforce.com/s/login/?startURL=x", "https://login.salesforce.com/",
                       "https://example.com/blocked"):
            page = self.page({"idea": None, "blocked": False}, redirect=target)
            with self.assertRaises(collector.Refused, msg=target):
                collector.read_idea(page, self.ADDRESS)

    def test_blocked_words_on_a_page_without_an_idea_are_a_refusal(self):
        page = self.page({"idea": None, "blocked": True})
        with self.assertRaises(collector.Refused):
            collector.read_idea(page, self.ADDRESS)

    def test_blocked_words_are_a_refusal_even_after_a_page_that_showed_nothing_first(self):
        page = FakePage(states=[{"idea": None, "blocked": False}, {"idea": None, "blocked": True}],
                        address=self.ADDRESS)
        with self.assertRaises(collector.Refused):
            collector.read_idea(page, self.ADDRESS)

    def test_an_idea_that_itself_says_too_many_requests_is_not_a_refusal(self):
        text = "Please fix the too many requests error. Try again later is what users see."
        page = self.page({"idea": self.idea(text=text), "blocked": False})
        self.assertEqual(collector.read_idea(page, self.ADDRESS)["text"], text)

    def test_the_page_scripts_blocked_check_only_looks_at_a_page_with_no_idea(self):
        # the idea text is in the page, so the words are read only when no idea was found
        self.assertRegex(collector.READ_IDEA, r"idea\s*\?\s*\"\"")
        self.assertIn("too many requests", collector.READ_IDEA)

    def test_a_page_that_never_shows_the_idea_is_incomplete_not_refused(self):
        page = self.page({"idea": None, "blocked": False})
        with self.assertRaises(collector.Incomplete) as ctx:
            collector.read_idea(page, self.ADDRESS)
        self.assertNotIsInstance(ctx.exception, collector.Refused)

    def test_another_idea_under_this_address_is_none(self):
        page = self.page({"idea": self.idea(url=url(2)), "blocked": False})
        self.assertIsNone(collector.read_idea(page, self.ADDRESS))

    def test_the_same_idea_with_an_18_or_15_character_id_is_accepted(self):
        short = url(1)[:-3]
        page = self.page({"idea": self.idea(url=short), "blocked": False})
        self.assertIsNotNone(collector.read_idea(page, self.ADDRESS))

    def test_a_page_that_reloads_itself_is_waited_for(self):
        page = FakePage(states=[None, {"idea": self.idea(), "blocked": False}], address=self.ADDRESS)
        self.assertIsNotNone(collector.read_idea(page, self.ADDRESS))
        self.assertGreaterEqual(page.events.count(("parser",)), 2)    # the reader was put on the new page

    def test_text_that_has_arrived_is_returned_at_once_without_the_settle_wait(self):
        with patch.object(collector, "SETTLE", 100), patch.object(collector, "TIMEOUT", 6):
            start = time.monotonic()
            collector.read_idea(self.page({"idea": self.idea(votes="10"), "blocked": False}), self.ADDRESS)
            self.assertLess(time.monotonic() - start, 5)

    def test_an_idea_with_no_text_waits_for_the_settle_time_and_is_then_returned(self):
        with patch.object(collector, "SETTLE", 0.3):
            start = time.monotonic()
            card = collector.read_idea(self.page({"idea": self.idea(text="", text_status=""), "blocked": False}),
                                       self.ADDRESS)
            self.assertGreaterEqual(time.monotonic() - start, 0.3)
            self.assertEqual(card["text"], "")

    def test_a_429_seen_by_the_page_stops_the_next_read(self):
        collector.note_refusal(SimpleNamespace(status=429, url="https://ideas.salesforce.com/s/sfsites/aura"))
        with self.assertRaises(collector.Refused):
            collector.alive()
        page = self.page({"idea": self.idea(), "blocked": False})
        with self.assertRaises(collector.Refused):
            collector.read_idea(page, self.ADDRESS)

    def test_a_429_from_another_host_is_not_ours(self):
        collector.note_refusal(SimpleNamespace(status=429, url="https://analytics.example.com/x"))
        collector.alive()

    def test_other_statuses_do_not_set_the_refusal(self):
        collector.note_refusal(SimpleNamespace(status=200, url="https://ideas.salesforce.com/s/x"))
        collector.note_refusal(SimpleNamespace(status=404, url="https://ideas.salesforce.com/s/x"))
        collector.alive()


class Watchdog(unittest.TestCase):
    def chrome(self):
        chrome = MagicMock()
        chrome.new_browser_cdp_session.return_value.send.return_value = {
            "processInfo": [{"type": "gpu", "id": 5}, {"type": "browser", "id": 4242}]}
        return chrome

    def test_a_silent_page_gets_its_chrome_ended(self):
        ended = []
        with patch.object(collector, "STALL", 0.4), patch.object(collector, "end_process", ended.append):
            collector._run.beat = time.monotonic()
            with collector.watchdog(self.chrome()):
                time.sleep(1.2)
        self.assertEqual(ended, [4242])

    def test_a_page_that_keeps_answering_is_left_alone(self):
        ended = []
        with patch.object(collector, "STALL", 0.4), patch.object(collector, "end_process", ended.append):
            with collector.watchdog(self.chrome()):
                end = time.monotonic() + 1.0
                while time.monotonic() < end:
                    collector.alive()
                    time.sleep(0.05)
        self.assertEqual(ended, [])

    def test_a_clean_exit_stops_the_watch_thread(self):
        before = __import__("threading").active_count()
        with patch.object(collector, "STALL", 0.4):
            with collector.watchdog(self.chrome()):
                pass
        self.assertEqual(__import__("threading").active_count(), before)


class NoPeopleNoComments(Case):
    """Step 4: save no poster names and no comments."""

    def test_extra_fields_on_a_page_card_are_not_saved(self):
        self.save(cut(1, "Slack"))
        card = page_card(1, "Slack") | {"author": "Jane Poster", "poster": "Jane Poster",
                                         "comments_text": "Jane said hello", "comment": "Jane said hello"}
        self.cards[url(1)] = card
        self.cli("pull", "Slack")
        with contextlib.closing(sqlite3.connect(self.db)) as conn:
            columns = [c[1] for c in conn.execute("PRAGMA table_info(ideas)")]
        self.assertTrue(set(ie.LIST_COLUMNS) <= set(columns))
        self.assertFalse({"author", "poster", "comments_text", "comment"} & set(columns))
        data = self.db.read_bytes()
        self.assertNotIn(b"Jane", data)
        for path in self.dir.rglob("*"):
            if path.is_file() and path != self.db:
                self.assertNotIn(b"Jane", path.read_bytes(), path)

    def test_the_idea_reader_reads_named_boxes_only(self):
        # extension/extract.js readIdea takes each value from its own class name, so a poster or comment box
        # is never read. Check the reader names no poster or comment box.
        import re
        source = (collector.EXTRACTOR).read_text(encoding="utf-8")
        body = source[source.index("function readIdea"):source.index("function toCsv")]
        code = "\n".join(l.split("//")[0] for l in body.splitlines())
        self.assertNotRegex(code, r"(?i)comment|author|poster|user-profile|chatter|feed")
        self.assertIn(".idx-record-detail-body", code)


class StatusCommand(Case):
    """Done when: The status command shows what is done and what is left in each category."""

    def setUp(self):
        super().setUp()
        self.save(full(1, "Slack"), cut(2, "Slack"), row(3, "Slack"),
                  full(4, "Service - Knowledge"), cut(5, "Service - Knowledge"), full(6, "Service - Cases"),
                  full(7, "Sales - Accounts"), row(8, ""), short_full(9, "Slack"), long_full(10, "Slack"))
        self.enterContext(patch.object(collector, "browser", side_effect=AssertionError("status opened Chrome")))
        self.before = self.db.read_bytes()

    def line(self, out, name):
        found = [l for l in out.splitlines() if l.startswith(name + " ") or l.startswith(name)]
        self.assertEqual(len(found), 1, (name, out))
        return found[0]

    def numbers(self, out, name):
        return [int(x.replace(",", "")) for x in self.line(out, name).split() if x.replace(",", "").isdigit()][:3]

    def test_each_category_shows_saved_full_and_left(self):
        code, out, _ = self.cli("status")
        self.assertEqual(code, 0)
        self.assertEqual(self.numbers(out, "Slack"), [5, 2, 3])  # page text and long full text count; short full does not
        self.assertEqual(self.numbers(out, "Service"), [3, 2, 1])
        self.assertEqual(self.numbers(out, "Sales"), [1, 1, 0])
        self.assertEqual(self.numbers(out, "(no category)"), [1, 0, 1])
        self.assertEqual(self.numbers(out, "Total"), [10, 5, 5])

    def test_a_category_shows_its_sub_categories(self):
        code, out, _ = self.cli("status", "Service")
        self.assertEqual(code, 0)
        self.assertEqual(self.numbers(out, "Service - Knowledge"), [2, 1, 1])
        self.assertEqual(self.numbers(out, "Service - Cases"), [1, 1, 0])
        self.assertNotIn("Slack", out)
        self.assertNotIn("Sales", out)

    def test_one_sub_category(self):
        code, out, _ = self.cli("status", "service - knowledge")
        self.assertEqual(code, 0)
        self.assertEqual(self.numbers(out, "Service - Knowledge"), [2, 1, 1])
        self.assertNotIn("Cases", out)

    def test_an_unknown_category_is_an_error_not_a_traceback(self):
        code, _, logs = self.cli("status", "Nothing Here")
        self.assertNotEqual(code, 0)
        self.assertIn("Nothing Here", logs)

    def test_status_is_offline_and_changes_nothing(self):
        self.cli("status")
        self.cli("status", "Service")
        self.assertEqual(self.db.read_bytes(), self.before)

    def test_status_only_takes_a_category(self):
        self.assertNotEqual(self.cli("status", "--restart")[0], 0)

    def test_status_follows_a_pull(self):
        self.cards[url(2)] = page_card(2, "Slack")
        self.cards[url(3)] = page_card(3, "Slack")
        self.cards[url(9)] = page_card(9, "Slack")
        with patch.object(collector, "browser", self.fake_browser):
            self.assertEqual(self.cli("pull", "Slack")[0], 0)
        _, out, _ = self.cli("status")
        self.assertEqual(self.numbers(out, "Slack"), [5, 5, 0])
        self.assertEqual(self.numbers(out, "Service"), [3, 2, 1])

    def test_status_counts_a_category_by_what_is_saved_not_by_a_guess(self):
        # text without a status is not "full"
        self.save(row(1, "Slack", "some text but no status", ""))
        _, out, _ = self.cli("status")
        self.assertEqual(self.numbers(out, "Slack"), [1, 0, 1])


class WholeTextRule(Case):
    """Rule of 2026-12-21: a text is whole only as "full page", or as "full" and longer than 203 characters."""

    def test_the_rule_itself(self):
        self.assertEqual(ie.PAGE, "full page")
        self.assertTrue(ie.whole_text("short", "full page"))
        self.assertTrue(ie.whole_text("x " * 150, "full"))
        self.assertFalse(ie.whole_text("short", "full"))
        self.assertFalse(ie.whole_text("x " * 150, "cut off"))
        self.assertFalse(ie.whole_text("x " * 150, ""))
        # the border: 203 characters is what a list can show, 204 is longer than any list
        self.assertFalse(ie.whole_text("a" * 203, "full"))
        self.assertTrue(ie.whole_text("a" * 204, "full"))

    def test_pull_opens_short_full_texts_but_not_whole_ones(self):
        self.save(short_full(1, "Slack"), long_full(2, "Slack"), full(3, "Slack"), cut(4, "Slack"), row(5, "Slack"))
        for n in (1, 4, 5):
            self.cards[url(n)] = page_card(n, "Slack")
        code, out, _ = self.cli("pull", "Slack")
        self.assertEqual(code, 0)
        self.assertEqual(sorted(self.read), sorted(url(n) for n in (1, 4, 5)))
        self.assertRegex(out, r"5 ideas saved, 5 with full text, 0 left")

    def test_a_pulled_idea_ends_as_full_page_and_its_page_text_replaces_the_list_text(self):
        self.save(short_full(1, "Slack"))
        self.cards[url(1)] = page_card(1, "Slack", "First paragraph. Last paragraph of idea 1")
        self.cli("pull", "Slack")
        saved = self.saved()[ie.idea_key(url(1))]
        self.assertEqual(saved["text_status"], "full page")
        self.assertEqual(saved["text"], "First paragraph. Last paragraph of idea 1")

    def test_an_empty_page_marks_a_textless_idea_full_page(self):
        self.save(row(1, "Slack"))
        self.cards[url(1)] = page_card(1, "Slack", "")
        self.cli("pull", "Slack")
        self.assertEqual(self.saved()[ie.idea_key(url(1))]["text_status"], "full page")

    def test_a_list_text_never_replaces_a_whole_text(self):
        whole = full(1, "Slack")
        for text, status in (("Whole text of idea 1...", "cut off"), ("Last paragraph", "full"),
                             ("Totally different list words", "full"), ("Totally different list words", ""),
                             ("Whole text of idea 1", "full"), ("A " * 200, "cut off")):
            rows, _, _ = ie.merge_rows([dict(whole)], [{**whole, "text": text, "text_status": status}])
            self.assertEqual(rows[0]["text"], "Whole text of idea 1", (text, status))
            self.assertEqual(rows[0]["text_status"], "full page", (text, status))

    def test_a_list_text_never_replaces_a_long_full_text(self):
        old = long_full(1, "Slack")
        rows, _, _ = ie.merge_rows([dict(old)], [{**old, "text": "Short snippet...", "text_status": "cut off"}])
        self.assertEqual(rows[0]["text"], old["text"])
        rows, _, _ = ie.merge_rows([dict(old)], [{**old, "text": "Last paragraph", "text_status": "full"}])
        self.assertEqual(rows[0]["text"], old["text"])

    def test_a_page_text_replaces_a_list_text(self):
        old = short_full(1, "Slack")
        rows, _, _ = ie.merge_rows([dict(old)], [{**old, "text": "All of it. Last paragraph of idea 1",
                                                    "text_status": "full page"}])
        self.assertEqual(rows[0]["text_status"], "full page")
        self.assertEqual(rows[0]["text"], "All of it. Last paragraph of idea 1")

    def test_a_pulled_idea_survives_a_later_list_refresh_and_is_not_opened_again(self):
        self.save(cut(1, "Slack"))
        self.cards[url(1)] = page_card(1, "Slack")
        self.cli("pull", "Slack")
        self.read.clear()
        # the list reader now brings the short list text back: --restart reads the list again
        self.lists["Slack"] = [{**page_card(1, "Slack", "Whole te..."), "text_status": "cut off"}]
        self.cli("pull", "Slack", "--restart")
        self.assertEqual(self.read, [])
        self.assertEqual(self.saved()[ie.idea_key(url(1))]["text_status"], "full page")
        self.assertIn("zebra1", self.saved()[ie.idea_key(url(1))]["text"])

    def test_status_counts_a_short_full_text_as_left(self):
        self.save(short_full(1, "Slack"), full(2, "Slack"))
        _, out, _ = self.cli("status")
        line = [l for l in out.splitlines() if l.startswith("Slack")][0]
        self.assertEqual([int(x) for x in line.split() if x.isdigit()][:3], [2, 1, 1])


if __name__ == "__main__":
    unittest.main()
