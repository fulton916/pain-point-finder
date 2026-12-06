# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Unit tests for issue #67: row kinds, one output block per kind, no recency decay for adoption rows.
Run:  python -m unittest tests.test_row_kinds -v"""

from __future__ import annotations

import copy
import json
import unittest.mock
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import common  # noqa: E402
import merge_and_score as ms  # noqa: E402
import ppf  # noqa: E402
from common import load_config  # noqa: E402
from store import Store  # noqa: E402
from tests.test_merge_and_score import AS_OF, SCORING, rec  # noqa: E402

S = copy.deepcopy(SCORING)
S["label_caps"] = {"hackernews": "Moderate", "github_repos": "Moderate"}
S["source_thresholds"].update({"github_repos": {"moderate": 100, "strong": 1000},
                               "stackexchange": {"moderate": 3, "strong": 8}})
KINDS = {"github": "complaint", "stackexchange": "question", "github_repos": "adoption", "hackernews": "discussion"}


def repo(name, stars, pushed, status=""):
    return rec("github_repos", f"https://github.com/{name}", name, stars, created="2020-01-01T00:00:00+00:00",
               last_activity=pushed, status=status)


def mixed():
    return [
        rec("hackernews", "https://news.ycombinator.com/item?id=1", "A story about design tools", 300),
        rec("github", "https://github.com/o/r/issues/1", "Design export is broken", 30),
        rec("github", "https://github.com/o/r/issues/2", "Dark mode please", 2),
        rec("stackexchange", "https://salesforce.stackexchange.com/q/1", "How do I export a design", 9),
        repo("a/big", 67000, "2025-09-20T00:00:00+00:00"),
        repo("b/new", 26000, "2026-11-20T00:00:00+00:00"),
    ]


class ModuleKindTests(unittest.TestCase):
    def test_every_source_module_declares_a_known_kind(self):
        for short, mod in ppf.SOURCES.items():
            with self.subTest(source=short):
                self.assertIn(mod.KIND, common.KINDS)

    def test_assignments_match_the_issue(self):
        want = {"hn": "discussion", "se": "question", "gr": "adoption", "yt": "discussion", "bs": "discussion"}  # yt, bs: #74
        for short, mod in ppf.SOURCES.items():
            self.assertEqual(mod.KIND, want.get(short, "complaint"), short)

    def test_unknown_kind_is_refused(self):
        class Bad:
            SOURCE, KIND = "badsource", "complaints"
        ppf.SOURCES["bad"] = Bad
        try:
            with self.assertRaises(RuntimeError):
                ppf.source_kinds()
        finally:
            ppf.SOURCES.pop("bad")

    def test_limit_below_one_is_refused(self):
        with self.assertRaises(SystemExit), unittest.mock.patch("sys.stderr"):
            ppf.build_parser().parse_args(["search", "x", "--limit", "0"])

    def test_source_kinds_maps_source_names(self):
        self.assertEqual(ppf.source_kinds()["github_repos"], "adoption")
        self.assertEqual(ppf.source_kinds()["stackexchange"], "question")


class RankKindTests(unittest.TestCase):
    def rank(self, records, scoring=S, kinds=KINDS):
        rows, _ = ms.rank(records, scoring, as_of=AS_OF, mode="search", kinds=kinds)
        return rows

    def test_rows_carry_kind_and_come_grouped_in_kind_order(self):
        rows = self.rank(mixed())
        self.assertEqual([r["kind"] for r in rows],
                         ["complaint", "complaint", "question", "adoption", "adoption", "discussion"])

    def test_rank_restarts_inside_each_kind(self):
        rows = self.rank(mixed())
        self.assertEqual([r["rank"] for r in rows], [1, 2, 1, 1, 2, 1])

    def test_67k_repo_pushed_14_months_ago_beats_26k_pushed_last_week(self):
        rows = [r for r in self.rank(mixed()) if r["kind"] == "adoption"]
        self.assertEqual([r["title"] for r in rows], ["a/big", "b/new"])

    def test_adoption_rows_get_no_recency_decay(self):
        old = self.rank([repo("x/old", 500, "2021-01-01T00:00:00+00:00")])[0]
        new = self.rank([repo("x/new", 500, "2026-11-20T00:00:00+00:00")])[0]
        self.assertEqual(old["final_score"], new["final_score"])

    def test_complaint_rows_still_decay(self):
        old = self.rank([rec("github", "https://github.com/o/r/issues/9", "Old issue", 5,
                             created="2021-01-01T00:00:00+00:00")])[0]
        self.assertLess(old["final_score"], 0.1)

    def test_repo_idle_24_months_is_stale_and_archived_stays_archived(self):
        rows = {r["title"]: r for r in self.rank([
            repo("x/idle", 500, "2024-10-01T00:00:00+00:00"),
            repo("x/live", 500, "2025-01-01T00:00:00+00:00"),
            repo("x/gone", 500, "2020-01-01T00:00:00+00:00", status="archived"),
        ])}
        self.assertEqual(rows["x/idle"]["status"], "stale")
        self.assertEqual(rows["x/live"]["status"], "")
        self.assertEqual(rows["x/gone"]["status"], "archived")

    def test_stale_months_come_from_config(self):
        s = copy.deepcopy(S)
        s["adoption_stale_months"] = 6
        rows = self.rank([repo("x/live", 500, "2026-01-01T00:00:00+00:00")], s)
        self.assertEqual(rows[0]["status"], "stale")

    def test_bad_stale_months_is_refused(self):
        for bad in (0, -1, "24", True):
            s = copy.deepcopy(S)
            s["adoption_stale_months"] = bad
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                self.rank([repo("x/a", 5, "2026-01-01T00:00:00+00:00")], s)

    def test_complaint_rows_are_never_stale(self):
        rows = self.rank([rec("github", "https://github.com/o/r/issues/9", "Old issue", 5,
                              created="2021-01-01T00:00:00+00:00")])
        self.assertEqual(rows[0]["status"], "")

    def test_without_kinds_search_uses_every_module_kind(self):
        rows, _ = ms.rank(mixed(), S, as_of=AS_OF, mode="search")
        self.assertEqual({r["title"]: r["kind"] for r in rows}["a/big"], "adoption")

    def test_unknown_source_counts_as_complaint(self):
        rows = self.rank([rec("somewhere", "https://x.example/1", "A thing", 1)])
        self.assertEqual(rows[0]["kind"], "complaint")

    def test_merged_row_takes_the_first_kind_in_block_order(self):
        title = "Export to CSV drops every second row of data"
        rows = self.rank([rec("hackernews", "https://news.ycombinator.com/item?id=7", title, 400),
                          rec("github", "https://github.com/o/r/issues/7", title, 1)])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["sources"], "github;hackernews")
        self.assertEqual(rows[0]["kind"], "complaint")

    def test_undated_adoption_row_keeps_the_missing_date_weight(self):
        dated = self.rank([repo("x/a", 500, "2026-11-01T00:00:00+00:00")])[0]
        undated = self.rank([rec("github_repos", "https://github.com/x/b", "x/b", 500, created="")])[0]
        self.assertAlmostEqual(undated["final_score"], dated["final_score"] * S["missing_date_weight"], places=4)


class SweepUnchangedTests(unittest.TestCase):
    def test_sweep_rows_have_no_kind_and_decay_repos_as_before(self):
        rows, _ = ms.rank(mixed(), S, as_of=AS_OF, mode="sweep", kinds=KINDS)
        self.assertTrue(all("kind" not in r for r in rows))
        self.assertEqual([r["rank"] for r in rows], list(range(1, len(rows) + 1)))
        by_title = {r["title"]: r for r in rows}
        self.assertEqual(by_title["a/big"]["status"], "")  # no stale flag in sweep mode
        self.assertLess(by_title["a/big"]["final_score"], by_title["b/new"]["final_score"])


class FakeSource:
    def __init__(self, name, kind, records):
        self.SOURCE, self.KIND, self.records = name, kind, records

    def search(self, session, cfg, query, since, **options):
        return [dict(r) for r in self.records]


class OutputBlockTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()
        self.store = Store(":memory:")
        now = "2026-12-05T00:00:00+00:00"
        recs = [dict(r, fetched_at=now) for r in mixed()]
        self.fakes = {}
        for i, name in enumerate(KINDS):
            short = f"k{i}"
            self.fakes[short] = FakeSource(name, KINDS[name], [r for r in recs if r["source"] == name])
        self.saved = dict(ppf.SOURCES)
        ppf.SOURCES.clear()
        ppf.SOURCES.update(self.fakes)

    def tearDown(self):
        ppf.SOURCES.clear()
        ppf.SOURCES.update(self.saved)
        self.store.close()

    def run_it(self, limit=10):
        return ppf.run_search(self.cfg, "design", list(self.fakes), "24m", True, limit, None, None,
                              store=self.store, session=object())

    def test_json_rows_carry_kind_and_meta_names_the_kinds(self):
        result = json.loads(ppf.format_json(self.run_it()))
        self.assertTrue(all(r["kind"] in common.KINDS for r in result["rows"]))
        self.assertEqual(result["meta"]["kinds"], ["complaint", "question", "adoption", "discussion"])
        self.assertEqual(result["meta"]["per_kind"]["complaint"],
                         {"heading": common.KINDS["complaint"], "rows": 2, "shown": 2})

    def test_limit_applies_to_each_block(self):
        result = self.run_it(limit=1)
        self.assertEqual([r["kind"] for r in result["rows"]], ["complaint", "question", "adoption", "discussion"])
        self.assertEqual(result["meta"]["per_kind"]["adoption"]["shown"], 1)
        self.assertEqual(result["meta"]["per_kind"]["adoption"]["rows"], 2)
        self.assertEqual(result["meta"]["shown"], 4)

    def test_md_prints_one_heading_per_kind_before_its_rows(self):
        text = ppf.format_md(self.run_it())
        lines = text.splitlines()
        heads = [l for l in lines if l.startswith("## ")]
        self.assertEqual(heads, [
            "## What people complain about or ask for (complaint, 2 of 2 rows)",
            "## What people ask how to do (question, 1 of 1 rows)",
            "## What people use (adoption, 2 of 2 rows)",
            "## What people discuss (discussion, 1 of 1 rows)",
        ])
        use = lines.index(heads[2])
        self.assertEqual(lines[use - 1], "")
        self.assertTrue(lines[use + 2].startswith("1. **[a/big]"), lines[use + 2])

    def test_compact_prints_one_heading_per_kind_and_rows_keep_seven_columns(self):
        lines = ppf.format_compact(self.run_it()).splitlines()
        body = lines[lines.index(ppf.COMPACT_COLUMNS) + 1:]
        heads = [l for l in body if l.startswith("## ")]
        self.assertEqual(len(heads), 4)
        for line in body:
            if not line.startswith("## "):
                self.assertEqual(line.count(" | "), 6, line)
        use = body.index("## What people use (adoption, 2 of 2 rows)")
        self.assertIn("| a/big |", body[use + 1])

    def test_note_names_the_blocks(self):
        self.assertIn("one block per kind", self.run_it()["meta"]["note"])


if __name__ == "__main__":
    unittest.main()
