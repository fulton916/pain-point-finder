# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #85: gr drops repositories whose description is over 1000 characters
(keyword stuffing). One class per "Done when" line, in the issue's order, plus classes for the concrete
claims in the issue's "What" list (log without notes, #76 patterns kept, cache scope).

Offline: common.get_json is mocked in collect_gh_repos, GITHUB_TOKEN is set per test, nothing reads .env.

Written by the tester agent, not by the author of the feature.
"""

import copy
import os
import re
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import requests

import collect_gh_repos
import ppf
from common import ROOT, load_config

FETCHED = "2026-12-08T10:00:00+00:00"
NOW = datetime.now(timezone.utc).replace(microsecond=0)


def iso(days_ago: int) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def item(full_name: str, stars: int, description="A small real tool.", with_description=True) -> dict:
    d = {"full_name": full_name, "html_url": f"https://github.com/{full_name}", "language": "Python",
         "topics": ["design"], "stargazers_count": stars, "created_at": iso(400), "pushed_at": iso(5),
         "archived": False, "fork": False}
    if with_description:
        d["description"] = description
    return d


STUFFED = item("spam/stuffed", 90000, description="x" * 1001)
AT_LIMIT = item("real/at-limit", 500, description="y" * 1000)
NORMAL = item("real/normal", 300)
NULL_DESC = item("real/null-desc", 200, description=None)
MISSING_DESC = item("real/missing-desc", 100, with_description=False)
ALL_ITEMS = [STUFFED, AT_LIMIT, NORMAL, NULL_DESC, MISSING_DESC]


def real_cfg():
    return load_config(ROOT / "config.yaml")


def cfg_with(limit):
    cfg = copy.deepcopy(real_cfg())
    if limit is None:
        cfg.setdefault("github_repos", {}).pop("max_description_chars", None)
    else:
        cfg.setdefault("github_repos", {})["max_description_chars"] = limit
    return cfg


def run_search(cfg, items, notes=None, no_cache=None, info=None):
    """collect_gh_repos.search with get_json mocked to return one page of the given raw items."""
    answer = ({"total_count": len(items), "incomplete_results": False, "items": copy.deepcopy(items)}, None)
    with mock.patch.object(collect_gh_repos, "get_json", return_value=answer), \
            mock.patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_acceptance_token_85"}), \
            mock.patch("time.sleep"):
        return collect_gh_repos.search(requests.Session(), cfg, "design skill", NOW - timedelta(days=365),
                                       notes=notes if notes is not None else [],
                                       no_cache=no_cache if no_cache is not None else [],
                                       info=info if info is not None else [])


def titles(records):
    return {r["title"] for r in records}


class TestDoneWhen1001CharsDroppedAndLogged(unittest.TestCase):
    """Done when: a raw item with a 1001-character description is dropped and logged."""

    def test_1001_chars_dropped_by_items_to_records(self):
        recs = collect_gh_repos.items_to_records([STUFFED, NORMAL], FETCHED, 500, max_description_chars=1000)
        self.assertEqual(titles(recs), {"real/normal"})

    def test_1001_chars_dropped_by_search_with_real_config(self):
        self.assertEqual(real_cfg()["github_repos"]["max_description_chars"], 1000)
        recs = run_search(real_cfg(), ALL_ITEMS)
        self.assertNotIn("spam/stuffed", titles(recs))
        self.assertEqual(len(recs), 4)

    def test_drop_is_logged_with_name_and_length(self):
        with self.assertLogs("ppf", level="INFO") as cm:
            run_search(real_cfg(), ALL_ITEMS)
        lines = [m for m in cm.output if "spam/stuffed" in m]
        self.assertTrue(lines, f"no log line names the dropped repo: {cm.output}")
        self.assertTrue(any("1001" in m for m in lines), f"log line lacks the length: {lines}")

    def test_cut_body_does_not_hide_length(self):
        # body_max_chars 500 would cut the body; the drop must read the raw description.
        recs = collect_gh_repos.items_to_records([STUFFED], FETCHED, 500, max_description_chars=1000)
        self.assertEqual(recs, [])


class TestDoneWhen1000CharsKept(unittest.TestCase):
    """Done when: 1000 characters is kept."""

    def test_1000_chars_kept(self):
        recs = collect_gh_repos.items_to_records([AT_LIMIT], FETCHED, 500, max_description_chars=1000)
        self.assertEqual(titles(recs), {"real/at-limit"})

    def test_1000_chars_kept_by_search_and_not_logged_as_drop(self):
        with self.assertLogs("ppf", level="INFO") as cm:
            recs = run_search(real_cfg(), [AT_LIMIT])
        self.assertEqual(titles(recs), {"real/at-limit"})
        self.assertFalse([m for m in cm.output if "dropped" in m and "real/at-limit" in m])


class TestDoneWhenZeroKeepsEverything(unittest.TestCase):
    """Done when: max_description_chars: 0 keeps everything."""

    def test_zero_keeps_everything_in_items_to_records(self):
        recs = collect_gh_repos.items_to_records(ALL_ITEMS, FETCHED, 500, max_description_chars=0)
        self.assertEqual(len(recs), 5)

    def test_zero_in_config_keeps_everything_in_search(self):
        recs = run_search(cfg_with(0), ALL_ITEMS)
        self.assertEqual(len(recs), 5)
        self.assertIn("spam/stuffed", titles(recs))

    def test_huge_description_kept_when_off(self):
        huge = item("spam/huge", 10, description="z" * 64827)
        recs = run_search(cfg_with(0), [huge])
        self.assertEqual(titles(recs), {"spam/huge"})


class TestDoneWhenMissingOrNullKept(unittest.TestCase):
    """Done when: a missing or null description is kept."""

    def test_null_and_missing_kept(self):
        recs = collect_gh_repos.items_to_records([NULL_DESC, MISSING_DESC], FETCHED, 500,
                                                 max_description_chars=1000)
        self.assertEqual(titles(recs), {"real/null-desc", "real/missing-desc"})

    def test_null_and_missing_kept_by_search(self):
        recs = run_search(real_cfg(), [NULL_DESC, MISSING_DESC])
        self.assertEqual(titles(recs), {"real/null-desc", "real/missing-desc"})


class TestDoneWhenDocsDescribeRule(unittest.TestCase):
    """Done when: docs/sources.md (the gr row; in CLAUDE.md before issue #89) and README describe the rule."""

    def test_sources_md_gr_row(self):
        text = (ROOT / "docs" / "sources.md").read_text(encoding="utf-8")
        row = next((l for l in text.splitlines() if l.startswith("| `gr` |")), "")
        self.assertTrue(row, "no gr row in docs/sources.md")
        self.assertIn("max_description_chars", row)
        self.assertIn("1000", row)
        self.assertRegex(row, r"0 = off|`0`")

    def test_readme_describes_rule(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("max_description_chars", text)
        self.assertRegex(text, r"over 1000 characters")
        self.assertRegex(text, r"`0`.*turn")


class TestWhatLogNotNotes(unittest.TestCase):
    """What 2: a drop is logged but must not stop the answer being cached (no notes, no no_cache)."""

    def test_drop_adds_no_note_or_no_cache(self):
        notes, no_cache, info = [], [], []
        run_search(real_cfg(), ALL_ITEMS, notes=notes, no_cache=no_cache, info=info)
        self.assertEqual(notes, [])
        self.assertEqual(no_cache, [])
        self.assertEqual(info, [])

    def test_fetch_source_answer_is_cacheable(self):
        answer = ({"total_count": 2, "incomplete_results": False, "items": [STUFFED, NORMAL]}, None)
        with mock.patch.object(collect_gh_repos, "get_json", return_value=answer), \
                mock.patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_acceptance_token_85"}):
            got = ppf.fetch_source(collect_gh_repos, requests.Session(), real_cfg(), "design skill",
                                   NOW - timedelta(days=365), {})
        self.assertNotIn("error", got)
        self.assertEqual(titles(got["records"]), {"real/normal"})
        self.assertEqual(got["notes"], [])
        self.assertEqual(got["no_cache"], [])


class TestWhatKeep76Patterns(unittest.TestCase):
    """What 3: the two #76 name patterns stay in scoring.drop_title_patterns."""

    def test_patterns_present(self):
        pats = real_cfg()["scoring"]["drop_title_patterns"]
        self.assertIn("^cirosantilli/china-", pats)
        self.assertIn(r"^gege-circle/\.github$", pats)


class TestWhatCacheScope(unittest.TestCase):
    """What 4: the setting is in ppf.search_scope, so answers cached before the change are not served."""

    def test_scope_names_the_limit(self):
        scope = ppf.search_scope(real_cfg(), "12m", None, None)
        self.assertIn("1000", scope)
        self.assertRegex(scope, r"gr_desc_max=1000")

    def test_scope_changes_with_limit(self):
        a = ppf.search_scope(cfg_with(1000), "12m", None, None)
        b = ppf.search_scope(cfg_with(0), "12m", None, None)
        c = ppf.search_scope(cfg_with(500), "12m", None, None)
        self.assertEqual(len({a, b, c}), 3)

    def test_scope_differs_from_pre_change_scope(self):
        # The scope the main branch built before #85 ended at "|no_fallback".
        scope = ppf.search_scope(real_cfg(), "12m", None, None)
        self.assertFalse(scope.endswith("|no_fallback"))

    def test_unset_defaults_to_1000(self):
        self.assertEqual(collect_gh_repos.max_description_chars(cfg_with(None)), 1000)
        self.assertEqual(ppf.search_scope(cfg_with(None), "12m", None, None),
                         ppf.search_scope(cfg_with(1000), "12m", None, None))


if __name__ == "__main__":
    unittest.main()
