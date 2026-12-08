# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Reddit source, via the Arctic Shift archive API (https://arctic-shift.photon-reddit.com). No key.

Two ways in:
    search(session, cfg, query, since)   one question, returns records (used by ppf.py search)
    python collect_reddit.py             sweep mode: every config keyword in every configured
                                         subreddit since months_back, writes data/raw/reddit.jsonl

Why an archive and not Reddit itself: Reddit stopped taking new Data API access requests on
2026-10-31 and closes the public Data API in March 2027 (issue #9). Arctic Shift is a third-party
archive run by one person (github.com/ArthurHeitmann/arctic_shift). It publishes no terms of use
and promises no uptime; rate limits are dynamic ("a couple requests per second" is fine). Treat
it as research-grade data that may stop working after March 2027.

What the API can and cannot do (checked live 2026-11-25):
  * Keyword search (`query` over title and selftext) only works together with a `subreddit`, so a
    question is asked once per configured subreddit. There is no all-of-Reddit keyword search.
  * `fields` must be sent, or the server answers 422 {"error": "Timeout. Maybe slow down a bit"}.
  * What that 422 really is (issue #45, checked 2026-12-04 against the API README and 16 live
    probes on r/salesforceadmin, 3 to 60 seconds apart). The README says a real rate limit is HTTP
    429 with X-RateLimit-Reset headers, and that a costly query (keyword search over a long time
    range) times out, to be fixed by a smaller `limit` or a narrower `after`/`before`. The live 422
    is a refusal up front, not a slow query: it comes back in under a second, while queries that run
    take 4 to 7 seconds. Every answer carries x-ratelimit-reset, counting down a 60-second window.
    What passed and what did not, all with `query=flow`, limit 100, full fields unless named:
        no `query` (plain listing), 1 year ............ 200, 100 posts
        1 year ........................................ 422 five times (once at the start of a fresh
                                                        minute), 200 twice (35 posts, 6.6 s)
        no `after` at all ............................. 422 twice, once at the start of a fresh minute
        limit 25, 1 year .............................. 422
        title=flow instead of query, 1 year ........... 422
        fewer fields, 1 year .......................... 200 once (no better than full fields)
        3-month slice ................................. 200 when 6+ seconds after the last slow query
                                                        (4 posts, 4.5 s); 422 when 3 seconds after
    So the archive refuses full-text queries it judges too costly for its load at that moment;
    the cost grows with the time range, `title=` and a smaller `limit` do not help, and retrying the
    same long query (the old 10, 20, 40-second ladder) mostly earns more refusals. What does work is
    a narrower window, spaced out. So in search mode (issue #81) fetch_subreddit asks for the newest
    `slice_days` slice first, then the rest of the window as one request, and on that 422 walks back
    in `slice_days` slices, newest first, `slice_pause_seconds` apart, until it is covered or
    `slice_budget_seconds` (counted from the first request) runs out; a partial window is named in
    the header note with the date it reached, and in the --trend line. Sweep mode (frozen) asks for the
    whole window once and slices after that 422. The source only fails when no slice of any subreddit
    got through.
  * Results are sorted by date only (newest first with sort=desc), at most 100 per request, so a
    popular older post can be cut off when a subreddit has more than `limit` matches since `since`.
  * `score` and `num_comments` are what the archiver saw. `retrieved_on` is usually seconds after
    `created_utc`, so most scores are the score at posting time, not today's. Records keep them
    as-is; config caps Reddit at Moderate because of this.

Which subreddits a search asks (search mode only; sweep mode always uses reddit.subreddits):
  1. --subreddits, when given.
  2. reddit.topics in config.yaml: a topic key that appears in the question as whole words.
  3. The archive's subreddit name search, GET /api/subreddits/search?subreddit=<word>, once per useful
     question word, ranked by subscribers; public, non-adult, at least reddit.min_subscribers, at most
     reddit.auto_max. It is name-based (checked 2026-11-25: "veterans" finds r/Veterans, not
     r/VeteransBenefits), which is why the hand-kept topic map comes first. Same delay as posts; a
     422 there is retried timeout_retries times, timeout_pause_seconds apart (doubling), because a
     name search has no time window to narrow and the ladder worked in the live runs.
  4. Nothing else (issue #80): the source is skipped with a header note that keeps the reason and names
     --subreddits, never sent to the config default. reddit.subreddits is the sweep mode list only.
  The sentence saying which step chose them goes to the caller's `info` list, so ppf.py can print it
  in the header and meta.note and a wrong guess is obvious.

Record mapping: score = score, comments = num_comments, url = the post's permalink built from the
subreddit and id (the archive's `url` field is the link target, which for a link post is an
external site; that link is kept at the top of the body). created_at = created_utc. last_activity,
views and status are empty: the archive has no activity date, view count or state.
"""

from __future__ import annotations

import html
import sys
import time
from datetime import datetime, timedelta, timezone

import requests

from common import (
    RateLimited,
    SourceSkipped,
    get_json,
    has_phrase,
    load_config,
    log,
    make_record,
    now_iso,
    setup_logging,
    validate_record,
    words_of,
    write_jsonl,
)

SOURCE = "reddit"
# What a row from this source is evidence of (issue #67): one of common.KINDS.
KIND = "complaint"
ATTRIBUTION = (
    "Reddit rows come from the Arctic Shift archive (https://github.com/ArthurHeitmann/arctic_shift), "
    "not from Reddit's API. Posts belong to their Reddit authors; scores are as archived, usually at "
    "posting time, not current. Each row links to the original post."
)
# Fields asked for on every request. The server times out without a fields list.
FIELDS = ["id", "subreddit", "title", "selftext", "url", "score", "num_comments", "created_utc", "retrieved_on"]
# The ones to_record cannot do without; always requested even if config.yaml trims the list.
REQUIRED_FIELDS = ["id", "subreddit", "title", "score", "num_comments", "created_utc"]
# Bodies Reddit replaced; they carry no words, so the record body is left empty.
EMPTY_BODIES = {"[removed]", "[deleted]", ""}
# Subreddits returned per name-search word. The archive matches names, so a word rarely has many.
NAME_SEARCH_LIMIT = 25
# Question words never sent to the name search when config.yaml has no reddit.name_search_skip_words.
# The narrowest slice a refused slice is halved down to (issue #45).
MIN_SLICE_DAYS = 7
DEFAULT_SKIP_WORDS = {"a", "an", "the", "and", "or", "of", "to", "for", "in", "on", "with", "is", "are",
                      "how", "what", "why", "best", "vs", "my", "i"}


def permalink(post: dict) -> str:
    """https://www.reddit.com/r/<subreddit>/comments/<id>/ . Empty when either part is missing."""
    sub = (post.get("subreddit") or "").strip()
    pid = (post.get("id") or "").strip()
    if pid.startswith("t3_"):
        pid = pid[3:]
    if not sub or not pid:
        return ""
    return f"https://www.reddit.com/r/{sub}/comments/{pid}/"


def is_self_link(url: str, link: str) -> bool:
    """True when the archive's url is this post itself (a text post). A link to another Reddit
    thread is an external link like any other and is kept in the body."""
    u = (url or "").rstrip("/").lower()
    own = link.rstrip("/").lower()
    return not u or bool(own) and u.startswith(own)


def build_params(cfg: dict, query: str, since: datetime | None, subreddit: str, limit: int) -> dict:
    """Parameters for one /api/posts/search call: one subreddit, the words, newest first."""
    rd = cfg["reddit"]
    params: dict = {
        "subreddit": subreddit.removeprefix("r/"),
        "limit": max(1, min(int(limit), 100)),
        "sort": "desc",
        "fields": ",".join(dict.fromkeys(list(rd.get("fields") or FIELDS) + REQUIRED_FIELDS)),
    }
    words = " ".join(query.split())
    if words:
        params["query"] = words
    if since is not None:
        params["after"] = int(since.timestamp())
    return params


def timeout_error(e: requests.HTTPError) -> bool:
    """The archive answers 422 with {"error": "Timeout. Maybe slow down a bit"} when it judges a query
    too costly for its load right now (see the module docstring, issue #45). Worth another try with a
    narrower window or after a pause; other 4xx are our mistake."""
    resp = getattr(e, "response", None)
    if resp is None or resp.status_code != 422:
        return False
    try:
        return "timeout" in str(resp.json().get("error", "")).lower()
    except (ValueError, AttributeError):
        return False


def get_with_slowdown_retry(session: requests.Session, cfg: dict, url: str, params: dict, label: str) -> dict | None:
    """One archive GET. A 422 'Timeout. Maybe slow down a bit' is retried timeout_retries times, pausing
    timeout_pause_seconds and doubling each time; when it keeps coming, None (the caller skips `label`).
    Any other error is raised."""
    rd = cfg["reddit"]
    tries = int(rd.get("timeout_retries", 3)) + 1
    pause = float(rd.get("timeout_pause_seconds", 5))
    for attempt in range(1, tries + 1):
        try:
            data, _ = get_json(session, url, params=params)
        except requests.HTTPError as e:
            if not timeout_error(e):
                raise
            if attempt == tries:
                log.warning("reddit %s: archive said 'slow down' %d times, skipping it", label, attempt)
                return None
            log.warning("reddit %s: archive said 'slow down', retry %d/%d in %.0fs", label, attempt, tries - 1, pause)
            time.sleep(pause)
            pause = min(pause * 2, 60)
            continue
        return data if isinstance(data, dict) else {"data": data}
    return None


def _posts_of(data) -> list[dict]:
    if isinstance(data, dict):
        return data.get("data") or []
    return data or []


def fetch_in_slices(session: requests.Session, cfg: dict, query: str, since: datetime | None,
                    subreddit: str, limit: int, started: float, refused: int = 1,
                    rest_after_first: bool = False) -> tuple[list[dict], datetime | None]:
    """Ask for the window in reddit.slice_days slices, newest first, reddit.slice_pause_seconds before each
    request after the first. A refused slice is asked again after the pause with half the span (at least
    MIN_SLICE_DAYS), since a narrower window is what gets through. At most reddit.slice_retries + 1
    refusals in a row (slice_retries 0 means no slices after a refusal). `refused` is how many refusals
    have already happened: 1 in sweep mode, where the whole window was just refused (fetch_subreddit),
    0 in search mode, where the newest slice is the first request (issue #81) and goes out without a pause.
    With `rest_after_first` (search mode), the first slice that answers is followed by one request for
    the rest of the window, from `since` to that slice's start; if the archive refuses it, that counts as
    a refusal and the walk carries on in slice_days slices from where it was. In that mode a leftover
    shorter than MIN_SLICE_DAYS is joined to the request before it.
    A slice that comes back full (`limit` posts) may hold more, so the next slice starts at its oldest
    post instead of at its start; the rest-of-window request is the exception: when it answers, the window
    counts as covered, full page or not, as the old whole-window request did.
    Stops when the window is covered, when the refusals run out, or before a request that would
    start more than reddit.slice_budget_seconds after `started` (time.monotonic() when this
    subreddit's first request went out). Each slice request gets one try and a 15-second timeout from
    get_json, so its own retries cannot run far past the budget; a 429, 5xx or lost connection then ends
    the slicing and keeps the slices already fetched. In search mode the first request and the
    rest-of-window request get get_json's usual retries, as the old whole-window request did; the first
    one's error is raised, the rest's ends the walk and keeps the newest slice.
    Returns (posts, reached): reached is the oldest date covered without a gap, None when no slice
    got through. Any error other than the 422 'Timeout' is raised."""
    rd = cfg["reddit"]
    full_span = timedelta(days=max(1.0, float(rd.get("slice_days", 90))))
    span = full_span
    floor = timedelta(days=MIN_SLICE_DAYS)
    pause = float(rd.get("slice_pause_seconds", 6))
    budget = float(rd.get("slice_budget_seconds", 45))
    retries = int(rd.get("slice_retries", 2))
    end = datetime.now(timezone.utc)
    posts: list[dict] = []
    reached: datetime | None = None
    first = refused == 0  # search mode: nothing sent yet, so no pause before the first request
    rest = False  # the next request asks for the rest of the window at once
    rest_tried = not (rest_after_first and since is not None)
    while since is None or end > since:
        if refused > retries:
            break
        wait = 0.0 if first else pause
        if time.monotonic() - started + wait > budget:
            log.warning("reddit r/%s: %.0fs budget for slices spent", subreddit, budget)
            break
        if wait:
            time.sleep(wait)
        opening, first = first, False
        start = since if rest else end - span
        if since is not None and (start < since or rest_after_first and start - since < floor):
            # Search mode joins a leftover shorter than MIN_SLICE_DAYS to this request, so a --since 3m
            # window (up to 92 calendar days) is one request, not a 90-day slice and a 2-day tail.
            start = since
        what = "the rest of the window" if rest else "the slice"
        params = build_params(cfg, query, start, subreddit, limit)
        params["before"] = int(end.timestamp())
        try:
            if opening or rest:
                # Search mode's first request and its rest-of-window request stand in for the old whole-window
                # request: get_json's usual retries on a 429, 5xx or lost connection. If the first one's run
                # out the subreddit fails, as before; if the rest's do, the newest slice is kept (partial).
                data, _ = get_json(session, rd["endpoint"], params=params)
            else:
                data, _ = get_json(session, rd["endpoint"], params=params, max_tries=1, timeout=15)
        except requests.HTTPError as e:
            if not timeout_error(e):
                raise
            refused += 1
            log.warning("reddit r/%s: archive refused %s %s to %s (%d/%d refusals in a row)", subreddit, what,
                        start.date(), end.date(), refused, retries + 1)
            if rest:
                rest = False  # walk back in slices from here, at the span the last answered slice used
            else:
                span = max(span / 2, floor)
            continue
        except (RateLimited, RuntimeError) as e:  # 429, 5xx or no connection, after get_json's one try
            if opening:
                raise
            log.warning("reddit r/%s: %s %s to %s failed (%s); keeping the slices already fetched",
                        subreddit, what, start.date(), end.date(), e)
            break
        refused = 0
        got = _posts_of(data)
        log.info("reddit r/%s %r %s to %s: %d posts", subreddit, query, start.date(), end.date(), len(got))
        posts.extend(got)
        if rest or opening and rest_after_first and start == since:
            # The rest of the window answered (or the first request already reached `since`, as with
            # --since 3m): covered, as the old whole-window request was, even with a full page (its newest
            # `limit` posts). No carry-on, so an answer is never reported as cut short and 3m stays one request.
            reached = end = start
            break
        if len(got) >= params["limit"]:
            dates = [int(p["created_utc"]) for p in got if isinstance(p, dict) and p.get("created_utc") not in (None, "")]
            oldest = datetime.fromtimestamp(min(dates), tz=timezone.utc) if dates else start
            if start < oldest < end:
                start = oldest  # the request was cut off at `limit`; carry on from its oldest post
        reached = end = start
        rest = False
        if not rest_tried:
            rest = rest_tried = True
    return posts, reached


def fetch_subreddit(session: requests.Session, cfg: dict, query: str, since: datetime | None,
                    subreddit: str, limit: int, partial: dict | None = None,
                    newest_first: bool = False) -> list[dict] | None:
    """Posts from one subreddit, or None when the archive refused every try. When the requests stop
    short of `since`, the oldest date reached is put in `partial` under the subreddit's name.
    Search mode (`newest_first`, issue #81): the newest slice_days slice is asked first, then the rest of
    the window as one request, then slices newest first if that is refused (fetch_in_slices); the budget
    and the refusal count start at the first request. Sweep mode (frozen): the whole window is asked for
    once and, on the 422 'Timeout', again in slices."""
    rd = cfg["reddit"]
    started = time.monotonic()
    if newest_first and since is not None:
        posts, reached = fetch_in_slices(session, cfg, query, since, subreddit, limit, started,
                                         refused=0, rest_after_first=True)
    else:
        try:
            data, _ = get_json(session, rd["endpoint"], params=build_params(cfg, query, since, subreddit, limit))
        except requests.HTTPError as e:
            if not timeout_error(e):
                raise
            log.warning("reddit r/%s: archive refused the whole window ('Timeout. Maybe slow down a bit'), "
                        "asking again in %s-day slices", subreddit, rd.get("slice_days", 90))
        else:
            posts = _posts_of(data)
            log.info("reddit r/%s %r: %d posts", subreddit, query, len(posts))
            return posts
        posts, reached = fetch_in_slices(session, cfg, query, since, subreddit, limit, started)
    if reached is None:
        return None
    if since is None or reached > since:
        if partial is not None:
            partial[subreddit] = reached
    log.info("reddit r/%s %r: %d posts, back to %s", subreddit, query, len(posts), reached.date())
    return posts


# What to try, said with every 'refused' note and error (issue #45).
TRY_NEXT = "a shorter --since (such as 3m) makes the query cheaper; or ask again in a minute"


def fetch_posts(session: requests.Session, cfg: dict, query: str, since: datetime | None,
                subreddits: list[str], limit: int, skipped: list[str] | None = None,
                partial: dict | None = None, newest_first: bool = False) -> list[dict]:
    """One request per subreddit (more when the archive refuses it, see fetch_subreddit). Raises only
    when every subreddit failed. A subreddit the archive kept refusing is left out of the result and
    appended to `skipped`, and one searched only part of the way back is put in `partial` with the
    oldest date reached, when the caller passes them."""
    rd = cfg["reddit"]
    posts: list[dict] = []
    skipped = skipped if skipped is not None else []
    for i, sub in enumerate(subreddits):
        if i:
            time.sleep(float(rd.get("delay_seconds", 1.0)))
        got = fetch_subreddit(session, cfg, query, since, sub, limit, partial, newest_first)
        if got is None:
            skipped.append(sub)
            continue
        posts.extend(got)
    if skipped and len(skipped) == len(subreddits):
        raise RuntimeError(
            f"reddit: the Arctic Shift archive refused every subreddit with 'Timeout. Maybe slow down a bit' "
            f"({', '.join(skipped)}), its answer to a keyword search it judges too costly right now; {TRY_NEXT}")
    if skipped:
        log.warning("reddit: skipped %s after repeated 'slow down' answers; results cover the other subreddits only", ", ".join(skipped))
    return posts


def generic_topic_keys(cfg: dict) -> set[str]:
    """reddit.generic_topics, lower-cased. Each entry must be a reddit.topics key: a typo would be ignored."""
    rd = cfg.get("reddit") or {}
    raw = rd.get("generic_topics") or []
    if not isinstance(raw, list):
        raise ValueError(f"config.yaml reddit.generic_topics must be a list of reddit.topics keys, got {raw!r}")
    keys = {str(k).lower() for k in (rd.get("topics") or {})}
    generic = {str(g).lower() for g in raw}
    unknown = sorted(generic - keys)
    if unknown:
        raise ValueError(f"config.yaml reddit.generic_topics names {', '.join(unknown)}, not a key in reddit.topics")
    return generic


def topic_subreddits(cfg: dict, query: str) -> tuple[list[str], list[str]]:
    """Subreddits from reddit.topics whose key appears in the question as whole words, ignoring case
    (a key with spaces must appear as that phrase), in config order with no repeats; and the keys that
    matched. ([], []) when nothing matched or there is no topics map. (The Stack Exchange source picks
    its site the same way from stackexchange.sites; the word matching is common.has_phrase.)
    Keys in reddit.generic_topics count only when no other key matched (issue #72)."""
    words = words_of(query)
    topics = cfg["reddit"].get("topics") or {}
    generic = generic_topic_keys(cfg)
    hits = [(str(key), value) for key, value in topics.items() if has_phrase(words, str(key))]
    if any(key.lower() not in generic for key, _ in hits):
        hits = [(key, value) for key, value in hits if key.lower() not in generic]
    subs: list[str] = []
    matched: list[str] = []
    for key, value in hits:
        matched.append(key)
        for sub in value or []:
            sub = str(sub).strip().removeprefix("r/")
            if sub and sub.lower() not in {x.lower() for x in subs}:
                subs.append(sub)
    return subs, matched


def name_search_words(cfg: dict, query: str) -> list[str]:
    """Question words worth a name-search request: no repeats, no one-letter words, none from
    reddit.name_search_skip_words (DEFAULT_SKIP_WORDS when config.yaml has no such list), and at most
    reddit.name_search_max_words of them (0 or missing = no cap)."""
    rd = cfg["reddit"]
    skip = rd.get("name_search_skip_words")
    skip = {str(w).lower() for w in (skip if skip is not None else DEFAULT_SKIP_WORDS)}
    words = [w for w in dict.fromkeys(words_of(query)) if len(w) > 1 and w not in skip]
    cap = int(rd.get("name_search_max_words") or 0)
    return words[:cap] if cap > 0 else words


def name_search_subreddits(session: requests.Session, cfg: dict, words: list[str],
                           skipped_words: list[str] | None = None) -> list[dict]:
    """Ask the archive's subreddit name search for each word, delay_seconds apart. Returns the public,
    non-adult subreddits with at least reddit.min_subscribers subscribers, largest first, at most
    reddit.auto_max of them, as {"name", "subscribers", "word"} dicts. [] when no words, or when
    reddit.subreddit_search_endpoint is not configured. A word the archive kept refusing with 422
    'Timeout' is skipped and appended to `skipped_words` when the caller passes a list."""
    rd = cfg["reddit"]
    endpoint = rd.get("subreddit_search_endpoint")
    if not endpoint or not words:
        return []
    skipped = skipped_words if skipped_words is not None else []
    found: dict[str, dict] = {}
    floor = int(rd.get("min_subscribers", 0))
    for i, word in enumerate(words):
        if i:
            time.sleep(float(rd.get("delay_seconds", 1.0)))
        data = get_with_slowdown_retry(session, cfg, endpoint, {"subreddit": word, "limit": NAME_SEARCH_LIMIT},
                                       f"name search {word!r}")
        if data is None:
            skipped.append(word)
            continue
        items = data.get("data") or []
        log.info("reddit name search %r: %d subreddits", word, len(items))
        for item in items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("display_name") or "").strip()
            if not name or item.get("over18") or (item.get("subreddit_type") or "public") != "public":
                continue
            try:
                subscribers = int(item.get("subscribers") or 0)
            except (TypeError, ValueError):
                continue
            if subscribers < floor:
                continue
            key = name.lower()
            if key not in found or subscribers > found[key]["subscribers"]:
                found[key] = {"name": name, "subscribers": subscribers, "word": word}
    ranked = sorted(found.values(), key=lambda d: (-d["subscribers"], d["name"].lower()))
    return ranked[: max(1, int(rd.get("auto_max", 3)))]


def _listed(subs: list[str]) -> str:
    return ", ".join(f"r/{s}" for s in subs)


def _quoted(words: list[str]) -> str:
    return ", ".join(f"'{w}'" for w in words)


def choose_subreddits(session: requests.Session, cfg: dict, query: str,
                      override: list[str] | None = None) -> tuple[list[str], str, bool]:
    """Which subreddits to search and one sentence saying how they were chosen: --subreddits, the
    topic map or the archive's name search. When none of them gives a subreddit the list is empty and the
    sentence says why the source is skipped (issue #80: the config default is about another topic, so
    search mode never falls back to it). The bool is True when name-search requests went to the archive,
    so the caller can wait delay_seconds before the first posts request."""
    rd = cfg["reddit"]
    subs = [n for n in (str(s).strip().removeprefix("r/").strip() for s in (override or []) if s) if n]
    if subs:
        return subs, f"reddit searched {_listed(subs)} (from --subreddits).", False
    subs, matched = topic_subreddits(cfg, query)
    if subs:
        return subs, f"reddit searched {_listed(subs)} (topic map in config.yaml matched {_quoted(matched)}).", False
    words = name_search_words(cfg, query)
    endpoint = rd.get("subreddit_search_endpoint")
    requested = bool(words and endpoint)
    skipped: list[str] = []
    found = name_search_subreddits(session, cfg, words, skipped)
    if found:
        listed = ", ".join(f"r/{d['name']} ({d['subscribers']:,} subscribers)" for d in found)
        why = (f"reddit searched {listed}: no topic in config.yaml matched, so these are the largest public "
               f"subreddits the archive's name search found for {_quoted(words)}")
        if skipped:
            why += f"; the archive refused the name search for {_quoted(skipped)}"
        return [d["name"] for d in found], why + ". Pass --subreddits to choose yourself.", requested
    if not endpoint:
        reason = "the archive's name search is not configured (reddit.subreddit_search_endpoint)"
    elif not words:
        reason = "the question had no words worth a name search"
    elif skipped and len(skipped) == len(words):
        reason = (f"the archive refused the name search for {_quoted(skipped)} with 'Timeout. Maybe slow down a bit' "
                  f"(ask again in a minute)")
    else:
        reason = (f"the archive's name search found no public subreddit with {int(rd.get('min_subscribers', 0)):,}+ "
                  f"subscribers for {_quoted(words)}")
        if skipped:
            reason += f" (and refused {_quoted(skipped)})"
    return [], (f"reddit skipped: no topic in config.yaml matched and {reason}; "
                f"pass --subreddits <names> to ask it."), requested


def epoch_iso(value) -> str:
    """The archive gives dates as Unix seconds. Empty when missing; never guessed."""
    if value in (None, ""):
        return ""
    return datetime.fromtimestamp(int(value), tz=timezone.utc).isoformat()


def to_record(post: dict, fetched_at: str, body_max_chars: int, min_score: int = 0) -> dict | None:
    """One archive post to the 11-field record, or None when it is below min_score."""
    score = post.get("score")
    if score is not None and min_score and int(score) < min_score:
        return None
    link = permalink(post)
    text = html.unescape(post.get("selftext") or "").strip()
    if text in EMPTY_BODIES:
        text = ""
    url = (post.get("url") or "").strip()
    if url and not is_self_link(url, link):
        text = f"Link: {url}\n\n{text}".strip()
    return make_record(
        source=SOURCE,
        url=link,
        title=html.unescape(post.get("title") or "").strip(),
        body=text[:body_max_chars],
        score=score,
        comments=post.get("num_comments"),
        views="",
        created_at=epoch_iso(post.get("created_utc")),
        last_activity="",  # the archive has no activity date; do not guess
        status="",
        fetched_at=fetched_at,
    )


def posts_to_records(posts: list[dict], fetched_at: str, body_max_chars: int, min_score: int = 0) -> list[dict]:
    """Validate, dedupe by URL, sort best first."""
    records = []
    bad = 0
    for post in posts:
        rec = to_record(post, fetched_at, body_max_chars, min_score)
        if rec is None:
            continue
        problems = validate_record(rec)
        if problems:
            bad += 1
            log.warning("skipping invalid record %s: %s", rec.get("url"), problems)
            continue
        records.append(rec)
    by_url = {r["url"]: r for r in records}
    if bad:
        log.warning("reddit: %d invalid posts skipped", bad)
    return sorted(by_url.values(), key=lambda r: (-(r["score"] if r["score"] != "" else float("-inf")), r["url"]))


def search(session: requests.Session, cfg: dict, query: str, since: datetime, **options) -> list[dict]:
    """One question in, validated records out. Options: subreddits (list[str]; without it the topic
    map, then the archive's name search decide, see choose_subreddits; when neither finds one,
    SourceSkipped is raised with the header sentence and no posts request is sent);
    info (list[str]): when given, the sentence saying which subreddits were searched and why is
    appended to it (ppf.py prints it in the header and meta.note); notes (list[str]): when given, a
    sentence naming any skipped subreddit is appended to it, so the caller can tell the reader that
    part of the results is missing (ppf.py puts it in meta.note and does not cache that answer);
    reached (dict): when given and a subreddit's window was cut short, reached["reddit"] is the latest of the
    dates the cut-short subreddits reached back to, the oldest date from which every subreddit that answered
    was searched (ppf.py marks the trend line with it, issue #81)."""
    rd = cfg["reddit"]
    subreddits, why, requested = choose_subreddits(session, cfg, query, options.get("subreddits"))
    if not subreddits:
        log.info("%s", why)
        raise SourceSkipped(why)
    if requested:
        time.sleep(float(rd.get("delay_seconds", 1.0)))
    log.info("%s", why)
    if options.get("info") is not None:
        options["info"].append(why)
    skipped: list[str] = []
    partial: dict[str, datetime] = {}
    posts = fetch_posts(session, cfg, query, since, subreddits, int(rd.get("search_limit", 100)), skipped, partial,
                        newest_first=True)
    if options.get("notes") is not None:
        if partial:
            reached = ", ".join(f"r/{sub} back to {when.date()}" for sub, when in partial.items())
            options["notes"].append(
                f"reddit searched only {reached}, not the whole window: the archive refused the longer keyword "
                f"search with 'Timeout. Maybe slow down a bit', so older posts were not searched; {TRY_NEXT}.")
        if skipped:
            options["notes"].append(
                f"reddit skipped r/{', r/'.join(skipped)} after repeated 'Timeout. Maybe slow down a bit' answers; "
                f"Reddit results cover the other subreddits only ({TRY_NEXT}).")
    if partial and options.get("reached") is not None:
        options["reached"][SOURCE] = max(partial.values())
    records = posts_to_records(posts, now_iso(), rd["body_max_chars"], int(rd.get("search_min_score", 0)))
    log.info("reddit %r: %d records (r/%s, since %s)", query, len(records), ", r/".join(subreddits), since.date())
    return records


def main(argv: list[str] | None = None) -> int:
    setup_logging()
    cfg = load_config()
    rd = cfg["reddit"]
    since = datetime.now(timezone.utc) - timedelta(days=30.4375 * cfg["months_back"])
    session = requests.Session()
    fetched_at = now_iso()
    posts: list[dict] = []
    # Sweep: every topic keyword in every configured subreddit, newest first.
    for keyword in cfg["keywords"]:
        try:
            partial: dict[str, datetime] = {}
            posts.extend(fetch_posts(session, cfg, keyword, since, rd["subreddits"], int(rd.get("sweep_limit", 100)),
                                     partial=partial))
            for sub, when in partial.items():
                log.warning("reddit %r: r/%s searched only back to %s (the archive refused the longer search); "
                            "older posts are missing from this sweep", keyword, sub, when.date())
        except (requests.HTTPError, RateLimited, RuntimeError) as e:
            log.error("reddit %r: %s", keyword, e)
        time.sleep(float(rd.get("delay_seconds", 1.0)))
    records = posts_to_records(posts, fetched_at, rd["body_max_chars"], int(rd.get("min_score", 0)))

    out = f"{cfg['paths']['raw_dir']}/reddit.jsonl"
    n = write_jsonl(out, records)
    log.info("wrote %d records to %s (r/%s, since %s)", n, out, ", r/".join(rd["subreddits"]), since.date())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
