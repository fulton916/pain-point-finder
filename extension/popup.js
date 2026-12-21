// Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
// or distribute this software without written permission.

// The popup. Nothing runs before Sean clicks Export. Asked for more ideas than the page shows, the page clicks
// its own "View more results" button every few seconds (extract.js), and keeps going if this popup closes.
const LIST_PAGE = /^https:\/\/ideas\.salesforce\.com\/s\/search(?=[/?#]|$)/;
const $ = (id) => document.getElementById(id);
const button = $("export");
const stopButton = $("stop");
const wantBox = $("want");
const result = $("result");
const count = (n) => `${n.toLocaleString("en-US")} ${n === 1 ? "idea" : "ideas"}`;
const NAMES = { points: "points", status: "status", substatus: "sub-status", posted_date: "posted date", category: "category" };
let tabId = null;

function say(text, bad = false) {
  result.className = bad ? "bad" : "";
  result.textContent = text;
}

async function inPage(func, ...args) {
  const [{ result: value }] = await chrome.scripting.executeScript({ target: { tabId }, func, args });
  return value;
}

const readJob = () => inPage(() => (globalThis.ideaExport ? { ...ideaExport.job } : null));

function report(job) {
  if (job.done === "none") return say("No ideas found. Wait until the list shows, then click Export again.", true);
  if (job.done.startsWith("error")) return say(`The page could not be read (${job.done.slice(7)}). Reload it, then try again.`, true);
  const short = job.want && job.rows < job.want
    ? ({ stopped: `\nStopped at ${count(job.rows)}.`,
        stalled: "\nIncomplete. No new results appeared within 20 seconds.",
        nobutton: `\nNo "View more results" button was found, so only the ${count(job.rows)} shown were saved.` }[job.done]
       || `\nThe list ended at ${count(job.rows)}, fewer than ${job.want.toLocaleString("en-US")}.`)
    : "";
  const gaps = Object.entries(job.missing).map(([c, n]) => `${NAMES[c] || c} (${n})`);
  say(`Saved ${count(job.rows)} to ${job.file}.${short}`
    + `\nFirst: ${job.first.length > 90 ? `${job.first.slice(0, 90)}…` : job.first}`
    + (gaps.length ? `\nLeft empty, not found on the page: ${gaps.join(", ")}.` : ""));
}

async function follow() {
  button.disabled = true;
  stopButton.hidden = false;
  for (;;) {
    const job = await readJob();
    if (!job) break;
    if (!job.running) { if (job.done) report(job); break; }
    say(job.stop ? "Stopping…" : `Loading: ${count(job.loaded)} of ${job.want.toLocaleString("en-US")}. You can close this; the file still saves.`);
    await new Promise((r) => setTimeout(r, 1000));
  }
  button.disabled = false;
  stopButton.hidden = true;
}

async function start() {
  const raw = wantBox.value.trim();
  const want = raw === "" ? 0 : Number(raw);
  if (raw !== "" && !(Number.isSafeInteger(want) && want >= 1)) {
    wantBox.focus();
    return say("Type a positive whole number, or leave it empty.", true);
  }
  button.disabled = true;
  say("Reading the page…");
  try {
    await chrome.scripting.executeScript({ target: { tabId }, files: ["extract.js"] });
    inPage((n) => { ideaExport.run(document, n); }, want); // runs on in the page; follow() shows progress
    await new Promise((r) => setTimeout(r, 300));
    await follow();
  } catch (e) {
    say(`The page could not be read (${e.message}). Reload it, then try again.`, true);
    button.disabled = false;
  }
}

button.addEventListener("click", start);
wantBox.addEventListener("keydown", (e) => { if (e.key === "Enter") start(); });
stopButton.addEventListener("click", () => inPage(() => { if (globalThis.ideaExport) ideaExport.job.stop = true; }));

(async () => {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  // Chrome shows this extension the address of ideas.salesforce.com tabs only.
  if (!tab || !LIST_PAGE.test(tab.url || "")) {
    button.disabled = true;
    wantBox.disabled = true;
    return say("This is not an IdeaExchange list page. Open ideas.salesforce.com/s/search, then open this again.", true);
  }
  tabId = tab.id;
  const job = await readJob().catch(() => null);
  if (job && job.running) follow(); // reopened while a job runs: show its progress
})();
