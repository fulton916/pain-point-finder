# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Gap tests for common.py and store.py: redact, load_env, now_iso, the JSONL
round trip, Store.purge, Store.history and Store.counts, and the cacheable column added to an old database.
No network; temp folders; made-up keys and data."""

import os
import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import common
from common import make_record
from store import Store


def rec(source, url, fetched="2026-11-01T00:00:00+00:00"):
    return make_record(source=source, url=url, title="t", body="b", score=1, fetched_at=fetched)


class RedactTests(unittest.TestCase):
    def setUp(self):
        self._saved = set(common.SECRETS)
        common.SECRETS.clear()

    def tearDown(self):
        common.SECRETS.clear()
        common.SECRETS.update(self._saved)

    def test_plain_key_masked(self):
        common.SECRETS.add("fakekey123")
        self.assertEqual(common.redact("url?key=fakekey123&x=1"), "url?key=***&x=1")


class LoadEnvTests(unittest.TestCase):
    def setUp(self):
        self._saved = set(common.SECRETS)
        common.SECRETS.clear()

    def tearDown(self):
        common.SECRETS.clear()
        common.SECRETS.update(self._saved)

    def test_load_env_registers_secret_values_only(self):
        env = {"GITHUB_TOKEN": "  fake-gh-token  ", "STACKEXCHANGE_KEY": "", "OTHER": "visible"}
        with mock.patch.object(common, "load_dotenv"), mock.patch.dict(os.environ, env):
            os.environ.pop("YOUTUBE_API_KEY", None)
            common.load_env()
        self.assertEqual(common.SECRETS, {"fake-gh-token"})

    def test_env_strips_and_defaults_empty(self):
        with mock.patch.dict(os.environ, {"PPF_FAKE": "  v  "}):
            self.assertEqual(common.env("PPF_FAKE"), "v")
        self.assertEqual(common.env("PPF_NOT_SET_ANYWHERE"), "")


class TimeAndJsonlTests(unittest.TestCase):
    def test_now_iso_is_utc_whole_seconds(self):
        s = common.now_iso()
        parsed = datetime.fromisoformat(s)
        self.assertEqual(parsed.utcoffset().total_seconds(), 0)
        self.assertEqual(parsed.microsecond, 0)

    def test_jsonl_round_trip_keeps_unicode_and_skips_blank_lines(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "sub" / "out.jsonl"
            records = [make_record(source="s", url="u1", title="caf\u00e9 \u2713"), make_record(source="s", url="u2")]
            self.assertEqual(common.write_jsonl(path, records), 2)
            self.assertIn("caf\u00e9", path.read_text(encoding="utf-8"))  # ensure_ascii False
            with open(path, "a", encoding="utf-8") as f:
                f.write("\n   \n")
            self.assertEqual(list(common.read_jsonl(path)), records)

    def test_write_jsonl_empty_gives_zero_and_empty_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "e.jsonl"
            self.assertEqual(common.write_jsonl(path, []), 0)
            self.assertEqual(list(common.read_jsonl(path)), [])

    def test_validate_record_ok_and_non_numeric(self):
        ok = make_record(source="s", url="u", title="t", fetched_at="x", score=3)
        self.assertEqual(common.validate_record(ok), [])
        ok["views"] = "many"
        self.assertTrue(any("views" in p for p in common.validate_record(ok)))


class StoreGapTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")

    def tearDown(self):
        self.store.close()

    def test_purge_removes_only_old_rows_of_that_source_and_their_hits(self):
        old, new, other = rec("yt", "o"), rec("yt", "n", "2026-12-01T00:00:00+00:00"), rec("gh", "g")
        self.store.upsert([old, new, other])
        self.store.log_query("q", "yt", "s", "2026-12-01T00:00:00+00:00", [old, new])
        self.assertEqual(self.store.purge("yt", "2026-11-15T00:00:00+00:00"), 1)
        self.assertEqual(self.store.counts(), {"gh": 1, "yt": 1})
        hits = self.store.conn.execute("SELECT url FROM query_hits").fetchall()
        self.assertEqual([h["url"] for h in hits], ["n"])

    def test_purge_nothing_old_returns_zero(self):
        self.store.upsert([rec("yt", "a")])
        self.assertEqual(self.store.purge("yt", "2020-01-01T00:00:00+00:00"), 0)

    def test_counts_empty_store(self):
        self.assertEqual(self.store.counts(), {})

    def test_history_groups_sources_of_one_run_newest_first_and_limits(self):
        a, b = rec("gh", "a"), rec("hn", "b")
        self.store.log_query("Flow  Limits", "gh", "since=2025-01-01|x", "2026-11-02T00:00:00+00:00", [a])
        self.store.log_query("Flow Limits", "hn", "since=2025-01-01|x", "2026-11-02T00:00:00+00:00", [a, b])
        self.store.log_query("other", "gh", "plain", "2026-11-01T00:00:00+00:00", [])
        runs = self.store.history()
        self.assertEqual([r["query"] for r in runs], ["flow limits", "other"])
        self.assertEqual(runs[0]["sources"], ["gh", "hn"])
        self.assertEqual(runs[0]["records"], 3)
        self.assertEqual(runs[0]["since"], "2025-01-01")
        self.assertEqual(runs[1]["since"], "")
        self.assertEqual(len(self.store.history(limit=1)), 1)

    def test_uncacheable_newest_run_hides_older_cache(self):
        a = rec("gh", "a")
        self.store.upsert([a])
        t0 = "2026-11-01T00:00:00+00:00"
        self.store.log_query("q", "gh", "s", t0, [a])
        self.store.log_query("q", "gh", "s", "2026-11-01T01:00:00+00:00", [a], cacheable=False)
        now = datetime.fromisoformat("2026-11-01T02:00:00+00:00")
        self.assertIsNone(self.store.cached("q", "gh", "s", 24, now))

    def test_old_database_without_cacheable_column_is_upgraded(self):
        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d) / "old.db")
            conn = sqlite3.connect(path)
            conn.execute("CREATE TABLE queries (id INTEGER PRIMARY KEY AUTOINCREMENT, query_key TEXT NOT NULL, "
                         "source TEXT NOT NULL, scope TEXT NOT NULL, fetched_at TEXT NOT NULL, hit_count INTEGER NOT NULL)")
            conn.execute("INSERT INTO queries (query_key, source, scope, fetched_at, hit_count) VALUES ('q','gh','s','t',0)")
            conn.commit()
            conn.close()
            s = Store(path)
            try:
                row = s.conn.execute("SELECT cacheable FROM queries").fetchone()
                self.assertEqual(row["cacheable"], 1)
            finally:
                s.close()


if __name__ == "__main__":
    unittest.main()
