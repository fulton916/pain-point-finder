# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Tests for `ppf.py doctor` (issue #59). Every request goes to a fake session; no network."""

import os
import io
import json
import threading
import unittest
from contextlib import redirect_stdout
from unittest import mock

import requests

os.environ["PPF_IE_EXPORTS_DIR"] = ""  # never read the real exports on this machine (issue #102)
os.environ["PPF_IE_LOCAL_CSV"] = ""  # nor read or move the full list kept on this machine (issue #119)
import collect_bluesky
import collect_gh
import collect_gh_discussions
import collect_se
import collect_youtube
import common
import doctor
import import_ideaexchange
import ppf
from common import load_config

CFG = load_config()
YT_KEY = "AIzaFAKEyoutubeKEY0123456789"
GH_TOKEN = "github_pat_FAKE0123456789"
SE_KEY = "seFAKEkey(("
ALL_KEYS = {"GITHUB_TOKEN": GH_TOKEN, "STACKEXCHANGE_KEY": SE_KEY, "YOUTUBE_API_KEY": YT_KEY}


def response(status: int = 200, body=None, headers: dict | None = None, reason: str = "") -> requests.Response:
    r = requests.Response()
    r.status_code = status
    r.reason = reason or {200: "OK", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden"}.get(status, "")
    r._content = (body if isinstance(body, (bytes, str)) else json.dumps(body if body is not None else {})).encode() \
        if not isinstance(body, bytes) else body
    r.headers.update(headers or {})
    return r


GOOD = {
    "hn.algolia.com": lambda p: response(body={"nbHits": 1234, "hits": [{}]}),
    "api.github.com/rate_limit": lambda p: response(body={"resources": {
        "search": {"limit": 30, "remaining": 29, "reset": 1764939600},
        "graphql": {"limit": 5000, "remaining": 4990, "reset": 1764939600}}}),
    "api.stackexchange.com": lambda p: response(body={"items": [], "quota_remaining": 9990, "quota_max": 10000}),
    "arctic-shift.photon-reddit.com": lambda p: response(body={"data": [{"created_utc": 1764892800}]},
                                                         headers={"X-RateLimit-Remaining": "199"}),
    "public.api.bsky.app": lambda p: response(403, "<html>forbidden</html>"),
    "api.bsky.app": lambda p: response(body={"posts": [{}]}),
    "googleapis.com/youtube": lambda p: response(body={"items": [{"id": "x"}]}),
    "itunes.apple.com/search": lambda p: response(body={"results": [{"trackId": 1, "trackName": "Salesforce"}]}),
}


class FakeSession:
    """Answers by URL. Records every call (url, params, headers, thread name)."""

    def __init__(self, routes: dict | None = None, rendezvous: bool = False):
        self.routes = dict(GOOD, **(routes or {}))
        self.calls: list[tuple] = []
        self.lock = threading.Lock()
        # rendezvous=True: the first two calls wait for each other, so two threads must be alive at once
        # (issue #94). A fake that returns at once lets one pool worker run every check in turn.
        self.barrier = threading.Barrier(2, timeout=5) if rendezvous else None
        self.waiting = 2 if rendezvous else 0

    def get(self, url, params=None, headers=None, timeout=None):
        with self.lock:
            self.calls.append((url, dict(params or {}), dict(headers or {}), threading.current_thread().name, timeout))
            wait = self.waiting > 0
            self.waiting -= wait
        if wait:
            self.barrier.wait()
        # Longest matching key wins, so api.bsky.app never answers for public.api.bsky.app.
        for key in sorted(self.routes, key=len, reverse=True):
            if key in url:
                return self.routes[key](params or {})
        raise AssertionError(f"unexpected request to {url}")

    def urls(self, part: str) -> list[tuple]:
        return [c for c in self.calls if part in c[0]]


class DoctorBase(unittest.TestCase):
    def setUp(self):
        self.saved_secrets = set(common.SECRETS)
        collect_bluesky.REFUSED.clear()
        patches = [mock.patch("time.sleep"), mock.patch.object(common, "load_env", self.fake_load_env)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        common.SECRETS.clear()
        common.SECRETS.update(self.saved_secrets)
        collect_bluesky.REFUSED.clear()

    @staticmethod
    def fake_load_env():
        for name in common.SECRET_NAMES:
            if common.env(name):
                common.SECRETS.add(common.env(name))

    def run_doctor(self, argv: list[str], env: dict | None = None, routes: dict | None = None,
                   rendezvous: bool = False):
        """ppf.main(['doctor', ...]) with the given environment and a fake internet. Returns (rc, stdout, session)."""
        session = FakeSession(routes, rendezvous)
        out = io.StringIO()
        with mock.patch.dict("os.environ", {**(ALL_KEYS if env is None else env), "PPF_IE_EXPORTS_DIR": "", "PPF_IE_LOCAL_CSV": ""}, clear=True), \
             mock.patch.object(doctor.requests, "Session", return_value=session), \
             mock.patch.object(ppf, "Store", side_effect=AssertionError("doctor must not open the store")), \
             redirect_stdout(out):
            rc = ppf.main(["doctor"] + argv)
        return rc, out.getvalue(), session

    def lines(self, text: str) -> dict[str, str]:
        """{short name: its line} from the text output."""
        return {line.split(" ", 1)[0]: line for line in text.splitlines() if " | " in line and "(" in line.split(" | ")[0]}


class AllSourcesTests(DoctorBase):
    def test_every_ppf_source_has_a_check(self):
        self.assertEqual({m.SOURCE for m in ppf.SOURCES.values()}, set(doctor.CHECKS))

    def test_all_nine_ok_one_line_each_exit_0(self):
        rc, text, session = self.run_doctor([])
        lines = self.lines(text)
        self.assertEqual(rc, 0)
        self.assertEqual(set(lines), set(ppf.SOURCES))
        for short, line in lines.items():
            self.assertIn(" | OK | ", line, line)
            self.assertRegex(line, r"\| \d+ ms$")
        self.assertIn("10 sources, 10 OK, 0 FAIL, 0 SKIP", text)  # 10 since gr (issue #62)
        self.assertIn(doctor.COLUMNS, text)
        for secret in ALL_KEYS.values():
            self.assertNotIn(secret, text)

    def test_useful_details(self):
        _, text, _ = self.run_doctor([])
        lines = self.lines(text)
        self.assertIn("1,234 items indexed", lines["hn"])
        self.assertIn("search budget 29/30 left", lines["gh"])
        self.assertIn("GraphQL budget 4,990/5,000 points left", lines["gd"])
        self.assertIn("daily quota 9,990/10,000 requests left", lines["se"])
        self.assertIn("can search 30 of about 48,803 ideas.", lines["ie"])
        self.assertIn("r/salesforce newest archived post 2025-12-05", lines["rd"])
        self.assertIn("199 requests left", lines["rd"])
        self.assertIn("fallback api.bsky.app answered (public.api.bsky.app refused with HTTP 403", lines["bs"])
        self.assertIn("key accepted", lines["yt"])
        self.assertIn("found 'Salesforce'", lines["as"])

    def test_cheapest_requests(self):
        _, _, session = self.run_doctor([])
        # Reddit: a plain listing, never a keyword search (issue #45), one post.
        (rd,) = session.urls("arctic-shift")
        self.assertNotIn("query", rd[1])
        self.assertEqual(rd[1]["limit"], 1)
        self.assertIn("fields", rd[1])
        # YouTube: one videos.list call (1 unit), never search.list.
        (yt,) = session.urls("googleapis.com")
        self.assertTrue(yt[0].endswith("/videos"))
        # Stack Exchange: one question.
        (se,) = session.urls("stackexchange")
        self.assertEqual(se[1]["pagesize"], 1)
        # App Store: one Search API call for one app; no review feed.
        self.assertEqual(len(session.urls("itunes.apple.com")), 1)
        self.assertEqual(session.urls("itunes.apple.com")[0][1]["limit"], 1)
        # GitHub: the free rate-limit endpoint, never a search.
        self.assertFalse(session.urls("search/issues"))
        self.assertFalse(session.urls("graphql"))
        self.assertEqual(len(session.urls("/rate_limit")), 3)  # gh, gd and gr (issue #62)
        # Bluesky: one try on each host.
        self.assertEqual(len(session.urls("public.api.bsky.app")), 1)
        self.assertEqual(len([c for c in session.calls if c[0].startswith("https://api.bsky.app")]), 1)
        # Every request has a short timeout.
        self.assertTrue(all(c[4] == doctor.TIMEOUT for c in session.calls))

    def test_checks_run_in_parallel_threads(self):
        # The first two requests wait for each other (Barrier, 5 s), so they can only finish if two checks run on
        # two threads at once. Without it a pool worker that is idle again could run every check (issue #94).
        _, _, session = self.run_doctor([], rendezvous=True)
        names = {c[3] for c in session.calls}
        self.assertTrue(all(n.startswith("doctor") for n in names), names)
        self.assertGreater(len(names), 1)

    def test_bluesky_primary_host_answering_needs_no_fallback(self):
        rc, text, session = self.run_doctor(["--sources", "bs"],
                                            routes={"public.api.bsky.app": lambda p: response(body={"posts": []})})
        self.assertEqual(rc, 0)
        self.assertIn("public.api.bsky.app answered", text)
        self.assertEqual(len(session.calls), 1)

    def test_bluesky_both_hosts_refusing_fails(self):
        rc, text, _ = self.run_doctor(["--sources", "bs"], routes={"api.bsky.app": lambda p: response(403, "no")})
        self.assertEqual(rc, 1)
        self.assertIn("FAIL", text)
        self.assertIn("public.api.bsky.app refused with HTTP 403, api.bsky.app with HTTP 403", text)


class BadKeyTests(DoctorBase):
    def test_bad_youtube_key_fails_plainly_others_run_exit_1(self):
        bad = {"googleapis.com/youtube": lambda p: response(400, {"error": {"code": 400, "message":
               "API key not valid. Please pass a valid API key.", "errors": [{"reason": "badRequest"}]}})}
        rc, text, _ = self.run_doctor([], env=dict(ALL_KEYS, YOUTUBE_API_KEY="bad-key-123"), routes=bad)
        lines = self.lines(text)
        self.assertEqual(rc, 1)
        self.assertIn(" | FAIL | ", lines["yt"])
        self.assertIn("API key not valid", lines["yt"])
        self.assertIn("YOUTUBE_API_KEY in .env is wrong", lines["yt"])
        self.assertNotIn("bad-key-123", text)
        for short in set(ppf.SOURCES) - {"yt"}:
            self.assertIn(" | OK | ", lines[short], short)
        self.assertIn("9 OK, 1 FAIL", text)

    def test_bad_github_token_fails_all_github_sources(self):
        bad = {"api.github.com/rate_limit": lambda p: response(401, {"message": "Bad credentials"})}
        rc, text, _ = self.run_doctor(["--sources", "gh,gd,gr"], routes=bad)
        lines = self.lines(text)
        self.assertEqual(rc, 1)
        for short in ("gh", "gd", "gr"):
            self.assertIn("FAIL", lines[short])
            self.assertIn("HTTP 401 Unauthorized: Bad credentials (GITHUB_TOKEN in .env is wrong or expired)", lines[short])
        self.assertNotIn(GH_TOKEN, text)

    def test_bad_stack_exchange_key_fails_with_the_api_reason(self):
        bad = {"api.stackexchange.com": lambda p: response(400, {"error_id": 400, "error_name": "bad_parameter",
                                                                  "error_message": "`key` doesn't match a known application"})}
        rc, text, _ = self.run_doctor(["--sources", "se"], routes=bad)
        self.assertEqual(rc, 1)
        self.assertIn("bad_parameter", text)
        self.assertIn("STACKEXCHANGE_KEY in .env is wrong", text)
        self.assertNotIn(SE_KEY, text)

    def test_a_key_in_an_error_message_is_redacted(self):
        def boom(p):
            raise requests.ConnectionError(f"failed for key={YT_KEY}")
        rc, text, _ = self.run_doctor(["--sources", "yt"], routes={"googleapis.com/youtube": boom})
        self.assertEqual(rc, 1)
        self.assertNotIn(YT_KEY, text)
        self.assertIn("***", text)

    def test_rate_limited_endpoint_fails_without_waiting(self):
        rc, text, session = self.run_doctor(["--sources", "hn"], routes={"hn.algolia.com": lambda p: response(429, "slow")})
        self.assertEqual(rc, 1)
        self.assertIn("refused or rate limited (HTTP 429)", text)
        self.assertEqual(len(session.calls), 1)


class MissingKeyTests(DoctorBase):
    def test_missing_keys_use_the_search_wording(self):
        rc, text, session = self.run_doctor(["--sources", "gh,gd,se,yt"], env={})
        lines = self.lines(text)
        self.assertEqual(rc, 0)  # SKIP is not a failure
        self.assertIn(" | SKIP | ", lines["gd"])
        self.assertIn(collect_gh_discussions.NO_TOKEN, lines["gd"])
        self.assertIn(" | SKIP | ", lines["yt"])
        self.assertIn(collect_youtube.NO_KEY, lines["yt"])
        # gh and se run without a key, as search does, and say so in search's words.
        self.assertIn(" | OK | ", lines["gh"])
        self.assertIn(collect_gh.NO_TOKEN, lines["gh"])
        self.assertIn(" | OK | ", lines["se"])
        self.assertIn(collect_se.NO_KEY, lines["se"])
        self.assertFalse(session.urls("googleapis.com"))
        gh_call = session.urls("/rate_limit")[0]
        self.assertNotIn("Authorization", gh_call[2])

    def test_search_prints_the_same_skip_sentences(self):
        # Issue #80: a missing key raises SourceSkipped with the sentence; ppf.py prints it as `skipped`.
        notes: list[str] = []
        with mock.patch.dict("os.environ", {}, clear=True):
            for mod in (collect_youtube, collect_gh_discussions):
                try:
                    mod.search(None, CFG, "flow", None, notes=notes)
                except common.SourceSkipped as e:
                    notes.append(str(e))
        self.assertEqual(notes, [collect_youtube.NO_KEY, collect_gh_discussions.NO_TOKEN])

    def test_missing_ideaexchange_csv_skips_with_the_search_wording(self):
        cfg = dict(CFG, ideaexchange=dict(CFG["ideaexchange"], csv_path="data/no_such_file.csv"))
        result = doctor.run(cfg, [("ie", "ideaexchange")], session=FakeSession())
        (check,) = result["checks"]
        self.assertEqual(check["status"], "SKIP")
        self.assertEqual(check["detail"], import_ideaexchange.not_found("data/no_such_file.csv"))
        notes: list[str] = []
        import_ideaexchange.search(None, cfg, "x", None, notes=notes)
        self.assertEqual(notes, [check["detail"]])

    def test_broken_ideaexchange_csv_skips_as_search_does(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "ie.csv"
            path.write_text("title,url\nA,https://x\n", encoding="utf-8")
            cfg = dict(CFG, ideaexchange=dict(CFG["ideaexchange"], csv_path=str(path)))
            result = doctor.run(cfg, [("ie", "ideaexchange")], session=FakeSession())
            notes: list[str] = []
            import_ideaexchange.search(None, cfg, "x", None, notes=notes)
        self.assertEqual(result["checks"][0]["status"], "SKIP")
        self.assertIn("missing columns", result["checks"][0]["detail"])
        self.assertEqual(notes, [result["checks"][0]["detail"]])
        self.assertEqual(doctor.exit_code(result), 0)


class ReviewFixTests(DoctorBase):
    def test_bluesky_http_error_fails_like_search_instead_of_falling_back(self):
        # search's first_page falls back only on RateLimited/RuntimeError; a 400 fails the source.
        rc, text, session = self.run_doctor(["--sources", "bs"],
                                            routes={"public.api.bsky.app": lambda p: response(400, {"error": "InvalidRequest"})})
        self.assertEqual(rc, 1)
        self.assertIn(" | FAIL | ", text)
        self.assertIn("HTTP 400", text)
        self.assertEqual(len(session.calls), 1)

    def test_bluesky_unreachable_primary_falls_back(self):
        def down(p):
            raise requests.ConnectionError("no route")
        rc, text, _ = self.run_doctor(["--sources", "bs"], routes={"public.api.bsky.app": down})
        self.assertEqual(rc, 0)
        self.assertIn("fallback api.bsky.app answered (public.api.bsky.app refused with no answer", text)

    def test_odd_reddit_date_keeps_the_check_ok(self):
        rc, text, _ = self.run_doctor(["--sources", "rd"], routes={
            "arctic-shift.photon-reddit.com": lambda p: response(body={"data": [{"created_utc": "1764892800.5"}]})})
        self.assertEqual(rc, 0)
        self.assertIn(" | OK | ", text)

    def test_rate_limit_url_keeps_an_enterprise_prefix(self):
        cfg = dict(CFG, github=dict(CFG["github"], endpoint="https://ghe.example.com/api/v3/search/issues"))
        self.assertEqual(doctor.rate_limit_url(cfg), "https://ghe.example.com/api/v3/rate_limit")
        self.assertEqual(doctor.rate_limit_url(CFG), "https://api.github.com/rate_limit")


class OptionTests(DoctorBase):
    def test_sources_limits_the_check(self):
        rc, text, session = self.run_doctor(["--sources", "hn,se"])
        self.assertEqual(rc, 0)
        self.assertEqual(set(self.lines(text)), {"hn", "se"})
        self.assertIn("2 sources, 2 OK", text)
        self.assertEqual({c[0].split("/")[2] for c in session.calls}, {"hn.algolia.com", "api.stackexchange.com"})

    def test_one_source_is_singular(self):
        _, text, _ = self.run_doctor(["--sources", "hn"])
        self.assertIn("doctor: 1 source, 1 OK", text)

    def test_aliases_work(self):
        _, text, _ = self.run_doctor(["--sources", "hackernews,youtube"])
        self.assertEqual(set(self.lines(text)), {"hn", "yt"})

    def test_unknown_source_is_exit_2(self):
        rc, _, session = self.run_doctor(["--sources", "nope"])
        self.assertEqual(rc, 2)
        self.assertFalse(session.calls)

    def test_json_has_the_same_data(self):
        rc, text, _ = self.run_doctor(["--sources", "hn,se", "--format", "json"])
        data = json.loads(text)
        self.assertEqual(rc, 0)
        self.assertEqual([c["source"] for c in data["checks"]], ["hn", "se"])
        self.assertEqual(data["meta"]["ok"], 2)
        self.assertEqual(data["meta"]["fail"], 0)
        for c in data["checks"]:
            self.assertEqual(set(c), {"source", "name", "status", "checked", "detail", "ms"})
            self.assertIsInstance(c["ms"], int)

    def test_json_exit_code_follows_failures(self):
        rc, text, _ = self.run_doctor(["--sources", "hn", "--format", "json"],
                                      routes={"hn.algolia.com": lambda p: response(500, "down")})
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(text)["checks"][0]["status"], "FAIL")

    def test_a_pipe_in_a_detail_does_not_shift_columns(self):
        rc, text, _ = self.run_doctor(["--sources", "as"], routes={
            "itunes.apple.com/search": lambda p: response(body={"results": [{"trackId": 1, "trackName": "A | B"}]})})
        line = self.lines(text)["as"]
        self.assertEqual(len(line.split(" | ")), 5)


if __name__ == "__main__":
    unittest.main()
