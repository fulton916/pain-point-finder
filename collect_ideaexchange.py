# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Drive the visible IdeaExchange list for explicit browser commands. Never called by search or doctor."""

from __future__ import annotations

import json
import re
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from common import ROOT
from import_ideaexchange import idea_key

SEARCH = "https://ideas.salesforce.com/s/search"
CATEGORY = re.compile(r"^(?:product\s+)?categor(?:y|ies)(?:\s*\(\d+\))?\s*:?$", re.I)
TIMEOUT = 20
DELAY = 3
RESUME_HOURS = 24  # older saved progress would be recorded as today's points and statuses
SETTLE = 5  # an idea still missing a field this long after the list stopped changing is kept as it is
EXTRACTOR = ROOT / "extension" / "extract.js"


class Incomplete(ValueError):
    """The page does not establish that we reached the end of this category."""


def write_json(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


@contextmanager
def browser():
    try:
        from playwright.sync_api import sync_playwright, Error
    except ImportError:
        raise ValueError("Install the optional browser dependencies with python -m pip install -r requirements-ideas.txt")
    try:
        with sync_playwright() as engine:
            chrome = engine.chromium.launch(channel="chrome", headless=False)
            try:
                page = chrome.new_page(accept_downloads=False)
                page.set_default_timeout(TIMEOUT * 1000)
                yield page
            finally:
                chrome.close()
    except Error as exc:
        raise Incomplete(f"Browser interrupted. Check Chrome and rerun the same command. {str(exc).splitlines()[0]}") from exc


def on_search(page):
    url = urlsplit(page.url)
    return url.scheme == "https" and url.netloc == "ideas.salesforce.com" and url.path.rstrip("/") == "/s/search"


def filter_options(page):
    """Return display labels and their controls on a fresh unfiltered page (native or Lightning)."""
    response = page.goto(SEARCH, wait_until="domcontentloaded")
    if not response or not response.ok or not on_search(page):
        raise Incomplete("Search page unavailable or redirected. Check access.")
    # Reuse the widget parser without invoking its download function.
    page.evaluate("() => {\n" + EXTRACTOR.read_text(encoding="utf-8") + "\nwindow.ideaExport = ideaExport; }")
    native = page.get_by_role("combobox", name=CATEGORY)
    group = page.get_by_role("group", name=CATEGORY)
    toggle = page.get_by_role("button", name=CATEGORY)
    heading = page.get_by_text(CATEGORY)
    native.or_(group).or_(toggle).or_(heading).filter(visible=True).first.wait_for(state="visible")
    if native.count() and native.first.evaluate("e => e.tagName") == "SELECT":
        control = native.first
        control.locator("option").nth(1).wait_for(state="attached")
        options = control.locator("option")
    else:
        control = None
        if native.count():
            native.first.click()
        elif toggle.count() and toggle.first.get_attribute("aria-expanded") != "true":
            toggle.first.click()
        scope = group.first if group.count() else page
        if not group.count() and not native.count() and heading.count():
            # A labeled checkbox section without a fieldset. Stay inside the category filter.
            container = heading.first.locator("xpath=ancestor::*[.//label or .//*[@role='option']][1]")
            if container.count():
                scope = container
        options = scope.locator('[role="option"]:visible, label:visible, [role="menuitemcheckbox"]:visible')
        if native.count() or scope is page:
            options = page.locator('[role="option"]:visible, [role="menuitemcheckbox"]:visible')
        options.first.wait_for(state="visible")
    labels = {}
    # Lightning repeats category names inside the same label for accessibility. Prefer the
    # single name on the linked checkbox or label over concatenating both text nodes.
    names = options.evaluate_all("""options => options.map(option =>
        option.control?.getAttribute('data-category-id') || option.getAttribute('title') || option.textContent)""")
    for i, raw in enumerate(names):
        name = re.sub(r"\s*\([\d,]+\)$", "", " ".join(raw.split()))
        if name and name.casefold() not in ("all", "all categories", "all products", "select", "select all", "none",
                                           "select a category", "category", "product category"):
            labels[name] = (control, options.nth(i), i)
    if not labels:
        raise Incomplete("No category choices found. Check the product filter.")
    return labels


def choose(controls, name, page):
    if name not in controls:
        raise Incomplete(f"Category disappeared from the page: {name}")
    select, option, index = controls[name]
    if select is not None:
        select.select_option(index=index)
    else:
        option.click()
    apply = page.get_by_role("button", name=re.compile(r"^apply(?: filters)?$", re.I))
    if apply.count() and apply.first.is_visible():
        apply.first.click()


def resolve(available, requested):
    by_name = {name.casefold(): name for name in available}
    if requested is None:
        return list(available)
    chosen = []
    for label in requested:
        name = by_name.get(label.strip().casefold())
        if not name:
            raise ValueError(f"Unknown category {label!r}. Available: {', '.join(available)}")
        if name not in chosen:
            chosen.append(name)
    if not chosen:
        raise ValueError("Select at least one category or use --all.")
    return chosen


# Count the actual cards, not links (a card can have more than one). Don't interpret a timeout
# or a button disabled during a network request as an end marker.
READ = r"""() => {
  const body = document.body.innerText;
  const count = body.match(/showing\s+(?:results\s+)?1\s*[-–]\s*([\d,]+)(?:\s+of\s+([\d,]+))?/i);
  const number = v => v ? Number(v.replace(/,/g,'')) : null;
  const {rows, pageText} = ideaExport.extractPage(document, true);
  return {rows, more: Boolean(ideaExport.showMoreButton(document)),
    shown: number(count?.[1]), total: number(count?.[2]),
    empty: /no (?:matching )?(?:ideas|results) (?:were )?found/i.test(body),
    limited: /showing (?:only |the )?first |result limit reached|too many requests|try again later/i.test(pageText)};
}"""
BUSY = '[aria-busy="true"]:visible, [role="progressbar"]:visible, lightning-spinner:visible'
MORE = re.compile(r"^(?:show|load|view|see) more(?: results| ideas)?$", re.I)


def incomplete(row):
    return not row["category"] or not row["status"] or row["points"] == ""


def batch(page, category, previous, accepted=frozenset()):
    """The settled list. Cards from another category mean the filter has not applied yet, so they always wait.
    A few cards that never show a field are returned with the field empty; many mean the page layout changed."""
    seen = since = None
    deadline = time.monotonic() + TIMEOUT
    while time.monotonic() < deadline:
        if not on_search(page):
            raise Incomplete("The list redirected. Check access.")
        if not page.locator(BUSY).count():
            state = page.evaluate(READ)
            rows = state["rows"]
            if state["limited"]:
                raise Incomplete("The site reported a limit. Check coverage.")
            if not rows and state["empty"] and not previous:
                return state
            if (rows and len(rows) > previous and state["shown"] in (None, len(rows))
                    and all(r["category"].partition(" - ")[0].casefold() == category.casefold()
                            for r in rows if r["category"])):
                gaps = {r["url"] for r in rows if incomplete(r)}
                if gaps <= accepted:
                    return state
                if seen != (len(rows), gaps):
                    seen, since = (len(rows), gaps), time.monotonic()
                elif time.monotonic() - since >= SETTLE and len(gaps) <= max(1, len(rows) // 10) < len(rows):
                    return state
        page.wait_for_timeout(400)
    raise Incomplete("Timed out waiting for more matching cards. Check the filter, fields and result count.")


def check_end(state, count, clicked):
    if not count and state["empty"]:
        return
    if state["total"] is not None:
        if count != state["total"]:
            raise Incomplete(f"Read {count} of {state['total']} ideas.")
    elif not clicked and state["shown"] != count:
        raise Incomplete("Missing result count and View more results control.")
    elif count >= 1000 and count % 1000 == 0:
        raise Incomplete(f"The list stopped at exactly {count} without a total. Possible site limit.")


def collect(page, name, path):
    """One accumulated list. On resume replay View more until the previously saved IDs are covered."""
    prior = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if prior.get("done"):
        return prior["rows"]
    saved = {idea_key(row["url"]) for row in prior.get("rows", [])}
    previous = 0
    gaps = frozenset()
    while True:
        state = batch(page, name, previous, gaps)
        rows = state["rows"]
        gaps = frozenset(r["url"] for r in rows if incomplete(r))
        ids = {idea_key(r["url"]) for r in rows}
        if saved.issubset(ids):
            write_json(path, {"done": False, "rows": rows})
            saved = ids
        print(f"{name}: {len(ids):,} ideas", flush=True)
        if not state["more"]:
            # Confirm that the list has settled before calling this the last batch.
            page.wait_for_timeout(1200)
            confirmed = batch(page, name, previous, gaps)
            if [r["url"] for r in rows] != [r["url"] for r in confirmed["rows"]]:
                continue
            if not confirmed["more"]:
                check_end(confirmed, len(rows), bool(previous))
                if not saved.issubset(ids):
                    raise Incomplete("The list changed during resume. Use --restart to take a new snapshot.")
                write_json(path, {"done": True, "rows": rows})
                if gaps:
                    print(f"{name}: {len(gaps)} of {len(rows):,} ideas have no category, status or points on the page. "
                          "Saved with that field empty: " + ", ".join(sorted(gaps)))
                return rows
        page.wait_for_timeout(DELAY * 1000)
        previous = len(rows)
        button = page.get_by_text(MORE).filter(visible=True)
        if not button.count() or not button.first.is_enabled():
            raise Incomplete("View more results became unavailable.")
        button.first.click()


def pull(page, directory: Path, requested, restart=False):
    """Save each category independently. The caller publishes a snapshot only after all succeed."""
    controls = filter_options(page)
    names = resolve(controls, requested)
    manifest = directory / "pending.json"
    job = json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() and not restart else None
    if job and time.time_ns() - int(job["id"]) > RESUME_HOURS * 3600 * 10**9:
        print(f"The unfinished refresh is more than {RESUME_HOURS} hours old, so this one starts over.")
        job = None
    if job:
        if job["categories"] != names:
            raise ValueError(f"An unfinished refresh covers {', '.join(job['categories'])}. "
                             "Resume those categories or pass --restart.")
    else:
        job = {"categories": names, "id": str(time.time_ns())}
        write_json(manifest, job)
    folder = directory / "checkpoints" / job["id"]
    folder.mkdir(parents=True, exist_ok=True)
    data = {}
    for i, name in enumerate(names):
        path = folder / f"{i}.json"
        if path.exists():
            checkpoint = json.loads(path.read_text(encoding="utf-8"))
            if checkpoint["done"]:
                data[name] = checkpoint["rows"]
                print(f"{name}: resuming with {len(data[name]):,} saved ideas.")
                continue
        if i:
            controls = filter_options(page)
        try:
            choose(controls, name, page)
            data[name] = collect(page, name, path)
        except Incomplete as exc:
            raise Incomplete(f"{name} incomplete. {exc} Rerun the same command to resume.") from exc
    return data
