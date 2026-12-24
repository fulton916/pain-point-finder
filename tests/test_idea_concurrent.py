# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Issue #155: more than one `ideas pull` at the same time."""

import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import collect_ideaexchange as collector
import idea_review
import import_ideaexchange as ie
from common import ROOT

HOLD = """
import sys
from pathlib import Path
import import_ideaexchange as ie
with ie.file_lock(Path(sys.argv[1])):
    print("held", flush=True)
    sys.stdin.readline()
"""


class Concurrent(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def hold(self, path):
        other = subprocess.Popen([sys.executable, "-c", HOLD, str(path)], cwd=ROOT, text=True,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(other.communicate)
        self.addCleanup(other.kill)
        self.assertEqual(other.stdout.readline().strip(), "held")
        return other

    def test_another_process_holds_the_lock_until_it_ends_even_when_killed(self):
        path = self.dir / "a.lock"
        other = self.hold(path)
        with ie.file_lock(path, wait=False) as mine:
            self.assertFalse(mine)
        other.kill()
        other.wait()
        with ie.file_lock(path) as mine:
            self.assertTrue(mine)

    def test_the_same_pull_is_refused_and_another_one_is_not(self):
        self.hold(self.dir / f"run-{collector.run_key(['Service'])}.lock")
        with self.assertRaisesRegex(ValueError, "already going"):
            with idea_review.only_one(self.dir, ["service"]):
                pass
        with idea_review.only_one(self.dir, ["Tableau & Analytics"]):
            pass

    def test_each_pull_has_its_own_checkpoint(self):
        a = collector.manifest_of(self.dir, ["Service"])
        b = collector.manifest_of(self.dir, ["Tableau & Analytics"])
        self.assertNotEqual(a, b)
        self.assertEqual(a, collector.manifest_of(self.dir, ["service"]))

    def test_an_old_pending_file_belongs_only_to_its_own_pull(self):
        old = self.dir / "pending.json"
        collector.write_json(old, {"categories": ["Service"], "id": "1"})
        self.assertEqual(collector.manifest_of(self.dir, ["Service"]), old)
        self.assertNotEqual(collector.manifest_of(self.dir, ["Platform"]), old)

    def test_a_refusal_in_one_run_stops_the_others_but_not_a_later_one(self):
        self.addCleanup(setattr, collector._shared, "file", None)
        collector.watch_refusals(self.dir)
        collector.check_time()
        collector.write_json(self.dir / "refused.json", time.time())  # another run was turned away
        with self.assertRaises(collector.RefusedElsewhere):
            collector.check_time()
        time.sleep(0.05)
        collector.watch_refusals(self.dir)  # started after it
        collector.check_time()

    def test_a_sub_category_waits_for_its_category(self):
        with idea_review.only_one(self.dir, ["Service"]):
            with self.assertRaisesRegex(ValueError, "already going"):
                with idea_review.only_one(self.dir, ["Service - Knowledge"]):
                    pass

    def test_a_damaged_old_pending_file_is_ignored(self):
        (self.dir / "pending.json").write_text("{", encoding="utf-8")
        self.assertNotEqual(collector.manifest_of(self.dir, ["Service"]).name, "pending.json")


if __name__ == "__main__":
    unittest.main()
