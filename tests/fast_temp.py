# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.
"""Test temp files on C: when the normal temp folder is on another drive, which can be a slow hard disk.

Does nothing on Linux or macOS, when the temp folder is already on C:, or when C: has under 5 GB free. Each run gets its
own folder, removed when Python ends. One left by a run that was stopped is removed by a run a day later."""
import atexit
import os
import shutil
import tempfile
import time
from pathlib import Path

FAST_ROOT = Path("C:/Temp/test-runs")
MIN_FREE_BYTES = 5 * 1024 ** 3
DAY = 24 * 60 * 60


def use_fast_temp(normal=None, root=FAST_ROOT, windows=os.name == "nt", free=None):
    """The new temp folder, or None when nothing changed."""
    if not windows or str(normal or tempfile.gettempdir()).lower().startswith("c:"):
        return None
    try:
        if (shutil.disk_usage(Path(root).anchor).free if free is None else free) < MIN_FREE_BYTES:
            return None
        Path(root).mkdir(parents=True, exist_ok=True)
        for old in Path(root).iterdir():
            if time.time() - old.stat().st_mtime > DAY:
                shutil.rmtree(old, ignore_errors=True)
        folder = tempfile.mkdtemp(prefix="run-", dir=root)
    except OSError:
        return None
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    os.environ["TEMP"] = os.environ["TMP"] = tempfile.tempdir = folder      # also for the programs a test starts
    return folder
