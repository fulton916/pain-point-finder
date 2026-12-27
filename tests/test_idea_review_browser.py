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

LIMIT_TEXT = "Showing the first 2,000 records. Refine your search to see more results."  # the site's words, 2026-12-21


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
        self.assertEqual(result["Sales"][3]["text"], "This is the sample description for item 3.")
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
        self.assertEqual(row["text"], "This is the sample description for item 0.")

    def test_a_card_with_no_description_has_no_text(self):
        """The label beside the number is not the idea's text (issue #165)."""
        page = self.page
        page.set_content("""<main><section><h3><a href="/s/idea/a0B000000000001AAA">Title only</a></h3>
            <span>Posted 3/12/2020 by Test Person</span><b>10</b><p>Points</p><span>Open</span></section>
          <section><h3><a href="/s/idea/a0B000000000002AAA">With text</a></h3>
            <b>20</b><p>Points</p><span>Open</span><p>Points are hard to see.</p></section>
          <section><h3><a href="/s/idea/a0B000000000003AAA">Really says it</a></h3><b>30</b><p>Points</p><span>Open</span>
            <div class="idea-result-description__content">Points</div></section></main>""")
        browser.add_parser(page)
        rows = page.evaluate("() => ideaExport.extractPage(document).rows")
        self.assertEqual([(r["points"], r["text"], r["text_status"]) for r in rows],
                         [("10", "", ""), ("20", "Points are hard to see.", "list"), ("30", "Points", "list")])

    def test_a_card_with_a_release_gives_it(self):
        self.html = self.html.replace('<a href="/s/idea/${id}">Read more', '<div class="idea-result-details__release">'
                                      'Winter \u201924</div><a href="/s/idea/${id}">Read more')
        browser.choose(browser.filter_options(self.page), "Sales", self.page)
        self.assertEqual({r["release"] for r in browser.batch(self.page, "Sales", 0)["rows"]}, {"Winter '24"})

    def test_limit_words_inside_an_idea_do_not_stop_the_pull(self):
        self.html = self.html.replace("This is the sample", "Try again later. Showing the first result. This is the sample")
        self.assertEqual(len(browser.pull(self.page, self.directory, ["Sales"])["Sales"]), 4)

    def test_too_many_requests_stops_the_pull(self):
        self.html = self.html.replace("<main>", "<main><p>Too many requests</p>")
        with self.assertRaisesRegex(browser.Incomplete, "too many requests"):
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

    def test_a_list_over_the_site_limit_is_read_through_filtered_addresses(self):
        # 5 Accounts and 6 Leads. The page shows at most 4 per list and keeps its filters in its address.
        script = """
          const all = [...Array(11).keys()].map(i => ({i, sub: i < 5 ? "Accounts" : "Leads"}));
          const q = () => new URLSearchParams(location.hash.slice(1));
          let list = [];
          next = () => {
            const start = target.children.length, end = Math.min(start + 2, list.length, 4);
            for (const {i, sub} of list.slice(start, end)) {
              const host = document.createElement("section");
              host.innerHTML = `<h3><a href="/s/idea/a0B${String(i).padStart(12, "0")}AAA">Test idea ${i}</a></h3>
                <span>Sales - ${sub}</span><span>Posted 3/${i + 1}/2020 by Test Person</span><b>${i * 10}</b>
                <span>Points</span><span>Open</span><span>Submitted</span>`;
              target.appendChild(host);
            }
            const cut = end === 4 && list.length > 4;
            document.getElementById("summary").textContent = "Showing results 1-" + end + (cut ? " LIMIT_TEXT" : "");
            more.hidden = end >= list.length;
          };
          const load = () => {
            const subs = q().get("categories").split(",").map(c => c.split("|")[1]);
            list = all.filter(r => subs.includes(r.sub.toLowerCase()));
            if (q().get("sortOrder") !== "asc") list.reverse();
            target.replaceChildren(); next();
          };
          select.onchange = () => { location.hash = "t=All&categories=sales%7Caccounts%2Csales%7Cleads"; load(); };
          more.onclick = () => setTimeout(next, 40);
          if (q().get("categories")) load();
        """
        self.html = self.html.replace("  </script>", script.replace("LIMIT_TEXT", LIMIT_TEXT) + "</script>")
        data = browser.pull(self.page, self.directory, ["Sales"])
        self.assertEqual(len({r["url"] for r in data["Sales"]}), 11)
        self.assertEqual(data.partial, {})
        with patch.object(browser, "open_list", side_effect=AssertionError("read a finished list again")), \
                patch.object(browser, "filter_options", return_value={"Sales": None}):
            self.assertEqual(browser.pull(self.page, self.directory, ["Sales"]), data)

    def test_a_filter_with_no_ideas_is_read_as_empty(self):
        self.html = self.html.replace("<main>", "<main><p>We did not find any matches. Please try adjusting your keywords.</p>"
                                      ).replace("select.onchange =", "more.hidden = true; select.onchange = () => {}; const unused =")
        self.assertEqual(browser.read_part(self.page, "Sales", self.directory / "none", "sales|leads"), ({}, True))

    def test_ideas_that_arrive_after_a_no_match_message_are_read(self):
        self.html = self.html.replace("<main>", "<main><p id='none'>We did not find any matches.</p>").replace(
            "select.onchange = () => { target.replaceChildren(); next(); }",
            "select.onchange = () => setTimeout(() => { none.remove(); next(); }, 500)")
        self.assertEqual(len(browser.pull(self.page, self.directory, ["Sales"])["Sales"]), 4)

    def test_over_5000_cards(self):
        self.html = self.html.replace("const size", "window.testSize=5001; window.testStep=5000; const size")
        with patch.object(browser, "TIMEOUT", 60):
            rows = browser.pull(self.page, self.directory, ["Sales"])["Sales"]
        self.assertEqual(len(rows), 5001)
        self.assertEqual(rows[-1]["points"], "50000")

    def test_a_sub_category_alone_is_found_through_the_address(self):
        script = """
          const q = () => new URLSearchParams(location.hash.slice(1)).get("categories");
          select.onchange = () => { location.hash = "t=All&categories=sales%7Caccounts-contacts%2Csales%7Cleads"; next(); };
          if (q()) { select.selectedIndex = 1; next(); }
        """
        self.html = self.html.replace("  </script>", script + "</script>").replace("- Accounts<", "- Accounts & Contacts<")
        data = browser.pull(self.page, self.directory, ["sales - Accounts and Contacts"])
        self.assertEqual({k: len(v) for k, v in data.items()}, {"Sales - Accounts and Contacts": 4})
        with patch.object(browser, "choose", side_effect=AssertionError("read a finished list again")):
            self.assertEqual(browser.pull(self.page, self.directory, ["Sales - Accounts and Contacts"]), data)
        with self.assertRaisesRegex(ValueError, "Available: accounts-contacts, leads"), \
                patch.object(browser, "collect", side_effect=AssertionError("read a list before checking the name")):
            browser.pull(self.page, self.directory, ["Service", "Sales - Bogus"], restart=True)
        self.assertFalse((self.directory / "pending.json").exists())


    def test_a_refusal_in_place_of_the_filter(self):
        self.html = "<h1>Access Denied</h1><p>You don't have permission.</p>"
        self.page.set_default_timeout(1500)
        with self.assertRaises(browser.Refused):
            browser.filter_options(self.page)


