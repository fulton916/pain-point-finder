# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Drive the visible IdeaExchange list for explicit browser commands. Never called by search or doctor."""

from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import subprocess
import threading
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, quote, urlsplit

from common import ROOT
import import_ideaexchange as ie_locks
from import_ideaexchange import IDEA_URL, idea_key

SEARCH = "https://ideas.salesforce.com/s/search"
CATEGORY = re.compile(r"^(?:product\s+)?categor(?:y|ies)(?:\s*\(\d+\))?\s*:?$", re.I)
TIMEOUT = 20
DELAY = 3
RESUME_HOURS = 24  # older saved progress would be recorded as today's points and statuses
STALL = 120  # no sign of life from the page for this long: Chrome hangs, and Playwright itself would wait forever
SETTLE = 5  # an idea still missing a field this long after the list stopped changing is kept as it is
STEADY = 1.5  # an idea page must stay the same this long before it is taken
# And this long while it shows no reply from Salesforce. 3 until #157: of 12 replies timed live, the slowest came
# 0.8 s after the text (2026-12-24, docs/measurements/ideaexchange-idea-pages-2026-12-24.md).
REPLY_WAIT = 1.5
EXTRACTOR = ROOT / "extension" / "extract.js"
# The page address holds the filters. Each group is one status box as the site ticks it (checked 2026-12-21).
STATUSES = ("submitted,not-planned,on-roadmap,more-information-required", "building,beta-testing", "partial,complete",
            "bug-or-support-issue,retired-product-or-feature,low-activity,never,merged")
SORTS = {"points": lambda r: int(r["points"]) if r["points"] else None,
         "createdDate": lambda r: r["posted_date"] or None}


class Incomplete(ValueError):
    """The page does not establish that we reached the end of this category."""


class Refused(Incomplete):
    """The site turned us away or asked us to slow down. Stop, and never try again by itself."""


class RefusedElsewhere(Refused):
    """Another run beside this one was turned away, so this one stops too (issue #155)."""


class TimeUp(Exception):
    """The run's time limit has passed. What was read so far is saved."""


class Capped(Incomplete):
    """The site stops this list here (about 2,000 ideas). A narrower or reversed list can show the rest."""

    def __init__(self, rows, address=""):
        super().__init__(f"The site shows only the first {len(rows):,} ideas of this list.")
        self.rows, self.address = rows, address


class Pulled(dict):
    """Category -> rows, plus why a category is partial (category -> reason)."""

    def __init__(self):
        super().__init__()
        self.partial = {}


def write_json(path, value):
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")  # two runs never share a half-written file
    tmp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    for attempt in range(50):
        try:
            tmp.replace(path)
            return
        except PermissionError:  # another run is reading it this moment (Windows)
            if attempt == 49:
                raise
            time.sleep(0.1)


_run = SimpleNamespace(beat=0.0, until=None, refused="")  # the open browser: last sign of life, time limit, refusal


def alive():
    """Called while reading: tells the watchdog that the page still answers, and stops once the site refused us."""
    _run.beat = time.monotonic()
    if _run.refused:
        raise Refused(_run.refused)


ie_locks.WHILE_WAITING.append(lambda: setattr(_run, "beat", time.monotonic()))

_shared = SimpleNamespace(file=None, since=0.0)  # where runs beside each other tell of a refusal


def watch_refusals(directory: Path):
    """Call once when a run starts: from now on a refusal in any run on this list stops this one."""
    _shared.file, _shared.since = directory / "refused.json", time.time()


def refused_elsewhere():
    try:
        return _shared.file is not None and json.loads(_shared.file.read_text(encoding="utf-8")) >= _shared.since
    except (OSError, ValueError, TypeError):
        return False


def check_time():
    if refused_elsewhere():
        raise RefusedElsewhere("Another run was turned away by the site, so this one stopped too. Wait before you rerun.")
    if _run.until is not None and time.monotonic() >= _run.until:
        raise TimeUp


def note_refusal(response):
    if response.status == 429 and urlsplit(response.url).netloc == "ideas.salesforce.com":
        _run.refused = "The site says there are too many requests. Wait before you rerun."


