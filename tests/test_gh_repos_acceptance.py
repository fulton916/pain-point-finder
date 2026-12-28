# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #62: GitHub repositories as a search source (`gr`), stars as the score.

One test class per "Done when" line, in the issue's order. Everything runs through ppf.main (the command
the user types), offline: requests.Session.get is replaced by a fake that answers by URL (the repository
search, the issues search, Hacker News, Stack Exchange and GitHub's /rate_limit), common.load_dotenv is
mocked so no .env is read, GITHUB_TOKEN is set or cleared per test, time.sleep is patched out and the store
is in memory. The fake repository search honours the `pushed:>=` qualifier the way GitHub does, and the
fake payloads use the field names of GitHub's REST search/repositories answer (full_name, html_url,
description, language, topics, stargazers_count, created_at, pushed_at, archived, fork).

The live part of the first line (that real repositories such as nextlevelbuilder/ui-ux-pro-max-skill and
Nutlope/hallmark come back in the top 10) cannot be checked offline and is not faked here.

Written by the tester agent, not by the author of the feature.
"""

import os
import copy
import io
import json
import logging
import re
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import requests

os.environ["PPF_IE_EXPORTS_DIR"] = ""  # never read the real exports on this machine (issue #102)
os.environ["PPF_IE_LOCAL_CSV"] = ""  # nor read or move the full list kept on this machine (issue #119)
import collect_gh
import collect_gh_repos
import common
import ppf
import store
from common import ROOT, load_config

TOKEN = "ghp_acceptance_token_gr_0123456789abcdefXYZ"
REPOS = "https://api.github.com/search/repositories"
ISSUES = "https://api.github.com/search/issues"
HN = "https://hn.algolia.com/api/v1/search"
RATE_LIMIT = "api.github.com/rate_limit"

NOW = datetime.now(timezone.utc).replace(microsecond=0)


def iso(days_ago: int) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def day(days_ago: int) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%d")


def repo(full_name: str, stars: int, pushed_days_ago: int = 10, archived: bool = False, fork: bool = False,
         description: str = "A pack of design skills for Claude.", created_days_ago: int = 400) -> dict:
    return {"full_name": full_name, "html_url": f"https://github.com/{full_name}", "description": description,
            "language": "Python", "topics": ["claude", "design"], "stargazers_count": stars,
            "open_issues_count": 42, "created_at": iso(created_days_ago), "pushed_at": iso(pushed_days_ago),
            "archived": archived, "fork": fork}


DESIGN_REPOS = [
    repo("nextlevelbuilder/ui-ux-pro-max-skill", 21000, pushed_days_ago=3),
    repo("Nutlope/hallmark", 3100, pushed_days_ago=20),
    repo("someone/claude-design-notes", 450, pushed_days_ago=50),
    repo("tiny/personal-design-skill", 4, pushed_days_ago=90),
]

ISSUE = {"html_url": "https://github.com/acme/tool/issues/7", "title": "Design skill crashes on load",
         "body": "It crashes.", "reactions": {"total_count": 9}, "comments": 3, "created_at": iso(100),
         "updated_at": iso(30), "state": "open"}
HN_HIT = {"objectID": "41000099", "title": "Claude design skills are everywhere now", "url": "",
          "points": 80, "num_comments": 10, "created_at": iso(40), "story_text": ""}
RATE_LIMIT_BODY = {"resources": {"core": {"limit": 5000, "remaining": 4999, "reset": 1764939600},
                                 "search": {"limit": 30, "remaining": 29, "reset": 1764939600},
                                 "graphql": {"limit": 5000, "remaining": 4321, "reset": 1764939600}}}


class FakeResponse:
    def __init__(self, status: int, data=None, headers=None):
        self.status_code = status
        self._data = data
        self.headers = headers or {}
        self.text = "" if data is None else json.dumps(data)[:200]
        self.reason = "OK" if status < 400 else "Error"
        self.content = self.text.encode()

    def json(self):
        if self._data is None:
            raise ValueError("no JSON")
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)


class FakeNet:
    """Stands in for requests.Session.get. The repository search filters on pushed:>= as GitHub does."""

    def __init__(self, repos=None, issues=None, hn=None):
        self.repos = list(DESIGN_REPOS if repos is None else repos)
        self.issues = [ISSUE] if issues is None else issues
        self.hn = [HN_HIT] if hn is None else hn
        self.calls: list[tuple[str, dict, dict]] = []

    def get(self, *args, **kw):
        # Patched on the class without autospec, so `self` of the session is not passed; tolerate both.
        args = [a for a in args if not isinstance(a, requests.Session)]
        url = args[0] if args else kw.get("url")
        params = dict(kw.get("params") or (args[1] if len(args) > 1 else {}) or {})
        headers = dict(kw.get("headers") or {})
        self.calls.append((url, params, headers))
        if url.startswith(REPOS):
            m = re.search(r"pushed:>=(\d{4}-\d{2}-\d{2})", params.get("q", ""))
            items = self.repos
            if m:
                items = [i for i in items if i["pushed_at"][:10] >= m.group(1)]
            return FakeResponse(200, {"total_count": len(items), "incomplete_results": False, "items": items})
        if url.startswith(ISSUES):
            return FakeResponse(200, {"total_count": len(self.issues), "items": self.issues})
        if url.startswith(HN):
            return FakeResponse(200, {"hits": self.hn, "nbPages": 1})
        if RATE_LIMIT in url:
            return FakeResponse(200, RATE_LIMIT_BODY)
        if "api.stackexchange.com" in url:
            return FakeResponse(200, {"items": [], "has_more": False, "quota_remaining": 9000, "quota_max": 10000})
        raise AssertionError(f"unexpected GET to {url}")

    def to(self, prefix: str) -> list[tuple[str, dict, dict]]:
        return [c for c in self.calls if c[0].startswith(prefix)]


def test_config() -> dict:
    cfg = copy.deepcopy(load_config())
    cfg["paths"]["store"] = ":memory:"
    return cfg


class CliRun:
    def __init__(self, rc, out, logs, net):
        self.rc, self.out, self.logs, self.net = rc, out, logs, net

    @property
    def header(self) -> str:
        for line in self.out.splitlines():
            if line.startswith("Sources:"):
                return line
        raise AssertionError(f"no 'Sources:' header line in:\n{self.out}")

    @property
    def since_date(self) -> str:
        m = re.search(r"Since (\d{4}-\d{2}-\d{2}) \(", self.header)
        assert m, self.header
        return m.group(1)

    @property
    def compact_rows(self) -> list[list[str]]:
        lines = self.out.splitlines()
        i = lines.index(ppf.COMPACT_COLUMNS)
        # A `## heading` line opens each kind's block (issue #67).
        return [line.split(" | ") for line in lines[i + 1:] if line.strip() and not line.startswith("## ")]


def run_cli(argv, net: FakeNet, token: str | None = TOKEN) -> CliRun:
    cfg = test_config()
    out, logbuf = io.StringIO(), io.StringIO()
    handler = logging.StreamHandler(logbuf)
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    old_level = common.log.level
    common.log.addHandler(handler)
    common.log.setLevel(logging.DEBUG)
    try:
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": token or "", "STACKEXCHANGE_KEY": "",
                                            "YOUTUBE_API_KEY": ""}), \
             mock.patch.object(common, "load_config", return_value=cfg), \
             mock.patch.object(common, "load_dotenv"), \
             mock.patch.object(requests.Session, "get", side_effect=net.get), \
             mock.patch.object(requests.Session, "post", side_effect=AssertionError("no POST expected")), \
             mock.patch("time.sleep"), redirect_stdout(out):
            rc = ppf.main(argv)
    finally:
        common.log.removeHandler(handler)
        common.log.setLevel(old_level)
        common.SECRETS.discard(TOKEN)
    return CliRun(rc, out.getvalue(), logbuf.getvalue(), net)


DESIGN_ARGV = ["search", "design skill claude", "--sources", "gr", "--format", "compact"]


class DoneWhen1CompactListsRepositoriesWithStarsPushDateAndLink(unittest.TestCase):
    """`python ppf.py search "design skill claude" --sources gr --format compact` lists repositories ranked by
    the tool, each with `N stars`, its last push date and its link (the named repos in the live top 10 are
    not testable offline)."""

    def setUp(self):
        self.run = run_cli(DESIGN_ARGV, FakeNet())
        self.assertEqual(self.run.rc, 0, self.run.out + self.run.logs)

    def test_one_repository_search_with_the_words_sorted_by_stars_100_per_page(self):
        calls = self.run.net.to(REPOS)
        self.assertEqual(len(calls), 1, calls)
        params = calls[0][1]
        self.assertTrue(params["q"].startswith("design skill claude"), params)
        self.assertEqual(params.get("sort"), "stars")
        self.assertEqual(params.get("order"), "desc")
        self.assertEqual(int(params.get("per_page")), 100)
        self.assertEqual(calls[0][2].get("Authorization"), f"Bearer {TOKEN}")

    def test_every_row_has_N_stars_the_last_push_date_and_the_repo_link(self):
        rows = self.run.compact_rows
        self.assertEqual(len(rows), len(DESIGN_REPOS), self.run.out)
        pushed = {r["full_name"]: r["pushed_at"][:10] for r in DESIGN_REPOS}
        stars = {r["full_name"]: r["stargazers_count"] for r in DESIGN_REPOS}
        for cols in rows:
            label, source, score, date, status, title, url = cols
            self.assertEqual(source, "github_repos", cols)
            self.assertEqual(score, f"{stars[title]} stars", cols)
            self.assertEqual(date, pushed[title], cols)
            self.assertEqual(url, f"https://github.com/{title}", cols)

    def test_rows_are_ranked_most_starred_first_and_both_named_repos_are_in_the_top_10(self):
        titles = [cols[5] for cols in self.run.compact_rows]
        self.assertEqual(titles[0], "nextlevelbuilder/ui-ux-pro-max-skill")
        self.assertIn("Nutlope/hallmark", titles[:10])
        self.assertLess(titles.index("Nutlope/hallmark"), titles.index("tiny/personal-design-skill"))

    def test_record_fields_follow_the_issue(self):
        rec = collect_gh_repos.to_record(repo("a/b", 7, archived=False), "2026-12-05T00:00:00Z", 500)
        self.assertEqual(rec["title"], "a/b")
        self.assertEqual(rec["url"], "https://github.com/a/b")
        self.assertEqual(rec["score"], 7)
        self.assertEqual(rec["comments"], "", "open issues must not be counted as comments")
        self.assertIn("A pack of design skills for Claude.", rec["body"])
        self.assertEqual(rec["status"], "")

    def test_forks_are_left_out(self):
        run = run_cli(DESIGN_ARGV, FakeNet(repos=DESIGN_REPOS + [repo("forker/ui-ux-pro-max-skill", 99999, fork=True)]))
        self.assertNotIn("forker/ui-ux-pro-max-skill", run.out)
        q = run.net.to(REPOS)[0][1]["q"]
        self.assertNotIn("fork:true", q)

    def test_gr_unit_is_stars(self):
        self.assertEqual(ppf.UNITS.get("github_repos"), "stars")
        self.assertIs(ppf.SOURCES.get("gr"), collect_gh_repos)


class DoneWhen2SinceSendsPushedQualifierAndNoRowIsOlder(unittest.TestCase):
    """`--since 6m` sends `pushed:>=` with the right date and no row has a last push before it."""

    def setUp(self):
        repos = DESIGN_REPOS + [repo("old/stale-design-skill", 50000, pushed_days_ago=400)]
        self.run = run_cli(DESIGN_ARGV + ["--since", "6m"], FakeNet(repos=repos))
        self.assertEqual(self.run.rc, 0, self.run.out + self.run.logs)

    def test_query_has_pushed_since_the_window_start_shown_in_the_header(self):
        expected = common.parse_since("6m", NOW).date().isoformat()
        self.assertEqual(self.run.since_date, expected)
        q = self.run.net.to(REPOS)[0][1]["q"]
        self.assertIn(f"pushed:>={expected}", q)
        self.assertEqual(q.count("pushed:>="), 1)

    def test_no_row_has_a_last_push_before_the_window(self):
        since = self.run.since_date
        rows = self.run.compact_rows
        self.assertTrue(rows)
        for cols in rows:
            self.assertGreaterEqual(cols[3], since, cols)
        self.assertNotIn("old/stale-design-skill", self.run.out)


class DoneWhen3ArchivedRepoShowsStatusAndRanksBelowEqualLiveRepo(unittest.TestCase):
    """An archived repo shows status `archived` and ranks below an otherwise equal live repo."""

    def setUp(self):
        repos = [repo("aaa/archived-design-skill", 800, pushed_days_ago=30, archived=True),
                 repo("zzz/live-design-skill", 800, pushed_days_ago=30, archived=False)]
        self.run = run_cli(DESIGN_ARGV, FakeNet(repos=repos))
        self.assertEqual(self.run.rc, 0, self.run.out + self.run.logs)

    def test_archived_status_is_shown_and_live_status_is_empty(self):
        by_title = {cols[5]: cols for cols in self.run.compact_rows}
        self.assertEqual(by_title["aaa/archived-design-skill"][4], "archived")
        self.assertEqual(by_title["zzz/live-design-skill"][4], "-")

    def test_archived_ranks_below_the_live_twin(self):
        titles = [cols[5] for cols in self.run.compact_rows]
        self.assertLess(titles.index("zzz/live-design-skill"), titles.index("aaa/archived-design-skill"))

    def test_archived_status_weight_is_below_1(self):
        weights = {k.lower(): v for k, v in test_config()["scoring"]["status_weights"].items()}
        self.assertLess(float(weights["archived"]), 1.0)


class DoneWhen4LabelCapAndCaveatLine(unittest.TestCase):
    """A `gr` row alone is never labeled above Moderate; the caveat line prints in the header (markdown and
    compact) and in JSON `meta.attribution`."""

    CAVEAT_WORDS = ("stars", "interest", "not of a problem")

    def test_a_huge_recent_repo_alone_is_at_most_moderate(self):
        repos = [repo("big/design-skill", 250000, pushed_days_ago=1), repo("mid/design-skill", 1500, pushed_days_ago=2)]
        run = run_cli(DESIGN_ARGV, FakeNet(repos=repos))
        labels = {cols[5]: cols[0] for cols in run.compact_rows}
        self.assertEqual(labels["big/design-skill"], "Moderate", run.out)
        self.assertEqual(labels["mid/design-skill"], "Moderate", run.out)
        self.assertEqual(test_config()["scoring"]["label_caps"].get("github_repos"), "Moderate")
        self.assertIn("github_repos", test_config()["scoring"]["source_thresholds"])

    def test_caveat_is_in_the_compact_header(self):
        run = run_cli(DESIGN_ARGV, FakeNet())
        lines = run.out.splitlines()
        head = lines[:lines.index(ppf.COMPACT_COLUMNS)]
        self.assertIn(collect_gh_repos.ATTRIBUTION, head)
        for w in self.CAVEAT_WORDS:
            self.assertIn(w, collect_gh_repos.ATTRIBUTION)

    def test_caveat_is_in_the_markdown_header(self):
        run = run_cli(["search", "design skill claude", "--sources", "gr"], FakeNet())
        lines = run.out.splitlines()
        first_row = next(i for i, l in enumerate(lines) if re.match(r"^\d+\. \*\*\[", l))
        self.assertIn(collect_gh_repos.ATTRIBUTION, lines[:first_row])

    def test_caveat_is_in_json_meta_attribution(self):
        run = run_cli(["search", "design skill claude", "--sources", "gr", "--format", "json"], FakeNet())
        data = json.loads(run.out)
        self.assertIn(collect_gh_repos.ATTRIBUTION, data["meta"]["attribution"])

    def test_caveat_absent_when_gr_is_not_asked(self):
        run = run_cli(["search", "design skill claude", "--sources", "hn", "--format", "json"], FakeNet())
        self.assertNotIn(collect_gh_repos.ATTRIBUTION, json.loads(run.out)["meta"]["attribution"])


class DoneWhen5NoTokenStillAnswersUnauthenticated(unittest.TestCase):
    """With GITHUB_TOKEN empty, `gr` still answers (unauthenticated) and the header says so as gh does;
    other sources are unaffected."""

    def setUp(self):
        self.run = run_cli(["search", "design skill claude", "--sources", "gr,hn", "--format", "compact"],
                           FakeNet(), token=None)
        self.assertEqual(self.run.rc, 0, self.run.out + self.run.logs)

    def test_gr_sends_its_search_without_an_authorization_header_and_returns_rows(self):
        calls = self.run.net.to(REPOS)
        self.assertEqual(len(calls), 1)
        self.assertNotIn("Authorization", calls[0][2])
        titles = [cols[5] for cols in self.run.compact_rows]
        self.assertIn("nextlevelbuilder/ui-ux-pro-max-skill", titles)

    def test_header_says_unauthenticated_with_gh_wording(self):
        self.assertIn(collect_gh.NO_TOKEN, self.run.header)
        self.assertRegex(self.run.header, r"github_repos \(4 records, fetched; GITHUB_TOKEN is empty")

    def test_other_sources_are_unaffected(self):
        self.assertRegex(self.run.header, r"hackernews \(1 records, fetched\)")
        self.assertNotIn("failed", self.run.header)
        self.assertIn("Claude design skills are everywhere now", self.run.out)


class DoneWhen6DoctorListsGrAndSourcesGrChecksOnlyIt(unittest.TestCase):
    """`python ppf.py doctor` lists `gr` with OK, and `--sources gr` checks only it."""

    def doctor(self, argv):
        net = FakeNet()
        out = io.StringIO()
        no_store = AssertionError("doctor must not touch the evidence store")
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": TOKEN, "STACKEXCHANGE_KEY": "", "YOUTUBE_API_KEY": ""}), \
             mock.patch.object(common, "load_dotenv"), \
             mock.patch.object(requests.Session, "get", side_effect=net.get), \
             mock.patch.object(ppf, "Store", side_effect=no_store), \
             mock.patch.object(store, "Store", side_effect=no_store), \
             redirect_stdout(out):
            try:
                rc = ppf.main(["doctor"] + argv)
            finally:
                common.SECRETS.discard(TOKEN)
        return rc, out.getvalue(), net

    @staticmethod
    def lines(text):
        return {m.group(1): line for line in text.splitlines() if (m := re.match(r"^([a-z]{2}) \(", line))}

    def test_doctor_sources_gr_checks_only_gr_with_one_free_rate_limit_call(self):
        rc, text, net = self.doctor(["--sources", "gr"])
        lines = self.lines(text)
        self.assertEqual(list(lines), ["gr"], text)
        self.assertRegex(lines["gr"], r"\| OK \|")
        self.assertEqual(rc, 0, text)
        self.assertEqual(len(net.calls), 1, net.calls)
        self.assertIn(RATE_LIMIT, net.calls[0][0])
        self.assertEqual(net.to(REPOS), [], "doctor must not spend a search request")

    def test_doctor_without_sources_lists_gr(self):
        # Only the GitHub routes answer; other sources may FAIL, which does not matter for the gr line.
        rc, text, net = self.doctor([])
        self.assertIn("gr", self.lines(text))
        self.assertRegex(self.lines(text)["gr"], r"\| OK \|")


class DoneWhen7NotDefaultAndRunsWithGh(unittest.TestCase):
    """`gr` is not in search.default_sources; `--sources gh,gr` runs both in one search."""

    def test_gr_is_not_a_default_source(self):
        self.assertNotIn("gr", test_config()["search"]["default_sources"])

    def test_a_search_without_sources_never_asks_repository_search(self):
        run = run_cli(["search", "design skill claude", "--format", "json"], FakeNet())
        self.assertEqual(run.rc, 0, run.out + run.logs)
        self.assertEqual(run.net.to(REPOS), [])
        self.assertNotIn("github_repos", json.loads(run.out)["meta"]["sources"])

    def test_sources_gh_gr_runs_both(self):
        run = run_cli(["search", "design skill claude", "--sources", "gh,gr", "--format", "json"], FakeNet())
        self.assertEqual(run.rc, 0, run.out + run.logs)
        data = json.loads(run.out)
        self.assertEqual(data["meta"]["sources"], ["github", "github_repos"])
        self.assertEqual(len(run.net.to(REPOS)), 1)
        self.assertEqual(len(run.net.to(ISSUES)), 1)
        sources = {r["sources"] for r in data["rows"]}
        self.assertIn("github", sources)
        self.assertIn("github_repos", sources)
        self.assertEqual(data["meta"]["per_source"]["github"]["records"], 1)
        self.assertEqual(data["meta"]["per_source"]["github_repos"]["records"], 4)


class DoneWhen8DocsDescribeGrAndSkillCopyIsIdentical(unittest.TestCase):
    """docs/sources.md (Sources table, rate-limit paragraph), docs/project.md (file layout, in CLAUDE.md before issue #168), README and docs/skill/SKILL.md describe gr;
    the installed skill copy is byte-identical to the repo copy."""

    INSTALLED = Path.home() / ".claude" / "skills" / "pain-point-finder" / "SKILL.md"
    SKILL = ROOT / "docs" / "skill" / "SKILL.md"

    def test_sources_table_rate_limits_and_file_layout(self):
        text = (ROOT / "docs" / "sources.md").read_text(encoding="utf-8")
        self.assertRegex(text, r"(?m)^\| `gr` \|.*search/repositories")
        rate = next(l for l in text.splitlines() if l.startswith("Rate limits as checked"))
        self.assertRegex(rate, r"repositor", "the rate-limit paragraph does not mention repository search")
        brief = (ROOT / "docs" / "project.md").read_text(encoding="utf-8")
        self.assertRegex(brief, r"(?m)^collect_gh_repos\.py\s+\S")

    def test_readme_describes_gr(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("`gr`", text)
        self.assertIn("collect_gh_repos.py", text)
        self.assertIn("stars", text)

    def test_skill_describes_gr(self):
        text = self.SKILL.read_text(encoding="utf-8")
        self.assertIn("`gr`", text)
        self.assertIn("stars", text)

    @unittest.skipUnless(INSTALLED.exists(), "installed skill copy not present on this machine (CI has none)")
    def test_installed_skill_copy_is_byte_identical(self):
        self.assertEqual(self.INSTALLED.read_bytes(), self.SKILL.read_bytes(),
                         "docs/skill/SKILL.md and the ~/.claude/skills copy differ")


class DoneWhen9NewSourceFilesCarryTheLicense(unittest.TestCase):
    """New source files carry the license notice."""

    NOTICE = ("# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,\n"
              "# or distribute this software without written permission.\n")

    def test_new_files_start_with_the_notice(self):
        for rel in ("collect_gh_repos.py", "tests/test_gh_repos.py", "tests/test_gh_repos_acceptance.py"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertTrue(text.startswith(self.NOTICE), rel)


class DoneWhen10CollectorUnitTestsExist(unittest.TestCase):
    """Unit tests for the collector, plus this file; the full suite passes (checked by running it; CI is not
    testable here)."""

    def test_collector_unit_test_file_exists_and_tests_the_module(self):
        path = ROOT / "tests" / "test_gh_repos.py"
        self.assertTrue(path.exists())
        text = path.read_text(encoding="utf-8")
        self.assertIn("collect_gh_repos", text)
        self.assertGreaterEqual(len(re.findall(r"(?m)^\s+def test_", text)), 5)


if __name__ == "__main__":
    unittest.main()
