// Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
// or distribute this software without written permission.

// Loads the real extension in Chromium and exports the made-up page (issue #102). Every request is answered
// here and host names do not resolve, so nothing reaches ideas.salesforce.com. Prints one JSON object.
// Usage: node browser_check.mjs <chromium exe> <folder for the profile and the files> [ui-check.js]
import { createRequire } from "module";
import { readFileSync } from "fs";
import { join, dirname } from "path";
import { fileURLToPath } from "url";
const { chromium } = createRequire("C:/Users/Sean/.claude/tools/package.json")("playwright");
const [exe, out, uiCheck] = process.argv.slice(2);
const here = dirname(fileURLToPath(import.meta.url));
const ext = join(here, "..", "..", "extension");
const ctx = await chromium.launchPersistentContext(join(out, "profile"), {
  headless: false, executablePath: exe, acceptDownloads: true,
  args: ["--window-position=-2400,-2400", `--disable-extensions-except=${ext}`, `--load-extension=${ext}`,
         "--host-resolver-rules=MAP * ~NOTFOUND"],
});
const answer = { ui: {} };
let html = readFileSync(join(here, "list_page.html"), "utf8");
try {
  await ctx.route(/^https?:/, (r) => r.fulfill({ contentType: "text/html", body: html }));
  const admin = await ctx.newPage();
  await admin.goto("chrome://extensions");
  const id = await admin.evaluate(() => chrome.developerPrivate.getExtensionsInfo().then((x) => x[0].id));
  const page = ctx.pages()[0]; // the first tab is the one chrome.tabs lists in this Chromium
  const popup = await ctx.newPage();
  // The popup is open as a tab here, so "the active tab" is answered by address; the rest is the real API.
  await popup.addInitScript(() => {
    const real = chrome.tabs.query.bind(chrome.tabs);
    chrome.tabs.query = async () => (await real({})).filter((t) => !(t.url || "").startsWith("chrome")).slice(0, 1);
  });
  const open = async (url) => {
    await page.goto(url);
    await popup.goto(`chrome-extension://${id}/popup.html`);
    await popup.waitForTimeout(300);
  };
  const exportNow = async (want) => {
    await popup.fill("#want", want);
    const [file] = await Promise.all([page.waitForEvent("download", { timeout: 60000 }), popup.click("#export")]);
    await popup.waitForFunction(() => !document.getElementById("export").disabled && document.getElementById("stop").hidden);
    const path = join(out, `${want || "shown"}-${file.suggestedFilename()}`);
    await file.saveAs(path);
    return { name: file.suggestedFilename(), path, message: await popup.textContent("#result") };
  };
  const ui = async (name) => {
    if (!uiCheck) return;
    for (const scheme of ["light", "dark"]) {
      await popup.emulateMedia({ colorScheme: scheme });
      await popup.setViewportSize({ width: 320, height: 600 }); // a Chrome popup grows to 600px before it scrolls
      await popup.keyboard.press("Tab");
      await popup.evaluate(readFileSync(uiCheck, "utf8"));
      for (const textSpacing of [false, true]) {
        { const r = await popup.evaluate((t) => window.__uiCheck.run({ textSpacing: t }), textSpacing); answer.ui[`${name} ${scheme}${textSpacing ? " spacing" : ""}`] = r.summary; if (r.summary.sidewaysScrollPx) answer.ui[`${name} detail`] = r.sidewaysScroll; }
      }
      await popup.screenshot({ path: join(out, `popup-${name}-${scheme}.png`) });
    }
    await popup.emulateMedia({ colorScheme: "light" });
  };

  await open("https://example.com/");
  answer.otherSite = await popup.textContent("#result");
  answer.otherSiteDisabled = await popup.isDisabled("#export");
  await ui("other-site");

  await open("https://ideas.salesforce.com/s/search?run=1#q=x");
  const before = await page.content();
  answer.shown = await exportNow("");
  answer.pageUnchanged = before === await page.content();
  await ui("saved");
  await popup.fill("#want", "2.5");
  await popup.click("#export");
  answer.badNumber = await popup.textContent("#result");

  answer.seven = await exportNow("7"); // one "Show more" click, then the first 7
  answer.clicksForSeven = await page.evaluate(() => document.querySelectorAll("made-up-row").length);

  await open("https://ideas.salesforce.com/s/search?run=2#q=x");
  answer.tooMany = await exportNow("40"); // the list ends at 20

  await open("https://ideas.salesforce.com/s/search?run=3#q=x");
  await popup.fill("#want", "40");
  const [stopped] = await Promise.all([page.waitForEvent("download", { timeout: 60000 }), (async () => {
    await popup.click("#export");
    await popup.waitForFunction(() => /Loading: (6|7|8|9|1\d)/.test(document.getElementById("result").textContent), null, { timeout: 30000 });
    answer.progress = await popup.textContent("#result");
    await ui("loading");
    await popup.click("#stop");
  })()]);
  await popup.waitForFunction(() => document.getElementById("stop").hidden);
  answer.stopped = { name: stopped.suggestedFilename(), message: await popup.textContent("#result") };
  answer.address = page.url();

  html = html.replace('document.querySelector("main").append(button);', "");
  await open("https://ideas.salesforce.com/s/search?nobutton");
  answer.noButton = (await exportNow("7")).message;

  html = readFileSync(join(here, "idea_page.html"), "utf8");
  const ideaUrl = "https://ideas.salesforce.com/s/idea/a0BMADEUP000001AAA/made-up-sort-the-sock-drawer";
  await open(ideaUrl);
  answer.ideaPopup = { want: await popup.isVisible("#want"), button: await popup.textContent("#export") };
  await ui("idea");
  const ideaBefore = await page.content();
  const [ideaFile] = await Promise.all([page.waitForEvent("download", { timeout: 60000 }), popup.click("#export")]);
  await popup.waitForFunction(() => !document.getElementById("export").disabled);
  answer.idea = { name: ideaFile.suggestedFilename(), path: join(out, "idea.csv"), message: await popup.textContent("#result"),
                  pageUnchanged: ideaBefore === await page.content(), address: page.url() === ideaUrl };
  await ideaFile.saveAs(answer.idea.path);
  await ui("idea-saved");

  html = "<!doctype html><title>Idea</title><p>Loading</p>";
  await open(ideaUrl);
  await popup.click("#export");
  await popup.waitForFunction(() => !document.getElementById("export").disabled);
  answer.ideaNotShown = await popup.textContent("#result");

  html = "<!doctype html><title>Ideas</title><p>Loading</p>";
  await open("https://ideas.salesforce.com/s/search?empty");
  await popup.click("#export");
  await popup.waitForFunction(() => !document.getElementById("export").disabled);
  answer.empty = await popup.textContent("#result");
  await ui("error");
} finally {
  await ctx.close();
}
console.log(JSON.stringify(answer));
