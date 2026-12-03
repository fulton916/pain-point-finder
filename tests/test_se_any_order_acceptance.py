# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #43: Stack Exchange search matches every query word in the title, in any
order, and leaves the word naming the site out of the title filter.

Written by the tester agent from the issue's "Done when" lines, not from the code. The CLI tests run
through ppf.main with the real config.yaml (the store path switched to ":memory:"),
requests.Session.get mocked so common.get_json runs for real, time.sleep patched out and .env never
loaded. No network, no key. The fake API answers like the real one would for an any-order title search:
it returns only the questions whose titles hold every `title:` term sent, in any order, and nothing for
the API's `title` parameter when that phrase is not in a title as written.
"""

import copy
import io
import json
import re
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from unittest import mock

import requests

import collect_se
import common
import ppf
from common import load_config

SE_URL = "https://api.stackexchange.com/2.3/search/advanced"

# Made-up questions on salesforce.stackexchange.com. Two hold both words in different orders, one holds
# only "flow", one holds only "debug".
QUESTIONS = [
    {"link": "https://salesforce.stackexchange.com/questions/1001/how-to-debug-a-screen-flow",
     "title": "How to debug a screen flow", "body": "<p>Debug button greyed out.</p>",
     "score": 7, "answer_count": 2, "view_count": 300,
     "creation_date": 1735689600, "last_activity_date": 1735689600, "is_answered": True},
    {"link": "https://salesforce.stackexchange.com/questions/1002/flow-debug-logs-missing",
     "title": "Flow debug logs missing", "body": "<p>No logs.</p>",
     "score": 4, "answer_count": 1, "view_count": 120,
     "creation_date": 1735689600, "last_activity_date": 1735689600, "is_answered": False},
    {"link": "https://salesforce.stackexchange.com/questions/1003/record-triggered-flow-runs-twice",
     "title": "Record-triggered flow runs twice", "body": "<p>Twice.</p>",
     "score": 9, "answer_count": 3, "view_count": 500,
     "creation_date": 1735689600, "last_activity_date": 1735689600, "is_answered": True},
    {"link": "https://salesforce.stackexchange.com/questions/1004/debug-log-size-limit",
     "title": "Debug log size limit", "body": "<p>Truncated.</p>",
     "score": 5, "answer_count": 1, "view_count": 200,
     "creation_date": 1735689600, "last_activity_date": 1735689600, "is_answered": False},
]
BOTH_WORDS = {"How to debug a screen flow", "Flow debug logs missing"}


def fake_response(status: int, payload: dict) -> mock.Mock:
    resp = mock.Mock()
    resp.status_code = status
    resp.json.return_value = payload
    resp.headers = {}
    resp.text = json.dumps(payload)
    resp.reason = "fake"
    if status >= 400:
        resp.raise_for_status.side_effect = requests.HTTPError(f"HTTP {status}", response=resp)
    return resp


def title_words(title: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", title.lower()))


class FakeStackExchange:
    """Answers the advanced-search endpoint the way the real API filters titles, and records params."""

    def __init__(self):
        self.params_sent: list[dict] = []

    def __call__(self, url, params=None, headers=None, timeout=None):
        if url != SE_URL:
            raise AssertionError(f"unexpected request to {url}")
        params = dict(params or {})
        self.params_sent.append(params)
        items = list(QUESTIONS)
        if "title" in params:  # the API's phrase match: the words together, in that order
            phrase = " ".join(params["title"].lower().split())
            items = [q for q in items if phrase in " ".join(q["title"].lower().split())]
        terms = re.findall(r"title:(\S+)", params.get("q", ""))
        if terms:
            items = [q for q in items if all(t.lower() in title_words(q["title"]) for t in terms)]
        return fake_response(200, {"items": items, "has_more": False, "quota_max": 300, "quota_remaining": 250})


class AcceptanceBase(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()
        self.cfg["paths"]["store"] = ":memory:"
        self.net = FakeStackExchange()
        patches = [
            mock.patch.object(requests.Session, "get", self.net),
            mock.patch.object(common, "load_config", return_value=copy.deepcopy(self.cfg)),
            mock.patch.object(common, "load_env"),
            mock.patch.object(collect_se.time, "sleep"),
            mock.patch.object(common.time, "sleep"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def run_json(self, *argv: str) -> dict:
        out = io.StringIO()
        with redirect_stdout(out):
            rc = ppf.main(["search", *argv, "--format", "json", "--refresh"])
        self.assertEqual(rc, 0)
        return json.loads(out.getvalue())

    def run_md(self, *argv: str) -> str:
        out = io.StringIO()
        with redirect_stdout(out):
            rc = ppf.main(["search", *argv, "--refresh"])
        self.assertEqual(rc, 0)
        return out.getvalue()

    def title_terms(self) -> list[set[str]]:
        """Per request: the set of words the title must hold, whichever parameter carried them."""
        result = []
        for p in self.net.params_sent:
            terms = {t.lower() for t in re.findall(r"title:(\S+)", p.get("q", ""))}
            if "title" in p:
                terms |= {w.lower() for w in p["title"].split()}
            result.append(terms)
        return result


class FlowDebugWithSiteReturnsRowsWithBothWordsAnyOrder(AcceptanceBase):
    """Done when: `python ppf.py search "flow debug" --sources se --site salesforce --since 3y --refresh`
    returns rows whose titles hold both words in any order."""

    def test_rows_returned_hold_both_words_in_any_order(self):
        data = self.run_json("flow debug", "--sources", "se", "--site", "salesforce", "--since", "3y")
        titles = {r["title"] for r in data["rows"]}
        self.assertEqual(titles, BOTH_WORDS)
        for t in titles:
            self.assertTrue({"flow", "debug"} <= title_words(t), t)

    def test_the_title_parameter_phrase_match_is_not_used(self):
        self.run_json("flow debug", "--sources", "se", "--site", "salesforce", "--since", "3y")
        self.assertTrue(self.net.params_sent)
        for p in self.net.params_sent:
            self.assertNotIn("title", p, "the API's `title` parameter matches one exact phrase")
            self.assertEqual(p["site"], "salesforce")

    def test_both_words_are_required_in_the_title(self):
        self.run_json("flow debug", "--sources", "se", "--site", "salesforce", "--since", "3y")
        for terms in self.title_terms():
            self.assertEqual(terms, {"flow", "debug"})

    def test_word_order_in_the_question_does_not_change_the_rows(self):
        a = self.run_json("flow debug", "--sources", "se", "--site", "salesforce", "--since", "3y")
        b = self.run_json("debug flow", "--sources", "se", "--site", "salesforce", "--since", "3y")
        self.assertEqual({r["best_url"] for r in a["rows"]}, {r["best_url"] for r in b["rows"]})
        self.assertEqual(len(a["rows"]), 2)

    def test_since_3y_sends_a_fromdate_about_three_years_back(self):
        self.run_json("flow debug", "--sources", "se", "--site", "salesforce", "--since", "3y")
        fromdate = self.net.params_sent[0].get("fromdate")
        self.assertIsNotNone(fromdate)
        age_days = (datetime.now(timezone.utc) - datetime.fromtimestamp(fromdate, tz=timezone.utc)).days
        self.assertTrue(3 * 365 - 5 <= age_days <= 3 * 366 + 5, age_days)


class SalesforceFlowDebugReturnsSameRowsAndHeaderNamesSite(AcceptanceBase):
    """Done when: `python ppf.py search "salesforce flow debug" --sources se --since 3y --refresh` returns
    the same rows (the site word is not required in the title) and the header still says which site was
    searched."""

    def test_same_rows_as_the_two_word_question_with_site_flag(self):
        a = self.run_json("flow debug", "--sources", "se", "--site", "salesforce", "--since", "3y")
        b = self.run_json("salesforce flow debug", "--sources", "se", "--since", "3y")
        self.assertEqual([r["best_url"] for r in a["rows"]], [r["best_url"] for r in b["rows"]])
        self.assertEqual({r["title"] for r in b["rows"]}, BOTH_WORDS)

    def test_salesforce_site_is_searched(self):
        self.run_json("salesforce flow debug", "--sources", "se", "--since", "3y")
        self.assertEqual([p["site"] for p in self.net.params_sent], ["salesforce"])

    def test_site_word_is_not_in_the_title_filter(self):
        self.run_json("salesforce flow debug", "--sources", "se", "--since", "3y")
        for terms in self.title_terms():
            self.assertEqual(terms, {"flow", "debug"})

    def test_capitalised_or_punctuated_site_word_is_also_left_out(self):
        self.run_json("Salesforce, flow debug", "--sources", "se", "--since", "3y")
        self.assertEqual([p["site"] for p in self.net.params_sent], ["salesforce"])
        for terms in self.title_terms():
            self.assertNotIn("salesforce", terms)
            self.assertNotIn("salesforce,", terms)
            self.assertTrue({"flow", "debug"} <= terms)

    def test_markdown_header_names_the_site(self):
        text = self.run_md("salesforce flow debug", "--sources", "se", "--since", "3y")
        header = text.splitlines()[2]
        self.assertIn("salesforce.stackexchange.com", header)

    def test_json_note_names_the_site(self):
        data = self.run_json("salesforce flow debug", "--sources", "se", "--since", "3y")
        self.assertIn("salesforce.stackexchange.com", data["meta"]["per_source"]["stackexchange"]["note"])
        self.assertIn("salesforce.stackexchange.com", data["meta"]["note"])

    def test_other_site_map_words_still_count_as_title_words(self):
        # "flow" picks the salesforce site through the map, but it describes the problem: it must stay.
        self.run_json("flow debug", "--sources", "se", "--since", "3y")
        self.assertEqual([p["site"] for p in self.net.params_sent], ["salesforce"])
        for terms in self.title_terms():
            self.assertEqual(terms, {"flow", "debug"})


class UnitTestCoversRequestParametersForMultiWordQuestion(AcceptanceBase):
    """Done when: a unit test covers the request parameters for a multi-word question."""

    def test_build_params_requires_each_word_in_the_title(self):
        params = collect_se.build_params(self.cfg, "flow debug email", None, 1, "salesforce", 0)
        self.assertNotIn("title", params)
        self.assertEqual(sorted(re.findall(r"title:(\S+)", params["q"])), ["debug", "email", "flow"])
        # Nothing but title: terms in q, so no word can match the body instead.
        self.assertEqual(re.sub(r"title:\S+", "", params["q"]).strip(), "")
        self.assertEqual(params["site"], "salesforce")
        self.assertEqual(params["page"], 1)

    def test_extra_spaces_do_not_make_empty_terms(self):
        params = collect_se.build_params(self.cfg, "  flow   debug ", None, 1, "salesforce", 0)
        self.assertEqual(sorted(re.findall(r"title:(\S*)", params["q"])), ["debug", "flow"])

    def test_search_sends_the_any_order_params_through_get_json(self):
        calls = []

        def fake_get_json(session, url, params=None, **kw):
            calls.append(dict(params or {}))
            return {"items": [], "has_more": False}, None

        info: list[str] = []
        with mock.patch.object(collect_se, "get_json", fake_get_json):
            collect_se.search(requests.Session(), self.cfg, "salesforce flow debug",
                              datetime(2024, 1, 1, tzinfo=timezone.utc), info=info)
        self.assertEqual(len(calls), 1)
        self.assertNotIn("title", calls[0])
        self.assertEqual(sorted(re.findall(r"title:(\S+)", calls[0]["q"])), ["debug", "flow"])
        self.assertEqual(calls[0]["site"], "salesforce")
        self.assertTrue(any("salesforce.stackexchange.com" in s for s in info), info)

    def test_site_word_alone_is_kept(self):
        params_seen = []

        def fake_get_json(session, url, params=None, **kw):
            params_seen.append(dict(params or {}))
            return {"items": [], "has_more": False}, None

        with mock.patch.object(collect_se, "get_json", fake_get_json):
            collect_se.search(requests.Session(), self.cfg, "salesforce",
                              datetime(2024, 1, 1, tzinfo=timezone.utc), info=[])
        self.assertIn("title:salesforce", params_seen[0].get("q", ""))


if __name__ == "__main__":
    unittest.main()
