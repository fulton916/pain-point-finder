# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Extra branch tests for common.py: get_json retries, Retry-After handling, redact, clean_html."""

import unittest
from unittest import mock

import requests

import common


def fake_resp(status=200, payload=None, headers=None, text="", reason="Reason"):
    r = mock.Mock()
    r.status_code = status
    r.headers = headers or {}
    r.text = text
    r.reason = reason
    r.json.return_value = payload
    if status >= 400:
        r.raise_for_status.side_effect = requests.HTTPError("boom with secret url")
    else:
        r.raise_for_status.return_value = None
    return r


class GetJsonTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(common.time, "sleep")
        self.sleep = p.start()
        self.addCleanup(p.stop)

    def session(self, *outcomes):
        s = mock.Mock()
        s.get.side_effect = list(outcomes)
        return s

    def test_success_returns_json_and_response(self):
        resp = fake_resp(200, {"a": 1})
        data, got = common.get_json(self.session(resp), "http://x")
        self.assertEqual(data, {"a": 1})
        self.assertIs(got, resp)
        self.sleep.assert_not_called()

    def test_headers_merged_over_defaults(self):
        s = self.session(fake_resp(200, {}))
        common.get_json(s, "http://x", headers={"Accept": "text/plain", "X-Test": "1"})
        sent = s.get.call_args.kwargs["headers"]
        self.assertEqual(sent["Accept"], "text/plain")
        self.assertEqual(sent["X-Test"], "1")
        self.assertEqual(sent["User-Agent"], common.USER_AGENT)

    def test_5xx_retried_with_exponential_backoff(self):
        s = self.session(fake_resp(500), fake_resp(502), fake_resp(200, {"ok": True}))
        data, _ = common.get_json(s, "http://x")
        self.assertEqual(data, {"ok": True})
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [2.0, 4.0])

    def test_backoff_capped_at_60(self):
        outcomes = [fake_resp(503)] * 7 + [fake_resp(200, {})]
        common.get_json(self.session(*outcomes), "http://x", max_tries=8)
        delays = [c.args[0] for c in self.sleep.call_args_list]
        self.assertEqual(delays, [2.0, 4.0, 8.0, 16.0, 32.0, 60, 60])

    def test_5xx_every_time_raises_runtime_error_without_final_sleep(self):
        s = self.session(fake_resp(500), fake_resp(500))
        with self.assertRaises(RuntimeError) as cm:
            common.get_json(s, "http://x", max_tries=2)
        self.assertIn("HTTP 500", str(cm.exception))
        self.assertEqual(self.sleep.call_count, 1)

    def test_connection_error_retried_then_succeeds(self):
        s = self.session(requests.ConnectionError("down"), fake_resp(200, {"v": 2}))
        data, _ = common.get_json(s, "http://x")
        self.assertEqual(data, {"v": 2})
        self.assertEqual(self.sleep.call_count, 1)

    def test_connection_error_message_is_redacted_on_giving_up(self):
        with mock.patch.object(common, "SECRETS", {"S3CRET"}):
            s = self.session(requests.ConnectionError("bad key=S3CRET"))
            with self.assertRaises(RuntimeError) as cm:
                common.get_json(s, "http://x", max_tries=1)
        self.assertNotIn("S3CRET", str(cm.exception))
        self.assertIn("***", str(cm.exception))

    def test_max_tries_zero_reports_no_attempts(self):
        with self.assertRaises(RuntimeError) as cm:
            common.get_json(self.session(), "http://x", max_tries=0)
        self.assertIn("no attempts made", str(cm.exception))

    def test_429_uses_retry_after_plus_one(self):
        s = self.session(fake_resp(429, headers={"Retry-After": "5"}), fake_resp(200, {}))
        common.get_json(s, "http://x")
        self.sleep.assert_called_once_with(6.0)

    def test_retry_after_zero_waits_at_least_two(self):
        s = self.session(fake_resp(429, headers={"Retry-After": "0"}), fake_resp(200, {}))
        common.get_json(s, "http://x")
        self.sleep.assert_called_once_with(2.0)

    def test_unparseable_retry_after_falls_back_to_backoff(self):
        s = self.session(fake_resp(403, headers={"Retry-After": "Wed, 21 Oct"}), fake_resp(200, {}))
        common.get_json(s, "http://x")
        self.sleep.assert_called_once_with(2.0)

    def test_rate_limit_reset_header_used(self):
        with mock.patch.object(common.time, "time", return_value=1000.0):
            s = self.session(fake_resp(403, headers={"X-RateLimit-Reset": "1010"}), fake_resp(200, {}))
            common.get_json(s, "http://x")
        self.sleep.assert_called_once_with(11.0)

    def test_rate_limited_gives_up_with_redacted_message(self):
        with mock.patch.object(common, "SECRETS", {"S3CRET"}):
            s = self.session(fake_resp(429, text="denied S3CRET"), fake_resp(429, text="denied S3CRET"))
            with self.assertRaises(common.RateLimited) as cm:
                common.get_json(s, "http://x", max_tries=2)
        self.assertNotIn("S3CRET", str(cm.exception))
        self.assertIn("429", str(cm.exception))

    def test_404_raises_http_error_without_query_string_and_no_retry(self):
        s = self.session(fake_resp(404, reason="Not Found"))
        with self.assertRaises(requests.HTTPError) as cm:
            common.get_json(s, "http://x/path", params={"key": "S3CRET"})
        msg = str(cm.exception)
        self.assertIn("404 Not Found from http://x/path", msg)
        self.assertNotIn("S3CRET", msg)
        self.assertEqual(s.get.call_count, 1)
        self.assertEqual(cm.exception.response.status_code, 404)

    def test_stats_counts_every_request(self):
        common.STATS["requests"] = 0
        s = self.session(fake_resp(500), fake_resp(200, {}))
        common.get_json(s, "http://x")
        self.assertEqual(common.STATS["requests"], 2)


