# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Exercise the actual Playwright controller and widget reader. All requests stay in the fixture."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import collect_ideaexchange as browser
import idea_review
import import_ideaexchange as ie
import ppf
from common import ROOT

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


@unittest.skipUnless(sync_playwright and os.getenv("PPF_TEST_IDEAS_BROWSER"), "opt-in simulated Chrome tests")
class OfflineChrome(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        cls.chrome = cls.playwright.chromium.launch(channel="chrome", headless=True,
                                                    args=["--host-resolver-rules=MAP * ~NOTFOUND"])
        cls.addClassCleanup(cls.chrome.close)

    def setUp(self):
        self.page = self.chrome.new_page(service_workers="block")
        self.addCleanup(self.page.close)
        self.html = (ROOT / "tests/extension/review_page.html").read_text(encoding="utf-8")
        self.page.route("**/*", lambda route: route.fulfill(body=self.html, content_type="text/html")
                        if route.request.url == browser.SEARCH else route.abort())
        self.page.set_default_timeout(5000)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.enterContext(patch.object(browser, "DELAY", 0))
        self.enterContext(patch.object(browser, "TIMEOUT", 3))
        self.enterContext(patch.object(browser, "SETTLE", 0.8))

    def test_refresh_command_drives_chrome_without_extra_flags(self):
        # Run the actual CLI and browser context manager with the same network-isolated page as the other tests.
        starter = self.directory / "starter.csv"
        local = self.directory / "saved.csv"
        starter.write_text(",".join(ie.REQUIRED_COLUMNS) + "\n", encoding="utf-8")
        cfg = {"ideaexchange": {"csv_path": str(starter), "categories": ["Sales", "Service"]}}
        with patch.dict(os.environ, PPF_IE_LOCAL_CSV=str(local), PPF_IE_EXPORTS_DIR=""), \
                patch.object(ppf.common, "load_config", return_value=cfg), \
                patch("playwright.sync_api.sync_playwright") as driver, \
                patch.object(idea_review, "runtime"), patch.object(idea_review, "review") as publish:
            chrome = driver.return_value.__enter__.return_value.chromium.launch.return_value
            chrome.new_page.return_value = self.page
            self.assertEqual(ppf.main(["ideas", "refresh"]), 0)
            chrome.close.assert_called_once_with()
        results = publish.call_args.args[2]
        self.assertEqual({name: len(rows) for name, rows in results.items()}, {"Sales": 4, "Service": 4})

    def test_filter_paging_snippets_and_completed_checkpoint(self):
        self.assertEqual(list(browser.filter_options(self.page)), ["Sales", "Service", "Sample cloud"])
        result = browser.pull(self.page, self.directory, ["sales", "Service"])
        self.assertEqual(list(result), ["Sales", "Service"])
        self.assertEqual(len(result["Service"]), 4)
        self.assertEqual(result["Sales"][3]["snippet"], "This is the sample description for item 3.")
        self.assertEqual(result["Service"][0]["points"], "0")
        self.assertEqual(result["Service"][0]["substatus"], "Partial")
        self.assertNotIn("Test Person", str(result))
        with patch.object(browser, "collect", side_effect=AssertionError("repeated complete category")):
            self.assertEqual(result, browser.pull(self.page, self.directory, ["Sales", "Service"]))

    def test_timeout_keeps_partial_then_replays(self):
        self.html = self.html.replace("const size", "window.stall=true; const size")
        with self.assertRaisesRegex(browser.Incomplete, "Sales incomplete"):
            browser.pull(self.page, self.directory, ["Sales"])
        checkpoint = next((self.directory / "checkpoints").glob("*/*.json"))
        data = json.loads(checkpoint.read_text())
        self.assertFalse(data["done"])
        self.assertEqual(len(data["rows"]), 2)
        self.html = self.html.replace("window.stall=true;", "")
        self.assertEqual(len(browser.pull(self.page, self.directory, ["Sales"])["Sales"]), 4)

    def test_visible_checkbox_category_group_and_all_categories(self):
        self.html = self.html.replace("<label>Product Category", "<label hidden>Product Category").replace(
            "<main>", """<fieldset><legend>Product Categories</legend>
            <label><input type="checkbox" onchange="product.selectedIndex=1; product.onchange()">Sales (4)</label>
            <label><input type="checkbox" onchange="product.selectedIndex=3; product.onchange()">Sample cloud</label>
            </fieldset><main>""")
        saved = browser.pull(self.page, self.directory, None)
        self.assertEqual(list(saved), ["Sales", "Sample cloud"])
        self.assertEqual(saved["Sample cloud"][2]["category"], "Sample cloud - Accounts")

    def test_repeated_accessibility_text_in_category_labels(self):
        self.html = self.html.replace("<label>Product Category", "<label hidden>Product Category").replace(
            "<main>", """<fieldset><legend>Category</legend>
            <input id="s1" type="checkbox" data-category-id="Sales"
                   onchange="product.selectedIndex=1; product.onchange()">
            <label for="s1"><span>Sales</span><span>Sales</span></label>
            <input id="s2" type="checkbox" onchange="product.selectedIndex=2; product.onchange()">
            <label for="s2" title="Service"><span>Service</span><span>Service</span></label>
            </fieldset><main>""")
        controls = browser.filter_options(self.page)
        self.assertEqual(list(controls), ["Sales", "Service"])
        browser.choose(controls, "Service", self.page)
        rows = browser.batch(self.page, "Service", 0)["rows"]
        self.assertEqual([row["category"] for row in rows], ["Service - Accounts"] * 2)

    def test_description_excludes_title_category_and_author(self):
        self.html = self.html.replace("<h3>", '<div class="idea-result-description__container"><h3>').replace(
            "<p>This is", '<p class="idea-result-description__content">This is').replace(
            "by Test Person</span>", "by Test Person</span></div>")
        controls = browser.filter_options(self.page)
        browser.choose(controls, "Sales", self.page)
        row = browser.batch(self.page, "Sales", 0)["rows"][0]
        self.assertEqual(row["snippet"], "This is the sample description for item 0.")

    def test_limit_words_inside_an_idea_do_not_stop_the_pull(self):
        self.html = self.html.replace("This is the sample", "Try again later. Showing the first result. This is the sample")
        self.assertEqual(len(browser.pull(self.page, self.directory, ["Sales"])["Sales"]), 4)

    def test_limit_message_from_the_site_stops_the_pull(self):
        self.html = self.html.replace("<main>", "<main><p>Too many requests</p>")
        with self.assertRaisesRegex(browser.Incomplete, "reported a limit"):
            browser.pull(self.page, self.directory, ["Sales"])

    def test_one_idea_without_a_category_is_saved_with_it_empty(self):
        self.html = self.html.replace("${select.value} - Accounts", '${i === 1 ? "" : select.value + " - Accounts"}')
        rows = browser.pull(self.page, self.directory, ["Sales"])["Sales"]
        self.assertEqual([bool(r["category"]) for r in rows], [True, False, True, True])

    def test_many_ideas_without_points_stop_the_pull(self):
        self.html = self.html.replace("<b>${i*10}</b>", "")
        with self.assertRaisesRegex(browser.Incomplete, "Timed out"):
            browser.pull(self.page, self.directory, ["Sales"])

    def test_cards_from_another_category_stop_the_pull(self):
        self.html = self.html.replace("${select.value} - Accounts", "Service - Accounts")
        with self.assertRaisesRegex(browser.Incomplete, "Timed out"):
            browser.pull(self.page, self.directory, ["Sales"])

    def test_over_5000_cards(self):
        self.html = self.html.replace("const size", "window.testSize=5001; window.testStep=5000; const size")
        with patch.object(browser, "TIMEOUT", 60):
            rows = browser.pull(self.page, self.directory, ["Sales"])["Sales"]
        self.assertEqual(len(rows), 5001)
        self.assertEqual(rows[-1]["points"], "50000")
