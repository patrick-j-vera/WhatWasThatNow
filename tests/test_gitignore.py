"""Tests for the P0-T2 .gitignore rules.

Each test copies the committed .gitignore into a fresh, temporary git
repository and asks the real ``git check-ignore`` about paths there. The
temporary repository is the isolation contract that makes these assertions
deterministic:

* Git runs with ``GIT_CONFIG_GLOBAL`` and ``GIT_CONFIG_SYSTEM`` pointed at
  ``/dev/null``, and every inherited ``GIT_*`` variable is removed, so no
  user or system configuration can contribute exclude patterns.
* ``core.excludesFile`` is forced to ``/dev/null`` and the temporary
  repository's ``.git/info/exclude`` is removed, so neither a developer's
  global ignore file nor repository-local exclude rules can mask a missing
  committed rule or supply an unexpected match.
* The only exclude source left is the copied ``.gitignore`` itself, which lets
  positive checks verify the winning pattern and its source rather than merely
  that some pattern matched.

The tests use only the Python standard library and skip cleanly when git is
not installed.
"""

import os
import shutil
import subprocess
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Paths (relative to the temporary repository) that the committed .gitignore
# must exclude, paired with the exact rule expected to win. None of these files
# need to exist: git check-ignore matches the path alone.
IGNORED_PATHS = [
    # Cleared folder: nothing under it may ever be committed.
    ("cleared/example.pdf", "cleared/"),
    ("cleared/.gitkeep", "cleared/"),
    # Secrets and local configuration.
    (".env", ".env"),
    (".env.local", ".env.*"),
    ("private.pem", "*.pem"),
    ("id_rsa.key", "*.key"),
    (".dev.vars", ".dev.vars"),
    (".dev.vars.local", ".dev.vars.*"),
    # The filled-in setup configuration is local; the example stays visible.
    ("config/setup.conf", "config/setup.conf"),
    # Local worker runtime and database state.
    (
        ".wrangler/state/v3/d1/miniflare-D1DatabaseObject/db.sqlite",
        ".wrangler/",
    ),
    ("local.sqlite", "*.sqlite"),
    ("local.sqlite-wal", "*.sqlite-wal"),
    ("local.sqlite-shm", "*.sqlite-shm"),
    ("local.sqlite-journal", "*.sqlite-journal"),
    ("db/records.db", "*.db"),
    ("db/records.db-wal", "*.db-wal"),
    ("db/records.db-shm", "*.db-shm"),
    ("db/records.db-journal", "*.db-journal"),
    # Python build and cache output.
    ("ingest/__pycache__/module.cpython-312.pyc", "__pycache__/"),
    ("ingest/module.pyc", "*.py[cod]"),
    (".venv/bin/python", ".venv/"),
    (".pytest_cache/v/cache/lastfailed", ".pytest_cache/"),
    # Node output.
    ("worker/node_modules/pkg/index.js", "node_modules/"),
    ("worker/dist/bundle.js", "dist/"),
    ("web/.next/server/app.js", ".next/"),
    # Editor and OS noise.
    (".DS_Store", ".DS_Store"),
]

# Paths that must remain visible to Git: an invented sample document lives in
# the repository, and the documented .env.example template is not a secret.
NOT_IGNORED_PATHS = [
    "data/sample/invented-email.pdf",
    ".env.example",
    "config/setup.example.conf",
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


@unittest.skipUnless(
    shutil.which("git") is not None,
    "git is not available on PATH; skipping .gitignore checks",
)
class GitIgnoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmpdir.cleanup)
        cls.repo_dir = cls.tmpdir.name
        cls.env = os.environ.copy()
        for key in list(cls.env):
            if key.startswith("GIT_"):
                del cls.env[key]
        cls.env["GIT_CONFIG_GLOBAL"] = os.devnull
        cls.env["GIT_CONFIG_SYSTEM"] = os.devnull
        cls.env["GIT_CONFIG_NOSYSTEM"] = "1"
        cls.env["HOME"] = cls.repo_dir
        cls.env["XDG_CONFIG_HOME"] = os.path.join(cls.repo_dir, ".config")
        subprocess.run(
            ["git", "init", "--quiet", cls.repo_dir],
            env=cls.env,
            check=True,
            capture_output=True,
            text=True,
        )
        try:
            os.unlink(os.path.join(cls.repo_dir, ".git", "info", "exclude"))
        except FileNotFoundError:
            pass
        shutil.copyfile(
            os.path.join(REPO_ROOT, ".gitignore"),
            os.path.join(cls.repo_dir, ".gitignore"),
        )

    def git_check_ignore(self, path, verbose=False):
        """Run isolated ``git check-ignore`` for one repo-relative path.

        Returns a (returncode, stdout, stderr) tuple. Without ``verbose`` Git
        returns 0 when the path is ignored, 1 when it is not, and 128 on a
        fatal error. ``verbose`` is used only for positive checks so the
        winning pattern can be inspected; with it, a negation pattern such as
        ``!.env.example`` also reports a match even though the path is
        ultimately not ignored.
        """
        args = [
            "git",
            "-C",
            self.repo_dir,
            "-c",
            f"core.excludesFile={os.devnull}",
            "check-ignore",
        ]
        if verbose:
            args.append("-v")
        args += ["--", path]
        result = subprocess.run(args, capture_output=True, text=True, env=self.env)
        return result.returncode, result.stdout, result.stderr

    def assert_ignored_by_gitignore(self, path, expected_pattern):
        code, out, err = self.git_check_ignore(path)
        self.assertEqual(
            code,
            0,
            f"expected {path} to be ignored, but got {out!r}; {err.strip()}",
        )

        code, out, err = self.git_check_ignore(path, verbose=True)
        self.assertEqual(
            code,
            0,
            f"git check-ignore -v reported a fatal error for {path}: {err.strip()}",
        )
        source, _, pattern, pathname = parse_verbose_match(out)
        self.assertEqual(source, ".gitignore", f"unexpected ignore source: {out!r}")
        self.assertFalse(
            pattern.startswith("!"),
            f"expected a positive rule for {path}, but got {pattern!r}",
        )
        self.assertEqual(
            pattern, expected_pattern, f"wrong rule won for {path}: {out!r}"
        )
        self.assertEqual(pathname, path)

    def test_paths_that_must_be_ignored(self):
        for path, expected_pattern in IGNORED_PATHS:
            with self.subTest(path=path):
                self.assert_ignored_by_gitignore(path, expected_pattern)

    def test_cleared_placeholder_is_ignored_by_the_cleared_rule(self):
        self.assert_ignored_by_gitignore("cleared/.gitkeep", "cleared/")

    def test_paths_that_must_not_be_ignored(self):
        for path in NOT_IGNORED_PATHS:
            with self.subTest(path=path):
                code, out, err = self.git_check_ignore(path)
                self.assertEqual(
                    code,
                    1,
                    f"expected {path} NOT to be ignored, "
                    f"but got {out!r}; {err.strip()}",
                )
                self.assertEqual(out, "", f"unexpected output for {path}: {out!r}")


if __name__ == "__main__":
    unittest.main()
