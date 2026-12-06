"""Run the repository's Python tests.

Uses pytest when it is importable, otherwise falls back to the standard
library's unittest discovery so a fresh clone without the development
dependencies can still run the suite. The exit status is the underlying test
runner's status, so the configured check fails exactly when the tests fail.
"""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path


def repo_root() -> Path:
    """Return the repository root (the parent of this script's directory)."""
    return Path(__file__).resolve().parent.parent


def pytest_available() -> bool:
    """Return True when pytest can be imported in this interpreter."""
    return importlib.util.find_spec("pytest") is not None


def build_command(pytest_present: bool, arguments) -> list:
    """Return the test command for the chosen runner."""
    if pytest_present:
        return [sys.executable, "-m", "pytest", "-q", *arguments]
    return [
        sys.executable,
        "-m",
        "unittest",
        "discover",
        "-s",
        "tests",
        *arguments,
    ]


def main(argv=None, runner=None, has_pytest=None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if runner is None:
        runner = subprocess.run
    if has_pytest is None:
        has_pytest = pytest_available
    environment = dict(os.environ)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    command = build_command(has_pytest(), arguments)
    return runner(command, cwd=repo_root(), env=environment).returncode


if __name__ == "__main__":
    raise SystemExit(main())
