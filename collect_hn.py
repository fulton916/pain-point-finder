# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Hacker News source, via the Algolia HN Search API. No API key needed.

Two ways in:
    search(session, cfg, query, since)   one question, returns records (used by ppf.py search)
    python collect_hn.py                 sweep mode: every config keyword, writes data/raw/hackernews.jsonl

Keeps stories with more than `more_than_points` points. When `title_only` is on (default), the
query must match the story title, not just its text. Verified 2026-11-24: the API's
restrictSearchableAttributes=title parameter works (180 hits for "salesforce" became 102, all
with the word in the title).

Docs: https://hn.algolia.com/api
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import requests

from common import (
    RateLimited,
    clean_html,
    get_json,
    load_config,
    log,
    make_record,
    now_iso,
    setup_logging,
    validate_record,
    write_jsonl,
)

SOURCE = "hackernews"
# What a row from this source is evidence of (issue #67): one of common.KINDS.
KIND = "discussion"


def hn_item_url(object_id: str) -> str:
    return f"https://news.ycombinator.com/item?id={object_id}"


# Fields the search-mode retry matches (issue #72): title and story text, not the url or author fields
# Algolia searches when nothing is restricted. Checked 2026-12-06: Algolia accepts the comma list.
TITLE_AND_TEXT = "title,story_text"


def build_params(cfg: dict, query: str, since_ts: int, page: int, title_only: bool, more_than_points: int | None = None,
                 attributes: str | None = None) -> dict:
    hn = cfg["hacker_news"]
    if more_than_points is None:
        more_than_points = hn["more_than_points"]
    params = {
        "query": query,
        "tags": hn["tags"],
        "numericFilters": f"points>{more_than_points},created_at_i>={since_ts}",
        "hitsPerPage": hn["hits_per_page"],
        "page": page,
    }
    if title_only:
        params["restrictSearchableAttributes"] = "title"
    elif attributes:
        params["restrictSearchableAttributes"] = attributes
    return params


def fetch_hits(session: requests.Session, cfg: dict, query: str, since_ts: int, title_only: bool,
               more_than_points: int | None = None, attributes: str | None = None) -> list[dict]:
    """Return all raw hits for one query, walking every page."""
    hn = cfg["hacker_news"]
    hits: list[dict] = []
    page = 0
    while True:
        params = build_params(cfg, query, since_ts, page, title_only, more_than_points, attributes)
        data, _ = get_json(session, hn["endpoint"], params=params)
        page_hits = data.get("hits", [])
        hits.extend(page_hits)
        nb_pages = data.get("nbPages", 0)
        log.info("hackernews %r page %d/%d: %d hits", query, page + 1, nb_pages, len(page_hits))
        page += 1
        if page >= nb_pages or not page_hits:
            break
        time.sleep(hn["delay_seconds"])
    return hits


def to_record(hit: dict, fetched_at: str) -> dict:
    object_id = str(hit.get("objectID", ""))
    # The record URL is the HN discussion page. The external link (if any) goes in the body
    # so nothing is lost, and the HN page is where the votes and comments live.
    external = hit.get("url") or ""
    text = clean_html(hit.get("story_text") or "")
    body_parts = [p for p in (external, text) if p]
    return make_record(
        source=SOURCE,
        url=hn_item_url(object_id),
        title=hit.get("title") or "",
        body="\n\n".join(body_parts),
        score=hit.get("points"),
        comments=hit.get("num_comments"),
        views="",  # HN does not publish view counts
        created_at=hit.get("created_at") or "",
        last_activity="",  # not provided by the search API; do not guess
        status="",  # HN stories have no status
        fetched_at=fetched_at,
    )


