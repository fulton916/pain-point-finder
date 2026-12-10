# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #80 (no Salesforce fallback for se/rd in search mode; trend leaves out skipped
and failed sources), one class per "Done when" line.

Written by the tester agent from the issue text. Everything runs through the command line (ppf.main) or the
collectors' own entry points, with requests.Session.get replaced by a fake that answers each endpoint with an
empty JSON page and records every request. No network, no .env, the store in memory."""

import contextlib
import copy
import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import collect_reddit  # noqa: E402
import collect_se  # noqa: E402
import common  # noqa: E402
import ppf  # noqa: E402
from store import Store  # noqa: E402

CFG = common.load_config()
SE_ENDPOINT = CFG["stackexchange"]["endpoint"]
RD_POSTS = CFG["reddit"]["endpoint"]
RD_NAMES = CFG["reddit"]["subreddit_search_endpoint"]
HN_ENDPOINT = CFG["hackernews"]["endpoint"] if "hackernews" in CFG else "https://hn.algolia.com/api/v1/search"
SE_NOTE = ("stackexchange skipped: no word in stackexchange.sites matched the question; "
           "pass --site <name> to ask it.")


class FakeResponse:
    def __init__(self, data, status=200):
        self._data = data
        self.status_code = status
        self.headers = {}
        self.reason = "OK" if status == 200 else "Error"
        self.text = json.dumps(data)

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)


class FakeWeb:
    """Answers every GET with an empty page for its endpoint and keeps (url, params) of each request.
    `fail` maps a URL prefix to an HTTP status to send instead (a 4xx is not retried by get_json)."""

    def __init__(self, fail=None):
        self.calls: list[tuple[str, dict]] = []
        self.fail = fail or {}

    def get(self, session, url, params=None, headers=None, timeout=None, **kw):
        self.calls.append((url, dict(params or {})))
        for prefix, status in self.fail.items():
            if url.startswith(prefix):
                return FakeResponse({"error": "Timeout. Maybe slow down a bit" if status == 422 else "test"}, status)
        if url.startswith(SE_ENDPOINT):
            return FakeResponse({"items": [], "has_more": False, "quota_remaining": 9999})
        if url.startswith(RD_NAMES):
            return FakeResponse({"data": []})
        if url.startswith(RD_POSTS):
            return FakeResponse({"data": []})
        if "algolia" in url:
            return FakeResponse({"hits": [], "nbPages": 0})
        if "api.github.com" in url:
            return FakeResponse({"total_count": 0, "items": []})
        return FakeResponse({})

    def to(self, prefix):
        return [(u, p) for u, p in self.calls if u.startswith(prefix)]


def run(argv, cfg=None, web=None, store=None, env=None):
    """ppf.main(argv) with the fake web, no .env, an in-memory store (shared when `store` is given) and no
    sleeping. Returns (exit code, stdout, web)."""
    web = web or FakeWeb()
    cfg = cfg if cfg is not None else CFG
    store = store or Store(":memory:")
    out = io.StringIO()
    environ = {"GITHUB_TOKEN": "", "YOUTUBE_API_KEY": "", "STACKEXCHANGE_KEY": ""}
    environ.update(env or {})
    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.object(common, "load_env"))
        stack.enter_context(mock.patch.object(common, "load_config", lambda *a, **k: copy.deepcopy(cfg)))
        stack.enter_context(mock.patch.dict(os.environ, environ))
        stack.enter_context(mock.patch.object(store, "close"))
        stack.enter_context(mock.patch.object(ppf, "Store", lambda path: store))
        stack.enter_context(mock.patch("time.sleep"))
        stack.enter_context(mock.patch("requests.Session.get", autospec=True, side_effect=web.get))
        stack.enter_context(contextlib.redirect_stdout(out))
        code = ppf.main(argv)
    return code, out.getvalue(), web


def run_json(argv, **kw):
    code, text, web = run(argv + ["--format", "json"], **kw)
    return code, json.loads(text), web


class DoneWhen1_StackExchangeSkipsWithoutASite(unittest.TestCase):
    """Done when: "sourdough widget" with no --site skips se with the note; with --site cooking it asks
    cooking; "salesforce flow error" still asks salesforce through the map. A made-up config
    (stackexchange.sites: {widgetco: widgetco}) asks widgetco for "widgetco export" and skips se for
    "gizmo export"."""

    def test_sourdough_widget_without_site_skips_se_with_the_note(self):
        code, res, web = run_json(["search", "sourdough widget", "--sources", "se", "--refresh"])
        self.assertEqual(code, 0)
        self.assertEqual(web.to(SE_ENDPOINT), [], "no Stack Exchange request may be sent")
        ps = res["meta"]["per_source"]["stackexchange"]
        self.assertTrue(ps.get("skipped"))
        self.assertNotIn("error", ps)
        self.assertEqual(ps["note"], SE_NOTE)
        self.assertIn(SE_NOTE, res["meta"]["note"])

    def test_sourdough_widget_skip_note_in_markdown_header(self):
        code, text, _ = run(["search", "sourdough widget", "--sources", "se", "--refresh", "--format", "md"])
        self.assertEqual(code, 0)
        self.assertIn("stackexchange skipped: no word in stackexchange.sites matched the question", text)
        self.assertIn("pass --site <name> to ask it", text)
        self.assertNotIn("salesforce.stackexchange.com", text)

    def test_sourdough_widget_skips_se_when_from_the_defaults(self):
        code, res, web = run_json(["search", "sourdough widget", "--refresh"])
        self.assertIn("se", CFG["search"]["default_sources"])
        self.assertEqual(web.to(SE_ENDPOINT), [])
        self.assertTrue(res["meta"]["per_source"]["stackexchange"].get("skipped"))

    def test_sourdough_widget_skips_se_when_from_an_intent(self):
        code, res, web = run_json(["search", "sourdough widget", "--intent", "howto", "--refresh"])
        self.assertEqual(web.to(SE_ENDPOINT), [])
        self.assertTrue(res["meta"]["per_source"]["stackexchange"].get("skipped"))

    def test_site_cooking_asks_cooking(self):
        code, res, web = run_json(["search", "sourdough widget", "--sources", "se", "--site", "cooking", "--refresh"])
        self.assertEqual(code, 0)
        sites = {p.get("site") for _, p in web.to(SE_ENDPOINT)}
        self.assertEqual(sites, {"cooking"})
        self.assertFalse(res["meta"]["per_source"]["stackexchange"].get("skipped"))

    def test_salesforce_flow_error_asks_salesforce_through_the_map(self):
        code, res, web = run_json(["search", "salesforce flow error", "--sources", "se", "--refresh"])
        self.assertEqual(code, 0)
        self.assertEqual({p.get("site") for _, p in web.to(SE_ENDPOINT)}, {"salesforce"})
        self.assertIn("site map in config.yaml matched 'salesforce'", res["meta"]["per_source"]["stackexchange"]["note"])

    def test_made_up_config_widgetco_asks_widgetco_and_gizmo_skips(self):
        cfg = copy.deepcopy(CFG)
        cfg["stackexchange"]["sites"] = {"widgetco": "widgetco"}
        code, res, web = run_json(["search", "widgetco export", "--sources", "se", "--refresh"], cfg=cfg)
        self.assertEqual({p.get("site") for _, p in web.to(SE_ENDPOINT)}, {"widgetco"})
        code, res, web = run_json(["search", "gizmo export", "--sources", "se", "--refresh"], cfg=cfg)
        self.assertEqual(web.to(SE_ENDPOINT), [])
        self.assertEqual(res["meta"]["per_source"]["stackexchange"]["note"], SE_NOTE)

    def test_skip_is_not_a_failure_and_not_cached(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        for _ in range(2):
            code, res, web = run_json(["search", "sourdough widget", "--sources", "se"], store=store)
            ps = res["meta"]["per_source"]["stackexchange"]
            self.assertTrue(ps.get("skipped"))
            self.assertFalse(ps["from_cache"], "a skip must never be served from the cache")
        self.assertEqual(code, 0, "a skipped source alone is not a failure exit")
        rows = store.conn.execute("SELECT COUNT(*) FROM queries WHERE source = 'stackexchange'").fetchone()[0]
        self.assertEqual(rows, 0, "a skipped source must not be logged as a cacheable empty answer")

    def test_no_salesforce_word_in_the_se_and_rd_search_code(self):
        """Issue: "No Salesforce word in code. Use the existing config data only." Checked on string literals
        that are not docstrings (a docstring example names a site to explain the rule)."""
        import ast
        for mod in ("collect_se.py", "collect_reddit.py", "ppf.py"):
            tree = ast.parse((ROOT / mod).read_text(encoding="utf-8"))
            docstrings = set()
            for node in ast.walk(tree):
                # --help examples ("e.g. salesforce, cooking") name a site, they do not pick one; the help
                # text's description of the fallback is checked in test_help_text_names_no_fallback.
                if isinstance(node, ast.keyword) and node.arg == "help":
                    for sub in ast.walk(node.value):
                        docstrings.add(id(sub))
                if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
                    body = getattr(node, "body", [])
                    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                        docstrings.add(id(body[0].value))
            hits = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
                    and id(n) not in docstrings and "salesforce" in n.value.lower()]
            self.assertEqual(hits, [], f"{mod} has a Salesforce string literal: {hits}")


    def test_help_text_names_no_fallback(self):
        """--site and --subreddits help must not say a search falls back to the config defaults."""
        help_text = " ".join(ppf.build_parser()._subparsers._group_actions[0].choices["search"].format_help().split())
        self.assertNotIn("else stackexchange.site;", help_text)
        self.assertNotIn("else reddit.subreddits;", help_text)

class DoneWhen2_RedditSkipsWithoutSubreddits(unittest.TestCase):
    """Done when: with the topic map empty for the question and the name search mocked to find nothing, rd is
    skipped with the note and no request is sent for posts; with --subreddits it runs. Sweep mode still uses
    reddit.subreddits and stackexchange.site."""

    def test_nothing_found_skips_rd_with_the_note_and_no_posts_request(self):
        code, res, web = run_json(["search", "gizmo widget", "--sources", "rd", "--refresh"])
        self.assertEqual(code, 0)
        self.assertTrue(web.to(RD_NAMES), "the name search should have been asked")
        self.assertEqual(web.to(RD_POSTS), [], "no posts request may be sent")
        ps = res["meta"]["per_source"]["reddit"]
        self.assertTrue(ps.get("skipped"))
        self.assertNotIn("error", ps)
        self.assertTrue(ps["note"].startswith("reddit skipped:"), ps["note"])
        self.assertIn("found no", ps["note"])  # today's reason is kept
        self.assertIn("--subreddits", ps["note"])
        for sub in CFG["reddit"]["subreddits"]:
            self.assertNotIn(sub, ps["note"])

    def test_name_search_refused_keeps_that_reason(self):
        web = FakeWeb(fail={RD_NAMES: 422})
        code, res, web = run_json(["search", "gizmo widget", "--sources", "rd", "--refresh"], web=web)
        self.assertEqual(web.to(RD_POSTS), [])
        ps = res["meta"]["per_source"]["reddit"]
        self.assertTrue(ps.get("skipped"), ps)
        self.assertIn("refused", ps["note"])
        self.assertIn("--subreddits", ps["note"])

    def test_name_search_not_configured_keeps_that_reason(self):
        cfg = copy.deepcopy(CFG)
        cfg["reddit"].pop("subreddit_search_endpoint")
        code, res, web = run_json(["search", "gizmo widget", "--sources", "rd", "--refresh"], cfg=cfg)
        self.assertEqual(web.calls, [])
        ps = res["meta"]["per_source"]["reddit"]
        self.assertTrue(ps.get("skipped"))
        self.assertIn("not configured", ps["note"])
        self.assertIn("--subreddits", ps["note"])

    def test_with_subreddits_it_runs(self):
        code, res, web = run_json(["search", "gizmo widget", "--sources", "rd", "--subreddits", "gizmos",
                                   "--refresh"])
        self.assertEqual(code, 0)
        self.assertEqual(web.to(RD_NAMES), [])
        subs = {p.get("subreddit") for _, p in web.to(RD_POSTS)}
        self.assertEqual(subs, {"gizmos"})
        ps = res["meta"]["per_source"]["reddit"]
        self.assertFalse(ps.get("skipped"))
        self.assertNotIn("error", ps)

    def test_rd_skip_is_not_cached(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        for _ in range(2):
            code, res, web = run_json(["search", "gizmo widget", "--sources", "rd"], store=store)
            self.assertFalse(res["meta"]["per_source"]["reddit"]["from_cache"])
            self.assertTrue(res["meta"]["per_source"]["reddit"].get("skipped"))
            self.assertTrue(web.to(RD_NAMES), "the second run must ask again, not serve a cached skip")

    def test_reddit_sweep_still_uses_reddit_subreddits(self):
        cfg = copy.deepcopy(CFG)
        cfg["keywords"] = ["export"]
        web = FakeWeb()
        with mock.patch.object(collect_reddit, "load_config", return_value=cfg), \
             mock.patch.object(collect_reddit, "setup_logging"), \
             mock.patch.object(collect_reddit, "write_jsonl", return_value=0), \
             mock.patch("time.sleep"), \
             mock.patch("requests.Session.get", autospec=True, side_effect=web.get):
            self.assertEqual(collect_reddit.main([]), 0)
        self.assertEqual(web.to(RD_NAMES), [])
        asked = [p.get("subreddit") for _, p in web.to(RD_POSTS)]
        self.assertEqual(sorted(set(asked)), sorted(str(s) for s in cfg["reddit"]["subreddits"]))

    def test_stackexchange_sweep_still_uses_stackexchange_site(self):
        cfg = copy.deepcopy(CFG)
        web = FakeWeb()
        with mock.patch.object(collect_se, "load_config", return_value=cfg), \
             mock.patch.object(collect_se, "load_env"), mock.patch.object(collect_se, "setup_logging"), \
             mock.patch.object(collect_se, "write_jsonl", return_value=0), \
             mock.patch.dict(os.environ, {"STACKEXCHANGE_KEY": ""}), \
             mock.patch("time.sleep"), \
             mock.patch("requests.Session.get", autospec=True, side_effect=web.get):
            self.assertEqual(collect_se.main([]), 0)
        self.assertTrue(web.to(SE_ENDPOINT))
        self.assertEqual({p.get("site") for _, p in web.to(SE_ENDPOINT)}, {cfg["stackexchange"]["site"]})


class DoneWhen3_TrendLeavesOutSkippedAndFailed(unittest.TestCase):
    """Done when: trend_buckets / meta.trend have no entry for a skipped or failed source and keep a zero line
    for a source that answered with 0 records."""

    @classmethod
    def setUpClass(cls):
        # hn answers with 0 records; se is skipped (no site); rd is skipped (nothing found); gd is skipped (no
        # token); yt is skipped (no key); gh fails (HTTP 401, not retried).
        web = FakeWeb(fail={"https://api.github.com/search/issues": 401})
        cls.code, cls.text, cls.web = run(["search", "sourdough widget", "--sources", "hn,gh,se,rd,gd,yt",
                                           "--trend", "--refresh", "--format", "json"], web=web)
        cls.res = json.loads(cls.text)
        cls.meta = cls.res["meta"]

    def test_setup_has_the_states_expected(self):
        ps = self.meta["per_source"]
        self.assertEqual(ps["hackernews"]["records"], 0)
        self.assertNotIn("error", ps["hackernews"])
        self.assertFalse(ps["hackernews"].get("skipped"))
        self.assertIn("error", ps["github"])
        for name in ("stackexchange", "reddit", "github_discussions", "youtube"):
            self.assertTrue(ps[name].get("skipped"), f"{name}: {ps[name]}")
            self.assertNotIn("error", ps[name])

    def test_meta_trend_has_only_the_source_that_answered(self):
        self.assertEqual(list(self.meta["trend"]), ["hackernews"])
        self.assertNotIn("github", self.meta.get("trend_outside", {}))
        for name in ("stackexchange", "reddit", "github_discussions", "youtube"):
            self.assertNotIn(name, self.meta.get("trend_outside", {}))

    def test_answered_with_zero_keeps_its_zero_line(self):
        counts = self.meta["trend"]["hackernews"]
        self.assertTrue(counts)
        self.assertEqual(set(counts.values()), {0})

    def test_ie_gate_skip_has_no_trend_line(self):
        code, res, web = run_json(["search", "gizmo widget", "--intent", "demand,trend", "--subreddits", "gizmos",
                                   "--refresh"])
        ps = res["meta"]["per_source"]
        self.assertTrue(ps["ideaexchange"].get("skipped"))
        self.assertNotIn("ideaexchange", res["meta"]["trend"])
        self.assertIn("reddit", res["meta"]["trend"])  # answered with 0 records: zero line kept
        self.assertEqual(set(res["meta"]["trend"]["reddit"].values()), {0})

    def test_trend_lines_in_markdown_header(self):
        code, text, _ = run(["search", "sourdough widget", "--sources", "hn,se", "--trend", "--refresh",
                             "--format", "md"])
        trend_lines = [ln.removeprefix("- ") for ln in text.splitlines()
                       if ln.removeprefix("- ").startswith(("hackernews:", "stackexchange:"))]
        self.assertEqual(len(trend_lines), 1, trend_lines)
        self.assertTrue(trend_lines[0].startswith("hackernews:"))


class DoneWhen4_Docs(unittest.TestCase):
    """Done when: docs/sources.md (rows for se and rd), docs/scoring.md (Output), README and the skill describe the
    change. (Issue #89 moved these parts out of CLAUDE.md and SKILL.md.)
    (The byte-identical copy at ~/.claude/skills is outside the repo and not checked here.)"""

    def read(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def row(self, text, short):
        return next(ln for ln in text.splitlines() if ln.startswith(f"| `{short}` |"))

    def test_sources_md_se_and_rd_rows(self):
        text = self.read("docs/sources.md")
        se, rd = self.row(text, "se"), self.row(text, "rd")
        self.assertNotIn("else `salesforce`", se)
        self.assertIn("stackexchange skipped", se)
        self.assertIn("--site", se)
        self.assertIn("reddit skipped", rd)
        self.assertIn("--subreddits", rd)
        self.assertNotRegex(rd, r"else `reddit\.subreddits`")

    def test_scoring_md_output_says_trend_leaves_out_skipped_and_failed(self):
        text = self.read("docs/scoring.md")
        output = text[text.index("5. **Output.**"):]
        self.assertRegex(output, r"skipped or failed source has none")
        self.assertIn("zero line", output)

    def test_readme_describes_both_skips_and_trend(self):
        text = self.read("README.md")
        self.assertIn("stackexchange skipped: no word in stackexchange.sites matched the question", text)
        self.assertIn("reddit skipped: no topic in config.yaml matched", text)
        self.assertNotIn("`reddit.subreddits` (the Salesforce list), when the name search found nothing", text)
        self.assertRegex(text, r"\"skipped\": true")

    def test_skill_describes_both_skips_and_trend(self):
        text = self.read("docs/skill/references/flags.md")
        self.assertIn("stackexchange skipped: no word in stackexchange.sites matched the question", text)
        self.assertIn("reddit skipped: no topic in config.yaml matched", text)
        self.assertIn("a skipped or failed source has none", self.read("docs/skill/references/output.md"))

    def test_skill_no_longer_describes_the_old_fallback(self):
        text = "\n".join(p.read_text(encoding="utf-8") for p in sorted((ROOT / "docs" / "skill").rglob("*.md")))
        self.assertNotIn("fell back to salesforce.stackexchange.com", text)
        self.assertNotIn("fell back to the Salesforce list", text)
        self.assertNotIn("(config default: no word in stackexchange.sites matched)", text)


if __name__ == "__main__":
    unittest.main()
