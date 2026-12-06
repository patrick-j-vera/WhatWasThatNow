"""Tests for the P0-T2 .gitignore rules.

These tests run the real ``git check-ignore`` against this repository so the
rules are pinned exactly as Git applies them. They use only the Python
standard library and skip cleanly when git is not installed.
"""

import os
import shutil
import subprocess
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Paths (relative to REPO_ROOT) that the committed .gitignore must exclude.
# None of these files need to exist: git check-ignore matches the path alone.
IGNORED_PATHS = [
    # Cleared folder: nothing under it may ever be committed.
    "cleared/example.pdf",
    "cleared/.gitkeep",
    # Secrets and local configuration.
    ".env",
    ".env.local",
    "private.pem",
    "id_rsa.key",
    ".dev.vars",
    ".dev.vars.local",
    # Local worker runtime and database state.
    ".wrangler/state/v3/d1/miniflare-D1DatabaseObject/db.sqlite",
    "local.sqlite",
    "db/records.db",
    # Python build and cache output.
    "ingest/__pycache__/module.cpython-312.pyc",
    "ingest/module.pyc",
    ".venv/bin/python",
    ".pytest_cache/v/cache/lastfailed",
    # Node output.
    "worker/node_modules/pkg/index.js",
    "worker/dist/bundle.js",
    "web/.next/server/app.js",
    # Editor and OS noise.
    ".DS_Store",
]

# Paths that must remain visible to Git: an invented sample document lives in
# the repository, and the documented .env.example template is not a secret.
NOT_IGNORED_PATHS = [
    "data/sample/invented-email.pdf",
    ".env.example",
]


def parse_verbose_match(output):
    """Split one ``git check-ignore -v`` line into its four fields.

    The format is ``<source>:<linenum>:<pattern>\t<pathname>``. The source is
    separated from the line number and pattern by the first colon and the
    pathname by the only tab, so pattern text cannot leak into the pathname
    field or vice versa.
    """
    line = output.rstrip("\n")
    match, _, pathname = line.partition("\t")
    source, lineno, pattern = match.split(":", 2)
    return source, lineno, pattern, pathname


def git_check_ignore(path, verbose=False):
    """Run ``git check-ignore`` for one repo-relative path.

    Returns a (returncode, stdout, stderr) tuple. Without ``verbose`` Git
    returns 0 when the path is ignored, 1 when it is not, and 128 on a fatal
    error. ``verbose`` is used only for positive checks so the winning pattern
    can be inspected; with it, a negation pattern such as ``!.env.example``
    also reports a match even though the path is ultimately not ignored.
    """
    args = ["git", "-C", REPO_ROOT, "check-ignore"]
    if verbose:
        args.append("-v")
    args += ["--", path]
    result = subprocess.run(args, capture_output=True, text=True)
    return result.returncode, result.stdout, result.stderr


@unittest.skipUnless(
    shutil.which("git") is not None,
    "git is not available on PATH; skipping .gitignore checks",
)
class GitIgnoreTest(unittest.TestCase):
    def test_paths_that_must_be_ignored(self):
        for path in IGNORED_PATHS:
            with self.subTest(path=path):
                code, out, err = git_check_ignore(path, verbose=True)
                self.assertEqual(
                    code,
                    0,
                    f"git check-ignore reported a fatal error for {path}: {err.strip()}",
                )
                self.assertIn(
                    path,
                    out,
                    f"expected {path} to be ignored, but git check-ignore returned {out!r}",
                )

    def test_cleared_placeholder_is_ignored_by_the_cleared_rule(self):
        code, out, err = git_check_ignore("cleared/.gitkeep", verbose=True)
        self.assertEqual(code, 0, err.strip())
        source, line, pattern, pathname = parse_verbose_match(out)
        self.assertEqual(source, ".gitignore")
        self.assertEqual(pattern, "cleared/")
        self.assertEqual(pathname, "cleared/.gitkeep")

    def test_paths_that_must_not_be_ignored(self):
        for path in NOT_IGNORED_PATHS:
            with self.subTest(path=path):
                code, out, err = git_check_ignore(path)
                self.assertEqual(
                    code,
                    1,
                    f"expected {path} NOT to be ignored, but got {out!r}; {err.strip()}",
                )
                self.assertEqual(out, "", f"unexpected output for {path}: {out!r}")


if __name__ == "__main__":
    unittest.main()
