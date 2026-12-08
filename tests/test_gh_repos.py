# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Unit tests for the GitHub repositories source (issue #62): the search string, the request, record
mapping, the archived status and its weight, forks, paging, the missing token, the label cap, the
attribution line, registration in ppf and the doctor line. No network: the session is faked."""

import unittest
from datetime import datetime, timezone
from unittest import mock

import collect_gh
import collect_gh_repos as gr
import doctor
import merge_and_score
import ppf
from common import FIELDS, load_config, validate_record

SINCE = datetime(2026, 6, 5, tzinfo=timezone.utc)
FETCHED = "2026-12-05T00:00:00+00:00"
CFG = {"github_repos": {"endpoint": "https://api.github.com/search/repositories", "per_page": 100,
                        "max_pages": 1, "delay_seconds": 0, "body_max_chars": 500}}


def repo(name="nextlevelbuilder/ui-ux-pro-max-skill", stars=159074, archived=False, fork=False,
         description="An AI skill that provides design intelligence", language="Python",
         topics=("claude", "design"), created="2025-01-10T00:00:00Z", pushed="2026-12-05T13:06:21Z") -> dict:
    return {"full_name": name, "html_url": f"https://github.com/{name}", "description": description,
            "stargazers_count": stars, "archived": archived, "fork": fork, "language": language,
            "topics": list(topics), "created_at": created, "pushed_at": pushed, "open_issues_count": 40}


class FakeResponse:
    def __init__(self, data, status=200):
        self.status_code = status
        self._data = data
        self.headers = {}
        self.text = ""
        self.reason = "OK"

    def json(self):
        return self._data

    def raise_for_status(self):
        pass


class FakeSession:
    def __init__(self, pages):
        self.pages = list(pages)
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": dict(params or {}), "headers": dict(headers or {})})
        return FakeResponse(self.pages.pop(0) if self.pages else {"total_count": 0, "items": []})


class QueryTests(unittest.TestCase):
    def test_words_and_pushed_since(self):
        self.assertEqual(gr.build_search_query("design skill claude", SINCE), "design skill claude pushed:>=2026-06-05")

    def test_quotes_dropped_spaces_squeezed(self):
        self.assertEqual(gr.build_search_query('  "design"   skill ', None), "design skill")

    def test_empty_and_too_long_raise(self):
        with self.assertRaises(ValueError):
            gr.build_search_query("  ", SINCE)
        with self.assertRaises(ValueError):
            gr.build_search_query("x" * 300, SINCE)


class RequestTests(unittest.TestCase):
    def test_request_params_sort_by_stars(self):
        s = FakeSession([{"total_count": 1, "items": [repo()]}])
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "tok"}):
            recs = gr.search(s, CFG, "design skill claude", SINCE, info=[], notes=[])
        self.assertEqual(len(s.calls), 1)
        p = s.calls[0]["params"]
        self.assertEqual(s.calls[0]["url"], "https://api.github.com/search/repositories")
        self.assertEqual((p["q"], p["sort"], p["order"], p["per_page"]),
                         ("design skill claude pushed:>=2026-06-05", "stars", "desc", 100))
        self.assertEqual(s.calls[0]["headers"]["Authorization"], "Bearer tok")
        self.assertEqual(len(recs), 1)

    def test_pages_stop_at_max_pages(self):
        cfg = {"github_repos": dict(CFG["github_repos"], max_pages=2)}
        first = {"total_count": 500, "items": [repo(name=f"a/r{i}", stars=1000 - i) for i in range(100)]}
        second = {"total_count": 500, "items": [repo(name=f"b/r{i}", stars=500 - i) for i in range(100)]}
        s = FakeSession([first, second, first])
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "tok"}):
            recs = gr.search(s, cfg, "x", SINCE, info=[], notes=[])
        self.assertEqual(len(s.calls), 2)
        self.assertEqual(s.calls[1]["params"]["page"], 2)
        self.assertEqual(len(recs), 200)

    def test_repo_pushed_before_the_window_is_dropped(self):
        s = FakeSession([{"total_count": 2, "items": [repo(name="a/new"), repo(name="a/old", pushed="2026-06-04T23:59:59Z")]}])
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "tok"}):
            recs = gr.search(s, CFG, "x", SINCE, info=[], notes=[])
        self.assertEqual([r["title"] for r in recs], ["a/new"])

    def test_no_token_runs_unauthenticated_and_says_so(self):
        s = FakeSession([{"total_count": 1, "items": [repo()]}])
        info = []
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": ""}):
            recs = gr.search(s, CFG, "x", SINCE, info=[], notes=info)
        self.assertNotIn("Authorization", s.calls[0]["headers"])
        self.assertEqual(len(recs), 1)
        self.assertEqual(info, [collect_gh.NO_TOKEN + "."])

    def test_fork_true_in_the_question_keeps_forks(self):
        s = FakeSession([{"total_count": 1, "items": [repo(name="a/fork", fork=True)]}])
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "tok"}):
            recs = gr.search(s, CFG, "design fork:true", SINCE, info=[], notes=[])
        self.assertEqual([r["title"] for r in recs], ["a/fork"])

    def test_window_start_is_the_utc_date(self):
        from datetime import timedelta
        local = datetime(2026, 6, 5, 1, 0, tzinfo=timezone(timedelta(hours=5)))  # 2026-06-04 20:00 UTC
        self.assertEqual(gr.build_search_query("x", local), "x pushed:>=2026-06-04")


class RecordTests(unittest.TestCase):
    def test_mapping(self):
        rec = gr.to_record(repo(), FETCHED, 500)
        self.assertEqual(list(rec), FIELDS)
        self.assertEqual(validate_record(rec), [])
        self.assertEqual(rec["source"], "github_repos")
        self.assertEqual(rec["title"], "nextlevelbuilder/ui-ux-pro-max-skill")
        self.assertEqual(rec["url"], "https://github.com/nextlevelbuilder/ui-ux-pro-max-skill")
        self.assertEqual(rec["score"], 159074)
        self.assertEqual(rec["comments"], "")  # open issues are not comments
        self.assertEqual(rec["views"], "")
        self.assertEqual(rec["created_at"], "2025-01-10T00:00:00Z")
        self.assertEqual(rec["last_activity"], "2026-12-05T13:06:21Z")
        self.assertEqual(rec["status"], "")
        self.assertEqual(rec["body"], "An AI skill that provides design intelligence · Language: Python. "
                                      "Topics: claude, design.")

    def test_archived_status(self):
        self.assertEqual(gr.to_record(repo(archived=True), FETCHED, 500)["status"], "archived")

    def test_missing_description_language_topics_are_not_guessed(self):
        rec = gr.to_record(repo(description=None, language=None, topics=()), FETCHED, 500)
        self.assertEqual(rec["body"], "")

    def test_non_ascii_description_kept(self):
        rec = gr.to_record(repo(description="在 agent 里打一句话"), FETCHED, 500)
        self.assertTrue(rec["body"].startswith("在 agent 里打一句话"))

    def test_forks_dropped_dupes_merged_sorted(self):
        items = [repo(name="a/low", stars=5), repo(name="a/fork", stars=900, fork=True),
                 repo(name="a/high", stars=50), repo(name="a/high", stars=50)]
        recs = gr.items_to_records(items, FETCHED, 500)
        self.assertEqual([r["title"] for r in recs], ["a/high", "a/low"])


class LongDescriptionTests(unittest.TestCase):
    """Issue #85: a raw description over github_repos.max_description_chars is keyword stuffing."""

    def test_over_limit_dropped_and_logged(self):
        items = [repo(name="spam/stuffed", stars=9000, description="x" * 1001), repo(name="a/real", stars=5)]
        with self.assertLogs("ppf", level="INFO") as logs:
            recs = gr.items_to_records(items, FETCHED, 500, max_description_chars=1000)
        self.assertEqual([r["title"] for r in recs], ["a/real"])
        self.assertTrue(any("spam/stuffed" in m and "1001 characters" in m for m in logs.output))

    def test_at_limit_kept(self):
        recs = gr.items_to_records([repo(description="x" * 1000)], FETCHED, 500, max_description_chars=1000)
        self.assertEqual(len(recs), 1)

    def test_zero_turns_it_off(self):
        recs = gr.items_to_records([repo(description="x" * 64000)], FETCHED, 500, max_description_chars=0)
        self.assertEqual(len(recs), 1)

    def test_missing_or_null_description_kept(self):
        a = repo(name="a/none", description=None)
        b = repo(name="a/missing")
        del b["description"]
        recs = gr.items_to_records([a, b], FETCHED, 500, max_description_chars=1000)
        self.assertEqual(len(recs), 2)

    def test_config_default_and_off(self):
        self.assertEqual(gr.max_description_chars({}), 1000)
        self.assertEqual(gr.max_description_chars({"github_repos": {"max_description_chars": 0}}), 0)
        self.assertEqual(gr.max_description_chars(load_config()), 1000)
        self.assertEqual(gr.max_description_chars({"github_repos": {"max_description_chars": None}}), 1000)
        with self.assertRaisesRegex(ValueError, "max_description_chars"):
            gr.max_description_chars({"github_repos": {"max_description_chars": "1k"}})

    def test_search_applies_the_config_limit(self):
        session = FakeSession([{"total_count": 2, "items": [repo(name="spam/x", description="y" * 5000),
                                                             repo(name="a/real")]}])
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "tok"}):
            recs = gr.search(session, CFG, "design skill", SINCE, info=[], notes=[])
        self.assertEqual([r["title"] for r in recs], ["a/real"])

    def test_limit_is_in_the_cache_scope(self):
        on = ppf.search_scope({}, "24m", None, None)
        off = ppf.search_scope({"github_repos": {"max_description_chars": 0}}, "24m", None, None)
        self.assertIn("|gr_desc_max=1000", on)
        self.assertNotEqual(on, off)


