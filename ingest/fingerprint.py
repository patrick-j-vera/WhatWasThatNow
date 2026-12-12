"""P3-T1: fingerprint files in the owner's cleared folder.

The owner places only publicly available documents in the cleared folder
(RULE-10). This step walks a configurable cleared folder, computes a SHA-256
fingerprint for every regular file inside it, and reports the results without
modifying, moving, or writing into the originals (RULE-1).

Each fingerprint is 64 lower-case hexadecimal characters, matching the
``source_file.sha256`` column in ``db/migrations/0001_create_source_file.sql``,
so identical content always yields the identical fingerprint.

The module is deliberately read-only and self-contained: it uses only the
standard library and never opens anything outside the configured folder.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from dataclasses import dataclass
from pathlib import Path

CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class FileFingerprint:
    """One file's fingerprint, identified by its cleared-folder-relative path."""

    relative_path: str
    sha256: str


@dataclass(frozen=True)
class ReadFailure:
    """One file that could not be read, with the reason it could not."""

    relative_path: str
    error: str


def sha256_of_file(path: Path) -> str:
    """Return the lower-case SHA-256 hex digest of the file at ``path``.

    The file is opened read-only and streamed in fixed-size chunks, so an
    arbitrarily large file is never held in memory and its contents are never
    changed.
    """
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _relative_path(path: Path, folder: Path) -> str:
    """Return ``path`` relative to ``folder`` as a POSIX path."""
    return path.relative_to(folder).as_posix()


def default_cleared_folder() -> Path:
    """Return the repo's default cleared folder (the gitignored ``cleared/``)."""
    return Path(__file__).resolve().parent.parent / "cleared"


def fingerprint_folder_with_errors(
    cleared_folder: str | Path,
) -> tuple[list[FileFingerprint], list[ReadFailure]]:
    """Fingerprint every readable regular file inside ``cleared_folder``.

    Only paths under the configured folder are ever opened. Symbolic links are
    skipped so a link cannot direct the reader outside the cleared folder, and
    directories are never read. Results are returned in deterministic,
    lexicographic order by the folder-relative path.

    A file that cannot be read is collected as a ``ReadFailure`` and the rest of
    the folder is still fingerprinted, so one bad file never discards the work
    for every other file. A directory whose contents cannot be listed is
    recorded the same way, so no file disappears from the results unnoticed. The
    folder and the files it contains are never modified.

    Raises ``NotADirectoryError`` when ``cleared_folder`` is missing or is not a
    directory, so a configuration mistake is never mistaken for an empty folder.
    """
    folder = Path(cleared_folder)
    if not folder.is_dir():
        raise NotADirectoryError(
            f"cleared folder does not exist or is not a directory: {folder}"
        )
    results = []
    failures = []
    pending = [folder]
    while pending:
        directory = pending.pop()
        try:
            with os.scandir(directory) as iterator:
                entries = sorted(iterator, key=lambda entry: entry.name)
        except OSError as exc:
            failures.append(
                ReadFailure(
                    relative_path=_relative_path(directory, folder),
                    error=str(exc),
                )
            )
            continue
        subdirectories = []
        for entry in entries:
            path = Path(entry.path)
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    subdirectories.append(path)
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                relative_path = _relative_path(path, folder)
                try:
                    digest = sha256_of_file(path)
                except OSError as exc:
                    failures.append(
                        ReadFailure(relative_path=relative_path, error=str(exc))
                    )
                    continue
                results.append(
                    FileFingerprint(relative_path=relative_path, sha256=digest)
                )
            except OSError as exc:
                failures.append(
                    ReadFailure(
                        relative_path=_relative_path(path, folder),
                        error=str(exc),
                    )
                )
        pending.extend(subdirectories)
    results.sort(key=lambda result: result.relative_path)
    failures.sort(key=lambda failure: failure.relative_path)
    return results, failures


def fingerprint_folder(cleared_folder: str | Path) -> list[FileFingerprint]:
    """Fingerprint every readable regular file inside ``cleared_folder``.

    Returns only the successful fingerprints. Use
    ``fingerprint_folder_with_errors`` when the unreadable files matter.
    """
    results, _ = fingerprint_folder_with_errors(cleared_folder)
    return results


def main(argv=None) -> int:
    """Fingerprint the cleared folder and print one ``sha256  path`` per file."""
    parser = argparse.ArgumentParser(
        description="Fingerprint files in the owner's cleared folder (P3-T1).",
    )
    parser.add_argument(
        "--cleared-folder",
        type=Path,
        default=default_cleared_folder(),
        help="folder to scan (default: the repo's gitignored cleared/ folder)",
    )
    args = parser.parse_args(argv)
    try:
        results, failures = fingerprint_folder_with_errors(args.cleared_folder)
    except NotADirectoryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for result in results:
        print(f"{result.sha256}  {result.relative_path}")
    for failure in failures:
        print(
            f"warning: could not read {failure.relative_path}: {failure.error}",
            file=sys.stderr,
        )
    if failures:
        print(
            f"{len(failures)} file(s) could not be read:",
            file=sys.stderr,
        )
        for failure in failures:
            print(f"  {failure.relative_path}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
