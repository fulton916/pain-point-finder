# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Issue #86: VA claim questions are not sent to law or money Stack Exchange. A measurement on 2026-12-06
found nothing useful there in any variant, so such a question now skips `se` with a note (issue #80).
Reads the real config.yaml; no network."""

import re
import unittest

import collect_se
from common import load_config


class NoVaToLawOrMoneyTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()

    def test_no_va_key_maps_to_law_or_money(self):
        for key, site in self.cfg["stackexchange"]["sites"].items():
            words = re.findall(r"[a-z]+", str(key).lower())
            if "va" in words or any(w.startswith("veteran") for w in words):
                with self.subTest(key=key):
                    self.assertNotIn(str(site).lower(), {"law", "money"})

    def test_va_claim_question_has_no_site(self):
        self.assertEqual(collect_se.choose_site(self.cfg, "va claim tinnitus")[0], "")

    def test_rest_of_the_map_is_kept(self):
        sites = self.cfg["stackexchange"]["sites"]
        self.assertEqual(sites["law"], "law")
        self.assertEqual(sites["lawyer"], "law")
        self.assertEqual(sites["tax"], "money")
        self.assertEqual(sites["bread"], "cooking")


if __name__ == "__main__":
    unittest.main()
