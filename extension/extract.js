// Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
// or distribute this software without written permission.

// Reads the ideas already shown on the open IdeaExchange list page (issue #102). popup.js injects it on Sean's
// click. It sends nothing, opens nothing and changes nothing on the page. A value it can't read stays empty.
// `var`, not `const`: a second click runs this file again in the same page.
var ideaExport = (() => {
  const COLUMNS = ["title", "url", "points", "status", "substatus", "posted_date", "category"];
  const STATUSES = ["Open", "In Development", "Delivered", "Archived"];
  const SUBSTATUSES = ["Partial", "Not Planned", "Complete", "Building", "Submitted", "Never", "On Roadmap", "Beta Testing"];
  const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
  const IDEA_LINK = /\/s\/idea\/([a-zA-Z0-9]{15,18})(?=[/?#]|$)/;
  const clean = (s) => (s || "").replace(/\s+/g, " ").trim();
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
      const label = (s) => /^(points?|pts):?$/i.test(s || "");
      const labelled = /points?|pts/i.test(line) || label(lines[i + 1]) || label(lines[i - 1]);
      if (!row.points && inline && number.test(inline[1]) && labelled) row.points = inline[1].replace(/,/g, "");
      if (!row.posted_date) row.posted_date = parseDate(line);
      const parts = line.replace(/^(sub-?)?status:? /i, "").split(/ ?[-–—•·|:/] ?/).map(clean).filter(Boolean);
      if (parts.length && parts.every((p) => known(STATUSES, p) || known(SUBSTATUSES, p))) {
        for (const p of parts) {
          if (known(STATUSES, p)) row.status = row.status || known(STATUSES, p);
          else row.substatus = row.substatus || known(SUBSTATUSES, p);
        }
      } else if (!row.category && line.length <= 80 && /^[A-Z][^.!?]* [-–] [A-Z][^.!?]*$/.test(line)) {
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

  function extractPage(doc) {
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
    let skipped = 0;
    for (const [id, anchors] of links) {
      const names = anchors.map((a) => clean(a.getAttribute("title")) || textsOf(a).join(" ")).filter((t) => /[^\d\s,.]/.test(t));
      const title = names[0] || "";
      // The row is the biggest box that holds this idea and no other. With one idea on the page that would be
      // the whole page, so there it is the smallest box that has points, a status and a date.
      let row = null;
      for (let p = anchors[0]; p && idsUnder.has(p) && idsUnder.get(p).size === 1; p = parentOf(p)) {
        if (p.nodeType !== 1) continue;
        row = parseRow(title, textsOf(p));
        if (links.size === 1 && row.points && row.status && row.posted_date) break;
      }
      if (!title || !row || !(row.points || row.status)) { skipped += 1; continue; } // a link outside the list
      rows.push({ ...row, url: `https://ideas.salesforce.com/s/idea/${id}` });
    }
    const missing = {};
    for (const c of COLUMNS) {
      const n = rows.filter((r) => !r[c]).length;
      if (n) missing[c] = n;
    }
    return { rows, skipped, missing };
  }

  function toCsv(rows) {
    const cell = (v) => {
      let s = String(v ?? "");
      if (/^[=+\-@\t\r]/.test(s)) s = `'${s}`; // Excel would run it as a formula; the import removes the mark
      return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    return `\ufeff${[COLUMNS, ...rows.map((r) => COLUMNS.map((c) => r[c]))].map((r) => r.map(cell).join(",")).join("\r\n")}\r\n`;
  }

  return { COLUMNS, parseDate, parseRow, extractPage, toCsv };
})();

if (typeof module !== "undefined") module.exports = ideaExport;
// The last value is what chrome.scripting.executeScript hands back to popup.js.
typeof document === "undefined" || !document.body || location.protocol === "chrome-extension:" ? null : ideaExport.extractPage(document);
