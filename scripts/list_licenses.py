"""List declared dependencies with the license each one resolves to.

This script is the offline source of truth for the pull-request "licenses"
check. It reads dependency manifests with nothing but the Python standard
library, never contacts a registry, and never installs anything, so it runs
anywhere including a network-free CI step.

Scope:

* Python manifests: ``requirements*.txt`` and ``pyproject.toml`` (PEP 621
  ``[project]`` and Poetry ``[tool.poetry]`` tables).
* Node manifests: ``package-lock.json`` and ``package.json``. A lockfile is
  preferred over a ``package.json`` in the same directory.

Manifests are searched at the repository root and in ``ingest/``, ``worker/``
and ``web/``. Output is one line per declared dependency, sorted by name,
grouped by ecosystem, each line carrying the resolved license and the
manifest it came from, so the listing is stable and diff-friendly.

Licenses are resolved offline:

* Python: installed distribution metadata first, then the license declared in
  a local manifest.
* Node: ``package-lock.json`` package entries first, then the license
  declared in ``package.json``.

A dependency whose license cannot be determined offline is printed as
``unknown``; the row is never omitted.
"""

import argparse
import importlib.metadata
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, NamedTuple, Tuple

# Repository-root-relative directories to scan ("" is the root itself).
SEARCH_DIRS = ["", "ingest", "worker", "web"]

# Python manifest file patterns within each searched directory.
PYTHON_GLOB = ["requirements*.txt", "pyproject.toml"]

# Node manifest names; a lockfile supersedes the package.json beside it.
NODE_LOCK = "package-lock.json"
NODE_PACKAGE = "package.json"

# The license shown for a dependency whose license cannot be resolved offline.
UNKNOWN_LICENSE = "unknown"

# A TOML basic or literal string. Dependency arrays use plain strings, so a
# dedicated tokenizer is unnecessary.
_TOML_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"|\'((?:[^\'\\]|\\.)*)\'')

# Poetry stores dependency groups under tool.poetry.group.<name>.dependencies.
_POETRY_GROUP_TABLE = re.compile(r"^tool\.poetry\.group\.[^.]+\.dependencies$")

# Sections of package.json / package-lock.json that declare dependencies.
_NODE_DEPENDENCY_SECTIONS = (
    "dependencies",
    "devDependencies",
    "peerDependencies",
    "optionalDependencies",
)


class Dependency(NamedTuple):
    ecosystem: str  # "python" or "node"
    name: str
    version: str  # declared version constraint ("" when none is declared)
    manifest: str  # repository-root-relative manifest path
    license: str  # resolved license identifier, or UNKNOWN_LICENSE


class ManifestReport(NamedTuple):
    python_deps: List[Dependency]
    node_deps: List[Dependency]
    errors: List[str]
    has_python_manifests: bool
    has_node_manifests: bool


# A resolved package name -> list of (package path, version, license).
LockIndex = Dict[str, List[Tuple[str, str, str]]]


def repo_root() -> Path:
    """Return the repository root (the parent of this script's directory)."""
    return Path(__file__).resolve().parent.parent


def _rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def find_manifests(root) -> Tuple[List[Path], List[Path]]:
    """Return ``(python_manifests, node_manifests)`` sorted by relative path."""
    root = Path(root)
    python: List[Path] = []
    node: List[Path] = []
    for rel in SEARCH_DIRS:
        base = root / rel
        for pattern in PYTHON_GLOB:
            python.extend(base.glob(pattern))
        lock = base / NODE_LOCK
        package = base / NODE_PACKAGE
        if lock.is_file():
            node.append(lock)
        elif package.is_file():
            node.append(package)
    python = sorted(set(python), key=lambda p: _rel(root, p))
    node = sorted(set(node), key=lambda p: _rel(root, p))
    return python, node


def _strip_comment(line: str) -> str:
    """Strip a pip-style comment: ``#`` at line start or after whitespace."""
    for index, char in enumerate(line):
        if char == "#" and (index == 0 or line[index - 1].isspace()):
            return line[:index]
    return line


def _strip_toml_comment(line: str) -> str:
    """Strip a TOML ``#`` comment that starts outside a quoted string."""
    in_string = False
    quote = ""
    index = 0
    while index < len(line):
        char = line[index]
        if in_string:
            if char == "\\" and quote == '"':
                index += 2
                continue
            if char == quote:
                in_string = False
        elif char in ('"', "'"):
            in_string = True
            quote = char
        elif char == "#":
            return line[:index]
        index += 1
    return line