class RateLimitWaitTests(unittest.TestCase):
    def test_no_headers_gives_none(self):
        self.assertIsNone(common._rate_limit_wait(fake_resp(429)))

    def test_bad_reset_gives_none(self):
        self.assertIsNone(common._rate_limit_wait(fake_resp(429, headers={"X-RateLimit-Reset": "soon"})))

    def test_past_reset_waits_two(self):
        with mock.patch.object(common.time, "time", return_value=5000.0):
            self.assertEqual(common._rate_limit_wait(fake_resp(429, headers={"X-RateLimit-Reset": "10"})), 2.0)


class RedactTests(unittest.TestCase):
    def test_masks_every_occurrence_and_every_secret(self):
        with mock.patch.object(common, "SECRETS", {"aaa", "bbb"}):
            self.assertEqual(common.redact("aaa and bbb and aaa"), "*** and *** and ***")

    def test_empty_secret_ignored(self):
        with mock.patch.object(common, "SECRETS", {""}):
            self.assertEqual(common.redact("hello"), "hello")

    def test_no_secrets_unchanged(self):
        with mock.patch.object(common, "SECRETS", set()):
            self.assertEqual(common.redact("hello"), "hello")


class CleanHtmlTests(unittest.TestCase):
    def test_br_variants_become_newlines(self):
        self.assertEqual(common.clean_html("a<br>b<br/>c<br />d"), "a\nb\nc\nd")

    def test_paragraphs_become_blank_lines(self):
        self.assertEqual(common.clean_html("<p>one</p><p>two</p>"), "one\n\ntwo")

    def test_entities_unescaped_after_tag_strip(self):
        self.assertEqual(common.clean_html("<b>Tom &amp; Jerry</b> &lt;3"), "Tom & Jerry <3")

    def test_escaped_tag_text_survives(self):
        # &lt;b&gt; is text, not a tag, so it must not be stripped.
        self.assertEqual(common.clean_html("use &lt;b&gt; here"), "use <b> here")

    def test_empty_and_whitespace(self):
        self.assertEqual(common.clean_html(""), "")
        self.assertEqual(common.clean_html("  <p> "), "")


class SmallHelpersTests(unittest.TestCase):
    def test_has_phrase_whole_words_in_order(self):
        w = common.words_of("The VA claim rating")
        self.assertTrue(common.has_phrase(w, "va claim"))
        self.assertFalse(common.has_phrase(w, "claim va"))
        self.assertFalse(common.has_phrase(w, "va cl"))
        self.assertFalse(common.has_phrase(w, ""))

    def test_words_of_none_and_underscore(self):
        self.assertEqual(common.words_of(None), [])
        self.assertEqual(common.words_of("snake_case Ünï"), ["snake", "case", "ünï"])

    def test_parse_since_bad_text_raises(self):
        with self.assertRaises(ValueError):
            common.parse_since("yesterday")

    def test_shift_months_clamps_day(self):
        from datetime import datetime, timezone
        dt = datetime(2025, 3, 31, tzinfo=timezone.utc)
        self.assertEqual(common._shift_months(dt, 1).date().isoformat(), "2025-02-28")
        self.assertEqual(common._shift_months(datetime(2024, 3, 31, tzinfo=timezone.utc), 1).date().isoformat(),
                         "2024-02-29")
        self.assertEqual(common._shift_months(datetime(2025, 1, 15, tzinfo=timezone.utc), 2).date().isoformat(),
                         "2024-11-15")

    def test_make_record_unknown_field_raises(self):
        with self.assertRaises(ValueError):
            common.make_record(bogus=1)

    def test_validate_record_flags_problems(self):
        rec = common.make_record(source="s", url="u", title="t", fetched_at="x", score="high")
        problems = common.validate_record(rec)
        self.assertEqual(len(problems), 1)
        self.assertIn("score is not a number", problems[0])
        self.assertTrue(any("missing" in p for p in common.validate_record({})))


if __name__ == "__main__":
    unittest.main()
