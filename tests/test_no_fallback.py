# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Unit tests for issue #80: in search mode Stack Exchange and Reddit never fall back to the config
defaults (salesforce, the three Salesforce subreddits). When nothing picks a site or a subreddit the
source is skipped with a header note, shown as `skipped` in per_source, not cached, and left out of the
trend. Sweep mode keeps the defaults. No network: collectors are mocked and the store is in memory.
"""

import copy
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import requests

import collect_hn
import collect_reddit
import collect_se
import common
import ppf
from store import Store

CFG = common.load_config()
SINCE = datetime(2024, 12, 1, tzinfo=timezone.utc)
SE_SKIP = ("stackexchange skipped: no word in stackexchange.sites matched the question; "
           "pass --site <name> to ask it.")


def se_site(cfg, query, **options):
    """The site collect_se.search asks, or None when it skipped (no request sent)."""
    with mock.patch.object(collect_se, "fetch_items", return_value=[]) as fi:
        try:
            collect_se.search(object(), cfg, query, SINCE, info=[], **options)
        except common.SourceSkipped as e:
            fi.assert_not_called()
            return None, str(e)
    return fi.call_args.args[4], ""


class StackExchangeNoFallback(unittest.TestCase):
    def test_sourdough_widget_skips_with_the_note(self):
        site, note = se_site(CFG, "sourdough widget")
        self.assertIsNone(site)
        self.assertEqual(note, SE_SKIP)

    def test_site_option_asks_that_site(self):
        self.assertEqual(se_site(CFG, "sourdough widget", site="cooking")[0], "cooking")

    def test_salesforce_question_still_asks_salesforce_through_the_map(self):
        self.assertEqual(se_site(CFG, "salesforce flow error")[0], "salesforce")

    def test_made_up_config_is_topic_neutral(self):
        cfg = copy.deepcopy(CFG)
        cfg["stackexchange"]["sites"] = {"widgetco": "widgetco"}
        self.assertEqual(se_site(cfg, "widgetco export")[0], "widgetco")
        self.assertIsNone(se_site(cfg, "gizmo export")[0])


class RedditNoFallback(unittest.TestCase):
    def run_rd(self, query, **options):
        with mock.patch.object(collect_reddit, "name_search_subreddits", return_value=[]) as ns, \
             mock.patch.object(collect_reddit, "fetch_posts", return_value=[]) as fp, \
             mock.patch.object(collect_reddit.time, "sleep"):
            try:
                collect_reddit.search(object(), CFG, query, SINCE, info=[], notes=[], **options)
            except common.SourceSkipped as e:
                return ns, fp, str(e)
        return ns, fp, ""

    def test_nothing_found_skips_and_sends_no_posts_request(self):
        ns, fp, note = self.run_rd("gizmo widget")
        ns.assert_called_once()
        fp.assert_not_called()
        self.assertTrue(note.startswith("reddit skipped: no topic in config.yaml matched and "), note)
        self.assertIn("pass --subreddits <names> to ask it", note)
        for sub in CFG["reddit"]["subreddits"]:
            self.assertNotIn(sub, note)

    def test_subreddits_option_runs(self):
        ns, fp, note = self.run_rd("gizmo widget", subreddits=["gizmos"])
        self.assertEqual(note, "")
        ns.assert_not_called()
        self.assertEqual(fp.call_args.args[4], ["gizmos"])


class SweepKeepsTheDefaults(unittest.TestCase):
    def test_reddit_sweep_uses_reddit_subreddits(self):
        cfg = copy.deepcopy(CFG)
        cfg["keywords"] = ["export"]
        with mock.patch.object(collect_reddit, "load_config", return_value=cfg), \
             mock.patch.object(collect_reddit, "setup_logging"), \
             mock.patch.object(collect_reddit, "fetch_posts", return_value=[]) as fp, \
             mock.patch.object(collect_reddit, "write_jsonl", return_value=0), \
             mock.patch.object(collect_reddit.time, "sleep"):
            collect_reddit.main([])
        self.assertEqual(fp.call_args.args[4], cfg["reddit"]["subreddits"])

    def test_stackexchange_sweep_uses_stackexchange_site(self):
        with mock.patch.object(collect_se, "load_config", return_value=copy.deepcopy(CFG)), \
             mock.patch.object(collect_se, "load_env"), mock.patch.object(collect_se, "setup_logging"), \
             mock.patch.object(collect_se, "fetch_items", return_value=[]) as fi, \
             mock.patch.object(collect_se, "write_jsonl", return_value=0), \
             mock.patch.object(collect_se.time, "sleep"):
            collect_se.main([])
        self.assertEqual(fi.call_args.args[4], CFG["stackexchange"]["site"])


class PpfReportsSkipsAndTrend(unittest.TestCase):
    """hn answers with 0, se is skipped (no site), gd is skipped (no token), rd fails, ie is skipped by the
    IdeaExchange gate: only hackernews has a trend line."""

    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        with mock.patch.object(common, "load_env"), \
             mock.patch.dict("os.environ", {"GITHUB_TOKEN": ""}), \
             mock.patch.object(collect_hn, "search", return_value=[]), \
             mock.patch.object(collect_reddit, "search", side_effect=requests.HTTPError("HTTP 500")), \
             mock.patch.object(collect_se, "fetch_items") as self.fi:
            self.result = ppf.run_search(CFG, "sourdough widget", ["hn", "se", "gd", "rd"], "24m", True, 10, None,
                                         None, store=self.store, trend=True, skipped=["ie"])
        self.meta = self.result["meta"]

    def test_skipped_sources_show_as_skipped_not_failed(self):
        ps = self.meta["per_source"]
        self.assertEqual(ps["stackexchange"], {"records": 0, "from_cache": False, "skipped": True, "note": SE_SKIP})
        self.assertTrue(ps["github_discussions"]["skipped"])
        self.assertTrue(ps["ideaexchange"]["skipped"])
        self.assertIn("error", ps["reddit"])
        self.fi.assert_not_called()
        self.assertIn(SE_SKIP.rstrip("."), ppf.source_line(self.meta))
        self.assertIn(SE_SKIP, self.meta["note"])
        # A skipped source brought no content, so no credit line (the Stack Exchange CC BY-SA line).
        self.assertNotIn(collect_se.ATTRIBUTION, self.meta["attribution"])

    def test_skip_is_not_cached(self):
        now = datetime.now(timezone.utc) + timedelta(minutes=1)
        scope = ppf.search_scope(CFG, "24m", None, None)
        self.assertIsNone(self.store.cached("sourdough widget", "stackexchange", scope, 24, now))
        self.assertEqual(self.store.cached("sourdough widget", "hackernews", scope, 24, now), [])

    def test_trend_has_only_the_source_that_answered_with_its_zero_line(self):
        self.assertEqual(list(self.meta["trend"]), ["hackernews"])
        self.assertEqual(list(self.meta["trend_outside"]), ["hackernews"])
        self.assertTrue(self.meta["trend"]["hackernews"])
        self.assertEqual(set(self.meta["trend"]["hackernews"].values()), {0})
        lines = ppf.trend_lines(self.meta)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("hackernews: "))


if __name__ == "__main__":
    unittest.main()