def _include_target(requirement: str):
    """Return the local path named by a ``-r``/``-c`` include, or None."""
    match = re.match(
        r"^(?:-r|--requirement|-c|--constraint)(?:\s+|=)(\S+)$", requirement
    )
    if not match:
        match = re.match(
            r"^(?:-r|--requirement|-c|--constraint)(\S+)$", requirement
        )
    return match.group(1) if match else None


def _split_requirement(requirement: str):
    """Split ``name<specifier>`` into ``(name, specifier)`` or return None.

    Extras such as ``pandas[excel]>=1.0`` keep only the package name and the
    version specifier, so the license listing stays about packages. Direct
    references (URLs, local paths) are not registry packages: an ``#egg=``
    fragment or a PEP 508 ``name @ url`` supplies a name, while a bare URL or
    path is skipped rather than reported under a fabricated name.
    """
    requirement = requirement.strip()
    if not requirement:
        return None
    egg = re.search(r"[#&]egg=([A-Za-z0-9_.-]+)", requirement)
    if egg:
        return egg.group(1), ""
    if "://" in requirement or re.search(r"\s@\s", requirement):
        named = re.match(r"^([A-Za-z0-9_.-]+)\s*@\s*\S+$", requirement)
        if named:
            return named.group(1), ""
        return None
    if requirement.startswith((".", "/", "~", "file:")):
        return None
    match = re.match(r"^([A-Za-z0-9_.-]+)(.*)$", requirement)
    if not match:
        return None
    name = match.group(1)
    rest = match.group(2).strip()
    if rest.startswith("["):
        end = rest.find("]")
        if end != -1:
            rest = rest[end + 1 :].strip()
    return name, rest


def parse_requirements_text(
    text: str, base_dir=None, _seen=None, errors=None
) -> List[Tuple[str, str]]:
    """Parse one ``requirements*.txt`` document into (name, specifier) pairs.

    Blank lines, comments, option lines (``--index-url`` and friends) and
    editable installs (``-e``) are not declared package dependencies and are
    skipped. Local ``-r``/``-c`` includes are resolved relative to the
    including file, with cycle protection. Environment markers after ``;`` are
    dropped because they do not change the package name or version constraint.
    An unreadable include is appended to ``errors`` when one is supplied so the
    caller can fail instead of silently omitting those dependencies.
    """
    results: List[Tuple[str, str]] = []
    seen = _seen if _seen is not None else set()
    for raw_line in text.splitlines():
        requirement = _strip_comment(raw_line).strip()
        if not requirement:
            continue
        target = _include_target(requirement)
        if target is not None:
            if base_dir is None:
                continue
            include_path = Path(base_dir) / target
            try:
                resolved = include_path.resolve()
                key = str(resolved)
                if key in seen:
                    continue
                seen.add(key)
                included = resolved.read_text(encoding="utf-8")
            except OSError as exc:
                if errors is not None:
                    errors.append(f"{include_path}: {exc}")
                continue
            results.extend(
                parse_requirements_text(included, resolved.parent, seen, errors)
            )
            continue
        if requirement.startswith("-"):
            continue
        # Drop environment markers: name==1.0 ; python_version < "3.8"
        requirement = requirement.split(";", 1)[0].strip()
        parsed = _split_requirement(requirement)
        if parsed is not None:
            results.append(parsed)
    return results


def _array_closed(text: str) -> bool:
    """True when ``text`` contains a complete TOML array (balanced brackets)."""
    depth = 0
    in_string = False
    quote = ""
    index = 0
    while index < len(text):
        char = text[index]
        if in_string:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                in_string = False
            index += 1
            continue
        if char in ('"', "'"):
            in_string = True
            quote = char
        elif char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
        index += 1
    return depth <= 0


def _extract_toml_strings(text: str) -> List[str]:
    uncommented = "\n".join(
        _strip_toml_comment(line) for line in text.splitlines()
    )
    return [
        match.group(1) if match.group(1) is not None else match.group(2)
        for match in _TOML_STRING.finditer(uncommented)
    ]


