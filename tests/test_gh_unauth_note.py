# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Unit tests for issue #64: without GITHUB_TOKEN the GitHub issues source (gh) puts the same
"running unauthenticated" sentence into its info as the repositories source (gr), so ppf.py prints
it in the header; with a token it adds nothing. No network: the session is faked."""

import unittest
from datetime import datetime, timezone
from unittest import mock

import collect_gh
import collect_gh_repos

SINCE = datetime(2026, 6, 5, tzinfo=timezone.utc)
CFG = {"github": {"endpoint": "https://api.github.com/search/issues", "per_page": 100, "delay_seconds": 0,
                  "body_max_chars": 500, "search_max_pages": 1, "search_min_reactions": 1, "search_in": "title"},
       "github_repos": {"endpoint": "https://api.github.com/search/repositories", "per_page": 100,
                        "max_pages": 1, "delay_seconds": 0, "body_max_chars": 500}}


class FakeResponse:
    status_code = 200
    headers: dict = {}
    text = ""
    reason = "OK"

    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data

    def raise_for_status(self):
        pass


class FakeSession:
    def __init__(self):
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(dict(headers or {}))
        return FakeResponse({"total_count": 0, "items": []})


class GhNoTokenNoteTests(unittest.TestCase):
    def test_no_token_adds_the_note(self):
        s, info, notes = FakeSession(), [], []
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": ""}):
            collect_gh.search(s, CFG, "salesforce flow", SINCE, info=info, notes=notes, repos=[])
        self.assertEqual(info, [collect_gh.NO_TOKEN + "."])
        self.assertEqual(notes, [])  # info, not notes: the answer is whole, so it is still cached
        self.assertNotIn("Authorization", s.calls[0])

    def test_token_adds_no_note(self):
        s, info, notes = FakeSession(), [], []
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "tok"}):
            collect_gh.search(s, CFG, "salesforce flow", SINCE, info=info, notes=notes, repos=[])
        self.assertEqual(info + notes, [])
        self.assertEqual(s.calls[0]["Authorization"], "Bearer tok")

    def test_same_wording_as_gr(self):
        gh_info, gr_notes = [], []
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": ""}):
            collect_gh.search(FakeSession(), CFG, "x", SINCE, info=gh_info, notes=[], repos=[])
            collect_gh_repos.search(FakeSession(), CFG, "x", SINCE, info=[], notes=gr_notes)
        self.assertEqual(gh_info, gr_notes)

    def test_without_notes_option_still_runs(self):
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": ""}):
            recs = collect_gh.search(FakeSession(), CFG, "x", SINCE, repos=[])
        self.assertEqual(recs, [])


if __name__ == "__main__":
    unittest.main()
