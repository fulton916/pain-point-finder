# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""GitHub repositories source, via the REST search API, stars as the score (issue #62).

One way in:
    search(session, cfg, query, since)   one question across all of GitHub, returns records
                                         (used by ppf.py search). No sweep mode.

Named lookup (issue #96): with --repos owner/name,... the word search is not run. Each named repository is
fetched with GET https://api.github.com/repos/{owner}/{name} (the core budget, 5,000 requests/hour with a
token, 60 without, checked live 2026-12-17), one request each, `github_repos.lookup_delay_seconds` (0.5)
apart, and becomes the same record as a search hit. The asker chose these repositories, so none is dropped
for the window, for being a fork or for a long description; an old one is marked `stale` by the scoring as
usual. A name GitHub answers 404 for, or one that is not owner/name, gets one header note and the others
still come back.

The issues source (`gh`) cannot see the free tools, skill packs and curated lists people actually use:
those are repositories, and their stars are the signal. Each page is one
GET https://api.github.com/search/repositories?q=<words> pushed:>=<since>&sort=stars&order=desc&per_page=100,
up to `github_repos.max_pages` (1) pages.

What the default search matches, checked live 2026-12-05: the repository's name, description and topics,
not its README ("design skill claude" found 6,492 repositories, 6,654 with in:name,description,topics and
389,471 once readme was added). Forks are left out unless the query says fork:true (39,341 with it).

Record: title = owner/name, url = html_url, body = the description plus "Language: X. Topics: a, b." when
GitHub gives them, score = stargazers_count, comments empty (open issues are not comments), views empty,
created_at = created_at, last_activity = pushed_at, status = `archived` for an archived repository, else
empty (scoring.status_weights has Archived: 0.25, matched ignoring case).

Keyword stuffing (issue #85): a repository whose raw description is longer than
`github_repos.max_description_chars` (1000; 0 = off) is dropped before the body is cut, and each drop is
logged with its name and length. Measured 2026-12-06 over 600 rows: real descriptions run 0 to 532
characters, the stuffed repositories that matched unrelated questions 63,267 to 64,827.

Token: the same GITHUB_TOKEN as `gh`. Without one the source runs unauthenticated (10 searches a minute
instead of 30) and says so in the header, with the sentence collect_gh logs. Repository search shares
GitHub's search budget with `gh`, so one question costs one request by default.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone

import requests

import collect_gh
from common import RateLimited, env, get_json, log, make_record, now_iso, validate_record

SOURCE = "github_repos"
# What a row from this source is evidence of (issue #67): one of common.KINDS.
KIND = "adoption"
DEFAULT_ENDPOINT = "https://api.github.com/search/repositories"
DEFAULT_LOOKUP_ENDPOINT = "https://api.github.com/repos"
# GitHub owner and repository names: letters, digits, '.', '-' and '_'. Anything else (a space, a second '/')
# is refused before a request, so a typo never builds another API path.
REPO_NAME = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
# The named lookup uses the core budget, not the search one, so its no-token sentence names that figure
# (checked live 2026-12-17 at api.github.com/rate_limit: core limit 60 without a token).
NO_TOKEN_LOOKUP = "GITHUB_TOKEN is empty: running unauthenticated (60 requests/hour)"
MAX_QUERY_CHARS = 256
# Printed with every result that includes this source (ppf.py: header and meta.attribution).
ATTRIBUTION = ("GitHub repositories (gr): stars count people who starred a repository, evidence of interest "
               "or use, not of a problem.")


def max_description_chars(cfg: dict) -> int:
    """github_repos.max_description_chars (issue #85): 1000 when unset or blank, 0 turns the rule off.
    Raises ValueError, naming the key, for a value that is not a whole number."""
    value = (cfg.get("github_repos") or {}).get("max_description_chars")
    if value is None:
        return 1000
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f"config.yaml github_repos.max_description_chars must be a whole number "
                         f"(0 turns the rule off), not {value!r}") from None


def window_start(since: datetime) -> str:
    """The window's first day as GitHub reads it: a UTC date (a naive datetime is taken as UTC)."""
    if since.tzinfo is not None:
        since = since.astimezone(timezone.utc)
    return since.date().isoformat()


def build_search_query(query: str, since: datetime | None) -> str:
    """The question's words (GitHub matches them in name, description and topics) plus pushed:>=<since>.
    Raises when over GitHub's 256-character limit."""
    words = " ".join(query.replace('"', " ").split())
    if not words:
        raise ValueError("github_repos: the question has no words")
    q = words
    if since is not None:
        q += f" pushed:>={window_start(since)}"
    if len(q) > MAX_QUERY_CHARS:
        raise ValueError(f"GitHub repository query is {len(q)} characters, limit is {MAX_QUERY_CHARS}. "
                         "Shorten the question.")
    return q