def _read_array(lines: List[str], index: int, value: str) -> Tuple[List[str], int]:
    """Read a TOML array that starts at ``lines[index]`` after ``=``.

    Returns the array's string items and the index of the next line to process.
    """
    buffer = _strip_toml_comment(value)
    last = index
    while not _array_closed(buffer) and last + 1 < len(lines):
        last += 1
        buffer += "\n" + _strip_toml_comment(lines[last])
    return _extract_toml_strings(buffer), last + 1


def _inline_table_closed(text: str) -> bool:
    """True when ``text`` contains a complete TOML inline table."""
    depth = 0
    in_string = False
    quote = ""
    index = 0
    while index < len(text):
        char = text[index]
        if in_string:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                in_string = False
            index += 1
            continue
        if char in ('"', "'"):
            in_string = True
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        index += 1
    return depth <= 0


def _read_inline_table(
    lines: List[str], index: int, value: str
) -> Tuple[str, int]:
    """Read a multi-line TOML inline table starting at ``lines[index]``.

    Returns the table's text and the index of the next line to process.
    """
    buffer = value.strip()
    if not buffer.startswith("{"):
        return buffer, index + 1
    last = index
    while not _inline_table_closed(buffer) and last + 1 < len(lines):
        last += 1
        buffer += "\n" + _strip_toml_comment(lines[last])
    return buffer, last + 1


def _poetry_spec(value: str) -> str:
    """Return the version string from a Poetry dependency value.

    Poetry writes dependencies as ``name = "^1.0"`` or, for extras and git
    sources, ``name = { version = "^1.0", optional = true }``. A path
    dependency without a version key returns an empty version rather than
    dropping the declared package.
    """
    value = value.strip()
    if not value:
        return ""
    if value.startswith("{"):
        match = re.search(r"\bversion\s*=\s*[\"']([^\"']*)[\"']", value)
        return match.group(1) if match else ""
    if value[0] in ('"', "'"):
        if len(value) >= 2 and value[-1] == value[0]:
            return value[1:-1]
        return value[1:]
    return value


def parse_pyproject_text(text: str) -> List[Tuple[str, str]]:
    """Parse dependency declarations from a ``pyproject.toml``.

    Reads the PEP 621 ``[project]`` ``dependencies`` and
    ``[project.optional-dependencies]`` tables, plus Poetry's
    ``[tool.poetry.dependencies]``, ``[tool.poetry.dev-dependencies]`` and
    ``[tool.poetry.group.<name>.dependencies]`` tables. A small TOML-subset
    reader is used instead of ``tomllib`` so the script also runs on Python
    3.10; dependency tables are simple enough for this subset.
    """
    results: List[Tuple[str, str]] = []
    lines = text.splitlines()
    current: str = ""
    index = 0
    while index < len(lines):
        line = _strip_toml_comment(lines[index]).strip()
        if not line or line.startswith("#"):
            index += 1
            continue
        if line.startswith("[["):
            match = re.match(r"^\[\[([^\]]+)\]\]", line)
            if match:
                current = match.group(1).strip()
            index += 1
            continue
        if line.startswith("["):
            match = re.match(r"^\[([^\]]+)\]", line)
            if match:
                current = match.group(1).strip()
            index += 1
            continue
        match = re.match(r"^([A-Za-z0-9_.-]+)\s*=\s*(.*)$", line)
        if not match:
            index += 1
            continue
        key = match.group(1)
        value = match.group(2).strip()

        if current == "project" and key == "dependencies":
            items, index = _read_array(lines, index, value)
            for item in items:
                parsed = _split_requirement(item.split(";", 1)[0])
                if parsed is not None:
                    results.append(parsed)
            continue

        if current == "project.optional-dependencies":
            items, index = _read_array(lines, index, value)
            for item in items:
                parsed = _split_requirement(item.split(";", 1)[0])
                if parsed is not None:
                    results.append(parsed)
            continue

        if current in ("tool.poetry.dependencies", "tool.poetry.dev-dependencies") or (
            current and _POETRY_GROUP_TABLE.match(current)
        ):
            if key == "python":
                index += 1
                continue
            value, index = _read_inline_table(lines, index, value)
            results.append((key, _poetry_spec(value)))
            continue

        index += 1
    return results


def _clean_license(value) -> str:
    """Return a short, single-line license identifier from a manifest value."""
    if isinstance(value, dict):
        value = value.get("type") or value.get("name") or value.get("text") or ""
    elif isinstance(value, list):
        value = value[0] if value else ""
        if isinstance(value, dict):
            value = value.get("type") or value.get("name") or ""
    if not isinstance(value, str):
        return ""
    identifier = value.strip().splitlines()[0].strip() if value.strip() else ""
    if identifier.lower() in ("", "unknown", "none"):
        return ""
    return identifier


