"""Unit tests for scripts/list_licenses.py.

Every test builds its fixtures inside a temporary directory and calls the
script's functions directly (never a subprocess), so the tests use no network
and no ambient repository configuration. The script under test only reads
local files; it never contacts a registry.
"""

import importlib.util
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

# Import the script directly so the tests call its functions rather than
# shelling out to it.
_SPEC = importlib.util.spec_from_file_location(
    "list_licenses", REPO_ROOT / "scripts" / "list_licenses.py"
)
list_licenses = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(list_licenses)


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_empty_repository_lists_no_manifests(tmp_path):
    report = list_licenses.collect_dependencies(tmp_path)

    assert report.python_deps == []
    assert report.node_deps == []
    assert report.errors == []
    assert report.has_python_manifests is False
    assert report.has_node_manifests is False

    rendered = list_licenses.render_report(
        report.python_deps,
        report.node_deps,
        report.has_python_manifests,
        report.has_node_manifests,
    )
    assert rendered.count("(no dependency manifests found)") == 2


def test_python_requirements_manifest(tmp_path):
    write(
        tmp_path / "requirements.txt",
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

    report = list_licenses.collect_dependencies(tmp_path)

    assert report.errors == []
    assert report.has_python_manifests is True
    assert report.has_node_manifests is False

    by_name = {dep.name: dep for dep in report.python_deps}
    assert set(by_name) == {"requests", "flask", "pytest", "pandas"}
    assert by_name["requests"].version == "==2.31.0"
    assert by_name["requests"].manifest == "requirements.txt"
    assert by_name["flask"].version == ">=2.0,<3.0"
    assert by_name["pytest"].version == ""
    assert by_name["pandas"].version == ">=1.5.0"


def test_pyproject_manifest(tmp_path):
    write(
        tmp_path / "pyproject.toml",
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

    report = list_licenses.collect_dependencies(tmp_path)

    assert report.errors == []
    by_name = {dep.name: dep for dep in report.python_deps}
    assert set(by_name) == {"requests", "flask", "pytest", "pydantic", "local"}
    assert by_name["requests"].version == ">=2.31.0"
    assert by_name["flask"].version == "<3"
    assert by_name["pytest"].version == "==8.3.5"
    assert by_name["pydantic"].version == "^2.0"
    assert by_name["local"].version == ""
    assert all(dep.manifest == "pyproject.toml" for dep in report.python_deps)


def test_package_json(tmp_path):
    write(
        tmp_path / "web" / "package.json",
        json.dumps(
            {
                "name": "demo-web",
                "dependencies": {"react": "^18.2.0", "react-dom": "18.2.0"},
                "devDependencies": {"vite": "^5.0.0"},
                "peerDependencies": {"react-router": ">=6.0.0"},
            }
        ),
    )

    report = list_licenses.collect_dependencies(tmp_path)

    assert report.errors == []
    assert report.has_python_manifests is False
    assert report.has_node_manifests is True

    by_name = {dep.name: dep for dep in report.node_deps}
    assert set(by_name) == {"react", "react-dom", "vite", "react-router"}
    assert by_name["react"].version == "^18.2.0"
    assert by_name["react-dom"].version == "18.2.0"
    assert by_name["react"].manifest == "web/package.json"


def test_package_lock_root_dependencies(tmp_path):
    write(
        tmp_path / "package-lock.json",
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

    report = list_licenses.collect_dependencies(tmp_path)

    assert report.errors == []
    by_name = {dep.name: dep for dep in report.node_deps}
    assert set(by_name) == {"react", "vite"}
    assert by_name["react"].version == "^18.2.0"
    assert by_name["react"].manifest == "package-lock.json"


def test_multiple_packages_in_one_repository(tmp_path):
    write(tmp_path / "requirements.txt", "requests==2.31.0\n")
    write(tmp_path / "ingest" / "requirements.txt", "pypdf==4.0.0\n")
    write(
        tmp_path / "web" / "package.json",
        json.dumps({"dependencies": {"react": "^18.0.0"}}),
    )
    write(
        tmp_path / "worker" / "package.json",
        json.dumps({"dependencies": {"hono": "^4.0.0"}}),
    )

    report = list_licenses.collect_dependencies(tmp_path)

    assert report.errors == []
    assert report.has_python_manifests is True
    assert report.has_node_manifests is True

    assert {(dep.name, dep.manifest) for dep in report.python_deps} == {
        ("requests", "requirements.txt"),
        ("pypdf", "ingest/requirements.txt"),
    }
    assert {(dep.name, dep.manifest) for dep in report.node_deps} == {
        ("react", "web/package.json"),
        ("hono", "worker/package.json"),
    }


def test_malformed_json_is_reported(tmp_path):
    manifest = tmp_path / "package.json"
    write(manifest, '{"name": "broken", "dependencies": {')

    with pytest.raises(json.JSONDecodeError):
        list_licenses.parse_package_json_text(manifest.read_text(encoding="utf-8"))

    report = list_licenses.collect_dependencies(tmp_path)

    assert report.node_deps == []
    assert report.has_node_manifests is True
    assert len(report.errors) == 1
    assert "package.json" in report.errors[0]


def test_duplicate_dependency_names_across_manifests(tmp_path):
    write(tmp_path / "requirements.txt", "requests==2.31.0\n")
    write(tmp_path / "ingest" / "requirements.txt", "requests==2.28.0\n")

    report = list_licenses.collect_dependencies(tmp_path)

    assert report.errors == []
    assert [dep.name for dep in report.python_deps].count("requests") == 2
    manifests = sorted(
        dep.manifest for dep in report.python_deps if dep.name == "requests"
    )
    assert manifests == ["ingest/requirements.txt", "requirements.txt"]

    rendered = list_licenses.render_report(
        report.python_deps,
        report.node_deps,
        report.has_python_manifests,
        report.has_node_manifests,
    )
    assert rendered.count("requests") == 2


def test_manifest_without_dependencies_reports_none_declared(tmp_path):
    write(
        tmp_path / "pyproject.toml",
        "[tool.pytest.ini_options]\ntestpaths = ['tests']\n",
    )

    report = list_licenses.collect_dependencies(tmp_path)

    assert report.python_deps == []
    assert report.errors == []
    assert report.has_python_manifests is True

    rendered = list_licenses.render_report(
        report.python_deps,
        report.node_deps,
        report.has_python_manifests,
        report.has_node_manifests,
    )
    assert "Python" in rendered
    assert "(no dependencies declared)" in rendered


def test_report_is_sorted_and_grouped(tmp_path):
    write(tmp_path / "requirements.txt", "zope==1.0\nabacus==2.0\n")
    write(
        tmp_path / "package.json",
        json.dumps({"dependencies": {"zlib": "1.0", "alpha": "2.0"}}),
    )

    report = list_licenses.collect_dependencies(tmp_path)
    assert report.errors == []

    rendered = list_licenses.render_report(
        report.python_deps,
        report.node_deps,
        report.has_python_manifests,
        report.has_node_manifests,
    )
    lines = rendered.splitlines()

    assert lines.index("Python") < lines.index("Node")

    python_lines = [line for line in lines if "requirements.txt" in line]
    assert [line.split()[0] for line in python_lines] == ["abacus", "zope"]

    node_lines = [line for line in lines if "package.json" in line]
    assert [line.split()[0] for line in node_lines] == ["alpha", "zlib"]
