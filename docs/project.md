<!-- Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
     or distribute this software without written permission. -->

# Project reference

Read this when you need the file layout, the contract a new source module must meet, the sweep theme step or the backlog. These parts were in `CLAUDE.md` until issue #168 and are here word for word. `CLAUDE.md` keeps the rules every session needs.

## Goal

An on-demand evidence tool. A Claude session in any project, or Sean at the keyboard, asks one question:

```
python ppf.py search "<words>" [--intent pain,demand,supply,howto,compare,product,trend]
```

and gets back real user discussion about it, with vote counts, from free APIs: Hacker News, GitHub issues and Discussions, Stack Exchange, Reddit (through the Arctic Shift archive), Bluesky, YouTube comments, App Store reviews and saved IdeaExchange ideas, plus GitHub repositories with their stars (what people use, not what they complain about). Every result carries its score, comment count, date, status and link, ranked and labeled so a widely felt pain point stands apart from one person's gripe. The point is to answer research questions with links and numbers, then learn or build something from it: "is this a real problem, and how big?" first, and since issue #68 (Sean's decision 2026-12-05: a research tool that keeps its name) also demand, what people use (supply), how-to, compare, one product's users and trend, chosen with `--intent`.

The original batch mode stays as **sweep mode** (`python ppf.py sweep`): scan a whole topic and write `data/output/ranked.csv` plus a hand-written `themes.md`. Sweep is frozen (Sean, 2026-12-06, issue #74): legacy, kept working, no new work, and no new source gets a sweep path.

Delivery is the command line plus a Claude skill (`docs/skill/SKILL.md`, installed at `~/.claude/skills/pain-point-finder/`). No MCP server.

## Target topic

Default topic for sweep mode: **Salesforce** (admins, developers, Flow, reports, data export).
The topic, keywords, repos, thresholds and weights live in `config.yaml` so they change without editing code.

## File layout

```
ppf.py                   the command line: search (sources fetched in parallel, one thread each), history, doctor and sweep
doctor.py                `ppf.py doctor`: one cheap check per source (key and endpoint), in parallel, nothing stored
store.py                 SQLite evidence store (data/evidence.db, gitignored)
config.yaml              search defaults, topic, keywords, repos, scoring
.env                     API keys (never committed); .env.example lists the names
common.py                shared helpers: retry, delays, record format, JSONL
collect_hn.py            Hacker News: sweep collector and search()
collect_gh.py            GitHub issues: sweep collector and search()
collect_gh_discussions.py GitHub Discussions via the GraphQL API: search() only, upvotes as the score
collect_gh_repos.py      GitHub repositories via the REST search API: search() only, stars as the score
collect_se.py            Stack Exchange: sweep collector and search(); --check-key tests the key
collect_reddit.py        Reddit via the Arctic Shift archive: sweep collector and search(); no key
collect_bluesky.py       Bluesky via the public AppView API: sweep collector and search(); no key
collect_youtube.py       YouTube comments via YouTube Data API v3: sweep collector and search(); --check-key tests the key
collect_appstore.py      App Store customer reviews via the iTunes Search API and review feed: sweep collector and search(); no key
extension/               Chrome extension (issue #102): Sean exports an open IdeaExchange list or idea to CSV
import_ideaexchange.py   Local IdeaExchange search and merge
idea_db.py               data/ideaexchange.db (gitignored): saved ideas, full-text search (#119)
idea_review.py           `ppf.py ideas search`, `status` and `review` (Excel, idea_workbook.py) work offline; `refresh`, `pull` and `read` (#152) read live (collect_ideaexchange.py)
merge_and_score.py       dedupe, normalize, weight, label
docs/sources.md          every source in full: endpoints, settings, rate limits, terms, rejected routes
docs/scoring.md          ranking, labels, kinds, intents and output in full
docs/project.md          this file: goal in full, file layout, module contract, theme step, backlog
docs/measurements/       live measurements behind a config value (#93)
docs/skill/              the Claude skill: SKILL.md plus references/ (keep ~/.claude/skills/pain-point-finder/ identical)
tests/                   unittest suite
.github/workflows/tests.yml  GitHub Actions: runs the unittest suite on every PR to main
.claude/agents/tester.md the tester agent: acceptance tests from an issue's "Done when" lines, run before a PR opens
data/raw/                one JSONL file per source (gitignored)
data/output/             ranked.csv, merge_log.csv, themes.md
README.md                how to run it, in plain steps
```

## Search source modules

A search source is a module with `SOURCE`, `KIND` (one of `common.KINDS`, issue #67: `complaint` for gh, gd, ie, as, rd; `question` for se; `adoption` for gr; `discussion` for hn, bs, yt (bs and yt since issue #74)) and `search(session, cfg, query, since, **options)` returning validated records, registered in `ppf.SOURCES` and `ppf.UNITS`. A module may also define `ATTRIBUTION`, a sentence `ppf.py` prints with every result that includes the source (required for Stack Exchange), and `LOCAL = True` when it reads a file in the repo, so `ppf.py` reads it on every search instead of serving the 24-hour cache (IdeaExchange), and `MATCH_WORDS_SECTION` (with `MATCH_WORDS_LABEL`), a config section whose `match_words` list says which questions fit it when an intent names it (IdeaExchange, issue #74). A `search()` with nothing to ask for the question (no site, no subreddit, no key) raises `common.SourceSkipped` with its header sentence instead of returning an empty answer (issue #80).

## Installing the skill

`docs/skill/` is the source of the skill and `~/.claude/skills/pain-point-finder/` is the installed copy. When any file in `docs/skill/` changes, copy the whole folder in the same PR's session so the two stay identical: `Copy-Item docs\skill\* "$HOME\.claude\skills\pain-point-finder\" -Recurse -Force`. If you delete or rename a file, delete the old one from the installed copy too. `tests/test_short_docs_acceptance.py` compares the two folders.

The comparison is byte for byte. `.gitattributes` keeps `docs/skill/` on LF line endings in every checkout, so a plain copy matches on Windows too. Copy from a checkout that is level with `origin/main`.

## Theme step (sweep mode)

After a sweep, read the top 100 rows of `ranked.csv`. Group them into problem themes. For each theme write:
- one-line problem statement
- top 3 evidence links with their scores
- evidence label
- whether the vendor may have already fixed it (check IdeaExchange status or release notes if possible; say "not checked" if you didn't)

Save as `data/output/themes.md`. Mark each item complaint, request, how-to or news. Separate facts from interpretation.

## Backlog

Long-range items. Open an issue when one is about to start.

- Reddit comments (not just posts) from Arctic Shift, if post-level evidence turns out too thin. Watch for the archive stopping after March 2027.
- A simple dashboard view of `ranked.csv`.
- Use the evidence store's pile: percentiles against every record ever fetched, and trend checks (is a complaint growing?). Today `data/evidence.db` is a 24-hour cache plus a log of every search run; the pile is intent in `store.py`, not a feature. Build this or trim the store to a cache.
- Search by URL: paste a Reddit thread link found anywhere (Google, a forum) and fetch that post from Arctic Shift by id with its real score, so it ranks alongside the other sources. Works around the archive's weak full-text search without touching reddit.com.