def _toml_scalar(value: str) -> str:
    """Return the string value of a simple TOML scalar."""
    value = value.strip()
    if not value:
        return ""
    if value[0] in ('"', "'"):
        if len(value) >= 2 and value[-1] == value[0]:
            return value[1:-1]
        return value[1:]
    return value


def _toml_license(value: str) -> str:
    """Return a license identifier from a TOML string or inline table."""
    value = value.strip()
    if value.startswith("{"):
        match = re.search(r"\b(?:text|type|name)\s*=\s*[\"']([^\"']*)[\"']", value)
        return _clean_license(match.group(1)) if match else ""
    return _clean_license(_toml_scalar(value))


def _toml_entries(text: str):
    """Yield ``(table, key, raw_value)`` for simple TOML key/value lines."""
    current = ""
    for raw_line in text.splitlines():
        line = _strip_toml_comment(raw_line).strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            match = re.match(r"^\[\[?([^\]]+)\]\]?", line)
            if match:
                current = match.group(1).strip()
            continue
        match = re.match(r"^([A-Za-z0-9_.-]+)\s*=\s*(.*)$", line)
        if match:
            yield current, match.group(1), match.group(2).strip()


def parse_pyproject_identity(text: str) -> Tuple[str, str]:
    """Return the project ``(name, license)`` declared in a pyproject.toml."""
    project_name = project_license = ""
    poetry_name = poetry_license = ""
    for table, key, value in _toml_entries(text):
        if table == "project":
            if key == "name":
                project_name = _toml_scalar(value)
            elif key == "license":
                project_license = _toml_license(value)
        elif table == "tool.poetry":
            if key == "name":
                poetry_name = _toml_scalar(value)
            elif key == "license":
                poetry_license = _toml_license(value)
    if project_name or project_license:
        return project_name, project_license
    return poetry_name, poetry_license


def parse_package_json_text(text: str) -> List[Tuple[str, str]]:
    """Parse a ``package.json`` document into (name, version) pairs.

    Raises ``json.JSONDecodeError`` when the document is not valid JSON.
    """
    data = json.loads(text)
    results: List[Tuple[str, str]] = []
    for section in _NODE_DEPENDENCY_SECTIONS:
        declared = data.get(section)
        if isinstance(declared, dict):
            for name in sorted(declared):
                results.append((name, str(declared[name])))
    return results


def parse_package_json_identity(text: str) -> Tuple[str, str]:
    """Return the ``(name, license)`` declared by a package.json document."""
    data = json.loads(text)
    name = data.get("name")
    license_value = data.get("license")
    if license_value is None:
        license_value = data.get("licenses")
    return (str(name) if name else "", _clean_license(license_value))


def parse_package_lock_text(text: str) -> List[Tuple[str, str]]:
    """Parse a ``package-lock.json`` document into (name, version) pairs.

    A lockfile records the whole resolved graph; the *declared* dependencies
    are the root project's entries under ``packages[""]``. When that entry is
    missing (lockfile v1), the top-level dependency tables are used instead.
    Raises ``json.JSONDecodeError`` when the document is not valid JSON.
    """
    data = json.loads(text)
    results: List[Tuple[str, str]] = []
    packages = data.get("packages")
    root_entry = packages.get("") if isinstance(packages, dict) else None
    if isinstance(root_entry, dict):
        for section in _NODE_DEPENDENCY_SECTIONS:
            declared = root_entry.get(section)
            if isinstance(declared, dict):
                for name in sorted(declared):
                    results.append((name, str(declared[name])))
        return results

    # Lockfile v1 fallback: top-level name -> {version: ...} or version string.
    for section in ("dependencies", "devDependencies"):
        declared = data.get(section)
        if isinstance(declared, dict):
            for name in sorted(declared):
                value = declared[name]
                version = (
                    value.get("version", "")
                    if isinstance(value, dict)
                    else str(value)
                )
                results.append((name, version))
    return results


def _name_from_package_path(path: str) -> str:
    """Return the package name from a lockfile ``node_modules`` path."""
    marker = "node_modules/"
    index = path.rfind(marker)
    if index == -1:
        return ""
    return path[index + len(marker) :]


