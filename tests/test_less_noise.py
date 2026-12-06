# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Tests for issue #74 (less noise): YouTube and Bluesky rows are discussion, repeated comments fold into one
row, IdeaExchange is asked from an intent only for a question with one of its topic words, and the supply and
compare intents keep "Show HN:" posts. Every source call is faked: no network, no .env."""

import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import collect_bluesky  # noqa: E402
import collect_youtube  # noqa: E402
import merge_and_score as ms  # noqa: E402
import ppf  # noqa: E402
from common import load_config, make_record  # noqa: E402
from tests.test_intents import FAKE, rec, run_cli  # noqa: E402

SCORING = load_config()["scoring"]
FETCHED = "2026-12-05T11:00:00+00:00"


def row(source, n, body, score=5, title=None, url=None):
    return make_record(source=source, url=url or f"https://example.test/{source}/{n}", title=title or f"{source} row {n}",
                       body=body, score=score, comments=0, created_at="2026-10-01T00:00:00+00:00",
                       last_activity="2026-10-01T00:00:00+00:00", fetched_at=FETCHED)


PROMO = "Check out my channel for the best AI dashboard tips, link below!"
PROMO_COPIES = [
    f"{PROMO} https://spam.example/a",
    f"CHECK OUT my channel   for the best AI dashboard tips, link below! https://spam.example/b",
    f"check out my channel for the best ai dashboard tips,\nlink below! www.spam.example/c",
    f"  Check out my channel for the best AI dashboard tips, link below!   ",
]


class Kinds(unittest.TestCase):
    def test_youtube_and_bluesky_are_discussion(self):
        self.assertEqual(collect_youtube.KIND, "discussion")
        self.assertEqual(collect_bluesky.KIND, "discussion")

    def test_sources_yt_bs_json_rows_are_all_in_the_discussion_block(self):
        code, text, called = run_cli(["search", "exports", "--refresh", "--sources", "yt,bs", "--format", "json"])
        self.assertEqual(code, 0)
        self.assertEqual(sorted(called), ["bs", "yt"])
        result = json.loads(text)
        self.assertEqual(list(result["meta"]["per_kind"]), ["discussion"])
        self.assertEqual(result["meta"]["per_kind"]["discussion"]["rows"], len(result["rows"]))
        self.assertTrue(result["rows"])
        self.assertTrue(all(r["kind"] == "discussion" for r in result["rows"]))


class RepeatedText(unittest.TestCase):
    def rank(self, records):
        return ms.rank(records, SCORING, mode="search")

    def test_four_youtube_copies_become_one_anecdotal_row(self):
        scores = [3, 40, 7, 1]
        recs = [row("youtube", i, body, score) for i, (body, score) in enumerate(zip(PROMO_COPIES, scores))]
        rows, log = self.rank(recs)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "repeated (4)")
        self.assertEqual(rows[0]["evidence_label"], "Anecdotal")
        self.assertEqual(rows[0]["raw_score"], 40)  # the highest score is kept
        folds = [m for m in log if m["reason"] == "repeated_text"]
        self.assertEqual(len(folds), 3)
        self.assertTrue(all(m["kept_url"] == "https://example.test/youtube/1" for m in folds))

    def test_a_high_score_copy_is_still_capped_at_anecdotal(self):
        recs = [row("youtube", i, body, 5000) for i, body in enumerate(PROMO_COPIES)]
        rows, _ = self.rank(recs)
        self.assertEqual(rows[0]["evidence_label"], "Anecdotal")

    def test_four_github_rows_with_the_same_bodies_stay_four(self):
        recs = [row("github", i, body, 30) for i, body in enumerate(PROMO_COPIES)]
        rows, log = self.rank(recs)
        self.assertEqual(len(rows), 4)
        self.assertFalse([m for m in log if m["reason"] == "repeated_text"])
        self.assertTrue(all(r["status"] == "" for r in rows))

    def test_two_youtube_rows_with_different_bodies_stay_two(self):
        recs = [row("youtube", 1, PROMO), row("youtube", 2, "The dashboard export in this video failed for me every time.")]
        rows, _ = self.rank(recs)
        self.assertEqual(len(rows), 2)

    def test_bluesky_copies_fold_too(self):
        recs = [row("bluesky", i, body) for i, body in enumerate(PROMO_COPIES[:2])]
        rows, _ = self.rank(recs)
        self.assertEqual([r["status"] for r in rows], ["repeated (2)"])

    def test_short_bodies_never_fold(self):
        recs = [row("youtube", i, "Great video, thanks!") for i in range(3)]
        rows, _ = self.rank(recs)
        self.assertEqual(len(rows), 3)

    def test_the_youtube_video_label_does_not_keep_copies_apart(self):
        recs = [row("youtube", 1, f"[Video one (Chan A)] {PROMO}"), row("youtube", 2, f"[Video two (Chan B)] {PROMO}")]
        rows, _ = self.rank(recs)
        self.assertEqual(len(rows), 1)

    def test_a_video_title_with_brackets_still_folds(self):
        recs = [row("youtube", 1, f"[Salesforce [2024] Tutorial (ChanA)] {PROMO}"),
                row("youtube", 2, f"[Flow [Beginner] Guide (ChanB)] {PROMO}")]
        rows, _ = self.rank(recs)
        self.assertEqual([r["status"] for r in rows], ["repeated (2)"])

    def test_a_repeated_row_found_in_another_source_keeps_the_two_source_label(self):
        url = "https://example.test/shared"
        recs = [row("bluesky", 1, PROMO, url=url), row("bluesky", 2, PROMO_COPIES[0]),
                row("github", 1, "issue text", title="An issue", url=url)]
        rows, _ = self.rank(recs)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["evidence_label"], "Strong")
        self.assertIn("repeated (2)", rows[0]["status"])

    def test_same_text_in_two_sources_is_not_a_repeat(self):
        recs = [row("youtube", 1, PROMO), row("bluesky", 1, PROMO)]
        rows, _ = self.rank(recs)
        self.assertEqual(len(rows), 2)

    def test_sweep_mode_is_unchanged(self):
        recs = [row("youtube", i, body) for i, body in enumerate(PROMO_COPIES)]
        rows, _ = ms.rank(recs, SCORING, mode="sweep")
        self.assertEqual(len(rows), 4)

    def test_sources_not_listed_in_config_do_not_fold(self):
        scoring = {**copy.deepcopy(SCORING), "repeated_text_sources": []}
        recs = [row("youtube", i, body) for i, body in enumerate(PROMO_COPIES)]
        rows, _ = ms.rank(recs, scoring, mode="search")
        self.assertEqual(len(rows), 4)

    def test_a_misspelled_source_name_stops_the_search(self):
        scoring = {**copy.deepcopy(SCORING), "repeated_text_sources": ["youtub"]}
        with self.assertRaises(SystemExit) as cm:
            ms.validate_scoring(scoring, ppf.source_names())
        self.assertIn("repeated_text_sources", str(cm.exception))

    def test_meta_and_header_report_the_folds(self):
        fake = dict(FAKE, yt=[rec("youtube", i, 5, "2026-07-01T00:00:00+00:00", "2026-07-01T00:00:00+00:00")
                              for i in range(3)])
        for r, body in zip(fake["yt"], PROMO_COPIES):
            r["body"] = body
        import tests.test_intents as ti
        saved = ti.FAKE
        ti.FAKE = fake
        try:
            _, text, _ = run_cli(["search", "exports", "--refresh", "--sources", "yt", "--format", "json"])
            _, md, _ = run_cli(["search", "exports", "--refresh", "--sources", "yt"])
        finally:
            ti.FAKE = saved
        meta = json.loads(text)["meta"]
        self.assertEqual(meta["repeated"], 2)
        self.assertEqual(len(meta["repeated_log"]), 2)
        self.assertEqual(meta["merges"], 0)
        self.assertIn("2 repeated)", md)


def gate_cfg(words):
    cfg = load_config()
    cfg["ideaexchange"] = {**cfg["ideaexchange"], "match_words": words}
    return cfg


class IdeaExchangeGate(unittest.TestCase):
    def test_made_up_topic_word_asks_ie_and_salesforce_does_not(self):
        cfg = gate_cfg(["widgetco"])
        self.assertTrue(ppf.fits_question(cfg, "ie", "widgetco export"))
        self.assertFalse(ppf.fits_question(cfg, "ie", "salesforce export"))

    def test_whole_words_and_phrases(self):
        cfg = gate_cfg(["widget co"])
        self.assertTrue(ppf.fits_question(cfg, "ie", "Widget Co export"))
        self.assertFalse(ppf.fits_question(cfg, "ie", "widgetco export"))
        self.assertFalse(ppf.fits_question(gate_cfg(["apex"]), "ie", "apexlegends stats"))

    def test_no_list_means_no_rule_and_an_empty_list_means_never(self):
        cfg = load_config()
        cfg["ideaexchange"] = {k: v for k, v in cfg["ideaexchange"].items() if k != "match_words"}
        self.assertTrue(ppf.fits_question(cfg, "ie", "dashboard"))
        self.assertFalse(ppf.fits_question(gate_cfg([]), "ie", "salesforce dashboard"))

    def test_unquoted_yaml_words_are_refused(self):
        with self.assertRaises(ValueError):
            ppf.fits_question(gate_cfg([True]), "ie", "salesforce")

    def test_an_intent_without_sources_does_not_gate_the_default_list(self):
        import common
        cfg = load_config()
        cfg["search"]["default_sources"] = ["hn", "ie"]
        from unittest import mock
        with mock.patch.object(common, "load_config", return_value=cfg):
            _, _, called = run_cli(["search", "dashboard", "--refresh", "--intent", "trend"])
        self.assertIn("ie", called)

    def test_other_sources_always_fit(self):
        self.assertTrue(ppf.fits_question(gate_cfg(["widgetco"]), "rd", "anything at all"))

    def test_demand_intent_skips_ie_without_a_topic_word_and_says_why(self):
        code, text, called = run_cli(["search", "dashboard", "--refresh", "--intent", "demand", "--format", "json"])
        self.assertEqual(code, 0)
        self.assertNotIn("ie", called)
        meta = json.loads(text)["meta"]
        self.assertTrue(meta["per_source"]["ideaexchange"]["skipped"])
        self.assertIn("ideaexchange skipped: no IdeaExchange topic word in the question", meta["note"])
        self.assertNotIn("ideaexchange", meta["sources"])
        _, compact, _ = run_cli(["search", "dashboard", "--refresh", "--intent", "demand", "--format", "compact"])
        self.assertIn("ideaexchange skipped: no IdeaExchange topic word in the question", compact.splitlines()[1])

    def test_demand_intent_asks_ie_with_a_topic_word(self):
        _, _, called = run_cli(["search", "salesforce dashboard", "--refresh", "--intent", "demand"])
        self.assertIn("ie", called)

    def test_explicit_sources_ie_always_runs(self):
        _, _, called = run_cli(["search", "dashboard", "--refresh", "--intent", "demand", "--sources", "ie"])
        self.assertEqual(called, ["ie"])
        _, _, called = run_cli(["search", "dashboard", "--refresh", "--sources", "ie"])
        self.assertEqual(called, ["ie"])


SHOW = "Show HN: A dashboard builder for small teams"
LAUNCH = "Launch HN: Widgetco (YC W26) builds dashboards"


class ShowHnKeptForSupplyAndCompare(unittest.TestCase):
    def hn_rows(self, argv):
        import tests.test_intents as ti
        saved = ti.FAKE
        ti.FAKE = dict(FAKE, hn=[rec("hackernews", 1, 220, "2026-03-01T00:00:00+00:00", "", title=SHOW),
                                 rec("hackernews", 2, 90, "2026-03-01T00:00:00+00:00", "", title=LAUNCH),
                                 rec("hackernews", 3, 60, "2026-03-01T00:00:00+00:00", "")])
        try:
            _, text, _ = run_cli(argv + ["--refresh", "--format", "json"])
        finally:
            ti.FAKE = saved
        return [r["title"] for r in json.loads(text)["rows"] if r["sources"] == "hackernews"]

    def test_supply_keeps_show_hn(self):
        titles = self.hn_rows(["search", "dashboard builder", "--intent", "supply", "--sources", "hn"])
        self.assertIn(SHOW, titles)
        self.assertIn(LAUNCH, titles)

    def test_compare_keeps_show_hn(self):
        self.assertIn(SHOW, self.hn_rows(["search", "dashboard builder", "--intent", "compare", "--sources", "hn"]))

    def test_no_intent_and_pain_drop_show_hn(self):
        for argv in (["search", "dashboard builder", "--sources", "hn"],
                     ["search", "dashboard builder", "--intent", "pain", "--sources", "hn"],
                     ["search", "dashboard builder", "--intent", "pain"]):
            with self.subTest(argv=argv):
                titles = self.hn_rows(argv)
                self.assertNotIn(SHOW, titles)
                self.assertNotIn(LAUNCH, titles)
                self.assertTrue(titles)  # the other story is still there

    def test_pain_with_supply_keeps_them(self):
        self.assertIn(SHOW, self.hn_rows(["search", "dashboard builder", "--intent", "pain,supply", "--sources", "hn"]))

    def test_who_is_hiring_is_still_dropped_with_supply(self):
        hiring = "Ask HN: Who is hiring? (December 2026)"
        import tests.test_intents as ti
        saved = ti.FAKE
        ti.FAKE = dict(FAKE, hn=[rec("hackernews", 1, 220, "2026-03-01T00:00:00+00:00", "", title=hiring)])
        try:
            _, text, _ = run_cli(["search", "hiring", "--intent", "supply", "--sources", "hn", "--refresh", "--format", "json"])
        finally:
            ti.FAKE = saved
        self.assertEqual(json.loads(text)["rows"], [])

    def test_keep_patterns_come_from_config(self):
        cfg = load_config()
        for name in ("supply", "compare"):
            self.assertEqual(ppf.resolve_intents(cfg, name)["keep_title_patterns"], ["^Show HN:", "^Launch HN:"])
        self.assertEqual(ppf.resolve_intents(cfg, "pain")["keep_title_patterns"], [])

    def test_a_bad_keep_pattern_is_refused(self):
        cfg = {"search": {"intents": {"x": {"sources": ["hn"], "legend": "x", "keep_title_patterns": ["("]}}}}
        with self.assertRaises(ValueError):
            ppf.resolve_intents(cfg, "x")

    def test_keep_cancels_only_the_drop_it_overlaps(self):
        scoring = {**copy.deepcopy(SCORING), "drop_title_patterns": ["^Show HN:", "hiring"],
                   "keep_title_patterns": ["^Show HN:"]}
        recs = [row("hackernews", 1, "b", title="Show HN: A tool for runners"),
                row("hackernews", 2, "b", title="Show HN: Widgetco (we are hiring)")]
        rows, _ = ms.rank(recs, scoring, mode="search")
        self.assertEqual([r["title"] for r in rows], ["Show HN: A tool for runners"])

    def test_rank_keep_list_works_for_any_title(self):
        scoring = {**copy.deepcopy(SCORING), "drop_title_patterns": ["^Promo:"], "keep_title_patterns": ["^Promo: tool"]}
        recs = [row("github", 1, "a body", title="Promo: tool for runners"),
                row("github", 2, "a body", title="Promo: buy shoes")]
        rows, log = ms.rank(recs, scoring, mode="search")
        self.assertEqual([r["title"] for r in rows], ["Promo: tool for runners"])
        self.assertEqual([m["merged_title"] for m in log if m["reason"] == "dropped_title_pattern"], ["Promo: buy shoes"])


if __name__ == "__main__":
    unittest.main()
