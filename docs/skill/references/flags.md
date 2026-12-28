<!-- Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
     or distribute this software without written permission. -->

# Search words and flags: full reference

Read this before you pass `--since`, `--repos`, `--title-only`, `--site`, `--subreddits` or `--apps` (SKILL.md only names the flags since issue #169; the table under "Flags" has each one in full), when the header shows the wrong site, subreddits or apps, or when a search found nothing.

## What each source matches the words against

- Hacker News, GitHub (issues and Discussions) and Stack Exchange all match the **title only** (every word must be in the title, in any order), so pick words a frustrated person would put in a title. On Stack Exchange a word that names the site being searched (`salesforce` on salesforce.stackexchange.com, `cooking` on cooking.stackexchange.com) is left out of the match, because titles there rarely repeat it; the header says so. Skip filler ("how to", "problem with"). Reddit matches title and post text, inside a few subreddits picked from the question (see `--subreddits`). Bluesky matches the post text across all of Bluesky, so plain everyday words (`running shoes blisters`) work there. YouTube matches videos, not comments: the words pick the top 5 videos (as a YouTube search would) and the rows are those videos' most relevant comments, so use words that name the topic of a video (`best running shoes 2026`), and expect comments about anything said in it. GitHub repositories (`gr`) match the words in a repository's name, description and topics, not its README (checked 2026-12-05), and forks are left out, so use the words a project would put in its one-line description (`design skill claude`, `salesforce flow`).

## Flags

| Flag | What it does | Default |
|---|---|---|
| `--intent supply,howto` | What kind of research question this is: `pain`, `demand`, `supply`, `howto`, `compare`, `product`, `trend` (see "Choosing the intent" in SKILL.md). Picks the sources, may change how a status weighs (`howto`: `answered` is not weighed down), turns on `--trend` (`trend`), and prints an `Intent: ...` line in the header with what Strong means. Several intents ask the union of their sources. | none: `hn,gh,se`, no legend |
| `--sources hn,gh,se,rd,bs,yt,as,gd,gr,ie` | Which sources to ask. `hn` Hacker News, `gh` GitHub issues, `gd` GitHub Discussions through GitHub's GraphQL API (needs the same token as `gh`; not in the default list: upvotes run low and most projects keep Discussions off, see `sources.md`; add it for developer tools and open-source projects), `se` Stack Exchange (one site, picked from the question), `rd` Reddit through the Arctic Shift archive (not in the default list: its scores are stale, see `sources.md`), `bs` Bluesky through its public API (not in the default list: likes measure a post's spread, see `sources.md`; add it for general topics such as shoes, cooking, clothes or benefits), `yt` YouTube comments through YouTube Data API v3 (not in the default list: it needs Sean's key and spends a daily quota, see `sources.md`; add it for topics people talk about under videos: gear, shoes, cooking, clothes), `as` App Store customer reviews through Apple's public iTunes Search API and review feed (keyless; not in the default list: one app's reviews describe one product, see `sources.md`; add it for consumer apps and products), `gr` GitHub repositories through the REST search API, most starred first (same token as `gh`; not in the default list: stars measure interest or use, not a problem, see `sources.md`; add it to find free tools, skill packs and open-source projects), `ie` the saved IdeaExchange ideas, titles and texts (local; `ppf.py ideas search` has filters and prints the texts; `--since` is not applied to it, the header says so, and the word `salesforce` in the question is skipped for it). Replaces the `--intent` sources when both are given. | the `--intent` sources, else `hn,gh,se` from config.yaml |
| `--since 24m` | How far back. `24m` months, `30d` days, `8w` weeks, `2y` years, or `YYYY-MM-DD`. For GitHub issues and Discussions this is a window on activity, and for GitHub repositories a window on the last push (`pushed:>=`); for Hacker News, Stack Exchange, Reddit and Bluesky it is on the posting date, for YouTube on the video's publish date, and for the App Store on the review's date (its last edit), so an old question that is still active does not appear. Not applied to `ie`. | `24m` |
| `--format compact` | One line per row (label, source, score with its unit, date, status, title and link, pipe-separated), no snippet, after the same header (source line, trend lines, note, attribution). `-` is a field the source did not give; a pipe in a title is printed as `/`. Prefer this. | `md` |
| `--format json` | JSON instead of markdown. Use when you need to compute with the rows. | `md` |
| `--trend` | One header line per source counting its records per half-year inside the window, every half-year from the `--since` date to today, zeros included: `reddit: 2024H2 12, 2025H1 31, 2025H2 44` (H1 is January to June, H2 July to December). Placed by posting date, else last activity; records with no date or dated before the window are counted at the end as `outside the window or undated N`. Add it for "is this growing", "is this new", "is it getting worse". The numbers are counts of matching records, nothing more: say "mentions rose from 12 to 44 per half-year in r/salesforce", not "the problem is growing", unless the user asks you to interpret, and then say which is which. | off |
| `--limit 10` | Rows to print in each kind's block. | `30` |
| `--refresh` | Fetch again instead of using the cache. The same words and flags within 24 hours are served from the local store with no requests. Only use this when the user asks for fresh data. | off |
| `--repos owner/name,owner/other` | GitHub issues and Discussions: search just these repos instead of all of GitHub. All repos go into one query, so the cost is one request per page; a long list fails when the query passes GitHub's 256-character limit. GitHub repositories (`gr`, issue #96): look each named repository up directly instead of the word search, one core request each (no 256-character limit), returned as normal `gr` rows with stars, created and last-push dates and `archived`/`stale` status, whatever `--since` says. A name that does not exist gets the header note `github_repos: owner/name not found.` and the others still print. Use it when you already know the tools to compare. | all of GitHub |
| `--title-only` / `--no-title-only` | Hacker News only: match the title only (the default), or the story text too. Text matching is noisier. When the default title-only search finds nothing, the tool asks once more with title and text above the same 10 points and the header says `hackernews found 0 titles; searched title and text (points > 10) and found N`; those rows are looser matches, so read the titles. Neither flag retries. | title only |
| `--site cooking` | Stack Exchange only: which site to search, by its API name. Without it the tool picks the site from the question with the `stackexchange.sites` map in config.yaml (a topic word that appears in the question as a whole word, ignoring case). As shipped the map covers these sites: **cooking** (`cooking`, `recipe`, `recipes`, `bread`, `baking`), **fitness** (`running`, `workout`, `gym`), **money** (`money`, `budget`, `tax`, `taxes`), **diy** (`home repair`, `plumbing`), **travel** (`travel`, `flight`, `flights`, `visa`), **law** (`law`, `legal`, `lawyer`), **parenting** (`parenting`), **gardening** (`garden`, `gardening`), **outdoors** (`hiking`, `camping`), **bicycles** (`bike`, `bikes`, `bicycle`, `cycling`) and **salesforce** (`salesforce`, `sfdc`, `apex`, `soql`, `lwc`, `trailhead`, `flow`). When several words match, the first key in the map's order wins (`flow` is last, so `cash flow budget` goes to money). No match means Stack Exchange is skipped, and the header says `stackexchange skipped: no word in stackexchange.sites matched the question; pass --site <name> to ask it`. For any other topic, or when the header shows the wrong site, pass `--site` with the site's API name: the first part of its web address for almost every site (`--site diy` for diy.stackexchange.com, `--site stackoverflow` for stackoverflow.com, `--site serverfault`, `--site superuser`, `--site askubuntu`, `--site workplace`, `--site ux`, `--site webmasters`, `--site pets`); the full list of 200 is at https://api.stackexchange.com/2.3/sites (the `api_site_parameter` field). | picked from the question |
| `--subreddits sysadmin,devops` | Reddit only: which subreddits to search. Without it the tool picks them from the question: first the `reddit.topics` map in config.yaml (whole words, ignoring case: `running` gives r/running and r/RunningShoeGeeks, `va claim` or `veterans` gives r/VeteransBenefits and r/Veterans, `salesforce` gives the three Salesforce subreddits, `chrome extension` gives r/chrome_extensions and r/chrome, `dashboard` r/PowerBI and r/tableau, `design` r/UXDesign, r/userexperience and r/web_design, `ui` r/UI_Design and r/UXDesign; those four broad words count only when no other topic key matched), else the archive's subreddit name search (the largest public subreddits whose name matches a question word, at most 3, 10,000+ subscribers); when none of these gives a subreddit Reddit is skipped and the header says why (`reddit skipped: no topic in config.yaml matched and ...; pass --subreddits <names> to ask it`). The header says which subreddits were searched and which step chose them; when the guess is wrong, run again with this flag. The archive has no all-of-Reddit keyword search, so each subreddit is one request. | picked from the question |
| `--apps 426826309,387771637` | App Store only: which apps to read, by app id (the number after `id` in an apps.apple.com link). Without it the iTunes Search API picks up to 3 apps from the words; Apple matches loosely, so the header names the apps read and why, and when they are wrong, run again with this flag. | picked from the question |

## Moved from the skill's main file (issue #169)

These parts were in the skill's main file until issue #169 and are here word for word. The short flags table that was there is not repeated: every row is in the table under "Flags" above, in full.

### A product with no App Store app

For a browser extension, or any product with no App Store app, do not use `as`: Apple then reads reviews of other apps whose names match loosely. Pass `--sources gh,gd,rd` instead, with `--repos` (the product's GitHub repository) and/or `--subreddits` (its subreddit), for example `--intent product --sources gh,gd,rd --subreddits chrome_extensions`.

### Leaving "vs" out of the words

Leave "vs" out of the words: ask `hoka brooks`, not `hoka vs brooks`. Most posts do not say "vs", so it cuts the matches (on 2026-12-06 Bluesky found 1 post with it, 86 without).

### Long questions

Hacker News, GitHub issues, Discussions and Stack Exchange match the **title only**, and every word must be in it, so pick words a frustrated person would put in a title. When the words (the config `topic` word not counted) are more than 4 and one of these sources is asked, the header says so: `note: 6 words; hn, se match titles that contain every word, so long questions find little. Try 2 to 4 words.` Ask again with fewer words. Reddit matches title and text inside a few subreddits; Bluesky matches post text; `yt` words pick videos, not comments; `gr` matches a repository's name, description and topics.

### The `demand` intent and IdeaExchange

`ie` is Salesforce's IdeaExchange, asked only when the question has a word from `ideaexchange.match_words`, such as `salesforce`; otherwise the header says `ideaexchange skipped: no IdeaExchange topic word in the question ...`

### Change over time

Add `--trend` when the question is about change over time ("is this growing", "is this new", "is it getting worse", "has it died down").

### Questions it answers

- Is this a real problem, and how big? "Do people actually have trouble with X?", "Is X a real pain point?"
- Is there demand? "Is there demand for a tool that does X?", "Would people pay for X?"
- What exists and gets used? "What's the best free tool for X?", "What do people use for X?", free skill packs, templates, curated lists.
- How do people do it? "How do people usually do X?", "Best practice for X?"
- Which is better? "X vs Y?", "Alternatives to X?", "What do people switch to from X?"
- What do users say about one product? "What do users say about Strava?", "Complaints about the X app?"
- Is interest changing? "Is interest in X growing?", "Is X new, or dying down?"

### Sources for the topic

- Developer tool or open-source project: add `gd` (GitHub Discussions), for example `--sources hn,gh,gd,se`.
- Free tools, skill packs, templates or curated lists people use: add `gr` (GitHub repositories, most starred first), for example `--sources gh,gr`.

The presets live in `config.yaml` under `search.intents`; do not edit them from another project.

`--sources` replaces the sources (for example `--intent howto --sources se,rd,bs` for a non-software how-to) but keeps the intent's weights, trend lines and legend. An unknown intent stops with exit code 2 and lists the valid names.

### An example command

For example `ppf.py search "dashboard design skill" --intent supply,howto --format compact`.

### What the compact header holds

A header (the source line, the long-question note when the words are more than 4, the add-topic line when `ie` found fewer than 3 ideas, the trend lines when `--trend` was given, the note and the attribution lines), then one block per kind, each ranked and cut at `--limit` on its own:

### `doctor` and `history`

It takes a few seconds, stores nothing, and prints `source (name) | OK/FAIL/SKIP | checked | detail | ms`. FAIL means a search would fail there now; SKIP means a key is missing. Tell the user which sources are down, search with the rest (`--sources`), and do not try to fix or create keys yourself.

lists past searches, newest first (`--limit 50` for more): `date | query | sources | since | records`. Check it before a search when the user may have asked before. The same words and flags within 24 hours are answered from the cache anyway.

### The other formats in short

`--format md` gives each result three lines: the rank and link; the label, source, score, comment count, date and status; and the first 160 characters of the post. `--format json` prints one object with `meta` and `rows`. Read `references/output.md` ("Reading the markdown output", "Reading the JSON output") before you use either: it has an example, every field and every JSON key.