def end_process(pid):
    """End Chrome with its pages. On Windows a page stuck in a loop would outlive the Chrome that owns it."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    else:
        os.kill(pid, signal.SIGTERM)


@contextmanager
def watchdog(chrome):
    """End the Chrome that this run started when it hangs, so the waiting call fails and the caller can go on."""
    processes = chrome.new_browser_cdp_session().send("SystemInfo.getProcessInfo")["processInfo"]
    pid = next((int(p["id"]) for p in processes if p["type"] == "browser"), None)
    done = threading.Event()

    def watch():
        while pid and not done.wait(min(5, STALL / 4)):
            if time.monotonic() - _run.beat > STALL:
                end_process(pid)
                return

    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()


# Chrome's names for a site that drops the connection instead of answering.
DROPPED = re.compile(r"ERR_(?:CONNECTION_(?:REFUSED|RESET|CLOSED)|EMPTY_RESPONSE|HTTP2_PROTOCOL_ERROR)")


@contextmanager
def browser(until=None):
    """A visible Chrome page. `until` (time.monotonic) is the time limit that check_time() keeps."""
    try:
        with _browser(until) as page:
            yield page
    except RefusedElsewhere:
        raise
    except Refused:
        if _shared.file is not None:
            with suppress(OSError):  # telling the others must never hide the refusal itself
                write_json(_shared.file, time.time())
        raise


@contextmanager
def _browser(until):
    try:
        from playwright.sync_api import sync_playwright, Error
    except ImportError:
        raise ValueError("Install the optional browser dependencies with python -m pip install -r requirements-ideas.txt")
    refused = ""
    try:
        with sync_playwright() as engine:
            chrome = engine.chromium.launch(channel="chrome", headless=False)
            _run.beat, _run.until, _run.refused = time.monotonic(), until, ""
            try:
                with watchdog(chrome):
                    try:
                        page = chrome.new_page(accept_downloads=False)
                        page.set_default_timeout(TIMEOUT * 1000)
                        page.on("response", note_refusal)
                        yield page
                    finally:
                        chrome.close()
            finally:
                refused = _run.refused
                _run.until, _run.refused = None, ""
    except (Error, Incomplete) as exc:
        if isinstance(exc, Refused):
            raise
        if refused:  # a wait ended before alive() could see it
            raise Refused(refused) from exc
        if isinstance(exc, Incomplete):
            raise
        if DROPPED.search(str(exc)):
            raise Refused("The site dropped the connection. Check your internet and wait before you rerun.") from exc
        raise Incomplete(f"Browser interrupted. Check Chrome and rerun the same command. {str(exc).splitlines()[0]}") from exc


def on_search(page):
    url = urlsplit(page.url)
    return url.scheme == "https" and url.netloc == "ideas.salesforce.com" and url.path.rstrip("/") == "/s/search"


def open_list(page, filters=""):
    """Load the search page, unfiltered or with the filters the site keeps in its own address."""
    check_time()
    alive()
    if filters:
        page.goto("about:blank")  # a changed fragment alone would not reload the list
    response = page.goto(SEARCH + filters, wait_until="domcontentloaded")
    if not response or not response.ok or not on_search(page):
        raise Refused("Search page unavailable or redirected. Check access.")
    add_parser(page)


def add_parser(page):
    """Reuse the widget parser without invoking its download function."""
    page.evaluate("() => {\n" + EXTRACTOR.read_text(encoding="utf-8") + "\nwindow.ideaExport = ideaExport; }")


def filter_options(page):
    """Return display labels and their controls on a fresh unfiltered page (native or Lightning)."""
    page.wait_for_timeout(DELAY * 1000)
    open_list(page)
    native = page.get_by_role("combobox", name=CATEGORY)
    group = page.get_by_role("group", name=CATEGORY)
    toggle = page.get_by_role("button", name=CATEGORY)
    heading = page.get_by_text(CATEGORY)
    try:
        native.or_(group).or_(toggle).or_(heading).filter(visible=True).first.wait_for(state="visible")
    except Exception:
        if page.evaluate(READ)["blocked"]:
            raise Refused(TURNED_AWAY)
        raise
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
    page.wait_for_timeout(DELAY * 1000)
    select, option, index = controls[name]
    if select is not None:
        select.select_option(index=index)
    else:
        option.click()
    apply = page.get_by_role("button", name=re.compile(r"^apply(?: filters)?$", re.I))
    if apply.count() and apply.first.is_visible():
        apply.first.click()


def plain(name):
    """A name without case, signs and "and": the site's address writes "Accounts & Contacts" in its own way."""
    return "".join(w for w in re.findall(r"[a-z0-9]+", name.lower()) if w != "and")


