# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""`python ppf.py doctor`: which sources work right now (issue #59).

For each source, the cheapest request that proves its key and its endpoint answer, all sources at once
(one thread each, as search does). One line per source:

    source | status | checked | detail | ms

status is OK, FAIL (the key or the endpoint does not work: a search would fail there) or SKIP (a key a
source needs is missing, so a search skips it with the same sentence printed here). A key value is never
printed: every line goes through common.redact. Nothing is written to the evidence store or the cache.

What each check costs, against the limits in docs/sources.md:
  hn  one Algolia search, one hit             (10,000 requests/hour)
  gh  GET /rate_limit                          (free: GitHub does not count it)
  gd  GET /rate_limit, the graphql budget      (free; GitHub Discussions needs the token)
  gr  GET /rate_limit, as gh                   (free; repository search shares gh's search budget)
  se  the --check-key request, one question    (1 of 10,000 a day, 300 without a key)
  ie  reads data/ideaexchange.csv              (no network)
  rd  one archive listing, no keyword, 1 post  (a keyword search can be refused for cost, issue #45)
  bs  one searchPosts call, 1 post; the fallback host only when the first refuses
  yt  the --check-key request, videos.list     (1 quota unit, not a search.list call)
  as  one iTunes Search API call, 1 app        (about 20 calls a minute)
Every request gets one try and a short timeout, so a run ends in well under 30 seconds.
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import urlsplit

import requests

import collect_appstore
import collect_bluesky
import collect_gh
import collect_gh_discussions
import collect_reddit
import collect_se
import collect_youtube
import import_ideaexchange
from common import RateLimited, env, get_json, now_iso, redact

OK, FAIL, SKIP = "OK", "FAIL", "SKIP"
# Seconds to wait for one answer. Bluesky may need two requests, so a run stays under 30 seconds.
TIMEOUT = 10
COLUMNS = "source | status | checked | detail | ms"


class Skip(Exception):
    """A key the source needs is missing: a search skips the source with this same sentence."""


def _topic(cfg: dict) -> str:
    return str(cfg.get("topic") or "software").strip() or "software"


def _n(value) -> str:
    """12345 -> '12,345'; anything else unchanged."""
    return f"{value:,}" if isinstance(value, int) else str(value)


def check_hn(session: requests.Session, cfg: dict) -> str:
    hn = cfg["hacker_news"]
    data, _ = get_json(session, hn["endpoint"], params={"query": "", "tags": hn.get("tags", "story"), "hitsPerPage": 1},
                       max_tries=1, timeout=TIMEOUT)
    return f"{_n(data.get('nbHits'))} items indexed under tags={hn.get('tags', 'story')}"


def rate_limit_url(cfg: dict) -> str:
    """https://api.github.com/rate_limit: github.endpoint up to its /search/ part, so a GitHub Enterprise
    prefix (https://ghe.example.com/api/v3/search/issues) is kept."""
    endpoint = str(cfg["github"]["endpoint"])
    if "/search/" in endpoint:
        base = endpoint.split("/search/", 1)[0]
    else:
        parts = urlsplit(endpoint)
        base = f"{parts.scheme}://{parts.netloc}"
    return f"{base.rstrip('/')}/rate_limit"


def _github_budget(session: requests.Session, cfg: dict, resource: str) -> dict:
    data, _ = get_json(session, rate_limit_url(cfg), headers=collect_gh_discussions.headers(), max_tries=1,
                       timeout=TIMEOUT)
    return ((data or {}).get("resources") or {}).get(resource) or {}


def _reset(budget: dict) -> str:
    reset = budget.get("reset")
    if not isinstance(reset, (int, float)):
        return ""
    return f", resets {datetime.fromtimestamp(reset, timezone.utc).strftime('%H:%M')} UTC"


def check_gh(session: requests.Session, cfg: dict) -> str:
    search = _github_budget(session, cfg, "search")
    detail = (f"search budget {_n(search.get('remaining', '?'))}/{_n(search.get('limit', '?'))} left this minute"
              f"{_reset(search)}")
    if not env("GITHUB_TOKEN"):
        detail = f"{collect_gh.NO_TOKEN}; {detail}"
    else:
        detail = f"token accepted; {detail}"
    return detail


def check_gd(session: requests.Session, cfg: dict) -> str:
    if not env("GITHUB_TOKEN"):
        raise Skip(collect_gh_discussions.NO_TOKEN)
    graphql = _github_budget(session, cfg, "graphql")
    return (f"token accepted; GraphQL budget {_n(graphql.get('remaining', '?'))}/{_n(graphql.get('limit', '?'))} "
            f"points left this hour{_reset(graphql)}")


def check_se(session: requests.Session, cfg: dict) -> str:
    data = collect_se.probe(session, cfg, timeout=TIMEOUT)
    key = "key accepted" if env("STACKEXCHANGE_KEY") else collect_se.NO_KEY
    return f"{key}; daily quota {_n(data.get('quota_remaining'))}/{_n(data.get('quota_max'))} requests left"


def _ie_path(cfg: dict) -> str:
    local = import_ideaexchange.local_path(cfg)  # the full list, when it exists (issue #102)
    if local is not None and local.exists():
        return f"data/{local.name}" if local.parent.name == "data" else str(local)
    return (cfg.get("ideaexchange") or {}).get("csv_path") or "data/ideaexchange.csv"


def check_ie(session: requests.Session, cfg: dict) -> str:
    # The loader search uses: a missing or broken CSV makes search skip the source, so it is a SKIP here.
    records, why = import_ideaexchange.load(cfg)
    if why:
        raise Skip(why)
    if not records:
        raise Skip(f"ideaexchange: {_ie_path(cfg)} has no valid rows, so a search finds nothing there.")
    return import_ideaexchange.searched_line(cfg, len(records)).replace("IdeaExchange: searched", "can search")


def check_rd(session: requests.Session, cfg: dict) -> str:
    rd = cfg["reddit"]
    sub = str((rd.get("subreddits") or ["salesforce"])[0]).removeprefix("r/")
    params = collect_reddit.build_params(cfg, "", None, sub, 1)  # no words: a plain listing, never refused for cost
    data, resp = get_json(session, rd["endpoint"], params=params, max_tries=1, timeout=TIMEOUT)
    posts = collect_reddit._posts_of(data)
    try:
        newest = collect_reddit.epoch_iso(posts[0].get("created_utc"))[:10] if posts and isinstance(posts[0], dict) else ""
    except (TypeError, ValueError, OverflowError, OSError):
        newest = ""  # the archive answered; only the date of its newest post could not be read
    detail = f"r/{sub} newest archived post {newest}" if newest else f"r/{sub} answered with no posts"
    remaining = resp.headers.get("X-RateLimit-Remaining") if resp is not None else None
    if remaining:
        detail += f"; {remaining} requests left in the archive's window"
    return detail


def check_bs(session: requests.Session, cfg: dict) -> str:
    bs = cfg["bluesky"]
    params = dict(collect_bluesky.build_params(cfg, _topic(cfg), None), limit=1)
    endpoint = str(bs["endpoint"])
    fallback = str(bs.get("fallback_endpoint") or "")
    try:
        get_json(session, endpoint, params=params, max_tries=1, timeout=TIMEOUT)
        return f"{collect_bluesky.host_of(endpoint)} answered"
    except (RateLimited, RuntimeError) as e:  # what first_page falls back on; any other 4xx fails search too
        if not fallback:
            raise
        first = collect_bluesky.refusal(e)
    try:
        get_json(session, fallback, params=params, max_tries=1, timeout=TIMEOUT)
    except (RateLimited, RuntimeError, requests.HTTPError) as e:
        raise RuntimeError(f"{collect_bluesky.host_of(endpoint)} refused with {first}, "
                           f"{collect_bluesky.host_of(fallback)} with {collect_bluesky.refusal(e)}") from None
    return (f"fallback {collect_bluesky.host_of(fallback)} answered "
                     f"({collect_bluesky.host_of(endpoint)} refused with {first}; search does the same)")


def check_yt(session: requests.Session, cfg: dict) -> str:
    key = collect_youtube.api_key()
    if not key:
        raise Skip(collect_youtube.NO_KEY)
    collect_youtube.probe(session, cfg, key, timeout=TIMEOUT)
    return (f"key accepted; units left today are not reported by the API (allowance "
            f"{collect_youtube.DAILY_UNITS:,} units + {collect_youtube.DAILY_SEARCH_CALLS} search calls a day)")


def check_as(session: requests.Session, cfg: dict) -> str:
    a = cfg["appstore"]
    params = dict(collect_appstore.search_params(cfg, _topic(cfg)), limit=1)
    data, _ = get_json(session, str(a["search_endpoint"]), params=params, max_tries=1, timeout=TIMEOUT)
    apps = collect_appstore._apps_from(data, 1)
    found = f"found {apps[0]['name']!r}" if apps else "answered with no app"
    return found


# Keyed by the module's SOURCE name, so ppf.py can hand over its own SOURCES entries:
# (what the check sends, printed on OK and FAIL alike; the check, returning the detail).
CHECKS = {
    "hackernews": (lambda cfg: "Algolia search, 1 hit", check_hn),
    "github": (lambda cfg: "GitHub /rate_limit (free)", check_gh),
    "github_discussions": (lambda cfg: "GitHub /rate_limit (free), graphql budget", check_gd),
    "github_repos": (lambda cfg: "GitHub /rate_limit (free), search budget shared with gh", check_gh),
    "stackexchange": (lambda cfg: f"the --check-key request (1 question from {cfg['stackexchange']['site']})", check_se),
    "ideaexchange": (lambda cfg: f"reads {_ie_path(cfg)} (no network)", check_ie),
    "reddit": (lambda cfg: "Arctic Shift listing, no keyword, 1 post", check_rd),
    "bluesky": (lambda cfg: "searchPosts, 1 post", check_bs),
    "youtube": (lambda cfg: "the --check-key request (videos.list, 1 quota unit)", check_yt),
    "appstore": (lambda cfg: f"iTunes Search API, 1 app for {_topic(cfg)!r}", check_as),
}


def reason(e: BaseException, short: str = "") -> str:
    """A plain, one-line reason for a failed check, with a pointer when it is the key's fault. Never the
    URL (get_json leaves it out of HTTPError for this reason) and never a key (redacted)."""
    if isinstance(e, requests.HTTPError) and getattr(e, "response", None) is not None:
        resp = e.response
        msg = ""
        try:
            body = resp.json()
            if isinstance(body, dict):
                msg = str(body.get("message") or body.get("error") or "")
        except ValueError:
            pass
        text = f"HTTP {resp.status_code} {getattr(resp, 'reason', '') or ''}".rstrip() + (f": {msg}" if msg else "")
        status = resp.status_code
    elif isinstance(e, RateLimited):
        text = f"refused or rate limited ({collect_bluesky.refusal(e)}); wait a minute and run doctor again"
        status = None
    else:
        text = str(e) or type(e).__name__
        status = None
    text = " ".join(text.split())
    if short in ("gh", "gd", "gr") and status == 401:
        text += " (GITHUB_TOKEN in .env is wrong or expired)"
    elif short == "se" and "bad_parameter" in text:
        text += " (STACKEXCHANGE_KEY in .env is wrong)"
    elif short == "yt" and any(k in text for k in ("keyInvalid", "API key not valid", "accessNotConfigured",
                                                   "has not been used", "is disabled")):
        text += (" (YOUTUBE_API_KEY in .env is wrong, or YouTube Data API v3 is not enabled for its project; "
                 "python collect_youtube.py --check-key says more)")
    return redact(text)[:400]


def run_check(short: str, name: str, cfg: dict, session: requests.Session | None = None) -> dict:
    """One worker: one source's check, timed. Never raises: a failure becomes a FAIL line."""
    start = time.perf_counter()
    checked = ""
    try:
        if name not in CHECKS:
            raise RuntimeError(f"no doctor check for source {name!r}")
        what, check = CHECKS[name]
        checked = what(cfg)
        detail = check(session or requests.Session(), cfg)
        status = OK
    except Skip as e:
        status, detail = SKIP, str(e)
    except Exception as e:  # a doctor reports every failure as a line, whatever its type
        status, detail = FAIL, reason(e, short)
    ms = int(round((time.perf_counter() - start) * 1000))
    return {"source": short, "name": name, "status": status, "checked": redact(checked),
            "detail": redact(detail), "ms": ms}


def run(cfg: dict, sources: list[tuple[str, str]], session: requests.Session | None = None) -> dict:
    """Check every (short, name) source at once, one thread each, and return
    {"meta": {...}, "checks": [...]} in the order given."""
    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=max(1, len(sources)), thread_name_prefix="doctor") as pool:
        futures = [pool.submit(run_check, short, name, cfg, session) for short, name in sources]
        checks = [f.result() for f in futures]
    counts = {s: sum(1 for c in checks if c["status"] == s) for s in (OK, FAIL, SKIP)}
    meta = {"generated": now_iso(), "sources": len(checks), "ok": counts[OK], "fail": counts[FAIL],
            "skip": counts[SKIP], "elapsed_ms": int(round((time.perf_counter() - start) * 1000)),
            "note": "Nothing was stored. FAIL means a search would fail for that source now; SKIP means a search "
                    "skips it for the reason given."}
    return {"meta": meta, "checks": checks}


def _cell(text) -> str:
    """One table cell: a pipe would shift the columns, and an empty cell prints as -."""
    return " ".join(str(text).replace("|", "/").split()) or "-"


def format_text(result: dict) -> str:
    m = result["meta"]
    lines = [f"Pain Point Finder doctor: {m['sources']} source{'' if m['sources'] == 1 else 's'}, {m['ok']} OK, {m['fail']} FAIL, {m['skip']} SKIP "
             f"in {m['elapsed_ms'] / 1000:.1f} s. {m['note']}", COLUMNS]
    for c in result["checks"]:
        lines.append(" | ".join([f"{c['source']} ({c['name']})", c["status"], _cell(c["checked"]), _cell(c["detail"]),
                                 f"{c['ms']} ms"]))
    return "\n".join(lines)


def format_json(result: dict) -> str:
    return json.dumps(result, indent=2, ensure_ascii=False)


def exit_code(result: dict) -> int:
    """0 when nothing FAILs (SKIP is fine), 1 otherwise."""
    return 1 if result["meta"]["fail"] else 0
