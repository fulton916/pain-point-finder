# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Tests for `ppf.py search --intent` (issue #68).

The golden files in tests/data/intent_default/ hold the output of `ppf.py search "exports"` with no
--intent, made by the code before issue #68 (main at 0f735bc) with a fixed clock and faked sources. The
test below checks that the same command still prints exactly that. If a later issue changes the output
on purpose (new scoring, a new header line), make the files again with:

    python tests/test_intents.py --write-golden
"""

import contextlib
import io
import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import common  # noqa: E402
import ppf  # noqa: E402
from common import make_record  # noqa: E402
from store import Store  # noqa: E402

GOLDEN = Path(__file__).resolve().parent / "data" / "intent_default"
FIXED_NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=timezone.utc)


class FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return FIXED_NOW if tz else FIXED_NOW.replace(tzinfo=None)


def rec(source, n, score, created, active, status="", comments=3, title=None):
    return make_record(source=source, url=f"https://example.test/{source}/{n}",
                       title=title or f"{source} report {n} about exports failing",
                       body=f"Body of {source} {n}: the export stops halfway.", score=score, comments=comments,
                       created_at=created, last_activity=active, status=status,
                       fetched_at="2026-12-05T11:00:00+00:00")


# Fake answers per source short name. Covers every default source, an answered and a closed row, and one
# title shared by two sources (a cross-source merge).
FAKE = {
    "hn": [rec("hackernews", 1, 220, "2026-03-01T00:00:00+00:00", "", comments=180),
           rec("hackernews", 2, 15, "2025-01-10T00:00:00+00:00", "", comments=4)],
    "gh": [rec("github", 1, 140, "2025-06-01T00:00:00+00:00", "2026-11-01T00:00:00+00:00"),
           rec("github", 2, 9, "2025-02-01T00:00:00+00:00", "2025-09-01T00:00:00+00:00", status="closed"),
           rec("github", 3, 30, "2026-01-01T00:00:00+00:00", "2026-10-01T00:00:00+00:00",
               title="Export to CSV drops rows after ten thousand records")],
    "se": [rec("stackexchange", 1, 40, "2025-04-01T00:00:00+00:00", "2026-08-01T00:00:00+00:00", status="answered"),
           rec("stackexchange", 2, 3, "2026-02-01T00:00:00+00:00", "2026-02-02T00:00:00+00:00"),
           rec("stackexchange", 3, 12, "2026-05-01T00:00:00+00:00", "2026-06-01T00:00:00+00:00",
               title="Export to CSV drops rows after ten thousand records")],
    "rd": [rec("reddit", 1, 60, "2026-04-01T00:00:00+00:00", "2026-04-01T00:00:00+00:00", comments=45)],
    "gr": [rec("github_repos", 1, 900, "2024-01-01T00:00:00+00:00", "2026-11-20T00:00:00+00:00", comments="")],
    "yt": [rec("youtube", 1, 25, "2026-07-01T00:00:00+00:00", "2026-07-01T00:00:00+00:00")],
    "gd": [rec("github_discussions", 1, 12, "2026-03-01T00:00:00+00:00", "2026-09-01T00:00:00+00:00")],
    "as": [rec("appstore", 1, 7, "2026-06-01T00:00:00+00:00", "2026-06-01T00:00:00+00:00")],
    "ie": [rec("ideaexchange", 1, 300, "2024-05-01T00:00:00+00:00", "", status="Open")],
    "bs": [rec("bluesky", 1, 4, "2026-10-01T00:00:00+00:00", "2026-10-01T00:00:00+00:00")],
}


def run_cli(argv: list[str]) -> tuple[int, str, list[str]]:
    """Run `ppf.main(argv)` with the clock fixed, every source's search() faked, an in-memory store and no
    .env. Returns (exit code, stdout, the sources whose search() was called)."""
    called: list[str] = []
    out = io.StringIO()
    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.object(ppf, "datetime", FixedDatetime))
        stack.enter_context(mock.patch.object(common, "load_env"))
        stack.enter_context(mock.patch.dict(os.environ, {"GITHUB_TOKEN": "test-token-not-real"}))
        stack.enter_context(mock.patch.object(ppf, "Store", lambda path: Store(":memory:")))
        for short, mod in ppf.SOURCES.items():
            def fake(*a, _short=short, **k):
                called.append(_short)
                return [dict(r) for r in FAKE.get(_short, [])]
            stack.enter_context(mock.patch.object(mod, "search", side_effect=fake))
        stack.enter_context(contextlib.redirect_stdout(out))
        code = ppf.main(argv)
    return code, out.getvalue(), called


DEFAULT_RUNS = {
    "md": ["search", "exports", "--refresh"],
    "compact": ["search", "exports", "--refresh", "--format", "compact"],
    "json": ["search", "exports", "--refresh", "--format", "json"],
    "trend.md": ["search", "exports", "--refresh", "--trend"],
}


class NoIntentOutputUnchanged(unittest.TestCase):
    def test_output_without_intent_matches_the_pre_68_golden_files(self):
        for name, argv in DEFAULT_RUNS.items():
            with self.subTest(format=name):
                code, text, _ = run_cli(argv)
                self.assertEqual(code, 0)
                expected = (GOLDEN / f"{name}.txt").read_text(encoding="utf-8")
                self.assertEqual(text, expected)


class IntentPicksSourcesAndPrintsLegend(unittest.TestCase):
    def test_supply_howto_asks_the_union_of_their_sources_in_order(self):
        code, text, called = run_cli(["search", "exports", "--refresh", "--intent", "supply,howto", "--format", "json"])
        self.assertEqual(code, 0)
        cfg = common.load_config()["search"]["intents"]
        expected = list(dict.fromkeys(cfg["supply"]["sources"] + cfg["howto"]["sources"]))
        self.assertEqual(sorted(called), sorted(expected))
        meta = __import__("json").loads(text)["meta"]
        self.assertEqual(meta["sources"], [ppf.SOURCES[s].SOURCE for s in expected])
        self.assertEqual(meta["intents"], ["supply", "howto"])

    def test_legend_line_is_in_the_md_and_compact_header(self):
        cfg = common.load_config()["search"]["intents"]
        for fmt in ("md", "compact"):
            with self.subTest(format=fmt):
                _, text, _ = run_cli(["search", "exports", "--refresh", "--intent", "supply,howto", "--format", fmt])
                header = text.split("## ")[0]
                self.assertIn("Intent: supply, howto.", header)
                self.assertIn(cfg["supply"]["legend"], header)
                self.assertIn(cfg["howto"]["legend"], header)
                self.assertIn("Strong = widely used", header)

    def test_sources_flag_still_overrides_but_legend_stays(self):
        _, text, called = run_cli(["search", "exports", "--refresh", "--intent", "supply", "--sources", "se"])
        self.assertEqual(called, ["se"])
        self.assertIn("Strong = widely used", text)

    def test_intent_pain_asks_the_default_sources(self):
        _, _, called = run_cli(["search", "exports", "--refresh", "--intent", "pain"])
        self.assertEqual(sorted(called), sorted(common.load_config()["search"]["default_sources"]))

    def test_trend_intent_alone_uses_default_sources_and_adds_trend_lines(self):
        _, text, called = run_cli(["search", "exports", "--refresh", "--intent", "trend"])
        self.assertEqual(sorted(called), sorted(common.load_config()["search"]["default_sources"]))
        self.assertIn(ppf.TREND_HEADING, text)

    def test_trend_with_another_intent_uses_that_intents_sources(self):
        _, text, called = run_cli(["search", "exports", "--refresh", "--intent", "supply,trend"])
        self.assertEqual(sorted(called), sorted(common.load_config()["search"]["intents"]["supply"]["sources"]))
        self.assertIn(ppf.TREND_HEADING, text)

    def test_every_preset_in_config_resolves(self):
        cfg = common.load_config()
        for name in cfg["search"]["intents"]:
            with self.subTest(intent=name):
                r = ppf.resolve_intents(cfg, name)
                self.assertTrue(r["legend"][0])
        self.assertEqual(set(cfg["search"]["intents"]),
                         {"pain", "demand", "supply", "howto", "compare", "product", "trend"})


class HowtoDropsAnsweredWeight(unittest.TestCase):
    def rows(self, argv):
        _, text, _ = run_cli(argv + ["--format", "json"])
        return {r["best_url"]: r for r in __import__("json").loads(text)["rows"]}

    def test_answered_row_is_weighed_down_without_howto_and_not_with_it(self):
        url = "https://example.test/stackexchange/1"
        plain = self.rows(["search", "exports", "--refresh", "--sources", "se"])[url]
        howto = self.rows(["search", "exports", "--refresh", "--sources", "se", "--intent", "howto"])[url]
        self.assertEqual(plain["status"], "answered")
        self.assertEqual(howto["status"], "answered")  # the status is shown unchanged
        self.assertAlmostEqual(howto["final_score"], plain["final_score"] * 2, places=3)

    def test_with_status_weights_replaces_ignoring_case(self):
        scoring = {"status_weights": {"default": 1.0, "Answered": 0.5, "closed": 0.5}}
        out = ppf.with_status_weights(scoring, {"answered": 1.0})
        self.assertEqual(out["status_weights"], {"default": 1.0, "closed": 0.5, "answered": 1.0})
        self.assertEqual(scoring["status_weights"]["Answered"], 0.5)  # the config is not changed

    def test_other_intents_keep_the_answered_weight(self):
        cfg = common.load_config()
        for name in cfg["search"]["intents"]:
            if name != "howto":
                self.assertNotIn("answered", ppf.resolve_intents(cfg, name)["status_weights"])


class UnknownIntent(unittest.TestCase):
    def test_unknown_intent_exits_2_with_a_clear_message(self):
        with self.assertLogs(common.log, level="ERROR") as logs:
            code, text, called = run_cli(["search", "exports", "--intent", "pain,vibes"])
        self.assertEqual(code, 2)
        self.assertEqual(called, [])
        self.assertEqual(text, "")
        msg = " ".join(logs.output)
        self.assertIn("unknown intent 'vibes'", msg)
        self.assertIn("howto", msg)

    def test_empty_intent_exits_2(self):
        with self.assertLogs(common.log, level="ERROR"):
            code, _, _ = run_cli(["search", "exports", "--intent", " , "])
        self.assertEqual(code, 2)

    def test_malformed_preset_is_a_clear_error(self):
        cfg = {"search": {"intents": {"bad": {"sources": ["hn"], "legend": "x", "weights": {}}},
                          "default_sources": ["hn"]}}
        with self.assertRaisesRegex(ValueError, "search.intents.bad has unknown keys"):
            ppf.resolve_intents(cfg, "bad")
        cfg["search"]["intents"]["bad"] = {"sources": ["zz"], "legend": "x"}
        with self.assertRaisesRegex(ValueError, "unknown source 'zz'"):
            ppf.resolve_intents(cfg, "bad")
        cfg["search"]["intents"]["bad"] = {"sources": ["hn"]}
        with self.assertRaisesRegex(ValueError, "legend is missing"):
            ppf.resolve_intents(cfg, "bad")
        cfg["search"]["intents"]["bad"] = {"sources": ["hn"], "legend": "x", "status_weights": {"answered": -1}}
        with self.assertRaisesRegex(ValueError, "must be a number >= 0"):
            ppf.resolve_intents(cfg, "bad")
        cfg["search"]["intents"]["bad"] = {"sources": ["hn"], "legend": "x", "status_weights": {"answered": float("nan")}}
        with self.assertRaisesRegex(ValueError, "must be a number >= 0"):
            ppf.resolve_intents(cfg, "bad")
        cfg["search"]["intents"]["bad"] = {"sources": ["hn"], "legend": "x", "trend": "false"}
        with self.assertRaisesRegex(ValueError, "trend is 'false'; must be true or false"):
            ppf.resolve_intents(cfg, "bad")

    def test_preset_source_error_names_the_preset(self):
        cfg = {"search": {"intents": {"demand": {"sources": ["rd", "gdx"], "legend": "x"}}}}
        with self.assertRaisesRegex(ValueError, r"search.intents.demand.sources: unknown source 'gdx'"):
            ppf.resolve_intents(cfg, "demand")

    def test_intents_must_be_a_mapping(self):
        with self.assertRaisesRegex(ValueError, "search.intents must map"):
            ppf.resolve_intents({"search": {"intents": ["pain"]}}, "pain")

    def test_preset_names_match_ignoring_case(self):
        cfg = {"search": {"intents": {"HowTo": {"sources": ["se"], "legend": "x"}}}}
        self.assertEqual(ppf.resolve_intents(cfg, "howto")["sources"], ["se"])


if __name__ == "__main__":
    if "--write-golden" in sys.argv:
        GOLDEN.mkdir(parents=True, exist_ok=True)
        for name, argv in DEFAULT_RUNS.items():
            code, text, _ = run_cli(argv)
            (GOLDEN / f"{name}.txt").write_text(text, encoding="utf-8", newline="\n")
            print(f"wrote {name}.txt (exit {code}, {len(text)} chars)")
    else:
        unittest.main()
