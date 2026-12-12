"""Tests for P3-T1 cleared-folder fingerprinting.

The ingest module fingerprints every regular file inside a configurable
cleared folder without modifying the originals. These tests drive the module
directly against temporary directories, so they never read real documents and
never touch the committed sample corpus.

The module is loaded by file location, like the sample-generator tests, so the
tests do not depend on the working directory or on how the repository is
imported.
"""

import hashlib
import importlib.util
import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

_SPEC = importlib.util.spec_from_file_location(
    "fingerprint", REPO_ROOT / "ingest" / "fingerprint.py"
)
fingerprint = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = fingerprint
_SPEC.loader.exec_module(fingerprint)

# Known digests, computed with the standard library itself.
SHA256_EMPTY = hashlib.sha256(b"").hexdigest()
SHA256_ABC = hashlib.sha256(b"abc").hexdigest()
HEX_DIGITS = set("0123456789abcdef")


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _snapshot(folder):
    """Return ``{relative path: bytes}`` for every file under ``folder``."""
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def test_fingerprint_is_correct_for_a_known_file(tmp_path):
    cleared = tmp_path / "cleared"
    _write(cleared / "hello.txt", b"abc")

    results = fingerprint.fingerprint_folder(cleared)

    assert [result.relative_path for result in results] == ["hello.txt"]
    assert results[0].sha256 == SHA256_ABC


def test_fingerprint_is_64_lowercase_hex(tmp_path):
    cleared = tmp_path / "cleared"
    _write(cleared / "empty.bin", b"")

    digest = fingerprint.fingerprint_folder(cleared)[0].sha256

    assert len(digest) == 64
    assert set(digest) <= HEX_DIGITS
    assert digest == SHA256_EMPTY


def test_identical_content_yields_identical_fingerprint(tmp_path):
    cleared = tmp_path / "cleared"
    _write(cleared / "a.pdf", b"same bytes")
    _write(cleared / "sub" / "b.pdf", b"same bytes")

    results = fingerprint.fingerprint_folder(cleared)
    by_path = {result.relative_path: result.sha256 for result in results}

    assert by_path["a.pdf"] == by_path["sub/b.pdf"]
    assert by_path["a.pdf"] == hashlib.sha256(b"same bytes").hexdigest()


def test_scans_only_files_inside_the_cleared_folder(tmp_path):
    cleared = tmp_path / "cleared"
    outside = tmp_path / "outside"
    _write(cleared / "inside.txt", b"inside")
    _write(outside / "outside.txt", b"outside")

    results = fingerprint.fingerprint_folder(cleared)

    assert {result.relative_path for result in results} == {"inside.txt"}


def test_symlink_pointing_outside_is_skipped(tmp_path):
    cleared = tmp_path / "cleared"
    outside = tmp_path / "outside.txt"
    cleared.mkdir()
    outside.write_bytes(b"outside")
    (cleared / "link.txt").symlink_to(outside)

    results = fingerprint.fingerprint_folder(cleared)

    assert results == []


def test_originals_remain_byte_for_byte_unchanged(tmp_path):
    cleared = tmp_path / "cleared"
    contents = {
        "a.pdf": b"content A",
        "sub/b.txt": b"content B",
        "empty.bin": b"",
    }
    for name, data in contents.items():
        _write(cleared / name, data)

    before = _snapshot(cleared)
    fingerprint.fingerprint_folder(cleared)
    after = _snapshot(cleared)

    assert before == after


def test_empty_folder_yields_no_results(tmp_path):
    cleared = tmp_path / "cleared"
    cleared.mkdir()

    assert fingerprint.fingerprint_folder(cleared) == []


def test_default_folder_resolves_to_repo_root_cleared():
    assert fingerprint.default_cleared_folder() == REPO_ROOT / "cleared"


