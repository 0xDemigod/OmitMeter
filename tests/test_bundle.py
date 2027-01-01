from pathlib import Path
import unittest

from tools.pack import bundle


class BundleTests(unittest.TestCase):
    def test_checked_in_bundle_matches_source(self):
        path = Path(__file__).resolve().parents[1] / "standalone" / "omitmeter.py"
        self.assertTrue(
            path.read_bytes() == bundle().encode("utf-8"),
            "Standalone bundle is stale. Run python tools/pack.py and copy "
            "dist/omitmeter.py to standalone/omitmeter.py.",
        )
