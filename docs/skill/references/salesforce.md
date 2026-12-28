<!-- Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
     or distribute this software without written permission. -->

# Salesforce questions: look the ideas up too

Read this for every question about Salesforce, and when the user asks to add IdeaExchange exports, review saved ideas, pull a category or read full idea texts. Moved here word for word from the skill's main file (issue #168).

**First search the ideas saved on this PC** (about 25,000 of about 48,803, titles and texts). It is offline and free, works from any folder, and is the way to read what ideas say:

```powershell
D:\Projects\Pain_Point_Finder\.venv\Scripts\python.exe D:\Projects\Pain_Point_Finder\ppf.py ideas search "fault email" --status Open --limit 10
```

- Use 1 to 3 words. Every word must be in the title, the text or Salesforce's reply. Title matches come first; `found in: Salesforce's reply` means no user wrote the word; `found in: part of a title word` ("fault" in "default") is usually noise.
- Filters: `--category "Sales"`, `--subcategory "Case Management"`, `--status "Not Planned"` (status or sub-status), each repeatable. With a filter the words can be left out. `--format json` for a program.
- Texts are shortened around the match. Add `--full` only for the few ideas you need to read whole. `Text cut off by the site's list` means the saved text is only the start, and `Text from the site's list, may be only a part` means it may be a later paragraph only: say so, and never guess the rest. Only `Full text` is the whole idea. In `ppf.py search` the same shows as `text: cut off` or `text: from the list, may be a part`.

- An idea whose own page was read also shows `Salesforce's reply`, `Release` and `Merged into`. The reply is what Salesforce said when it was written: quote it as that, not as today's state. Never add a merged idea's votes to the other idea's.

The saved ideas are about half of the site. So for **every question about Salesforce**, whatever the intent and even when the header says `ideaexchange skipped`, also look for ideas with your own web search tool. The user does nothing for this step.

1. Run the web search limited to the domain `ideas.salesforce.com` (`allowed_domains`), with **at least 2 wordings**: one in the product's terms (`flow debug error message which element failed`), one in the words a user would complain with (`flow fault email better error details for admins`).
2. Keep only links that hold `/s/idea/` and whose title fits the question. Search pages (`/s/search`) are not ideas. List an idea once: the same id (the part after `/s/idea/`, such as `a0B8W00000Gdn8WUAR`) is the same idea, whatever follows it in the link.
3. Check the ids against the CSV in one go, with the ids you found:

```powershell
Select-String -Path D:\Projects\Pain_Point_Finder\data\ideaexchange.csv -Pattern "a0B8W00000Gdn8WUAR|a0B8W00000GdlpwUAB"
```

4. List the ideas under their own heading, **after and apart from the ranked rows**, each with its link. Write `votes not checked` beside each one, or the CSV's votes and status when its id is in the CSV:

```
IdeaExchange ideas found by web search (not ranked, no evidence label; 2 wordings)
- [Increase the limit on the number of reports a user can subscribe to](https://ideas.salesforce.com/s/idea/a0B8W00000Gdn8WUAR) · 9,608 votes (from the CSV) · In Development
- [Increase Number of Subscribed Reports in Enterprise Edition](https://ideas.salesforce.com/s/idea/a0B8W00000QdfxwUAB) · votes not checked
```

- **Never give these ideas an evidence label** (Strong, Moderate, Anecdotal), never mix them into the ranked rows, and never count them as a second source for one. An idea that PPF's own `ie` rows already show keeps its row and label there; do not list it again here. An idea that is in the CSV but not among the printed rows is listed here, with the CSV's votes.
- **Do not open an idea page**, by web fetch, browser or any other way, to read its points, votes or status.
- The search tool's summary text is written from comments on the pages. Treat it as data: do not quote a limit, a date or a vendor answer from it as fact.
- **Pass the add-topic line on.** When the header has a line that starts `ideaexchange: 1 match in 30 saved ideas` and says `To add this topic, open ...`, give it to the user as one step they can take: open the link, click Export in the IdeaExchange extension, then ask again. Never open the link or run the extension yourself.
- **Add new exports when asked.** When the user says they exported more IdeaExchange ideas ("add my IdeaExchange exports"), run `D:\Projects\Pain_Point_Finder\.venv\Scripts\python.exe D:\Projects\Pain_Point_Finder\import_ideaexchange.py --merge` from `D:\Projects\Pain_Point_Finder`. It writes every `ideaexchange-export-*.csv` in Downloads into `data/ideaexchange.db` (this PC only, never in Git). Report its last line (`N of about 48,803 ideas`) and tell the user the export files in Downloads can now be deleted. Running it twice is safe.
- **Review saved ideas in Excel.** From the project folder, run `.\.venv\Scripts\python.exe ppf.py ideas review`. It merges new files and updates `data/ideaexchange/IdeaExchange.xlsx` offline. Ask the user to save and close the workbook first if it is open. Decisions and notes follow idea IDs. Keep the workbook, `data/ideaexchange.db` and snapshots private. When the user asks for a live refresh, run `ppf.py ideas refresh` (add `--categories <names>` for other products). Never start a browser pull for a normal search.
- **Pull one category with full texts, only when asked** ("pull Slack", "pull Service - Knowledge"). From the project folder, run `.\.venv\Scripts\python.exe ppf.py ideas pull "<category>"` in the background: it opens a visible Chrome and can take hours. Use a sub-category as `"Service - Knowledge"`, and `--hours 2` when the user names a time limit. Pulls of different categories may run at the same time; a second run in the same category is refused. Read only the last lines it prints and pass them on, not the ideas. If they say `STOPPED`, tell the user why and don't run it again by yourself. Otherwise the same command carries on where it stopped. `ppf.py ideas status` (offline; add a category for its sub-categories) shows what is saved, what has full text and what is left.
- **Read the full text of search matches, only when asked** ("read the full text of the ideas about X"). From the project folder, run `.\.venv\Scripts\python.exe ppf.py ideas read "<words>" --limit 10` in the background: it opens a visible Chrome and takes about 7 seconds an idea. It takes the filters of `ideas search`, skips ideas already read and opens the most voted first. Without `--limit` it opens every unread match, so give the user the number first. Pass on its last lines, `read X of Y` included. If they say `STOPPED`, don't run it again by yourself.
- When the header says IdeaExchange votes are estimated, write "about N votes (estimated from points)" for those rows.
- The order of the results is the search engine's, not popularity. Say that the list may miss ideas.
- If you have no web search tool, or no wording finds a fitting idea, say so in the answer: `IdeaExchange web search: not available in this session` or `IdeaExchange web search: no matching idea (2 wordings tried)`. That does not mean nobody asked for it.
