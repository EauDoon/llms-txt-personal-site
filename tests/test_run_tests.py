"""The parallel test runner must never report a pass it did not see."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASE = "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        %s\n"


class RunnerTests(unittest.TestCase):
    def run_files(self, **files: str) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as directory:
            tests = Path(directory) / "tests"
            tests.mkdir()
            for name, text in files.items():
                (tests / (name + ".py")).write_text(text, encoding="utf-8")
            return subprocess.run([sys.executable, str(ROOT / "scripts" / "run_tests.py"), "--tests", str(tests)],
                                  capture_output=True, text=True, encoding="utf-8", check=False)

    def test_passing_and_skipped_tests_pass(self) -> None:
        done = self.run_files(test_one=CASE % "pass", test_two=CASE % "self.skipTest('no junctions here')")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("2 tests in 2 files, 1 skipped", done.stdout)

    def test_one_bad_file_fails_the_run_and_shows_why(self) -> None:
        for label, text, shown in (("failure", CASE % "self.assertEqual(1, 2)", "1 != 2"),
                                   ("import error", "import not_a_module\n", "not_a_module"),
                                   ("no tests", "VALUE = 1\n", "Ran 0 tests"),
                                   ("early exit", "import os\nos._exit(0)\n", "FAIL  test_two.py")):
            with self.subTest(case=label):
                done = self.run_files(test_one=CASE % "pass", test_two=text)
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertIn("FAILED: test_two.py", done.stdout)
                self.assertIn(shown, done.stdout)

    def test_an_empty_directory_is_not_a_pass(self) -> None:
        self.assertEqual(self.run_files().returncode, 1)


if __name__ == "__main__":
    unittest.main()
