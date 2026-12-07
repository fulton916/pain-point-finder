# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Unit tests for issue #72 (fewer empty results): the Hacker News title+text retry, the Reddit topic-map
entries for extensions, dashboards and design, and the error for an unknown source name in a scoring table.
No network: the Algolia API is a fake session."""

import copy
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import requests

import collect_hn
import collect_reddit
import merge_and_score
import ppf
from common import load_config
from store import Store

SINCE = datetime(2024, 12, 6, tzinfo=timezone.utc)


def hit(i: int) -> dict:
    return {"objectID": str(9000 + i), "title": f"Story {i} about dashboards", "points": 5 + i,
            "num_comments": i, "created_at": "2026-03-01T00:00:00Z", "url": "", "story_text": ""}


class FakeResponse:
    status_code = 200
    headers: dict = {}
    text = ""
    reason = "OK"

    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data

    def raise_for_status(self):
        pass


class FakeAlgolia:
    """Title-only requests get `title_hits` stories, title+text requests get `text_hits`."""

    def __init__(self, title_hits: int, text_hits: int):
        self.title_hits, self.text_hits = title_hits, text_hits
        self.calls: list[dict] = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(dict(params))
        n = self.title_hits if params.get("restrictSearchableAttributes") == "title" else self.text_hits
        return FakeResponse({"hits": [hit(i) for i in range(n)], "nbPages": 1})


def cfg():
    c = copy.deepcopy(load_config())
    c["hacker_news"]["delay_seconds"] = 0
    return c


class HnRetryTests(unittest.TestCase):
    def test_zero_titles_retries_title_and_text_at_the_same_floor(self):
        s, info = FakeAlgolia(0, 3), []
        recs = collect_hn.search(s, cfg(), "design dashboard ai", SINCE, info=info, notes=[])
        self.assertEqual(len(recs), 3)
        self.assertEqual(len(s.calls), 2)
        self.assertEqual(s.calls[0]["restrictSearchableAttributes"], "title")
        self.assertIn("points>10,", s.calls[0]["numericFilters"])
        self.assertEqual(s.calls[1]["restrictSearchableAttributes"], "title,story_text")
        self.assertIn("points>10,", s.calls[1]["numericFilters"])
        self.assertEqual(info, ["hackernews found 0 titles; searched title and text (points > 10) and found 3."])

    def test_no_retry_when_titles_found(self):
        s, info = FakeAlgolia(2, 3), []
        recs = collect_hn.search(s, cfg(), "x", SINCE, info=info, notes=[])
        self.assertEqual((len(recs), len(s.calls), info), (2, 1, []))

    def test_no_retry_with_no_title_only(self):
        s, info = FakeAlgolia(0, 0), []
        recs = collect_hn.search(s, cfg(), "x", SINCE, info=info, notes=[], title_only=False)
        self.assertEqual((len(recs), len(s.calls), info), (0, 1, []))
        self.assertIn("points>10,", s.calls[0]["numericFilters"])

    def test_no_retry_with_explicit_title_only(self):
        s, info = FakeAlgolia(0, 3), []
        recs = collect_hn.search(s, cfg(), "x", SINCE, info=info, notes=[], title_only=True)
        self.assertEqual((len(recs), len(s.calls), info), (0, 1, []))

    def test_retry_that_finds_nothing_still_says_so(self):
        info = []
        collect_hn.search(FakeAlgolia(0, 0), cfg(), "x", SINCE, info=info, notes=[])
        self.assertEqual(info, ["hackernews found 0 titles; searched title and text (points > 10) and found 0."])

    def test_header_and_json_note_through_ppf(self):
        with tempfile.TemporaryDirectory() as d:
            store = Store(str(Path(d) / "e.db"))
            try:
                result = ppf.run_search(cfg(), "design dashboard ai", ["hn"], "24m", True, 30, None, None,
                                        store=store, session=FakeAlgolia(0, 3))
            finally:
                store.close()
        line = "hackernews found 0 titles; searched title and text (points > 10) and found 3."
        self.assertEqual(len(result["rows"]), 3)
        self.assertIn(line, result["meta"]["note"])
        self.assertIn(line, ppf.format_md(result))
        self.assertIn(line, ppf.format_compact(result))


class HnRetryCacheTests(unittest.TestCase):
    """Review of PR #73: a retried answer is not cached (the cache cannot replay its header sentence), and
    a plain search and --title-only never share a cache entry."""

    def run_twice(self, title_only=None):
        with tempfile.TemporaryDirectory() as d:
            store = Store(str(Path(d) / "e.db"))
            try:
                out = []
                for _ in range(2):
                    s = FakeAlgolia(0, 3)
                    r = ppf.run_search(cfg(), "q", ["hn"], "24m", False, 30, None, title_only, store=store, session=s)
                    out.append((r, s))
                return out
            finally:
                store.close()

    def test_retried_answer_is_asked_again_with_its_note(self):
        (first, s1), (second, s2) = self.run_twice()
        self.assertEqual(len(s1.calls), 2)
        self.assertEqual(len(s2.calls), 2)  # not served from the cache
        self.assertIn("searched title and text", second["meta"]["note"])

    def test_retried_run_is_in_history(self):
        with tempfile.TemporaryDirectory() as d:
            store = Store(str(Path(d) / "e.db"))
            try:
                ppf.run_search(cfg(), "q", ["hn"], "24m", False, 30, None, None, store=store, session=FakeAlgolia(0, 3))
                runs = store.history()
            finally:
                store.close()
        self.assertEqual([(r["query"], r["sources"], r["records"]) for r in runs], [("q", ["hackernews"], 3)])

    def test_newest_uncacheable_run_is_not_replaced_by_an_older_one(self):
        from datetime import timedelta
        store = Store(":memory:")
        try:
            rec = collect_hn.hits_to_records([hit(1)], "2026-12-06T09:00:00+00:00")
            store.upsert(rec)
            t = datetime(2026, 12, 6, 9, tzinfo=timezone.utc)
            store.log_query("q", "hackernews", "s", t.isoformat(), rec)
            self.assertEqual(len(store.cached("q", "hackernews", "s", 24, t + timedelta(hours=1))), 1)
            store.log_query("q", "hackernews", "s", (t + timedelta(hours=1)).isoformat(), rec, cacheable=False)
            self.assertIsNone(store.cached("q", "hackernews", "s", 24, t + timedelta(hours=2)))
        finally:
            store.close()

    def test_failed_retry_keeps_the_empty_answer_and_says_so(self):
        info, notes = [], []
        # fetch_hits is replaced so get_json's real backoff does not slow the test down.
        with mock.patch.object(collect_hn, "fetch_hits", side_effect=[[], requests.HTTPError("503 Server Error")]):
            recs = collect_hn.search(FakeAlgolia(0, 3), cfg(), "x", SINCE, info=info, notes=notes)
        self.assertEqual((recs, info), ([], []))
        self.assertEqual(len(notes), 1)
        self.assertIn("title and text retry failed", notes[0])

    def test_plain_and_title_only_scopes_differ(self):
        c = cfg()
        self.assertNotEqual(ppf.search_scope(c, "24m", None, None), ppf.search_scope(c, "24m", None, True))
        self.assertIn("|hn_retry=on|", ppf.search_scope(c, "24m", None, None))
        self.assertIn("|hn_retry=off|", ppf.search_scope(c, "24m", None, True))
        self.assertIn("|hn_retry=off|", ppf.search_scope(c, "24m", None, False))


class RedditTopicTests(unittest.TestCase):
    def test_new_topic_entries(self):
        topics = load_config()["reddit"]["topics"]
        self.assertEqual(topics["chrome extension"], ["chrome", "browsers", "chrome_extensions"])
        self.assertEqual(topics["dashboard"], ["PowerBI", "tableau"])
        self.assertEqual(topics["design"], ["UXDesign", "userexperience", "web_design"])
        self.assertEqual(topics["ui"], ["UI_Design", "UXDesign"])

    def test_chrome_extension_question_uses_the_topic_map(self):
        # The topic map answers before any name-search request, so no session is needed.
        subs, info, requested = collect_reddit.choose_subreddits(None, load_config(), "chrome extension paid")
        self.assertEqual(subs, ["chrome", "browsers", "chrome_extensions"])
        self.assertIn("topic map", info)
        self.assertFalse(requested)

    def test_design_dashboard_question_unions_both_entries(self):
        subs, _ = collect_reddit.topic_subreddits(load_config(), "design dashboard ai")
        self.assertEqual(set(subs), {"UXDesign", "userexperience", "web_design", "PowerBI", "tableau"})

    # Generic keys (reddit.generic_topics) count only when no other key matched (Sean, 2026-12-06).
    def test_salesforce_question_drops_the_generic_keys(self):
        subs, matched = collect_reddit.topic_subreddits(load_config(), "salesforce dashboard refresh")
        self.assertEqual(subs, ["salesforce", "SalesforceDeveloper", "salesforceadmin"])
        self.assertEqual(matched, ["salesforce"])

    def test_other_topic_drops_the_generic_keys_too(self):
        subs, matched = collect_reddit.topic_subreddits(load_config(), "running dashboard app")
        self.assertEqual(subs, ["running", "RunningShoeGeeks"])
        self.assertEqual(matched, ["running"])

    def test_chrome_extension_beats_ui(self):
        subs, _ = collect_reddit.topic_subreddits(load_config(), "chrome extension ui")
        self.assertEqual(subs, ["chrome", "browsers", "chrome_extensions"])

    def test_generic_keys_alone_still_match(self):
        subs, matched = collect_reddit.topic_subreddits(load_config(), "dashboard ui")
        self.assertEqual(matched, ["dashboard", "ui"])
        self.assertEqual(subs, ["PowerBI", "tableau", "UI_Design", "UXDesign"])

    def test_generic_list_must_name_topic_keys(self):
        c = copy.deepcopy(load_config())
        c["reddit"]["generic_topics"] = ["dashbord"]
        with self.assertRaises(ValueError) as cm:
            collect_reddit.topic_subreddits(c, "x")
        self.assertIn("dashbord", str(cm.exception))

    def test_generic_list_typo_stops_the_search_before_any_request(self):
        c = cfg()
        c["reddit"]["generic_topics"] = ["dashbord"]
        s = FakeAlgolia(1, 1)
        with self.assertRaises(SystemExit) as cm:
            ppf.run_search(c, "x", ["hn"], "24m", True, 30, None, None, session=s)
        self.assertIn("dashbord", str(cm.exception))
        self.assertEqual(s.calls, [])

    def test_no_generic_list_means_every_key_counts(self):
        c = copy.deepcopy(load_config())
        del c["reddit"]["generic_topics"]
        subs, _ = collect_reddit.topic_subreddits(c, "salesforce dashboard refresh")
        self.assertIn("PowerBI", subs)


class SourceNameTests(unittest.TestCase):
    def test_todays_config_passes(self):
        merge_and_score.validate_scoring(load_config()["scoring"], ppf.source_names())

    def test_misspelled_name_stops_with_its_name(self):
        for key, value in (("source_thresholds", {"moderate": 1, "strong": 2}),
                           ("comment_thresholds", {"moderate": 1, "strong": 2}),
                           ("label_caps", "Moderate")):
            with self.subTest(key=key):
                scoring = copy.deepcopy(load_config()["scoring"])
                scoring.setdefault(key, {})["redit"] = value
                with self.assertRaises(SystemExit) as cm:
                    merge_and_score.validate_scoring(scoring, ppf.source_names())
                self.assertIn("redit", str(cm.exception))
                self.assertIn(key, str(cm.exception))

    def test_strong_without_activity_checked_too(self):
        scoring = dict(load_config()["scoring"], strong_without_activity=["ideaexchange", "idaexchange"])
        with self.assertRaises(SystemExit) as cm:
            merge_and_score.validate_scoring(scoring, ppf.source_names())
        self.assertIn("idaexchange", str(cm.exception))

    def test_ppf_search_stops_before_any_request(self):
        c = cfg()
        c["scoring"]["label_caps"]["redit"] = "Moderate"
        s = FakeAlgolia(1, 1)
        with self.assertRaises(SystemExit) as cm:
            ppf.run_search(c, "x", ["hn"], "24m", True, 30, None, None, session=s)
        self.assertIn("redit", str(cm.exception))
        self.assertEqual(s.calls, [])

    def test_without_known_names_made_up_names_still_work(self):
        merge_and_score.validate_scoring({"label_caps": {"a": "Moderate"}})

    def test_swapped_module_does_not_hide_real_names(self):
        fake = mock.Mock(SOURCE="fake_source")
        with mock.patch.dict(ppf.SOURCES, {"hn": fake}):
            names = ppf.source_names()
        self.assertIn("hackernews", names)
        self.assertIn("fake_source", names)


if __name__ == "__main__":
    unittest.main()
