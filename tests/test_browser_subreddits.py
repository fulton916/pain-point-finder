# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Browser, extension, tab and bookmark questions ask user subreddits (real-question test 2026-12-06,
Gap 5: Chrome extension demand questions rested on r/chrome_extensions, a developer subreddit of launch
posts). Reads the real config.yaml; no network."""

import unittest

import collect_reddit
from common import load_config


def subs_for(question: str) -> list[str]:
    return collect_reddit.topic_subreddits(load_config(), question)[0]


class BrowserTopicTests(unittest.TestCase):
    def test_chrome_extension_tab_manager(self):
        self.assertEqual(subs_for("chrome extension tab manager"),
                         ["chrome", "browsers", "chrome_extensions", "productivity"])

    def test_user_subreddits_come_before_the_developer_one(self):
        subs = subs_for("chrome extension paid")
        self.assertLess(subs.index("chrome"), subs.index("chrome_extensions"))
        self.assertLess(subs.index("browsers"), subs.index("chrome_extensions"))

    def test_browser_extension(self):
        self.assertEqual(subs_for("browser extension"), ["browsers", "chrome", "firefox"])

    def test_browser_extension_skips_the_developer_subreddit(self):
        self.assertNotIn("chrome_extensions", subs_for("browser extensions for privacy"))

    def test_bookmark_manager(self):
        self.assertEqual(subs_for("bookmark manager"), ["browsers", "chrome", "productivity"])

    def test_bookmarks_alone(self):
        self.assertEqual(subs_for("sync bookmarks across devices"), ["browsers", "chrome", "productivity"])

    def test_too_many_tabs(self):
        self.assertEqual(subs_for("too many tabs open"), ["browsers", "chrome", "productivity"])

    def test_firefox_addon(self):
        self.assertEqual(subs_for("firefox addon"), ["firefox", "browsers"])

    # No bare "tab"/"tabs" key: these questions are not about browsers.
    def test_guitar_tabs_do_not_match(self):
        self.assertEqual(subs_for("guitar tabs for beginners"), [])

    def test_keep_tabs_does_not_match(self):
        self.assertEqual(subs_for("how to keep tabs on spending"), [])

    def test_spreadsheet_tab_does_not_match(self):
        self.assertEqual(subs_for("excel tab colors"), [])

    def test_no_bare_tab_key(self):
        keys = {str(k).lower() for k in load_config()["reddit"]["topics"]}
        self.assertNotIn("tab", keys)
        self.assertNotIn("tabs", keys)

    # "bookmarks" is generic: another topic wins over it.
    def test_bookmarks_is_generic(self):
        self.assertIn("bookmarks", load_config()["reddit"]["generic_topics"])
        self.assertEqual(subs_for("salesforce bookmarks"),
                         ["salesforce", "SalesforceDeveloper", "salesforceadmin"])


if __name__ == "__main__":
    unittest.main()
