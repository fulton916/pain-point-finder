# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Acceptance tests for issue #155: more than one `ideas pull` at the same time. Real processes, a fake site, temp
folders. No network, no Chrome."""
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import collect_ideaexchange as collector
import idea_review as review
import import_ideaexchange as ie
from common import ROOT
from tests.test_idea_pull import card

# One real `ppf.py ideas pull` in its own process. The real list reader keeps its checkpoint files, the real loop saves
# the texts and the failed-idea notes, and the real review writes the list, history and workbook. Only the site is fake.
# Ideas 3 and 7 of each category are gone from the site. argv: folder, category, first number, how many, hold file.
WORKER = """
import os, sys, time
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
import collect_ideaexchange as collector
import idea_review, ppf
from tests.test_idea_pull import LONG, card
import import_ideaexchange as ie

root, category, first, count = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
hold = Path(sys.argv[5]) if len(sys.argv) > 5 else None
# tests/__init__.py blanks these on import, so they are set afterwards
os.environ.update(PPF_IE_LOCAL_CSV=str(root / "list.db"), PPF_IE_EXPORTS_DIR="")
cfg = {"ideaexchange": {"csv_path": str(root / "starter.csv"), "db_path": str(root / "list.db")}}

@contextmanager
def browser(until=None):
    yield "page"

def read_idea(page, url):
    n = int(url[-15:-3])
    if hold:
        print("reading", flush=True)
        while not hold.exists():
            time.sleep(0.05)
    time.sleep(0.02)
    if n - first in (3, 7):
        return None
    return {**card(n, category), "text": LONG + " Idea %d ends here." % n, "text_status": ie.FULL}

(root / ("ready-%d" % first)).touch()
while not (root / "go").exists():
    time.sleep(0.02)
with patch.object(collector, "DELAY", 0), patch.object(collector, "browser", browser), \\
        patch.object(collector, "filter_options", lambda page: {category: None}), \\
        patch.object(collector, "choose", lambda *a: None), \\
        patch.object(collector, "collect", lambda page, name, path: [card(first + i, category) for i in range(count)]), \\
        patch.object(collector, "read_idea", read_idea), patch.object(idea_review, "runtime"), \\
        patch.object(ppf.common, "load_config", return_value=cfg):
    sys.exit(ppf.main(["ideas", "pull", category]))
"""


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dir = self.root / "ideaexchange"
        self.dir.mkdir()
        ie.save_rows(self.root / "starter.csv", [dict(card(900, "Service - Knowledge"), votes="12")])


class TwoPullsAtOnce(Base):
    """Done when: two pulls of different categories can run at once and no text, checkpoint or note is lost."""

    def start(self, category, first, count, hold=None):
        words = [str(self.root), category, str(first), str(count)] + ([str(hold)] if hold else [])
        p = subprocess.Popen([sys.executable, "-c", WORKER, *words], cwd=ROOT, text=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.addCleanup(p.communicate)
        self.addCleanup(p.kill)
        return p

    def test_two_categories_at_once_lose_no_text_checkpoint_or_failed_idea_note(self):
        count = 40
        a = self.start("Slack", 100, count)
        b = self.start("Tableau & Analytics", 500, count)
        deadline = time.monotonic() + 60
        while not all((self.root / f"ready-{n}").exists() for n in (100, 500)):
            self.assertLess(time.monotonic(), deadline, "the workers did not start")
            time.sleep(0.05)
        (self.root / "go").touch()
        outputs = [p.communicate(timeout=300)[0] for p in (a, b)]
        self.assertEqual([a.returncode, b.returncode], [0, 0], "\n".join(outputs))

        rows = {int(r["url"][-15:-3]): r for r in ie.read_rows(self.root / "list.db")}
        gone = {103, 107, 503, 507}
        wanted = {first + i for first in (100, 500) for i in range(count)}
        self.assertLessEqual(wanted, rows.keys())
        self.assertEqual({n for n in wanted if rows[n]["text_status"] == ie.PAGE}, wanted - gone)
        noted = json.loads((self.dir / "unreadable.json").read_text(encoding="utf-8"))
        self.assertEqual({int(u[-15:-3]) for u in noted}, gone)
        state = review.last_snapshot(self.root / "list.db")
        self.assertLessEqual({"Slack", "Tableau & Analytics"}, set(state["coverage"]))
        self.assertEqual(len(state["ideas"]), len(rows))
        self.assertEqual(list(self.dir.glob("pending*.json")), [])
        self.assertEqual(list(self.dir.rglob("*.tmp")), [])
        self.assertEqual(len(list((self.dir / "checkpoints").iterdir())), 2)

    def test_a_second_run_of_the_same_pull_is_refused_with_a_plain_sentence(self):
        """Done when: a second run of the same pull is refused with a plain sentence."""
        hold = self.root / "release"
        (self.root / "go").touch()
        first = self.start("Slack", 100, 2, hold)
        watchdog = threading.Timer(60, first.kill)
        watchdog.start()
        self.addCleanup(watchdog.cancel)
        seen = []
        for line in first.stdout:
            seen.append(line)
            if line.strip() == "reading":
                break
        self.assertIn("reading\n", seen, "".join(seen))

        second = self.start("slack", 100, 2)
        out = second.communicate(timeout=60)[0]
        self.assertEqual(second.returncode, 2, out)
        self.assertIn("A run for slack is already going. Wait for it, or stop it first.", out)
        self.assertNotIn("Traceback", out)

        hold.touch()
        self.assertEqual(first.wait(timeout=60), 0)
        again = self.start("Slack", 100, 2)  # once the first has ended, the same pull may run
        out = again.communicate(timeout=60)[0]
        self.assertEqual(again.returncode, 0, out)


class OldPendingFileResumes(Base):
    """Done when: an unfinished refresh saved as pending.json still resumes."""

    def resume(self, available, saved_names, requested):
        job = {"categories": saved_names, "id": str(time.time_ns())}
        collector.write_json(self.dir / "pending.json", job)
        folder = self.dir / "checkpoints" / job["id"]
        folder.mkdir(parents=True)
        for i, name in enumerate(saved_names):
            collector.write_json(folder / f"{i}.json", {"done": True, "rows": [card(i + 1, name)]})

        def read_again(*args, **kwargs):
            raise AssertionError("the saved checkpoint was not used: the list is read from the start")

        with patch.object(collector, "filter_options", return_value={n: None for n in available}), \
                patch.object(collector, "choose"), patch.object(collector, "collect", read_again), \
                patch.object(collector, "read_named", read_again), patch("builtins.print"):
            data = collector.pull("page", self.dir, requested)
        self.assertEqual(list(data), saved_names)
        self.assertEqual(data.manifest, self.dir / "pending.json")

    def test_one_category_pull_resumes_from_pending_json(self):
        self.resume(["Slack", "Sales"], ["Slack"], ["slack"])

    def test_sub_category_pull_resumes_from_pending_json(self):
        self.resume(["Service"], ["Service - Knowledge"], ["service - Knowledge"])

    def test_refresh_of_named_categories_resumes_from_pending_json(self):
        self.resume(["Sales", "Service"], ["Sales", "Service"], ["Sales", "Service"])

    def test_refresh_all_resumes_from_pending_json(self):
        # `ideas refresh --all` asks for None, and the old file holds every category by name.
        self.resume(["Sales", "Service"], ["Sales", "Service"], None)


if __name__ == "__main__":
    unittest.main()
