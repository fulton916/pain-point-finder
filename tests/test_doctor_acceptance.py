# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #59, `python ppf.py doctor`, one class per "Done when" line.

Every request goes through requests.Session.get, patched at the class so no socket is ever opened.
common.load_env is replaced so the real .env is never read.
"""

import io
import json
import re
import threading
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

import requests

import collect_bluesky
import collect_gh_discussions
import collect_youtube
import common
import ppf
import store

FAKE_GH = "github_pat_ACCEPTANCEfake00000000000000"
FAKE_SE = "seACCEPTANCEfakeKey0000(("
FAKE_YT = "AIzaACCEPTANCEfakeYoutubeKey000000"
BAD_YT = "bad-youtube-key-acceptance-0123456789"
KEYS = {"GITHUB_TOKEN": FAKE_GH, "STACKEXCHANGE_KEY": FAKE_SE, "YOUTUBE_API_KEY": FAKE_YT}
ALL = ["hn", "gh", "gd", "se", "ie", "rd", "bs", "yt", "as", "gr"]  # gr added by issue #62

YT_BAD_KEY_BODY = {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.",
                             "errors": [{"message": "API key not valid. Please pass a valid API key.",
                                         "domain": "global", "reason": "badRequest"}],
                             "status": "INVALID_ARGUMENT",
                             "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "API_KEY_INVALID"}]}}


def resp(status=200, body=None, headers=None, reason=None):
    r = requests.Response()
    r.status_code = status
    r.reason = reason or {200: "OK", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden"}.get(status, "")
    r._content = body.encode() if isinstance(body, str) else json.dumps(body if body is not None else {}).encode()
    r.headers.update(headers or {})
    return r


def good_routes():
    """(url fragment, answer) pairs; the first fragment found in the URL answers. Order matters for Bluesky."""
    return [
        ("hn.algolia.com", lambda: resp(body={"nbHits": 4321, "hits": [{}]})),
        ("api.github.com/rate_limit", lambda: resp(body={"resources": {
            "core": {"limit": 5000, "remaining": 4999, "reset": 1764939600},
            "search": {"limit": 30, "remaining": 30, "reset": 1764939600},
            "graphql": {"limit": 5000, "remaining": 4321, "reset": 1764939600}}})),
        ("api.stackexchange.com", lambda: resp(body={"items": [], "has_more": True, "quota_remaining": 9876,
                                                      "quota_max": 10000})),
        ("arctic-shift.photon-reddit.com", lambda: resp(body={"data": [{"created_utc": 1764892800, "id": "abc"}]})),
        ("public.api.bsky.app", lambda: resp(403, "<html>forbidden by administrative rules</html>")),
        ("://api.bsky.app", lambda: resp(body={"posts": [{"uri": "at://x"}]})),
        ("googleapis.com/youtube", lambda: resp(body={"items": [{"id": "vid"}]})),
        ("itunes.apple.com/search", lambda: resp(body={"resultCount": 1, "results": [
            {"trackId": 404249815, "trackName": "Salesforce", "kind": "software"}]})),
    ]


class Net:
    """A fake internet behind requests.Session.get. Records (url, params, headers, timeout, thread)."""

    def __init__(self, overrides=None, delay=0.0):
        self.routes = list(overrides or []) + good_routes()
        self.delay = delay
        self.calls = []
        self.lock = threading.Lock()

    def get(self, session_self, url, params=None, headers=None, timeout=None, **kw):
        with self.lock:
            self.calls.append((url, dict(params or {}), dict(headers or {}), timeout, threading.current_thread().name))
        if self.delay:
            threading.Event().wait(self.delay)  # not time.sleep, so a patched sleep cannot hide it
        for frag, answer in self.routes:
            if frag in url:
                return answer()
        raise AssertionError(f"unexpected request to {url}")

    def hosts(self):
        return {c[0].split("/")[2] for c in self.calls}


class DoctorAcceptanceBase(unittest.TestCase):
    def setUp(self):
        self.saved = set(common.SECRETS)
        collect_bluesky.REFUSED.clear()
        p = mock.patch.object(common, "load_env", self._fake_load_env)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        common.SECRETS.clear()
        common.SECRETS.update(self.saved)
        collect_bluesky.REFUSED.clear()

    @staticmethod
    def _fake_load_env():
        for name in common.SECRET_NAMES:
            if common.env(name):
                common.SECRETS.add(common.env(name))

    def doctor(self, argv, env=None, net=None):
        net = net or Net()
        out = io.StringIO()
        no_store = AssertionError("doctor must not touch the evidence store")

        def fake_get(session_self, url, *a, **kw):
            return net.get(session_self, url, *a, **kw)

        with mock.patch.dict("os.environ", {**(KEYS if env is None else env), "PPF_IE_EXPORTS_DIR": "", "PPF_IE_LOCAL_CSV": ""}, clear=True), \
             mock.patch.object(requests.Session, "get", fake_get), \
             mock.patch.object(ppf, "Store", side_effect=no_store), \
             mock.patch.object(store, "Store", side_effect=no_store), \
             redirect_stdout(out):
            start = time.perf_counter()
            rc = ppf.main(["doctor"] + argv)
            elapsed = time.perf_counter() - start
        return rc, out.getvalue(), net, elapsed

    @staticmethod
    def lines(text):
        """{short: line} for every line that starts with a source short name followed by ' ('."""
        found = {}
        for line in text.splitlines():
            m = re.match(r"^([a-z]{2}) \(", line)
            if m:
                found[m.group(1)] = line
        return found

    @staticmethod
    def status(line):
        m = re.search(r"\| (OK|FAIL|SKIP) \|", line)
        return m.group(1) if m else None


class DoneWhen1AllNineUnder30s(DoctorAcceptanceBase):
    """`python ppf.py doctor` prints a line for all 9 sources in under 30 seconds."""

    def test_prints_one_line_for_each_of_the_9_sources(self):
        rc, text, net, _ = self.doctor([])
        lines = self.lines(text)
        self.assertEqual(sorted(lines), sorted(ALL))
        self.assertEqual(sorted(ppf.SOURCES), sorted(ALL))
        for short, line in lines.items():
            self.assertEqual(self.status(line), "OK", line)
            self.assertRegex(line, r"\d+ ms\s*$", line)
        self.assertEqual(rc, 0)

    def test_checks_run_in_parallel_so_slow_endpoints_still_finish_well_under_30s(self):
        # Each answer takes 1 s. Run one after another, the ~10 requests would take ~10 s; in parallel the
        # slowest source (Bluesky, two hosts) takes ~2 s.
        rc, text, net, elapsed = self.doctor([], net=Net(delay=1.0))
        self.assertEqual(len(self.lines(text)), len(ALL))
        self.assertGreaterEqual(len(net.calls), len(ALL))
        self.assertLess(elapsed, 5.0, f"took {elapsed:.1f} s: checks look serial")
        self.assertGreater(len({c[4] for c in net.calls}), 1, "all requests came from one thread")

    def test_every_request_has_a_timeout_that_keeps_the_worst_case_under_30s(self):
        _, _, net, _ = self.doctor([])
        # Pool threads are reused across sources, so group by source (host) instead of by thread.
        source_of = {"hn.algolia.com": "hn", "api.stackexchange.com": "se", "arctic-shift.photon-reddit.com": "rd",
                     "public.api.bsky.app": "bs", "api.bsky.app": "bs", "www.googleapis.com": "yt",
                     "itunes.apple.com": "as"}
        per_source = {}
        for url, _, _, timeout, _ in net.calls:
            self.assertIsNotNone(timeout, f"no timeout on {url}")
            host = url.split("/")[2]
            key = source_of.get(host, url)  # the GitHub /rate_limit calls belong to gh, gd and gr, one each
            per_source.setdefault(key, []).append(timeout)
        # Worst case: every request a source sends hangs to its timeout. gh/gd/gr each send one /rate_limit call.
        worst = max(max(sum(t) for k, t in per_source.items() if k != "https://api.github.com/rate_limit"),
                    max(per_source.get("https://api.github.com/rate_limit", [0])))
        self.assertLess(worst, 30, per_source)

    def test_a_hanging_endpoint_becomes_a_fail_line_not_a_hang(self):
        def hang():
            raise requests.Timeout("read timed out")
        rc, text, net, elapsed = self.doctor([], net=Net([("hn.algolia.com", hang)]))
        lines = self.lines(text)
        self.assertEqual(len(lines), len(ALL))
        self.assertEqual(self.status(lines["hn"]), "FAIL")
        self.assertEqual(len([c for c in net.calls if "algolia" in c[0]]), 1)
        self.assertLess(elapsed, 30)


class DoneWhen2BadKey(DoctorAcceptanceBase):
    """With a bad key (YOUTUBE_API_KEY=bad...), that source shows FAIL with a plain reason, the others still run,
    and the exit code is 1."""

    def run_bad_youtube(self):
        env = dict(KEYS, YOUTUBE_API_KEY=BAD_YT)
        net = Net([("googleapis.com/youtube", lambda: resp(400, YT_BAD_KEY_BODY))])
        return self.doctor([], env=env, net=net)

    def test_bad_youtube_key_is_fail_with_plain_reason(self):
        rc, text, _, _ = self.run_bad_youtube()
        line = self.lines(text)["yt"]
        self.assertEqual(self.status(line), "FAIL", line)
        self.assertIn("API key not valid", line)
        self.assertIn("YOUTUBE_API_KEY", line)
        self.assertNotIn("Traceback", text)
        self.assertNotIn(BAD_YT, text)
        self.assertNotIn("key=", line)

    def test_bad_youtube_key_others_still_run(self):
        rc, text, net, _ = self.run_bad_youtube()
        lines = self.lines(text)
        self.assertEqual(len(lines), len(ALL))
        for short in ALL:
            if short != "yt":
                self.assertEqual(self.status(lines[short]), "OK", lines[short])
        for host in ("hn.algolia.com", "api.github.com", "api.stackexchange.com", "arctic-shift.photon-reddit.com",
                     "api.bsky.app", "itunes.apple.com"):
            self.assertIn(host, net.hosts())

    def test_bad_youtube_key_exit_code_1(self):
        rc, _, _, _ = self.run_bad_youtube()
        self.assertEqual(rc, 1)

    def test_bad_github_token_fails_plainly_and_exits_1(self):
        net = Net([("api.github.com/rate_limit", lambda: resp(401, {"message": "Bad credentials",
                                                                   "documentation_url": "https://docs.github.com"}))])
        rc, text, _, _ = self.doctor([], net=net)
        lines = self.lines(text)
        self.assertEqual(rc, 1)
        self.assertEqual(self.status(lines["gh"]), "FAIL")
        self.assertIn("Bad credentials", lines["gh"])
        self.assertIn("GITHUB_TOKEN", lines["gh"])
        self.assertEqual(self.status(lines["hn"]), "OK")
        self.assertNotIn(FAKE_GH, text)


class DoneWhen3MissingKey(DoctorAcceptanceBase):
    """With a key missing for a source that needs one, the source shows SKIP or FAIL, with the same wording
    search uses for that case."""

    def search_notes(self, module):
        notes = []
        with mock.patch.dict("os.environ", {}, clear=True), \
             mock.patch.object(requests.Session, "get", side_effect=AssertionError("no request without a key")):
            try:
                module.search(requests.Session(), common.load_config(), "flow", None, notes=notes)
            except common.SourceSkipped as e:  # issue #80: the skip sentence comes with the exception
                notes.append(str(e))
        return notes

    def test_missing_youtube_key_same_wording_as_search(self):
        rc, text, net, _ = self.doctor(["--sources", "yt"], env={})
        line = self.lines(text)["yt"]
        self.assertIn(self.status(line), ("SKIP", "FAIL"))
        (note,) = self.search_notes(collect_youtube)
        self.assertIn(note, line)
        self.assertFalse(net.calls, "no YouTube request without a key")

    def test_missing_github_token_for_discussions_same_wording_as_search(self):
        rc, text, net, _ = self.doctor(["--sources", "gd"], env={})
        line = self.lines(text)["gd"]
        self.assertIn(self.status(line), ("SKIP", "FAIL"))
        (note,) = self.search_notes(collect_gh_discussions)
        self.assertIn(note, line)

    def test_missing_keys_on_a_full_run_exit_0_when_only_skips(self):
        rc, text, _, _ = self.doctor([], env={})
        lines = self.lines(text)
        self.assertEqual(len(lines), len(ALL))
        self.assertEqual(self.status(lines["yt"]), "SKIP")
        self.assertEqual(self.status(lines["gd"]), "SKIP")
        self.assertEqual(rc, 0)


class DoneWhen4SourcesAndJson(DoctorAcceptanceBase):
    """`--sources hn,se` and `--format json` work."""

    def test_sources_hn_se_checks_only_those(self):
        rc, text, net, _ = self.doctor(["--sources", "hn,se"])
        self.assertEqual(rc, 0)
        self.assertEqual(sorted(self.lines(text)), ["hn", "se"])
        self.assertEqual(net.hosts(), {"hn.algolia.com", "api.stackexchange.com"})

    def test_format_json_is_valid_and_matches_text(self):
        _, text, _, _ = self.doctor([])
        rc, out, _, _ = self.doctor(["--format", "json"])
        data = json.loads(out)
        self.assertEqual(rc, 0)
        checks = data["checks"]
        self.assertEqual([c["source"] for c in checks], list(ppf.SOURCES))
        text_status = {s: self.status(l) for s, l in self.lines(text).items()}
        self.assertEqual({c["source"]: c["status"] for c in checks}, text_status)
        for c in checks:
            for field in ("checked", "detail", "ms"):
                self.assertIn(field, c)
        for value in KEYS.values():
            self.assertNotIn(value, out)

    def test_sources_and_json_together_with_a_failure(self):
        net = Net([("api.stackexchange.com", lambda: resp(400, {"error_id": 400, "error_name": "bad_parameter",
                                                                "error_message": "`key` doesn't match a known application"}))])
        rc, out, _, _ = self.doctor(["--sources", "hn,se", "--format", "json"], net=net)
        data = json.loads(out)
        self.assertEqual(rc, 1)
        self.assertEqual({c["source"]: c["status"] for c in data["checks"]}, {"hn": "OK", "se": "FAIL"})
        self.assertNotIn(FAKE_SE, out)


class DoneWhen5MockedSuite(DoctorAcceptanceBase):
    """Unit tests mock every network call (the full-suite count is checked by running the suite)."""

    def test_no_socket_is_opened_by_a_full_doctor_run(self):
        import socket
        with mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used")):
            rc, text, _, _ = self.doctor([])
        self.assertEqual(len(self.lines(text)), len(ALL))


class DoneWhen6Docs(unittest.TestCase):
    """README, docs/project.md (file layout, in CLAUDE.md before issue #168), docs/scoring.md (output lines, moved there in issue #89) and
    docs/skill/SKILL.md mention `doctor`; the skill tells a
    Claude caller to run it when a source errors."""

    @staticmethod
    def read(rel):
        return (common.ROOT / rel).read_text(encoding="utf-8")

    def test_readme_mentions_doctor(self):
        self.assertIn("ppf.py doctor", self.read("README.md"))

    def test_file_layout_mentions_doctor(self):
        text = self.read("docs/project.md")
        layout = text.split("## File layout", 1)[1].split("\n## ", 1)[0]
        self.assertIn("doctor", layout)

    def test_scoring_md_output_lines_mention_doctor(self):
        text = self.read("docs/scoring.md")
        output = [l for l in text.splitlines() if l.strip().startswith("5. **Output.**")]
        self.assertTrue(output, "no Output step in docs/scoring.md")
        self.assertIn("ppf.py doctor", output[0])
        self.assertRegex(output[0], r"OK.*FAIL.*SKIP")

    def test_skill_tells_caller_to_run_doctor_when_a_source_errors(self):
        text = self.read("docs/skill/SKILL.md")
        i = text.find("ppf.py doctor")
        self.assertGreaterEqual(i, 0, "SKILL.md never shows the doctor command")
        before = text[max(0, i - 600):i].lower()
        self.assertTrue(re.search(r"\b(fails|failed|errors?)\b", before), before[-300:])


if __name__ == "__main__":
    unittest.main()
