"""Run the Node behaviour test for the pure Series grouping module."""

import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEST_FILE = ROOT / "tests" / "ui" / "series-groups.test.mjs"


@unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
class SeriesGroupsBehaviourTests(unittest.TestCase):
    def test_grouping_rules_in_node(self):
        result = subprocess.run(
            ["node", str(TEST_FILE)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(
            result.returncode,
            0,
            msg=f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
        )
        self.assertIn("series-groups behaviour tests passed", result.stdout)


if __name__ == "__main__":
    unittest.main()