def test_unreadable_file_does_not_abort_the_rest(tmp_path, monkeypatch):
    cleared = tmp_path / "cleared"
    _write(cleared / "bad.txt", b"unreadable")
    _write(cleared / "good.txt", b"abc")
    real_sha256 = fingerprint.sha256_of_file

    def flaky_sha256(path):
        if path.name == "bad.txt":
            raise PermissionError(13, "Permission denied", str(path))
        return real_sha256(path)

    monkeypatch.setattr(fingerprint, "sha256_of_file", flaky_sha256)

    results, failures = fingerprint.fingerprint_folder_with_errors(cleared)

    assert [result.relative_path for result in results] == ["good.txt"]
    assert results[0].sha256 == SHA256_ABC
    assert [failure.relative_path for failure in failures] == ["bad.txt"]
    assert "Permission denied" in failures[0].error


def test_unlistable_directory_is_reported_not_silently_skipped(tmp_path, capsys):
    if not hasattr(os, "geteuid") or os.geteuid() == 0:
        pytest.skip("permission checks do not apply to this user")
    cleared = tmp_path / "cleared"
    _write(cleared / "good.txt", b"abc")
    locked = cleared / "locked"
    locked.mkdir()
    _write(locked / "hidden.txt", b"hidden")
    locked.chmod(0)
    try:
        assert fingerprint.main(["--cleared-folder", str(cleared)]) == 1
    finally:
        locked.chmod(0o700)

    captured = capsys.readouterr()
    assert captured.out == f"{SHA256_ABC}  good.txt\n"
    assert "locked" in captured.err
    assert "hidden.txt" not in captured.err


def test_walk_error_is_reported_as_a_failure(tmp_path, monkeypatch):
    cleared = tmp_path / "cleared"
    cleared.mkdir()

    def failing_scandir(_path):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(fingerprint.os, "scandir", failing_scandir)

    results, failures = fingerprint.fingerprint_folder_with_errors(cleared)

    assert results == []
    assert [failure.relative_path for failure in failures] == ["."]
    assert "Input/output error" in failures[0].error


def test_missing_folder_raises_instead_of_looking_empty(tmp_path):
    missing = tmp_path / "typo"

    try:
        fingerprint.fingerprint_folder(missing)
    except NotADirectoryError as exc:
        assert "typo" in str(exc)
    else:
        raise AssertionError("missing folder should raise NotADirectoryError")


def test_folder_that_is_a_file_raises(tmp_path):
    not_a_folder = tmp_path / "cleared.txt"
    not_a_folder.write_bytes(b"abc")

    try:
        fingerprint.fingerprint_folder(not_a_folder)
    except NotADirectoryError:
        pass
    else:
        raise AssertionError("a file path should raise NotADirectoryError")


def test_main_missing_folder_warns_and_fails(tmp_path, capsys):
    missing = tmp_path / "typo"

    assert fingerprint.main(["--cleared-folder", str(missing)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "typo" in captured.err


def test_main_empty_folder_succeeds_without_output(tmp_path, capsys):
    cleared = tmp_path / "cleared"
    cleared.mkdir()

    assert fingerprint.main(["--cleared-folder", str(cleared)]) == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_main_reports_failed_files_after_the_successes(tmp_path, capsys, monkeypatch):
    cleared = tmp_path / "cleared"
    _write(cleared / "bad.txt", b"unreadable")
    _write(cleared / "good.txt", b"abc")
    real_sha256 = fingerprint.sha256_of_file

    def flaky_sha256(path):
        if path.name == "bad.txt":
            raise OSError(5, "Input/output error", str(path))
        return real_sha256(path)

    monkeypatch.setattr(fingerprint, "sha256_of_file", flaky_sha256)

    assert fingerprint.main(["--cleared-folder", str(cleared)]) == 1
    captured = capsys.readouterr()
    assert captured.out == f"{SHA256_ABC}  good.txt\n"
    assert "bad.txt" in captured.err
    assert "could not be read" in captured.err
