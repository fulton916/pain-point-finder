# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #74 (less noise), one test per "Done when" line.

Every network source's search() is faked. IdeaExchange (ie) is local: where a line names the real CSV, the
real import_ideaexchange.search() reads data/ideaexchange.csv. No network, no .env."""

import contextlib
import copy
import io
import json
import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import collect_bluesky  # noqa: E402
import collect_youtube  # noqa: E402
import common  # noqa: E402
import merge_and_score as ms  # noqa: E402
import ppf  # noqa: E402
from common import make_record  # noqa: E402
from store import Store  # noqa: E402
from tests.test_intents import FixedDatetime  # noqa: E402

FETCHED = "2026-12-05T11:00:00+00:00"


def r(source, n, body, score=10, title=None, comments=2):
    return make_record(source=source, url=f"https://example.test/{source}/{n}",
                       title=title or f"{source} acceptance row {n}", body=body, score=score, comments=comments,
                       created_at="2026-10-01T00:00:00+00:00", last_activity="2026-10-01T00:00:00+00:00",
                       fetched_at=FETCHED)


# Fake answers for every network source. ie is not here: it is either faked by FAKE_IE or read for real.
FAKE = {
    "hn": [r("hackernews", 1, "A story about dashboards.", score=200, title="Dashboards keep breaking for us"),
           r("hackernews", 2, "I built a thing.", score=150, title="Show HN: A dashboard builder in one file"),
           r("hackernews", 3, "We launch today.", score=90, title="Launch HN: Acme (YC W26) dashboards for teams")],
    "gh": [r("github", 1, "The dashboard export fails.", score=30)],
    "se": [r("stackexchange", 1, "How do I export a dashboard?", score=12)],
    "rd": [r("reddit", 1, "Our dashboards are slow and nobody knows why.", score=40)],
    "gr": [r("github_repos", 1, "A dashboard toolkit.", score=900, comments="")],
    "gd": [r("github_discussions", 1, "Please add dashboard export to PDF.", score=8)],
    "as": [r("appstore", 1, "(2/5 stars) Dashboard crashes on open.", score=3)],
    "yt": [r("youtube", 1, "[Video (Channel)] This dashboard tutorial skipped the export step entirely.", score=25),
           r("youtube", 2, "[Video (Channel)] Great walkthrough of filters, the second half was the best part.", score=4)],
    "bs": [r("bluesky", 1, "Spent the whole morning rebuilding a dashboard that broke after the update.", score=6)],
}
FAKE_IE = [r("ideaexchange", 1, "An idea.", score=300, title="Export dashboards to PDF")]


def run(argv, real_ie=False, cfg=None, fake=None):
    """ppf.main(argv) with a fixed clock, an in-memory store, no .env and every source faked (ie too unless
    real_ie). cfg replaces config.yaml. Returns (exit code, stdout, short names whose search() was called)."""
    fake = FAKE if fake is None else fake
    called: list[str] = []
    out = io.StringIO()
    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.object(ppf, "datetime", FixedDatetime))
        stack.enter_context(mock.patch.object(common, "load_env"))
        stack.enter_context(mock.patch.dict(os.environ, {"GITHUB_TOKEN": "test-token-not-real"}))
        stack.enter_context(mock.patch.object(ppf, "Store", lambda path: Store(":memory:")))
        if cfg is not None:
            stack.enter_context(mock.patch.object(common, "load_config", lambda *a, **k: copy.deepcopy(cfg)))
        for short, mod in ppf.SOURCES.items():
            if short == "ie" and real_ie:
                real = mod.search

                def spy(*a, _real=real, **k):
                    called.append("ie")
                    return _real(*a, **k)
                stack.enter_context(mock.patch.object(mod, "search", side_effect=spy))
                continue

            def fake_search(*a, _short=short, **k):
                called.append(_short)
                rows = FAKE_IE if _short == "ie" else fake.get(_short, [])
                return [dict(x) for x in rows]
            stack.enter_context(mock.patch.object(mod, "search", side_effect=fake_search))
        stack.enter_context(contextlib.redirect_stdout(out))
        code = ppf.main(argv)
    return code, out.getvalue(), called


def compact_rows(text):
    """Row lines of compact output: they start with a label and a pipe."""
    return [ln for ln in text.splitlines() if re.match(r"^(Strong|Moderate|Anecdotal) \|", ln)]


class DoneWhen1_YtBsAreDiscussion(unittest.TestCase):
    def test_kinds_are_discussion_and_yt_bs_json_rows_all_in_per_kind_discussion(self):
        self.assertEqual(collect_youtube.KIND, "discussion")
        self.assertEqual(collect_bluesky.KIND, "discussion")
        code, text, called = run(["search", "dashboard", "--refresh", "--sources", "yt,bs", "--format", "json"])
        self.assertEqual(code, 0)
        self.assertEqual(sorted(called), ["bs", "yt"])
        res = json.loads(text)
        self.assertTrue(res["rows"])
        self.assertEqual(set(res["meta"]["per_kind"]), {"discussion"})
        self.assertEqual(res["meta"]["per_kind"]["discussion"]["rows"], len(res["rows"]))
        for row in res["rows"]:
            self.assertEqual(row["kind"], "discussion")


SAME = "I made a FREE dashboard template, grab it from my profile and tell me what you think of it!"
VARIANTS = [
    SAME + " https://promo.example/one",
    SAME.lower() + "   https://promo.example/two",
    SAME.upper().replace(" ", "  ") + "\n\nwww.promo.example/three",
    "  " + SAME.replace(" ", "\t", 3) + " ",
]


class DoneWhen2_RepeatedTextCollapse(unittest.TestCase):
    def scoring(self):
        return common.load_config()["scoring"]

    def test_four_yt_rows_differing_in_case_link_spacing_become_one_repeated_4_anecdotal(self):
        recs = [r("youtube", i, b, score=500 + i, comments=50) for i, b in enumerate(VARIANTS)]
        self.assertEqual(len({x["url"] for x in recs}), 4)
        rows, log = ms.rank(recs, self.scoring(), mode="search")
        self.assertEqual(len(rows), 1)
        self.assertIn("repeated (4)", rows[0]["status"])
        self.assertEqual(rows[0]["evidence_label"], "Anecdotal")
        self.assertEqual(rows[0]["raw_score"], 503)  # the highest score is kept
        self.assertEqual(sum(1 for m in log if m["reason"] == ms.REPEATED_REASON), 3)

    def test_four_gh_rows_with_the_same_bodies_stay_four(self):
        recs = [r("github", i, b, score=5 + i) for i, b in enumerate(VARIANTS)]
        rows, _ = ms.rank(recs, self.scoring(), mode="search")
        self.assertEqual(len(rows), 4)
        self.assertFalse(any("repeated" in x["status"] for x in rows))

    def test_two_yt_rows_with_different_bodies_stay_two(self):
        recs = [r("youtube", 1, SAME), r("youtube", 2, "This video finally explained how the filter panel works, thanks so much.")]
        rows, _ = ms.rank(recs, self.scoring(), mode="search")
        self.assertEqual(len(rows), 2)
        self.assertFalse(any("repeated" in x["status"] for x in rows))

    def test_collapse_is_logged_in_json_meta(self):
        fake = dict(FAKE, yt=[r("youtube", i, b, score=20 + i) for i, b in enumerate(VARIANTS)])
        code, text, _ = run(["search", "dashboard", "--refresh", "--sources", "yt", "--format", "json"], fake=fake)
        self.assertEqual(code, 0)
        meta = json.loads(text)["meta"]
        self.assertEqual(meta.get("repeated"), 3)
        self.assertEqual(len(meta.get("repeated_log", [])), 3)


class DoneWhen3_IdeaExchangeOnlyForItsTopic(unittest.TestCase):
    def test_dashboard_demand_compact_has_no_ideaexchange_rows_and_header_says_why(self):
        code, text, called = run(["search", "dashboard", "--refresh", "--intent", "demand", "--format", "compact"],
                                 real_ie=True)
        self.assertEqual(code, 0)
        self.assertNotIn("ie", called)
        self.assertFalse([ln for ln in compact_rows(text) if "| ideaexchange |" in ln])
        self.assertIn("ideaexchange skipped: no IdeaExchange topic word in the question", text)

    def test_salesforce_dashboard_demand_compact_includes_ideaexchange_rows(self):
        code, text, called = run(["search", "salesforce dashboard", "--refresh", "--intent", "demand",
                                  "--format", "compact"], real_ie=True)
        self.assertEqual(code, 0)
        self.assertIn("ie", called)
        self.assertTrue([ln for ln in compact_rows(text) if "| ideaexchange |" in ln], text)
        self.assertNotIn("ideaexchange skipped", text)

    def test_explicit_sources_ie_dashboard_since_20y_includes_ideaexchange_rows(self):
        code, text, called = run(["search", "dashboard", "--refresh", "--sources", "ie", "--since", "20y",
                                  "--format", "compact"], real_ie=True)
        self.assertEqual(code, 0)
        self.assertEqual(called, ["ie"])
        self.assertTrue([ln for ln in compact_rows(text) if "| ideaexchange |" in ln], text)
        self.assertNotIn("ideaexchange skipped", text)


class DoneWhen4_NonSalesforceMatchWords(unittest.TestCase):
    def cfg(self):
        cfg = copy.deepcopy(common.load_config())
        cfg["ideaexchange"]["match_words"] = ["widgetco"]
        return cfg

    def test_widgetco_export_asks_ie_and_salesforce_export_does_not(self):
        cfg = self.cfg()
        code, text, called = run(["search", "widgetco export", "--refresh", "--intent", "demand", "--format", "json"],
                                 cfg=cfg)
        self.assertEqual(code, 0)
        self.assertIn("ie", called)
        self.assertNotIn("skipped", json.loads(text)["meta"]["note"])
        code, text, called = run(["search", "salesforce export", "--refresh", "--intent", "demand", "--format", "json"],
                                 cfg=cfg)
        self.assertEqual(code, 0)
        self.assertNotIn("ie", called)
        self.assertIn("ideaexchange skipped", json.loads(text)["meta"]["note"])


class DoneWhen5_ReadmeSweepLegacyLine(unittest.TestCase):
    def test_readme_sweep_section_opens_with_the_legacy_line(self):
        lines = (ROOT / "README.md").read_text(encoding="utf-8").splitlines()
        start = next(i for i, ln in enumerate(lines) if ln.startswith("## ") and "sweep mode" in ln.lower())
        first = next(ln for ln in lines[start + 1:] if ln.strip())
        self.assertIn("legacy", first.lower())
        self.assertIn("kept working", first.lower())
        self.assertRegex(first.lower(), r"no sweep path|new sources get no sweep")


class DoneWhen6_DocsDescribeTheChanges(unittest.TestCase):
    def setUp(self):
        # Issue #89 moved these two parts out of CLAUDE.md.
        self.sources = (ROOT / "docs" / "sources.md").read_text(encoding="utf-8")
        self.scoring = (ROOT / "docs" / "scoring.md").read_text(encoding="utf-8")
        self.readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.skill = (ROOT / "docs" / "skill" / "SKILL.md").read_text(encoding="utf-8")

    def source_row(self, short):
        return next(ln for ln in self.sources.splitlines() if ln.startswith(f"| `{short}` |"))

    def test_sources_md_rows_and_scoring_md(self):
        self.assertIn("discussion", self.source_row("yt"))
        self.assertIn("discussion", self.source_row("bs"))
        self.assertIn("match_words", self.source_row("ie"))
        scoring = self.scoring.split("## Scoring", 1)[1].split("\n## ", 1)[0]
        self.assertIn("repeated_text_sources", scoring)
        self.assertRegex(scoring, r"exception to the #44")
        self.assertIn("keep_title_patterns", scoring)

    def test_readme_describes_the_changes(self):
        for word in ("repeated_text_sources", "match_words", "Show HN", "discussion"):
            self.assertIn(word, self.readme, word)

    def test_skill_describes_the_changes(self):
        self.assertIn("discussion", self.skill)
        self.assertIn("repeated", self.skill)
        self.assertRegex(self.skill, r"(?i)ie.{0,200}asked only when")
        self.assertIn("Show HN", self.skill)

    def test_installed_skill_copy_matches_docs_skill(self):
        installed = Path.home() / ".claude" / "skills" / "pain-point-finder" / "SKILL.md"
        if not installed.exists():
            self.skipTest("installed skill copy is missing")
        self.assertEqual(installed.read_text(encoding="utf-8"), self.skill)


class AddedScope_ShowHnKeptForSupply(unittest.TestCase):
    def hn_titles(self, extra):
        code, text, called = run(["search", "dashboard", "--refresh", "--sources", "hn", "--format", "json"] + extra)
        self.assertEqual(code, 0)
        return [x["title"] for x in json.loads(text)["rows"]]

    def test_show_hn_kept_with_supply_dropped_with_no_intent_and_with_pain(self):
        supply = self.hn_titles(["--intent", "supply"])
        self.assertTrue(any(t.startswith("Show HN:") for t in supply), supply)
        self.assertTrue(any(t.startswith("Launch HN:") for t in supply), supply)
        for extra in ([], ["--intent", "pain"]):
            with self.subTest(extra=extra):
                titles = self.hn_titles(extra)
                self.assertFalse(any(t.startswith(("Show HN:", "Launch HN:")) for t in titles), titles)
                self.assertIn("Dashboards keep breaking for us", titles)

    def test_compare_keeps_show_hn_too(self):
        self.assertTrue(any(t.startswith("Show HN:") for t in self.hn_titles(["--intent", "compare"])))


if __name__ == "__main__":
    unittest.main()
