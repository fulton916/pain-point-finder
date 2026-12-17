<!-- Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify, or distribute this software without written permission. -->

# Reddit refusal cap and first slice, measured 2026-12-17 (issue #93)

## Result

**No option beat today's setting. `config.yaml` keeps `slice_retries: 2` and has no first-slice key.**
Today's setting skipped 8 of 21 subreddit walks; the three options skipped 11 or 12 of 21.

## Method

- Settings (all at `slice_budget_seconds` 45, `slice_days` 90, `slice_pause_seconds` 6):
  - **today**: `slice_retries` 2 (refused slices 90, 45, 22 days, then skip).
  - **retries 4**: refused slices 90, 45, 22, 11, 7 days. Retries 3 was not run separately: it is the same walk cut one request
    earlier, under the same 45 s cap, so it can only rescue a subset of what retries 4 rescues.
  - **first 30 d**: the first request asks a 30-day slice (halved to 15, then 7.5 days on refusal); after it answers, the
    rest of the window, then 90-day walk-back slices. This was a temporary code change (`reddit.first_slice_days`), removed again
    since it did not win.
  - **both**: retries 4 and a 30-day first slice.
- Questions (the same 3 as #86), each `--refresh --format json`, run one at a time, 75 s from the end of one to the start of the next:
  - Q1 `"chrome extension tabs" --intent demand --since 12m` (r/chrome, r/browsers, r/chrome_extensions, from the topic map; also asks GitHub Discussions in parallel)
  - Q2 `"va claim tinnitus" --sources rd` (r/VeteransBenefits, r/Veterans; default window 24 months)
  - Q3 `"dense sourdough" --sources rd --subreddits Sourdough,Breadit`
- 3 rounds, 12:39 to 14:12 local time. Each round ran all 4 settings, the order rotated by one per round so no setting always ran first.
  36 runs, 84 subreddit walks (21 per setting).
- Driver and parser: a wrapper that overrides `reddit.*` in the loaded config (config.yaml untouched); per-subreddit figures come from
  the tool's own log lines. "Longest walk" is from the log line before a subreddit's first line to its last line, so it includes up to
  6 s of the pause before it: an upper bound.

## Summary

| Setting | Subreddit walks | Skipped | Skipped share | rd records (sum) | Wall s mean | Wall s max | Longest walk s |
|---|---|---|---|---|---|---|---|
| today (retries 2) | 21 | 8 | 38% | 713 | 79 | 99 | 59 |
| retries 4 | 21 | 12 | 57% | 585 | 84 | 135 | 55 |
| first 30 d | 21 | 12 | 57% | 497 | 64 | 90 | 50 |
| both | 21 | 11 | 52% | 690 | 92 | 148 | 56 |

Other counts from the same logs:

- First request answered (no refusal before the first rows): today 7 of 21, retries 4 4 of 21, first 30 d 5 of 21, both 2 of 21.
  A 30-day first slice was refused about as often as a 90-day one.
- Walks the higher cap rescued (an answer after 3 or 4 refusals in a row): 5 of the 42 retries-4 and both walks, each with 1 to 17 posts
  covering only the newest 7 to 11 days (r/Breadit twice, r/chrome, r/Sourdough, r/VeteransBenefits).
- Worst case did not grow past the budget: the longest walk was 50 to 59 s by the upper-bound measure in every setting (today 59);
  the longest search was 148 s (both, Q1, 3 subreddits) against 99 s for today.
- One non-refusal failure: round 3, both, Q1, r/chrome_extensions got an HTTP 502 on its second slice.

## Interpretation (mine)

- Archive load swings far more than these settings do (same setting, same question: 0 to 79 records for today's Q2). With 21 walks a
  setting, a difference of 3 or 4 skips is within that noise; but no option came out ahead in any summary figure, so there is no
  evidence for a change.
- More refusals allowed means more requests while the archive is already saying "slow down", and the next subreddit starts 6 s later
  into that load. Fewer first requests answered under retries 4 and both fits that, though these runs cannot prove the cause.
- The rescues are thin: a 7- to 11-day slice holds a handful of posts, so even when the higher cap gets through, the subreddit adds little.
- The levers left are outside these settings: search by URL (backlog), or the Reddit comments route if the archive keeps refusing.

## Every run

| Round | Setting | Q | Start | Per subreddit: reached (posts) | rd records | Skipped | Wall s |
|---|---|---|---|---|---|---|---|
| 1 | today (retries 2) | Q1 | 12:39:31 | chrome: skipped (3 refusals) · browsers: skipped (3 refusals) · chrome_extensions: 2026-10-19 (200) | 200 | 2 of 3 | 84 |
| 1 | today (retries 2) | Q2 | 12:42:10 | VeteransBenefits: skipped (3 refusals) · Veterans: 2026-05-06 (2) | 2 | 1 of 2 | 74 |
| 1 | today (retries 2) | Q3 | 12:44:39 | breadit: 2026-09-18 (22) · sourdough: 2026-11-13 (74) | 96 | 0 of 2 | 84 |
| 1 | retries 4 | Q1 | 12:47:17 | chrome: skipped (5 refusals) · browsers: 2026-11-25 (14) · chrome_extensions: skipped (5 refusals) | 14 | 2 of 3 | 121 |
| 1 | retries 4 | Q2 | 12:50:33 | VeteransBenefits: skipped (5 refusals) · Veterans: skipped (5 refusals) | 0 | 2 of 2 | 72 |
| 1 | retries 4 | Q3 | 12:53:00 | breadit: 2026-12-06 (1) · sourdough: skipped (5 refusals) | 1 | 1 of 2 | 74 |
| 1 | first 30 d | Q1 | 12:55:29 | chrome: skipped (3 refusals) · browsers: 2026-11-17 (17) · chrome_extensions: skipped (3 refusals) | 17 | 2 of 3 | 75 |
| 1 | first 30 d | Q2 | 12:58:00 | VeteransBenefits: 2026-12-02 (8) · Veterans: skipped (3 refusals) | 8 | 1 of 2 | 65 |
| 1 | first 30 d | Q3 | 13:00:20 | breadit: 2026-12-02 (1) · sourdough: 2026-11-25 (47) | 48 | 0 of 2 | 90 |
| 1 | both | Q1 | 13:03:04 | chrome: 2026-12-10 (1) · browsers: skipped (5 refusals) · chrome_extensions: skipped (5 refusals) | 1 | 2 of 3 | 117 |
| 1 | both | Q2 | 13:06:16 | VeteransBenefits: skipped (5 refusals) · Veterans: skipped (5 refusals) | 0 | 2 of 2 | 77 |
| 1 | both | Q3 | 13:08:48 | breadit: 2026-11-02 (8) · sourdough: skipped (5 refusals) | 8 | 1 of 2 | 79 |
| 2 | retries 4 | Q1 | 13:11:22 | chrome: 2026-06-20 (23) · browsers: skipped (5 refusals) · chrome_extensions: 2026-11-14 (121) | 144 | 1 of 3 | 135 |
| 2 | retries 4 | Q2 | 13:14:52 | VeteransBenefits: skipped (5 refusals) · Veterans: skipped (5 refusals) | 0 | 2 of 2 | 67 |
| 2 | retries 4 | Q3 | 13:17:14 | breadit: 2026-12-10 (1) · sourdough: 2024-12-17 (200) | 201 | 0 of 2 | 76 |
| 2 | first 30 d | Q1 | 13:19:45 | chrome: 2025-12-17 (61) · browsers: skipped (3 refusals) · chrome_extensions: skipped (3 refusals) | 61 | 2 of 3 | 65 |
| 2 | first 30 d | Q2 | 13:22:05 | VeteransBenefits: skipped (3 refusals) · Veterans: skipped (3 refusals) | 0 | 2 of 2 | 35 |
| 2 | first 30 d | Q3 | 13:23:56 | breadit: 2026-11-17 (7) · sourdough: 2026-11-02 (94) | 101 | 0 of 2 | 78 |
| 2 | both | Q1 | 13:26:28 | chrome: 2026-12-10 (1) · browsers: 2026-11-02 (28) · chrome_extensions: 2026-11-02 (158) | 187 | 0 of 3 | 148 |
| 2 | both | Q2 | 13:30:11 | VeteransBenefits: skipped (5 refusals) · Veterans: skipped (5 refusals) | 0 | 2 of 2 | 71 |
| 2 | both | Q3 | 13:32:37 | breadit: 2026-12-10 (1) · sourdough: 2026-08-02 (362) | 363 | 0 of 2 | 98 |
| 2 | today (retries 2) | Q1 | 13:35:30 | chrome: skipped (3 refusals) · browsers: 2026-09-18 (58) · chrome_extensions: skipped (3 refusals) | 58 | 2 of 3 | 90 |
| 2 | today (retries 2) | Q2 | 13:38:16 | VeteransBenefits: 2026-08-04 (78) · Veterans: 2026-09-18 (1) | 79 | 0 of 2 | 82 |
| 2 | today (retries 2) | Q3 | 13:40:52 | breadit: 2026-09-18 (22) · sourdough: 2026-10-11 (146) | 168 | 0 of 2 | 99 |
| 3 | first 30 d | Q1 | 13:43:47 | chrome: skipped (3 refusals) · browsers: skipped (3 refusals) · chrome_extensions: 2026-10-19 (200) | 200 | 2 of 3 | 85 |
| 3 | first 30 d | Q2 | 13:46:27 | VeteransBenefits: skipped (3 refusals) · Veterans: skipped (3 refusals) | 0 | 2 of 2 | 36 |
| 3 | first 30 d | Q3 | 13:48:18 | breadit: skipped (3 refusals) · sourdough: 2026-11-17 (62) | 62 | 1 of 2 | 47 |
| 3 | both | Q1 | 13:50:20 | chrome: skipped (5 refusals) · browsers: skipped (5 refusals) · chrome_extensions: skipped (1 refusals) | 0 | 3 of 3 | 81 |
| 3 | both | Q2 | 13:52:56 | VeteransBenefits: 2026-11-17 (13) · Veterans: skipped (5 refusals) | 13 | 1 of 2 | 76 |
| 3 | both | Q3 | 13:55:27 | breadit: 2024-12-17 (101) · sourdough: 2026-12-10 (17) | 118 | 0 of 2 | 79 |
| 3 | today (retries 2) | Q1 | 13:58:01 | chrome: 2026-11-25 (1) · browsers: skipped (3 refusals) · chrome_extensions: 2026-11-22 (100) | 101 | 1 of 3 | 94 |
| 3 | today (retries 2) | Q2 | 14:00:50 | VeteransBenefits: skipped (3 refusals) · Veterans: 2026-09-18 (1) | 1 | 1 of 2 | 54 |
| 3 | today (retries 2) | Q3 | 14:02:59 | breadit: 2026-11-02 (8) · sourdough: skipped (3 refusals) | 8 | 1 of 2 | 53 |
| 3 | retries 4 | Q1 | 14:05:06 | chrome: 2025-12-17 (61) · browsers: 2025-12-17 (158) · chrome_extensions: skipped (5 refusals) | 219 | 1 of 3 | 78 |
| 3 | retries 4 | Q2 | 14:07:39 | VeteransBenefits: 2026-12-06 (6) · Veterans: skipped (5 refusals) | 6 | 1 of 2 | 75 |
| 3 | retries 4 | Q3 | 14:10:09 | breadit: skipped (5 refusals) · sourdough: skipped (5 refusals) | 0 | 2 of 2 | 62 |
