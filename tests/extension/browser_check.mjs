// Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
// or distribute this software without written permission.

// Loads the real extension in Chromium and exports the made-up page (issue #102). Every request is answered
// here and host names do not resolve, so nothing reaches ideas.salesforce.com. Prints one JSON object.
// Usage: node browser_check.mjs <chromium exe> <folder for the profile and the file> [ui-check.js]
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
  args: ["--headless=new", `--disable-extensions-except=${ext}`, `--load-extension=${ext}`, "--host-resolver-rules=MAP * ~NOTFOUND"],
});
const answer = {};
try {
  let html = readFileSync(join(here, "list_page.html"), "utf8");
  await ctx.route(/^https?:/, (r) => r.fulfill({ contentType: "text/html", body: html }));
  const admin = await ctx.newPage();
  await admin.goto("chrome://extensions");
  const id = await admin.evaluate(() => chrome.developerPrivate.getExtensionsInfo().then((x) => x[0].id));
  const page = ctx.pages()[0]; // the first tab is the one chrome.tabs lists in this Chromium
  const popup = await ctx.newPage();
  await popup.goto(`chrome-extension://${id}/popup.html`);
  // The popup is open as a tab here, so "the active tab" is answered by address; the rest is the real API.
  await popup.evaluate(() => {
    const real = chrome.tabs.query.bind(chrome.tabs);
    chrome.tabs.query = async () => (await real({})).filter((t) => !(t.url || "").startsWith("chrome")).slice(0, 1);
  });
  const click = async () => {
    await popup.click("#export");
    await popup.waitForFunction(() => !document.getElementById("export").disabled);
    return popup.textContent("#result");
  };
  await page.goto("https://example.com/");
  answer.otherSite = await click();
  await page.goto("https://ideas.salesforce.com/s/search#q=x");
  const before = await page.content();
  const [file] = await Promise.all([popup.waitForEvent("download"), click()]);
  answer.name = file.suggestedFilename();
  answer.file = join(out, answer.name);
  await file.saveAs(answer.file);
  answer.message = await popup.textContent("#result");
  answer.second = await click();
  answer.pageUnchanged = before === await page.content();
  answer.address = page.url();
  if (uiCheck) {
    answer.ui = {};
    for (const scheme of ["light", "dark"]) {
      await popup.emulateMedia({ colorScheme: scheme });
      await popup.setViewportSize({ width: 320, height: 400 });
      await popup.keyboard.press("Tab");
      await popup.evaluate(readFileSync(uiCheck, "utf8"));
      for (const textSpacing of [false, true]) answer.ui[`${scheme}${textSpacing ? " spacing" : ""}`] = await popup.evaluate((t) => window.__uiCheck.run({ textSpacing: t }), textSpacing);
      await popup.screenshot({ path: join(out, `popup-${scheme}.png`) });
    }
  }
  html = "<!doctype html><title>Ideas</title><p>Loading</p>";
  await page.goto("https://ideas.salesforce.com/s/search?empty");
  answer.empty = await click();
  if (uiCheck) {
    for (const scheme of ["light", "dark"]) {
      await popup.emulateMedia({ colorScheme: scheme });
      answer.ui[`${scheme} error`] = await popup.evaluate(() => window.__uiCheck.run({}));
      await popup.screenshot({ path: join(out, `popup-error-${scheme}.png`) });
    }
  }
} finally {
  await ctx.close();
}
console.log(JSON.stringify(answer));
