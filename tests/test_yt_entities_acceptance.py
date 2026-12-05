# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #46: YouTube rows show HTML entities in video titles.

One test class per "Done when" line, in the issue's order. Offline: requests.Session.get is replaced by a
fake that answers by URL, common.load_env is mocked so no .env is read, the key lives only in a patched
os.environ, time.sleep is patched out and the store is in memory.

Written by the tester agent, not by the author of the feature.
"""

import copy
import io
import json
import logging
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest import mock

import requests

import collect_youtube
import common
import ppf
from common import load_config

KEY = "AIzaENTITIES-FAKE-KEY-0123456789abcdefghijk"
NOW = datetime.now(timezone.utc).replace(microsecond=0)
PUBLISHED = (NOW - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")

YT_BASE = "https://www.googleapis.com/youtube/v3"
ENTITIES = ("&#39;", "&amp;", "&quot;")

# The title from the issue, as search.list returns it (HTML-escaped).
ISSUE_TITLE = "Our Favourite Running Shoes 2026 | Tom&#39;s full list of best running shoes this year"
ISSUE_TITLE_CLEAN = "Our Favourite Running Shoes 2026 | Tom's full list of best running shoes this year"

VIDEOS = [
    {"kind": "youtube#searchResult", "id": {"kind": "youtube#video", "videoId": "vidEnt001"},
     "snippet": {"title": ISSUE_TITLE, "channelTitle": "The Run Testers"}},
    {"kind": "youtube#searchResult", "id": {"kind": "youtube#video", "videoId": "vidEnt002"},
     "snippet": {"title": "Shoes &amp; Socks: the &quot;best&quot; picks", "channelTitle": "Run &amp; Review"}},
]
VIDEOS_CLEAN = {"vidEnt001": "Our Favourite Running Shoes 2026 | Tom's full list of best running shoes this year "
                             "(The Run Testers)",
                "vidEnt002": 'Shoes & Socks: the "best" picks (Run & Review)'}


def comment_thread(video_id: str, comment_id: str, text: str, likes: int) -> dict:
    return {"kind": "youtube#commentThread", "id": comment_id,
            "snippet": {"videoId": video_id, "totalReplyCount": 4,
                        "topLevelComment": {"kind": "youtube#comment", "id": comment_id,
                                            "snippet": {"textDisplay": text, "likeCount": likes,
                                                        "publishedAt": PUBLISHED, "updatedAt": PUBLISHED}}}}


COMMENTS = {
    "vidEnt001": [comment_thread("vidEnt001", "UgcA1", "The heel wore through in two months on these shoes", 120)],
    "vidEnt002": [comment_thread("vidEnt002", "UgcB1", "Toe box too narrow, my knees hurt after 10k in them", 80)],
}


def fake_response(status: int, payload) -> mock.Mock:
    resp = mock.Mock()
    resp.status_code = status
    resp.json.return_value = payload
    resp.headers = {}
    resp.text = json.dumps(payload)
    resp.reason = "fake"
    resp.raise_for_status.return_value = None
    return resp


class FakeInternet:
    def __init__(self):
        self.calls = []

    def __call__(self, url, params=None, headers=None, timeout=None):
        params = dict(params or {})
        self.calls.append((url, params))
        if url == f"{YT_BASE}/search":
            return fake_response(200, {"items": copy.deepcopy(VIDEOS)})
        if url == f"{YT_BASE}/commentThreads":
            return fake_response(200, {"items": copy.deepcopy(COMMENTS.get(params["videoId"], []))})
        if url == f"{YT_BASE}/videos":
            return fake_response(200, {"items": [{"id": "x"}]})
        raise AssertionError(f"unexpected request to {url}")


def make_config() -> dict:
    cfg = copy.deepcopy(load_config())
    cfg["paths"]["store"] = ":memory:"
    cfg["youtube"]["delay_seconds"] = 0
    cfg["youtube"]["search_min_likes"] = 0
    return cfg


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    """Run `python ppf.py <argv>` offline; returns (exit code, stdout, captured log lines)."""
    cfg = make_config()
    collect_youtube._WARNED_NO_KEY = False
    out, logbuf = io.StringIO(), io.StringIO()
    handler = logging.StreamHandler(logbuf)
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    old_level = common.log.level
    common.log.addHandler(handler)
    common.log.setLevel(logging.INFO)
    try:
        with mock.patch.object(common, "load_config", return_value=cfg), \
             mock.patch.object(common, "load_env"), \
             mock.patch.dict("os.environ", {"YOUTUBE_API_KEY": KEY}, clear=True), \
             mock.patch.object(requests.Session, "get", side_effect=FakeInternet()), \
             mock.patch("time.sleep"), redirect_stdout(out):
            rc = ppf.main(argv)
    finally:
        common.log.removeHandler(handler)
        common.log.setLevel(old_level)
        collect_youtube._WARNED_NO_KEY = False
        common.SECRETS.discard(KEY)
    return rc, out.getvalue(), logbuf.getvalue()


REPRO = ["search", "best running shoes", "--sources", "yt", "--since", "12m", "--refresh"]


class ReproduceCommandPrintsTitlesWithNoEntities(unittest.TestCase):
    """Done when: the reproduce command `python ppf.py search "best running shoes" --sources yt --since 12m
    --refresh` prints video titles with no `&#39;`, `&amp;` or `&quot;`."""

    def assert_clean(self, text: str, where: str):
        for entity in ENTITIES:
            self.assertNotIn(entity, text, f"{entity} in {where}:\n{text}")

    def test_markdown_output_has_unescaped_titles_and_no_entities(self):
        rc, out, _ = run_cli(REPRO)
        self.assertEqual(rc, 0, out)
        self.assert_clean(out, "markdown output")
        self.assertIn("Tom's full list of best running shoes this year (The Run Testers)", out)
        self.assertIn('Shoes & Socks: the "best" picks (Run & Review)', out)

    def test_json_output_snippets_carry_the_unescaped_titles(self):
        rc, out, _ = run_cli(REPRO + ["--format", "json"])
        self.assertEqual(rc, 0, out)
        rows = json.loads(out)["rows"]
        self.assertEqual(len(rows), 2, rows)
        for row in rows:
            # JSON rows carry the body as `snippet` (cut to search.snippet_chars).
            self.assert_clean(row["snippet"], f"snippet of {row['best_url']}")
            vid = "vidEnt001" if "vidEnt001" in row["best_url"] else "vidEnt002"
            self.assertTrue(row["snippet"].startswith(f"[{VIDEOS_CLEAN[vid][:60]}"), row["snippet"])

    def test_compact_output_has_no_entities(self):
        rc, out, _ = run_cli(REPRO + ["--format", "compact"])
        self.assertEqual(rc, 0, out)
        self.assert_clean(out, "compact output")

    def test_log_lines_name_videos_without_entities(self):
        rc, _, logs = run_cli(REPRO)
        self.assertEqual(rc, 0)
        self.assertIn("vidEnt001", logs, "the per-video log line is missing")
        self.assert_clean(logs, "log")
        self.assertIn("Tom's full list", logs)


class UnitTestSearchListItemWithEntitiesChecksBody(unittest.TestCase):
    """Done when: a unit test feeds a `search.list` item whose title holds `&#39;` and `&amp;` and checks
    the record body."""

    def test_search_list_title_with_apostrophe_and_ampersand_entities_reaches_the_body_unescaped(self):
        session = mock.Mock()
        session.get.side_effect = FakeInternet()
        cfg = make_config()
        since = NOW - timedelta(days=365)
        with mock.patch.dict("os.environ", {"YOUTUBE_API_KEY": KEY}), mock.patch("time.sleep"):
            try:
                records = collect_youtube.search(session, cfg, "best running shoes", since)
            finally:
                common.SECRETS.discard(KEY)
        bodies = {r["url"]: r["body"] for r in records}
        self.assertEqual(len(bodies), 2, bodies)
        a = next(b for u, b in bodies.items() if "vidEnt001" in u)
        b = next(b for u, b in bodies.items() if "vidEnt002" in u)
        self.assertEqual(a, f"[{VIDEOS_CLEAN['vidEnt001']}] The heel wore through in two months on these shoes")
        self.assertEqual(b, f"[{VIDEOS_CLEAN['vidEnt002']}] Toe box too narrow, my knees hurt after 10k in them")
        for body in bodies.values():
            for entity in ENTITIES:
                self.assertNotIn(entity, body)

    def test_fetch_videos_unescapes_title_and_channel(self):
        session = mock.Mock()
        session.get.side_effect = FakeInternet()
        budget = collect_youtube.Budget(600, 1)
        videos = collect_youtube.fetch_videos(session, make_config(), "best running shoes", None, KEY, budget)
        self.assertEqual(videos[0]["title"], ISSUE_TITLE_CLEAN)
        self.assertEqual(videos[1]["title"], 'Shoes & Socks: the "best" picks')
        self.assertEqual(videos[1]["channel"], "Run & Review")


if __name__ == "__main__":
    unittest.main()