def same_place(category, wanted):
    """Whether an idea's category ("Service - Knowledge") is the wanted category or sub-category, or lies in it."""
    (product, _, area), (want, _, part) = category.partition(" - "), wanted.partition(" - ")
    return plain(product) == plain(want) and (not part or plain(area) == plain(part))


def resolve(available, requested):
    """The site's names for the requested ones. "Service - Knowledge" is a sub-category of Service; the page lists
    categories only, so read_named() checks the second half."""
    by_name = {name.casefold(): name for name in available}
    if requested is None:
        return list(available)
    chosen = []
    for label in requested:
        name = by_name.get(label.strip().casefold())
        product, _, area = (half.strip() for half in label.partition(" - "))
        if not name and area and product.casefold() in by_name:
            name = f"{by_name[product.casefold()]} - {area}"
        if not name:
            raise ValueError(f"Unknown category {label!r}. Available: {', '.join(available)}")
        if name not in chosen:
            chosen.append(name)
    if not chosen:
        raise ValueError("Select at least one category or use --all.")
    return chosen


# What a page says when the site turns us away, although it answers 200. Never matched against ideas or comments.
BLOCKED = "too many requests|try again later|access denied|unusual traffic|(?:complete|solve) the captcha|are (?:a )?human"
TURNED_AWAY = "The site says there are too many requests, or turns the request away. Wait before you rerun."


# Count the actual cards, not links (a card can have more than one). Don't interpret a timeout
# or a button disabled during a network request as an end marker.
READ = r"""() => {
  const body = document.body.innerText;
  const count = body.match(/showing\s+(?:results\s+)?1\s*[-–]\s*([\d,]+)(?:\s+of\s+([\d,]+))?/i);
  const number = v => v ? Number(v.replace(/,/g,'')) : null;
  const {rows, pageText} = ideaExport.extractPage(document, true);
  return {rows, more: Boolean(ideaExport.showMoreButton(document)),
    shown: number(count?.[1]), total: number(count?.[2]),
    empty: /no (?:matching )?(?:ideas|results) (?:were )?found|did not find any matches/i.test(pageText),
    blocked: /BLOCKED/i.test(pageText),
    capped: /showing (?:only |the )?first |result limit reached/i.test(pageText)};
}""".replace("BLOCKED", BLOCKED)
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
        alive()
        if not on_search(page):
            raise Refused("The list redirected. Check access.")
        if not page.locator(BUSY).count():
            state = page.evaluate(READ)
            rows = state["rows"]
            if state["blocked"]:
                raise Refused(TURNED_AWAY)
            if state["capped"] and previous and len(rows) <= previous:
                return state
            if not rows and state["empty"] and not previous:
                if seen != "empty":  # it must hold, in case the page says so before its ideas arrive
                    seen, since = "empty", time.monotonic()
                elif time.monotonic() - since >= SETTLE:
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
        raise Capped(state.get("rows", []) or [None] * count)


def collect(page, name, path, part="", enough=None):
    """One accumulated list. On resume replay View more until the previously saved IDs are covered.
    `enough(rows)` says that the rest of the list is not needed (issue #159): the list then stops there like one the
    site cut off, so a rerun does not read it again."""
    prior = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if prior.get("done"):
        return prior["rows"]
    if prior.get("capped"):
        raise Capped(prior["rows"], prior["address"])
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
        print(f"{name}{part}: {len(ids):,} ideas", flush=True)
        if state["capped"]:
            write_json(path, {"done": False, "capped": True, "rows": rows, "address": page.url})
            raise Capped(rows, page.url)
        if not state["more"]:
            # Confirm that the list has settled before calling this the last batch.
            page.wait_for_timeout(1200)
            confirmed = batch(page, name, previous, gaps)
            if [r["url"] for r in rows] != [r["url"] for r in confirmed["rows"]]:
                continue
            if not confirmed["more"]:
                try:
                    check_end(confirmed, len(rows), bool(previous))
                except Capped:
                    write_json(path, {"done": False, "capped": True, "rows": rows, "address": page.url})
                    raise Capped(rows, page.url) from None
                if not saved.issubset(ids):
                    raise Incomplete("The list changed during resume. Use --restart to take a new snapshot.")
                write_json(path, {"done": True, "rows": rows})
                if gaps:
                    print(f"{name}{part}: {len(gaps)} of {len(rows):,} ideas have no category, status or points on the page. "
                          "Saved with that field empty: " + ", ".join(sorted(gaps)))
                return rows
        # On a rerun only once the saved ideas are back, so a list that changed meanwhile is still found out.
        if enough and saved.issubset(ids) and enough(rows):
            print(f"{name}{part}: the two lists meet at {len(rows):,} ideas, so the rest is not read.", flush=True)
            write_json(path, {"done": False, "capped": True, "rows": rows, "address": page.url})
            raise Capped(rows, page.url)
        check_time()
        page.wait_for_timeout(DELAY * 1000)
        previous = len(rows)
        button = page.get_by_text(MORE).filter(visible=True)
        if not button.count() or not button.first.is_enabled():
            raise Incomplete("View more results became unavailable.")
        button.first.click()


