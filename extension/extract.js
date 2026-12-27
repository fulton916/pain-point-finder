// Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
// or distribute this software without written permission.

// Reads the ideas shown on the open IdeaExchange list page (issue #102). popup.js injects it on Sean's click.
// Asked for more ideas than the page shows, it clicks the page's own "View more results" button, one click every
// SHOW_MORE_DELAY_MS, until the list holds that many (Sean's decision, 2026-12-20). It never opens an idea or
// calls the site's search itself, and it stops at once on Stop. A value it can't read stays empty.
// On an open idea page, saveIdea() saves that one idea with its full text (issue #118): the list shows only the
// first 200 characters. It also saves the exact votes, the text of Salesforce's reply, the release and the idea it
// was merged into (issue #152). Poster names, staff names and comments are never read into the file.
// `var`, not `const`: a second click runs this file again in the same page.
var ideaExport = (() => {
  const COLUMNS = ["title", "url", "points", "status", "substatus", "posted_date", "category", "text", "text_status", "votes", "update_text", "release", "release_url", "merged_into", "page_read"];
  // Empty for most ideas, or never on a list page, so an empty one is not reported as a value that went missing.
  const OFTEN_EMPTY = ["text_status", "votes", "update_text", "release", "release_url", "merged_into", "page_read"];
  const STATUSES = ["Open", "In Development", "Delivered", "Archived"];
  const SUBSTATUSES = ["Partial", "Not Planned", "Complete", "Building", "Submitted", "Never", "On Roadmap", "Beta Testing",
    "More Information Required", "Merged", "Low Activity", "Bug or Support Issue", "Retired Product or Feature"];
  const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
  const SHOW_MORE_DELAY_MS = 3000; // a person's pace, between one click's new rows and the next click
  const WAIT_FOR_ROWS_MS = 20000; // no new ideas this long after a click: the list has ended
  const IDEA_LINK = /\/s\/idea\/([a-zA-Z0-9]{15,18})(?=[/?#]|$)/;
  const clean = (s) => (s || "").replace(/\s+/g, " ").trim();
  const pointsLabel = (s) => /^(points?|pts):?$/i.test(s || ""); // the word beside the number on a list card
  const known = (list, s) => list.find((v) => v.toLowerCase() === s.toLowerCase()) || "";

  function isoDate(y, m, d) {
    const t = new Date(Date.UTC(y, m - 1, d));
    if (t.getUTCFullYear() !== y || t.getUTCMonth() !== m - 1 || t.getUTCDate() !== d) return "";
    return t.toISOString().slice(0, 10);
  }

  // "Nov 16, 2006", "16 November 2006", "2006-11-16", "11/16/2006" (month first) -> "2006-11-16", else "".
  // The real list says "Posted 11/16/2006 by <name>" (seen 2026-12-20); the name is dropped, never stored.
  function parseDate(text) {
    const s = clean(text).replace(/^(posted|created|submitted)( on)?:? /i, "").replace(/ by\b.*$/i, "");
    const month = (w) => MONTHS.indexOf(w.slice(0, 3).toLowerCase()) + 1;
    let m;
    if ((m = s.match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/))) return isoDate(+m[1], +m[2], +m[3]);
    if ((m = s.match(/^([A-Za-z]{3,9})\.? (\d{1,2}),? (\d{4})$/))) return month(m[1]) ? isoDate(+m[3], month(m[1]), +m[2]) : "";
    if ((m = s.match(/^(\d{1,2}) ([A-Za-z]{3,9})\.?,? (\d{4})$/))) return month(m[2]) ? isoDate(+m[3], month(m[2]), +m[1]) : "";
    if ((m = s.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/))) return isoDate(+m[3], +m[1], +m[2]);
    return "";
  }

  // The texts of one row, in page order -> the fields. Pure, so tests run it without a browser.
  function parseRow(title, texts) {
    const row = { title, points: "", status: "", substatus: "", posted_date: "", category: "" };
    const lines = texts.map(clean).filter((t) => t && t !== title);
    const number = /^\d{1,3}(,\d{3})+$|^\d+$/;
    lines.forEach((line, i) => {
      const inline = line.match(/^(?:points:? )?([\d,]+) ?(?:points?|pts)?$/i);
      const labelled = /points?|pts/i.test(line) || pointsLabel(lines[i + 1]) || pointsLabel(lines[i - 1]);
      if (!row.points && inline && number.test(inline[1]) && labelled) row.points = inline[1].replace(/,/g, "");
      if (!row.posted_date) row.posted_date = parseDate(line);
      const parts = line.replace(/^(sub-?)?status:? /i, "").split(/ ?[-–—•·|:/] ?/).map(clean).filter(Boolean);
      if (parts.length && parts.every((p) => known(STATUSES, p) || known(SUBSTATUSES, p))) {
        for (const p of parts) {
          if (known(STATUSES, p)) row.status = row.status || known(STATUSES, p);
          else row.substatus = row.substatus || known(SUBSTATUSES, p);
        }
      } else if (!row.category && line.length <= 80 && /^[A-Z][^!?]* [-–] [A-Z][^!?]*$/.test(line)
                 && !/\.(?![\p{L}\d])/u.test(line)) {
        // A product can include an internal dot (Data.com). Still reject sentence punctuation.
        row.category = line.replace(/ [–] /, " - "); // "Platform - Lists"
      }
    });
    return row;
  }

  const parentOf = (n) => n.assignedSlot || n.parentNode || n.host || null;
  const childrenOf = (n) => {
    if (n.shadowRoot) return [...n.shadowRoot.childNodes];
    if (n.localName === "slot" && n.assignedNodes().length) return n.assignedNodes();
    return [...n.childNodes];
  };
  const hidden = (n) => ["script", "style", "template", "noscript"].includes(n.localName)
    || (n.nodeType === 1 && getComputedStyle(n).display === "none");

  // Calls visit(node) for every shown element and text, inside open shadow roots too (the site uses components).
  function walk(node, visit) {
    if (hidden(node)) return;
    visit(node);
    for (const child of childrenOf(node)) walk(child, visit);
  }
  function textsOf(node) {
    const out = [];
    walk(node, (n) => { if (n.nodeType === 3 && clean(n.data)) out.push(clean(n.data)); });
    return out;
  }

  // The first shown element that matches, inside open shadow roots too.
  function first(selector, root) {
    let found = null;
    if (root) walk(root, (n) => { if (!found && n.nodeType === 1 && n.matches(selector)) found = n; });
    return found;
  }
  const say = (node) => (node ? clean(textsOf(node).join(" ")) : "");

  // "Winter '24", without a label or a curly quote, so a card and a page give the same value.
  function releaseOf(node) {
    const text = say(node);
    const m = text.match(/\b(Spring|Summer|Winter) ?['\u2018\u2019]? ?(?:20)?(\d{2})\b/i);
    return m ? `${m[1][0].toUpperCase()}${m[1].slice(1).toLowerCase()} '${m[2]}` : text;
  }

  // The start of the idea's text, as the list shows it. Never use author metadata or an arbitrary piece of
  // the card as a substitute.
  function snippetOf(card, row) {
    let snippet = "", fallback = "";
    walk(card, (node) => {
      // The outer description container also contains the title, category and posted-by line.
      // Only the content paragraph holds the actual request.
      if (snippet || node.nodeType !== 1 || !node.matches('p, .idea-result-description__content')) return;
      const text = clean(textsOf(node).join(" "));
      // The page's own box for the text is always the text, even when it repeats the title or says "Created by".
      if (text && node.matches(".idea-result-description__content")) { snippet = text; return; }
      // A card of an idea with no description still has the "Points" label (issue #165).
      if (!text || pointsLabel(text) || Object.values(row).includes(text) || /^(posted|submitted|created)\b.*\bby\b/i.test(text)
          || node.querySelector('a[href*="user-profile"]')) return;
      if (!fallback && !node.closest(".idea-result-description__container")) fallback = text;
    });
    return snippet || fallback;
  }

  // The list cuts long text at 200 characters and adds "..." (checked 2026-12-21). A short text whose author
  // ended it with "..." looks the same, so it is marked cut off too: never call a cut text full. A text without
  // "..." is "list", not full: the list often shows a later paragraph instead of the start (issue #150).
  const textStatus = (text) => (!text ? "" : /(\.\.\.|\u2026)$/.test(text) ? "cut off" : "list");

  // `withPageText` adds the page's own words, for the browser refresh.
  function extractPage(doc, withPageText = false) {
    const links = new Map(); // idea id -> its links
    const idsUnder = new Map(); // element -> the idea ids inside it
    walk(doc.body, (n) => {
      const id = n.localName === "a" && ((n.getAttribute("href") || "").match(IDEA_LINK) || [])[1];
      if (!id) return;
      links.set(id, [...(links.get(id) || []), n]);
      for (let p = n; p && p !== doc.body; p = parentOf(p)) {
        if (!idsUnder.has(p)) idsUnder.set(p, new Set());
        idsUnder.get(p).add(id);
      }
    });
    const rows = [];
    const cards = [];
    let skipped = 0;
    for (const [id, anchors] of links) {
      const names = anchors.map((a) => clean(a.getAttribute("title")) || textsOf(a).join(" ")).filter((t) => /[^\d\s,.]/.test(t));
      const title = names[0] || "";
      // The row is the biggest box that holds this idea and no other. With one idea on the page that would be
      // the whole page, so there it is the smallest box that has points, a status and a date.
      let row = null, card = null;
      for (let p = anchors[0]; p && idsUnder.has(p) && idsUnder.get(p).size === 1; p = parentOf(p)) {
        if (p.nodeType !== 1) continue;
        card = p;
        row = parseRow(title, textsOf(p));
        if (links.size === 1 && row.points && row.status && row.posted_date) break;
      }
      if (!title || !row || !(row.points || row.status)) { skipped += 1; continue; } // a link outside the list
      cards.push(card);
      row.text = snippetOf(card, row);
      row.text_status = textStatus(row.text);
      row.release = releaseOf(first(".idea-result-details__release", card));
      rows.push({ ...row, url: `https://ideas.salesforce.com/s/idea/${id}` });
    }
    const missing = missingFrom(rows);
    if (!withPageText) return { rows, skipped, missing };
    // The page's own visible words, without the ideas: an idea may itself say "try again later".
    const cardSet = new Set(cards);
    const outside = [];
    walk(doc.body, (n) => {
      if (n.nodeType !== 3) return;
      for (let p = n; p; p = parentOf(p)) if (cardSet.has(p)) return;
      outside.push(n.data);
    });
    return { rows, skipped, missing, pageText: clean(outside.join(" ")) };
  }

  // How many rows lack each value, for the popup's "Left empty" line.
  function missingFrom(rows) {
    const missing = {};
    for (const c of COLUMNS) {
      const n = OFTEN_EMPTY.includes(c) ? 0 : rows.filter((r) => !r[c]).length;
      if (n) missing[c] = n;
    }
    return missing;
  }

  // Text with its line breaks: a new line at each <br>, paragraph, list item or other block. `without` leaves out
  // the elements that match it.
  function fullText(node, without = "") {
    const BLOCK = /^(p|div|li|ul|ol|h[1-6]|tr|table|blockquote|pre)$/;
    const read = (n) => {
      if (hidden(n) || (without && n.nodeType === 1 && n.matches(without))) return "";
      if (n.nodeType === 3) return n.data.replace(/\s+/g, " ");
      if (n.localName === "br") return "\n";
      const inside = childrenOf(n).map(read).join("");
      return BLOCK.test(n.localName || "") ? `\n${inside}\n` : inside;
    };
    return read(node).split("\n").map(clean).filter(Boolean).join("\n");
  }

  // The address of an idea ends in its title's words ("/link-a-single-contact"). After a click on another idea it
  // can change before the page does, so at least half of those words must be in the title shown.
  function fitsAddress(title, address) {
    const plain = (s) => s.normalize("NFD").toLowerCase().replace(/[^a-z0-9]/g, "");
    const words = (address.match(/\/s\/idea\/[a-zA-Z0-9]+\/([a-z0-9-]+)/i) || ["", ""])[1].toLowerCase().split("-").filter(Boolean);
    const shown = plain(title);
    return !shown || words.filter((w) => shown.includes(w)).length * 2 >= words.length;
  }

  // What Salesforce answered, from the box pinned under the idea (read 2026-12-23): the words only. The staff name
  // is beside them in the same box, and a person tagged in the words is a link to a profile; neither is read.
  const replyOf = (doc) => {
    const words = first(".idx-body", first(".idx-idea-pinned-post", doc.body));
    return words ? fullText(words, 'a[href*="user-profile" i], a[href*="userprofile" i], a[href*="/profile/" i]') : "";
  };

  // The 15-character ids of the ideas linked inside a box.
  function ideasIn(box) {
    const ids = [];
    walk(box, (n) => {
      const id = n.localName === "a" && ((n.getAttribute("href") || "").match(IDEA_LINK) || [])[1];
      if (id) ids.push(id.slice(0, 15));
    });
    return ids;
  }

  // The idea this one was merged into: the link in the notice above the title, "This idea has been merged into
  // another idea..." (read 2026-12-23). Links below the title are other people's words and never count.
  function mergedInto(doc, heading, id) {
    let into = "", passed = false;
    walk(doc.body, (n) => {
      if (n === heading) passed = true;
      if (passed || into || n.localName !== "a") return;
      const other = ((n.getAttribute("href") || "").match(IDEA_LINK) || [])[1];
      if (!other || other.slice(0, 15) === id.slice(0, 15)) return;
      // The smallest box around the link that holds the notice's words, but never one that also holds the title.
      for (let p = n; p && p !== doc.body; p = parentOf(p)) {
        if (p.nodeType !== 1) continue;
        // A box with a second idea in it can't say which of the two is meant.
        if (first(".idx-record-detail-title", p) || ideasIn(p).some((i) => ![other, id].some((o) => o.slice(0, 15) === i))) return;
        if (/\bmerged into another idea\b/i.test(say(p))) { into = `https://ideas.salesforce.com/s/idea/${other}`; return; }
      }
    });
    return into;
  }

  // The idea on an open idea page, or null when it is not shown yet. Each value comes from its own named box
  // (class names read from the real page, 2026-12-21 and 2026-12-23), so comments and names can't get in.
  function readIdea(doc, address) {
    const id = (address.match(IDEA_LINK) || [])[1];
    const box = (selector) => first(selector, doc.body);
    const within = (outer, inner) => say(first(inner, box(outer)));
    const number = (selector, unit) => {
      const m = say(box(selector)).match(/^(\d{1,3}(?:,\d{3})+|\d+)(?: ([a-z]+))?$/i);
      return m && (!m[2] || unit.test(m[2])) ? m[1].replace(/,/g, "") : "";
    };
    const heading = first(".idx-record-detail-title", doc.body);
    const body = heading && first(".idx-record-detail-body", heading.parentNode);
    const title = say(heading);
    if (!id || !title || !body || !fitsAddress(title, address)) return null;
    const category = first(".cloud-and-category-text", heading.parentNode); // "Sales", "/", "Accounts & Contacts"
    const notes = first("a", box(".release-url")); // the link to the release notes
    const text = fullText(body);
    return {
      title, url: `https://ideas.salesforce.com/s/idea/${id}`,
      points: number(".idx-points", /^points?$/i),
      votes: number(".idx-votes", /^votes?$/i), // the exact count; the list has points only
      status: known(STATUSES, within(".status-container", ".primary")),
      substatus: known(SUBSTATUSES, within(".status-container", ".secondary")),
      posted_date: parseDate(say(box(".posted-date"))),
      category: category ? textsOf(category).filter((t) => t !== "/").join(" - ") : "",
      text, text_status: text ? "full page" : "", // read from the idea's own page (issue #150)
      update_text: replyOf(doc),
      release: releaseOf(first(".release-name", box(".release-info"))),
      release_url: notes && /^https:/.test(notes.href) ? notes.href : "",
      merged_into: mergedInto(doc, heading, id),
      page_read: stamp(new Date()).slice(0, 10),
    };
  }

  function toCsv(rows) {
    const cell = (v) => {
      let s = String(v ?? "");
      if (/^[=+\-@\t\r]/.test(s)) s = `'${s}`; // Excel would run it as a formula; the import removes the mark
      return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    return `\ufeff${[COLUMNS, ...rows.map((r) => COLUMNS.map((c) => r[c]))].map((r) => r.map(cell).join(",")).join("\r\n")}\r\n`;
  }

  function showMoreButton(doc) {
    let found = null;
    walk(doc.body, (n) => {
      // The real list's button says "View more results" (seen 2026-12-20).
      if (found || n.nodeType !== 1 || n.disabled) return;
      if (!["button", "a"].includes(n.localName) && n.getAttribute("role") !== "button") return;
      if (/^(show|load|view|see) more( results| ideas)?$/i.test(clean(n.textContent))) found = n;
    });
    return found;
  }

  function stamp(now) {
    const p = (n) => String(n).padStart(2, "0");
    return `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}-${p(now.getHours())}${p(now.getMinutes())}${p(now.getSeconds())}`;
  }

  function download(doc, name, csv) {
    const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
    const a = Object.assign(doc.createElement("a"), { href: url, download: name });
    doc.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  }

  // The job lives on the page, not in the popup, so it keeps going when the popup closes. The popup reads
  // `job` to show progress. `want` is how many ideas to export; empty means the ones already shown.
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const job = globalThis.__ideaExportJob || (globalThis.__ideaExportJob = { running: false });

  async function run(doc, want) {
    if (job.running) return job;
    Object.assign(job, { running: true, stop: false, want, loaded: 0, clicks: 0, done: "", file: "", rows: 0, missing: {}, first: "" });
    try {
      let page = extractPage(doc);
      while (want && page.rows.length < want && !job.stop) {
        job.loaded = page.rows.length;
        const button = showMoreButton(doc);
        if (!button) { job.done = job.clicks ? "end" : "nobutton"; break; }
        button.click();
        job.clicks += 1;
        const before = page.rows.length;
        const until = Date.now() + WAIT_FOR_ROWS_MS;
        while (page.rows.length === before && Date.now() < until && !job.stop) {
          await sleep(500);
          page = extractPage(doc);
        }
        if (page.rows.length === before) { job.done = job.stop ? "stopped" : "stalled"; break; }
        job.loaded = page.rows.length;
        if (page.rows.length < want) await sleep(SHOW_MORE_DELAY_MS);
      }
      if (job.stop) job.done = "stopped";
      const rows = want ? page.rows.slice(0, want) : page.rows;
      job.loaded = page.rows.length;
      if (!rows.length) { job.done = "none"; return job; }
      job.file = `ideaexchange-export-${stamp(new Date())}.csv`;
      download(doc, job.file, toCsv(rows));
      Object.assign(job, { rows: rows.length, missing: missingFrom(rows), first: rows[0].title, done: job.done || "saved" });
      return job;
    } catch (e) {
      job.done = `error: ${e.message}`;
      return job;
    } finally {
      job.running = false;
    }
  }

  // Saves the open idea. The name matches the list exports, so the import finds the file. Salesforce's reply can
  // load after the text and the page is not read again later, so the page must first stay the same for a while:
  // 1 second, or 3 while it shows no reply. After 10 seconds it is saved as it is.
  async function saveIdea(doc, address) {
    let row = readIdea(doc, address);
    if (!row) return null;
    const start = Date.now();
    let since = start;
    while (Date.now() - since < (row.update_text ? 1000 : 3000) && Date.now() - start < 10000) {
      await sleep(250);
      const now = readIdea(doc, address);
      if (!now) return null; // another idea was opened meanwhile
      if (JSON.stringify(now) !== JSON.stringify(row)) { row = now; since = Date.now(); }
    }
    const file = `ideaexchange-export-${stamp(new Date())}.csv`;
    download(doc, file, toCsv([row]));
    return { file, title: row.title, characters: [...row.text].length, missing: { ...missingFrom([row]), ...(row.votes ? {} : { votes: 1 }) } };
  }

  return { COLUMNS, parseDate, parseRow, extractPage, fitsAddress, readIdea, showMoreButton, toCsv, run, saveIdea, job };
})();

if (typeof module !== "undefined") module.exports = ideaExport;
// popup.js calls ideaExport.run() or saveIdea() and reads ideaExport.job; loading the file does nothing else.
undefined;
