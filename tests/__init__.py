# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

import os

from tests.fast_temp import use_fast_temp

os.environ["PPF_IE_EXPORTS_DIR"] = ""  # never read the real exports on this machine (issue #102)
os.environ["PPF_IE_LOCAL_CSV"] = ""  # nor the full list kept on this machine (issue #102)
use_fast_temp()  # temp files on a fast drive
