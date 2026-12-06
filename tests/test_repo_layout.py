"""Automated check for the P0-T1 repository layout.

Uses only the Python standard library (unittest); the suite itself runs under
pytest (the plan's chosen runner). P0-T3 moved the suite to pytest.
"""

import os
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

EXPECTED_DIRS = [
    "ingest",
    "worker",
    "web",
    "db",
    os.path.join("data", "sample"),
    "docs",
    "tests",
]


class RepoLayoutTest(unittest.TestCase):
    def test_expected_directories_exist(self):
        for rel in EXPECTED_DIRS:
            path = os.path.join(REPO_ROOT, rel)
            self.assertTrue(os.path.isdir(path), f"missing directory: {rel}")

    def test_plan_document_exists_and_is_non_empty(self):
        path = os.path.join(REPO_ROOT, "docs", "plan.md")
        self.assertTrue(os.path.isfile(path), "missing docs/plan.md")
        with open(path, "rb") as f:
            data = f.read()
        self.assertGreater(len(data), 0, "docs/plan.md is empty")


if __name__ == "__main__":
    unittest.main()