def ends_meet(high, low, value):
    """Two cut-off lists, highest first and lowest first, hold every idea when the lowest value of the first is
    below the highest of the second. Equal values prove nothing: ideas that share it may be in neither. Each list
    must really run its own way, so a sort the site ignored never counts as proof."""
    high, low = ([v for v in map(value, rows) if v is not None] for rows in (high, low))
    return bool(high and low) and high[0] > high[-1] and low[0] < low[-1] and min(high) < max(low)


def met_early(high, low, value):
    """Whether the second list, still being read, already meets the first (issue #159). A list that is not read to its
    end proves less, so more is asked than of two whole lists: every value of both must be in order, not only the
    first and last, and each list must start beyond the other's values. A sort the site ignored fails this, and the
    list is then read on to its end or the limit."""
    up, down = ([v for v in map(value, rows) if v is not None] for rows in (low, high))
    return (ends_meet(high, low, value) and all(a <= b for a, b in zip(up, up[1:]))
            and all(a >= b for a, b in zip(down, down[1:])) and up[0] <= min(down) and down[0] >= max(up))


def read_part(page, name, stem: Path, category, statuses="", sorts=("points",), part=""):
    """One filtered list, from both ends when the site cuts it off: (rows, whether that is all of them). The second
    list, lowest first, stops at the batch where it meets the first (issue #159): what follows is in the first."""
    found = {}
    for field in sorts:
        ends = []
        for order in ("desc", "asc"):
            path = stem.with_name(f"{stem.name}-{field}-{order}.json")
            saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            if not (saved.get("done") or saved.get("capped")):
                page.wait_for_timeout(DELAY * 1000)
                open_list(page, f"#t=All&sortField={field}&sortOrder={order}&categories={quote(category)}"
                          + (f"&statuses={quote(statuses)}" if statuses else ""))
            # Only the second list can meet another one.
            met = (lambda low, high=ends[0], value=SORTS[field]: met_early(high, low, value)) if ends else None
            try:
                rows, whole = collect(page, name, path, part, met), True
            except Capped as exc:
                rows, whole = exc.rows, False
            found.update((idea_key(r["url"]), r) for r in rows)
            if whole:
                return found, True
            ends.append(rows)
        if ends_meet(*ends, SORTS[field]):
            return found, True
    return found, False


def address_parts(address):
    """The sub-categories a chosen category ticks, as the page address writes them: ["platform|lists", ...]."""
    chosen = parse_qs(urlsplit(address).fragment).get("categories", [""])[0]
    return [p for p in chosen.split(",") if p]


def read_subcategory(page, name, folder: Path, i, part):
    """One sub-category, by status too when the site cuts it off: (rows by id, whether that is all of them)."""
    label = part.partition("|")[2] or part
    stem = folder / f"{i}-{re.sub(r'[^a-z0-9-]', '', label)}"
    rows, whole = read_part(page, name, stem, part, part=f" / {label}")
    if not whole:
        whole = True
        for n, group in enumerate(STATUSES):
            more, all_read = read_part(page, name, stem.with_name(f"{stem.name}-s{n}"), part, group, tuple(SORTS),
                                       part=f" / {label} / {group.partition(',')[0]}")
            rows.update(more)
            whole = whole and all_read
        # A status the site added since would be in none of the groups.
        known = {s for group in STATUSES for s in group.split(",")}
        whole = whole and {re.sub(r"[^a-z]+", "-", r["substatus"].lower()) for r in rows.values()} <= known | {""}
    return rows, whole