def parse_package_lock_licenses(text: str) -> List[Tuple[str, str, str, str]]:
    """Return ``(path, name, version, license)`` for every lockfile package.

    Reads the v2/v3 ``packages`` map, where each ``node_modules`` entry carries
    the installed package's license, and the v1 nested ``dependencies`` tree.
    Raises ``json.JSONDecodeError`` when the document is not valid JSON.
    """
    data = json.loads(text)
    entries: List[Tuple[str, str, str, str]] = []

    packages = data.get("packages")
    if isinstance(packages, dict):
        for path, entry in packages.items():
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or _name_from_package_path(path))
            if not name:
                continue
            entries.append(
                (
                    str(path),
                    name,
                    str(entry.get("version", "")),
                    _clean_license(entry.get("license")),
                )
            )

    def walk(dependencies, prefix: str) -> None:
        if not isinstance(dependencies, dict):
            return
        for name, entry in dependencies.items():
            if not isinstance(entry, dict):
                continue
            path = f"{prefix}node_modules/{name}" if prefix else f"node_modules/{name}"
            version = str(entry.get("version", ""))
            license_id = _clean_license(entry.get("license"))
            entries.append((path, name, version, license_id))
            walk(entry.get("dependencies"), path + "/")

    walk(data.get("dependencies"), "")
    return entries


def installed_python_license(name: str) -> str:
    """Return the license of an installed Python distribution, or "".

    Distribution metadata is the offline authority for what is installed.
    Anything unexpected is treated as unavailable so one bad distribution does
    not stop the listing.
    """
    try:
        distribution = importlib.metadata.distribution(name)
    except Exception:  # noqa: BLE001 - missing or unreadable metadata
        return ""
    try:
        metadata = distribution.metadata
        for field in ("License-Expression", "License"):
            resolved = _clean_license(metadata.get(field))
            if resolved:
                return resolved
        for classifier in metadata.get_all("Classifier") or []:
            if classifier.startswith("License ::"):
                parts = [
                    part.strip() for part in classifier.split("::") if part.strip()
                ]
                if parts:
                    return parts[-1]
    except Exception:  # noqa: BLE001 - malformed metadata
        return ""
    return ""


def _resolve_python_license(name: str, manifest_licenses: Dict[str, str]) -> str:
    return installed_python_license(name) or manifest_licenses.get(name, "")


def _resolve_node_license(
    name: str,
    lock_entries: List[Tuple[str, str, str]],
    manifest_licenses: Dict[str, str],
) -> str:
    root_path = f"node_modules/{name}"
    for path, _entry_version, license_id in sorted(lock_entries):
        if path == root_path and license_id:
            return license_id
    return manifest_licenses.get(name, "")


def _dedupe(dependencies: List[Dependency]) -> List[Dependency]:
    """Keep one row per (ecosystem, directory, name, version)."""
    seen = set()
    unique: List[Dependency] = []
    for dependency in dependencies:
        directory = Path(dependency.manifest).parent.as_posix()
        key = (dependency.ecosystem, directory, dependency.name, dependency.version)
        if key in seen:
            continue
        seen.add(key)
        unique.append(dependency)
    return unique


