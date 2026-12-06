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
    def test_zero_titles_retries_title_and_text_at_the_lower_floor(self):
        s, info = FakeAlgolia(0, 3), []
        recs = collect_hn.search(s, cfg(), "design dashboard ai", SINCE, info=info, notes=[])
        self.assertEqual(len(recs), 3)
        self.assertEqual(len(s.calls), 2)
        self.assertEqual(s.calls[0]["restrictSearchableAttributes"], "title")
        self.assertIn("points>10,", s.calls[0]["numericFilters"])
        self.assertNotIn("restrictSearchableAttributes", s.calls[1])
        self.assertIn("points>2,", s.calls[1]["numericFilters"])
        self.assertEqual(info, ["hackernews found 0 titles; searched title and text (points > 2) and found 3."])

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

    def test_retry_off_without_the_config_line(self):
        c = cfg()
        del c["hacker_news"]["retry_more_than_points"]
        s = FakeAlgolia(0, 3)
        self.assertEqual(collect_hn.search(s, c, "x", SINCE), [])
        self.assertEqual(len(s.calls), 1)

    def test_retry_that_finds_nothing_still_says_so(self):
        info = []
        collect_hn.search(FakeAlgolia(0, 0), cfg(), "x", SINCE, info=info, notes=[])
        self.assertEqual(info, ["hackernews found 0 titles; searched title and text (points > 2) and found 0."])

    def test_header_and_json_note_through_ppf(self):
        with tempfile.TemporaryDirectory() as d:
            store = Store(str(Path(d) / "e.db"))
            try:
                result = ppf.run_search(cfg(), "design dashboard ai", ["hn"], "24m", True, 30, None, None,
                                        store=store, session=FakeAlgolia(0, 3))
            finally:
                store.close()
        line = "hackernews found 0 titles; searched title and text (points > 2) and found 3."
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

    def test_plain_and_title_only_scopes_differ(self):
        c = cfg()
        self.assertNotEqual(ppf.search_scope(c, "24m", None, None), ppf.search_scope(c, "24m", None, True))
        self.assertIn("|hn_retry=2|", ppf.search_scope(c, "24m", None, None))
        self.assertIn("|hn_retry=off|", ppf.search_scope(c, "24m", None, True))
        self.assertIn("|hn_retry=off|", ppf.search_scope(c, "24m", None, False))

    def test_bad_floor_values_are_refused(self):
        for bad in (False, "off", -1, 2.5):
            with self.subTest(bad=bad):
                c = cfg()
                c["hacker_news"]["retry_more_than_points"] = bad
                with self.assertRaises(ValueError) as cm:
                    collect_hn.search(FakeAlgolia(0, 3), c, "x", SINCE)
                self.assertIn("retry_more_than_points", str(cm.exception))


class RedditTopicTests(unittest.TestCase):
    def test_new_topic_entries(self):
        topics = load_config()["reddit"]["topics"]
        self.assertEqual(topics["chrome extension"], ["chrome_extensions", "chrome"])
        self.assertEqual(topics["dashboard"], ["PowerBI", "tableau"])
        self.assertEqual(topics["design"], ["UXDesign", "userexperience", "web_design"])
        self.assertEqual(topics["ui"], ["UI_Design", "UXDesign"])

    def test_chrome_extension_question_uses_the_topic_map(self):
        # The topic map answers before any name-search request, so no session is needed.
        subs, info, requested = collect_reddit.choose_subreddits(None, load_config(), "chrome extension paid")
        self.assertEqual(subs, ["chrome_extensions", "chrome"])
        self.assertIn("topic map", info)
        self.assertFalse(requested)

    def test_design_dashboard_question_unions_both_entries(self):
        subs, _ = collect_reddit.topic_subreddits(load_config(), "design dashboard ai")
        self.assertEqual(set(subs), {"UXDesign", "userexperience", "web_design", "PowerBI", "tableau"})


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
