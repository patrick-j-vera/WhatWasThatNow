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
from dataclasses import dataclass
from pathlib import Path

CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class FileFingerprint:
    """One file's fingerprint, identified by its cleared-folder-relative path."""

    relative_path: str
    sha256: str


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


def default_cleared_folder() -> Path:
    """Return the repo's default cleared folder (the gitignored ``cleared/``)."""
    return Path(__file__).resolve().parent.parent / "cleared"


def fingerprint_folder(cleared_folder: str | Path) -> list[FileFingerprint]:
    """Fingerprint every regular file inside ``cleared_folder``.

    Only paths under the configured folder are ever opened. Symbolic links are
    skipped so a link cannot direct the reader outside the cleared folder, and
    directories are never read. Results are returned in deterministic,
    lexicographic order by the folder-relative path.

    The folder and the files it contains are never modified. A missing folder
    yields no results.
    """
    folder = Path(cleared_folder)
    results = []
    for path in sorted(folder.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        results.append(
            FileFingerprint(
                relative_path=path.relative_to(folder).as_posix(),
                sha256=sha256_of_file(path),
            )
        )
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
    for result in fingerprint_folder(args.cleared_folder):
        print(f"{result.sha256}  {result.relative_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
