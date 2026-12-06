"""Unit tests for scripts/list_licenses.py.

Every test builds its fixtures inside a temporary directory and calls the
script's functions directly (never a subprocess), so the tests use no network
and no ambient repository configuration. The script under test only reads
local files; it never contacts a registry.

The tests use unittest so they also run through the standard library fallback
in scripts/run_tests.py when pytest is not installed.
"""

import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]

# Import the script directly so the tests call its functions rather than
# shelling out to it.
_SPEC = importlib.util.spec_from_file_location(
    "list_licenses", REPO_ROOT / "scripts" / "list_licenses.py"
)
list_licenses = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(list_licenses)


class FixtureMixin:
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def write(self, relative, text):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def collect(self):
        return list_licenses.collect_dependencies(self.root)

    def render(self, report):
        return list_licenses.render_report(
            report.python_deps,
            report.node_deps,
            report.has_python_manifests,
            report.has_node_manifests,
        )


class ListLicensesTest(FixtureMixin, unittest.TestCase):
    def test_empty_repository_lists_no_manifests(self):
        report = self.collect()

        self.assertEqual(report.python_deps, [])
        self.assertEqual(report.node_deps, [])
        self.assertEqual(report.errors, [])
        self.assertFalse(report.has_python_manifests)
        self.assertFalse(report.has_node_manifests)

        rendered = self.render(report)
        self.assertEqual(rendered.count("(no dependency manifests found)"), 2)

    def test_python_requirements_manifest(self):
        self.write("other-requirements.txt", "")
        self.write(
            "requirements.txt",
            "\n".join(
                [
                    "# dev tools",
                    "requests==2.31.0",
                    "flask>=2.0,<3.0",
                    "pytest",
                    "-r other-requirements.txt",
                    "-e .",
                    "pandas[excel]>=1.5.0 ; python_version >= '3.8'",
                ]
            )
            + "\n",
        )

        report = self.collect()

        self.assertEqual(report.errors, [])
        self.assertTrue(report.has_python_manifests)
        self.assertFalse(report.has_node_manifests)

        by_name = {dep.name: dep for dep in report.python_deps}
        self.assertEqual(set(by_name), {"requests", "flask", "pytest", "pandas"})
        self.assertEqual(by_name["requests"].version, "==2.31.0")
        self.assertEqual(by_name["requests"].manifest, "requirements.txt")
        self.assertEqual(by_name["flask"].version, ">=2.0,<3.0")
        self.assertEqual(by_name["pytest"].version, "")
        self.assertEqual(by_name["pandas"].version, ">=1.5.0")

    def test_pyproject_manifest(self):
        self.write(
            "pyproject.toml",
            "\n".join(
                [
                    "[project]",
                    'name = "demo"',
                    "dependencies = [",
                    '  "requests>=2.31.0",',
                    '  "flask<3",',
                    "]",
                    "",
                    "[project.optional-dependencies]",
                    'dev = ["pytest==8.3.5"]',
                    "",
                    "[tool.poetry.dependencies]",
                    'python = "^3.10"',
                    'pydantic = "^2.0"',
                    'local = { path = "../local", develop = true }',
                ]
            )
            + "\n",
        )

        report = self.collect()

        self.assertEqual(report.errors, [])
        by_name = {dep.name: dep for dep in report.python_deps}
        self.assertEqual(
            set(by_name), {"requests", "flask", "pytest", "pydantic", "local"}
        )
        self.assertEqual(by_name["requests"].version, ">=2.31.0")
        self.assertEqual(by_name["flask"].version, "<3")
        self.assertEqual(by_name["pytest"].version, "==8.3.5")
        self.assertEqual(by_name["pydantic"].version, "^2.0")
        self.assertEqual(by_name["local"].version, "")
        self.assertTrue(
            all(dep.manifest == "pyproject.toml" for dep in report.python_deps)
        )

    def test_pyproject_ignores_commented_dependencies(self):
        self.write(
            "pyproject.toml",
            "\n".join(
                [
                    "[project]",
                    "dependencies = [",
                    '  "requests>=2.31.0", # "flask<3"',
                    '  # "django<5"',
                    '  "flask<3",',
                    "]",
                    "",
                    "[tool.poetry.dependencies]",
                    'python = "^3.10"',
                    'pydantic = "^2.0" # "commented<1"',
                ]
            )
            + "\n",
        )

        report = self.collect()

        self.assertEqual(report.errors, [])
        by_name = {dep.name: dep.version for dep in report.python_deps}
        self.assertEqual(
            by_name, {"requests": ">=2.31.0", "flask": "<3", "pydantic": "^2.0"}
        )

    def test_requirements_includes_resolve_relative_to_including_file(self):
        self.write("requirements.txt", "-r deps/base.txt\n")
        self.write(
            "deps/base.txt",
            "flask==3.0.0\n-c ../constraints.txt\n-r ./base.txt\n",
        )
        self.write("constraints.txt", "requests==2.31.0\n")

        report = self.collect()

        self.assertEqual(report.errors, [])
        self.assertEqual(
            sorted((dep.name, dep.version, dep.manifest) for dep in report.python_deps),
            [
                ("flask", "==3.0.0", "requirements.txt"),
                ("requests", "==2.31.0", "requirements.txt"),
            ],
        )

    def test_requirements_missing_include_is_reported(self):
        self.write(
            "requirements.txt",
            "-r missing/base.txt\nflask==3.0.0\n",
        )

        report = self.collect()

        self.assertEqual(len(report.errors), 1)
        self.assertIn("missing/base.txt", report.errors[0])
        self.assertEqual(
            [(dep.name, dep.version) for dep in report.python_deps],
            [("flask", "==3.0.0")],
        )
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            exit_code = list_licenses.main(["--root", str(self.root)])
        self.assertEqual(exit_code, 1)

    def test_requirements_direct_references_do_not_fabricate_names(self):
        self.write(
            "requirements.txt",
            "\n".join(
                [
                    "git+https://example.com/x.git#egg=demo",
                    "./localpkg",
                    "/opt/localpkg",
                    "https://example.com/archive.tar.gz",
                    "named @ https://example.com/named.whl",
                    "flask==3.0.0",
                ]
            )
            + "\n",
        )

        report = self.collect()

        self.assertEqual(report.errors, [])
        self.assertEqual(
            sorted(dep.name for dep in report.python_deps),
            ["demo", "flask", "named"],
        )

    def test_pyproject_multiline_poetry_inline_table(self):
        self.write(
            "pyproject.toml",
            "\n".join(
                [
                    "[tool.poetry.dependencies]",
                    "python = \"^3.10\"",
                    "foo = {",
                    '  version = "^1.0",',
                    "  optional = true",
                    "}",
                    'bar = "1.0"',
                ]
            )
            + "\n",
        )

        report = self.collect()

        self.assertEqual(report.errors, [])
        by_name = {dep.name: dep.version for dep in report.python_deps}
        self.assertEqual(by_name, {"foo": "^1.0", "bar": "1.0"})

    def test_package_json(self):
        self.write(
            "web/package.json",
            json.dumps(
                {
                    "name": "demo-web",
                    "dependencies": {"react": "^18.2.0", "react-dom": "18.2.0"},
                    "devDependencies": {"vite": "^5.0.0"},
                    "peerDependencies": {"react-router": ">=6.0.0"},
                }
            ),
        )

        report = self.collect()

        self.assertEqual(report.errors, [])
        self.assertFalse(report.has_python_manifests)
        self.assertTrue(report.has_node_manifests)

        by_name = {dep.name: dep for dep in report.node_deps}
        self.assertEqual(
            set(by_name), {"react", "react-dom", "vite", "react-router"}
        )
        self.assertEqual(by_name["react"].version, "^18.2.0")
        self.assertEqual(by_name["react-dom"].version, "18.2.0")
        self.assertEqual(by_name["react"].manifest, "web/package.json")

    def test_package_lock_root_dependencies(self):
        self.write(
            "package-lock.json",
            json.dumps(
                {
                    "name": "demo",
                    "lockfileVersion": 3,
                    "packages": {
                        "": {
                            "dependencies": {"react": "^18.2.0"},
                            "devDependencies": {"vite": "^5.0.0"},
                        },
                        "node_modules/react": {"version": "18.2.0"},
                    },
                }
            ),
        )

        report = self.collect()

        self.assertEqual(report.errors, [])
        by_name = {dep.name: dep for dep in report.node_deps}
        self.assertEqual(set(by_name), {"react", "vite"})
        self.assertEqual(by_name["react"].version, "^18.2.0")
        self.assertEqual(by_name["react"].manifest, "package-lock.json")

    def test_multiple_packages_in_one_repository(self):
        self.write("requirements.txt", "requests==2.31.0\n")
        self.write("ingest/requirements.txt", "pypdf==4.0.0\n")
        self.write(
            "web/package.json",
            json.dumps({"dependencies": {"react": "^18.0.0"}}),
        )
        self.write(
            "worker/package.json",
            json.dumps({"dependencies": {"hono": "^4.0.0"}}),
        )

        report = self.collect()

        self.assertEqual(report.errors, [])
        self.assertTrue(report.has_python_manifests)
        self.assertTrue(report.has_node_manifests)

        self.assertEqual(
            {(dep.name, dep.manifest) for dep in report.python_deps},
            {
                ("requests", "requirements.txt"),
                ("pypdf", "ingest/requirements.txt"),
            },
        )
        self.assertEqual(
            {(dep.name, dep.manifest) for dep in report.node_deps},
            {
                ("react", "web/package.json"),
                ("hono", "worker/package.json"),
            },
        )

    def test_malformed_json_is_reported(self):
        self.write("package.json", '{"name": "broken", "dependencies": {')

        with self.assertRaises(json.JSONDecodeError):
            list_licenses.parse_package_json_text(
                (self.root / "package.json").read_text(encoding="utf-8")
            )

        report = self.collect()

        self.assertEqual(report.node_deps, [])
        self.assertTrue(report.has_node_manifests)
        self.assertEqual(len(report.errors), 1)
        self.assertIn("package.json", report.errors[0])

    def test_duplicate_dependency_names_across_manifests(self):
        self.write("requirements.txt", "requests==2.31.0\n")
        self.write("ingest/requirements.txt", "requests==2.28.0\n")

        report = self.collect()

        self.assertEqual(report.errors, [])
        self.assertEqual(
            [dep.name for dep in report.python_deps].count("requests"), 2
        )
        manifests = sorted(
            dep.manifest for dep in report.python_deps if dep.name == "requests"
        )
        self.assertEqual(manifests, ["ingest/requirements.txt", "requirements.txt"])

        rendered = self.render(report)
        self.assertEqual(rendered.count("requests"), 2)

    def test_manifest_without_dependencies_reports_none_declared(self):
        self.write(
            "pyproject.toml",
            "[tool.pytest.ini_options]\ntestpaths = ['tests']\n",
        )

        report = self.collect()

        self.assertEqual(report.python_deps, [])
        self.assertEqual(report.errors, [])
        self.assertTrue(report.has_python_manifests)

        rendered = self.render(report)
        self.assertIn("Python", rendered)
        self.assertIn("(no dependencies declared)", rendered)

    def test_report_is_sorted_and_grouped(self):
        self.write("requirements.txt", "zope==1.0\nabacus==2.0\n")
        self.write(
            "package.json",
            json.dumps({"dependencies": {"zlib": "1.0", "alpha": "2.0"}}),
        )

        report = self.collect()
        self.assertEqual(report.errors, [])

        rendered = self.render(report)
        lines = rendered.splitlines()

        self.assertLess(lines.index("Python"), lines.index("Node"))

        python_lines = [line for line in lines if "requirements.txt" in line]
        self.assertEqual([line.split()[0] for line in python_lines], ["abacus", "zope"])

        node_lines = [line for line in lines if "package.json" in line]
        self.assertEqual([line.split()[0] for line in node_lines], ["alpha", "zlib"])


