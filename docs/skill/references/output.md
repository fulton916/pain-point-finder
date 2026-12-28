<!-- Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
     or distribute this software without written permission. -->

# Output: full reference

Read this when you need an exact field, header sentence, threshold or JSON key.

## Kinds and blocks

Every row has a **kind**, set by its source (issue #67), and the output prints one block per kind present, each under a `## <heading> (<kind>, N of M rows)` line, ranked 1, 2, 3... on its own and cut at `--limit` on its own:

| Kind | Heading | Sources | What the score counts |
|---|---|---|---|
| `complaint` | What people complain about or ask for | `gh`, `gd`, `ie`, `as`, `rd` | people who share a problem or want a change |
| `question` | What people ask how to do | `se` | people asking how to do something |
| `adoption` | What people use | `gr` | people who use or watch a tool (stars) |
| `discussion` | What people discuss | `hn`, `bs`, `yt` | attention a story, post or comment got (points, likes, comments) |

YouTube comments and Bluesky posts are discussion (issue #74): many are praise, jokes, news or promotion. Quote one as a complaint only when its text says so. Inside one YouTube or Bluesky result, the same text posted several times (the first 200 characters match once links, case, spacing and the video label are set aside) is folded into one row with the status `repeated (N)`, never above Anecdotal on its own: treat it as one voice, usually promotion, not N people.

Blocks come in that order. Adoption rows get no recency decay (stars do not fade, and a finished tool needs no pushes: a 67k-star repository pushed 14 months ago ranks above a 26k-star one pushed last week); instead a repository not pushed for 24+ months (`scoring.adoption_stale_months`) shows the status `stale`, and an archived one keeps `archived`. A row merged from sources of two kinds takes the first of them in block order (a GitHub issue merged with a Hacker News story stays a complaint). Sweep mode has no kinds. Report each block as what it is: a complaint block is evidence of a problem, a question block of a common how-to, an adoption block of what people use, a discussion block of attention. Do not add the blocks up into one measure of a problem.

The columns of the compact output mean what the markdown fields below mean: the label, the source (`github + ideaexchange` when two had it), the score in the source's unit, the latest activity date (the post date for sources without one), the status, the title and the link. `-` is a field the source did not give. There is no snippet: when you need to know what a post says, open the link or run the question again with `--format md`. The comment count is not in the compact line; use `--format md` or `json` when it matters (Reddit, where the archived score is stale).

## Trend lines

With `--trend`, the header holds a `Trend` line and then one line per source: `reddit: 2024H2 12, 2025H1 31, 2025H2 44`. Report them as counts of matching records per half-year, with the source and the window, and keep them apart from your interpretation. Only sources that answered get a line: a skipped or failed source has none, so a line of zeros means the source was asked and found nothing. A line like `reddit (partial: back to 2026-09-07): 2025H1 -, 2025H2 -, 2026H1 -, 2026H2 12` means the archive cut that window short: `-` marks half-years that were not searched, so never read the jump after them as growth; say the trend covers only the time since that date.

On a GitHub issues (`github`) trend line, the `outside the window or undated` count is mostly issues created before the window but still active inside it: `gh` picks issues by last activity, the trend counts them by creation date. It is not a sign of missing data.

## The header

With `--intent`, the line after the source line reads `Intent: supply, howto. supply: Strong = widely used (...). howto: Strong = a common question; ...`: what the labels mean for this question. The header says which sources answered, whether each came from the cache (`cache`) or the network (`fetched`), or failed (`failed: <reason>`), and how many rows were merged as duplicates or dropped as noise (Show HN launches and the like). When Reddit was asked, its part of the header also says which subreddits were searched and why: `reddit (100 records, fetched; reddit searched r/running, r/RunningShoeGeeks (topic map in config.yaml matched 'running'))`, or `reddit skipped: no topic in config.yaml matched and ...` when nothing chose a subreddit. Tell the user which subreddits were searched; if they do not fit, run again with `--subreddits`. In the same way, Stack Exchange's part of the header says which site was searched and why: `stackexchange (12 records, fetched; stackexchange searched cooking.stackexchange.com (site map in config.yaml matched 'bread'))` or `... (from --site)` (or `stackexchange skipped: no word in stackexchange.sites matched the question` when nothing chose a site), followed by `Left 'salesforce' out of the words to match: it names the site, ...` when a question word named the site. Tell the user which site was searched; if it does not fit the question, run again with `--site`. When Stack Exchange was asked, one more header line states that its content comes from the Stack Exchange Network under CC BY-SA 4.0. When Reddit was asked, a header line says the rows come from the Arctic Shift archive with scores as archived. When Bluesky was asked, its part of the header may say which host answered and that paging stopped after the first page (see "About the Bluesky source" in `sources.md`), and a header line says the rows come from the Bluesky public API and that likes measure spread. When YouTube was asked, a header line says the rows come from YouTube API Services and links to YouTube's Terms of Service and Google's Privacy Policy (YouTube's API terms require that line), and its part of the header says how many videos were read and the quota spent, or that it was skipped for a missing key. When the App Store was asked, its part of the header names the apps read and why (see "About the App Store source" in `sources.md`), and a header line says the rows come from Apple's public endpoints and that helpful votes count one app's readers. Pass these on: when you quote or summarize such a row to the user, name the source and keep the link.

## The three lines of a markdown result

Each result is three lines:

1. `N. **[title](url)**`: the rank and the link. Square brackets in titles are escaped with a backslash.
2. `**Label** · source · N reactions · N comments · date YYYY-MM-DD · status`, where:
   - **Label** is the evidence label. **Strong**: found in 2+ sources, or its raw score is at or above the source's `strong` threshold with activity in the last 24 months. **Moderate**: at or above the `moderate` threshold. **Anecdotal**: everything else. Thresholds live in `config.yaml` under `scoring.source_thresholds`; as of 2026-11-27 they are GitHub 5/20 reactions, GitHub Discussions 5/20 upvotes, Hacker News 50/150 points, Stack Exchange 3/8 votes (salesforce.stackexchange.com scores run low: its top questions of the last two years scored under 10), Reddit 10/50 upvotes (as archived, see `sources.md`), Bluesky 10/50 likes, YouTube 20/200 comment likes, App Store 5/25 helpful votes, GitHub repositories 100/1000 stars (set 2026-12-05), IdeaExchange 100/500 votes. Reddit and Hacker News rows can also reach a label by comment count (`scoring.comment_thresholds`, set 2026-12-05): Reddit 20/100 comments, Hacker News 50/150 comments; the row gets the higher of its score level and its comment level, so a Reddit post with 4 upvotes and 40 comments is Moderate. Hacker News rows alone are capped at Moderate because most hits are news, not complaints; Reddit rows alone are capped at Moderate because their scores are stale; Bluesky rows alone are capped at Moderate because likes measure how far a short post spread, not how many people share the problem; YouTube rows alone are capped at Moderate because comment likes count the viewers of one video who agreed; App Store rows alone are capped at Moderate because one app's reviews describe one product; GitHub repository rows alone are capped at Moderate because stars measure interest or use, not a shared problem (`scoring.label_caps`). IdeaExchange is the one exception to the activity rule (`scoring.strong_without_activity`): its CSV has posted dates only, so an idea whose status is Open or In Development is Strong on votes alone; a Delivered or Archived idea at the same votes is not.
   - **source** is `github`, `github_discussions`, `github_repos`, `hackernews`, `stackexchange`, `reddit`, `bluesky`, `youtube`, `appstore` or `ideaexchange`; two sources joined with ` + ` mean the same problem appeared in both.
   - The **score** uses the source's own unit: `reactions` (GitHub issues), `upvotes` (GitHub Discussions), `points` (Hacker News), `votes` (Stack Exchange question score, and IdeaExchange where 1 vote = 10 points), `upvotes` (Reddit, as archived), `likes` (Bluesky, and YouTube comment likes), `helpful votes` (App Store reviews), `stars` (GitHub repositories). Missing when the source gave none.
   - **comments** is the comment count. For Stack Exchange it is the answer count and is printed as `N answers`; for Bluesky and YouTube it is the reply count, printed as `N replies`. Missing when the source gave none.
   - **date** is the latest activity date (for YouTube, the comment's last update: its post date when never edited), or the post date for Hacker News, Reddit and Bluesky, which have no activity date, and the review's date (its last edit) for the App Store. `no date` when neither exists.
   - **status** is `open` or `closed` for GitHub issues, `answered` for a GitHub Discussion with an accepted answer or a Stack Exchange question the site marks as answered (absent otherwise), the IdeaExchange status (for example `Delivered`; its sub-status, such as `Partial` or `Not Planned`, prints on the line under the row), `archived` or `stale` (no push for 24+ months) for GitHub repositories, and absent for Hacker News, Reddit, Bluesky, YouTube and the App Store. Closed, answered, Delivered, Archived and Not Planned rows are ranked lower because the problem may already be solved or abandoned, but the label and score are shown unchanged.
3. The first 160 characters (`search.snippet_chars` in config.yaml) of the post body, as a snippet.

The order is the tool's ranking: one block per kind (see "Kinds and blocks"), and inside each block label first (all Strong rows, then Moderate, then Anecdotal), then inside each label score within this result set, recency, comments and status. So a Strong closed issue ranks above a Moderate open one, and inside one label a closed, answered or Delivered row sinks below an open one.

## JSON

`--format json` prints one object with two keys.

`meta`:

| Key | Meaning |
|---|---|
| `query`, `sources`, `since`, `since_date` | What was asked, which sources, and the cut-off as given and as a date. |
| `intents`, `legend`, `status_weights_changed` | Only with `--intent`: the intents in the order given, their legend lines (what Strong means), and the status weights they replaced (`{"answered": 1.0}` for `howto`). |
| `generated` | When, in UTC. |
| `requests_sent` | Network requests this run made. `0` means everything came from the cache. |
| `per_source` | One entry per source: `{"records": N, "from_cache": true/false}`, plus `"error": "<reason>"` when that source failed, or `"skipped": true` with a `note` when it had nothing to ask for this question: no Stack Exchange site or subreddit chosen, a missing key (`gd`, `yt`), or an intent named it but the question does not fit it (IdeaExchange without a topic word). Skipped is not a failure and is never cached. |
| `records`, `rows`, `shown` | Records fetched, rows after dedupe, rows printed (in all blocks together). |
| `kinds` | The kinds present, in block order, e.g. `["complaint", "adoption"]`. |
| `per_kind` | Per kind: `{"heading": "What people use", "rows": N, "shown": N}`, rows after dedupe and rows printed in that block. |
| `merges` | Rows merged as duplicates (same URL, or the same title in two different sources when it appears once in each; two rows from one source with different URLs are never merged, and a title that one source has twice or more never merges). |
| `dropped` | Rows removed as noise by `scoring.drop_title_patterns` (`supply` and `compare` keep `Show HN:` and `Launch HN:` posts). |
| `repeated`, `repeated_log` | Only when it happened: YouTube or Bluesky rows folded into another row of the same text (`repeated (N)`), and one entry per folded row. |
| `store_totals` | How many records the local store holds per source, in total. |
| `note` | Any source note first (which site Stack Exchange searched and why; which subreddits Reddit searched and why; a skipped subreddit; how many videos YouTube read and the quota spent, or that it was skipped for a missing key; which apps the App Store source read and why), then the ranking and labeling rules in one paragraph. Repeat it to the user when they ask how the order was decided. |
| `trend`, `trend_outside` | Only with `--trend`. `trend` is per source that answered (none for a skipped or failed source) an object of half-year labels to record counts, in order (`{"reddit": {"2024H2": 12, "2025H1": 31, "2025H2": 44}}`); `trend_outside` is per source the count of records with no date or dated outside the window. |
| `trend_partial` | Only with `--trend`, and only when a source's window was cut short: per source the date it reached back to (`{"reddit": "2026-09-07"}`). Half-years before that date were not searched, though `trend` still lists them as 0. |
| `attribution` | A list of sentences, one per source that requires credit or a caveat (Stack Exchange: CC BY-SA 4.0; Reddit: archive, scores as archived; Bluesky: public API, likes measure spread; YouTube: the terms line with links to YouTube's Terms of Service and Google's Privacy Policy; App Store: Apple's public endpoints, helpful votes count one app's readers; GitHub repositories: stars count people who starred a repository, evidence of interest or use, not of a problem). Empty when none does. Pass them on when you quote those rows. |

`rows` is a list in block order (the kinds in `meta.kinds`), each block in rank order. Each row has: `kind` (`complaint`, `question`, `adoption` or `discussion`), `rank` (counted from 1 inside its kind), `title`, `best_url`, `evidence_label`, `sources` (`;`-separated), `source_count`, `best_source`, `raw_score`, `comments`, `latest_activity`, `status`, `top_normalized_score`, `final_score`, `snippet`. Empty strings mean the source had no value. Nothing is guessed.

Exit code `0` is normal, including zero results. Exit code `2` means a bad flag (an unknown `--intent` included), or that a source failed and nothing came back from the others; the reason is in the stderr lines.

## `history`

`ppf.py history` lists the past searches stored in the local database, newest first, 20 by default (`--limit 50` for more), one line each: `date | query | sources | since | records`. `query` is the question as stored (lower-cased), `sources` the sources that answered in full on that run, `since` the window, `records` how many records those sources returned together before dedupe. Check it before a search when the user may have asked before: the same words and flags within 24 hours are answered from the cache anyway, and an older entry tells you what phrasing was tried. A failed or partial source is not stored, and a run answered from the cache adds no line.

## Moved from the skill's main file (issue #168)

These parts were in the skill's main file until issue #168 and are here word for word. The sections above hold the same facts in full.

### Trend lines in short

With `--trend`, the header holds one line per source: `reddit: 2024H2 12, 2025H1 31, 2025H2 44`. Report them as counts of matching records per half-year, with the source and the window, apart from your interpretation. A source with no line was skipped or failed; a line of zeros means it was asked and found nothing. In `reddit (partial: back to 2026-09-07): 2025H1 -, ... 2026H2 12` the `-` half-years were not searched, so never read the jump after them as growth.

On a GitHub issues (`github`) trend line, the `outside the window or undated` count is mostly issues created before the window but still active inside it: `gh` picks issues by last activity, the trend counts them by creation date. It is not a sign of missing data.

### Reading the markdown output

Progress lines go to stderr and are not part of the result. The result looks like this:

```
# Pain Point Finder: "salesforce flow"

Sources: hackernews (0 records, fetched); github (6 records, fetched). Since 2024-11-25 (24m). 6 records, 6 after dedupe (0 merges, 0 dropped), showing 5. Requests sent: 2. Generated 2026-11-25T03:43:13+00:00.

Rows are ordered in one block per kind (complaint, question, adoption, discussion), each ranked on its own ...

## What people complain about or ask for (complaint, 5 of 6 rows)

1. **[New language to detect issues in Salesforce Flow](https://github.com/pmd/pmd/issues/3413)**
   **Moderate** · github · 7 reactions · 26 comments · date 2026-11-04 · open
   Salesforce Flow is a visual coding tool. It offers normal programming constructs such as l...
```

Each result is three lines: the rank and link; then label, source, score in the source's unit, comments, date and status; then the first 160 characters of the post. `references/output.md` explains every field, the header sentences and the label thresholds.

### Reading the JSON output

`--format json` prints one object: `meta` (what was asked, `per_source` results, counts, the `note` on how rows were ranked, `attribution`, and `trend` when asked for) and `rows` (each with `kind`, `rank`, `title`, `best_url`, `evidence_label`, `sources`, `raw_score`, `comments`, `latest_activity`, `status`, `snippet` and more). Empty strings mean the source had no value. Every key is in `references/output.md`.

## Moved from the skill's main file (issue #169)

This part was in the skill's main file until issue #169 and is here word for word. "The three lines of a markdown result" above holds the same facts in full, with every threshold.

### Labels in short

**Strong**: found in 2+ sources, or at or above its source's `strong` threshold with activity in the last 24 months. **Moderate**: at or above the `moderate` threshold. **Anecdotal**: the rest. Reddit and Hacker News rows can also reach Moderate on comment count alone, and an IdeaExchange idea that is still open can be Strong on votes alone, whatever its age. Hacker News, Reddit, Bluesky, YouTube, App Store and repository rows alone never go above Moderate.
