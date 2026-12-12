"""Automated check for the P0-T1 repository layout.

Plain pytest tests; the suite runs under `python3 -m pytest`.
"""

import os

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


def test_expected_directories_exist():
    for rel in EXPECTED_DIRS:
        path = os.path.join(REPO_ROOT, rel)
        assert os.path.isdir(path), f"missing directory: {rel}"


def test_plan_document_exists_and_is_non_empty():
    path = os.path.join(REPO_ROOT, "docs", "plan.md")
    assert os.path.isfile(path), "missing docs/plan.md"
    with open(path, "rb") as f:
        data = f.read()
    assert len(data) > 0, "docs/plan.md is empty"
