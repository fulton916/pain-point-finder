# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #72 (fewer empty results), one class per offline "Done when" line.
Written by the tester agent from the issue text, not from the implementation. No network: every HTTP call
goes to a fake session (requests.Session.get is patched for the ppf.main path)."""

import contextlib
import copy
import io
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import collect_reddit
import common
import merge_and_score
import ppf
import requests
from common import load_config

ROOT = Path(__file__).resolve().parent.parent
HN_ENDPOINT = "hn.algolia.com"
ARCHIVE_POSTS = "arctic-shift.photon-reddit.com/api/posts/search"
ARCHIVE_SUBS = "arctic-shift.photon-reddit.com/api/subreddits/search"


def hn_hit(i: int) -> dict:
    return {"objectID": str(72000 + i), "title": f"Acceptance story {i}", "points": 4 + i,
            "num_comments": i, "created_at": "2026-06-01T00:00:00Z", "url": "", "story_text": "some text"}


class Resp:
    status_code = 200
    headers: dict = {}
    reason = "OK"

    def __init__(self, data):
        self._data = data
        self.text = json.dumps(data)

    def json(self):
        return self._data

    def raise_for_status(self):
        pass


class FakeWeb:
    """Answers by URL. HN: `title_n` stories when the request is title-only, `text_n` when it is title+text.
    The Arctic Shift archive: no posts. Any other host is a test failure (a live call)."""

    def __init__(self, title_n: int = 0, text_n: int = 3):
        self.title_n, self.text_n = title_n, text_n
        self.calls: list[tuple[str, dict]] = []

    def get(self, url, params=None, headers=None, timeout=None, **kw):
        params = dict(params or {})
        self.calls.append((url, params))
        if HN_ENDPOINT in url:
            n = self.title_n if params.get("restrictSearchableAttributes") == "title" else self.text_n
            return Resp({"hits": [hn_hit(i) for i in range(n)], "nbPages": 1})
        if ARCHIVE_POSTS in url:
            return Resp({"data": []})
        raise AssertionError(f"unexpected request to {url}")

    def hn_calls(self):
        return [p for u, p in self.calls if HN_ENDPOINT in u]


def make_cfg(store_path: str | None = None) -> dict:
    c = copy.deepcopy(load_config())
    c["hacker_news"]["delay_seconds"] = 0
    c["reddit"]["delay_seconds"] = 0
    if store_path:
        c["paths"]["store"] = store_path
    return c


def run_main(argv: list[str], web: FakeWeb) -> tuple[int, str]:
    """ppf.main with a temp store, the fake web behind every requests.Session, and stdout captured."""
    with tempfile.TemporaryDirectory() as d:
        cfg = make_cfg(str(Path(d) / "evidence.db"))
        out = io.StringIO()

        def fake_get(self, url, params=None, headers=None, timeout=None, **kw):
            return web.get(url, params=params, headers=headers, timeout=timeout)

        with mock.patch.object(common, "load_config", return_value=cfg), \
                mock.patch.object(requests.Session, "get", fake_get), \
                mock.patch.object(collect_reddit.time, "sleep"), \
                contextlib.redirect_stdout(out):
            rc = ppf.main(argv)
        return rc, out.getvalue()


# Sean's ruling 2026-12-06 (relayed by the coordinator): the retry keeps the normal floor of 10, not 2.
RETRY_RE = re.compile(r"hackernews found 0 titles; searched title and text \(points > 10\) and found (\d+)")


class DoneWhenFakeHnRetryGivesThreeRows(unittest.TestCase):
    """A test with a fake HN API that returns 0 for title-only and 3 for title+text gives 3 rows, and the
    header and JSON meta.note say a title+text retry ran, with its floor."""

    def test_title_only_zero_text_three_gives_three_rows_header_and_meta_note(self):
        web = FakeWeb(title_n=0, text_n=3)
        rc, out = run_main(["search", "design dashboard ai", "--sources", "hn", "--since", "24m",
                            "--refresh", "--format", "json"], web)
        self.assertEqual(rc, 0)
        result = json.loads(out)
        self.assertEqual(len(result["rows"]), 3)
        m = RETRY_RE.search(result["meta"]["note"])
        self.assertIsNotNone(m, result["meta"]["note"])
        self.assertEqual(m.group(1), "3")
        # The second request really was title+text at the retry floor; the first title-only at the normal floor.
        calls = web.hn_calls()
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0].get("restrictSearchableAttributes"), "title")
        self.assertIn("points>10", calls[0]["numericFilters"])
        # Review of PR #73: the retry matches title and story text only, not Algolia's url and author fields.
        self.assertEqual(calls[1].get("restrictSearchableAttributes"), "title,story_text")
        self.assertIn("points>10", calls[1]["numericFilters"])

    def test_md_and_compact_headers_carry_the_retry_line(self):
        for fmt in ("md", "compact"):
            with self.subTest(fmt=fmt):
                rc, out = run_main(["search", "design dashboard ai", "--sources", "hn", "--refresh",
                                    "--format", fmt], FakeWeb(0, 3))
                self.assertEqual(rc, 0)
                header = out.split("Acceptance story", 1)[0] if fmt == "md" else out
                m = RETRY_RE.search(header)
                self.assertIsNotNone(m, out[:600])
                self.assertEqual(m.group(1), "3")

    def test_retry_floor_is_the_normal_floor(self):
        self.assertNotIn("retry_more_than_points", load_config()["hacker_news"])
        self.assertEqual(load_config()["hacker_news"]["search_more_than_points"], 10)


class DoneWhenNoRetryWhenRowsOrNoTitleOnly(unittest.TestCase):
    """There is no retry when the first search returns rows, and none with --no-title-only."""

    def test_no_retry_when_first_search_returns_rows(self):
        web = FakeWeb(title_n=2, text_n=5)
        rc, out = run_main(["search", "design dashboard ai", "--sources", "hn", "--refresh", "--format", "json"], web)
        self.assertEqual(rc, 0)
        result = json.loads(out)
        self.assertEqual(len(result["rows"]), 2)
        self.assertEqual(len(web.hn_calls()), 1)
        self.assertNotIn("searched title and text", result["meta"]["note"])

    def test_no_retry_with_no_title_only(self):
        web = FakeWeb(title_n=4, text_n=0)  # title+text answers 0, so a retry would find nothing new
        rc, out = run_main(["search", "design dashboard ai", "--sources", "hn", "--refresh", "--no-title-only",
                            "--format", "json"], web)
        result = json.loads(out)
        calls = web.hn_calls()
        self.assertEqual(len(calls), 1)
        self.assertNotIn("restrictSearchableAttributes", calls[0])
        # --no-title-only keeps the normal floor, not the retry floor.
        self.assertIn("points>10", calls[0]["numericFilters"])
        self.assertEqual(result["rows"], [])
        self.assertNotIn("searched title and text", result["meta"]["note"])

    def test_default_title_only_keeps_normal_floor_on_first_request(self):
        web = FakeWeb(title_n=1, text_n=0)
        run_main(["search", "x y", "--sources", "hn", "--refresh", "--format", "json"], web)
        self.assertIn("points>10", web.hn_calls()[0]["numericFilters"])


class DoneWhenChromeExtensionUsesTopicMap(unittest.TestCase):
    """[live, offline variant] "chrome extension paid" --sources rd names the new subreddits in the header and
    says the topic map chose them."""

    def test_new_topic_entries_exist(self):
        topics = {k.lower(): v for k, v in load_config()["reddit"]["topics"].items()}
        for key in ("chrome extension", "dashboard", "design", "ui"):
            self.assertIn(key, topics)
            self.assertTrue(topics[key], key)
            for sub in topics[key]:
                self.assertIsInstance(sub, str)

    def test_subscriber_counts_recorded_with_date(self):
        text = (ROOT / "config.yaml").read_text(encoding="utf-8")
        topics = load_config()["reddit"]["topics"]
        new_subs = {s for k in ("chrome extension", "dashboard", "design", "ui") for s in topics[k]}
        for sub in new_subs:
            self.assertRegex(text, rf"#.*\b{re.escape(sub)}\b[^,\n]*\d{{1,3}}(,\d{{3}})+", f"no subscriber count for {sub}")
        self.assertRegex(text, r"#.*2026-12-0\d")

    def test_header_names_new_subreddits_and_topic_map(self):
        web = FakeWeb()
        rc, out = run_main(["search", "chrome extension paid", "--sources", "rd", "--refresh", "--format", "compact"], web)
        self.assertEqual(rc, 0, out)
        expected = load_config()["reddit"]["topics"]["chrome extension"]
        for sub in expected:
            self.assertIn(f"r/{sub}", out)
        self.assertIn("topic map", out)
        # The topic map answered: no name-search request went to the archive.
        self.assertFalse(any(ARCHIVE_SUBS in u for u, _ in web.calls))


class DoneWhenMisspelledSourceStopsSearch(unittest.TestCase):
    """A misspelled source in source_thresholds, comment_thresholds or label_caps (e.g. redit) stops
    ppf.py search with an error naming redit, and every name in today's config.yaml passes."""

    def _search_with(self, mutate) -> tuple[BaseException | None, FakeWeb]:
        web = FakeWeb(1, 1)
        with tempfile.TemporaryDirectory() as d:
            cfg = make_cfg(str(Path(d) / "evidence.db"))
            mutate(cfg["scoring"])
            err = None
            try:
                with mock.patch.object(common, "load_config", return_value=cfg), \
                        mock.patch.object(requests.Session, "get",
                                          lambda self, url, **kw: web.get(url, **kw)), \
                        contextlib.redirect_stdout(io.StringIO()):
                    ppf.main(["search", "x", "--sources", "hn", "--refresh"])
            except SystemExit as e:
                err = e
        return err, web

    def test_redit_in_each_table_stops_search_naming_it(self):
        cases = {
            "source_thresholds": lambda s: s.setdefault("source_thresholds", {}).__setitem__("redit", {"moderate": 1, "strong": 2}),
            "comment_thresholds": lambda s: s.setdefault("comment_thresholds", {}).__setitem__("redit", {"moderate": 1, "strong": 2}),
            "label_caps": lambda s: s.setdefault("label_caps", {}).__setitem__("redit", "Moderate"),
        }
        for key, mutate in cases.items():
            with self.subTest(table=key):
                err, web = self._search_with(mutate)
                self.assertIsNotNone(err, f"misspelled name in {key} did not stop the search")
                self.assertIn("redit", str(err.code))
                self.assertEqual(web.calls, [], "a request went out before the check")

    def test_strong_without_activity_checked_the_same_way(self):
        err, _ = self._search_with(lambda s: s.__setitem__("strong_without_activity",
                                                           list(s.get("strong_without_activity") or []) + ["redit"]))
        self.assertIsNotNone(err)
        self.assertIn("redit", str(err.code))

    def test_validate_scoring_names_bad_key(self):
        scoring = copy.deepcopy(load_config()["scoring"])
        scoring["label_caps"]["redit"] = "Moderate"
        with self.assertRaises(SystemExit) as cm:
            merge_and_score.validate_scoring(scoring, ppf.source_names())
        self.assertIn("redit", str(cm.exception))

    def test_todays_config_passes_and_runs(self):
        scoring = load_config()["scoring"]
        known = {mod.SOURCE for mod in ppf.SOURCES.values()}
        for key in ("source_thresholds", "comment_thresholds", "label_caps"):
            for name in (scoring.get(key) or {}):
                self.assertIn(name, known, f"{key}.{name}")
        for name in scoring.get("strong_without_activity") or []:
            self.assertIn(name, known)
        merge_and_score.validate_scoring(scoring, ppf.source_names())
        rc, out = run_main(["search", "x", "--sources", "hn", "--refresh", "--format", "json"], FakeWeb(1, 1))
        self.assertEqual(rc, 0)