class ScoringTests(unittest.TestCase):
    def setUp(self):
        self.scoring = load_config()["scoring"]
        self.now = datetime(2026, 12, 5, tzinfo=timezone.utc)

    def test_archived_ranks_below_equal_live_repo(self):
        recs = [gr.to_record(repo(name="a/live"), FETCHED, 500),
                gr.to_record(repo(name="a/dead", archived=True), FETCHED, 500)]
        rows, _ = merge_and_score.rank(recs, self.scoring, as_of=self.now, mode="search")
        self.assertEqual([r["title"] for r in rows], ["a/live", "a/dead"])
        self.assertEqual(rows[1]["status"], "archived")

    def test_label_capped_at_moderate(self):
        recs = [gr.to_record(repo(name="a/huge", stars=10 ** 6), FETCHED, 500)]
        rows, _ = merge_and_score.rank(recs, self.scoring, as_of=self.now, mode="search")
        self.assertEqual(rows[0]["evidence_label"], "Moderate")

    def test_thresholds_in_config(self):
        self.assertEqual(self.scoring["source_thresholds"]["github_repos"], {"moderate": 100, "strong": 1000})
        self.assertEqual(self.scoring["label_caps"]["github_repos"], "Moderate")


class RegistrationTests(unittest.TestCase):
    def test_registered(self):
        self.assertIs(ppf.SOURCES["gr"], gr)
        self.assertEqual(ppf.UNITS["github_repos"], "stars")
        self.assertEqual(ppf.parse_sources("gh,gr,repos,github_repos"), ["gh", "gr"])
        self.assertIn("not of a problem", gr.ATTRIBUTION)

    def test_not_a_default_source(self):
        self.assertNotIn("gr", load_config()["search"]["default_sources"])

    def test_doctor_has_a_gr_check(self):
        self.assertIn("github_repos", doctor.CHECKS)
        self.assertIs(doctor.CHECKS["github_repos"][1], doctor.check_gh)

    def test_attribution_prints_in_compact_and_json(self):
        rec = gr.to_record(repo(), FETCHED, 500)
        with mock.patch.object(ppf, "_fetch_all", return_value=([rec], {"github_repos": {"records": 1, "from_cache": False}}, [])), \
                mock.patch("ppf.common.load_env"), \
                mock.patch.object(ppf.Store, "__init__", return_value=None), \
                mock.patch.object(ppf.Store, "counts", return_value={}), \
                mock.patch.object(ppf.Store, "close"):
            result = ppf.run_search(load_config(), "design", ["gr"], "6m", True, 30, None, None)
        self.assertEqual(result["meta"]["attribution"], [gr.ATTRIBUTION])
        self.assertIn(gr.ATTRIBUTION, ppf.format_compact(result))
        self.assertIn(gr.ATTRIBUTION, ppf.format_md(result))
        self.assertIn("159074 stars", ppf.format_compact(result))


if __name__ == "__main__":
    unittest.main()
