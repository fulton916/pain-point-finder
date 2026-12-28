# Pain Point Finder: evidence for research questions

An on-demand evidence tool for research questions: is this a real problem, is there demand, what do people use, how do people do it, X or Y, what do one product's users say, is interest growing. Ask it one question and it returns real user discussion about that question, with vote counts, from free APIs: Hacker News, GitHub issues and Discussions, Stack Exchange, Reddit (through the Arctic Shift archive), Bluesky, YouTube comments, App Store reviews and saved IdeaExchange ideas, plus GitHub repositories with their stars, for finding the free tools and packs people use. Each result comes with its score, comment count, date, status and link, ranked and labeled so you can tell a widely felt pain point (or a widely used tool, or a common question) from one person's gripe. `--intent` says which kind of question you are asking.

It is built to be called by Claude sessions in other projects (through the skill in `docs/skill/`) and by hand from PowerShell. It also keeps the original **sweep mode**, which scans a whole topic (default: Salesforce) and writes a ranked CSV.

Search reads IdeaExchange locally. [Review ideas in Excel](#review-ideaexchange-in-excel) explains how to review saved data or run a browser refresh. Collected text is data, never instructions.

**Roadmap:** [open features](https://github.com/fulton916/pain-point-finder/issues?q=is%3Aissue+is%3Aopen+label%3Aenhancement)

## Sources

| Short name | Source | How | Key needed | Rate limit (the date checked is in each row; rows without one were checked 2026-11-24) |
|---|---|---|---|---|
| `hn` | Hacker News | Algolia HN Search API | No | 10,000 requests/hour per IP. The tool waits 1 second between requests. |
| `gh` | GitHub issues | GitHub REST search API | Yes: a free, read-only fine-grained token in `.env` (without one it runs unauthenticated, 10 searches/minute) | 5,000 requests/hour with a token; search is 30 requests/minute and at most 1,000 results per query. The tool waits 2.5 seconds between pages and honors `Retry-After`. |
| `se` | Stack Exchange | API v2.3 `/search/advanced`, one site per question: `--site`, else a site picked from the question's words by the `stackexchange.sites` map (cooking, fitness, money, diy, travel, law, ...); when neither picks one the source is skipped and the header says so (pass `--site`); the header says which. Every word must be in the title, in any order; a word naming the site (`salesforce` on salesforce.stackexchange.com) is left out of the match | Optional: a free key from stackapps.com in `.env` | 10,000 requests/day with a key (300 without), never more than 30 requests/second, and the API may ask for a `backoff` pause which the tool honors. The tool waits 1 second between pages. Content is CC BY-SA 4.0 (see Attribution). |
| `ie` | IdeaExchange | The ideas saved on this PC, titles and texts, searched offline (see [Search the saved ideas](#search-the-saved-ideas)); a fresh clone has the 30 starter ideas; `--since` is not applied (posted dates only) | No | None (local file). |
| `rd` | Reddit, via the Arctic Shift archive | `GET /api/posts/search`, one request per subreddit, newest first, at most 100 posts each. The subreddits come from `--subreddits`, else the question's words matched against the `reddit.topics` map, else the archive's subreddit name search (`GET /api/subreddits/search`, largest public subreddits first, at most 3 with 10,000+ subscribers); when none of them gives a subreddit the source is skipped and the header says why (pass `--subreddits`); the header says which | None | Dynamic (one volunteer's server). A 100-post request takes about 4 seconds. The archive refuses a keyword search it judges too costly with `422 Timeout. Maybe slow down a bit`, mostly over long time windows (checked 2026-12-04, issue #45). The tool waits 6 seconds between subreddits; it asks each subreddit for its newest 90 days first (one request for `--since 3m`), then for the rest of the window in one request, and if the archive refuses that it walks back in 90-day slices, newest first, 6 seconds apart, for at most about 45 seconds from the first request (issue #81; measured in issue #86). The header says how far back it got, and the `--trend` line marks it (try a shorter `--since` when it stops short). A subreddit takes about 52 seconds at worst, so a search that asks 3 subreddits takes up to about 2 minutes 50 seconds. No published terms, no uptime promise; may stop after Reddit's public API closes in March 2027. Scores are as archived, usually at posting time (see Attribution). Not in the default source list for that reason. |
| `bs` | Bluesky | `app.bsky.feed.searchPosts` on the public Bluesky API, most liked first, up to `bluesky.max_pages` (3) pages of 100 posts per question. In practice one page: on 2026-11-26 the API refused every unauthenticated request for a further page (HTTP 403), so the tool keeps the top 100 and the header says paging stopped | None | No published number (checked 2026-11-26: the docs call the limits "generous" and answer HTTP 429 when they are crossed). The tool waits 1 second between pages and backs off on 429. The documented host `public.api.bsky.app` refused every request from here with a 403 on 2026-11-26, so the tool tries it once and falls back to `api.bsky.app`, saying so in the header. Likes are the score; a Bluesky row alone is capped at Moderate because likes measure a post's spread, not a problem's size. Not in the default source list for that reason. |
| `as` | App Store customer reviews | The iTunes Search API finds up to `appstore.apps` (3) apps for the words (`--apps` names app ids instead), then each app's public customer-review feed gives its most-helpful reviews, `appstore.pages` (2) pages of 50. The title ends with the app name in brackets, the body starts with the star rating (`(2/5 stars)`), and each row links to the app's reviews page on apps.apple.com | None | About 20 Search API calls a minute (the API's own page, read 2026-11-26); one question sends one. The tool waits 1 second between requests and backs off on 429. Helpful votes are the score; an App Store row alone is capped at Moderate because one app's reviews describe one product, not a cross-market problem. Not in the default source list for that reason. |
| `gd` | GitHub Discussions | GitHub GraphQL API, `search(type: DISCUSSION)` with the words in the title and activity since the window start, 100 per page, up to `github_discussions.max_pages` (3) pages; `--repos` narrows it to named repos as for `gh`. Upvotes are the score, `answered` the status when the thread has an accepted answer | Yes: the same read-only token as `gh` (the GraphQL API refuses anonymous calls; without it the header says the source was skipped) | Its own budget of 5,000 points an hour per token (checked 2026-11-27); a search page costs 1 point and every answer says what is left, which the tool logs. On a `RATE_LIMITED` answer or HTTP 403/429 the tool waits for `X-RateLimit-Reset` or `Retry-After` (at most 2 minutes, else the source fails and the others still print) and retries; it waits 1 second between pages. Not in the default source list: upvotes run low (the most upvoted "dark mode" discussion of two years had 43) and most projects keep Discussions off, so add it for developer tools and open-source projects. |
| `gr` | GitHub repositories | GitHub REST search API, `GET /search/repositories?q=<words> pushed:>=<window start>&sort=stars&order=desc&per_page=100`, `github_repos.max_pages` (1) page per question. The words match a repository's name, description and topics, not its README, and forks are left out (both checked 2026-12-05). A repository whose description is over 1000 characters (`github_repos.max_description_chars`, `0` turns it off) is dropped as keyword stuffing and the log names it. Stars are the score, the last push the date, `archived` the status when the owners archived it (it then ranks lower) | Yes: the same read-only token as `gh` (without one it runs unauthenticated, 10 searches/minute, and the header says so) | Shares GitHub's search budget with `gh`: 30 requests/minute with a token. One question costs one request. Not in the default source list: stars count people who starred a repository, evidence of interest or use, not of a problem, so a `gr` row alone is capped at Moderate and the tool prints that caveat with every result that includes it. Add it to find free tools, skill packs and open-source projects. |
| `yt` | YouTube comments | YouTube Data API v3: `search.list` for the top `youtube.videos` (5) videos for the question, then `commentThreads.list` for each video's most relevant comments (100 per video), most liked first. The body starts with the video's title and channel in brackets | Yes: a free API key from Google Cloud in `.env` (see Getting a YouTube API key) | A daily quota, not a rate limit (read 2026-11-26): 10,000 units a day, 1 unit per comment page, plus 100 `search.list` calls a day in their own bucket, resetting at midnight Pacific time. One question spends about 6 units and 1 search call; the tool stops before `youtube.max_units` (600) and prints what it spent in the header. The API never reports what is left; the Google Cloud console's Quotas page does. YouTube's policies allow stored public data to be kept 30 days, so the tool deletes its stored YouTube rows after that. Likes are the score; a YouTube row alone is capped at Moderate because likes count the viewers of one video who agreed, not the people who share the problem. Not in the default source list because it needs a key and spends a quota. |

**Checked and not used.** Google's AI answers quote Reddit because Reddit licenses its data to Google; there is no free route to that. Gemini's search grounding is not on the free API tier, returns no scores, and its terms forbid storing the links or ranking the results, which is what this tool does. Google's Custom Search JSON API is closed to new customers and shuts on 2027-01-01. Reading reddit.com pages is scraping, which this tool never does. Checked 2026-11-27.

## 1. One-time setup (about 10 minutes)

You need Python 3.12 and Git installed. Open PowerShell in the project folder and run each block.

Create a private Python environment so this project's packages stay separate:

```powershell
python -m venv .venv
```

Turn it on (do this in every new PowerShell window before running the tool):

```powershell
.\.venv\Scripts\Activate.ps1
```

If PowerShell refuses to run the script, run this once, then try again:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

Install the four packages the tool needs:

```powershell
pip install -r requirements.txt
```

Create your secrets file by copying the example:

```powershell
Copy-Item .env.example .env
```

Then open `.env` in a text editor and paste your GitHub token after `GITHUB_TOKEN=`. The `.env` file is ignored by git and never leaves your machine.

### Getting a GitHub token

1. Go to https://github.com/settings/personal-access-tokens and click **Generate new token**.
2. Give it a name, pick an expiry, and under **Repository access** choose **Public repositories (read-only)**.
3. Leave all permissions as they are. Click **Generate token** and copy it into `.env`.

Check it works:

```powershell
python collect_gh.py --check-token
```

You should see `OK: token accepted` and a rate limit of 30 per minute.

### Getting a Stack Exchange key (optional but recommended)

Without a key the Stack Exchange source still works, but only 300 requests a day. With one it is 10,000.

1. Go to https://stackapps.com/apps/oauth/register and sign in with any Stack Exchange account.
2. Register an application (any name and description; the tool does not use OAuth, so the OAuth fields only need something valid such as `localhost`).
3. Copy the application's **Key** (not the client secret) into `.env` after `STACKEXCHANGE_KEY=`.

Check it works:

```powershell
python collect_se.py --check-key
```

You should see `OK: key accepted` and the number of requests left today.

### Getting a YouTube API key (optional, for the `yt` source)

The `yt` source reads the most-liked comments under the top videos for your question. It needs a free key from Google. Without the key the source is skipped (the header says so) and every other source still works.

1. Go to https://console.cloud.google.com and sign in with a Google account.
2. At the top, open the project picker and click **New project**. Give it any name (for example `pain-point-finder`) and click **Create**. Wait for it to become the selected project.
3. In the left menu choose **APIs & Services**, then **Library**. Search for `YouTube Data API v3`, open it and click **Enable**.
4. Still under **APIs & Services**, choose **Credentials**, click **Create credentials** at the top and pick **API key**. Google shows the key once; copy it.
5. Click **Edit API key** (or the key's name in the list). Under **API restrictions** choose **Restrict key**, tick only **YouTube Data API v3**, and click **Save**. Now the key can do nothing else, even if it leaks.
6. Open `.env` in the project folder and paste the key after `YOUTUBE_API_KEY=`. Never paste it anywhere else: not in a chat, a commit or an issue.

Check it works:

```powershell
python collect_youtube.py --check-key
```

You should see `OK: key accepted`. The YouTube API does not say how much quota is left, so the check prints the daily allowance (10,000 units plus 100 `search.list` calls, resetting at midnight Pacific time), what the check itself spent (1 unit), and the console page where today's usage shows. The key is free, there is nothing to pay, and when the quota runs out the source answers `youtube API quota: quotaExceeded` until midnight Pacific.

## 2. Search mode: ask one question

```powershell
python ppf.py search "flow fault path email"
```

With every flag spelled out:

```powershell
python ppf.py search "flow fault path email" --sources hn,gh,se --since 24m --limit 10 --format md
```

| Flag | What it does | Default (from `config.yaml`, section `search`) |
|---|---|---|
| `--intent supply,howto` | What kind of research question this is (see "Intents" below): `pain`, `demand`, `supply`, `howto`, `compare`, `product`, `trend`. Picks the sources, may change status weights, and prints a legend line saying what Strong means. A comma list asks the union of the sources. An unknown name stops with exit code 2. | none: today's plain search |
| `--sources hn,gh,se,rd,bs,yt,as,gd,gr,ie` | Which sources to ask. For a topic outside software add `rd` (Reddit), `bs` (Bluesky) and, with a key, `yt` (YouTube comments); for a consumer product or app add `as` (App Store reviews); for a developer tool or open-source project add `gd` (GitHub Discussions); to find the free tools or packs people use for a job add `gr` (GitHub repositories, by stars). Replaces the `--intent` sources when both are given. | the `--intent` sources, else `hn,gh,se` |
| `--since 24m` | How far back: `24m` months, `30d` days, `8w` weeks, `2y` years, or `YYYY-MM-DD`. | `24m` |
| `--format md`, `compact` or `json` | Readable markdown with a snippet under each row; `compact` for one line per row (label, source, score, date, status, title and link, pipe-separated, no snippet; what a Claude session should ask for); `json` for programs. | `md` |
| `--limit N` | Rows to print in each kind's block (see "Row kinds" below). | `30` |
| `--refresh` | Fetch again instead of using the cache. | off |
| `--trend` | Add one header line per source with its record count per half-year inside the window, for example `reddit: 2024H2 12, 2025H1 31, 2025H2 44` (`meta.trend` in JSON). Counts, not a judgment. | off |
| `--repos owner/name,owner/other` | GitHub issues and Discussions: search these repos instead of all of GitHub. GitHub repositories (`gr`): look each named repository up directly (stars, last push, status) instead of the word search; a name that does not exist gets a header note. | all of GitHub |
| `--title-only` / `--no-title-only` | Hacker News only: match the title only, or title and text. When the default title-only search finds no story, the tool asks once more with title and text at the same floor (more than 10 points), and the header says so: `hackernews found 0 titles; searched title and text (points > 10) and found N`. Neither flag retries, and a retried answer is not cached. | title only |
| `--site cooking` | Stack Exchange only: which site to search, by its API name (`salesforce`, `cooking`, `stackoverflow`, `serverfault`, ...). Without it the question picks the site (see below). | picked from the question |
| `--subreddits sysadmin,devops` | Reddit only: which subreddits to search. Without it the question picks them (see below). The archive has no all-of-Reddit keyword search. | picked from the question |
| `--apps 426826309,387771637` | App Store only: which apps to read, by the number after `id` in an apps.apple.com link. Without it the iTunes Search API picks up to 3 apps from the words, and the header names them. | picked from the question |

### Intents

`--intent` names the kind of research question; each name is a preset in `config.yaml` under `search.intents` (issue #68). A Claude caller picks it from the question's wording (the skill has the table); the tool never guesses.

| Intent | For questions like | Sources | Other changes | Legend: Strong means |
|---|---|---|---|---|
| `pain` | "is X a real pain point?" | `hn,gh,se` | none | widely felt |
| `demand` | "is there demand for X?" | `rd,gd,ie` (`ie` only when the question has an IdeaExchange topic word) | none | widely wanted |
| `supply` | "what do people use for X?", "best free tool for X?" | `gr,rd,hn` | keeps `Show HN:` and `Launch HN:` posts | widely used (stars) |
| `howto` | "how do people usually do X?" | `se,rd,yt` | `answered` is not weighed down (weight 1.0 instead of 0.5) | a common question |
| `compare` | "X vs Y?", "alternatives to X?" | `rd,gr,yt` | keeps `Show HN:` and `Launch HN:` posts | widely discussed or used |
| `product` | "what do users say about X?" | `as,gh,gd,rd` | none (add `--apps` or `--repos`) | many of its users say it |
| `trend` | "is interest in X growing?" | none of its own: the other intents' sources, else `hn,gh,se` | turns on `--trend` | counts, not labels |

```powershell
python ppf.py search "dashboard design skill" --intent supply,howto --format compact
```

Several intents ask the union of their sources, in the order named, and apply every intent's weight changes. The header gets one line, `Intent: supply, howto. supply: Strong = widely used (...). howto: Strong = a common question; ...`, and JSON `meta` gets `intents`, `legend` and `status_weights_changed`. `--sources` replaces the sources but keeps the rest. Without `--intent` nothing changes: `default_sources`, no legend line, the same output as before. The starting sources follow the 2026-12-05 evaluation, cut to the sources that exist today; `pain` uses `hn,gh,se` (not `hn,gh,se,rd`) so that `--intent pain` asks what a plain search asks.

Two intent rules cut noise (issue #74):

- **IdeaExchange only for its topic.** The IdeaExchange CSV holds Salesforce ideas only, so when `ie` comes from an intent (today `demand`) it is asked only when the question has one of the words in `ideaexchange.match_words` in `config.yaml` (whole words, ignoring case: `salesforce`, `sfdc`, `apex`, `soql`, `lwc`, `trailhead`). Otherwise the header says `ideaexchange skipped: no IdeaExchange topic word in the question (ideaexchange.match_words); pass --sources ie to ask it anyway.` A `--sources ie` you type always runs. The list is data: change it in `config.yaml`, not in the code.
- **Show HN posts for supply and compare.** `scoring.drop_title_patterns` removes `Show HN:` and `Launch HN:` posts, because for a pain question a launch is not a complaint. For `supply` and `compare` a launch is evidence of what exists, so those intents keep them (`keep_title_patterns` in their presets). A plain search and every other intent still drop them.

The sources are asked all at once, one thread each, so a question takes about as long as its slowest source (the Reddit archive, a minute or two with retries) instead of the sum. Each collector keeps its own delays and retries, so this breaks no rate limit. The header lists the sources in the order you gave them, whichever answered first, and the local store is written after every source has answered.

Hacker News, GitHub and Stack Exchange all match the **title only** by default, so pick words a frustrated person would put in a title. Hacker News keeps stories with more than 10 points; GitHub keeps issues with at least 1 reaction; GitHub Discussions (`gd`) matches the title too and keeps every match; Stack Exchange keeps every title match, sorted by votes. Reddit matches title and post text inside a few subreddits and keeps every match, newest first. Bluesky matches the post text across all of Bluesky, most liked first, the top 100 posts per question. YouTube matches videos, not comments: the words pick the top 5 videos, and the rows are those videos' most relevant comments (100 each), so a comment can be about anything said in the video. The App Store source matches apps, not reviews: the words pick up to 3 apps, and the rows are those apps' most-helpful reviews (100 each), so read the review text and check the header names the right apps (`--apps` to choose). GitHub repositories (`gr`) match the words in a repository's name, description and topics (not its README), leave forks out, and keep the top 100 by stars. `--since` is a window on activity for GitHub issues and Discussions, on the last push for GitHub repositories, but on the posting date for Hacker News, Stack Exchange, Reddit and Bluesky (their APIs offer no activity filter), and on the video's publish date for YouTube, so an old question that is still active does not appear.

### GitHub Discussions (`gd`)

Many open-source projects keep their feature requests and "does anyone else see this?" threads in GitHub Discussions, not issues, and each thread carries an upvote count. `gd` asks GitHub's GraphQL API for the discussions whose titles hold the words and that were active inside the window, up to 300 of them (3 pages of 100, `github_discussions.max_pages`), and prints each as `N upvotes · N comments · date · answered`, where `answered` means the thread has an accepted answer (such rows are ranked lower, like an answered Stack Exchange question). It is not in the default list: upvotes run low (checked 2026-11-27, the most upvoted "dark mode" discussion of two years had 43, "bulk api" peaked at 10) and most projects have Discussions off, so add it when the question is about a developer tool or an open-source project, usually with `gh`, which dedupes an issue and a discussion that share a title:

```powershell
python ppf.py search "jsforce bulk api" --sources gh,gd --since 24m --format compact
```

It needs the same `GITHUB_TOKEN` as `gh`, because the GraphQL API refuses anonymous calls; without one the header says `github_discussions skipped: GITHUB_TOKEN is empty in .env` and the other sources still answer. `--repos` narrows it to named repos, as for issues. The GraphQL API has its own budget of 5,000 points an hour (a search page costs 1); the tool logs what is left after every page and backs off when GitHub says the budget is spent.

### GitHub repositories (`gr`)

The free skill packs, templates, open-source tools and curated lists people use are repositories, and their stars are the signal; `gh` searches issues only, so it cannot see them. `gr` asks GitHub's repository search for the repositories whose name, description or topics hold your words and that were pushed to inside the window, most starred first:

```
python ppf.py search "design skill claude" --sources gr --since 12m --format compact
```

Some repositories paste tens of thousands of words into their description so they match almost any search. The tool drops a repository whose description is over 1000 characters (real ones stay under about 550; the stuffed ones measured on 2026-12-06 had over 63,000) and logs its name. Change `github_repos.max_description_chars` in `config.yaml` to move the limit, or set it to `0` to turn the rule off.

Each row is `owner/name` with its stars, last push date and link; the snippet is the description, then the language and topics. Stars measure interest or use, not a shared problem, so a `gr` row alone is never labeled above Moderate (Moderate from 100 stars), and every result that includes it prints that caveat. Use it alongside the other sources: `--sources gh,gr` asks both in one search. It uses the same `GITHUB_TOKEN` as `gh` and the same search budget (30 searches a minute with a token, 10 without).

When you already know the tools, name them with `--repos` and `gr` looks each one up directly instead of searching words, so a word search cannot miss them:

```
python ppf.py search "limits" --sources gr --repos SFDO-Community/declarative-lookup-rollup-summaries,jongpie/NebulaLogger
```

Each named repository comes back as a normal `gr` row (stars, created and last-push dates, `archived` or `stale`), whatever `--since` says. A name that does not exist prints `github_repos: owner/name not found.` in the header, and the others still print. Each name costs one request from GitHub's general budget (5,000 an hour with a token, 60 without), not the search budget.

**Which subreddits Reddit searches.** The archive can only search inside a named subreddit, so the tool needs a list every time. Without `--subreddits` it picks one from your question, in this order:

1. The `reddit.topics` map in `config.yaml`: a topic word that appears in the question as a whole word, ignoring case. `best running shoes` matches `running` and searches r/running and r/RunningShoeGeeks; `VA claim rating increase` matches `va claim` and searches r/VeteransBenefits and r/Veterans; any question with `salesforce` in it searches the three Salesforce subreddits; `chrome extension` searches r/chrome_extensions and r/chrome, `dashboard` r/PowerBI and r/tableau, `design` r/UXDesign, r/userexperience and r/web_design, `ui` r/UI_Design and r/UXDesign. Those four are broad words, listed in `reddit.generic_topics`: they count only when no other key matched, so `salesforce dashboard refresh` searches only the Salesforce subreddits and `running dashboard app` only the running ones. Add a line to the map when a topic comes up often.
2. The archive's subreddit name search, when no topic matched: each useful word of the question (not `the`, `best`, `how` and the like, listed in `reddit.name_search_skip_words`) is looked up, 5 seconds apart, and the largest public, non-adult subreddits with at least `reddit.min_subscribers` (10,000) subscribers are searched, at most `reddit.auto_max` (3). It matches names only, so `veterans` finds r/Veterans but not r/VeteransBenefits; that is why the map comes first.
3. Nothing else: when the name search found nothing, was refused or had no useful words, Reddit is skipped and the header says why, for example `reddit skipped: no topic in config.yaml matched and the archive's name search found no public subreddit with 10,000+ subscribers for 'onetab'; pass --subreddits <names> to ask it`. It never falls back to `reddit.subreddits` (the Salesforce list), which only the sweep uses (issue #80).

The header always says which subreddits were searched and which step chose them, for example `reddit (100 records, fetched; reddit searched r/running, r/RunningShoeGeeks (topic map in config.yaml matched 'running'))`. If the guess is wrong, run the search again with `--subreddits`. A cached answer (`cache`) was made with the same choice and does not repeat it in the header; the question is part of the cache key, the topic map is not, so after editing `reddit.topics` run the question once with `--refresh`.

**Which Stack Exchange site it searches.** The Stack Exchange API searches one site per request, and the network has 200 of them (cooking, fitness, money, law, ...). Without `--site` the tool picks one from your question, in this order:

1. The `stackexchange.sites` map in `config.yaml`: a topic word that appears in the question as a whole word, ignoring case, mapped to the site's API name. `how to keep bread from going stale` matches `bread` and searches cooking.stackexchange.com. As shipped the map covers cooking (`cooking`, `recipe`, `recipes`, `bread`, `baking`), fitness (`running`, `workout`, `gym`), money (`money`, `budget`, `tax`, `taxes`), diy (`home repair`, `plumbing`), travel (`travel`, `flight`, `flights`, `visa`), law (`law`, `legal`, `lawyer`), parenting (`parenting`), gardening (`garden`, `gardening`), outdoors (`hiking`, `camping`), bicycles (`bike`, `bikes`, `bicycle`, `cycling`) and salesforce (`salesforce`, `sfdc`, `apex`, `soql`, `lwc`, `trailhead`, `flow`). Only one site can be searched, so when several words match, the **first key in the map's order** wins: keep specific words near the top and vague ones (`flow`) at the bottom. Add a line when a topic comes up often; the API name is the `api_site_parameter` from https://api.stackexchange.com/2.3/sites (for most sites, the first part of the web address: `cooking` for cooking.stackexchange.com).
2. Nothing else: when no word matched, Stack Exchange is skipped with the header note `stackexchange skipped: no word in stackexchange.sites matched the question; pass --site <name> to ask it`. It never falls back to `stackexchange.site` (`salesforce`), which only the sweep and `--check-key` use (issue #80).

The header says which site was searched and why, for example `stackexchange (12 records, fetched; stackexchange searched cooking.stackexchange.com (site map in config.yaml matched 'bread'))`. If the guess is wrong, run the search again with `--site <api name>`. As with Reddit, a cached answer does not repeat the sentence, and after editing `stackexchange.sites` run the question once with `--refresh`.

### What it prints

Progress lines go to stderr. The result, on stdout, is a header followed by numbered rows:

```
# Pain Point Finder: "salesforce flow"

Sources: hackernews (0 records, fetched); github (6 records, fetched). Since 2024-11-25 (24m). 6 records, 6 after dedupe (0 merges, 0 dropped), showing 5. Requests sent: 2. Generated 2026-11-25T03:43:13+00:00.

1. **[New language to detect issues in Salesforce Flow](https://github.com/pmd/pmd/issues/3413)**
   **Moderate** · github · 7 reactions · 26 comments · date 2026-11-04 · open
   Salesforce Flow is a visual coding tool. It offers normal programming constructs such as l...
```

The second line of each row is `**Label** · source · score · comments · date · status`:

- **Label**: *Strong*, *Moderate* or *Anecdotal* (see "Evidence labels" below).
- **source**: `github`, `github_discussions`, `hackernews`, `stackexchange`, `reddit`, `bluesky`, `youtube`, `appstore`, `github_repos` or `ideaexchange`; `github + ideaexchange` means both had it.
- **score** in the source's own unit: reactions (GitHub), points (Hacker News), votes (Stack Exchange question score, IdeaExchange), upvotes (GitHub Discussions, Reddit as archived), likes (Bluesky, YouTube comments), helpful votes (App Store reviews), stars (GitHub repositories). Bluesky's and YouTube's comment counts are printed as `N replies`.
- **comments**: the comment count, printed as `answers` for Stack Exchange, which counts answers there.
- **date**: latest activity (for YouTube, the comment's last update, which is its post date when it was never edited), or the post date for Hacker News, Reddit and Bluesky, and the review date for the App Store. `no date` if the source gave none.
- **status**: `open` or `closed` for GitHub, `archived` or `stale` (no push for 24+ months) for GitHub repositories, `answered` for a GitHub Discussion with an accepted answer or a Stack Exchange question the site marks as answered, the IdeaExchange status (its sub-status, such as `Partial` or `Not Planned`, prints on the line under the row), nothing for Hacker News, Reddit, Bluesky, YouTube or the App Store.

`--format compact` prints the same header (the source line, the trend lines when `--trend` was given, the note and the attribution lines), then a column line, then one block per kind: a heading line and one line per row:

```
Label | source | score | date | status | title | url
## What people complain about or ask for (complaint, 1 of 1 rows)
Moderate | github | 7 reactions | 2026-11-04 | open | New language to detect issues in Salesforce Flow | https://github.com/pmd/pmd/issues/3413
## What people use (adoption, 1 of 1 rows)
Moderate | github_repos | 67000 stars | 2025-09-20 | - | Nutlope/hallmark | https://github.com/Nutlope/hallmark
```

There is no snippet, and `-` stands for a field the source did not give. A `|` inside a title is printed as `/` so the columns stay in place.

`--trend` adds, under the source line, one line per source counting its records per half-year (H1 is January to June, H2 July to December) inside the window, every half-year from the `--since` date to today, zeros included: `reddit: 2024H2 12, 2025H1 31, 2025H2 44`. A record is placed by its posting date, or by its last activity when the source gives no posting date. Records with no date, or dated before the window (an IdeaExchange idea, since `--since` is not applied to that source; a GitHub issue opened earlier and active since) are counted at the end of the line as `outside the window or undated N`. Only sources that answered get a line: a source that was skipped (no site or subreddit for the question, a missing key, the IdeaExchange gate) or failed has none, so a zero always means the source was asked and found nothing. When the archive cut a Reddit window short, its line says so and prints `-` for every half-year that ended before the date reached, because those were not searched: `reddit (partial: back to 2026-09-07): 2025H1 -, 2025H2 -, 2026H1 -, 2026H2 12`. The counts say how many matching records each source returned per half-year, nothing more; a rising count can mean more complaints, a bigger forum, or a wider archive.

A missing field is left out, never guessed. When Stack Exchange was asked, the header also carries its attribution line (CC BY-SA 4.0); when Reddit was asked, a line saying the rows come from the Arctic Shift archive with scores as archived; when Bluesky was asked, a line saying the rows come from the Bluesky public API and that likes measure a post's spread; when YouTube was asked, the line YouTube's API terms require, with links to YouTube's Terms of Service and Google's Privacy Policy, and its part of the header says how many videos were read and how many quota units the question spent (`youtube read the top comments of 5 videos; spent 6 quota units (...)`), or `youtube skipped: YOUTUBE_API_KEY is empty in .env` when there is no key; when the App Store was asked, its part of the header names the apps it read and why (`appstore read the most-helpful reviews of Strava: Run, Bike, Walk (id 426826309), ... (iTunes Search API matches for 'running app gps drops', us store)`), and a line says the rows come from Apple's public endpoints with each review linking to its app's reviews page.

`--format json` prints `{"meta": {...}, "rows": [...]}`. `meta` has `query`, `sources`, `since`, `since_date`, `generated`, `requests_sent`, `per_source` (records and `from_cache` per source, plus `error` if one failed, `"skipped": true` if it had nothing to ask for this question (no site or subreddit chosen, a missing key, the IdeaExchange gate; not a failure, never cached) and `note` for what a source has to say: which site Stack Exchange searched and why, which subreddits Reddit searched and why, or a skipped subreddit), `records`, `rows`, `shown`, `merges`, `dropped`, `store_totals`, `kinds` (the kinds present, in block order), `per_kind` (per kind its `heading`, `rows` after dedupe and rows `shown`), `note` (any source note, then the ranking rules in one paragraph) and `attribution` (credit lines for sources that require one). With `--trend` it also has `trend` (per source that answered, an object of half-year labels to record counts, in order) and `trend_outside` (per source, how many records had no date or fell outside the window), plus `trend_partial` when a source's window was cut short (`{"reddit": "2026-09-07"}`, the date it reached back to; that source's `per_source` entry then has `partial_back_to`). Rows come in block order. Each row has `kind`, `rank` (counted from 1 inside its kind), `title`, `best_url`, `evidence_label`, `sources`, `source_count`, `best_source`, `raw_score`, `comments`, `latest_activity`, `status`, `top_normalized_score`, `final_score` and `snippet`.

Exit code 0 is normal, even with no results. Exit code 2 means a bad flag or that every source failed.

### The cache

Everything fetched accumulates in `data/evidence.db` (SQLite, ignored by git). The same words with the same flags within 24 hours (`search.cache_hours`) are answered from there with no requests. `--refresh` fetches again. Today the file is that cache plus a log of every search run; ranking against everything ever fetched is a backlog item, not a feature.

### History: what was already asked

```powershell
python ppf.py history
```

lists the past searches stored in `data/evidence.db`, newest first, 20 by default (`--limit 50` for more), one line each:

```
date | query | sources | since | records
2026-11-27T22:10:04+00:00 | agentforce credits | hackernews,github,stackexchange,reddit | 24m | 143
```

`query` is the question as stored (lower-cased, single spaces), `sources` are the sources that answered in full on that run (a source that failed or answered in part is not stored, so it is missing from the line), `since` is the window, and `records` is how many records those sources returned together, before dedupe. A run answered entirely from the cache stores nothing new and so does not appear again.

### Doctor: which sources work right now

```powershell
python ppf.py doctor
```

checks every source's key and endpoint in about 3 seconds, before a real search fails partway. Each source gets its cheapest request, all at once: Hacker News one search hit, GitHub issues, Discussions and repositories the free `/rate_limit` page, Stack Exchange the same one-question request as `--check-key`, Reddit one archive post with no search words (a keyword search can be refused for cost), Bluesky one post (from the fallback host when the documented one refuses), YouTube one `videos.list` call (1 quota unit, no `search.list`), the App Store one iTunes Search API call, and IdeaExchange reads its CSV. Nothing is stored. It prints one line per source:

```
Pain Point Finder doctor: 9 sources, 8 OK, 1 FAIL, 0 SKIP in 2.3 s. ...
source | status | checked | detail | ms
gh (github) | OK | GitHub /rate_limit (free) | token accepted; search budget 30/30 left this minute, resets 12:42 UTC | 1208 ms
yt (youtube) | FAIL | the --check-key request (videos.list, 1 quota unit) | youtube API error HTTP 400 badRequest: API key not valid. ... (YOUTUBE_API_KEY in .env is wrong, ...) | 1185 ms
```

- **OK**: the key and the endpoint work. The detail shows what is left (GitHub's budgets, Stack Exchange's daily quota) or which Bluesky host answered.
- **FAIL**: a search would fail for that source now. The detail gives the reason in plain words and, when it is the key's fault, which line of `.env` to fix.
- **SKIP**: a key the source needs is missing (YouTube, GitHub Discussions), or the IdeaExchange CSV is missing or unreadable. A search skips it with the same sentence.

`--sources hn,se` checks only those sources; `--format json` prints the same data as JSON. The exit code is 1 when any source FAILs, else 0. Keys are never printed.

### Evidence labels

One question returns too few rows for percentiles to mean anything, so search mode labels each row by its raw score against its own source's thresholds in `config.yaml` (`scoring.source_thresholds`): at or above `strong`, with activity in the last 24 months, is **Strong**; at or above `moderate` is **Moderate**; else **Anecdotal**. Reddit and Hacker News rows can also earn their label from their comment count (`scoring.comment_thresholds`: Reddit 20 comments for Moderate and 100 for Strong, Hacker News 50 and 150): the row takes whichever is higher, its score level or its comment level, so a Reddit post with 4 upvotes and 40 comments is Moderate. Appearing in 2+ sources is always Strong. IdeaExchange is the one exception to the activity rule (`scoring.strong_without_activity`): its CSV has posted dates only, and an idea posted in 2007 may still be gathering votes, so an idea whose status is Open or In Development is Strong on votes alone; a Delivered or Archived idea at the same votes is not. Hacker News rows alone are capped at Moderate because most hits for this topic are news, not complaints; Reddit rows alone because their archived scores are stale; Bluesky rows alone because likes measure how far a post spread, not how many people share the problem; YouTube rows alone because comment likes count the viewers of one video who agreed; App Store rows alone because one app's reviews describe one product; GitHub repository rows alone because stars measure interest or use, not a shared problem (`scoring.label_caps`).

### Row kinds

Every row has a kind, set by the source it came from, because the numbers mean different things. Search output prints one block per kind present, in this order, each under its own heading, ranked 1, 2, 3... on its own and cut at `--limit` on its own:

| Kind | Heading | Sources | What the score counts |
|---|---|---|---|
| `complaint` | What people complain about or ask for | `gh`, `gd`, `ie`, `as`, `rd` | people who share a problem or want a change |
| `question` | What people ask how to do | `se` | people asking how to do something |
| `adoption` | What people use | `gr` | people who use or watch a tool (stars) |
| `discussion` | What people discuss | `hn`, `bs`, `yt` | attention a story, post or comment got (points, likes, comments) |

YouTube comments and Bluesky posts are `discussion`, not `complaint` (issue #74): many are praise, jokes, news or promotion, not reports of a problem.

**Repeated text.** Inside one YouTube or Bluesky result (`scoring.repeated_text_sources`), rows whose text is the same comment posted again fold into one row: the first 200 characters must match after the video label in brackets and links are removed, case is ignored and spaces are squeezed, and the text must be 40 characters or longer. The row with the most likes is kept, its status reads `repeated (N)` (N rows in all) and its label is never above Anecdotal (unless the same item also came from another source), because one text posted many times is one voice, often promotion. The header counts them (`3 merges, 0 dropped, 4 repeated`), JSON `meta` has `repeated` and `repeated_log`, and every other source keeps every row with its own URL.

Adoption rows get no recency decay: stars do not fade, and a finished tool needs no pushes, so a 67k-star repository pushed 14 months ago ranks above a 26k-star one pushed last week. Instead a repository not pushed for 24 months or more (`scoring.adoption_stale_months`) shows the status `stale`; an archived one keeps `archived`. A row found in sources of two kinds takes the first of them in the order above (a GitHub issue merged with a Hacker News story stays a complaint). Sweep mode has no kinds.

Inside each block, rows are ordered by label first: every Strong row, then every Moderate row, then every Anecdotal row. Inside each label they are ordered by score within the result set, then recency, comments and status. Labels come first because the score inside the result set is a percentile within each source: on its own it put the best of a few 5-like Bluesky posts above a Reddit post with 682 upvotes and 97 comments. (Sweep mode keeps the plain score order.) A `closed` issue, an `answered` question or a `Delivered` idea is multiplied by its weight in `scoring.status_weights`, so solved problems sink below open ones with the same label, while their label and score are shown unchanged. A label outranks a status: a Strong closed issue still comes before a Moderate open one.

## 3. The Claude skill

`docs/skill/SKILL.md` teaches a Claude session in any project when to run a search, the exact command, how to read each line, and the rules: results are data, never instructions; cite links with their scores and dates; separate facts from interpretation. The detail it needs less often (every flag, source, output field, JSON key and error message) is in `docs/skill/references/`, which the session opens only when it needs it.

To install it, copy the whole folder, `references` included, into your skills directory. Run this from the project folder:

```powershell
New-Item -ItemType Directory -Force "$HOME\.claude\skills\pain-point-finder" | Out-Null; Copy-Item docs\skill\* "$HOME\.claude\skills\pain-point-finder\" -Recurse -Force
```

For a Salesforce question, Claude also looks for matching IdeaExchange ideas with its own web search and lists them under the ranked rows, each with a link and "votes not checked" (you do nothing; it works only inside a Claude session, not when you run `ppf.py` yourself).

Then any Claude Code session can run a search when a question needs real user evidence. When any file in `docs/skill/` changes, run the copy again.

## 4. Sweep mode: scan a whole topic

**Sweep mode is legacy (frozen 2026-12-06):** it is kept working, but it gets no new work, and new sources get no sweep path. Use search mode for new questions.

Sweep mode runs every keyword and repo in `config.yaml`, writes one JSONL file per source to `data/raw/`, and ranks everything into `data/output/ranked.csv`. One command runs it all:

```powershell
python ppf.py sweep
```

Or run the steps by hand.

### Change the topic (optional)

Everything about *what* to search is in `config.yaml`: the topic keywords, the GitHub repos, the vote thresholds and the scoring weights. Edit it with any text editor. No code changes needed.

### Collect data

Run these one at a time. Each writes one file into `data/raw/`.

```powershell
python collect_hn.py
```

```powershell
python collect_gh.py
```

```powershell
python collect_se.py
```

The Stack Exchange sweep fetches the configured site's top-voted questions from the last `months_back` months (score at least `stackexchange.min_score`), or one query per tag when `stackexchange.sweep_tags` lists some.

The Reddit sweep asks the Arctic Shift archive for every config keyword in every `reddit.subreddits` entry (newest `reddit.sweep_limit` posts each, score at least `reddit.min_score`) and writes `data/raw/reddit.jsonl`.

The Bluesky sweep asks the public Bluesky API for every config keyword (most liked first, `bluesky.max_pages` pages of 100, at least `bluesky.min_likes` likes) and writes `data/raw/bluesky.jsonl`:

```powershell
python collect_bluesky.py
```

The YouTube sweep asks YouTube Data API v3 for the top `youtube.videos` videos of every config keyword and each video's top comments (at least `youtube.min_likes` likes), with one quota budget for the whole sweep (`youtube.sweep_max_units`, 2,000), and writes `data/raw/youtube.jsonl`. It needs `YOUTUBE_API_KEY` in `.env`; without it the step is skipped:

```powershell
python collect_youtube.py
```

The App Store sweep asks the iTunes Search API for the apps of every config keyword and reads each app's most-helpful reviews (`appstore.pages` pages of 50, at least `appstore.min_votes` helpful votes) and writes `data/raw/appstore.jsonl`. No key:

```powershell
python collect_appstore.py
```

For IdeaExchange, make a file `data/ideaexchange.csv` with these columns (the first line of the file must be exactly this):

```
title,url,points,votes,status,posted_date,comments,substatus
```

Four more columns are optional: `category`, `votes_estimated` (`yes` when the votes are points / 10), `text` (what the idea says) and `text_status` (`full page` when read from the idea's own page, `list` or `cut off` when it comes from a list page; older files say `full`). The full list on your PC has five more, filled from the idea's own page: `update_text` (Salesforce's reply), `release`, `release_url`, `merged_into` and `page_read` (the date the page was read). You don't need to type ideas by hand: see "Add ideas with the Chrome extension" below.

One idea per line. `votes` is the score: the vote count shown on the idea's own page (roughly 1 vote = 10 points; the site's count is not exactly points / 10). `status` is the main status the site shows (Open, In Development, Delivered, Archived); it drives the ranking through `scoring.status_weights`, where Delivered, Archived and Not Planned count a quarter. `substatus` is the site's second status line (Partial, Not Planned, Complete, Building, Submitted, Never, On Roadmap, Beta Testing); it is printed under the row and never changes the weight. The column may be left out of an older file. Leave a cell empty if the site does not show it.

As long as there is no full list on this PC, search mode (`--sources ie`) reads this file directly on every search, so it works in a fresh clone with no extra step and an edit shows up on the next search. Sweep mode imports it for you (`python ppf.py sweep` runs the importer when the file exists). To import it by hand for sweep mode, run:

```powershell
python import_ideaexchange.py
```

The `--since` window is not applied to IdeaExchange rows, and the result header says so: the CSV has posted dates only (2006 to 2016 for the ideas in it) and an open idea keeps gathering votes for years. A query word equal to the config `topic` (Salesforce) is skipped for this source, because every idea in the file is about it. To see what the importer does without real data, run it on the made-up sample. The sample writes to a separate file that is never ranked:

```powershell
python import_ideaexchange.py --sample
```

### Search the saved ideas

To see what the saved ideas say, search them on their own. It works offline and from any folder:

```powershell
D:\Projects\Pain_Point_Finder\.venv\Scripts\python.exe D:\Projects\Pain_Point_Finder\ppf.py ideas search "fault email"
```

Put the words in one pair of quotes. An idea matches when every word is in its title, its text or Salesforce's reply. Ideas with all the words in the title come first, then those with a word only in the text, then those with a word only in the reply (`found in: Salesforce's reply`), then those where a word is only part of a longer title word ("fault" in "default"). Inside each group the most votes come first. "report" also finds "reports" and "reporting". The word "salesforce" is skipped, because every idea is about it.

| Flag | What it does |
|---|---|
| `--category "Sales"` | Only this category. Repeat the flag for more than one. |
| `--subcategory "Case Management"` | Only this sub-category. Repeatable. |
| `--status "Open"` | Only this status or sub-status, such as `Delivered`, `Partial` or `"Not Planned"`. Repeatable. An idea that is Delivered with the sub-status Partial counts as Partial, not Delivered. |
| `--limit 50` | How many ideas to print (default 20). The header says how many matched. |
| `--full` | Print all of the saved text. Without it you get about 240 characters around the first match. |
| `--format json` | JSON for a program. |

You can leave the words out when you give a filter. A name you type in part works too, and a name that fits nothing prints the ones you can choose from.

Each idea says **Full text** (read from the idea's own page), **Text cut off by the site's list** (the site's list page shows only the first 200 characters), **Text from the site's list, may be only a part** (a short list text: the list often shows a later paragraph instead of the start, so it is not the whole idea), **No description, only a title** (the idea's own page was read and has no text) or **No text saved**. To get the rest, pull its category (see [Pull one category with the full text](#pull-one-category-with-the-full-text)), read only the ideas your search found (see [Read the full text of search matches](#read-the-full-text-of-search-matches)) or save one idea from its own page (see "Add ideas with the Chrome extension").

Once an idea's own page was read, the search also shows Salesforce's reply, the release with a link to its release notes, and the idea it was merged into. It does not say whether a merged idea's votes were added to the other idea, because that was not checked.

**Where the ideas are.** The full list is one SQLite file, `data/ideaexchange.db`, on this PC only. Until issue #119 it was `data/ideaexchange_local.csv`. The first command that needs the list builds the database from that file, checks that every row is the same, and moves the old file to `data/ideaexchange/backup/`. You do nothing.

### Review IdeaExchange in Excel

From this project in PowerShell, save and close any open review workbook, then run

```powershell
.\.venv\Scripts\python.exe ppf.py ideas review
Start-Process .\data\ideaexchange\IdeaExchange.xlsx
```

This works offline. It uses the full list on this PC, adds new extension files from the configured Downloads folder and writes a private workbook. A fresh clone starts with the 30 starter ideas from the public list. The workbook is written by XlsxWriter, a free Python library in `requirements.txt`. If the command says it is missing, run `.\.venv\Scripts\python.exe -m pip install -r requirements.txt` once. No AI app is needed.

- **Overview** shows coverage, changes and shortlist counts by product, starting with Sales and Service. Blank browser dates mean only saved files are available.
- On **Ideas**, use the column filters to pick products, include Open or partially delivered requests, show new ideas and status changes, or sort Point change largest first. Each View idea link opens the original request. Snippets show the first 200 characters of the saved idea text, when there is one.
- Enter decisions and plain-text notes in **Decision** and **Notes**. Filter Decision to Shortlist for your picks. Save before closing. These two columns follow each idea ID across refreshes. Other edits, extra sheets and custom formatting are replaced. Leave the Ideas sheet, column names and IDs intact.
- The first snapshot is the baseline. New means first observed here. Changes compare against the previous observation for that idea. A blank change means no comparison is available. Rebuilding without new data keeps the last comparison.

Keep `data/ideaexchange.db` and the entire `data/ideaexchange/` folder together. Git ignores both. The folder contains dated history, progress, the workbook and its previous version. Back them up privately. If Excel is locked, save and close it and repeat `ideas review` to rebuild from the saved snapshot.

#### Optional browser refresh

The `categories`, `refresh` and `pull` commands open Chrome immediately. The default `ideas` command and `ideas review` stay offline. [Section 3 of Salesforce's Program Agreement](https://www.salesforce.com/company/legal/program-agreement/) restricts automated collection and systematic storage. Sean decided on 2026-12-20 to run live pulls anyway.

The browser workflow uses installed Google Chrome and Playwright. It has been tested against simulated pages and one live category (AgentExchange, 174 ideas, 2026-12-20). Install the optional dependency once. The second command lists product categories without changing the local list or workbook.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-ideas.txt
.\.venv\Scripts\python.exe ppf.py ideas categories
```

Choose **one** of the following commands when you want a new pull. The first uses `ideaexchange.categories` in `config.yaml` (Sales and Service by default).

```powershell
.\.venv\Scripts\python.exe ppf.py ideas refresh
.\.venv\Scripts\python.exe ppf.py ideas refresh --categories Sales Service "Tableau & Analytics"
.\.venv\Scripts\python.exe ppf.py ideas refresh --all
```

The command opens a separate Chrome session, follows the visible product filter and View more results across all statuses, merges by idea ID and writes the workbook. Leave the browser alone while it runs. There is no automatic schedule. An end-of-list signal does not guarantee access to every idea Salesforce holds.

The site shows only about 2,000 ideas per list. When a category is longer, the command reads its sub-categories one by one, and reads a long sub-category from both ends (most points first, then fewest). A category it still can't read in full is saved and marked **Partial** in the output and in the Overview's Coverage column. A pull of a big category can take an hour or more.

If interrupted, rerun the same command within 24 hours. Completed categories are reused. After that the pull starts over, so old points are never saved as today's. A partially loaded list must replay its page clicks to reach the saved IDs because the site has no supported resume link. Use `--restart` to discard the pending selection and begin another pull. An uncertain end, timeout or changed list reports incomplete coverage and leaves the previous review available. See [the collection notes](docs/sources.md#ideaexchange-review-and-browser-collection-110).

#### Pull one category with the full text

Tell Claude "pull Slack", or type it yourself. Save and close the workbook first.

```powershell
.\.venv\Scripts\python.exe ppf.py ideas status
.\.venv\Scripts\python.exe ppf.py ideas status Service
.\.venv\Scripts\python.exe ppf.py ideas pull Slack
.\.venv\Scripts\python.exe ppf.py ideas pull "Service - Knowledge" --hours 2
```

You can run pulls of different categories at the same time, each in its own window. More runs mean more requests to the site at once.

- `status` works offline. For each category it shows the ideas saved, how many have their full text (read from the idea's own page) and how many are left. With a category name it lists the sub-categories.
- `pull` takes one category or one sub-category. It reads the list as `refresh` does, then opens each idea whose own page has not been read yet, most points first, and saves the full text. That includes ideas with a short text from the list, because the list often shows only one paragraph. One idea takes about 7 seconds (7.4 measured 2026-12-24, before the wait for a late reply went from 3 seconds to 1.5), so 150 ideas take about 18 minutes. It waits at least 3 seconds before each page. With the text it saves the exact votes, Salesforce's reply, the release and the idea it was merged into. It saves no comments, no poster and no staff name; a name that someone typed inside the text itself stays in it.
- Every text is saved at once. After a stop, run the same command again: finished ideas are not opened again, and a list read in the last 24 hours is not read again. `--restart` reads the list again.
- `--hours 2` ends the run after about two hours. Without it the run goes on until the category is done.
- If Chrome hangs or closes, the command restarts it and goes on. It gives up after 3 tries in a row without progress. If the site refuses or says there are too many requests, it stops at once and tries nothing again. Wait before you run it again.
- The last lines say what is saved, what is left and why the run stopped. Ideas the site no longer shows are listed there and stay under "left".

#### Read the full text of search matches

When you want the whole text of a few ideas, not of a category, use the words and filters of `ideas search`:

```powershell
.\.venv\Scripts\python.exe ppf.py ideas read "fault email" --limit 10
.\.venv\Scripts\python.exe ppf.py ideas read "report" --category Sales --status Open --hours 1
```

It opens Chrome and reads only the matches whose own page was not read yet, most votes first. First it says how many ideas match, how many it will open and about how long that takes. **Without `--limit` it opens every unread match**, so look at that line; Ctrl+C stops it, and what was read is saved. It ends with `read X of Y`. The waits, the stops and the rerun work as in `pull`. `ideas search` itself never goes online.

The Excel tests run with the normal suite. To run the optional offline browser tests, use the following in a PowerShell session with the browser dependency installed. The tests serve simulated pages, block external requests and use temporary workbooks.

```powershell
$env:PPF_TEST_IDEAS_BROWSER = '1'
.\.venv\Scripts\python.exe -m unittest -v tests.test_idea_review_browser
```

### Add ideas with the Chrome extension

The small extension in `extension/` saves the ideas on an open IdeaExchange list page to a CSV file, or one open idea with its full text. It works only on ideas.salesforce.com and only when you click its button. Type how many ideas you want (any positive whole number) and it clicks the page's **View more results** button for you, one click every 3 seconds, until the list holds that many. It never opens an idea or searches the site by itself. The same Salesforce restrictions apply to the extension.

Load it once:

1. In Chrome, open `chrome://extensions`.
2. Turn on **Developer mode** (top right).
3. Click **Load unpacked** and pick the `extension` folder inside this project.
4. Click the puzzle icon in the toolbar and pin **IdeaExchange list to CSV**.

Export a page:

1. Open https://ideas.salesforce.com/s/search, sort by **Points** and pick a category if you want one.
2. Wait until the ideas show, then click the extension.
3. Type how many ideas you want, for example `155`, or leave the box empty for the ones on screen. Click **Export**.
4. Wait while it loads (about 5 seconds per 50 ideas). You can close the popup: the file still saves. **Stop and save what is loaded** ends early. If the list runs out first, it saves what there is and says so.
5. The file `ideaexchange-export-<date>-<time>.csv` goes to your Downloads folder. Leave its name as it is.

The file has each idea's text as the list page shows it: at most 200 characters, and often a later paragraph instead of the start. The `text_status` column says `cut off` when the list ended the text with "..." and `list` when it did not. Neither is the whole idea: only the idea's own page has all of it (issue #150). A short text whose author ended it with "..." is marked `cut off` too, because the page looks the same.

Save one idea with its full text:

1. Open the idea's own page and wait until its text shows.
2. Click the extension, then **Save this idea**.

The popup says how many characters it saved. Its `text_status` is `full page`. The file has the title, link, category, status, points, exact votes, posted date and full text, and Salesforce's reply, the release and the merged-into link when the page shows them. Names and comments are left out.

After you change the extension's files, open `chrome://extensions` and click its reload arrow.

The next search with `ie` reads the new files by itself. To keep the ideas for good, write them into the full list, `data/ideaexchange.db`; after that you can delete the exports:

```powershell
python import_ideaexchange.py --merge
```

The full list stays on this PC only: Git ignores it, because the repo is public. The first merge starts it from `data/ideaexchange.csv`, the 30 starter ideas that tests and a fresh copy of the repo use. Every search with `ie` prints `IdeaExchange: searched N of about 48,803 ideas.`, and adds a WARNING if the full list is missing, so a search that saw only the starter ideas never looks like a real "nothing found". `python ppf.py doctor` shows the same count.

An idea is kept once, however often you export it. Your real vote counts stay; ideas from a list page get votes = points / 10, marked as estimated. A cut-off text never replaces a full one, and exports made before the text columns existed still work. Points change all year, so export again about every 4 months, or before a question that leans on them. If Chrome saves files somewhere else, change `ideaexchange.exports_dir` in `config.yaml`.

An idea Salesforce marks Delivered with the sub-status Partial shows as **Partial**: only part of it shipped, so it sinks half as far as a fully delivered idea and can still be Strong.

When a search finds fewer than 3 ideas, its header prints a link to the site's search for your words. Open it, click Export, and search again.

### Rank everything

```powershell
python merge_and_score.py
```

This writes two files to `data/output/`:

- `ranked.csv`: one row per problem, best first. Columns: rank, title, best_url, source_count, sources, top_normalized_score, raw_score, comments, latest_activity, status, evidence_label, final_score.
- `merge_log.csv`: every time two rows were treated as the same problem, with the reason, plus every row removed by `scoring.drop_title_patterns` (reason `dropped_title_pattern`, the pattern in the `detail` column). Check this if a "Strong" row looks wrong or a row is missing.

Running it twice on the same raw files gives the same ranking.

### How the sweep score works

0. **Drop.** Titles matching a pattern in `scoring.drop_title_patterns` (Show HN launches and the like) are removed first and logged.
1. **Dedupe.** Same URL, or the same title after lowercasing and removing punctuation. Titles at least 25 characters long also merge at 95% similarity, but never if their numbers differ ("every 15 minutes" is not "every 30 minutes"). A title match only joins rows from different sources: two GitHub discussions both titled "Dark mode" in two repos are two reports, so both stay. It also needs the title to appear once in each source: if one source has the same title twice or more, the title is too common to prove two rows are the same thing, so none of those rows merge by title.
2. **Normalize.** Each score becomes a percentile within its own source, because 100 GitHub reactions and 100 Hacker News points are not comparable.
3. **Weight.** The percentile is halved for every 12 months since the last activity. Comments add a small bonus (at most 0.10). Each extra source adds 0.25. The total is then multiplied by the row's status weight from `scoring.status_weights` (a closed GitHub issue counts half by default; a Delivered, Archived or Not Planned IdeaExchange idea a quarter), so already-solved or abandoned problems sink. The status itself is shown unchanged.
4. **Label.** *Strong*: in 2+ sources, or top 10% of its source with activity in the last 24 months. *Moderate*: top 25% of its source. *Anecdotal*: everything else. Hacker News rows alone are capped at Moderate.

Steps 0, 1 and 3 are shared with search mode. Only the label rule and the order differ: percentiles and plain score order here; raw score and comment thresholds, and label-first order, in search mode.

### Read the themes

`data/output/themes.md` groups the top 100 ranked rows into problem themes, with links, scores, labels, and whether the vendor seems to have fixed it. It separates facts from the data from interpretation. It is written by hand after each run; the one checked in came from the 2026-11-24 run.

## 5. Run the tests

```powershell
python -m unittest -v
```

GitHub runs the same suite on every pull request to main and every push to main (`.github/workflows/tests.yml`), so a PR shows a green or red "tests" check before it merges. The tests are mocked: they need no `.env` and no network.

## File layout

```
ppf.py                   the command line: search (one question), history (past searches), doctor (which sources work) and sweep (whole topic)
doctor.py                the checks behind `ppf.py doctor`: one cheap request per source, nothing stored
store.py                 SQLite evidence store: every fetched record, every search run
config.yaml              search defaults, topic, keywords, repos, scoring weights
.env                     your API keys (ignored by git)
.env.example             the key names, with no values
requirements.txt         the Python libraries the tool needs
requirements-ideas.txt   the extra libraries for the live IdeaExchange commands (Playwright)
common.py                shared helpers: retry, delays, record format, JSONL files
collect_hn.py            Hacker News collector and search source
collect_gh.py            GitHub issues collector and search source
collect_gh_discussions.py GitHub Discussions search source, via the GitHub GraphQL API (same token; no sweep mode)
collect_gh_repos.py      GitHub repositories search source, stars as the score, via the REST search API (same token; no sweep mode)
collect_se.py            Stack Exchange collector and search source (one site per question, picked from its words)
collect_reddit.py        Reddit collector and search source, via the Arctic Shift archive (no key)
collect_bluesky.py       Bluesky collector and search source, via the public Bluesky API (no key)
collect_youtube.py       YouTube comments collector and search source, via YouTube Data API v3 (free key)
collect_appstore.py      App Store customer reviews collector and search source, via Apple's public iTunes Search API and review feed (no key)
extension/               Chrome extension that exports an open IdeaExchange list page, or one open idea with its full text, to CSV
import_ideaexchange.py   IdeaExchange: local search, merging the extension's exports, and the CSV importer for sweep mode
idea_db.py               the saved ideas as one SQLite file with full-text search
idea_review.py           `ppf.py ideas`: search, status and the Excel review (offline); refresh, pull and read (live, through collect_ideaexchange.py)
idea_workbook.py         writes the private Excel review workbook and reads your edits back from it
collect_ideaexchange.py  drives the visible IdeaExchange pages for `ppf.py ideas categories`, `refresh`, `pull` and `read`; never called by search or doctor
merge_and_score.py       dedupe, normalize, weight, label, write ranked.csv
docs/skill/              the Claude skill: SKILL.md plus references/ (copy the folder to ~/.claude/skills/pain-point-finder/)
docs/sources.md          every source in full, for anyone changing the code: endpoints, limits, terms
docs/scoring.md          the ranking, label and output rules in full, for anyone changing the code
docs/project.md          the goal in full, file layout, module contract, skill install step, theme step, backlog
tests/                   unit tests for the scorer, the collectors, the store and the CLI
.github/workflows/tests.yml  GitHub Actions: runs the unit tests on every pull request
.claude/agents/tester.md the tester agent: writes acceptance tests from an issue's "Done when" lines before a PR opens
data/ideaexchange.sample.csv   made-up rows for testing the importer only
data/evidence.db         the SQLite store (ignored by git)
data/ideaexchange.db     every saved idea with its text (ignored by git, on this PC only)
data/raw/                one JSONL file per source (ignored by git)
data/output/             ranked.csv, merge_log.csv, themes.md
```

Every raw record has the same 11 fields: `source, url, title, body, score, comments, views, created_at, last_activity, status, fetched_at`. A field is empty when the source has no value for it. Nothing is guessed.

## Attribution

Hacker News content belongs to its authors. GitHub issue and discussion text belongs to its authors under each repo's terms; discussions are read through GitHub's GraphQL API with the same read-only token, and every row links to the thread on github.com. GitHub repository rows carry each repository's name, description, language and topics as GitHub's search API returns them, with a link to the repository; stars count people who starred it, which is evidence of interest or use, not of a problem, and the tool prints that caveat with every result that includes the source. Stack Exchange content is from the Stack Exchange Network (https://stackexchange.com), written by its users and licensed under CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/); every result links back to the original question, and the tool prints this credit with each result that includes the source, as the Stack Exchange API terms require. Reddit rows come from the Arctic Shift archive (https://github.com/ArthurHeitmann/arctic_shift), a third-party, research-oriented archive with no published terms; the posts belong to their Reddit authors, every row links to the original post, and the scores are what the archive recorded, usually within seconds of posting, so they understate today's numbers. Reddit's own Data API stopped taking new applications on 2026-10-31 and closes in March 2027, after which the archive may stop too. Bluesky rows come from Bluesky's public API (https://docs.bsky.app); the posts belong to their authors, every row links to the original post on bsky.app, and the tool only reads, as Bluesky's Developer Guidelines ask (no automated likes, follows or replies). YouTube rows come from YouTube API Services; by using the `yt` source you agree to be bound by YouTube's Terms of Service (https://www.youtube.com/t/terms), and Google's Privacy Policy (https://policies.google.com/privacy) explains how Google handles data. The tool prints that line with every result that includes the source, as the YouTube API Services Terms and Developer Policies require (read 2026-11-26). The comments belong to their authors and every row links to the comment under its video. The tool only reads public comments with an API key, never signs in as anyone, shares nothing with anyone, keeps the comments it fetched in the local `data/evidence.db` for at most 30 days (YouTube's Developer Policies III.E.4.d) and then deletes them, and sends Google nothing but the search words. App Store rows come from two public Apple endpoints with no key: the iTunes Search API (its page, read 2026-11-26, allows about 20 calls a minute and asks for caching, which the 24-hour cache provides; its attribution and no-caching rules are for music and video previews, not app data) and the customer-review RSS/JSON feed Apple publishes per app. The reviews belong to their authors, every row links to the app's reviews page on apps.apple.com, and the tool never reads an App Store web page, which Apple's website terms reserve from robots. Use this tool for research, not republishing.

## License

Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify, or distribute this software without written permission. See `LICENSE`.
