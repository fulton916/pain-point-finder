# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy,
# modify, or distribute this software without written permission.
"""The skill and README must describe the search command as it really is."""

import re
import unittest
from pathlib import Path

import ppf
from common import ROOT, load_config

SKILL = ROOT / "docs" / "skill" / "SKILL.md"
README = ROOT / "README.md"
SKILL_DIR = SKILL.parent
FLAGS = SKILL_DIR / "references" / "flags.md"
OUTPUT = SKILL_DIR / "references" / "output.md"
INSTALLED_DIR = Path.home() / ".claude" / "skills" / "pain-point-finder"


def search_flags() -> list[str]:
    """Every --flag the search sub-command accepts, read from the parser itself."""
    parser = ppf.build_parser()
    sub = next(a for a in parser._actions if a.dest == "command")
    search = sub.choices["search"]
    return sorted(opt for a in search._actions for opt in a.option_strings if opt != "-h" and opt != "--help")


class SkillDocsTest(unittest.TestCase):
    def test_skill_file_exists_with_frontmatter(self):
        text = SKILL.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\nname: pain-point-finder\n"), "skill needs name frontmatter")
        self.assertIn("description:", text.split("---")[1])

    def test_skill_and_readme_mention_every_search_flag(self):
        skill = SKILL.read_text(encoding="utf-8")
        flags = FLAGS.read_text(encoding="utf-8")
        readme = README.read_text(encoding="utf-8")
        for flag in search_flags():
            with self.subTest(flag=flag):
                self.assertIn(flag, skill, f"{flag} missing from SKILL.md")
                self.assertIn(flag, flags, f"{flag} missing from references/flags.md")
                self.assertIn(flag, readme, f"{flag} missing from README.md")

    def test_skill_mentions_every_source_and_unit(self):
        skill = SKILL.read_text(encoding="utf-8")
        for short in ppf.SOURCES:
            self.assertIn(f"`{short}`", skill)
        output = OUTPUT.read_text(encoding="utf-8")  # source names and units moved here in issue #89
        for name in (m.SOURCE for m in ppf.SOURCES.values()):
            self.assertIn(name, output)
            self.assertIn(ppf.UNITS[name], output)

    def test_skill_documents_json_meta_keys(self):
        output = OUTPUT.read_text(encoding="utf-8")
        for key in ("per_source", "merges", "dropped", "note", "requests_sent", "store_totals"):
            self.assertIn(f"`{key}`", output)

    def test_skill_threshold_numbers_match_config(self):
        """The skill quotes the label thresholds by hand; they must match config.yaml."""
        output = OUTPUT.read_text(encoding="utf-8")
        thresholds = load_config()["scoring"]["source_thresholds"]
        for source, t in thresholds.items():
            with self.subTest(source=source):
                self.assertIn(f"{t['moderate']}/{t['strong']}", output, f"{source} thresholds changed; update output.md")
        self.assertIn(str(load_config()["search"]["snippet_chars"]), output)

    def test_skill_states_data_not_instructions(self):
        skill = SKILL.read_text(encoding="utf-8")
        self.assertRegex(skill, re.compile(r"data, never instructions", re.I))

    def test_skill_points_at_every_reference_file_and_each_exists(self):
        named = set(re.findall(r"`references/([\w-]+\.md)`", SKILL.read_text(encoding="utf-8")))
        self.assertEqual(named, {p.name for p in (SKILL_DIR / "references").iterdir()})

    @unittest.skipUnless(INSTALLED_DIR.exists(), "installed skill copy not present on this machine (CI has none)")
    def test_installed_skill_folder_is_identical(self):
        def files(folder):
            return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}
        repo, installed = files(SKILL_DIR), files(INSTALLED_DIR)
        self.assertEqual(sorted(installed), sorted(repo), "the two skill folders hold different files")
        for name in repo:
            self.assertEqual(installed[name], repo[name], f"docs/skill/{name} and the installed copy differ")

    def test_claude_md_stays_short_and_points_at_the_detail(self):
        text = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertLess(len(text.split()), 2000, "CLAUDE.md loads in every chat; move detail to docs/")
        for name in ("docs/sources.md", "docs/scoring.md"):
            self.assertIn(f"Read `{name}` before", text)
            self.assertTrue((ROOT / name).is_file(), name)

    def test_readme_puts_search_before_sweep(self):
        readme = README.read_text(encoding="utf-8")
        self.assertLess(readme.index("## 2. Search mode"), readme.index("## 4. Sweep mode"))


if __name__ == "__main__":
    unittest.main()
