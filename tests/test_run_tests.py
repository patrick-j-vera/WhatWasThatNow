"""Unit tests for scripts/run_tests.py.

The tests drive ``main`` with an injected process runner, so they verify the
command selection, environment, working directory and exit-status propagation
without starting a second test suite. They use unittest so they also run
through the script's own standard library fallback.
"""

import importlib.util
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]

_SPEC = importlib.util.spec_from_file_location(
    "run_tests", REPO_ROOT / "scripts" / "run_tests.py"
)
run_tests = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(run_tests)


class RunTestsTest(unittest.TestCase):
    def make_runner(self, status=0):
        calls = []

        def runner(command, cwd, env):
            calls.append({"command": command, "cwd": cwd, "env": env})
            return SimpleNamespace(returncode=status)

        return runner, calls

    def test_uses_pytest_when_importable(self):
        runner, calls = self.make_runner()

        status = run_tests.main([], runner=runner, has_pytest=lambda: True)

        self.assertEqual(status, 0)
        self.assertEqual(calls[0]["command"][1:4], ["-m", "pytest", "-q"])
        self.assertEqual(calls[0]["cwd"], REPO_ROOT)
        self.assertEqual(calls[0]["env"]["PYTHONDONTWRITEBYTECODE"], "1")

    def test_falls_back_to_unittest_discovery_without_pytest(self):
        runner, calls = self.make_runner()

        status = run_tests.main(["--verbose"], runner=runner, has_pytest=lambda: False)

        self.assertEqual(status, 0)
        self.assertEqual(
            calls[0]["command"][1:6], ["-m", "unittest", "discover", "-s", "tests"]
        )
        self.assertEqual(calls[0]["command"][-1], "--verbose")

    def test_returns_the_underlying_failure_status(self):
        runner, _calls = self.make_runner(status=5)

        self.assertEqual(
            run_tests.main([], runner=runner, has_pytest=lambda: True), 5
        )

    def test_pytest_availability_is_detected_from_the_import_system(self):
        with mock.patch.object(
            run_tests.importlib.util, "find_spec", lambda name: object()
        ):
            self.assertTrue(run_tests.pytest_available())

        with mock.patch.object(
            run_tests.importlib.util, "find_spec", lambda name: None
        ):
            self.assertFalse(run_tests.pytest_available())


if __name__ == "__main__":
    unittest.main()
