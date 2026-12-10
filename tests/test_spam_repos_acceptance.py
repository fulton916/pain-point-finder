# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #76 (drop two keyword-stuffed GitHub repos, Reddit delay 6 s), one class per
"Done when" line. Reads the real config.yaml and docs/sources.md. No network, no .env."""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import collect_gh_repos  # noqa: E402
import common  # noqa: E402
import merge_and_score as ms  # noqa: E402
import ppf  # noqa: E402
from common import make_record  # noqa: E402

FETCHED = "2026-12-06T11:00:00+00:00"

DROPPED_TITLES = ["cirosantilli/china-dictatorship", "cirosantilli/china-dictatroship-7", "gege-circle/.github"]
KEPT_TITLES = ["gege-circle/other", "someone/china-tools"]


def repo_row(n, title, score):
    return make_record(source=collect_gh_repos.SOURCE, url=f"https://github.com/{title}#{n}", title=title,
                       body="Language: Python. Topics: design, dashboard.", score=score, comments="",
                       created_at="2025-01-01T00:00:00+00:00", last_activity="2026-11-01T00:00:00+00:00",
                       fetched_at=FETCHED)


def rows():
    return [repo_row(i, t, 5000 - i * 100) for i, t in enumerate(DROPPED_TITLES + KEPT_TITLES)]


def load_cfg():
    return common.load_config(ROOT / "config.yaml")


class TestDoneWhenGrRowsDroppedWithRealConfig(unittest.TestCase):
    """Done when: gr rows cirosantilli/china-dictatorship, cirosantilli/china-dictatroship-7 and
    gege-circle/.github are dropped by search-mode ranking with the real config.yaml; gege-circle/other and
    someone/china-tools are kept; --intent supply scoring still drops them."""

    def check(self, scoring):
        ranked, log = ms.rank(rows(), scoring, mode="search", kinds=ppf.source_kinds())
        titles = {r["title"] for r in ranked}
        for t in DROPPED_TITLES:
            self.assertNotIn(t, titles, f"{t} should be dropped")
        for t in KEPT_TITLES:
            self.assertIn(t, titles, f"{t} should be kept")
        dropped = {e["merged_title"] for e in log if e["reason"] == "dropped_title_pattern"}
        self.assertEqual(dropped, set(DROPPED_TITLES))
        return ranked

    def test_plain_search_drops_the_three_repos(self):
        self.check(load_cfg()["scoring"])

    def test_patterns_present_in_config(self):
        pats = load_cfg()["scoring"]["drop_title_patterns"]
        self.assertIn("^cirosantilli/china-", pats)
        self.assertIn(r"^gege-circle/\.github$", pats)

    def test_intent_supply_still_drops_them(self):
        cfg = load_cfg()
        intent = ppf.resolve_intents(cfg, "supply")
        self.assertTrue(intent.get("keep_title_patterns"), "supply should carry keep patterns (issue #74)")
        scoring = ppf.intent_scoring(cfg["scoring"], intent)
        self.assertIn("keep_title_patterns", scoring)
        self.check(scoring)

    def test_intent_compare_still_drops_them(self):
        cfg = load_cfg()
        scoring = ppf.intent_scoring(cfg["scoring"], ppf.resolve_intents(cfg, "compare"))
        self.check(scoring)

    def test_kept_rows_are_adoption_kind(self):
        ranked = self.check(load_cfg()["scoring"])
        self.assertEqual({r["kind"] for r in ranked}, {"adoption"})


class TestDoneWhenRedditDelaySix(unittest.TestCase):
    """Done when: reddit.delay_seconds is 6 in config.yaml, and the docs/sources.md line that says the tool waits
    N seconds between subreddits now says 6 (not 5)."""

    def test_config_delay_is_six(self):
        self.assertEqual(float(load_cfg()["reddit"]["delay_seconds"]), 6.0)

    def test_sources_md_says_six_seconds_between_subreddits(self):
        text = (ROOT / "docs" / "sources.md").read_text(encoding="utf-8")
        found = re.findall(r"waits (\d+) seconds between subreddits", text)
        self.assertTrue(found, "docs/sources.md has no 'waits N seconds between subreddits' line")
        self.assertEqual(set(found), {"6"})


if __name__ == "__main__":
    unittest.main()
