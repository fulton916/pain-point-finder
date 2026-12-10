# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #64: gh says 'running unauthenticated' in the search header, as gr does.

One test class per "Done when" line, in the issue's order. Everything runs through ppf.main (the command
the user types), offline, with the harness from tests/test_gh_repos_acceptance.py: requests.Session.get is
a fake that answers by URL, common.load_dotenv is mocked so no .env is read, GITHUB_TOKEN is set or cleared
with mock.patch.dict, time.sleep is patched out and the store is in memory.

Written by the tester agent, not by the author of the feature.
"""

import json
import re
import unittest
from pathlib import Path

import collect_gh
from common import ROOT
from tests.test_gh_repos_acceptance import ISSUES, REPOS, FakeNet, run_cli

SENTENCE = collect_gh.NO_TOKEN  # "GITHUB_TOKEN is empty: running unauthenticated (10 searches/minute)"
GR_WORDING = "GITHUB_TOKEN is empty: running unauthenticated (10 searches/minute)"


def github_slot(header: str) -> str:
    """The `github (...)` part of the Sources header line (not github_repos)."""
    m = re.search(r"(?:^Sources: |; )(github \([^;)]*(?:;[^)]*\([^)]*\)[^)]*)?\))", header)
    assert m, header
    return m.group(1)


class DoneWhen1NoTokenSentenceInCompactMarkdownAndJson(unittest.TestCase):
    """With GITHUB_TOKEN empty, `ppf.py search "salesforce flow" --sources gh --format compact` shows the
    unauthenticated sentence in the github part of the header, worded as gr words it; markdown and JSON
    (meta.per_source.github, meta.note) carry it too."""

    def run_fmt(self, fmt):
        run = run_cli(["search", "salesforce flow", "--sources", "gh", "--format", fmt], FakeNet(), token=None)
        self.assertEqual(run.rc, 0, run.out + run.logs)
        return run

    def test_wording_is_gr_wording(self):
        self.assertEqual(SENTENCE, GR_WORDING)

    def test_compact_header_github_slot_has_sentence(self):
        run = self.run_fmt("compact")
        self.assertIn(f"github (1 records, fetched; {GR_WORDING})", run.header)
        self.assertEqual(run.header.count(GR_WORDING), 1)
        self.assertIn(GR_WORDING, github_slot(run.header))
        self.assertNotIn("Authorization", run.net.to(ISSUES)[0][2])

    def test_markdown_header_has_sentence(self):
        run = self.run_fmt("md")
        self.assertIn(f"github (1 records, fetched; {GR_WORDING})", run.header)

    def test_json_per_source_and_meta_note_have_sentence(self):
        data = json.loads(self.run_fmt("json").out)
        self.assertIn(GR_WORDING, data["meta"]["per_source"]["github"]["note"])
        self.assertIn(GR_WORDING, data["meta"]["note"])
        self.assertEqual(data["meta"]["per_source"]["github"]["records"], 1)


class DoneWhen2TokenSetNoSentence(unittest.TestCase):
    """With the token set, no such sentence appears."""

    def test_no_sentence_in_any_format(self):
        for fmt in ("compact", "md", "json"):
            with self.subTest(fmt=fmt):
                run = run_cli(["search", "salesforce flow", "--sources", "gh", "--format", fmt], FakeNet())
                self.assertEqual(run.rc, 0, run.out + run.logs)
                self.assertNotIn("running unauthenticated", run.out)
                self.assertTrue(run.net.to(ISSUES)[0][2].get("Authorization", "").startswith("Bearer "))

    def test_json_github_has_no_note(self):
        run = run_cli(["search", "salesforce flow", "--sources", "gh", "--format", "json"], FakeNet())
        data = json.loads(run.out)
        self.assertNotIn("note", data["meta"]["per_source"]["github"])
        self.assertNotIn("GITHUB_TOKEN", data["meta"]["note"])


class DoneWhen3GhGrWithoutTokenSentenceOncePerSource(unittest.TestCase):
    """`--sources gh,gr` without a token shows the sentence once per source, and both sources still answer."""

    def test_compact_header_once_per_source(self):
        run = run_cli(["search", "salesforce flow", "--sources", "gh,gr", "--format", "compact"], FakeNet(),
                      token=None)
        self.assertEqual(run.rc, 0, run.out + run.logs)
        self.assertEqual(run.header.count(GR_WORDING), 2, run.header)
        self.assertIn(f"github (1 records, fetched; {GR_WORDING})", run.header)
        self.assertIn(f"github_repos (4 records, fetched; {GR_WORDING})", run.header)
        self.assertNotIn("failed", run.header)

    def test_json_both_sources_answer_with_one_note_each(self):
        run = run_cli(["search", "salesforce flow", "--sources", "gh,gr", "--format", "json"], FakeNet(),
                      token=None)
        data = json.loads(run.out)
        ps = data["meta"]["per_source"]
        self.assertEqual(ps["github"]["records"], 1)
        self.assertEqual(ps["github_repos"]["records"], 4)
        self.assertEqual(ps["github"]["note"].count(GR_WORDING), 1)
        self.assertEqual(ps["github_repos"]["note"].count(GR_WORDING), 1)
        self.assertEqual(data["meta"]["note"].count(GR_WORDING), 2)
        self.assertEqual({r["sources"] for r in data["rows"]} >= {"github", "github_repos"}, True)
        self.assertEqual(len(run.net.to(ISSUES)), 1)
        self.assertEqual(len(run.net.to(REPOS)), 1)


SKILL = ROOT / "docs" / "skill" / "SKILL.md"
TROUBLESHOOTING = ROOT / "docs" / "skill" / "references" / "troubleshooting.md"  # moved out of SKILL.md in issue #89
INSTALLED = Path.home() / ".claude" / "skills" / "pain-point-finder" / "SKILL.md"


class DoneWhen4SkillTroubleshootingAndInstalledCopy(unittest.TestCase):
    """The skill's troubleshooting line for gh mentions the header sentence; the installed copy stays
    byte-identical to docs/skill/SKILL.md."""

    def test_troubleshooting_line_for_github_mentions_sentence(self):
        lines = [ln for ln in TROUBLESHOOTING.read_text(encoding="utf-8").splitlines() if ln.startswith("- `github (")]
        self.assertTrue(lines, "no troubleshooting line for github")
        self.assertTrue(any(GR_WORDING in ln for ln in lines), lines)

    def test_installed_copy_is_byte_identical(self):
        if not INSTALLED.exists():
            self.skipTest(f"{INSTALLED} not present (as on CI)")
        self.assertEqual(INSTALLED.read_bytes(), SKILL.read_bytes())


if __name__ == "__main__":
    unittest.main()
