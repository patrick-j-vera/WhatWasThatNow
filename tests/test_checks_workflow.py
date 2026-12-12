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
PYTEST_RUN = "PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q"
LIST_LICENSES = "python3 scripts/list_licenses.py | tee licenses.txt"


@unittest.skipIf(yaml is None, "PyYAML is not installed")
class ChecksWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.workflow = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))

    def _steps(self, job):
        return self.workflow["jobs"][job]["steps"]

    def _step_index(self, steps, name):
        for index, step in enumerate(steps):
            if step.get("name") == name:
                return index
        self.fail(f"no step named {name!r}")

    def _run_commands(self, step):
        """Return the exact command lines of a step's run block.

        Blank lines and comment-only lines are ignored so that an echo or a
        comment containing the expected text cannot satisfy a check.
        """
        run = step.get("run", "")
        if not isinstance(run, str):
            return []
        return [
            line.strip()
            for line in run.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]

    def test_workflow_runs_on_pull_requests(self):
        triggers = self.workflow.get("on") or self.workflow.get(True)
        self.assertIn("pull_request", triggers)

    def test_tests_job_installs_requirements_before_running_pytest(self):
        steps = self._steps("tests")
        install = self._step_index(steps, "Install test dependencies")
        run_tests = self._step_index(steps, "Run Python tests")

        self.assertEqual(self._run_commands(steps[install]), [REQUIREMENTS_INSTALL])
        self.assertEqual(self._run_commands(steps[run_tests]), [PYTEST_RUN])
        self.assertLess(install, run_tests)

    def test_licenses_job_installs_requirements_before_listing(self):
        steps = self._steps("licenses")
        install = self._step_index(steps, "Install dependencies")
        listing = self._step_index(steps, "List dependency licenses")

        self.assertEqual(self._run_commands(steps[install]), [REQUIREMENTS_INSTALL])
        self.assertIn(LIST_LICENSES, self._run_commands(steps[listing]))
        self.assertLess(install, listing)


if __name__ == "__main__":
    unittest.main()