def read_named(page, name, wanted, folder: Path):
    """The sub-category `wanted` of the category `name`, which was just chosen: (rows, why it is partial or "")."""
    batch(page, name, 0)  # once its ideas are there, the address holds the category's sub-categories
    parts = address_parts(page.url)
    labels = [p.partition("|")[2] or p for p in parts]
    found = [i for i, label in enumerate(labels) if plain(label) == plain(wanted)]
    if not found:
        if not parts:
            raise Incomplete("The page address lists no sub-categories.")
        raise ValueError(f"Unknown sub-category {wanted!r} of {name}. Available: {', '.join(labels)}")
    folder.mkdir(exist_ok=True)
    rows, whole = read_subcategory(page, name, folder, found[0] + 1, parts[found[0]])
    shown = [r["category"] for r in rows.values() if r["category"]]
    if shown and not any(same_place(c, f"{name} - {wanted}") for c in shown):
        raise Incomplete(f"The list shows {shown[0]}, not {wanted}. Check the filter.")
    return list(rows.values()), "" if whole else f"the site cut off {labels[found[0]]}"


def split(page, name, capped, folder: Path):
    """A category over the site's limit, read through its sub-categories: (rows, why it is partial or "")."""
    parts = address_parts(capped.address)
    if not parts:
        return capped.rows, "the page address lists no sub-categories"
    print(f"{name}: over the site's limit, so reading its {len(parts)} sub-categories one by one.", flush=True)
    folder.mkdir(exist_ok=True)
    found, cut = {}, []
    for i, part in enumerate(parts, start=1):
        rows, whole = read_subcategory(page, name, folder, i, part)
        found.update(rows)
        if not whole:
            cut.append(part.partition("|")[2] or part)
    outside = {idea_key(r["url"]): r for r in capped.rows if idea_key(r["url"]) not in found}
    reasons = [f"the site cut off {', '.join(cut)}"] if cut else []
    if outside:
        reasons.append(f"{len(outside)} ideas are in no sub-category list")
    return list((found | outside).values()), "; ".join(reasons)


def run_key(requested):
    """One name for one pull, whatever its spelling, so two different pulls never share a file (issue #155)."""
    return hashlib.sha1("|".join(sorted(plain(n) for n in requested or ["all products"])).encode("utf-8")).hexdigest()[:12]


def manifest_of(directory: Path, requested):
    """The file that notes this pull's unfinished list. Before #155 every pull used pending.json; one of those that
    is about these names is still ours."""
    old = directory / "pending.json"
    try:
        if run_key(json.loads(old.read_text(encoding="utf-8"))["categories"]) == run_key(requested):
            return old
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass  # missing or damaged: not ours
    return directory / f"pending-{run_key(requested)}.json"


