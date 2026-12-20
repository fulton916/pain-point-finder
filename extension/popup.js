// Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
// or distribute this software without written permission.

// The popup: one click reads the open list page once and downloads a CSV. Nothing runs before the click.
const LIST_PAGE = /^https:\/\/ideas\.salesforce\.com\/s\/search(?=[/?#]|$)/;
const button = document.getElementById("export");
const result = document.getElementById("result");
const count = (n, one, many) => `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;
const NAMES = { points: "points", status: "status", substatus: "sub-status", posted_date: "posted date", category: "category" };

function say(text, bad = false) {
  result.className = bad ? "bad" : "";
  result.textContent = text;
}

function summary({ rows, missing }, file) {
  const gaps = Object.entries(missing).map(([c, n]) => `${NAMES[c] || c} (${n})`);
  return `Saved ${count(rows.length, "idea", "ideas")} to ${file}.`
    + `\nFirst: ${rows[0].title.length > 90 ? `${rows[0].title.slice(0, 90)}…` : rows[0].title}`
    + (gaps.length ? `\nLeft empty, not found on the page: ${gaps.join(", ")}.` : "");
}

function fileName(now) {
  const p = (n) => String(n).padStart(2, "0");
  return `ideaexchange-export-${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}`
    + `-${p(now.getHours())}${p(now.getMinutes())}${p(now.getSeconds())}.csv`;
}

function download(file, csv) {
  const a = document.createElement("a");
  // A data: link, not a blob: the file survives if the popup closes while Chrome asks where to save it.
  a.href = `data:text/csv;charset=utf-8,${encodeURIComponent(csv)}`;
  a.download = file;
  a.click();
}

button.addEventListener("click", async () => {
  button.disabled = true;
  say("Reading the page…");
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    // Chrome shows this extension the address of ideas.salesforce.com tabs only.
    if (!tab || !LIST_PAGE.test(tab.url || "")) {
      return say("This is not an IdeaExchange list page. Open ideas.salesforce.com/s/search, then click Export.", true);
    }
    const [{ result: page }] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["extract.js"] });
    if (!page || !page.rows.length) {
      return say("No ideas found. Wait until the list shows, then click Export again.", true);
    }
    const file = fileName(new Date());
    download(file, ideaExport.toCsv(page.rows));
    say(summary(page, file));
  } catch (e) {
    say(`The page could not be read (${e.message}). Reload it, then click Export again.`, true);
  } finally {
    button.disabled = false;
  }
});