class IdeaPage(OfflineChrome):
    """read_idea() on a made-up idea page. The inherited list tests run once, in the class above."""
    URL = "https://ideas.salesforce.com/s/idea/a0B000000000001AAA"

    def setUp(self):
        super().setUp()
        self.html = (ROOT / "tests/extension/idea_page.html").read_text(encoding="utf-8")
        self.status, self.loads = 200, 0

        def answer(route):
            self.loads += 1
            route.fulfill(status=self.status, body=self.html, content_type="text/html")

        self.page.unroute("**/*")
        self.page.route("**/*", answer)

    def test_full_text_without_names_or_comments(self):
        idea = browser.read_idea(self.page, self.URL)
        self.assertEqual((idea["text_status"], idea["category"], idea["points"]), ("full page", "Sales - Socks & Drawers", "64360"))
        self.assertTrue(idea["text"].endswith("by size"))
        for word in ("Person", "I want this", "COMMENT-TEXT", "3 years ago"):
            self.assertNotIn(word, str(idea))

    def fields(self):
        idea = browser.read_idea(self.page, self.URL)
        return [idea[c] for c in ("votes", "update_text", "release", "release_url", "merged_into")]

    def test_a_delivered_idea_gives_its_votes_reply_and_release(self):
        self.assertEqual(self.fields(), ["6582", "Hi all, sorting shipped.\nSee the socks guide.", "Summer '16",
                                         "https://help.example.com/release-notes?release=200", ""])

    def test_a_merged_idea_gives_the_link_in_the_notice_and_no_other(self):
        self.html = (ROOT / "tests/extension/idea_page_merged.html").read_text(encoding="utf-8")
        self.assertEqual(self.fields(), ["2345", "Merging this one, so the votes are in one place.", "", "",
                                         "https://ideas.salesforce.com/s/idea/a0BMADEUP000055AAA"])
        self.assertNotIn("Person", str(browser.read_idea(self.page, self.URL)))
        whole = self.html
        box, link = '<div class="message">', '<a href="/s/idea/a0BMADEUP000066AAA/x">Previous idea</a>'
        self.html = whole.replace(box, link + box)
        self.assertEqual(self.fields()[-1], "https://ideas.salesforce.com/s/idea/a0BMADEUP000055AAA")
        self.html = whole.replace(box, box + link)  # two ideas in the notice itself: never guess
        self.assertEqual(self.fields()[-1], "")
        self.html = whole.replace("c-notice></c-notice>", "c-none></c-none>")  # only a comment says merged
        self.assertEqual(self.fields()[-1], "")

    def test_an_idea_that_shows_just_before_the_time_is_up_is_kept(self):
        self.html = self.html.replace("idx-votes", "x")  # no votes, so it needs the whole SETTLE
        with patch.object(browser, "TIMEOUT", 1), patch.object(browser, "SETTLE", 2):
            self.assertTrue(browser.read_idea(self.page, self.URL)["text"].endswith("by size"))

    def test_the_extension_waits_for_a_late_reply_too(self):
        self.page.goto(self.URL)
        browser.add_parser(self.page)
        got = self.page.evaluate("""async () => {
          const box = document.querySelector("c-idea-record-detail").shadowRoot.querySelector("c-pinned").shadowRoot.querySelector(".idx-body");
          box.style.display = "none"; setTimeout(() => { box.style.display = ""; }, 1200);
          const real = URL.createObjectURL; let blob; URL.createObjectURL = (b) => { blob = b; return real(b); };
          await ideaExport.saveIdea(document, location.pathname); return blob.text(); }""")
        self.assertIn("sorting shipped", got)

    def test_a_person_tagged_through_the_old_address_is_left_out(self):
        self.html = self.html.replace("/s/user-profile?userid=2\">@Tagged", "/_ui/core/userprofile/UserProfilePage?u=005\">@Tagged")
        self.assertNotIn("Tagged", self.fields()[1])

    def test_a_page_without_reply_release_or_notice_leaves_them_empty(self):
        self.html = self.html.replace("idx-idea-pinned-post", "x").replace("release-", "x-")
        self.assertEqual(self.fields(), ["6582", "", "", "", ""])

    def test_a_reply_that_arrives_after_the_text_is_waited_for(self):
        start = 'put(record.querySelector("c-pinned").shadowRoot'
        self.assertIn(start, self.html)
        self.html = self.html.replace(start, 'setTimeout((...a) => put(...a), 600, record.querySelector("c-pinned").shadowRoot')
        with patch.object(browser, "SETTLE", 5):
            reply = self.fields()[1]
        self.assertIn("sorting shipped", reply)

    def test_login_in_an_idea_title_is_not_a_sign_in_page(self):
        self.html = self.html.replace("sort the sock drawer", "show login history").replace(
            "<script>", f'<script>history.replaceState(0, "", "{self.URL}/show-login-history");', 1)
        self.assertEqual(browser.read_idea(self.page, self.URL)["title"], "Made-up: show login history")
        self.html = '<script>history.replaceState(0, "", "/s/login/")</script>'
        with self.assertRaises(browser.Refused):
            browser.read_idea(self.page, self.URL)

    def test_text_that_arrives_late_is_waited_for(self):
        self.html = self.html.replace("put(detail.querySelector(\"lightning-rich\"),",
                                      "setTimeout((...a) => put(detail.querySelector(\"lightning-rich\"), ...a), 400,")
        self.assertTrue(browser.read_idea(self.page, self.URL)["text"].endswith("by size"))

    def test_too_many_requests_is_a_refusal(self):
        for self.status in (429, 403, 503):
            with self.subTest(self.status), self.assertRaises(browser.Refused):
                browser.read_idea(self.page, self.URL)
        self.status, self.html = 200, "<p>Too many requests</p>"
        with self.assertRaises(browser.Refused):
            browser.read_idea(self.page, self.URL)
        self.assertEqual(self.loads, 4)

    def test_a_removed_or_blank_page(self):
        self.status = 404
        self.assertIsNone(browser.read_idea(self.page, self.URL))
        self.status, self.html = 200, "<p>Loading</p>"
        with self.assertRaisesRegex(browser.Incomplete, "did not show") as caught:
            browser.read_idea(self.page, self.URL)
        self.assertNotIsInstance(caught.exception, browser.Refused)