class FakeMetadata:
    def __init__(self, values, classifiers=()):
        self.values = values
        self.classifiers = list(classifiers)

    def get(self, key):
        return self.values.get(key)

    def get_all(self, key):
        return self.classifiers if key == "Classifier" else None


class FakeDistribution:
    def __init__(self, metadata):
        self.metadata = metadata


class LicenseResolutionTest(FixtureMixin, unittest.TestCase):
    def test_python_license_comes_from_installed_distribution(self):
        self.write("requirements.txt", "requests==2.31.0\n")

        metadata = FakeMetadata({"License-Expression": "Apache-2.0"})

        def distribution(name):
            self.assertEqual(name, "requests")
            return FakeDistribution(metadata)

        with mock.patch.object(
            list_licenses.importlib.metadata, "distribution", distribution
        ):
            report = self.collect()

        self.assertEqual(report.errors, [])
        self.assertEqual([dep.license for dep in report.python_deps], ["Apache-2.0"])

    def test_python_license_falls_back_to_classifier(self):
        self.write("requirements.txt", "requests==2.31.0\n")
        metadata = FakeMetadata(
            {},
            classifiers=[
                "License :: OSI Approved :: MIT License",
                "Programming Language :: Python",
            ],
        )

        with mock.patch.object(
            list_licenses.importlib.metadata,
            "distribution",
            lambda name: FakeDistribution(metadata),
        ):
            report = self.collect()

        self.assertEqual([dep.license for dep in report.python_deps], ["MIT License"])

    def test_python_license_falls_back_to_local_manifest(self):
        self.write(
            "pyproject.toml",
            "\n".join(
                [
                    "[project]",
                    'name = "local-helper"',
                    'license = { text = "BSD-3-Clause" }',
                    "dependencies = [",
                    '  "local-helper==1.0.0",',
                    "]",
                ]
            )
            + "\n",
        )

        with mock.patch.object(
            list_licenses, "installed_python_license", lambda name: ""
        ):
            report = self.collect()

        self.assertEqual(report.errors, [])
        self.assertEqual(
            [(dep.name, dep.license) for dep in report.python_deps],
            [("local-helper", "BSD-3-Clause")],
        )

    def test_node_license_comes_from_lockfile_package_entry(self):
        self.write(
            "package-lock.json",
            json.dumps(
                {
                    "name": "demo",
                    "lockfileVersion": 3,
                    "packages": {
                        "": {"dependencies": {"react": "^18.2.0"}},
                        "node_modules/react": {"version": "18.2.0", "license": "MIT"},
                    },
                }
            ),
        )

        report = self.collect()

        self.assertEqual(report.errors, [])
        self.assertEqual(
            [(dep.name, dep.license) for dep in report.node_deps], [("react", "MIT")]
        )

    def test_node_license_prefers_direct_lockfile_entry_regardless_of_order(self):
        def build_lock(entries):
            packages = {"": {"dependencies": {"foo": "^1.0.0"}}}
            for path, entry in entries:
                packages[path] = entry
            return json.dumps(
                {
                    "name": "demo",
                    "lockfileVersion": 3,
                    "packages": packages,
                }
            )

        direct = (
            "node_modules/foo",
            {"version": "1.2.3", "license": "MIT"},
        )
        nested = (
            "node_modules/bar/node_modules/foo",
            {"version": "2.0.0", "license": "GPL-3.0"},
        )

        for entries in ([direct, nested], [nested, direct]):
            with self.subTest(order=[path for path, _ in entries]):
                self.write("package-lock.json", build_lock(entries))
                report = self.collect()

                self.assertEqual(report.errors, [])
                self.assertEqual(
                    [(dep.name, dep.license) for dep in report.node_deps],
                    [("foo", "MIT")],
                )

    def test_node_license_ignores_nested_entry_when_no_root_entry(self):
        self.write(
            "package-lock.json",
            json.dumps(
                {
                    "name": "demo",
                    "lockfileVersion": 3,
                    "packages": {
                        "": {"dependencies": {"foo": "^1.0.0"}},
                        "node_modules/bar/node_modules/foo": {
                            "version": "2.3.4",
                            "license": "GPL-3.0",
                        },
                    },
                }
            ),
        )

        report = self.collect()

        self.assertEqual(report.errors, [])
        self.assertEqual(
            [(dep.name, dep.license) for dep in report.node_deps], [("foo", "unknown")]
        )

    def test_node_license_falls_back_to_package_json(self):
        self.write(
            "web/package.json",
            json.dumps(
                {
                    "name": "demo-web",
                    "license": "ISC",
                    "dependencies": {"react": "^18.0.0"},
                }
            ),
        )
        self.write(
            "worker/package.json",
            json.dumps({"name": "demo-worker", "dependencies": {"demo-web": "^1.0.0"}}),
        )

        report = self.collect()

        by_name = {dep.name: dep for dep in report.node_deps}
        self.assertEqual(by_name["demo-web"].license, "ISC")
        self.assertEqual(by_name["react"].license, "unknown")

    def test_find_manifests_selects_only_the_lockfile(self):
        self.write("web/package.json", json.dumps({"dependencies": {"react": "^18"}}))
        self.write("web/package-lock.json", json.dumps({"packages": {}}))

        _python, node = list_licenses.find_manifests(self.root)

        self.assertEqual(node, [self.root / "web" / "package-lock.json"])

    def test_lockfile_is_preferred_over_package_json_in_same_directory(self):
        self.write(
            "web/package.json",
            json.dumps(
                {
                    "name": "demo-web",
                    "dependencies": {"react": "^18.2.0", "react-dom": "18.2.0"},
                }
            ),
        )
        self.write(
            "web/package-lock.json",
            json.dumps(
                {
                    "name": "demo-web",
                    "lockfileVersion": 3,
                    "packages": {
                        "": {
                            "dependencies": {
                                "react": "^18.2.0",
                                "react-dom": "18.2.0",
                            }
                        },
                        "node_modules/react": {"version": "18.2.0", "license": "MIT"},
                        "node_modules/react-dom": {
                            "version": "18.2.0",
                            "license": "MIT",
                        },
                    },
                }
            ),
        )

        report = self.collect()

        self.assertEqual(report.errors, [])
        self.assertTrue(report.has_node_manifests)
        self.assertEqual(
            sorted((dep.name, dep.manifest, dep.license) for dep in report.node_deps),
            [
                ("react", "web/package-lock.json", "MIT"),
                ("react-dom", "web/package-lock.json", "MIT"),
            ],
        )

    def test_same_dependency_declared_twice_in_one_directory_is_listed_once(self):
        self.write("requirements.txt", "requests==2.31.0\n")
        self.write("requirements-dev.txt", "requests==2.31.0\n")

        with mock.patch.object(
            list_licenses, "installed_python_license", lambda name: "Apache-2.0"
        ):
            report = self.collect()

        self.assertEqual(report.errors, [])
        self.assertEqual(
            [(dep.name, dep.version, dep.license) for dep in report.python_deps],
            [("requests", "==2.31.0", "Apache-2.0")],
        )

    def test_unknown_license_is_never_omitted(self):
        self.write("requirements.txt", "mystery-package==1.0\n")

        with mock.patch.object(
            list_licenses, "installed_python_license", lambda name: ""
        ):
            report = self.collect()

        self.assertEqual(
            [(dep.name, dep.license) for dep in report.python_deps],
            [("mystery-package", "unknown")],
        )

        rendered = self.render(report)
        self.assertIn(
            "mystery-package ==1.0 [unknown] (requirements.txt)", rendered
        )

    def test_offline_flag_is_not_accepted(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            list_licenses.build_parser().parse_args(["--offline"])


if __name__ == "__main__":
    unittest.main()
