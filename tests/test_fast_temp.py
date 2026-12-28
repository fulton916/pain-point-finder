# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.
"""The folder test temp files go to (fast_temp.py)."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.fast_temp import MIN_FREE_BYTES, use_fast_temp


class FastTempTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "runs"
        for patch in (mock.patch.dict(os.environ), mock.patch.object(tempfile, "tempdir", tempfile.tempdir)):
            patch.start()
            self.addCleanup(patch.stop)

    def use(self, **changes):
        return use_fast_temp(**{"normal": "D:/Temp", "root": self.root, "windows": True, "free": MIN_FREE_BYTES, **changes})

    def test_each_run_gets_its_own_folder(self):
        first, second = self.use(), self.use()
        self.assertNotEqual(first, second)
        self.assertEqual(Path(second).parent, self.root)
        self.assertEqual([os.environ["TEMP"], os.environ["TMP"], tempfile.gettempdir()], [second] * 3)

    def test_nothing_changes_when_it_would_not_help(self):
        before = tempfile.gettempdir()
        for changes in ({"windows": False}, {"normal": "c:\\Users\\x\\Temp"}, {"free": MIN_FREE_BYTES - 1}):
            self.assertIsNone(self.use(**changes), changes)
        self.assertFalse(self.root.exists())
        self.assertEqual(tempfile.gettempdir(), before)

    def test_only_a_day_old_folder_is_removed(self):
        old, new = self.root / "run-old", self.root / "run-new"
        old.mkdir(parents=True)
        new.mkdir()
        two_days_ago = time.time() - 2 * 24 * 60 * 60
        os.utime(old, (two_days_ago, two_days_ago))
        self.use()
        self.assertEqual([old.exists(), new.exists()], [False, True])