for name in [n for n in vars(OfflineChrome) if n.startswith("test_")]:
    setattr(IdeaPage, name, None)


@unittest.skipUnless(sync_playwright and os.getenv("PPF_TEST_IDEAS_BROWSER"), "opt-in simulated Chrome tests")
class RealBrowser(unittest.TestCase):
    """browser() itself, with a Chrome that is kept offline and out of sight."""

    def setUp(self):
        from playwright.sync_api import BrowserType
        start = BrowserType.launch
        self.enterContext(patch.object(BrowserType, "launch", lambda kind, **o: start(
            kind, channel="chrome", headless=True, args=["--host-resolver-rules=MAP * ~NOTFOUND"])))

    def test_a_page_that_hangs_ends_in_an_error_that_can_be_retried(self):
        with patch.object(browser, "STALL", 2), self.assertRaises(browser.Incomplete) as caught:
            with browser.browser() as page:
                page.evaluate("() => { while (true) {} }")
        self.assertNotIsInstance(caught.exception, browser.Refused)

    def test_the_time_limit_and_a_429_reach_the_reader(self):
        with self.assertRaises(browser.TimeUp), browser.browser(until=0) as page:
            browser.open_list(page)
        with self.assertRaises(browser.Refused), browser.browser() as page:
            page.route("**/*", lambda route: route.fulfill(status=429 if "data" in route.request.url else 200,
                                                           content_type="text/html", body="<script>fetch('/data')</script>"))
            with patch.object(browser, "DELAY", 0):
                browser.read_idea(page, IdeaPage.URL)
        # The same answer while Playwright itself is waiting, as in filter_options().
        with self.assertRaises(browser.Refused), browser.browser() as page:
            page.route("**/*", lambda route: route.fulfill(status=429 if "data" in route.request.url else 200,
                                                           content_type="text/html", body="<script>fetch('/data')</script>"))
            page.goto(browser.SEARCH)
            page.locator("#never").wait_for(timeout=1500)
