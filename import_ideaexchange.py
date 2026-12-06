# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Import a hand-made IdeaExchange CSV into the common record format.

We do not scrape IdeaExchange. You make data/ideaexchange.csv yourself with these columns:

    title, url, points, votes, status, posted_date, comments, substatus

1 vote = 10 points on IdeaExchange. `votes` is the score. If a row has points but no votes,
votes is derived as points / 10 and the row is logged, so nothing is silently guessed.
`substatus` is optional (issue #31): the site's second status line (Partial, Not Planned, Complete,
Building, Submitted, Never, On Roadmap, Beta Testing). It goes into the body so it prints under the
row; only the main `status` drives scoring.status_weights.

Search mode (`ppf.py search --sources ie`) reads the CSV directly on every search (issue #47).
This importer writes data/raw/ideaexchange.jsonl for sweep mode, which `ppf.py sweep` runs for you.

Run:            python import_ideaexchange.py
Test with the made-up sample (writes a separate file that is never ranked):
                python import_ideaexchange.py --sample
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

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
OPTIONAL_COLUMNS = ["substatus"]
# Printed in the search header (issue #31): the CSV has a posted date only (2006 to 2016 for the
# current rows), and voting on an open idea goes on for years, so the --since window is not applied.
NOT_DATE_FILTERED = "IdeaExchange rows are not date-filtered (the CSV has posted dates only)."


def search(session, cfg: dict, query: str, since, **options) -> list[dict]:
    """Local search over the hand-made CSV (cfg ideaexchange.csv_path, data/ideaexchange.csv): every query
    word must appear in the title. No network.

    The CSV is read on every search (issue #47), not the gitignored data/raw/ideaexchange.jsonl: that file
    only existed after someone ran this importer, so `ie` was broken in every fresh clone or worktree. The
    CSV holds 30 rows, so reading it costs nothing, and an edit to it shows up on the next search.

    `since` is ignored (issue #31, option a): the CSV holds the posted date only, and an idea posted
    in 2007 may still be gathering votes, so a date window would hide every row. The header says so
    through the `info` option (list[str]), the same hook collect_reddit.py uses.

    A query word equal to the config `topic` (Salesforce) is skipped: every idea in the CSV is about
    the topic, and its titles never repeat the word, so "salesforce reports" means "reports" here."""
    all_records, why = load(cfg)
    if why:
        # Part of the answer is missing, so the header says so (`notes`, like a missing YouTube key)
        # and ppf.py does not cache the empty result.
        return _skip(options, why)
    if options.get("info") is not None:
        options["info"].append(NOT_DATE_FILTERED)
    topic = str(cfg.get("topic") or "").strip().lower()
    words = [w for w in query.lower().split() if w and w != topic]
    if topic and len(words) < len(query.split()):
        log.info("ideaexchange: skipped the topic word %r (every idea in the CSV is about it)", topic)
    records = [r for r in all_records if all(w in (r.get("title") or "").lower() for w in words)]
    log.info("ideaexchange %r: %d records (local CSV)", query, len(records))
    return records


def load(cfg: dict) -> tuple[list[dict], str]:
    """Every valid record of the CSV and "", or [] and the sentence saying why the source is skipped
    (missing file, missing column, unreadable file). Used by search and by `ppf.py doctor`."""
    rel = (cfg.get("ideaexchange") or {}).get("csv_path") or "data/ideaexchange.csv"
    path = ROOT / rel  # an absolute csv_path (tests) replaces ROOT
    if not path.exists():
        return [], not_found(rel)
    try:
        return read_csv(path), ""
    except ValueError as e:  # a required column is missing
        return [], f"ideaexchange skipped: {e}"
    except (OSError, csv.Error) as e:
        # A hand-edited file: open in Excel (locked on Windows) or damaged. The other sources still answer.
        return [], f"ideaexchange skipped: could not read {rel} ({type(e).__name__}: {e})."


def not_found(rel: str) -> str:
    """The header sentence when the CSV is missing: search skips the source, and `ppf.py doctor` prints it."""
    return f"ideaexchange skipped: {rel} not found; make it by hand (see README)."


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
    fetched_at = now_iso()
    records = []
    bad = 0
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"{csv_path.name} is missing columns: {missing}. Expected: {REQUIRED_COLUMNS}")
        for line_no, row in enumerate(reader, start=2):
            rec = row_to_record(row, fetched_at, line_no)
            problems = validate_record(rec)
            if problems:
                bad += 1
                log.warning("line %d skipped: %s", line_no, problems)
                continue
            records.append(rec)
    if bad:
        log.info("%s: %d rows skipped", csv_path.name, bad)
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
