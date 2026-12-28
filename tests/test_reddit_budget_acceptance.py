# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #86 (Config: longer Reddit time budget, measured; drop the VA claim to law SE
mapping), one class per testable "Done when" line.

Written by the tester agent from the issue text. Reads the real config.yaml and docs; every HTTP request goes
to a fake (requests.Session.get mocked), the clock is faked, no .env, the store in memory. No network."""

import contextlib
import copy
import io
import json
import os
import re
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import requests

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
DOC_FILES = ["CLAUDE.md", "README.md", "docs/sources.md", "docs/scoring.md", "docs/skill/SKILL.md", "config.yaml",
             *sorted(p.relative_to(common.ROOT).as_posix() for p in (common.ROOT / "docs/skill/references").glob("*.md"))]
SE_NOTE_START = "stackexchange skipped: no word in stackexchange.sites matched the question"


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
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)


class FakeWeb:
    """Empty answers for every endpoint; keeps (url, params) of each request."""

    def __init__(self):
        self.calls = []

    def get(self, session, url, params=None, headers=None, timeout=None, **kw):
        self.calls.append((url, dict(params or {})))
        if url.startswith(SE_ENDPOINT):
            return FakeResponse({"items": [], "has_more": False, "quota_remaining": 9999})
        if "arctic-shift" in url:
            return FakeResponse({"data": []})
        if "algolia" in url:
            return FakeResponse({"hits": [], "nbPages": 0})
        if "api.github.com" in url:
            return FakeResponse({"total_count": 0, "items": []})
        return FakeResponse({})

    def to(self, prefix):
        return [(u, p) for u, p in self.calls if u.startswith(prefix)]


def run(argv, cfg=None):
    web = FakeWeb()
    store = Store(":memory:")
    out = io.StringIO()
    environ = {"GITHUB_TOKEN": "", "YOUTUBE_API_KEY": "", "STACKEXCHANGE_KEY": ""}
    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.object(common, "load_env"))
        stack.enter_context(mock.patch.object(common, "load_config",
                                              lambda *a, **k: copy.deepcopy(cfg if cfg is not None else CFG)))
        stack.enter_context(mock.patch.dict(os.environ, environ))
        stack.enter_context(mock.patch.object(store, "close"))
        stack.enter_context(mock.patch.object(ppf, "Store", lambda path: store))
        stack.enter_context(mock.patch("time.sleep"))
        stack.enter_context(mock.patch("requests.Session.get", autospec=True, side_effect=web.get))
        stack.enter_context(contextlib.redirect_stdout(out))
        code = ppf.main(argv)
    store.close()
    return code, out.getvalue(), web


class DoneWhen2_BudgetIs45AndDocsUpdated(unittest.TestCase):
    """Done when: `reddit.slice_budget_seconds` is the chosen value (45), and every doc line that states the
    old budget or the old worst-case time is updated (grep "18 s|18 second|25 second" over CLAUDE.md,
    README.md, docs/skill/SKILL.md and config.yaml shows none left that is wrong)."""

    def test_slice_budget_seconds_is_45(self):
        self.assertEqual(CFG["reddit"]["slice_budget_seconds"], 45)

    def test_grep_finds_no_old_budget_or_old_worst_case(self):
        pattern = re.compile(r"18 s|18 second|25 second")
        hits = []
        for name in DOC_FILES:
            for n, line in enumerate((ROOT / name).read_text(encoding="utf-8").splitlines(), 1):
                if pattern.search(line):
                    hits.append(f"{name}:{n}: {line.strip()[:120]}")
        self.assertEqual(hits, [], "old budget or worst-case time still stated")

    def test_no_doc_states_the_budget_as_18(self):
        """Wider than the issue's grep: `slice_budget_seconds` (18) or 'about 18 seconds' anywhere."""
        pattern = re.compile(r"slice_budget_seconds`?\s*\(18\)|slice_budget_seconds:\s*18\b|about 18 seconds"
                             r"|about 25 seconds")
        for name in DOC_FILES:
            with self.subTest(file=name):
                self.assertIsNone(pattern.search((ROOT / name).read_text(encoding="utf-8")))

    def test_docs_state_the_new_budget_and_worst_case(self):
        for name in ["docs/sources.md", "README.md", "docs/skill/SKILL.md", "docs/skill/references/sources.md",
                     "config.yaml"]:
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(file=name):
                self.assertIn("52 seconds", text, "new worst case per subreddit (about 52 seconds) not stated")
                self.assertIn("2 minutes 50 seconds", text, "worst case for 3 subreddits not stated")
        # SKILL.md keeps the worst case; the 45-second budget behind it is in references/sources.md since issue #169.
        for name in ["docs/sources.md", "README.md", "docs/skill/references/sources.md"]:
            with self.subTest(file=name):
                self.assertRegex((ROOT / name).read_text(encoding="utf-8"), r"45 seconds|\(45")

    def test_walk_uses_the_45_second_budget(self):
        """Behaviour with the real config: first slice answers, the rest-of-window request is refused, then
        slices answer. Each request takes 7 fake seconds and each pause 6. With 18 the walk stopped after the
        first slice (20 + 6 > 18); with 45 it goes on until a request would start after 45 s."""
        clock = [0.0]
        calls = []

        def fake_get(session, url, params=None, headers=None, timeout=None, **kw):
            calls.append(clock[0])
            clock[0] += 7
            if len(calls) == 2:  # the rest-of-window request
                return FakeResponse({"error": "Timeout. Maybe slow down a bit"}, 422)
            return FakeResponse({"data": []})

        def fake_sleep(s):
            clock[0] += s

        since = datetime.now(timezone.utc) - timedelta(days=730)
        partial = {}
        with mock.patch.object(collect_reddit.time, "monotonic", lambda: clock[0]), \
                mock.patch.object(collect_reddit.time, "sleep", fake_sleep), \
                mock.patch("common.time.sleep", fake_sleep), \
                mock.patch("requests.Session.get", autospec=True, side_effect=fake_get):
            collect_reddit.fetch_subreddit(requests.Session(), copy.deepcopy(CFG), "word", since, "sub", 100,
                                           partial=partial, newest_first=True)
        self.assertGreaterEqual(len(calls), 4, f"walk stopped early; request start times {calls}")
        self.assertTrue(all(t <= 45 for t in calls), f"a request started after the 45 s budget: {calls}")
        self.assertGreater(calls[-1], 18, "no request started after the old 18 s budget")


