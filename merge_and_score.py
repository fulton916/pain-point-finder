# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Merge all raw sources, dedupe, normalize, weight, label, and write the ranking.

Reads the files listed under paths.sources in config.yaml.
Writes:
    data/output/ranked.csv     the ranking
    data/output/merge_log.csv  every merge and every dropped row, so a bad match can be spotted

Two modes share this code (rank(..., mode=...)):
    sweep   the whole topic: scores become percentiles within their source, labels from percentiles
    search  one question (ppf.py search): too few rows for percentiles to mean anything, so labels
            come from raw score thresholds per source (config scoring.source_thresholds), raised by
            comment-count thresholds where configured (scoring.comment_thresholds), and rows are
            ordered by label first, then by final score (issue #66). Rows of one source in
            scoring.repeated_text_sources whose bodies match are folded into one row first (issue #74,
            collapse_repeated). Each row also carries its kind
            (issue #67: complaint, question, adoption, discussion, from its source module's KIND); rows
            are grouped by kind, ranked 1, 2, 3... inside each kind, and adoption rows (stars) get no
            recency decay and the status `stale` when idle for scoring.adoption_stale_months

The whole run is deterministic: the same raw files always give the same ranking.
"The current date" for recency is the latest fetched_at found in the data, not the clock,
so rerunning tomorrow on the same files gives the same output.

Run:  python merge_and_score.py
"""

from __future__ import annotations

import csv
import math
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from common import KINDS, ROOT, load_config, log, read_jsonl, setup_logging, validate_record

LABELS = ["Anecdotal", "Moderate", "Strong"]
MODES = ("sweep", "search")
RANKED_COLUMNS = [
    "rank",
    "title",
    "best_url",
    "source_count",
    "sources",
    "top_normalized_score",
    "raw_score",
    "comments",
    "latest_activity",
    "status",
    "evidence_label",
    "final_score",
]
MERGE_LOG_COLUMNS = [
    "reason",
    "similarity",
    "kept_source",
    "kept_url",
    "kept_title",
    "merged_source",
    "merged_url",
    "merged_title",
    "detail",
]


# ---------- normalizing ----------

def normalize_url(url: str) -> str:
    """Lowercase the host, drop the fragment and a trailing slash. Nothing else."""
    parts = urlsplit(url.strip())
    path = parts.path.rstrip("/")
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, ""))


_NON_WORD = re.compile(r"[^a-z0-9]+")


def normalize_title(title: str) -> str:
    return _NON_WORD.sub(" ", title.lower()).strip()


def parse_date(value: Any) -> datetime | None:
    """Accept ISO 8601 (with Z or offset) or YYYY-MM-DD. Anything else is None."""
    if not value or not isinstance(value, str):
        return None
    s = value.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def months_between(earlier: datetime, later: datetime) -> float:
    return max(0.0, (later - earlier).total_seconds() / (86400 * 30.4375))


def percentile_ranks(scores: list[float]) -> list[float]:
    """Fraction of items with a score <= this one. Top item is 1.0, ties share a value."""
    n = len(scores)
    if n == 0:
        return []
    ordered = sorted(scores)
    return [sum(1 for s in ordered if s <= x) / n for x in scores]


# ---------- grouping ----------

@dataclass
class Group:
    members: list[dict] = field(default_factory=list)
    norm_title: str = ""
    sources: set[str] = field(default_factory=set)
    unique_title: bool = True  # its title appears once in each of its sources (issue #44)
    kind: str | None = None    # search mode (issue #67): see rank(); None in sweep mode


def drop_by_title(records: list[dict], patterns: list[re.Pattern], merge_log: list[dict],
                  keep: list[re.Pattern] | None = None) -> list[dict]:
    """Remove rows whose title matches a scoring.drop_title_patterns entry. Every drop is logged
    with reason dropped_title_pattern; the pattern that matched goes in the detail column.
    A title that matches a `keep` pattern (scoring.keep_title_patterns, set for this search by an
    --intent preset, issue #74: supply and compare keep "Show HN:" posts) is never dropped."""
    kept = []
    for rec in records:
        hit = next((p for p in patterns if _drops(p, rec["title"], keep or ())), None)
        if hit is None:
            kept.append(rec)
            continue
        merge_log.append({
            "reason": "dropped_title_pattern",
            "similarity": "",
            "kept_source": "",
            "kept_url": "",
            "kept_title": "",
            "merged_source": rec["source"],
            "merged_url": rec["url"],
            "merged_title": rec["title"],
            "detail": hit.pattern,
        })
    return kept


# ---------- repeated text (issue #74) ----------

_LINK = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
# A YouTube body starts with `[video title (channel)] `; the title may hold brackets of its own
# ("Salesforce [2024] Tutorial"), so the label ends at the first `)] `, else at the first `]`.
_LEADING_LABEL = re.compile(r"^\s*\[(?:.*?\)\]|[^\]]*\])\s*")
REPEATED_KEY_CHARS = 200   # characters of the normalized body that must match
REPEATED_MIN_CHARS = 40    # a shorter normalized body ("great video!") is never collapsed
REPEATED_REASON = "repeated_text"


def repeated_key(body: str) -> str:
    """The text two rows must share to count as the same comment posted again: the body without a leading
    `[label]` (a YouTube body starts with `[video title (channel)]`, which differs from video to video),
    lower-cased, links removed and whitespace squeezed, cut to REPEATED_KEY_CHARS. Empty when that is
    shorter than REPEATED_MIN_CHARS."""
    text = _LINK.sub(" ", _LEADING_LABEL.sub("", body or "", count=1).lower())
    text = " ".join(text.split())[:REPEATED_KEY_CHARS]
    return text if len(text) >= REPEATED_MIN_CHARS else ""


def collapse_repeated(records: list[dict], sources: list[str], merge_log: list[dict]) -> list[dict]:
    """Search mode (issue #74): inside one source named in scoring.repeated_text_sources (YouTube, Bluesky),
    rows whose bodies give the same repeated_key are one comment posted again (promotion, a bot, a copy-paste
    campaign), so they become one row: the highest score is kept (then the URL, for a stable choice) and
    carries `_repeated` = how many rows there were; score_group marks it `repeated (N)` and caps it at
    Anecdotal. Each folded row is logged with reason repeated_text.
    This is a deliberate, narrow exception to the issue #44 rule that two records from the same source with
    different URLs are different reports; every other source is left as it is."""
    wanted = set(sources)
    if not wanted:
        return records
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for rec in records:
        key = repeated_key(rec.get("body", "")) if rec["source"] in wanted else ""
        if key:
            groups[(rec["source"], key)].append(rec)
    folded: set[int] = set()
    for (_source, key), recs in groups.items():
        if len(recs) < 2:
            continue
        keep = max(recs, key=lambda r: (r["score"] if r["score"] != "" else -1, r["url"]))
        keep["_repeated"] = len(recs)
        for r in recs:
            if r is keep:
                continue
            folded.add(id(r))
            merge_log.append({
                "reason": REPEATED_REASON,
                "similarity": "",
                "kept_source": keep["source"],
                "kept_url": keep["url"],
                "kept_title": keep["title"],
                "merged_source": r["source"],
                "merged_url": r["url"],
                "merged_title": r["title"],
                "detail": f"{len(recs)} rows share: {key[:80]}",
            })
    return [r for r in records if id(r) not in folded]


def _drops(pattern: re.Pattern, title: str, keep) -> bool:
    """True when `pattern` matches the title and no keep pattern matches the same stretch of it: `^Show HN:`
    kept for supply cancels the `^Show HN:` drop, but not a separate drop pattern matching "hiring" later
    in the same title."""
    m = pattern.search(title)
    if m is None:
        return False
    for k in keep:
        km = k.search(title)
        if km is not None and km.start() < max(m.end(), m.start() + 1) and m.start() < max(km.end(), km.start() + 1):
            return False
    return True


def dedupe(records: list[dict], scoring: dict, merge_log: list[dict]) -> list[Group]:
    """Exact URL match first, then strict title match. Every merge is appended to merge_log.

    Title matching (issue #44) is for the same item seen in two sources, so it has two limits:
    - it only joins groups that share no source: two records from the same source with different
      URLs are different reports (25 "Dark mode" discussions from 25 repos), and both stay;
    - it only uses a title that appears once in each of the group's sources. When a source has 2+
      rows with one title, the title is generic ("Dark mode") and a match in another source is a
      coincidence, so none of those rows merge by title and none earn the cross-source bonus."""
    # Pass 1: exact URL.
    by_url: dict[str, Group] = {}
    order: list[str] = []
    for rec in records:
        key = normalize_url(rec["url"])
        if key in by_url:
            g = by_url[key]
            _log_merge(merge_log, g.members[0], rec, "url_exact", 1.0)
            g.members.append(rec)
        else:
            by_url[key] = Group(members=[rec])
            order.append(key)

    # Pass 2: titles. Process highest-scoring groups first so the kept item is the strongest.
    groups = [by_url[k] for k in order]
    groups.sort(key=lambda g: (-_group_pct(g), g.members[0]["url"]))
    threshold = float(scoring["title_similarity_threshold"])
    min_len = int(scoring["title_min_length"])

    title_counts: Counter = Counter()
    for g in groups:
        g.norm_title = normalize_title(g.members[0]["title"])
        g.sources = {m["source"] for m in g.members}
        title_counts.update((g.norm_title, s) for s in g.sources)
    for g in groups:
        g.unique_title = all(title_counts[(g.norm_title, s)] == 1 for s in g.sources)

    kept: list[Group] = []
    by_title: dict[str, list[Group]] = defaultdict(list)
    for g in groups:
        if not g.unique_title:
            kept.append(g)  # never a title match either way; by_title holds only candidates
            continue
        target = next((t for t in by_title.get(g.norm_title, ()) if g.sources.isdisjoint(t.sources)), None)
        reason, sim = "title_exact", 1.0
        if target is None and len(g.norm_title) >= min_len:
            target, sim = _most_similar(g.norm_title, g.sources, kept, threshold, min_len)
            reason = "title_similar"
        if target is not None:
            for m in g.members:
                _log_merge(merge_log, target.members[0], m, reason, sim)
            target.members.extend(g.members)
            target.sources |= g.sources
        else:
            kept.append(g)
            by_title[g.norm_title].append(g)
    return kept


_DIGITS = re.compile(r"\d+")


def _most_similar(title: str, sources: set[str], groups: list[Group], threshold: float,
                  min_len: int) -> tuple[Group | None, float]:
    """Best title match among groups with a unique title that share no source with `sources` (issue #44)."""
    best, best_ratio = None, 0.0
    title_numbers = _DIGITS.findall(title)
    for g in groups:
        other = g.norm_title
        if len(other) < min_len or not g.unique_title or not sources.isdisjoint(g.sources):
            continue
        # "every 15 minutes" and "every 30 minutes" are different problems: numbers must match.
        if _DIGITS.findall(other) != title_numbers:
            continue
        # Cheap length check before the expensive comparison. SequenceMatcher's ratio is
        # 2*matches/(len_a+len_b), so two strings can only reach `threshold` when their
        # relative length difference is at most 2*(1-threshold)/(2-threshold).
        if abs(len(other) - len(title)) / max(len(other), len(title)) > 2 * (1 - threshold) / (2 - threshold):
            continue
        sm = SequenceMatcher(None, title, other)
        if sm.quick_ratio() < threshold:
            continue
        ratio = sm.ratio()
        if ratio >= threshold and ratio > best_ratio:
            best, best_ratio = g, ratio
    return best, best_ratio


def _group_pct(g: Group) -> float:
    return max(m.get("_pct", 0.0) for m in g.members)


def _log_merge(merge_log: list[dict], kept: dict, merged: dict, reason: str, similarity: float) -> None:
    merge_log.append({
        "reason": reason,
        "similarity": round(similarity, 4),
        "kept_source": kept["source"],
        "kept_url": kept["url"],
        "kept_title": kept["title"],
        "merged_source": merged["source"],
        "merged_url": merged["url"],
        "merged_title": merged["title"],
        "detail": "",
    })


# ---------- scoring ----------

def add_percentiles(records: list[dict]) -> None:
    """Attach _pct to each record: percentile rank of its score within its own source."""
    by_source: dict[str, list[dict]] = defaultdict(list)
    for r in records:
        by_source[r["source"]].append(r)
    for source, recs in by_source.items():
        scored = [r for r in recs if r.get("score") != ""]
        for r in recs:
            r["_pct"] = 0.0
        pcts = percentile_ranks([float(r["score"]) for r in scored])
        for r, p in zip(scored, pcts):
            r["_pct"] = p
        if len(scored) < len(recs):
            log.warning("%s: %d records have no score and rank at the bottom", source, len(recs) - len(scored))


def latest_activity(members: list[dict]) -> datetime | None:
    dates = []
    for m in members:
        d = parse_date(m.get("last_activity")) or parse_date(m.get("created_at"))
        if d:
            dates.append(d)
    return max(dates) if dates else None


def threshold_tier(members: list[dict], thresholds: dict, field: str = "score") -> int:
    """Search mode: 2 if any member's raw `field` value (score, or comments for comment_thresholds)
    reaches its source's `strong` threshold, 1 if any reaches `moderate`, else 0. A source with no
    thresholds configured contributes 0."""
    tier = 0
    for m in members:
        t = thresholds.get(m["source"])
        if not t or m.get(field, "") == "":
            continue
        value = float(m[field])
        if value >= float(t["strong"]):
            tier = max(tier, 2)
        elif value >= float(t["moderate"]):
            tier = max(tier, 1)
    return tier


def search_tier(members: list[dict], scoring: dict) -> int:
    """Search mode (issue #66): the higher of the score tier (scoring.source_thresholds) and the
    comment tier (scoring.comment_thresholds). label_for still applies the activity rule and label_caps."""
    return max(threshold_tier(members, scoring.get("source_thresholds") or {}),
               threshold_tier(members, scoring.get("comment_thresholds") or {}, field="comments"))


# Statuses that mean an idea is still being asked for (IdeaExchange's main statuses, matched ignoring case).
# Used with scoring.strong_without_activity: a Delivered or Archived idea is not an open problem; a Partial
# one (Delivered, sub-status Partial, set by import_ideaexchange.search) still is.
OPEN_STATUSES = ("open", "in development", "partial")  # partial: Delivered only in part (issue #102)


def activity_waived(members: list[dict], scoring: dict) -> bool:
    """Search mode (issue #31): True when a member from a source in scoring.strong_without_activity
    reaches its own `strong` threshold while its status is still open (OPEN_STATUSES). Such a source
    has no activity date to check (the IdeaExchange CSV holds posted dates only), so the 24-month rule
    cannot apply; votes alone may make the row Strong. Every other source keeps the activity rule."""
    waived = {str(s).strip().lower() for s in scoring.get("strong_without_activity") or []}
    if not waived:
        return False
    thresholds = scoring.get("source_thresholds") or {}
    for m in members:
        if m["source"].lower() not in waived or m["score"] == "":
            continue
        if str(m.get("status") or "").strip().lower() not in OPEN_STATUSES:
            continue
        t = thresholds.get(m["source"])
        if t and float(m["score"]) >= float(t["strong"]):
            return True
    return False


def label_for(source_count: int, top_pct: float, months_since: float | None, sources: list[str], scoring: dict,
              tier: int | None = None, waive_activity: bool = False) -> str:
    """Sweep mode (tier None): score strength comes from the percentile within the source.
    Search mode: it comes from the threshold tier (see threshold_tier). The rest is shared.
    waive_activity (search mode, see activity_waived) lets a strong score count without recent activity."""
    recent = waive_activity or (months_since is not None and months_since <= float(scoring["strong_activity_months"]))
    if tier is None:
        strong_score = top_pct >= float(scoring["strong_percentile"])
        moderate_score = top_pct >= float(scoring["moderate_percentile"])
    else:
        strong_score = tier >= 2
        moderate_score = tier >= 1
    if source_count >= 2 or (strong_score and recent):
        label = "Strong"
    elif moderate_score:
        label = "Moderate"
    else:
        label = "Anecdotal"
    # A row whose every source is capped can't rise above the lowest cap.
    caps = scoring.get("label_caps") or {}
    if sources and all(s in caps for s in sources):
        cap = min((caps[s] for s in sources), key=LABELS.index)
        if LABELS.index(label) > LABELS.index(cap):
            label = cap
    return label


def status_weight(status: str, scoring: dict) -> float:
    """Multiplier for the row's status (config scoring.status_weights, matched ignoring case).
    No table, or a status not in it, means the `default` weight (1.0 if that is missing too)."""
    weights = {str(k).strip().lower(): float(v) for k, v in (scoring.get("status_weights") or {}).items()}
    default = weights.get("default", 1.0)
    return weights.get(str(status or "").strip().lower(), default)


def default_kinds() -> dict[str, str]:
    """Source name -> kind, from each search source module's KIND (ppf.SOURCES). Imported here, not at
    the top, because ppf imports this module."""
    import ppf
    return ppf.source_kinds()


def best_member(members: list[dict]) -> dict:
    """The record a row shows: highest percentile, then highest raw score, then URL."""
    return max(members, key=lambda m: (m["_pct"], m["score"] if m["score"] != "" else -1, m["url"]))


def score_group(g: Group, scoring: dict, as_of: datetime, mode: str = "sweep") -> dict:
    """g.kind (search mode, issue #67, set by rank()) is the row's kind; None (sweep mode) adds no kind."""
    members = g.members
    best = best_member(members)
    sources = sorted({m["source"] for m in members})
    top_pct = best["_pct"]
    latest = latest_activity(members)
    months = months_between(latest, as_of) if latest else None
    kind = g.kind

    half_life = float(scoring["recency_half_life_months"])
    if kind == "adoption" and months is not None:
        # Stars count people who use a tool, and a finished tool needs no pushes: a 67k-star repository
        # pushed 14 months ago is not weaker evidence than a 26k-star one pushed last week (issue #67).
        # An undated row still gets missing_date_weight below.
        recency = 1.0
    else:
        recency = 0.5 ** (months / half_life) if months is not None else float(scoring["missing_date_weight"])
    comments = max((m["comments"] for m in members if m["comments"] != ""), default="")
    comment_bonus = min(float(scoring["comment_bonus_cap"]), float(scoring["comment_bonus_scale"]) * math.log1p(comments)) if comments != "" else 0.0
    cross_bonus = float(scoring["cross_source_bonus"]) * (len(sources) - 1)
    status = best.get("status", "")
    if kind == "adoption" and not status and months is not None \
            and months >= float(scoring.get("adoption_stale_months", 24)):
        status = "stale"  # no decay, so say it instead; `archived` is kept as it is
    final = (top_pct * recency + comment_bonus + cross_bonus) * status_weight(status, scoring)
    tier = search_tier(members, scoring) if mode == "search" else None
    waive = activity_waived(members, scoring) if mode == "search" else False
    label = label_for(len(sources), top_pct, months, sources, scoring, tier, waive)
    repeated = max((m.get("_repeated", 0) for m in members), default=0)
    if repeated:
        # Issue #74: one text posted N times is one voice, so the row never rises above Anecdotal, unless the
        # same item was also found in another source (the 2+ sources rule wins there).
        status = f"{status}; repeated ({repeated})" if status else f"repeated ({repeated})"
        if len(sources) == 1:
            label = "Anecdotal"

    row = {
        "title": best["title"],
        "best_url": best["url"],
        "source_count": len(sources),
        "sources": ";".join(sources),
        "top_normalized_score": round(top_pct, 4),
        "raw_score": best["score"],
        "comments": comments,
        "latest_activity": latest.date().isoformat() if latest else "",
        "status": status,
        "evidence_label": label,
        "final_score": final,  # rounded in rank() after sorting, so tiny scores still order correctly
    }
    if kind is not None:
        row["kind"] = kind
    return row


def default_source_names() -> set[str]:
    """Every search source module's SOURCE (ppf.SOURCES): the names the scoring tables may use."""
    import ppf
    return ppf.source_names()


# The scoring tables keyed by source name (issue #72: a misspelled name there was ignored without a word).
SOURCE_KEYED_TABLES = ("source_thresholds", "comment_thresholds", "label_caps", "strong_without_activity",
                       "repeated_text_sources")


def check_source_names(scoring: dict, known: set[str]) -> None:
    """Stop with a message naming the bad key when a scoring table names a source no module declares."""
    for key in SOURCE_KEYED_TABLES:
        table = scoring.get(key) or {}
        names = table.keys() if isinstance(table, dict) else table if isinstance(table, list) else []
        for name in names:
            if name not in known:
                raise SystemExit(f"config.yaml scoring.{key} names {name!r}, which is not a source; "
                                 f"use one of {', '.join(sorted(known))}")


def validate_scoring(scoring: dict, known_sources: set[str] | None = None) -> list[re.Pattern]:
    """Catch config typos early with a message that names the bad value.
    Returns the compiled drop_title_patterns so a bad regex is reported before any work.
    With known_sources (ppf.py search and sweep pass every module's SOURCE), the source names in the
    tables are checked too; rank() and the tests leave it out, so made-up names in test tables still work."""
    for source, cap in (scoring.get("label_caps") or {}).items():
        if cap not in LABELS:
            raise SystemExit(f"config.yaml scoring.label_caps.{source} is {cap!r}; must be one of {LABELS}")
    for key in ("source_thresholds", "comment_thresholds"):
        table = scoring.get(key) or {}
        if not isinstance(table, dict):
            raise SystemExit(f"config.yaml scoring.{key} must be a map of source: {{moderate: <number>, strong: <number>}}, got {table!r}")
        for source, t in table.items():
            try:
                moderate, strong = float(t["moderate"]), float(t["strong"])
            except (KeyError, TypeError, ValueError):
                raise SystemExit(f"config.yaml scoring.{key}.{source} must be {{moderate: <number>, strong: <number>}}, got {t!r}") from None
            if strong < moderate:
                raise SystemExit(f"config.yaml scoring.{key}.{source}: strong ({strong:g}) is below moderate ({moderate:g})")
    for status, w in (scoring.get("status_weights") or {}).items():
        try:
            if float(w) < 0:
                raise ValueError
        except (TypeError, ValueError):
            raise SystemExit(f"config.yaml scoring.status_weights.{status} is {w!r}; must be a number >= 0") from None
    stale = scoring.get("adoption_stale_months", 24)
    if isinstance(stale, bool) or not isinstance(stale, (int, float)) or stale <= 0:
        raise SystemExit(f"config.yaml scoring.adoption_stale_months is {stale!r}; must be a number of months above 0")
    waived = scoring.get("strong_without_activity") or []
    if not isinstance(waived, list) or not all(isinstance(s, str) and s.strip() for s in waived):
        raise SystemExit(f"config.yaml scoring.strong_without_activity must be a list of source names (one `- name` per line), got {waived!r}")
    repeated = scoring.get("repeated_text_sources") or []
    if not isinstance(repeated, list) or not all(isinstance(s, str) and s.strip() for s in repeated):
        raise SystemExit(f"config.yaml scoring.repeated_text_sources must be a list of source names (one `- name` per line), got {repeated!r}")
    if known_sources is not None:
        check_source_names(scoring, known_sources)
    compile_patterns(scoring, "keep_title_patterns")
    return compile_patterns(scoring, "drop_title_patterns")


def compile_patterns(scoring: dict, key: str) -> list[re.Pattern]:
    """scoring.<key> (drop_title_patterns, or keep_title_patterns from an --intent preset) compiled, matched
    anywhere in the title, ignoring case. A malformed list stops the run with a message naming the entry."""
    raw_patterns = scoring.get(key) or []
    if not isinstance(raw_patterns, list):
        raise SystemExit(f"config.yaml scoring.{key} must be a list of strings (one `- \"pattern\"` per line), got {raw_patterns!r}")
    patterns = []
    for i, pat in enumerate(raw_patterns):
        # A blank `-` line reads as None and an empty string matches every title: both are mistakes.
        if not isinstance(pat, str) or not pat.strip():
            raise SystemExit(f"config.yaml scoring.{key} entry {i + 1} is {pat!r}; each entry must be a non-empty string")
        try:
            patterns.append(re.compile(pat, re.IGNORECASE))
        except re.error as e:
            raise SystemExit(f"config.yaml scoring.{key} entry {i + 1} ({pat!r}) is not a valid regular expression: {e}") from None
    return patterns


def sort_key(row: dict, mode: str) -> tuple:
    """The one place the row order is decided (rank() sorts on it before rounding final_score).
    Sweep: final score, highest first. Search: kind first (issue #67), then evidence label (issue #66) (Strong, Moderate,
    Anecdotal), then final score. final_score is a percentile within its own source, so on its own it
    put the top of 20 weak Bluesky posts above a 682-upvote Reddit post; labels come from raw per-source
    thresholds, so sorting on them first keeps strong evidence on top. Title and URL break ties."""
    tail = (-row["final_score"], row["title"].lower(), row["best_url"])
    if mode == "search":
        # Issue #67: rows are grouped by kind first (common.KINDS order), so each kind is ranked on its own.
        return (kind_index(row.get("kind")), -LABELS.index(row["evidence_label"])) + tail
    return tail


def kind_index(kind: str | None) -> int:
    """Position of a kind in common.KINDS; no kind is 0 (one block), an unknown kind sorts last."""
    if kind is None:
        return 0
    order = list(KINDS)
    return order.index(kind) if kind in order else len(order)


def rank(records: list[dict], scoring: dict, as_of: datetime | None = None, mode: str = "sweep",
         kinds: dict[str, str] | None = None) -> tuple[list[dict], list[dict]]:
    """Pure function: records in, (ranked rows, merge log) out. Used by main(), ppf.py and the tests.
    mode is "sweep" (percentile labels) or "search" (threshold labels); see the module docstring.
    kinds (search mode only) maps source name -> kind; None means every module's KIND (default_kinds).
    In search mode `rank` counts from 1 inside each kind. Sweep mode ignores kinds."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, got {mode!r}")
    patterns = validate_scoring(scoring)
    keep = compile_patterns(scoring, "keep_title_patterns")
    records = [dict(r) for r in records]  # don't mutate the caller's data
    merge_log: list[dict] = []
    records = drop_by_title(records, patterns, merge_log, keep)  # first, so dropped rows affect nothing below
    if mode == "search":
        # Before the percentiles, so copies of one comment do not push the source's other rows down.
        # Search mode only: sweep mode is frozen (issue #74).
        records = collapse_repeated(records, scoring.get("repeated_text_sources") or [], merge_log)
    if as_of is None:
        # Unparseable fetched_at values are skipped; max() over a datetime and None raises TypeError (#56).
        fetched = [d for d in (parse_date(r.get("fetched_at")) for r in records) if d is not None]
        if len(fetched) < len(records):
            log.warning("rank: %d of %d records have an unparseable fetched_at; ignored for the reference time",
                        len(records) - len(fetched), len(records))
        as_of = max(fetched, default=None) or datetime.now(timezone.utc)
    add_percentiles(records)
    groups = dedupe(records, scoring, merge_log)
    if mode == "search":
        kinds = default_kinds() if kinds is None else kinds
    else:
        kinds = None  # sweep output is unchanged (issue #67)
    for g in groups if kinds is not None else ():
        # A row merged from several sources takes the first of their kinds in block order (common.KINDS):
        # a GitHub issue merged with a Hacker News story of the same title stays a complaint. Choosing by
        # the best record would compare raw scores in different units (points against reactions) whenever
        # both records top their own source. A source missing from the map counts as complaint, the kind
        # every row had before #67.
        g.kind = min((kinds.get(m["source"], "complaint") for m in g.members), key=kind_index)
    rows = [score_group(g, scoring, as_of, mode) for g in groups]
    # Sort on the exact score, then round for output. Rows older than about 15 years (IdeaExchange ideas
    # from 2006) score under 0.00005; rounding first tied them all at 0.0 and ranked them by title (issue #31).
    rows.sort(key=lambda r: sort_key(r, mode))
    per_kind: Counter = Counter()
    for r in rows:
        per_kind[r.get("kind")] += 1
        r["rank"] = per_kind[r.get("kind")]
        r["final_score"] = round(r["final_score"], 4)
    return rows, merge_log


# ---------- IO ----------

def load_records(paths: list[str]) -> list[dict]:
    records = []
    for p in paths:
        if not (ROOT / p).exists():
            log.warning("missing %s (collector not run yet?), skipping", p)
            continue
        n_bad = 0
        for rec in read_jsonl(p):
            problems = validate_record(rec)
            if problems:
                n_bad += 1
                continue
            records.append(rec)
        log.info("loaded %s (%d invalid skipped)", p, n_bad)
    return records


def write_csv(path: str, rows: list[dict], columns: list[str]) -> None:
    full = ROOT / path
    full.parent.mkdir(parents=True, exist_ok=True)
    with open(full, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def main() -> int:
    setup_logging()
    cfg = load_config()
    validate_scoring(cfg["scoring"], default_source_names())
    records = load_records(cfg["paths"]["sources"])
    if not records:
        print("No records found. Run a collector first (see README).")
        return 1
    rows, merge_log = rank(records, cfg["scoring"])

    out_dir = cfg["paths"]["output_dir"]
    write_csv(f"{out_dir}/ranked.csv", rows, RANKED_COLUMNS)
    write_csv(f"{out_dir}/merge_log.csv", merge_log, MERGE_LOG_COLUMNS)

    per_source = Counter(r["source"] for r in records)
    labels = Counter(r["evidence_label"] for r in rows)
    dropped = sum(1 for m in merge_log if m["reason"] == "dropped_title_pattern")
    log.info("records per source: %s", dict(per_source))
    log.info("%d records -> %d ranked rows, %d merges and %d drops logged", len(records), len(rows), len(merge_log) - dropped, dropped)
    log.info("labels: %s", dict(labels))
    log.info("wrote %s/ranked.csv and %s/merge_log.csv", out_dir, out_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
