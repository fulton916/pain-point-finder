# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Import a hand-made IdeaExchange CSV into the common record format.

We do not scrape IdeaExchange. You make data/ideaexchange.csv yourself with these columns:

    title, url, points, votes, status, posted_date, comments, substatus

1 vote = 10 points on IdeaExchange. `votes` is the score. If a row has points but no votes,
votes is derived as points / 10 and the row is logged, so nothing is silently guessed.
Optional columns `text` and `text_status` (full page, list or cut off; full from older exports) hold what the idea
says (issues #118, #150). The columns after them come from the idea's own page (issue #152): PAGE_COLUMNS below.
Optional columns from the Chrome extension's list exports (issue #102, extension/): `category`, and
`votes_estimated` (yes when votes is points / 10, because the list page shows no vote count).
`substatus` is optional (issue #31): the site's second status line (Partial, Not Planned, Complete,
Building, Submitted, Never, On Roadmap, Beta Testing). It goes into the body so it prints under the
row; only the main `status` drives scoring.status_weights.

The full list is a SQLite file, ideaexchange.db_path (data/ideaexchange.db, idea_db.py, issue #119), kept on this
PC only. Search mode (`ppf.py search --sources ie`, `ppf.py ideas search`) reads titles and texts from it on every
search, or from the CSV above when there is no full list (a fresh clone), together with the extension's exports in
ideaexchange.exports_dir. A search never writes an export into the list; --merge does.
This importer writes data/raw/ideaexchange.jsonl for sweep mode, which `ppf.py sweep` runs for you.

Run:            python import_ideaexchange.py
Merge the extension's exports into the full list (the first merge starts it from data/ideaexchange.csv, the
starter rows with real votes). Files are optional; default: exports_dir:
                python import_ideaexchange.py --merge [export.csv ...]
Test with the made-up sample (writes a separate file that is never ranked):
                python import_ideaexchange.py --sample
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import time
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

if os.name == "nt":
    import msvcrt
else:
    import fcntl

import idea_db
from common import (
    ROOT,
    load_config,
    log,
    make_record,
    now_iso,
    setup_logging,
    validate_record,
    write_jsonl,
)

SOURCE = "ideaexchange"
# What a row from this source is evidence of (issue #67): one of common.KINDS.
KIND = "complaint"
# ppf.py never serves a LOCAL source from its 24-hour cache: reading the CSV is free, and an edit to it must
# show up on the next search (issue #47).
LOCAL = True
# Issue #74: the CSV holds one topic's ideas, so when ie comes from an --intent preset it is asked only if the
# question has a word from config.yaml ideaexchange.match_words (ppf.fits_question); --sources ie always asks.
MATCH_WORDS_SECTION = "ideaexchange"
MATCH_WORDS_LABEL = "IdeaExchange"
REQUIRED_COLUMNS = ["title", "url", "points", "votes", "status", "posted_date", "comments"]
OPTIONAL_COLUMNS = ["substatus", "category", "votes_estimated"]
# What the Chrome extension writes (extension/extract.js COLUMNS), and the files it makes.
# `text_status` says where `text` came from: the idea's own page ("full page"), a list text short enough to show
# whole ("list", issue #150) or the list's first 200 characters ("cut off"). Exports before #150 wrote "full" for
# both an idea page and a short list text. Exports made before issue #118 have no text columns.
# From the idea's own page (issue #152): the text of Salesforce's reply (never who wrote it), the release, the link to
# its release notes, the idea this one was merged into, and the date the page was read. A list card has the release.
PAGE_COLUMNS = ["update_text", "release", "release_url", "merged_into", "page_read"]
# Kept in the full list only. The review's snapshots leave these out and take them from the list again, so a new
# column that is not one of REQUIRED_COLUMNS or OPTIONAL_COLUMNS must be here, or a refresh would lose it.
TEXT_COLUMNS = ["text", "text_status", *PAGE_COLUMNS]
OLD_EXPORT_COLUMNS = ["title", "url", "points", "status", "substatus", "posted_date", "category"]
TEXT_EXPORT_COLUMNS = OLD_EXPORT_COLUMNS + ["text", "text_status"]  # exports made before issue #152
EXPORT_COLUMNS = TEXT_EXPORT_COLUMNS + ["votes"] + PAGE_COLUMNS
LIST_COLUMNS = REQUIRED_COLUMNS + OPTIONAL_COLUMNS + TEXT_COLUMNS
FULL, CUT_OFF = "full", "cut off"
# Read from the idea's own page, by `ideas pull` (issue #120) or the extension (#150). A list text with no "..." is
# short enough not to be cut, but it is often the idea's last paragraph only: 7 of 9 checked on 2026-12-21 were.
# So it is "list" (#150), never whole; older exports marked it "full".
PAGE, LIST = "full page", "list"
LIST_CHARS = 203  # the longest text a list shows: 200 characters and "..."
EXPORT_GLOB = "ideaexchange-export-*.csv"
POOL_SIZE = "48,803"  # ideas on the site, counted 2026-12-17 (docs/sources.md)
IDEA_URL = re.compile(r"^https://ideas\.salesforce\.com/s/idea/([a-zA-Z0-9]{15,18})(?=[/?#]|$)")
# Printed in the search header (issue #31): the CSV has a posted date only (2006 to 2016 for the
# current rows), and voting on an open idea goes on for years, so the --since window is not applied.
NOT_DATE_FILTERED = "IdeaExchange rows are not date-filtered (the CSV has posted dates only)."
# Sean, 2026-12-20 (issue #102): an idea Delivered with sub-status Partial is only partly built, so a search
# shows it as Partial, weighted by scoring.status_weights.Partial and still able to reach Strong. Sweep mode
# (frozen) keeps the main status.
PARTIAL = "Partial"


def local_path(cfg: dict) -> Path | None:
    """The full list kept on this PC only (gitignored; issue #102): every idea --merge wrote in. It is the database
    ideaexchange.db_path (issue #119); a config without that key uses local_csv_path, and a name that does not end
    in .db is read and written as a CSV. None when neither is set. PPF_IE_LOCAL_CSV overrides both ("" = none: the
    tests)."""
    ie = cfg.get("ideaexchange") or {}
    rel = os.environ.get("PPF_IE_LOCAL_CSV", ie.get("db_path") or ie.get("local_csv_path"))
    return ROOT / rel if rel else None


def move_old_list(cfg: dict) -> None:
    """Once (issue #119): build the database from the CSV that held the full list before it, check that every row
    came through unchanged, and put the CSV in the backup folder. Does nothing when there is no old CSV beside it.
    A database that exists only gets the columns it lacks (issue #152)."""
    db, rel = local_path(cfg), (cfg.get("ideaexchange") or {}).get("local_csv_path")
    if db is None or db.suffix != idea_db.SUFFIX:
        return
    if db.exists():
        idea_db.upgrade(db, LIST_COLUMNS)
        return
    if not rel:
        return
    old = ROOT / rel
    if old.parent != db.parent or not old.exists():
        return
    try:
        rows = read_rows(old)
        idea_db.create(db, rows, LIST_COLUMNS)
    except OSError:
        if db.exists():  # another command moved the list a moment ago
            return
        raise
    backup = review_dir(db) / "backup"
    backup.mkdir(parents=True, exist_ok=True)
    target = backup / f"{old.stem}-before-database-{datetime.now():%Y%m%d-%H%M%S}{old.suffix}"
    shutil.copy2(old, target)
    try:
        old.unlink()
    except OSError:
        log.warning("ideaexchange: %s is open in another program. It is no longer used; delete it yourself.", old)
    log.warning("ideaexchange: moved %s ideas from %s into %s. The old file is kept as %s", f"{len(rows):,}", old.name,
                db.name, target)


def searched_line(cfg: dict, count: int) -> str:
    """The header line every IdeaExchange search prints (issue #102): how many ideas it looked at, and a
    warning when the full list is missing, so "nothing found" never hides a search of the starter rows only."""
    line = f"IdeaExchange: searched {count:,} of about {POOL_SIZE} ideas."
    local = local_path(cfg)
    if local is not None and not local.exists():
        line += (f" WARNING: the full list ({local.name}) is missing, so only the starter ideas and any exports"
                 f" in the downloads folder were searched. Rebuild it: python import_ideaexchange.py --merge")
    return line


def search(session, cfg: dict, query: str, since, **options) -> list[dict]:
    """Local search over the saved ideas: every query word must be in the title or the text (issue #119). No
    network, and read again on every search (issue #47), so an edit shows up on the next one.

    `since` is ignored (issue #31, option a): the list holds the posted date only, and an idea posted
    in 2007 may still be gathering votes, so a date window would hide every row. The header says so
    through the `info` option (list[str]), the same hook collect_reddit.py uses.

    A query word equal to the config `topic` (Salesforce) is skipped: every saved idea is about
    the topic, and its titles never repeat the word, so "salesforce reports" means "reports" here."""
    words = search_words(cfg, query)
    topic = str(cfg.get("topic") or "").strip().lower()
    only_signs = not words and any(w != topic for w in query.lower().split())  # "???" asks for nothing, not for all

    def ask(cfg):
        with closing(open_saved(cfg)) as conn:
            return idea_db.count(conn), [] if only_signs else idea_db.find(conn, words)

    found, why = _reading(cfg, ask)
    if why:
        # Part of the answer is missing, so the header says so (`notes`, like a missing YouTube key)
        # and ppf.py does not cache the empty result.
        return _skip(options, why)
    total, rows = found
    records = to_records([{**r, "status": shown_status(r)} for r in rows], "saved ideas")
    if options.get("info") is not None:
        info = options["info"]
        info += [searched_line(cfg, total), NOT_DATE_FILTERED]
        estimated = sum(1 for r in records if ESTIMATED_NOTE in r["body"])
        if estimated:
            info.append(f"IdeaExchange votes are estimated (points / 10) for {estimated} of {len(records)} ideas.")
        in_text = sum(1 for r in rows if r["matched_in"] == idea_db.TEXT)
        if in_text:
            info.append(f"IdeaExchange: {in_text} of {len(rows)} ideas have a searched word only in their text, not in "
                        f"the title. To read the texts: python ppf.py ideas search \"<words>\".")
    log.info("ideaexchange %r: %d records (local list)", query, len(records))
    return records


def search_words(cfg: dict, query: str) -> list[str]:
    """The question's words without the config `topic` word and without lone signs such as "&"."""
    topic = str(cfg.get("topic") or "").strip().lower()
    words = [w for w in query.lower().split() if w != topic]
    if topic and len(words) < len(query.split()):
        log.info("ideaexchange: skipped the topic word %r (every saved idea is about it)", topic)
    return [w for w in words if any(c.isalnum() for c in w)]


def shown_status(row: dict) -> str:
    status = row.get("status") or ""
    partial = status.lower() == "delivered" and (row.get("substatus") or "").lower() == PARTIAL.lower()
    return PARTIAL if partial else status


def saved_rows(cfg: dict) -> list[dict]:
    """Every saved idea, new exports included. Raises ValueError, OSError, csv.Error or sqlite3.Error."""
    path = _list_file(cfg)
    rows = read_rows(path)
    for export in export_files(cfg):
        try:
            rows = merge_rows(rows, read_export(export))[0]
        except (ValueError, OSError, csv.Error) as e:
            log.warning("ideaexchange: export %s left out (%s)", export.name, e)
    return rows


def open_saved(cfg: dict) -> sqlite3.Connection:
    """The same ideas, ready for idea_db.find. The file itself when nothing has to be added to it."""
    path = _list_file(cfg)
    if path.suffix == idea_db.SUFFIX and not export_files(cfg):
        return idea_db.connect(path)
    return idea_db.memory(saved_rows(cfg), LIST_COLUMNS)


def _list_file(cfg: dict) -> Path:
    """The full list when it exists, else the committed starter rows."""
    move_old_list(cfg)
    local = local_path(cfg)
    if local is not None and local.exists():
        return local
    rel = (cfg.get("ideaexchange") or {}).get("csv_path") or "data/ideaexchange.csv"
    path = ROOT / rel  # an absolute csv_path (tests) replaces ROOT
    if not path.exists():
        raise ValueError(NOT_FOUND.format(rel))
    return path


def _reading(cfg: dict, read):
    """(read(cfg), ""), or (None, the sentence saying why the source is skipped): a missing file, a missing column,
    an unreadable file. The other sources still answer."""
    try:
        return read(cfg), ""
    except ValueError as e:
        return None, f"ideaexchange skipped: {e}"
    except (OSError, csv.Error, sqlite3.Error) as e:
        # Open in Excel (locked on Windows) or damaged.
        return None, f"ideaexchange skipped: could not read the saved ideas ({type(e).__name__}: {e})."


def load(cfg: dict) -> tuple[list[dict], str]:
    """Every valid saved idea as a record and "", or [] and the sentence saying why the source is skipped."""
    rows, why = _reading(cfg, saved_rows)
    return ([], why) if why else (to_records(rows, "saved ideas"), "")


def add_topic_note(cfg: dict, query: str, matches: int) -> str:
    """The header line that says how to add a topic the saved ideas hardly cover (issue #102), or "" at or above
    ideaexchange.add_topic_below matches. The tool never opens the link: Sean does, in his own browser."""
    if matches >= int((cfg.get("ideaexchange") or {}).get("add_topic_below", 3)):
        return ""
    topic = str(cfg.get("topic") or "").strip().lower()
    words = " ".join(w for w in query.split() if w.lower() != topic)
    def total(cfg):
        with closing(open_saved(cfg)) as conn:
            return idea_db.count(conn)

    saved, why = _reading(cfg, total)
    if why or not words:
        return ""
    link = f"https://ideas.salesforce.com/s/search#q={quote(words, safe='')}&t=All&sort=relevancy"
    return (f"ideaexchange: {matches} {'match' if matches == 1 else 'matches'} in {saved} saved ideas "
            f"(of about {POOL_SIZE}). To add this topic, open {link} in your browser, click Export in the "
            f"IdeaExchange extension, and search again.")


def review_dir(local: Path) -> Path:
    """Private state kept beside the full list. Never use the committed starter CSV as a target."""
    return local.parent / "ideaexchange"


WHILE_WAITING = []  # called while a lock is awaited (the browser watchdog must know the run is alive)


@contextmanager
def file_lock(path: Path, wait: bool = True):
    """Hold `path` for one process at a time (issue #155). Yields True; with wait=False, False when another holds it.
    The system frees the lock when a process ends, however it ends, so a crash never leaves it stuck."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as f:
        waited = 0
        while True:
            try:
                f.seek(0)
                if os.name == "nt":
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if not wait:
                    yield False
                    return
                for alive in WHILE_WAITING:
                    alive()
                waited += 1
                if waited == 50:
                    log.info("ideaexchange: waiting for another run to finish saving.")
                time.sleep(0.2)
        try:
            yield True
        finally:
            if os.name == "nt":  # closing alone may free it late on Windows
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def list_lock(local: Path):
    """Taken around every read-then-write of the full list and the files beside it, so two runs never undo each
    other. Never take it twice in one process."""
    return file_lock(review_dir(local) / "list.lock")


def export_id(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def export_files(cfg: dict) -> list[Path]:
    """The extension's exports in ideaexchange.exports_dir, oldest first (the name holds the date and time).
    No setting, or no such folder: none. The environment variable PPF_IE_EXPORTS_DIR replaces the setting (the
    tests set it empty, so they never read Sean's real exports)."""
    folder = os.environ.get("PPF_IE_EXPORTS_DIR", (cfg.get("ideaexchange") or {}).get("exports_dir"))
    if not folder:
        return []
    files = sorted((ROOT / Path(os.path.expanduser(folder))).glob(EXPORT_GLOB), key=lambda p: p.name)
    # After an ideas refresh, replaying old downloads could undo newer Salesforce changes.
    # Compare contents because Chrome can download the same list under a fresh timestamp.
    # A missing list can still be rebuilt, even if a ledger is present.
    local = local_path(cfg)
    if local and local.exists():
        ledger = review_dir(local) / "imports.json"
        if ledger.exists():
            imported = set(json.loads(ledger.read_text(encoding="utf-8")).values())
            pending = []
            for path in files:
                try:
                    if export_id(path) in imported:
                        continue
                except OSError:
                    # Let the caller handle a locked file. Search can still use all the other inputs.
                    pass
                pending.append(path)
            return pending
    return files


def read_export(path: Path) -> list[dict[str, str]]:
    """The rows of one extension export. Raises ValueError when it is not one. A row whose link is not an idea
    on ideas.salesforce.com, or that has no title, is logged and left out."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if list(reader.fieldnames or []) not in (EXPORT_COLUMNS, TEXT_EXPORT_COLUMNS, OLD_EXPORT_COLUMNS):
            raise ValueError(f"not an export of the extension; expected the columns {EXPORT_COLUMNS}")
        rows = []
        for line_no, raw in enumerate(reader, start=2):
            # The extension puts ' before =, +, - or @, so Excel does not run a title as a formula.
            row = {c: re.sub(r"^'(?=[=+\-@])", "", (raw.get(c) or "").strip()) for c in EXPORT_COLUMNS}
            if not row["title"] or not IDEA_URL.match(row["url"]):
                log.warning("%s line %d left out: no title, or not an idea link", path.name, line_no)
                continue
            rows.append(row)
    return rows


def idea_key(url: str) -> str:
    """The idea's id, whatever follows it in the link; the link itself when it holds no id. Salesforce ids are
    18 characters, of which the first 15 name the record."""
    m = IDEA_URL.match((url or "").strip())
    return m.group(1)[:15] if m else (url or "").strip()


def whole_text(text: str, status: str) -> bool:
    """Whether this is known to be all of the idea: it was read from the idea's page ("full page", by `ideas pull` or
    the extension since #150), or it is an older "full" text longer than any list shows, so the extension took it from
    the idea's page. A short "full" or a "list" text is never whole (issue #150)."""
    return status == PAGE or (status == FULL and len(" ".join((text or "").split())) > LIST_CHARS)


def text_label(text: str, status: str) -> str:
    """How a search names a saved text, short (issue #150): only a text read from the idea's page is full."""
    if whole_text(text, status):
        return "full"
    if status == CUT_OFF:
        return CUT_OFF
    return "from the list, may be a part" if status in (FULL, LIST) else "not known if full"


def only_label(text: str, status: str) -> bool:
    """Whether a saved text is no text: the word "Points" beside the number on a list card, which the extension took
    for the text of an idea with no description until issue #165. On an idea's own page the word is its text."""
    return status != PAGE and re.fullmatch(r"(points?|pts):?", (text or "").strip(), re.IGNORECASE) is not None


def keep_text(row: dict, text: str, status: str = "") -> None:
    """Put a newly read idea text into the row (issue #118). An empty text changes nothing, a text from a
    list never replaces a whole one, nor a cut-off text a full one, and the same words without their line breaks
    don't replace the text that has them.
    Without a status, a text that ends in "..." is taken as cut off, as in extension/extract.js."""
    text = (text or "").strip()
    old, was = row.get("text") or "", row.get("text_status") or ""
    status = status if status in (PAGE, FULL, LIST, CUT_OFF) else CUT_OFF if text.endswith(("...", "\u2026")) else FULL
    if not text or only_label(text, status):
        return
    if only_label(old, was):
        old = ""
    if old and (whole_text(old, was) and not whole_text(text, status) or was in (FULL, LIST) and status == CUT_OFF
                or was in (FULL, LIST, PAGE) and status != PAGE and old.split() == text.split()):
        return
    row["text"], row["text_status"] = text, status


def release_order(name: str) -> tuple[int, int]:
    """"Winter '24" -> (24, 0), so releases compare by date; (0, 0) for anything else."""
    m = re.fullmatch(r"(Winter|Spring|Summer) '(\d\d)", name or "")
    return (int(m[2]), ("Winter", "Spring", "Summer").index(m[1])) if m else (0, 0)


def keep_page(row: dict, new: dict) -> None:
    """Put what an idea's own page shows beside its text into the row (issue #152). An empty value changes nothing,
    and a page read earlier than the saved one is ignored. A list card (no `page_read`) can only bring the release, and
    over the one from the page only a later release, because the card may be from an old export."""
    read = new.get("page_read") or ""
    if read and read < (row.get("page_read") or ""):
        return
    old = row.get("release") if row.get("page_read") and not read else ""
    if new.get("release") and new["release"] != row.get("release") and (
            not old or release_order(new["release"]) > release_order(old)):
        row["release"], row["release_url"] = new["release"], ""  # the saved link was for the other release
    if not read:
        return
    for c in PAGE_COLUMNS:
        if new.get(c):
            row[c] = new[c]
    if to_int(new.get("votes") or "") != "" and not new.get("votes_estimated"):
        row["votes"], row["votes_estimated"] = str(to_int(new["votes"])), ""


def preview(text: str) -> str:
    """The text as the list page shows it: one line, 200 characters and "..." when it is longer."""
    line = " ".join((text or "").split())
    return line if len(line) <= LIST_CHARS else line[:200] + "..."


def merge_rows(rows: list[dict], exported: list[dict]) -> tuple[list[dict], int, int]:
    """CSV rows plus one export's rows: (rows, added, updated). One row per idea. A real vote count is never
    replaced by an estimate, only by the count on the idea's own page (keep_page()); a new row, or one whose votes
    were an estimate, gets points / 10 and votes_estimated = yes.
    Points, status, sub-status and category follow the export, the newer reading; an empty cell changes nothing.
    keep_text() decides on the text."""
    merged = [dict(r) for r in rows]
    by_key = {idea_key(r.get("url", "")): r for r in merged}
    added = updated = 0
    for new in exported:
        row = by_key.get(idea_key(new["url"]))
        if row is None:
            row = {"url": new["url"], "title": new["title"], "posted_date": new["posted_date"]}
            by_key[idea_key(new["url"])] = row
            merged.append(row)
            added += 1
        else:
            updated += 1
        for c in ("points", "status", "substatus", "category"):
            if new[c]:
                row[c] = new[c]
        # `snippet` is the name in browser pulls saved before issue #118.
        keep_text(row, new.get("text") or new.get("snippet") or "", new.get("text_status") or "")
        keep_page(row, new)
        if not row.get("posted_date"):
            row["posted_date"] = new["posted_date"]
        points = to_int(row.get("points", ""))
        if points != "" and (not row.get("votes") or row.get("votes_estimated")):
            row["votes"], row["votes_estimated"] = str(points // 10), "yes"
    return merged, added, updated


def merge_exports(csv_path: Path, files: list[Path]) -> int:
    """`--merge`: write the exports into the list, most points first. Every file is read before anything is
    written, and the list is replaced in one step, so a bad file leaves it as it was."""
    with list_lock(csv_path):
        rows = read_rows(csv_path) if csv_path.exists() else []
        for path in files:
            try:
                exported = read_export(path)
            except (ValueError, OSError, csv.Error) as e:
                raise SystemExit(f"{path}: {e}. Nothing was written.")
            rows, added, updated = merge_rows(rows, exported)
            print(f"{path.name}: {len(exported)} ideas, {added} new, {updated} already there")
        save_rows(csv_path, rows)
        print(f"{csv_path.name}: {len(rows)} of about {POOL_SIZE} ideas")
    return len(rows)


def save_rows(path: Path, rows: list[dict]) -> None:
    """Replace the list with `rows`, most points first, in one step."""
    rows.sort(key=lambda r: (-(to_int(r.get("points", "")) or 0), r.get("url", "")))
    if path.suffix == idea_db.SUFFIX:
        idea_db.write(path, rows, LIST_COLUMNS)
        return
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, LIST_COLUMNS, restval="", extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, path)


def save_idea(path: Path, url: str, card: dict) -> None:
    """Put the text of one idea's own page into the list, at once, with its votes, Salesforce's reply, the release and
    the idea it was merged into (issue #152). An idea whose page holds no text is done too: there is nothing more to
    read. Points and status stay as the list gave them, because the review compares those from one reading of the list
    to the next."""
    def edit(row):
        keep_text(row, card["text"], PAGE)
        if not card["text"] and (not row.get("text") or only_label(row["text"], row.get("text_status") or "")):
            row["text"], row["text_status"] = "", PAGE
        keep_page(row, {**card, "page_read": card.get("page_read") or f"{datetime.now():%Y-%m-%d}"})
        return row

    with list_lock(path):
        if path.suffix == idea_db.SUFFIX:
            idea_db.upgrade(path, LIST_COLUMNS)  # the page is not opened again, so no value may be dropped here
            idea_db.change(path, url, edit)
        else:
            save_rows(path, [edit(r) if r["url"] == url else r for r in read_rows(path)])


NOT_FOUND = "{} not found; make it by hand (see README)."


def not_found(rel: str) -> str:
    """The header sentence when the CSV is missing: search skips the source, and `ppf.py doctor` prints it."""
    return "ideaexchange skipped: " + NOT_FOUND.format(rel)


def _skip(options: dict, why: str) -> list[dict]:
    log.warning("%s", why)
    if options.get("notes") is not None:
        options["notes"].append(why)
    return []


def to_int(value: str) -> int | str:
    """'1,234' -> 1234. Empty or non-numeric -> '' (never guess)."""
    s = (value or "").strip().replace(",", "")
    if not s:
        return ""
    try:
        return int(float(s))
    except ValueError:
        return ""


ESTIMATED_NOTE = "votes estimated (points / 10)"


def row_to_record(row: dict[str, str], fetched_at: str, line_no: int) -> dict:
    votes = to_int(row.get("votes", ""))
    points = to_int(row.get("points", ""))
    if votes == "" and points != "":
        votes = points // 10
        log.info("line %d: votes empty, derived %d votes from %d points", line_no, votes, points)
    body = ""
    if points != "":
        body = f"points: {points}"
    substatus = (row.get("substatus") or "").strip()
    if substatus:
        # Shown under the row (ppf.py prints the body as the snippet); the weight comes from `status` only.
        body = f"{body}; sub-status: {substatus}" if body else f"sub-status: {substatus}"
    if row.get("text"):
        # Early in the body, because ppf.py prints its first 160 characters (search.snippet_chars).
        text = f"text: {text_label(row['text'], row.get('text_status') or '')}"
        body = f"{body}; {text}" if body else text
    category = (row.get("category") or "").strip()
    if category:
        body = f"{body}; category: {category}" if body else f"category: {category}"
    if (row.get("votes_estimated") or "").strip():
        body = f"{body}; {ESTIMATED_NOTE}" if body else ESTIMATED_NOTE
    return make_record(
        source=SOURCE,
        url=(row.get("url") or "").strip(),
        title=(row.get("title") or "").strip(),
        body=body,
        score=votes,
        comments=to_int(row.get("comments", "")),
        views="",  # IdeaExchange does not show view counts
        created_at=(row.get("posted_date") or "").strip(),
        last_activity="",  # not in the CSV; do not guess
        status=(row.get("status") or "").strip(),
        fetched_at=fetched_at,
    )


def read_csv(csv_path: Path) -> list[dict]:
    """Every valid row of the CSV as a record, highest votes first. Raises ValueError when a required
    column is missing; a bad row is logged and skipped."""
    return to_records(read_rows(csv_path), csv_path.name)


def read_rows(path: Path) -> list[dict]:
    """The list's rows as they are written. Raises ValueError when a required column is missing."""
    if path.suffix == idea_db.SUFFIX:
        return idea_db.read(path)
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"{path.name} is missing columns: {missing}. Expected: {REQUIRED_COLUMNS}")
        return list(reader)


def to_records(rows: list[dict], name: str) -> list[dict]:
    fetched_at = now_iso()
    records = []
    bad = 0
    for line_no, row in enumerate(rows, start=2):
        rec = row_to_record(row, fetched_at, line_no)
        problems = validate_record(rec)
        if problems:
            bad += 1
            log.warning("line %d skipped: %s", line_no, problems)
            continue
        records.append(rec)
    if bad:
        log.info("%s: %d rows skipped", name, bad)
    records.sort(key=lambda r: (-(r["score"] if r["score"] != "" else -1), r["url"]))
    return records


def import_csv(csv_path: Path, out_path: str) -> int:
    """Sweep mode: write the CSV's records to data/raw/ideaexchange.jsonl for merge_and_score.py."""
    try:
        records = read_csv(csv_path)
    except ValueError as e:
        raise SystemExit(str(e))
    n = write_jsonl(out_path, records)
    log.info("wrote %d records to %s", n, out_path)
    return n


def main(argv: list[str]) -> int:
    setup_logging()
    cfg = load_config()
    ie = cfg["ideaexchange"]
    raw_dir = cfg["paths"]["raw_dir"]
    if "--merge" in argv:
        files = [Path(a) for a in argv if a != "--merge"] or export_files(cfg)
        if not files:
            print(f"No new {EXPORT_GLOB} in {ie.get('exports_dir')}.")
            return 1
        target = local_path(cfg) or ROOT / ie["csv_path"]
        try:
            move_old_list(cfg)
            with list_lock(target):
                if not target.exists() and target != ROOT / ie["csv_path"]:
                    # First merge: start from the committed starter rows, so their real vote counts are kept.
                    save_rows(target, read_rows(ROOT / ie["csv_path"]))
            merge_exports(target, files)
        except sqlite3.Error as e:
            raise SystemExit(f"Could not read or write {target} ({e}). Nothing was changed. If it says the file is not a "
                             f"database or is malformed, restore your own copy of it, or move it away and merge again.")
        return 0
    if "--sample" in argv:
        log.warning("SAMPLE MODE: importing made-up rows to a file that merge_and_score.py never reads")
        csv_path = ROOT / ie["sample_csv_path"]
        out = f"{raw_dir}/ideaexchange_SAMPLE.jsonl"
    else:
        csv_path = ROOT / ie["csv_path"]
        out = f"{raw_dir}/ideaexchange.jsonl"
    if not csv_path.exists():
        print(f"No CSV at {csv_path}.")
        print(f"Create it with columns: {', '.join(REQUIRED_COLUMNS)}")
        print("Or try the importer on the sample:  python import_ideaexchange.py --sample")
        return 1
    import_csv(csv_path, out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
