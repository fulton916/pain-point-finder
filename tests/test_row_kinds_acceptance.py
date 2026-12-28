# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #67: row kinds (complaint, question, adoption, discussion) and one output
block per kind.

One test class per "Done when" line, in the issue's order. Searches run through ppf.run_search with the
real source modules (so their real KIND is used) and each module's search() replaced by a fake that
returns records in the common format; for the 67k/26k line, collect_gh_repos.fetch_items is faked with
GitHub's REST field names so the real record builder runs. Scoring uses the real config.yaml. No network,
no .env (common.load_env is patched out), the store is in memory.

Written by the tester agent, not by the author of the feature.
"""

import json
import os
import re
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

os.environ["PPF_IE_EXPORTS_DIR"] = ""  # never read the real exports on this machine (issue #102)
os.environ["PPF_IE_LOCAL_CSV"] = ""  # nor read or move the full list kept on this machine (issue #119)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import collect_gh_repos  # noqa: E402
import common  # noqa: E402
import merge_and_score as ms  # noqa: E402
import ppf  # noqa: E402
from common import ROOT, load_config, make_record  # noqa: E402
from store import Store  # noqa: E402

NOW = datetime.now(timezone.utc).replace(microsecond=0)
EXPECTED_KINDS = {"gh": "complaint", "gd": "complaint", "ie": "complaint", "as": "complaint", "rd": "complaint",
                  "bs": "discussion", "yt": "discussion", "se": "question", "gr": "adoption", "hn": "discussion"}
KIND_ORDER = ["complaint", "question", "adoption", "discussion"]
INSTALLED_SKILL = Path.home() / ".claude" / "skills" / "pain-point-finder" / "SKILL.md"


def iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def record(source: str, n: int, score: int, days_ago: float = 10, title: str | None = None, **extra) -> dict:
    return make_record(source=source, url=f"https://example.test/{source}/{n}",
                       title=title or f"{source} distinct report number {n} about exports",
                       body="body text", score=score, comments=3, created_at=iso(days_ago + 1),
                       last_activity=iso(days_ago), fetched_at=iso(0), **extra)


def gh_repo_item(full_name: str, stars: int, pushed_days_ago: float, archived: bool = False) -> dict:
    return {"full_name": full_name, "html_url": f"https://github.com/{full_name}",
            "description": "A design skill pack.", "language": "Python", "topics": ["design"],
            "stargazers_count": stars, "created_at": iso(900), "pushed_at": iso(pushed_days_ago),
            "archived": archived, "fork": False}


def records_for_every_source() -> dict[str, list[dict]]:
    """Two records per source, distinct titles so nothing merges."""
    out = {}
    for short, mod in ppf.SOURCES.items():
        out[short] = [record(mod.SOURCE, 1, 50), record(mod.SOURCE, 2, 5, days_ago=40)]
    return out


class SearchHarness(unittest.TestCase):
    """Runs ppf.run_search with each real module's search() faked."""

    def setUp(self):
        self.cfg = load_config()
        self.store = Store(":memory:")
        self.patches = [mock.patch.object(common, "load_env"),
                        mock.patch.dict(os.environ, {"GITHUB_TOKEN": "test-token-not-real"})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.store.close()

    def run_search(self, per_source: dict[str, list[dict]], limit: int = 30, since: str = "24m") -> dict:
        stack = []
        for short, recs in per_source.items():
            p = mock.patch.object(ppf.SOURCES[short], "search",
                                  side_effect=lambda *a, _r=recs, **k: [dict(x) for x in _r])
            p.start()
            stack.append(p)
        try:
            return ppf.run_search(self.cfg, "exports", list(per_source), since, True, limit, None, None,
                                  store=self.store, session=object())
        finally:
            for p in stack:
                p.stop()


class DoneWhen1_ModulesDeclareKindAndJsonRowsCarryIt(SearchHarness):
    """Each source module declares KIND, and every row in JSON output carries kind."""

    def test_each_source_module_declares_the_kind_the_issue_names(self):
        self.assertEqual(set(ppf.SOURCES), set(EXPECTED_KINDS), "source list changed; update this test")
        for short, mod in ppf.SOURCES.items():
            with self.subTest(source=short):
                self.assertTrue(hasattr(mod, "KIND"), f"{mod.__name__} has no KIND")
                self.assertEqual(mod.KIND, EXPECTED_KINDS[short])

    def test_every_row_in_json_output_carries_kind_from_its_source_module(self):
        result = json.loads(ppf.format_json(self.run_search(records_for_every_source())))
        self.assertEqual(len(result["rows"]), 20)
        kind_by_source = {mod.SOURCE: mod.KIND for mod in ppf.SOURCES.values()}
        for row in result["rows"]:
            with self.subTest(url=row["best_url"]):
                self.assertIn("kind", row)
                self.assertEqual(row["kind"], kind_by_source[row["sources"]])


class DoneWhen2_OneBlockPerKind(SearchHarness):
    """md and compact print one block per kind present, each ranked on its own, with a heading line;
    JSON meta says which kinds are present."""

    def setUp(self):
        super().setUp()
        # Only three kinds present: no question (se) block should appear.
        recs = records_for_every_source()
        self.result = self.run_search({k: recs[k] for k in ("hn", "gh", "rd", "gr")})

    def test_json_meta_names_the_kinds_present_and_only_those(self):
        meta = json.loads(ppf.format_json(self.result))["meta"]
        self.assertEqual(meta["kinds"], ["complaint", "adoption", "discussion"])

    def test_json_rows_come_in_contiguous_blocks_each_ranked_from_one(self):
        rows = self.result["rows"]
        kinds_seen = []
        for r in rows:
            if not kinds_seen or kinds_seen[-1] != r["kind"]:
                self.assertNotIn(r["kind"], kinds_seen, "a kind's rows are split into two blocks")
                kinds_seen.append(r["kind"])
                self.assertEqual(r["rank"], 1, f"block {r['kind']} does not start at rank 1")
        for kind in kinds_seen:
            ranks = [r["rank"] for r in rows if r["kind"] == kind]
            self.assertEqual(ranks, list(range(1, len(ranks) + 1)), kind)

    def test_each_block_is_ordered_by_label_then_final_score(self):
        labels = ["Strong", "Moderate", "Anecdotal"]
        for kind in self.result["meta"]["kinds"]:
            block = [r for r in self.result["rows"] if r["kind"] == kind]
            keys = [(labels.index(r["evidence_label"]), -r["final_score"]) for r in block]
            self.assertEqual(keys, sorted(keys), kind)

    def _blocks(self, lines: list[str]) -> list[tuple[str, list[str]]]:
        blocks, current = [], None
        for line in lines:
            if line.startswith("## "):
                current = (line, [])
                blocks.append(current)
            elif current is not None:
                current[1].append(line)
        return blocks

    def test_md_prints_one_heading_per_kind_present_and_rows_under_it(self):
        text = ppf.format_md(self.result)
        blocks = self._blocks(text.splitlines())
        self.assertEqual(len(blocks), 3, [b[0] for b in blocks])
        for (heading, body), kind in zip(blocks, ["complaint", "adoption", "discussion"]):
            self.assertIn(kind, heading)
            numbered = [l for l in body if re.match(r"^\d+\. \*\*\[", l)]
            self.assertTrue(numbered, f"no rows under {heading}")
            self.assertTrue(numbered[0].startswith("1. "), f"{heading} block does not restart at 1")
            want = [r["title"] for r in self.result["rows"] if r["kind"] == kind]
            got = [re.match(r"^\d+\. \*\*\[(.*)\]\(", l).group(1) for l in numbered]
            self.assertEqual(got, want)
        self.assertNotIn("question", " ".join(b[0] for b in blocks))

    def test_compact_prints_one_heading_per_kind_present_and_rows_under_it(self):
        lines = ppf.format_compact(self.result).splitlines()
        blocks = self._blocks(lines)
        self.assertEqual(len(blocks), 3, [b[0] for b in blocks])
        for (heading, body), kind in zip(blocks, ["complaint", "adoption", "discussion"]):
            self.assertIn(kind, heading)
            want = [r["best_url"] for r in self.result["rows"] if r["kind"] == kind]
            got = [l.rsplit(" | ", 1)[-1] for l in body if l.strip()]
            self.assertEqual(got, want)

    def test_one_kind_only_still_gets_its_heading(self):
        result = self.run_search({"se": records_for_every_source()["se"]})
        self.assertEqual(result["meta"]["kinds"], ["question"])
        heads = [l for l in ppf.format_compact(result).splitlines() if l.startswith("## ")]
        self.assertEqual(len(heads), 1)
        self.assertIn("question", heads[0])


class DoneWhen3_AdoptionNoDecayAndStale(unittest.TestCase):
    """Adoption rows get no recency decay; a repo not pushed for 24+ months shows status stale."""

    def setUp(self):
        self.scoring = load_config()["scoring"]

    def rank(self, records):
        return ms.rank(records, self.scoring, as_of=NOW, mode="search")[0]

    def repo(self, name, stars, pushed_days_ago, status=""):
        return make_record(source="github_repos", url=f"https://github.com/{name}", title=name, body="",
                           score=stars, comments="", created_at=iso(2000), last_activity=iso(pushed_days_ago),
                           status=status, fetched_at=iso(0))

    def test_adoption_final_score_does_not_depend_on_push_date(self):
        scores = [self.rank([self.repo("o/r", 500, d)])[0]["final_score"] for d in (1, 400, 2000)]
        self.assertEqual(len(set(scores)), 1, scores)

    def test_complaint_rows_still_decay(self):
        new = self.rank([record("github", 1, 50, days_ago=1)])[0]["final_score"]
        old = self.rank([record("github", 1, 50, days_ago=800)])[0]["final_score"]
        self.assertLess(old, new)

    def test_repo_not_pushed_for_24_plus_months_is_stale(self):
        rows = {r["title"]: r["status"] for r in self.rank([self.repo("o/idle25", 500, 25 * 30.5),
                                                          self.repo("o/live23", 400, 23 * 30.4)])}
        self.assertEqual(rows["o/idle25"], "stale")
        self.assertEqual(rows["o/live23"], "")

    def test_archived_repo_keeps_archived(self):
        row = self.rank([self.repo("o/gone", 500, 1500, status="archived")])[0]
        self.assertEqual(row["status"], "archived")

    def test_stale_shows_in_md_and_compact(self):
        recs = [record("github_repos", 1, 900, days_ago=900)]
        with mock.patch.object(common, "load_env"), \
                mock.patch.object(collect_gh_repos, "search", side_effect=lambda *a, **k: [dict(r) for r in recs]):
            st = Store(":memory:")
            try:
                result = ppf.run_search(load_config(), "x", ["gr"], "36m", True, 10, None, None,
                                        store=st, session=object())
            finally:
                st.close()
        self.assertEqual(result["rows"][0]["status"], "stale")
        self.assertIn("stale", ppf.format_compact(result).splitlines()[-1])
        self.assertIn("stale", ppf.format_md(result))


class DoneWhen4_BigOldRepoBeatsSmallFreshRepo(SearchHarness):
    """A test with a 67k-star repo pushed 14 months ago and a 26k-star repo pushed last week puts the 67k first."""

    def test_67k_pushed_14_months_ago_ranks_above_26k_pushed_last_week(self):
        items = [gh_repo_item("small/fresh", 26000, 7), gh_repo_item("Nutlope/hallmark", 67000, 14 * 30.4)]
        with mock.patch.object(collect_gh_repos, "fetch_items", return_value=items):
            result = ppf.run_search(self.cfg, "design skill", ["gr"], "24m", True, 10, None, None,
                                    store=self.store, session=object())
        titles = [r["title"] for r in result["rows"]]
        self.assertEqual(titles, ["Nutlope/hallmark", "small/fresh"])
        self.assertEqual(result["rows"][0]["kind"], "adoption")
        self.assertEqual(result["rows"][0]["rank"], 1)

    def test_67k_first_also_alongside_complaints(self):
        items = [gh_repo_item("small/fresh", 26000, 7), gh_repo_item("Nutlope/hallmark", 67000, 14 * 30.4)]
        with mock.patch.object(collect_gh_repos, "fetch_items", return_value=items), \
                mock.patch.object(ppf.SOURCES["gh"], "search",
                                  side_effect=lambda *a, **k: [record("github", 1, 40, days_ago=2)]):
            result = ppf.run_search(self.cfg, "design skill", ["gh", "gr"], "24m", True, 10, None, None,
                                    store=self.store, session=object())
        adoption = [r["title"] for r in result["rows"] if r["kind"] == "adoption"]
        self.assertEqual(adoption, ["Nutlope/hallmark", "small/fresh"])


class DoneWhen5_SweepUnchangedAndDocs(unittest.TestCase):
    """Sweep output unchanged; docs/scoring.md, README and SKILL.md describe kinds and blocks; installed skill
    copy identical; full suite and CI green."""

    def sweep_records(self):
        return [record("github_repos", 1, 67000, days_ago=14 * 30.4),
                record("github_repos", 2, 26000, days_ago=7),
                record("github_repos", 3, 50, days_ago=900),
                record("github", 1, 40), record("stackexchange", 1, 9), record("hackernews", 1, 300)]

    def test_sweep_rows_have_no_kind_and_ranked_csv_columns_have_no_kind(self):
        rows, _ = ms.rank(self.sweep_records(), load_config()["scoring"], as_of=NOW, mode="sweep")
        self.assertTrue(all("kind" not in r for r in rows))
        self.assertNotIn("kind", ms.RANKED_COLUMNS)
        self.assertEqual([r["rank"] for r in rows], list(range(1, len(rows) + 1)))

    def test_sweep_still_decays_repos_and_never_marks_stale(self):
        rows, _ = ms.rank(self.sweep_records(), load_config()["scoring"], as_of=NOW, mode="sweep")
        by_url = {r["best_url"]: r for r in rows}
        self.assertEqual(by_url["https://example.test/github_repos/3"]["status"], "")
        half_life = float(load_config()["scoring"]["recency_half_life_months"])
        big = by_url["https://example.test/github_repos/1"]
        # percentile 1.0 decayed by 0.5 ** (months / half_life), plus the comment bonus: well below 1.
        self.assertLess(big["final_score"], 1.0 * 0.5 ** (13 / half_life) + 0.2)

    def test_sweep_ignores_a_kinds_map(self):
        recs = self.sweep_records()
        scoring = load_config()["scoring"]
        plain, _ = ms.rank(recs, scoring, as_of=NOW, mode="sweep")
        with_kinds, _ = ms.rank(recs, scoring, as_of=NOW, mode="sweep", kinds={"github_repos": "adoption"})
        self.assertEqual(plain, with_kinds)

    def _assert_describes_kinds(self, path: Path, stale_in: Path | None = None):
        text = path.read_text(encoding="utf-8")
        for kind in KIND_ORDER:
            self.assertIn(kind, text, f"{path.name} does not name the kind {kind}")
        self.assertRegex(text, r"(?i)block", f"{path.name} does not describe blocks")
        stale = (stale_in or path).read_text(encoding="utf-8")
        self.assertRegex(stale, r"\bstale\b", f"{(stale_in or path).name} does not mention status stale")

    def test_scoring_md_describes_kinds_and_blocks(self):
        self._assert_describes_kinds(ROOT / "docs" / "scoring.md")  # in CLAUDE.md before issue #89
        self.assertIn("KIND", (ROOT / "docs" / "scoring.md").read_text(encoding="utf-8"))
        self.assertIn("KIND", (ROOT / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertIn("`KIND` (one of `common.KINDS`", (ROOT / "docs" / "project.md").read_text(encoding="utf-8"))  # issue #168

    def test_readme_describes_kinds_and_blocks(self):
        self._assert_describes_kinds(ROOT / "README.md")

    def test_skill_md_describes_kinds_and_blocks(self):
        # The `stale` / `archived` line moved to references/sources.md ("Quoting each source's rows") in issue #169.
        self._assert_describes_kinds(ROOT / "docs" / "skill" / "SKILL.md",
                                     stale_in=ROOT / "docs" / "skill" / "references" / "sources.md")

    @unittest.skipUnless(INSTALLED_SKILL.exists(), "installed skill copy not present (CI)")
    def test_installed_skill_copy_is_identical(self):
        self.assertEqual(INSTALLED_SKILL.read_bytes(), (ROOT / "docs" / "skill" / "SKILL.md").read_bytes())


if __name__ == "__main__":
    unittest.main()