def hits_to_records(hits: list[dict], fetched_at: str) -> list[dict]:
    """Dedupe by story id, validate, sort best first."""
    by_id: dict[str, dict] = {}
    no_id = 0
    for hit in hits:
        object_id = hit.get("objectID")
        if not object_id:
            no_id += 1  # no id means no URL; never guess one
            continue
        by_id.setdefault(str(object_id), hit)
    if no_id:
        log.warning("hackernews: %d hits without objectID skipped", no_id)
    records = []
    bad = 0
    for hit in by_id.values():
        rec = to_record(hit, fetched_at)
        problems = validate_record(rec)
        if problems:
            bad += 1
            log.warning("skipping invalid record %s: %s", rec.get("url"), problems)
            continue
        records.append(rec)
    records.sort(key=lambda r: (-(r["score"] or 0), r["url"]))
    if bad:
        log.warning("hackernews: %d invalid hits skipped", bad)
    return records


def search(session: requests.Session, cfg: dict, query: str, since: datetime, **options) -> list[dict]:
    """One question in, validated records out. Options: title_only (bool, default from config), info (a list
    the header sentence about a retry is added to).

    Issue #72: when the default title-only search finds no story, ask once more with title and story text
    at the same floor (search_more_than_points). No retry when the first search found stories, or when
    --title-only or --no-title-only was given (title_only not None)."""
    hn = cfg["hacker_news"]
    title_only = options.get("title_only")
    from_default = title_only is None
    if title_only is None:
        title_only = bool(hn.get("title_only", True))
    # A single question deserves a lower bar than the topic sweep: config search_more_than_points.
    more_than = int(hn.get("search_more_than_points", hn["more_than_points"]))
    since_ts = int(since.timestamp())
    hits = fetch_hits(session, cfg, query, since_ts, title_only, more_than)
    records = hits_to_records(hits, now_iso())
    log.info("hackernews %r: %d records (title_only=%s, points>%d, since %s)", query, len(records), title_only, more_than, since.date())
    if not records and title_only and from_default:
        time.sleep(hn["delay_seconds"])
        try:
            hits = fetch_hits(session, cfg, query, since_ts, False, more_than, TITLE_AND_TEXT)
        except (requests.RequestException, RateLimited, RuntimeError) as e:
            # The first answer (no titles) stands; the retry's failure is said, and the answer is not cached.
            log.warning("hackernews %r: title and text retry failed: %s", query, e)
            notes = options.get("notes")
            if notes is not None:
                notes.append(f"hackernews found 0 titles; the title and text retry failed ({e}).")
            return records
        records = hits_to_records(hits, now_iso())
        log.info("hackernews %r retry: %d records (title and text, points>%d)", query, len(records), more_than)
        info = options.get("info")
        if info is not None:
            info.append(f"hackernews found 0 titles; searched title and text (points > {more_than}) and found {len(records)}.")
        no_cache = options.get("no_cache")
        if no_cache is not None:
            # The cache keeps records, not this sentence, so a cached answer would hide that the rows are looser.
            no_cache.append("title and text retry")
    return records


def main() -> None:
    setup_logging()
    cfg = load_config()
    hn = cfg["hacker_news"]
    since = datetime.now(timezone.utc) - timedelta(days=30.4375 * cfg["months_back"])
    queries = cfg["keywords"]

    session = requests.Session()
    fetched_at = now_iso()
    title_only = bool(hn.get("title_only", True))
    by_url: dict[str, dict] = {}
    for q in queries:
        # Sweep mode uses the topic bar (more_than_points), not the per-question one.
        hits = fetch_hits(session, cfg, q, int(since.timestamp()), title_only)
        for rec in hits_to_records(hits, fetched_at):
            by_url.setdefault(rec["url"], rec)
        time.sleep(hn["delay_seconds"])
    records = sorted(by_url.values(), key=lambda r: (-(r["score"] or 0), r["url"]))

    out = f"{cfg['paths']['raw_dir']}/hackernews.jsonl"
    n = write_jsonl(out, records)
    log.info("wrote %d records to %s (%d queries, since %s)", n, out, len(queries), since.date())


if __name__ == "__main__":
    main()
