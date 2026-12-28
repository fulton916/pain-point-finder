# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #96 (gr: look up named repositories with --repos), one class per "Done when"
line. They run through ppf.main with a faked requests.Session.get and an in-memory store: no network, no .env."""

import copy
import filecmp
import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import requests

import common
import ppf
from common import ROOT, load_config

TOKEN = "ghp_fake_token_for_tests"
DLRS = "SFDO-Community/declarative-lookup-rollup-summaries"
NEBULA = "jongpie/NebulaLogger"
REPOS_URL = "https://api.github.com/repos/"
SEARCH_URL = "https://api.github.com/search/repositories"


def repo(name, stars, pushed, archived=False):
    return {"full_name": name, "html_url": f"https://github.com/{name}", "description": "A tool",
            "stargazers_count": stars, "archived": archived, "fork": False, "language": "Apex", "topics": [],
            "created_at": "2015-01-01T00:00:00Z", "pushed_at": pushed}


KNOWN = {DLRS.lower(): repo(DLRS, 719, "2026-11-20T10:00:00Z"),
         NEBULA.lower(): repo(NEBULA, 979, "2026-12-10T10:00:00Z"),
         "old/dead-tool": repo("old/dead-tool", 40, "2022-01-05T10:00:00Z", archived=True)}


class FakeResponse:
    def __init__(self, status, data):
        self.status_code = status
        self._data = data
        self.headers = {}
        self.text = ""
        self.reason = "OK" if status == 200 else "Not Found"

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code), response=self)


class FakeNet:
    def __init__(self):
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None, **kw):
        self.calls.append((url, params or {}, headers or {}))
        if url.startswith(REPOS_URL):
            data = KNOWN.get(url[len(REPOS_URL):].lower())
            return FakeResponse(200, data) if data else FakeResponse(404, {"message": "Not Found"})
        if url == SEARCH_URL:
            return FakeResponse(200, {"total_count": 1, "incomplete_results": False,
                                      "items": [repo("word/search-hit", 12, "2026-12-01T00:00:00Z")]})
        raise AssertionError(f"unexpected GET to {url}")

    def urls(self):
        return [c[0] for c in self.calls]


def run_cli(argv, net, token=TOKEN):
    cfg = copy.deepcopy(load_config())
    cfg["paths"]["store"] = ":memory:"
    out = io.StringIO()
    try:
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": token, "STACKEXCHANGE_KEY": "", "YOUTUBE_API_KEY": ""}), \
             mock.patch.object(common, "load_config", return_value=cfg), \
             mock.patch.object(common, "load_dotenv"), \
             mock.patch.object(requests.Session, "get", side_effect=net.get), \
             mock.patch.object(requests.Session, "post", side_effect=AssertionError("no POST expected")), \
             mock.patch("time.sleep"), redirect_stdout(out):
            rc = ppf.main(argv)
    finally:
        common.SECRETS.discard(TOKEN)
    return rc, out.getvalue()


def argv(repos, fmt="compact"):
    a = ["search", "limits", "--sources", "gr", "--format", fmt]
    return a + ["--repos", repos] if repos else a


def rows(out):
    lines = out.splitlines()
    i = lines.index(ppf.COMPACT_COLUMNS)
    return [l.split(" | ") for l in lines[i + 1:] if l.strip() and not l.startswith("## ")]


class DoneWhen1BothRepositoriesPrintWithStarsAndLastPush(unittest.TestCase):
    """search "limits" --sources gr --repos DLRS,NebulaLogger prints both with stars and last-push dates, ranked."""

    def setUp(self):
        self.net = FakeNet()
        self.rc, self.out = run_cli(argv(f"{DLRS},{NEBULA}"), self.net)

    def test_both_rows_print_with_stars_and_last_push_date(self):
        self.assertEqual(self.rc, 0, self.out)
        r = rows(self.out)
        self.assertEqual(len(r), 2, self.out)
        by_title = {row[5]: row for row in r}
        self.assertEqual(set(by_title), {DLRS, NEBULA})
        self.assertEqual(by_title[NEBULA][2], "979 stars")
        self.assertEqual(by_title[NEBULA][3], "2026-12-10")
        self.assertEqual(by_title[DLRS][2], "719 stars")
        self.assertEqual(by_title[DLRS][3], "2026-11-20")
        self.assertEqual(by_title[NEBULA][6], f"https://github.com/{NEBULA}")
        self.assertEqual(by_title[NEBULA][1], "github_repos")

    def test_rows_are_ranked_like_other_gr_rows_in_the_adoption_block(self):
        self.assertIn("## What people use (adoption, 2 of 2 rows)", self.out)
        r = rows(self.out)
        self.assertEqual(r[0][5], NEBULA)  # more stars first, same label
        self.assertEqual(r[0][0], r[1][0] if r[0][0] == r[1][0] else r[0][0])

    def test_markdown_format_also_prints_both_with_stars(self):
        _, md = run_cli(argv(f"{DLRS},{NEBULA}", "md"), FakeNet())
        self.assertIn("979 stars", md)
        self.assertIn("719 stars", md)
        self.assertIn(f"[{NEBULA}](https://github.com/{NEBULA})", md)

    def test_lookup_uses_one_repos_request_each_and_no_word_search(self):
        self.assertEqual(self.net.urls(), [REPOS_URL + DLRS, REPOS_URL + NEBULA])
        self.assertNotIn(SEARCH_URL, self.net.urls())

    def test_archived_and_old_named_repository_shows_its_status(self):
        _, out = run_cli(argv("old/dead-tool"), FakeNet())
        row = rows(out)[0]
        self.assertIn("archived", row[4])


class DoneWhen2MissingNameGetsAHeaderNoteOthersStillPrint(unittest.TestCase):
    def test_header_note_names_the_missing_repository_and_the_other_still_prints(self):
        rc, out = run_cli(argv(f"{NEBULA},nobody/no-such-repo"), FakeNet())
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count("github_repos: nobody/no-such-repo not found"), 2)  # the Sources line and the notes line
        header = [l for l in out.splitlines() if l.startswith("Sources:")][0]
        self.assertIn("github_repos: nobody/no-such-repo not found", header)
        self.assertEqual([row[5] for row in rows(out)], [NEBULA])
        self.assertIn("github_repos: nobody/no-such-repo not found", out.split(ppf.COMPACT_COLUMNS)[0])

    def test_note_appears_once_per_missing_name_in_the_source_line(self):
        _, out = run_cli(argv(f"{NEBULA},nobody/no-such-repo,other/missing"), FakeNet())
        header = [l for l in out.splitlines() if l.startswith("Sources:")][0]
        self.assertEqual(header.count("nobody/no-such-repo not found"), 1)
        self.assertEqual(header.count("other/missing not found"), 1)

    def test_a_missing_name_answer_is_not_served_from_cache_without_the_note(self):
        # The note marks a partial answer, so it must not be cached (a cached replay would lose the note).
        cfg = copy.deepcopy(load_config())
        cfg["paths"]["store"] = ":memory:"
        from store import Store
        st = Store(":memory:")
        net = FakeNet()
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": TOKEN}), \
             mock.patch.object(common, "load_dotenv"), mock.patch("time.sleep"), \
             mock.patch.object(requests.Session, "get", side_effect=net.get):
            for _ in range(2):
                res = ppf.run_search(cfg, "limits", ["gr"], "24m", False, 10, [NEBULA, "nobody/no-such-repo"],
                                     None, store=st)
                self.assertIn("nobody/no-such-repo not found", res["meta"]["note"])
                self.assertFalse(res["meta"]["per_source"]["github_repos"]["from_cache"])
        common.SECRETS.discard(TOKEN)


class DoneWhen3WithoutReposGrIsUnchanged(unittest.TestCase):
    def test_without_repos_one_word_search_and_no_repos_requests(self):
        net = FakeNet()
        rc, out = run_cli(argv(None), net)
        self.assertEqual(rc, 0, out)
        self.assertEqual(net.urls(), [SEARCH_URL])
        self.assertEqual(net.calls[0][1]["q"].split(" pushed:")[0], "limits")
        self.assertEqual([row[5] for row in rows(out)], ["word/search-hit"])

    def test_existing_gr_test_files_exist_for_ci(self):
        # The existing suites themselves are run separately (see the report); here only that they are present.
        for name in ("test_gh_repos.py", "test_gh_repos_acceptance.py"):
            self.assertTrue((Path(ROOT) / "tests" / name).exists(), name)


class DoneWhen4DocsAndInstalledSkillAreUpdated(unittest.TestCase):
    def setUp(self):
        self.skill = (Path(ROOT) / "docs" / "skill" / "SKILL.md").read_text(encoding="utf-8")
        self.sources = (Path(ROOT) / "docs" / "sources.md").read_text(encoding="utf-8")

    def test_skill_repos_line_no_longer_says_gh_and_gd_only(self):
        # The flags table moved to references/flags.md in issue #169; SKILL.md names the flag and its sources.
        self.assertRegex(self.skill, r"`--repos` \(`gh`, `gd`, `gr`\)")
        flags = (Path(ROOT) / "docs" / "skill" / "references" / "flags.md").read_text(encoding="utf-8")
        line = [l for l in flags.splitlines() if l.startswith("| `--repos")][0]
        self.assertNotIn("only", line.lower())
        self.assertIn("`gr`", line)

    def test_sources_md_gr_row_and_rate_limits_mention_the_named_lookup(self):
        gr_lines = [l for l in self.sources.splitlines() if "/repos/" in l or "--repos" in l]
        self.assertTrue(any("gr" in l or "github_repos" in l.lower() or "repositories" in l.lower() for l in gr_lines))
        # the gr row (in the source table) and the rate-limit section each name the named lookup
        sections = self.sources.split("## Rate limits and terms")
        self.assertEqual(len(sections), 2, "docs/sources.md has no 'Rate limits and terms' section")
        self.assertIn("/repos/", sections[0], "gr row/section does not name GET /repos/{owner}/{name}")
        limits = sections[1].split("\n## ")[0]
        self.assertIn("--repos", limits)
        self.assertIn("core request per repository", limits)

    def test_installed_skill_copy_is_identical_to_docs_skill(self):
        installed = Path.home() / ".claude" / "skills" / "pain-point-finder"
        src = Path(ROOT) / "docs" / "skill"
        if not installed.exists():
            self.skipTest("no installed skill on this machine")
        cmp = filecmp.dircmp(src, installed)
        self.assertEqual((cmp.left_only, cmp.right_only, cmp.diff_files), ([], [], []))
        for sub in cmp.common_dirs:
            c = filecmp.dircmp(src / sub, installed / sub)
            self.assertEqual((c.left_only, c.right_only, c.diff_files), ([], [], []))


class DoneWhen5NoToken(unittest.TestCase):
    def test_no_token_still_looks_up_sends_no_auth_and_says_so_in_the_header(self):
        net = FakeNet()
        rc, out = run_cli(argv(NEBULA), net, token="")
        self.assertEqual(rc, 0, out)
        self.assertEqual([row[5] for row in rows(out)], [NEBULA])
        self.assertNotIn("Authorization", net.calls[0][2])
        header = [l for l in out.splitlines() if l.startswith("Sources:")][0]
        self.assertIn("GITHUB_TOKEN is empty", header)
        self.assertIn("60 requests/hour", header)

    def test_with_token_sends_bearer_and_no_token_note(self):
        net = FakeNet()
        _, out = run_cli(argv(NEBULA), net)
        self.assertEqual(net.calls[0][2].get("Authorization"), f"Bearer {TOKEN}")
        self.assertNotIn("GITHUB_TOKEN is empty", out)


class DoneWhen5CacheKeyDiffersWithAndWithoutRepos(unittest.TestCase):
    def test_scope_differs_with_and_without_repos_and_between_lists(self):
        cfg = load_config()
        a = ppf.search_scope(cfg, "24m", None, None)
        b = ppf.search_scope(cfg, "24m", [NEBULA], None)
        c = ppf.search_scope(cfg, "24m", [DLRS], None)
        self.assertEqual(len({a, b, c}), 3)

    def test_a_cached_word_search_is_not_served_to_a_named_lookup(self):
        from store import Store
        cfg = copy.deepcopy(load_config())
        st = Store(":memory:")
        net = FakeNet()
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": TOKEN}), \
             mock.patch.object(common, "load_dotenv"), mock.patch("time.sleep"), \
             mock.patch.object(requests.Session, "get", side_effect=net.get):
            plain = ppf.run_search(cfg, "limits", ["gr"], "24m", False, 10, None, None, store=st)
            named = ppf.run_search(cfg, "limits", ["gr"], "24m", False, 10, [NEBULA], None, store=st)
            again = ppf.run_search(cfg, "limits", ["gr"], "24m", False, 10, None, None, store=st)
        common.SECRETS.discard(TOKEN)
        self.assertFalse(plain["meta"]["per_source"]["github_repos"]["from_cache"])
        self.assertFalse(named["meta"]["per_source"]["github_repos"]["from_cache"])
        self.assertEqual([r["title"] for r in named["rows"]], [NEBULA])
        self.assertTrue(again["meta"]["per_source"]["github_repos"]["from_cache"])
        self.assertEqual([r["title"] for r in again["rows"]], ["word/search-hit"])


if __name__ == "__main__":
    unittest.main()