def headers() -> dict[str, str]:
    h = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": collect_gh.API_VERSION}
    token = env("GITHUB_TOKEN")
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def fetch_items(session: requests.Session, cfg: dict, q: str, label: str) -> list[dict]:
    gr = cfg.get("github_repos") or {}
    endpoint = gr.get("endpoint", DEFAULT_ENDPOINT)
    max_pages = int(gr.get("max_pages", 1))
    per_page = int(gr.get("per_page", 100))
    items: list[dict] = []
    data: dict = {}
    for page in range(1, max_pages + 1):
        params = {"q": q, "sort": "stars", "order": "desc", "per_page": per_page, "page": page}
        data, _ = get_json(session, endpoint, params=params, headers=headers())
        page_items = [i for i in (data.get("items") or []) if isinstance(i, dict)]
        items.extend(page_items)
        total = data.get("total_count", 0)
        log.info("github_repos %s page %d: %d repositories (total reported %s)", label, page, len(page_items), total)
        if not page_items or len(items) >= (total or 0):
            break
        if page < max_pages:
            time.sleep(float(gr.get("delay_seconds", 2.5)))
    if data.get("incomplete_results"):
        log.warning("github_repos %s: incomplete results reported (search timed out server side)", label)
    return items


def describe(item: dict, body_max_chars: int) -> str:
    """The description, then the language and topics when GitHub gives them. Nothing is guessed."""
    facts = []
    if item.get("language"):
        facts.append(f"Language: {item['language']}.")
    topics = [str(t) for t in (item.get("topics") or []) if t]
    if topics:
        facts.append(f"Topics: {', '.join(topics)}.")
    desc = " ".join(str(item.get("description") or "").split())
    parts = [p for p in (desc, " ".join(facts)) if p]
    # " · " keeps a description without a closing period apart from the facts after it.
    return " · ".join(parts)[:body_max_chars]


def to_record(item: dict, fetched_at: str, body_max_chars: int) -> dict:
    return make_record(
        source=SOURCE,
        url=item.get("html_url") or "",
        title=item.get("full_name") or "",
        body=describe(item, body_max_chars),
        score=item.get("stargazers_count"),
        comments="",  # open issues are not comments
        views="",     # GitHub shows traffic only to a repository's owners
        created_at=item.get("created_at") or "",
        last_activity=item.get("pushed_at") or "",
        status="archived" if item.get("archived") else "",
        fetched_at=fetched_at,
    )


def too_long(item: dict, max_description_chars: int) -> int:
    """The raw description's length when it is over max_description_chars (keyword stuffing, issue #85),
    else 0. 0 as the limit turns the rule off; a missing or null description is never too long."""
    if max_description_chars <= 0:
        return 0
    length = len(str(item.get("description") or ""))
    return length if length > max_description_chars else 0


def items_to_records(items: list[dict], fetched_at: str, body_max_chars: int, keep_forks: bool = False,
                     max_description_chars: int = 0) -> list[dict]:
    """Drop forks unless keep_forks (a safety net: the search leaves them out already unless the question says
    fork:true or fork:only), drop repositories whose raw description is over max_description_chars (0 = off;
    read before the body is cut at body_max_chars, which hides the real length), validate, dedupe by URL,
    most stars first."""
    records = []
    bad = 0
    stuffed = 0
    for item in items:
        if item.get("fork") and not keep_forks:
            continue
        length = too_long(item, max_description_chars)
        if length:
            stuffed += 1
            log.info("github_repos: dropped %s, description is %d characters (over %d)",
                     item.get("full_name") or item.get("html_url") or "?", length, max_description_chars)
            continue
        rec = to_record(item, fetched_at, body_max_chars)
        problems = validate_record(rec)
        if problems:
            bad += 1
            log.warning("skipping invalid record %s: %s", rec.get("url"), problems)
            continue
        records.append(rec)
    if bad:
        log.warning("github_repos: %d invalid items skipped", bad)
    if stuffed:
        log.info("github_repos: %d repositories dropped for a description over %d characters",
                 stuffed, max_description_chars)
    by_url = {r["url"]: r for r in records}
    return sorted(by_url.values(), key=lambda r: (-(r["score"] or 0), r["url"]))


def fetch_one(session: requests.Session, url: str) -> dict:
    """One repository by name. get_json gets a single try, so a rate limit raises RateLimited at once instead
    of sleeping until X-RateLimit-Reset (up to an hour on the 60-an-hour unauthenticated budget); a server
    error or a dropped connection (RuntimeError) is tried once more after 2 seconds."""
    for attempt in (1, 2):
        try:
            item, _ = get_json(session, url, headers=headers(), max_tries=1)
            return item
        except RuntimeError:
            if attempt == 2:
                raise
            time.sleep(2)
    return {}


