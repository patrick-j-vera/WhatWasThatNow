"""Semantic tests for the pull-request checks workflow.

The workflow YAML is parsed into its job/step model so the tests assert what
CI actually runs (and in what order) rather than matching raw file text.
"""

import unittest
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - fresh clone without dev dependencies
    yaml = None

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "checks.yml"

REQUIREMENTS_INSTALL = "python3 -m pip install -r requirements-dev.txt"


@unittest.skipIf(yaml is None, "PyYAML is not installed")
class ChecksWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.workflow = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))

    def _steps(self, job):
        return self.workflow["jobs"][job]["steps"]

    def _indexes(self, steps, command):
        return [
            index
            for index, step in enumerate(steps)
            if command in str(step.get("run", ""))
        ]

    def test_workflow_runs_on_pull_requests(self):
        triggers = self.workflow.get("on") or self.workflow.get(True)
        self.assertIn("pull_request", triggers)

    def test_tests_job_installs_requirements_before_running_pytest(self):
        steps = self._steps("tests")
        install = self._indexes(steps, REQUIREMENTS_INSTALL)
        pytest_runs = self._indexes(steps, "python3 -m pytest")

        self.assertEqual(len(install), 1)
        self.assertEqual(len(pytest_runs), 1)
        self.assertLess(install[0], pytest_runs[0])

    def test_licenses_job_installs_requirements_before_listing(self):
        steps = self._steps("licenses")
        install = self._indexes(steps, REQUIREMENTS_INSTALL)
        listing = self._indexes(steps, "scripts/list_licenses.py")

        self.assertEqual(len(install), 1)
        self.assertEqual(len(listing), 1)
        self.assertLess(install[0], listing[0])


if __name__ == "__main__":
    unittest.main()