def pull(page, directory: Path, requested, restart=False):
    """Save each category independently. The caller publishes a snapshot only after all succeed."""
    controls = filter_options(page)
    # Sub-categories first: a misspelled one is found out only on the site, and should not cost a long list.
    names = sorted(resolve(controls, requested), key=lambda n: n in controls)
    manifest = manifest_of(directory, requested)
    if requested is None and not manifest.exists():
        manifest = manifest_of(directory, names)  # an old pending.json lists every category by name
    job = json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() and not restart else None
    if job and time.time_ns() - int(job["id"].partition("-")[0]) > RESUME_HOURS * 3600 * 10**9:
        print(f"The unfinished refresh is more than {RESUME_HOURS} hours old, so this one starts over.")
        job = None
    if job and sorted(job["categories"]) == sorted(names):
        names = job["categories"]  # the checkpoints are numbered in this order
    if job:
        if job["categories"] != names:
            raise ValueError(f"An unfinished refresh covers {', '.join(job['categories'])}. "
                             "Resume those categories or pass --restart.")
    else:
        # The start time, then the pull's key: two pulls can start in one clock tick (#173). Older ids are only the time.
        job = {"categories": names, "id": f"{time.time_ns()}-{run_key(requested)}"}
        write_json(manifest, job)
    folder = directory / "checkpoints" / job["id"]
    folder.mkdir(parents=True, exist_ok=True)
    data = Pulled()
    data.manifest = manifest  # removed once the result is saved
    for i, name in enumerate(names):
        path = folder / f"{i}.json"
        if path.exists():
            checkpoint = json.loads(path.read_text(encoding="utf-8"))
            if checkpoint["done"]:
                data[name] = checkpoint["rows"]
                if checkpoint.get("partial"):
                    data.partial[name] = checkpoint["partial"]
                print(f"{name}: resuming with {len(data[name]):,} saved ideas.")
                continue
        if i:
            controls = filter_options(page)
        category, _, area = (name, "", "") if name in controls else name.partition(" - ")
        try:
            choose(controls, category, page)
            if area:
                try:
                    data[name], reason = read_named(page, category, area, folder / str(i))
                except Incomplete:
                    raise
                except ValueError:  # no such sub-category: nothing to resume
                    manifest.unlink()
                    raise
                if reason:
                    data.partial[name] = reason
                write_json(path, {"done": True, "rows": data[name], "partial": reason})
                continue
            try:
                data[name] = collect(page, name, path)
            except Capped as exc:
                data[name], reason = split(page, name, exc, folder / str(i))
                if reason:
                    data.partial[name] = reason
                write_json(path, {"done": True, "rows": data[name], "partial": reason})
                print(f"{name}: {len(data[name]):,} ideas in all" + (f". PARTIAL: {reason}." if reason else "."), flush=True)
        except Refused:
            raise
        except Incomplete as exc:
            raise Incomplete(f"{name} incomplete. {exc} Rerun the same command to resume.") from exc
    return data


# The parser finds nothing until the idea is drawn. Only then are the page's own words worth reading, because an
# idea or a comment may itself say "try again later".
READ_IDEA = r"""() => {
  if (!window.ideaExport) return null;
  const idea = ideaExport.readIdea(document, location.href);
  const words = idea ? "" : ideaExport.extractPage(document, true).pageText;
  return {idea, blocked: /BLOCKED/i.test(words)};
}""".replace("BLOCKED", BLOCKED)


def all_there(idea):
    """Whether the page shows what an idea like this must have. The rest may be missing for good, or still loading."""
    return bool(idea["text"] and idea.get("votes")
                and (idea["substatus"] != "Merged" or idea.get("merged_into"))
                and (idea["status"] != "Delivered" or idea.get("release")))


def patience(idea):
    """How many seconds the page must stay the same before nothing more is expected."""
    return SETTLE if not all_there(idea) else min(STEADY if idea.get("update_text") else REPLY_WAIT, SETTLE)


def read_idea(page, url):
    """One idea with its full text, votes, release and Salesforce's reply from its own page, or None when the site no
    longer has it under this address. The parser reads named boxes only: no names, no comments. The page is not opened
    again, so an idea that still lacks a value is given SETTLE seconds to show it."""
    page.wait_for_timeout(DELAY * 1000)
    alive()
    response = page.goto(url, wait_until="domcontentloaded")
    if response and response.status in (404, 410):
        return None
    if not response or not response.ok:
        raise Refused(f"The site answered {response.status if response else 'nothing'} for {url}. Wait before you rerun.")
    add_parser(page)
    seen = since = None
    deadline = time.monotonic() + TIMEOUT
    # An idea that showed up just before the deadline still gets its time to finish loading.
    while time.monotonic() < deadline + (SETTLE + 1 if isinstance(seen, dict) else 0):
        alive()
        address = urlsplit(page.url)
        # An idea's address ends in its title's words, so "login" means a sign-in page only elsewhere.
        if address.netloc != "ideas.salesforce.com" or not IDEA_URL.match(page.url) and "login" in address.path.lower():
            raise Refused("The idea page redirected. Check access.")
        state = page.evaluate(READ_IDEA)
        if state is None:  # the page loaded itself again
            add_parser(page)
            continue
        now = state["idea"] or state["blocked"]
        if now != seen:
            seen, since = now, time.monotonic()
        elif state["idea"] and time.monotonic() - since >= patience(state["idea"]):
            return state["idea"] if idea_key(state["idea"]["url"]) == idea_key(url) else None
        elif state["blocked"] and time.monotonic() - since >= SETTLE:
            raise Refused(TURNED_AWAY)
        page.wait_for_timeout(400)
    raise Incomplete(f"{url} did not show its idea.")