class DoneWhen3_VaClaimSkipsStackExchange(unittest.TestCase):
    """Done when: `python ppf.py search "va claim tinnitus" --intent howto --format compact` shows the
    `stackexchange skipped` note. A test checks that no `stackexchange.sites` key containing "va" maps to
    law or money."""

    def test_no_sites_key_containing_va_maps_to_law_or_money(self):
        for key, site in CFG["stackexchange"]["sites"].items():
            words = re.findall(r"[a-z]+", str(key).lower())
            if "va" in words or any(w.startswith("veteran") for w in words):
                with self.subTest(key=key):
                    self.assertNotIn(str(site).lower(), {"law", "money"})

    def test_va_claim_and_va_claims_entries_removed(self):
        sites = {str(k).lower() for k in CFG["stackexchange"]["sites"]}
        self.assertNotIn("va claim", sites)
        self.assertNotIn("va claims", sites)

    def test_rest_of_the_map_kept(self):
        sites = CFG["stackexchange"]["sites"]
        for key, site in {"law": "law", "legal": "law", "lawyer": "law", "money": "money", "tax": "money",
                          "salesforce": "salesforce", "bread": "cooking", "flow": "salesforce"}.items():
            with self.subTest(key=key):
                self.assertEqual(sites.get(key), site)

    def test_va_claim_tinnitus_howto_compact_shows_se_skipped(self):
        code, text, web = run(["search", "va claim tinnitus", "--intent", "howto", "--format", "compact",
                               "--refresh"])
        self.assertEqual(web.to(SE_ENDPOINT), [], "no Stack Exchange request may be sent")
        self.assertIn(SE_NOTE_START, text)
        self.assertNotIn("law.stackexchange.com", text)
        self.assertNotIn("money.stackexchange.com", text)

    def test_va_claim_still_reaches_reddit_veterans(self):
        """Not a Done-when line: the reddit.topics VA entries were to stay (only SE's law/money ones go)."""
        code, text, web = run(["search", "va claim tinnitus", "--intent", "howto", "--format", "compact",
                               "--refresh"])
        subs = {p.get("subreddit") for _, p in web.to(RD_POSTS)}
        self.assertIn("VeteransBenefits", subs)


if __name__ == "__main__":
    unittest.main()
