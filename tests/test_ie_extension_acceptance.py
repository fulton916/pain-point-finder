# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #102 (IdeaExchange list-page export extension, import, guards), written from the
issue's "Done when" lines and decision lines. No network. Never reads D:/Downloads or the real full list: every
test uses a temp folder and sets PPF_IE_EXPORTS_DIR / PPF_IE_LOCAL_CSV itself."""

from __future__ import annotations

import csv
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import import_ideaexchange as ie  # noqa: E402
import merge_and_score  # noqa: E402
from common import ROOT, load_config  # noqa: E402

BASE = "https://ideas.salesforce.com/s/idea/"
EXPORT_COLS = ["title", "url", "points", "status", "substatus", "posted_date", "category", "text", "text_status",
               "votes", "update_text", "release", "release_url", "merged_into", "page_read"]  # issue #152
STARTER = ["Report limit on rows", BASE + "a0BMADEUP000001AAA", "1000", "120", "Open", "2010-01-02", "5", "Submitted"]


def exp(n, title, points="450", status="Open", sub="", date="2015-03-05", cat="Platform - Lists", tail=""):
    return [title, f"{BASE}a0BMADEUP00000{n}AAA{tail}", points, status, sub, date, cat]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.csv = self.dir / "starter.csv"
        self.full = self.dir / "full.csv"
        self.cfg = {"topic": "Salesforce", "ideaexchange": {"csv_path": str(self.csv), "exports_dir": str(self.dir),
                                                             "add_topic_below": 3}}
        env = mock.patch.dict(os.environ, {"PPF_IE_EXPORTS_DIR": "", "PPF_IE_LOCAL_CSV": ""})
        env.start()
        self.addCleanup(env.stop)
        self.write(self.csv, ie.REQUIRED_COLUMNS + ["substatus"], [STARTER])

    def write(self, path, header, rows):
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows([header, *rows])
        return path

    def export(self, stamp, *rows):
        return self.write(self.dir / f"ideaexchange-export-{stamp}.csv", EXPORT_COLS, rows)

    def merge(self, *files):
        with redirect_stdout(io.StringIO()):
            ie.merge_exports(self.csv, list(files))
        with open(self.csv, encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))

    def search(self, query="report"):
        info = []
        return ie.search(None, self.cfg, query, None, info=info, notes=[]), info


class ExtensionAcceptance(unittest.TestCase):
    def test_manifest_grants_access_to_no_other_site(self):
        m = json.loads((ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(m["manifest_version"], 3)
        self.assertEqual(m["host_permissions"], ["https://ideas.salesforce.com/*"])
        for key in ("content_scripts", "background", "optional_host_permissions", "externally_connectable"):
            self.assertNotIn(key, m, f"{key} would let it run or reach beyond the click")

    def test_runs_on_click_only_and_makes_no_requests(self):
        popup = (ROOT / "extension" / "popup.js").read_text(encoding="utf-8")
        extract = (ROOT / "extension" / "extract.js").read_text(encoding="utf-8")
        self.assertIn('addEventListener("click", start)', popup)
        before_start = popup.split("async function start")[0]
        self.assertNotIn("executeScript({ target: { tabId }, files", before_start)
        for call in ("fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket", "window.open", "tabs.create", "tabs.update"):
            self.assertNotIn(call, popup + extract)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_csv_has_the_promised_columns_and_loading_the_file_exports_nothing(self):
        js = ("const x=require(process.argv[1]);const rows=[{title:'=SUM(A1)',url:'u',points:'5',status:'Open',substatus:'',"
              "posted_date:'2020-01-02',category:'Sales - X'},{title:'a, \"b\"',url:'v',points:'',status:'',substatus:'',"
              "posted_date:'',category:''}];console.log(JSON.stringify({cols:x.COLUMNS,csv:x.toCsv(rows),running:x.job.running,"
              "rows:x.job.rows||0}))")
        out = subprocess.run(["node", "-e", js, str(ROOT / "extension" / "extract.js")], capture_output=True,
                             text=True, encoding="utf-8", check=True).stdout
        data = json.loads(out)
        self.assertEqual(data["cols"], EXPORT_COLS)
        self.assertEqual(EXPORT_COLS, ie.EXPORT_COLUMNS)
        self.assertEqual((data["running"], data["rows"]), (False, 0))
        parsed = list(csv.reader(io.StringIO(data["csv"].lstrip("\ufeff"))))
        self.assertEqual(parsed[0], EXPORT_COLS)
        self.assertEqual(parsed[1][0], "'=SUM(A1)")  # formula mark; the import removes it
        self.assertEqual(parsed[2][0], 'a, "b"')


class ImportAcceptance(Base):
    def test_rows_are_deduped_by_idea_url(self):
        first = self.export("1", exp(2, "Report two"), exp(3, "Report three"))
        again = self.export("2", exp(2, "Report two", "900", tail="?x=1"), exp(3, "Report three"))
        rows = self.merge(first, again)
        self.assertEqual(len(rows), 3)  # starter + two ideas, not five
        self.assertEqual(len({ie.idea_key(r["url"]) for r in rows}), 3)

    def test_same_idea_with_15_or_18_char_id_is_one_row(self):
        a = exp(2, "Report two")
        b = list(a)
        b[1] = BASE + "a0BMADEUP000002"  # 15-char form of the same record
        rows = self.merge(self.export("1", a), self.export("2", b))
        self.assertEqual(len(rows), 2)

    def test_existing_real_votes_are_kept_and_new_votes_are_estimated(self):
        starter_url = STARTER[1]
        rows = self.merge(self.export("1", [STARTER[0], starter_url, "99999", "Open", "", "2010-01-02", "Platform - Lists"],
                                       exp(2, "Report two", "4550")))
        by = {r["url"][-4]: r for r in rows}
        self.assertEqual(by["1AAA"[:1]]["votes"], "120")
        self.assertEqual(by["1"]["votes_estimated"], "")
        self.assertEqual((by["2"]["votes"], by["2"]["votes_estimated"]), ("455", "yes"))

    def test_category_is_added(self):
        rows = self.merge(self.export("1", exp(2, "Report two", cat="Sales - Teapots"),
                                       [STARTER[0], STARTER[1], "1000", "Open", "", "", "Service - Cases"]))
        self.assertIn("category", rows[0])
        self.assertEqual({r["category"] for r in rows}, {"Sales - Teapots", "Service - Cases"})


class SearchBeyondOldRows(Base):
    def test_search_finds_ideas_outside_the_starter_rows_after_import(self):
        self.assertEqual(self.search("report row limit formula")[0], [])
        os.environ["PPF_IE_LOCAL_CSV"] = str(self.full)
        self.full.write_bytes(self.csv.read_bytes())
        self.merge_into_full(self.export("1", exp(2, "Increase limit of row level formula in report", "45540")))
        records, _ = self.search("report row limit formula")
        self.assertEqual([r["score"] for r in records], [4554])
        self.assertTrue(records[0]["url"].startswith(BASE))

    def merge_into_full(self, *files):
        with redirect_stdout(io.StringIO()):
            ie.merge_exports(self.full, list(files))


class AddTopicAcceptance(Base):
    def test_below_threshold_prints_one_line_with_encoded_link(self):
        line = ie.add_topic_note(self.cfg, "Salesforce report & row limit/é", 2)
        self.assertEqual(line.count("\n"), 0)
        self.assertIn("https://ideas.salesforce.com/s/search#q=report%20%26%20row%20limit%2F%C3%A9&t=All&sort=relevancy", line)
        self.assertNotIn("Salesforce%20", line)  # the topic word is not part of the link
        self.assertIn(" ".join(unquote(line).split("#q=")[1].split("&t=")[0].split()), "report & row limit/é")

    def test_at_or_above_threshold_prints_nothing(self):
        self.assertEqual([bool(ie.add_topic_note(self.cfg, "report", n)) for n in (0, 1, 2, 3, 4, 100)],
                         [True, True, True, False, False, False])


class FullListGuards(Base):
    def test_every_search_says_how_many_ideas_it_searched(self):
        for q in ("report", "zzz-no-match"):
            _, info = self.search(q)
            self.assertIn("IdeaExchange: searched 1 of about 48,803 ideas.", info)

    def test_warning_when_the_full_list_is_missing_and_not_when_present(self):
        os.environ["PPF_IE_LOCAL_CSV"] = str(self.dir / "absent.csv")
        _, info = self.search("zzz")
        line = next(i for i in info if i.startswith("IdeaExchange: searched"))
        self.assertIn("WARNING", line)
        self.assertIn("absent.csv", line)
        os.environ["PPF_IE_LOCAL_CSV"] = str(self.full)
        self.write(self.full, ie.REQUIRED_COLUMNS, [STARTER[:8]])
        _, info = self.search("zzz")
        line = next(i for i in info if i.startswith("IdeaExchange: searched"))
        self.assertNotIn("WARNING", line)

    def test_starter_rows_are_not_touched_by_merge_into_the_full_list(self):
        os.environ["PPF_IE_LOCAL_CSV"] = str(self.full)
        before = self.csv.read_bytes()
        f = self.export("1", exp(2, "Report two", "5000"))
        with mock.patch.object(ie, "load_config", return_value={**self.cfg, "paths": {"raw_dir": str(self.dir)}}), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(ie.main(["--merge", str(f)]), 0)
        self.assertEqual(self.csv.read_bytes(), before)
        self.assertTrue(self.full.exists())

    def test_the_local_full_list_is_gitignored(self):
        ignored = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("ideaexchange_local.csv", ignored)
        self.assertEqual(load_config()["ideaexchange"]["local_csv_path"], "data/ideaexchange_local.csv")
        tracked = subprocess.run(["git", "ls-files", "data/ideaexchange_local.csv"], cwd=ROOT, capture_output=True,
                                 text=True).stdout.strip()
        self.assertEqual(tracked, "")

    def test_doctor_shows_the_count(self):
        import doctor
        self.assertIn("1 of about 48,803 ideas", doctor.check_ie(None, self.cfg))

    def test_add_topic_line_gives_the_count(self):
        self.assertIn("in 1 saved ideas (of about 48,803)", ie.add_topic_note(self.cfg, "report", 0))


class PartialStatus(Base):
    def rows(self, *subs):
        return [["Idea %s" % i, BASE + f"a0BMADEUP00000{i}AAA", "9000", "900", "Delivered", "2010-01-02", "", s]
                for i, s in enumerate(subs, start=1)]

    def test_delivered_partial_is_shown_as_partial_and_others_stay(self):
        self.write(self.csv, ie.REQUIRED_COLUMNS + ["substatus"], self.rows("Partial", "Complete", ""))
        records, _ = self.search("idea")
        self.assertEqual(sorted(r["status"] for r in records), ["Delivered", "Delivered", "Partial"])

    def test_open_with_partial_substatus_is_not_relabelled(self):
        self.write(self.csv, ie.REQUIRED_COLUMNS + ["substatus"],
                   [["Idea 1", BASE + "a0BMADEUP000001AAA", "9000", "900", "Open", "2010-01-02", "", "Partial"]])
        self.assertEqual(self.search("idea")[0][0]["status"], "Open")

    def test_weight_is_half_and_delivered_a_quarter_and_partial_can_be_strong(self):
        scoring = load_config()["scoring"]
        self.assertEqual(merge_and_score.status_weight("Partial", scoring), 0.5)
        self.assertEqual(merge_and_score.status_weight("Delivered", scoring), 0.25)
        self.assertIn("partial", merge_and_score.OPEN_STATUSES)
        self.assertEqual(scoring["source_thresholds"]["ideaexchange"]["strong"], 500)


class DocsAcceptance(unittest.TestCase):
    def read(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_readme_has_load_and_export_steps(self):
        text = self.read("README.md").lower()
        for word in ("load unpacked", "extension", "export", "--merge"):
            self.assertIn(word, text)

    def test_sources_md_gives_n_of_about_pool_date_and_refresh(self):
        text = self.read("docs/sources.md")
        self.assertIn("of about 48,803", text)
        self.assertIn("exported 2026-12-20", text)
        self.assertIn("Refresh:", text)

    def test_skill_passes_the_add_topic_line_on_and_installed_copy_matches(self):
        self.assertIn("Pass the add-topic line on", self.read("docs/skill/references/salesforce.md"))  # moved in issue #168
        self.assertIn("ideaexchange: 1 match in 30 saved ideas", self.read("docs/skill/SKILL.md"))
        installed = Path.home() / ".claude" / "skills" / "pain-point-finder"
        if not installed.exists():
            self.skipTest("skill not installed on this machine")
        src = ROOT / "docs" / "skill"
        files = sorted(p.relative_to(src) for p in src.rglob("*") if p.is_file())
        self.assertEqual(files, sorted(p.relative_to(installed) for p in installed.rglob("*") if p.is_file()))
        for rel in files:
            self.assertEqual((src / rel).read_bytes(), (installed / rel).read_bytes(), str(rel))


if __name__ == "__main__":
    unittest.main()
