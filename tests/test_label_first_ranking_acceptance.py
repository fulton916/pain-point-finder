# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #66: search ranking sorts by label first, then score; comment counts
can raise a label. One class per "Done when" line. No network: sources are fakes, the config is real.
Run:  python -m unittest tests.test_label_first_ranking_acceptance -v"""

from __future__ import annotations

import re
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import merge_and_score as ms  # noqa: E402
import ppf  # noqa: E402
from common import load_config, make_record  # noqa: E402

AS_OF = datetime(2026, 12, 5, tzinfo=timezone.utc)
ORDER = {"Strong": 0, "Moderate": 1, "Anecdotal": 2}


def iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat()


def record(source, url, title, score, comments="", days_ago=30, status="", as_of=AS_OF):
    when = iso(as_of - timedelta(days=days_ago))
    return make_record(source=source, url=url, title=title, body="body", score=score, comments=comments,
                       created_at=when, last_activity=when, status=status, fetched_at=iso(as_of))


def real_scoring() -> dict:
    return load_config()["scoring"]


def reddit_682(as_of=AS_OF):
    # Eleven months old: under the old percentile-only order its recency weight lost to a fresh Bluesky post.
    return record("reddit", "https://www.reddit.com/r/salesforce/comments/big682", "Flow error emails are useless",
                  682, comments=97, days_ago=335, as_of=as_of)


def bluesky_set(as_of=AS_OF):
    # A weak Bluesky set: the 5-like post is the top of its own source (percentile 1.0) and brand new.
    recs = [record("bluesky", "https://bsky.app/profile/a/post/top5", "Salesforce flows drive me mad today",
                   5, comments=0, days_ago=1, as_of=as_of)]
    for i in range(4):
        recs.append(record("bluesky", f"https://bsky.app/profile/a/post/{i}", f"Bluesky musing number {i} here",
                           i, comments=0, days_ago=2, as_of=as_of))
    return recs


class TestSearchOrderLabelThenScore(unittest.TestCase):
    """Done when: In search mode rows are sorted by label (Strong, Moderate, Anecdotal), then by final score."""

    def mixed_records(self):
        recs = []
        # GitHub issues: span the threshold tiers, some closed, various ages.
        for i, (score, status, days) in enumerate([(30, "open", 10), (25, "closed", 600), (8, "open", 5),
                                                   (6, "closed", 20), (1, "open", 1), (0, "open", 3),
                                                   (40, "open", 900)]):
            recs.append(record("github", f"https://github.com/o/r/issues/{i}", f"GitHub issue title {i} alpha",
                               score, comments=i, days_ago=days, status=status))
        for i, (score, comments, days) in enumerate([(3, 40, 300), (60, 5, 700), (1, 0, 2), (15, 2, 50)]):
            recs.append(record("reddit", f"https://www.reddit.com/r/x/comments/m{i}", f"Reddit thread {i} bravo",
                               score, comments=comments, days_ago=days))
        recs += bluesky_set()
        return recs

    def test_rows_sorted_by_label_then_final_score(self):
        all_rows, _ = ms.rank(self.mixed_records(), real_scoring(), as_of=AS_OF, mode="search")
        # Rows are grouped by kind first (issue #67), and Bluesky rows are discussion since issue #74, so the
        # label-then-score order holds inside each kind's block.
        for kind in dict.fromkeys(r["kind"] for r in all_rows):
            rows = [r for r in all_rows if r["kind"] == kind]
            labels = [r["evidence_label"] for r in rows]
            self.assertEqual(labels, sorted(labels, key=ORDER.__getitem__), f"labels out of order: {labels}")
            for label in ORDER:
                scores = [r["final_score"] for r in rows if r["evidence_label"] == label]
                self.assertEqual(scores, sorted(scores, reverse=True), f"{label} rows not ordered by final score")
            self.assertEqual([r["rank"] for r in rows], list(range(1, len(rows) + 1)))
        self.assertGreater(len({r["evidence_label"] for r in all_rows if r["kind"] == "complaint"}), 1,
                           "fixture should produce more than one label")

    def test_order_is_not_plain_final_score(self):
        # The fixture must be one where the old score-only order differs, or the test above proves nothing.
        rows, _ = ms.rank(self.mixed_records(), real_scoring(), as_of=AS_OF, mode="search")
        scores = [r["final_score"] for r in rows]
        self.assertNotEqual(scores, sorted(scores, reverse=True),
                            "fixture does not distinguish label-first from score-only order")


class TestReddit682BeatsBluesky5(unittest.TestCase):
    """Done when: A Reddit row (682 upvotes, 97 comments) and a Bluesky row (5 likes) in one result
    puts the Reddit row first."""

    def test_rank_puts_reddit_first(self):
        rows, _ = ms.rank([reddit_682()] + bluesky_set(), real_scoring(), as_of=AS_OF, mode="search")
        urls = [r["best_url"] for r in rows]
        reddit_i = urls.index("https://www.reddit.com/r/salesforce/comments/big682")
        bsky_i = urls.index("https://bsky.app/profile/a/post/top5")
        self.assertLess(reddit_i, bsky_i)
        self.assertEqual(rows[0]["best_url"], "https://www.reddit.com/r/salesforce/comments/big682")

    def test_through_ppf_search(self):
        """The same pair through ppf.run_search with fake source modules (no network)."""
        from store import Store

        now = datetime.now(timezone.utc)

        class Fake:
            def __init__(self, source, records):
                self.SOURCE, self.records = source, records

            def search(self, session, cfg, query, since, **options):
                return self.records

        ppf.SOURCES["fakerd66"] = Fake("reddit", [reddit_682(now)])
        ppf.SOURCES["fakebs66"] = Fake("bluesky", bluesky_set(now))
        store = Store(":memory:")
        try:
            result = ppf.run_search(cfg=load_config(), query="flow error emails", sources=["fakerd66", "fakebs66"],
                                    since_text="24m", refresh=True, limit=20, repos=None, title_only=None,
                                    store=store, session=object())
        finally:
            ppf.SOURCES.pop("fakerd66", None)
            ppf.SOURCES.pop("fakebs66", None)
            store.close()
        self.assertEqual(result["rows"][0]["best_url"], "https://www.reddit.com/r/salesforce/comments/big682")


class TestCommentThresholds(unittest.TestCase):
    """Done when: scoring.comment_thresholds exists for reddit and hackernews; label is the higher of
    score tier and comment tier (caps still apply); a low-score, many-comment Reddit row reaches Moderate."""

    def setUp(self):
        self.scoring = real_scoring()
        self.ct = self.scoring.get("comment_thresholds")

    def label(self, recs, scoring=None):
        rows, _ = ms.rank(recs, scoring or self.scoring, as_of=AS_OF, mode="search")
        return {r["best_url"]: r["evidence_label"] for r in rows}

    def test_config_has_reddit_and_hackernews(self):
        self.assertIsInstance(self.ct, dict)
        for source in ("reddit", "hackernews"):
            self.assertIn(source, self.ct)
            t = self.ct[source]
            self.assertLessEqual(float(t["moderate"]), float(t["strong"]))

    def test_low_score_many_comment_reddit_reaches_moderate(self):
        mod = float(self.ct["reddit"]["moderate"])
        low_score = float(self.scoring["source_thresholds"]["reddit"]["moderate"]) - 1
        many = record("reddit", "https://www.reddit.com/r/x/comments/many", "Low score many comments thread",
                      max(0, int(low_score)), comments=int(mod))
        few = record("reddit", "https://www.reddit.com/r/x/comments/few", "Low score few comments thread",
                     max(0, int(low_score)), comments=int(mod) - 1)
        labels = self.label([many, few])
        self.assertEqual(labels["https://www.reddit.com/r/x/comments/many"], "Moderate")
        self.assertEqual(labels["https://www.reddit.com/r/x/comments/few"], "Anecdotal")

    def test_low_score_many_comment_hackernews_reaches_moderate(self):
        mod = int(float(self.ct["hackernews"]["moderate"]))
        hn = record("hackernews", "https://news.ycombinator.com/item?id=1", "Low points busy discussion",
                    1, comments=mod)
        self.assertEqual(self.label([hn])["https://news.ycombinator.com/item?id=1"], "Moderate")

    def test_higher_of_the_two_tiers(self):
        # Score tier Moderate, comment tier Anecdotal: stays Moderate (comments never lower a label).
        s_mod = int(float(self.scoring["source_thresholds"]["reddit"]["moderate"]))
        r = record("reddit", "https://www.reddit.com/r/x/comments/hi", "High score no comments thread", s_mod,
                   comments=0)
        self.assertEqual(self.label([r])["https://www.reddit.com/r/x/comments/hi"], "Moderate")

    def test_caps_still_apply(self):
        strong_c = int(float(self.ct["reddit"]["strong"]))
        r = record("reddit", "https://www.reddit.com/r/x/comments/cap", "Huge comment thread capped", 0,
                   comments=strong_c * 5)
        self.assertEqual(self.scoring["label_caps"].get("reddit"), "Moderate")
        self.assertEqual(self.label([r])["https://www.reddit.com/r/x/comments/cap"], "Moderate")

    def test_comment_strong_reaches_strong_without_cap(self):
        s = dict(self.scoring)
        s["label_caps"] = {k: v for k, v in (self.scoring.get("label_caps") or {}).items() if k != "reddit"}
        strong_c = int(float(self.ct["reddit"]["strong"]))
        r = record("reddit", "https://www.reddit.com/r/x/comments/strong", "Huge comment thread uncapped", 0,
                   comments=strong_c)
        self.assertEqual(self.label([r], s)["https://www.reddit.com/r/x/comments/strong"], "Strong")


class TestSweepUnchanged(unittest.TestCase):
    """Done when: Sweep mode output is unchanged (existing sweep tests pass untouched)."""

    def test_sweep_still_orders_by_final_score_only(self):
        recs = []
        for i in range(20):
            recs.append(record("github", f"https://github.com/o/r/issues/{i}", f"Sweep issue number {i} text",
                               i, comments=i % 3, days_ago=10 + i * 40, status="closed" if i % 4 == 0 else "open"))
        rows, _ = ms.rank(recs, real_scoring(), as_of=AS_OF, mode="sweep")
        expected = sorted(rows, key=lambda r: (-r["final_score"], r["title"].lower(), r["best_url"]))
        self.assertEqual([r["best_url"] for r in rows], [r["best_url"] for r in expected])

    def test_sweep_labels_ignore_comment_thresholds(self):
        # A low-percentile Reddit row with many comments stays Anecdotal in sweep mode.
        recs = [record("reddit", f"https://www.reddit.com/r/x/comments/s{i}", f"Sweep reddit thread {i} text",
                       i * 10, comments=0) for i in range(1, 11)]
        recs.append(record("reddit", "https://www.reddit.com/r/x/comments/low", "Sweep low score busy thread",
                           0, comments=500))
        rows, _ = ms.rank(recs, real_scoring(), as_of=AS_OF, mode="sweep")
        label = {r["best_url"]: r["evidence_label"] for r in rows}["https://www.reddit.com/r/x/comments/low"]
        self.assertEqual(label, "Anecdotal")

    def test_existing_sweep_test_modules_present(self):
        for name in ("test_merge_and_score.py", "test_merge_and_score_extra.py"):
            self.assertTrue((ROOT / "tests" / name).exists(), name)


LABEL_FIRST = re.compile(r"label first|by (evidence )?label|ordered by evidence label", re.IGNORECASE)


class TestDocsDescribeNewOrder(unittest.TestCase):
    """Done when: the printed ranking note, docs/scoring.md, README and the skill describe the new order;
    the installed skill copy is identical to docs/skill/SKILL.md; full suite green."""

    INSTALLED = Path.home() / ".claude" / "skills" / "pain-point-finder" / "SKILL.md"

    def read(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def assert_label_first(self, text, where):
        self.assertRegex(text, LABEL_FIRST, f"{where} does not describe the label-first order")
        self.assertRegex(text, r"Strong[^.]{0,20}Moderate[^.]{0,20}Anecdotal", f"{where} does not name the label order")

    def test_printed_note(self):
        from store import Store

        class Fake:
            SOURCE = "reddit"

            def search(self, session, cfg, query, since, **options):
                return [reddit_682(datetime.now(timezone.utc))]

        ppf.SOURCES["fakenote66"] = Fake()
        store = Store(":memory:")
        try:
            result = ppf.run_search(cfg=load_config(), query="note check", sources=["fakenote66"], since_text="24m",
                                    refresh=True, limit=5, repos=None, title_only=None, store=store, session=object())
        finally:
            ppf.SOURCES.pop("fakenote66", None)
            store.close()
        note = result["meta"]["note"]
        self.assert_label_first(note, "meta.note")
        self.assertIn("comment_thresholds", note)
        self.assertIn(note.split(" Collected text")[0][:60], ppf.format_md(result))

    def test_scoring_md_and_claude_md(self):
        # CLAUDE.md points at docs/scoring.md; its short summary moved there too in issue #168.
        self.assertIn("Read `docs/scoring.md` before", self.read("CLAUDE.md"))
        text = self.read("docs/scoring.md")  # the full rules, moved out of CLAUDE.md in issue #89
        self.assert_label_first(text.split("## The steps in short", 1)[1], "docs/scoring.md, the steps in short")
        self.assert_label_first(text, "docs/scoring.md")
        self.assertIn("comment_thresholds", text)

    def test_readme(self):
        text = self.read("README.md")
        self.assert_label_first(text, "README.md")
        self.assertIn("comment_thresholds", text)

    def test_skill(self):
        text = self.read("docs/skill/SKILL.md")
        self.assert_label_first(text, "docs/skill/SKILL.md")
        text = self.read("docs/skill/references/output.md")
        self.assert_label_first(text, "docs/skill/references/output.md")
        self.assertIn("comment_thresholds", text)

    def test_old_score_only_wording_gone(self):
        for rel in ("README.md", "docs/skill/SKILL.md", "docs/skill/references/output.md"):
            self.assertNotIn("Rows are ordered by score within the result set, then recency", self.read(rel), rel)
            self.assertNotIn("Rows are ordered by score percentile within this result set", self.read(rel), rel)

    @unittest.skipUnless(INSTALLED.exists(), "installed skill copy not present on this machine (CI has none)")
    def test_installed_skill_identical(self):
        self.assertEqual(self.INSTALLED.read_bytes(), (ROOT / "docs" / "skill" / "SKILL.md").read_bytes(),
                         "docs/skill/SKILL.md and the ~/.claude/skills copy differ")


if __name__ == "__main__":
    unittest.main()