class DoneWhenDocsDescribeRetry(unittest.TestCase):
    """docs/sources.md (HN row), docs/scoring.md, README and the skill's references/flags.md describe the retry.
    (Issue #89 moved these parts out of CLAUDE.md and SKILL.md.)"""

    RETRY_WORDS = re.compile(r"title and (story )?text", re.I)

    def _check(self, text: str, where: str):
        self.assertRegex(text, self.RETRY_WORDS, f"{where}: no title-and-text retry")
        self.assertIn("points > 10", text, f"{where}: retry floor missing")
        self.assertRegex(text, r"found 0 titles", f"{where}: header line missing")

    def test_sources_md_hn_row(self):
        text = (ROOT / "docs" / "sources.md").read_text(encoding="utf-8")
        row = next(line for line in text.splitlines() if line.startswith("| `hn` |"))
        self._check(row, "docs/sources.md HN row")

    def test_scoring_md_scoring_section_describes_source_name_check(self):
        # Read as: the Scoring section documents this issue's scoring change (unknown source names).
        text = (ROOT / "docs" / "scoring.md").read_text(encoding="utf-8")
        scoring = text.split("## Scoring", 1)[1].split("\n## ", 1)[0]
        self.assertIn("validate_scoring", scoring)
        self.assertIn("redit", scoring)
        for key in ("source_thresholds", "comment_thresholds", "label_caps", "strong_without_activity"):
            self.assertIn(key, scoring)

    def test_readme(self):
        self._check((ROOT / "README.md").read_text(encoding="utf-8"), "README.md")

    def test_skill(self):
        self._check((ROOT / "docs" / "skill" / "references" / "flags.md").read_text(encoding="utf-8"), "docs/skill/references/flags.md")


if __name__ == "__main__":
    unittest.main()
