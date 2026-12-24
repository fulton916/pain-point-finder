<!-- Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify, or distribute this software without written permission. -->

# IdeaExchange idea pages, timed step by step, 2026-12-24 (issue #157)

## Result

**`REPLY_WAIT` in `collect_ideaexchange.py` went from 3 seconds to 1.5 (Sean's decision, 2026-12-24). The 3-second pause before each page (`DELAY`) stays.**
One idea took 7.4 seconds (median of 20). The 10 replies from Salesforce showed 0.1 to 0.5 seconds after the idea's text.

## Method

- Sean asked for the live test. 20 of 20 pages opened, none refused, none failed.
- 20 Sales ideas whose page had not been read: the 8 with the most points (33,310 to 67,200), 6 from the middle (700 to 710) and the 6 with the fewest (70).
- One visible Chrome through `collect_ideaexchange.browser()`, one page after the other, with the waits and stop rules of `read_idea` as they were that day: 3 seconds before each page, then the page had to stay the same for 1.5 seconds with a reply showing, 3 seconds without one.
- One difference from a pull: the page was checked every 0.1 seconds, not every 0.4, to time the steps more finely. A check asks the site nothing. A pull is about 0.2 seconds an idea slower for it.
- Each idea was saved with `import_ideaexchange.save_idea`, as a pull saves it, so its page is not opened again.
- An `ideas pull Service` run was going on the same PC at the same time.
- Times are seconds from the start of the page load, measured by the test script. Requests are what Chrome sent for that page, counted by Playwright.

## Summary (median of 20)

| Step | Seconds |
|---|---|
| Pause before the page | 3.0 |
| Load until the idea shows | 1.1 |
| Until the page last changed | 1.2 |
| Wait after the last change (1.5 with a reply, 3.0 without) | 2.3 |
| Save to the database | 0.2 |
| Whole idea, pause included | 7.4 |

- With a reply (10 pages): 6.2 seconds an idea. Without (10 pages): 7.5.
- Reply after the text, 10 pages: 0.1, 0.1, 0.2, 0.3, 0.3, 0.3, 0.4, 0.4, 0.5, 0.5 seconds.
- The site's last request finished 0.3 to 0.7 seconds after the page last changed, on all 20 pages.
- One check of the page by the parser: 0.03 seconds (the slowest single check 0.25).
- Requests a page: 82 (median; 76 to 93). By kind, mean of 20: xhr 28, image 22, script 17, fetch 6, stylesheet 3, document 2, font 2, other 2. About 67 went to ideas.salesforce.com and 10 to a.sfdcstatic.com.
- The first page took 5.2 seconds to open and the others 2.8 to 4.5, because Chrome had the site's files saved after the first.

## Each page

| # | Points | Pause | Page answered | Idea shown | Last change | Reply after text | Waited | Last request done | Save | Whole idea | Requests |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 67,200 | 3.0 | 1.8 | 3.3 | 3.7 | 0.4 | 1.5 | 4.1 | 0.3 | 8.5 | 86 |
| 2 | 65,950 | 3.0 | 0.9 | 1.3 | 1.8 | 0.5 | 1.6 | 2.4 | 0.2 | 6.6 | 91 |
| 3 | 64,360 | 3.0 | 0.8 | 1.0 | 1.3 | 0.3 | 1.5 | 1.7 | 0.2 | 6.1 | 83 |
| 4 | 54,490 | 3.0 | 0.8 | 1.1 | 1.2 | 0.1 | 1.6 | 1.9 | 0.2 | 6.1 | 93 |
| 5 | 52,860 | 3.0 | 0.8 | 1.1 | 1.5 | 0.4 | 1.5 | 1.8 | 0.3 | 6.3 | 78 |
| 6 | 49,310 | 3.0 | 0.8 | 1.2 | 1.5 | 0.3 | 1.6 | 1.9 | 0.2 | 6.3 | 89 |
| 7 | 34,790 | 3.0 | 0.8 | 1.1 | 1.2 | 0.1 | 1.6 | 1.9 | 0.2 | 6.1 | 90 |
| 8 | 33,310 | 3.0 | 0.8 | 1.0 | 1.2 | 0.2 | 1.6 | 1.9 | 0.2 | 6.1 | 88 |
| 9 | 710 | 3.0 | 0.8 | 1.0 | 1.3 | 0.3 | 1.5 | 1.7 | 0.2 | 6.1 | 81 |
| 10 | 710 | 3.0 | 0.9 | 1.4 | 1.4 | - | 3.0 | 2.1 | 0.2 | 7.7 | 84 |
| 11 | 710 | 3.0 | 0.9 | 1.2 | 1.2 | - | 3.0 | 1.8 | 0.3 | 7.5 | 79 |
| 12 | 700 | 3.0 | 0.8 | 1.0 | 1.5 | 0.5 | 1.5 | 1.8 | 0.2 | 6.3 | 88 |
| 13 | 700 | 3.0 | 0.8 | 1.2 | 1.2 | - | 3.1 | 1.7 | 0.2 | 7.5 | 80 |
| 14 | 700 | 3.0 | 0.8 | 1.1 | 1.1 | - | 3.1 | 1.7 | 0.2 | 7.4 | 85 |
| 15 | 70 | 3.0 | 0.8 | 1.1 | 1.1 | - | 3.1 | 1.5 | 0.3 | 7.5 | 76 |
| 16 | 70 | 3.0 | 0.8 | 1.0 | 1.0 | - | 3.1 | 1.8 | 0.2 | 7.4 | 82 |
| 17 | 70 | 3.0 | 0.8 | 1.1 | 1.1 | - | 3.0 | 1.5 | 0.3 | 7.4 | 76 |
| 18 | 70 | 3.0 | 0.8 | 1.1 | 1.1 | - | 3.1 | 1.6 | 0.2 | 7.4 | 76 |
| 19 | 70 | 3.0 | 0.8 | 1.1 | 1.1 | - | 3.1 | 1.6 | 0.2 | 7.4 | 76 |
| 20 | 70 | 3.0 | 0.8 | 1.1 | 1.1 | - | 3.1 | 1.6 | 0.2 | 7.5 | 76 |

## Limits

- One category (Sales), one browser session, one afternoon. 20 pages, 10 with a reply.
- Before this test the slowest reply on record came 0.8 seconds after the text (two pages read live for #152). With these 10, 12 replies were timed; the slowest is 0.8 seconds. A reply that takes longer than 1.5 seconds would be missed, and a page is read once.
- The pulls that finished on 2026-12-24 logged about 10 seconds an idea. Their totals include reading the list, waits for another run's save and several runs on one PC.

## What was not changed

- The pause before each page (3 seconds), the 5-second wait for a page that lacks its text, votes, merge link or release, and every stop rule.
- The Chrome extension's own wait when Sean saves one open idea by hand (`saveIdea` in `extension/extract.js`).
