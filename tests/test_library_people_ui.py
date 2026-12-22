"""Run the Node behaviour test for the Library person suggestion rules."""

import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEST_FILE = ROOT / "tests" / "ui" / "library-people.test.mjs"


@unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
class LibraryPeopleBehaviourTests(unittest.TestCase):
    def test_suggestion_rules_in_node(self):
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
        self.assertIn("library people behaviour tests passed", result.stdout)


if __name__ == "__main__":
    unittest.main()