def collect_dependencies(root) -> ManifestReport:
    """Read every manifest under ``root`` and return a :class:`ManifestReport`.

    Each manifest is read and parsed independently: a broken manifest records
    an error on stderr's path through ``errors`` and does not hide the other
    ecosystem's results.
    """
    root = Path(root)
    python_manifests, node_manifests = find_manifests(root)
    python_deps: List[Dependency] = []
    node_deps: List[Dependency] = []
    errors: List[str] = []

    # License fallbacks declared by local project manifests, keyed by name.
    python_manifest_licenses: Dict[str, str] = {}
    node_manifest_licenses: Dict[str, str] = {}
    node_lock_indexes: Dict[str, LockIndex] = {}

    for path in python_manifests:
        relative = _rel(root, path)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            errors.append(f"{relative}: {exc}")
            continue
        try:
            if path.name == "pyproject.toml":
                name, license_id = parse_pyproject_identity(text)
                if name and license_id:
                    python_manifest_licenses[name] = license_id
                parsed = parse_pyproject_text(text)
            else:
                parsed = parse_requirements_text(
                    text, path.parent, {str(path.resolve())}, errors
                )
        except Exception as exc:  # noqa: BLE001 - keep listing other manifests
            errors.append(f"{relative}: {exc}")
            continue
        for name, version in parsed:
            python_deps.append(Dependency("python", name, version, relative, ""))

    # A lockfile supersedes a package.json in the same directory, but the
    # package.json still supplies the project's own license as a fallback.
    for lock_path in node_manifests:
        if lock_path.name != NODE_LOCK:
            continue
        package_path = lock_path.parent / NODE_PACKAGE
        if not package_path.is_file():
            continue
        relative = _rel(root, package_path)
        try:
            name, license_id = parse_package_json_identity(
                package_path.read_text(encoding="utf-8")
            )
        except Exception as exc:  # noqa: BLE001 - keep listing other manifests
            errors.append(f"{relative}: {exc}")
            continue
        if name and license_id:
            node_manifest_licenses[name] = license_id

    for path in node_manifests:
        relative = _rel(root, path)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            errors.append(f"{relative}: {exc}")
            continue
        try:
            if path.name == NODE_PACKAGE:
                name, license_id = parse_package_json_identity(text)
                if name and license_id:
                    node_manifest_licenses[name] = license_id
                parsed = parse_package_json_text(text)
            else:
                name, license_id = parse_package_json_identity(text)
                if name and license_id:
                    node_manifest_licenses[name] = license_id
                for entry_path, entry_name, entry_version, entry_license in (
                    parse_package_lock_licenses(text)
                ):
                    directory = path.parent.relative_to(root).as_posix()
                    node_lock_indexes.setdefault(directory, {}).setdefault(
                        entry_name, []
                    ).append((entry_path, entry_version, entry_license))
                parsed = parse_package_lock_text(text)
        except Exception as exc:  # noqa: BLE001 - keep listing other manifests
            errors.append(f"{relative}: {exc}")
            continue
        for name, version in parsed:
            node_deps.append(Dependency("node", name, version, relative, ""))

    python_deps = [
        dependency._replace(
            license=_resolve_python_license(dependency.name, python_manifest_licenses)
            or UNKNOWN_LICENSE
        )
        for dependency in _dedupe(python_deps)
    ]
    node_deps = [
        dependency._replace(
            license=_resolve_node_license(
                dependency.name,
                node_lock_indexes.get(
                    Path(dependency.manifest).parent.as_posix(), {}
                ).get(dependency.name, []),
                node_manifest_licenses,
            )
            or UNKNOWN_LICENSE
        )
        for dependency in _dedupe(node_deps)
    ]

    return ManifestReport(
        python_deps=python_deps,
        node_deps=node_deps,
        errors=errors,
        has_python_manifests=bool(python_manifests),
        has_node_manifests=bool(node_manifests),
    )


def _sort_key(dependency: Dependency):
    return (
        dependency.name.lower(),
        dependency.name,
        dependency.manifest,
        dependency.version,
    )


def _format_dep(dependency: Dependency) -> str:
    version = f" {dependency.version}" if dependency.version else ""
    return f"{dependency.name}{version} [{dependency.license}] ({dependency.manifest})"


def render_report(
    python_deps: List[Dependency],
    node_deps: List[Dependency],
    has_python_manifests: bool,
    has_node_manifests: bool,
) -> str:
    """Render the stable, grouped listing as text ending with a newline."""
    lines = ["Python"]
    if not has_python_manifests:
        lines.append("  (no dependency manifests found)")
    elif not python_deps:
        lines.append("  (no dependencies declared)")
    else:
        for dependency in sorted(python_deps, key=_sort_key):
            lines.append("  " + _format_dep(dependency))

    lines.append("")
    lines.append("Node")
    if not has_node_manifests:
        lines.append("  (no dependency manifests found)")
    elif not node_deps:
        lines.append("  (no dependencies declared)")
    else:
        for dependency in sorted(node_deps, key=_sort_key):
            lines.append("  " + _format_dep(dependency))

    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "List declared dependencies with the license each resolves to, "
            "grouped by ecosystem, without contacting any registry."
        )
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=repo_root(),
        help="repository root to scan (default: the script's repository)",
    )
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    report = collect_dependencies(args.root)
    sys.stdout.write(
        render_report(
            report.python_deps,
            report.node_deps,
            report.has_python_manifests,
            report.has_node_manifests,
        )
    )
    for error in report.errors:
        print(f"list_licenses: error: {error}", file=sys.stderr)
    return 1 if report.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