def lookup(session: requests.Session, cfg: dict, repos: list[str], notes: list[str] | None) -> list[dict]:
    """Issue #96: fetch each named repository (owner/name) directly, one GET /repos/{owner}/{name} each.
    A name that is not owner/name, or that GitHub answers 404 or another HTTP error for, adds one sentence
    to notes and is skipped. A rate limit, or no answer after a retry, stops the loop with one sentence
    naming the names not asked; the repositories found so far still come back. Repeats
    (ignoring case) are asked once. Returns the records, most stars first."""
    gr = cfg.get("github_repos") or {}
    endpoint = str(gr.get("lookup_endpoint", DEFAULT_LOOKUP_ENDPOINT)).rstrip("/")
    delay = float(gr.get("lookup_delay_seconds", 0.5))
    body_max_chars = int(gr.get("body_max_chars", 500))
    fetched_at = now_iso()
    records: list[dict] = []
    seen: set[str] = set()
    asked = 0
    for i, raw in enumerate(repos):
        name = str(raw).strip().strip("/")
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        if not REPO_NAME.match(name):
            log.warning("github_repos: %r is not owner/name", name)
            if notes is not None:
                notes.append(f"github_repos: {name} is not owner/name.")
            continue
        if asked:
            time.sleep(delay)
        asked += 1
        try:
            item = fetch_one(session, f"{endpoint}/{name}")
        except requests.HTTPError as e:
            status = e.response.status_code if e.response is not None else "?"
            sentence = f"github_repos: {name} not found." if status == 404 else f"github_repos: {name} failed (HTTP {status})."
            log.warning("%s", sentence)
            if notes is not None:
                notes.append(sentence)
            continue
        except (RateLimited, RuntimeError) as e:
            # The budget is spent (or GitHub is down): asking the rest would fail the same way, so stop and
            # keep what came back. The note names what was not asked and keeps the answer out of the cache.
            left = [str(n).strip() for n in repos[i + 1:] if str(n).strip()]
            sentence = (f"github_repos: stopped at {name} ({'rate limit' if isinstance(e, RateLimited) else 'no answer'})"
                        + (f", {len(left)} more not asked: {', '.join(left)}." if left else "."))
            log.warning("%s", sentence)
            if notes is not None:
                notes.append(sentence)
            break
        if not isinstance(item, dict):
            continue
        rec = to_record(item, fetched_at, body_max_chars)
        problems = validate_record(rec)
        if problems:
            log.warning("skipping invalid record %s: %s", rec.get("url"), problems)
            continue
        records.append(rec)
    log.info("github_repos lookup: %d of %d named repositories found", len(records), len(seen))
    by_url = {r["url"]: r for r in records}
    return sorted(by_url.values(), key=lambda r: (-(r["score"] or 0), r["url"]))


def search(session: requests.Session, cfg: dict, query: str, since: datetime, **options) -> list[dict]:
    """One question in, validated records out. Options: repos (list of owner/name, from --repos): when it
    is not empty, those repositories are looked up by name (lookup()) instead of running the word search
    (issue #96). notes (list[str]): when GITHUB_TOKEN is empty, the sentence saying the source ran
    unauthenticated is appended, so ppf.py prints it in the header; a named repository that is missing adds
    its own sentence. A note also keeps the answer out of the 24-hour cache (the cache does not keep notes),
    so every unauthenticated search fetches again and its header always says so. Other options belong to
    other sources."""
    gr = cfg.get("github_repos") or {}
    named = [r for r in (options.get("repos") or []) if str(r).strip()]
    if named:
        if not env("GITHUB_TOKEN"):
            log.warning("github_repos: %s", NO_TOKEN_LOOKUP)
            if options.get("notes") is not None:
                options["notes"].append(NO_TOKEN_LOOKUP + ".")
        return lookup(session, cfg, named, options.get("notes"))
    if not env("GITHUB_TOKEN"):
        log.warning("github_repos: %s", collect_gh.NO_TOKEN)
        if options.get("notes") is not None:
            options["notes"].append(collect_gh.NO_TOKEN + ".")
    q = build_search_query(query, since)
    items = fetch_items(session, cfg, q, repr(query))
    keep_forks = any(t in q.lower() for t in ("fork:true", "fork:only"))
    records = items_to_records(items, now_iso(), int(gr.get("body_max_chars", 500)), keep_forks,
                               max_description_chars(cfg))
    if since is not None:
        # A safety net: the query already says pushed:>=, so GitHub should never send an older repository.
        floor = window_start(since)
        records = [r for r in records if not r["last_activity"] or r["last_activity"][:10] >= floor]
    log.info("github_repos %r: %d records (since %s)", query, len(records), window_start(since) if since else "any date")
    return records
