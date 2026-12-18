# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Unit tests for the GitHub repositories named lookup (issue #96): --repos looks each repository up with
GET /repos/{owner}/{name} instead of the word search; a 404 or a malformed name becomes a header note and
the others still come back; no token adds the core-budget sentence; the cache scope differs with and without
--repos. No network: the session is faked."""

import unittest
from datetime import datetime, timezone
from unittest import mock

import requests

import collect_gh_repos as gr
import ppf
from common import load_config

SINCE = datetime(2026, 6, 5, tzinfo=timezone.utc)
CFG = {"github_repos": {"endpoint": "https://api.github.com/search/repositories",
                        "lookup_endpoint": "https://api.github.com/repos", "lookup_delay_seconds": 0,
                        "per_page": 100, "max_pages": 1, "delay_seconds": 0, "body_max_chars": 500,
                        "max_description_chars": 1000}}


def repo(name, stars, pushed="2026-12-15T00:00:00Z", archived=False, fork=False, description="A tool"):
    return {"full_name": name, "html_url": f"https://github.com/{name}", "description": description,
            "stargazers_count": stars, "archived": archived, "fork": fork, "language": "Apex", "topics": [],
            "created_at": "2015-01-01T00:00:00Z", "pushed_at": pushed}


class FakeResponse:
    def __init__(self, data, status=200):
        self.status_code = status
        self._data = data
        self.headers = {}
        self.text = ""
        self.reason = "OK" if status == 200 else "Not Found"

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}", response=self)


class FakeSession:
    """Answers GET /repos/{owner}/{name} from a dict of known repositories, 404 for anything else."""

    def __init__(self, known):
        self.known = {k.lower(): v for k, v in known.items()}
        self.urls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.urls.append(url)
        name = url.split("/repos/", 1)[1].lower() if "/repos/" in url else ""
        if name in self.known:
            return FakeResponse(self.known[name])
        return FakeResponse({"message": "Not Found"}, status=404)


KNOWN = {"SFDO-Community/declarative-lookup-rollup-summaries": repo("SFDO-Community/declarative-lookup-rollup-summaries", 719),
         "jongpie/NebulaLogger": repo("jongpie/NebulaLogger", 979),
         "old/archived-tool": repo("old/archived-tool", 50, pushed="2019-01-01T00:00:00Z", archived=True),
         "someone/a-fork": repo("someone/a-fork", 5, fork=True, description="x" * 5000)}


class NamedLookupTests(unittest.TestCase):
    def run_search(self, repos, token="tok", known=KNOWN):
        session = FakeSession(known)
        notes: list[str] = []
        with mock.patch.object(gr, "env", return_value=token):
            records = gr.search(session, CFG, "limits", SINCE, repos=repos, notes=notes)
        return records, notes, session

    def test_named_repositories_are_looked_up_not_searched(self):
        records, notes, session = self.run_search(["SFDO-Community/declarative-lookup-rollup-summaries",
                                                   "jongpie/NebulaLogger"])
        self.assertEqual(session.urls, ["https://api.github.com/repos/SFDO-Community/declarative-lookup-rollup-summaries",
                                        "https://api.github.com/repos/jongpie/NebulaLogger"])
        self.assertFalse(any("search/repositories" in u for u in session.urls))
        self.assertEqual([r["title"] for r in records], ["jongpie/NebulaLogger",
                                                         "SFDO-Community/declarative-lookup-rollup-summaries"])
        nebula = records[0]
        self.assertEqual(nebula["source"], "github_repos")
        self.assertEqual(nebula["score"], 979)
        self.assertEqual(nebula["url"], "https://github.com/jongpie/NebulaLogger")
        self.assertEqual(nebula["created_at"], "2015-01-01T00:00:00Z")
        self.assertEqual(nebula["last_activity"], "2026-12-15T00:00:00Z")
        self.assertEqual(notes, [])

    def test_a_missing_name_gets_one_note_and_the_others_still_come_back(self):
        records, notes, _ = self.run_search(["jongpie/NebulaLogger", "nobody/no-such-repo"])
        self.assertEqual([r["title"] for r in records], ["jongpie/NebulaLogger"])
        self.assertEqual(notes, ["github_repos: nobody/no-such-repo not found."])

    def test_a_malformed_name_is_refused_without_a_request(self):
        records, notes, session = self.run_search(["jongpie/NebulaLogger", "not-a-repo", "a/b/c"])
        self.assertEqual(len(records), 1)
        self.assertEqual(notes, ["github_repos: not-a-repo is not owner/name.", "github_repos: a/b/c is not owner/name."])
        self.assertEqual(len(session.urls), 1)

    def test_repeats_are_asked_once(self):
        records, _, session = self.run_search(["jongpie/NebulaLogger", "JONGPIE/nebulalogger"])
        self.assertEqual(len(session.urls), 1)
        self.assertEqual(len(records), 1)

    def test_named_repositories_are_kept_outside_the_window_and_as_forks(self):
        records, _, _ = self.run_search(["old/archived-tool", "someone/a-fork"])
        by_title = {r["title"]: r for r in records}
        self.assertEqual(set(by_title), {"old/archived-tool", "someone/a-fork"})
        self.assertEqual(by_title["old/archived-tool"]["status"], "archived")

    def test_no_token_adds_the_core_budget_note_and_sends_no_auth_header(self):
        records, notes, _ = self.run_search(["jongpie/NebulaLogger"], token="")
        self.assertEqual(len(records), 1)
        self.assertEqual(notes, [gr.NO_TOKEN_LOOKUP + "."])
        with mock.patch.object(gr, "env", return_value=""):
            self.assertNotIn("Authorization", gr.headers())

    def test_another_http_error_on_one_name_keeps_the_others(self):
        class Blocked(FakeSession):
            def get(self, url, params=None, headers=None, timeout=None):
                if url.endswith("/blocked/repo"):
                    self.urls.append(url)
                    return FakeResponse({}, status=451)
                return super().get(url, params, headers, timeout)
        session = Blocked(KNOWN)
        notes: list[str] = []
        with mock.patch.object(gr, "env", return_value="tok"):
            records = gr.search(session, CFG, "limits", SINCE, repos=["blocked/repo", "jongpie/NebulaLogger"], notes=notes)
        self.assertEqual([r["title"] for r in records], ["jongpie/NebulaLogger"])
        self.assertEqual(notes, ["github_repos: blocked/repo failed (HTTP 451)."])

    def test_a_rate_limit_stops_at_once_keeps_what_came_back_and_names_the_rest(self):
        class Limited(FakeSession):
            def get(self, url, params=None, headers=None, timeout=None):
                if len(self.urls) >= 1:
                    self.urls.append(url)
                    resp = FakeResponse({"message": "API rate limit exceeded"}, status=403)
                    resp.headers = {"X-RateLimit-Reset": "9999999999"}  # far away: must not be waited for
                    return resp
                return super().get(url, params, headers, timeout)
        session = Limited(KNOWN)
        notes: list[str] = []
        with mock.patch.object(gr, "env", return_value="tok"), mock.patch("time.sleep") as sleep:
            records = gr.search(session, CFG, "limits", SINCE,
                                repos=["jongpie/NebulaLogger", "old/archived-tool", "someone/a-fork"], notes=notes)
        self.assertEqual([r["title"] for r in records], ["jongpie/NebulaLogger"])
        self.assertEqual(len(session.urls), 2)
        self.assertEqual(notes, ["github_repos: stopped at old/archived-tool (rate limit), 1 more not asked: someone/a-fork."])
        self.assertTrue(all(c.args[0] < 60 for c in sleep.call_args_list), sleep.call_args_list)

    def test_a_server_error_is_tried_once_more(self):
        class Flaky(FakeSession):
            def get(self, url, params=None, headers=None, timeout=None):
                if not self.urls:
                    self.urls.append(url)
                    return FakeResponse({}, status=502)
                return super().get(url, params, headers, timeout)
        session = Flaky(KNOWN)
        with mock.patch.object(gr, "env", return_value="tok"), mock.patch("time.sleep"):
            records = gr.search(session, CFG, "limits", SINCE, repos=["jongpie/NebulaLogger"], notes=[])
        self.assertEqual(len(records), 1)
        self.assertEqual(len(session.urls), 2)

    def test_without_repos_the_word_search_runs(self):
        for repos in (None, []):
            with self.subTest(repos=repos):
                session = FakeSession({})
                session.get = mock.Mock(return_value=FakeResponse({"total_count": 0, "items": []}))
                with mock.patch.object(gr, "env", return_value="tok"):
                    gr.search(session, CFG, "limits", SINCE, repos=repos, notes=[])
                url = session.get.call_args[0][0]
                self.assertEqual(url, "https://api.github.com/search/repositories")


class CacheScopeTests(unittest.TestCase):
    def test_scope_differs_with_and_without_repos(self):
        cfg = load_config()
        without = ppf.search_scope(cfg, "24m", None, None)
        with_repos = ppf.search_scope(cfg, "24m", ["jongpie/NebulaLogger"], None)
        other = ppf.search_scope(cfg, "24m", ["SFDO-Community/declarative-lookup-rollup-summaries"], None)
        self.assertNotEqual(without, with_repos)
        self.assertNotEqual(with_repos, other)


class ConfigTests(unittest.TestCase):
    def test_config_has_the_lookup_settings(self):
        g = load_config()["github_repos"]
        self.assertEqual(g["lookup_endpoint"], "https://api.github.com/repos")
        self.assertGreater(float(g["lookup_delay_seconds"]), 0)


if __name__ == "__main__":
    unittest.main()
