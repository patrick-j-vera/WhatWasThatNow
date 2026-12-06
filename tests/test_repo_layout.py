"""Minimal automated check for the P0-T1 repository layout.

Uses only the Python standard library (unittest) so no dependency install is
needed yet. Later phases move to pytest once the ingest package and its
dependencies exist.
"""

import os
import re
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

    def test_agents_md_points_to_plan_section_0(self):
        path = os.path.join(REPO_ROOT, "AGENTS.md")
        self.assertTrue(os.path.isfile(path), "missing AGENTS.md")
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
        references = re.findall(r"[\w./-]+\.md", text)
        self.assertTrue(references, "AGENTS.md references no markdown path")
        referenced = re.sub(r"[.,;:]+$", "", references[0])
        plan_path = os.path.join(REPO_ROOT, referenced)
        self.assertTrue(os.path.isfile(plan_path), f"missing {referenced}")
        with open(plan_path, "r", encoding="utf-8") as f:
            headings = {line.strip() for line in f}
        self.assertIn("0. How to use this document", headings)


if __name__ == "__main__":
    unittest.main()
