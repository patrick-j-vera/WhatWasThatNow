"""Set up the WhatWasThatNow database (Cloudflare D1) and file storage (R2).

Reads one configuration file, validates it, then makes a Cloudflare account
converge on the configured state:

* a D1 database with the configured name, created only if it does not exist;
* every numbered migration in ``db/migrations`` applied once, in order, with
  the applied versions recorded in a ``schema_migrations`` table so a second
  run is a no-op;
* an R2 bucket with the configured name, created only if it does not exist.

Credentials reach Cloudflare through one of two transports, chosen by the
config file's ``transport`` key or the ``--transport`` flag:

* ``rest`` (the default) reads an API token from the environment variable
  named by the config, never from the config file.
* ``wrangler`` uses the owner's ``wrangler login`` session by driving the
  wrangler CLI, and reads no API token at all. It removes Cloudflare
  credential variables from the child environment so that a token exported
  for the REST transport cannot silently override the login session.

A filled-in config can stay out of Git while the example remains committed.
The script is standard library only (Python 3). The REST transport talks
Cloudflare through ``scripts/cloudflare.py``; the wrangler transport shells
out to the ``wrangler`` binary.

To preview the plan offline, run::

    python3 scripts/setup.py --dry-run --fake-transport \
        --config config/setup.example.conf

``--fake-transport`` uses an in-memory fake account and never touches the
network; it is for demonstration and tests, never for a real account.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import urllib.parse
from collections import namedtuple
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import cloudflare  # noqa: E402  (local module, added to sys.path above)

DEFAULT_API_TOKEN_ENV = "CLOUDFLARE_API_TOKEN"
DEFAULT_MIGRATIONS_DIR = _SCRIPTS_DIR.parent / "db" / "migrations"

# Credential variables that would otherwise make wrangler ignore the stored
# ``wrangler login`` session. The wrangler transport removes them so the
# selected authentication path is the only one in play.
WRANGLER_SCRUBBED_ENV = (
    "CLOUDFLARE_API_TOKEN",
    "CLOUDFLARE_API_KEY",
    "CLOUDFLARE_API_USER_SERVICE_KEY",
    "CLOUDFLARE_EMAIL",
    "CLOUDFLARE_ACCOUNT_ID",
)

# Suffixes of FTS5 shadow tables (passage_fts_data, passage_fts_idx, ...),
# excluded from the reported table list because they are implementation
# detail, not application tables.
FTS_SHADOW_SUFFIXES = ("_config", "_data", "_docsize", "_idx")


class ConfigError(Exception):
    """A missing or malformed configuration field."""


class SetupError(Exception):
    """A setup step failed; ``step`` names the step, ``message`` explains."""

    def __init__(self, step, message):
        super().__init__(message)
        self.step = step
        self.message = message


Config = namedtuple(
    "Config",
    "account_id database_name r2_bucket_name migrations_dir api_token_env "
    "transport",
)


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

def _valid_env_name(value):
    return re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value) is not None


def _is_hex_account_id(value):
    return (
        len(value) == 32
        and all(ch in "0123456789abcdefABCDEF" for ch in value)
    )


def _is_placeholder_account_id(value):
    return value == "0" * 32


def load_config(path, allow_blank_account_id=False):
    """Parse and validate the setup configuration file.

    ``account_id`` may be blank only when ``allow_blank_account_id`` is true;
    the wrangler transport derives it from ``wrangler whoami --json`` instead.

    Raises ``ConfigError`` naming the missing or malformed field. Errors never
    echo a value from the file, so a secret accidentally pasted into the
    config cannot be repeated in an error message.
    """
    path = Path(path)
    if not path.is_file():
        raise ConfigError(
            f"config file not found: {path} "
            "(copy config/setup.example.conf to config/setup.conf)"
        )

    raw = {}
    with open(path, encoding="utf-8") as handle:
        for lineno, line in enumerate(handle, start=1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if "=" not in stripped:
                raise ConfigError(
                    f"{path}:{lineno}: expected 'key = value'"
                )
            key, _, value = stripped.partition("=")
            key = key.strip()
            value = value.strip()
            if not key:
                raise ConfigError(f"{path}:{lineno}: empty key")
            if key in raw:
                raise ConfigError(f"{path}:{lineno}: duplicate key {key!r}")
            raw[key] = value

    account_id = raw.get("account_id", "").strip()
    if not account_id:
        if not allow_blank_account_id:
            raise ConfigError("missing config field: account_id")
    elif not _is_hex_account_id(account_id):
        raise ConfigError(
            "malformed account_id: must be 32 hexadecimal characters "
            "(your Cloudflare account ID)"
        )
    elif _is_placeholder_account_id(account_id):
        raise ConfigError(
            "account_id is the all-zero placeholder, not a real Cloudflare "
            "account ID; set your real account ID, or leave it blank when "
            "using the wrangler transport"
        )

    database_name = raw.get("database_name", "").strip()
    if not database_name:
        raise ConfigError("missing config field: database_name")
    if re.fullmatch(r"[A-Za-z0-9_-]+", database_name) is None:
        raise ConfigError(
            "malformed database_name: use letters, digits, '-' or '_'"
        )

    r2_bucket_name = raw.get("r2_bucket_name", "").strip()
    if not r2_bucket_name:
        raise ConfigError("missing config field: r2_bucket_name")
    if (
        len(r2_bucket_name) < 3
        or len(r2_bucket_name) > 63
        or re.fullmatch(
            r"[a-z0-9](?:[a-z0-9-]{1,61}[a-z0-9])", r2_bucket_name
        )
        is None
    ):
        raise ConfigError(
            "malformed r2_bucket_name: 3-63 characters, lower-case letters, "
            "digits or '-', not starting or ending with '-'"
        )

    migrations_value = raw.get("migrations_dir", "").strip() or str(
        DEFAULT_MIGRATIONS_DIR
    )
    migrations_dir = Path(migrations_value)
    if not migrations_dir.is_absolute():
        migrations_dir = Path.cwd() / migrations_dir
    if not migrations_dir.is_dir():
        raise ConfigError(
            f"malformed migrations_dir: {migrations_value!r} is not a directory"
        )
    if not any(migrations_dir.glob("*.sql")):
        raise ConfigError(
            f"malformed migrations_dir: no .sql files under {migrations_dir}"
        )

    api_token_env = raw.get("api_token_env", DEFAULT_API_TOKEN_ENV).strip()
    if not _valid_env_name(api_token_env):
        raise ConfigError(
            f"malformed api_token_env: {api_token_env!r} is not a valid "
            "environment variable name"
        )

    transport = raw.get("transport", "rest").strip()
    if transport not in ("rest", "wrangler"):
        raise ConfigError(
            "malformed transport: must be 'rest' (API token) or 'wrangler' "
            "(`wrangler login` session)"
        )

    return Config(
        account_id=account_id,
        database_name=database_name,
        r2_bucket_name=r2_bucket_name,
        migrations_dir=migrations_dir,
        api_token_env=api_token_env,
        transport=transport,
    )


def resolve_token(config, environ):
    """Read the Cloudflare API token from the configured environment variable.

    The token itself never belongs in the config file.
    """
    value = environ.get(config.api_token_env)
    if not value or not value.strip():
        raise ConfigError(
            f"missing credentials: environment variable "
            f"{config.api_token_env!r} is not set (never put the token in the "
            "config file)"
        )
    return value.strip()


# --------------------------------------------------------------------------
# SQL migration statements
# --------------------------------------------------------------------------

def _strip_sql_comments(sql):
    """Return ``sql`` with ``--`` and ``/* */`` comments removed.

    String literals (single-, double- and backtick-quoted) are left untouched
    so a ``--`` inside a literal is not mistaken for a comment.
    """
    out = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch in ("'", '"', "`"):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                out.append(sql[i])
                if sql[i] == quote:
                    if i + 1 < n and sql[i + 1] == quote:
                        out.append(sql[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            while i < n and sql[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            i += 2
            while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def split_sql_statements(sql):
    """Split a migration file into individual SQL statements.

    Uses ``sqlite3.complete_statement`` so trigger bodies (whose ``BEGIN ...
    END`` contains semicolons) stay one statement, and drops trailing comment
    text that contains no statement. Raises ``ValueError`` if a trailing
    non-comment fragment is left unterminated.
    """
    statements = []
    buffer = []
    for line in sql.splitlines(keepends=True):
        buffer.append(line)
        candidate = "".join(buffer)
        if sqlite3.complete_statement(candidate):
            statements.append(candidate)
            buffer = []
    remainder = "".join(buffer)
    if _strip_sql_comments(remainder).strip():
        raise ValueError(
            "unterminated SQL statement in migration: "
            + remainder.strip()[:80]
        )
    return [
        chunk.strip()
        for chunk in statements
        if _strip_sql_comments(chunk).strip()
    ]


def _sql_literal(value):
    return "'" + value.replace("'", "''") + "'"


class MigrationRunner:
    """Apply numbered SQL migrations once, recording each applied version.

    ``execute`` is a callable that runs one SQL statement against the target
    database and returns its rows as a list of dicts. ``batch`` runs a list of
    statements as one atomic transaction; when it is omitted the runner falls
    back to one ``execute`` call per statement. The runner is not
    Cloudflare-specific, so it can be exercised directly in tests.
    """

    def __init__(self, migrations_dir, execute, batch=None):
        self.migrations_dir = migrations_dir
        self.execute = execute
        self.batch = batch

    def migration_files(self):
        return sorted(self.migrations_dir.glob("*.sql"), key=lambda p: p.name)

    def applied_versions(self):
        self.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(version TEXT PRIMARY KEY)"
        )
        rows = self.execute("SELECT version FROM schema_migrations")
        return {row["version"] for row in rows}

    def _record_statement(self, version):
        return (
            "INSERT INTO schema_migrations (version) VALUES ("
            + _sql_literal(version)
            + ")"
        )

    def apply(self):
        """Apply pending migrations; return the files applied this pass."""
        applied = self.applied_versions()
        applied_this_pass = []
        for path in self.migration_files():
            version = path.name
            if version in applied:
                continue
            statements = split_sql_statements(
                path.read_text(encoding="utf-8")
            )
            statements.append(self._record_statement(version))
            if self.batch is not None:
                self.batch(statements)
            else:
                for statement in statements:
                    self.execute(statement)
            applied.add(version)
            applied_this_pass.append(path)
        return applied_this_pass


# --------------------------------------------------------------------------
# Setup orchestration
# --------------------------------------------------------------------------

def _database_id(database):
    for key in ("uuid", "id", "database_id"):
        value = database.get(key)
        if value:
            return value
    return None


def _find_by_name(databases, name):
    for database in databases:
        if isinstance(database, dict) and database.get("name") == name:
            return database
    return None


def _filter_shadow_tables(names):
    return [name for name in names if not name.endswith(FTS_SHADOW_SUFFIXES)]


def _table_list(database_id, client):
    rows = client.query_d1(
        database_id,
        "SELECT name FROM sqlite_master "
        "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name",
    )
    return _filter_shadow_tables([row["name"] for row in rows])


def _dry_run_migrations(config, database_id, client, lines):
    files = sorted(config.migrations_dir.glob("*.sql"), key=lambda p: p.name)
    if database_id is None:
        pending = files
    else:
        # Read-only probes: never create schema_migrations during a dry run.
        marker = client.query_d1(
            database_id,
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name = 'schema_migrations'",
        )
        if not marker:
            applied = set()
        else:
            rows = client.query_d1(
                database_id, "SELECT version FROM schema_migrations"
            )
            applied = {row["version"] for row in rows}
        pending = [path for path in files if path.name not in applied]
    if pending:
        for path in pending:
            lines.append(f"would apply migration {path.name}")
    else:
        lines.append(f"no migrations to apply ({len(files)} already applied)")


def _apply_migrations(config, database_id, client, lines):
    runner = MigrationRunner(
        config.migrations_dir,
        lambda sql: client.query_d1(database_id, sql),
        lambda statements: client.batch_d1(database_id, statements),
    )
    applied_this_pass = runner.apply()
    for path in applied_this_pass:
        lines.append(f"applied migration {path.name}")
    if not applied_this_pass:
        total = len(runner.migration_files())
        lines.append(f"no migrations to apply ({total} already applied)")
    tables = _table_list(database_id, client)
    lines.append("tables: " + ", ".join(tables))


def run(config, client, *, dry_run=False):
    """Converge the account on the configured state.

    Returns the human-readable output lines. Raises ``SetupError`` (with the
    failing step) on any real failure.
    """
    lines = []
    step = "setup"
    try:
        step = "list D1 databases"
        databases = client.list_d1_databases()
        database = _find_by_name(databases, config.database_name)
        if database is None:
            if dry_run:
                lines.append(f"would create D1 database {config.database_name!r}")
                database_id = None
            else:
                step = "create D1 database"
                database = client.create_d1_database(config.database_name)
                database_id = _database_id(database)
                lines.append(
                    f"created D1 database {config.database_name!r} "
                    f"(id: {database_id})"
                )
        else:
            database_id = _database_id(database)
            lines.append(
                f"D1 database {config.database_name!r} already exists "
                f"(id: {database_id})"
            )

        step = "apply migrations"
        if dry_run:
            _dry_run_migrations(config, database_id, client, lines)
        else:
            _apply_migrations(config, database_id, client, lines)

        step = "check R2 bucket"
        if client.r2_bucket_exists(config.r2_bucket_name):
            lines.append(f"R2 bucket {config.r2_bucket_name!r} already exists")
        elif dry_run:
            lines.append(f"would create R2 bucket {config.r2_bucket_name!r}")
        else:
            step = "create R2 bucket"
            client.create_r2_bucket(config.r2_bucket_name)
            lines.append(f"created R2 bucket {config.r2_bucket_name!r}")

        if dry_run:
            lines.append("dry run: no changes made")
        else:
            lines.append("setup complete")
        return lines
    except SetupError:
        raise
    except cloudflare.CloudflareError as exc:
        raise SetupError(step, str(exc)) from exc
    except (OSError, ValueError) as exc:
        raise SetupError(step, f"{exc.__class__.__name__}: {exc}") from exc


# --------------------------------------------------------------------------
# Wrangler CLI transport
# --------------------------------------------------------------------------

CliResult = namedtuple("CliResult", "stdout exit_code stderr")

_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m")


def _strip_ansi(text):
    """Remove ANSI colour escapes from wrangler's human-readable output."""
    return _ANSI_ESCAPE_RE.sub("", text)


def _whoami_payload(stdout):
    """Return the parsed ``wrangler whoami --json`` payload, if it is valid."""
    try:
        data = json.loads(stdout)
    except (json.JSONDecodeError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _whoami_account_ids(stdout):
    """Return the account ids listed by ``wrangler whoami --json``."""
    data = _whoami_payload(stdout)
    if data is None:
        return []
    ids = []
    accounts = data.get("accounts")
    if isinstance(accounts, list):
        for account in accounts:
            if isinstance(account, dict) and account.get("id"):
                ids.append(account["id"])
    if not ids:
        top_level = data.get("account_id")
        if top_level:
            ids.append(top_level)
    return ids


def _parse_d1_execute_rows(stdout, step="apply migrations"):
    """Parse ``wrangler d1 execute --json`` output into row dicts."""
    try:
        data = json.loads(stdout)
    except (json.JSONDecodeError, TypeError) as exc:
        raise SetupError(
            step, f"could not parse 'wrangler d1 execute --json' output: {exc}"
        ) from exc
    if not isinstance(data, list):
        raise SetupError(
            step,
            "unexpected 'wrangler d1 execute --json' output (expected a list)",
        )
    rows = []
    for statement_result in data:
        if isinstance(statement_result, dict):
            rows.extend(statement_result.get("results") or [])
    return rows


def _display_argv(argv):
    """Render argv for an error message without echoing SQL or secrets."""
    display = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--command":
            display.extend([arg, "<sql>"])
            i += 2
            continue
        display.append(arg)
        i += 1
    return " ".join(display)


def _wrangler_json_error(stdout):
    """Return the error text from wrangler's JSON-mode failure payload."""
    try:
        data = json.loads(stdout or "")
    except (json.JSONDecodeError, TypeError):
        return ""
    if not isinstance(data, dict):
        return ""
    error = data.get("error")
    if isinstance(error, dict):
        text = error.get("text") or error.get("message")
        if text:
            return str(text).strip()
        if error:
            return json.dumps(error)
    elif isinstance(error, str):
        return error.strip()
    return ""


def _cli_failure_message(argv, result):
    """Build a safe failure message from a non-zero wrangler exit."""
    detail = _wrangler_json_error(result.stdout)
    if not detail:
        stderr_lines = (result.stderr or "").strip().splitlines()
        detail = stderr_lines[0] if stderr_lines else ""
    detail = detail or f"exit code {result.exit_code}"
    return f"wrangler {_display_argv(argv)} failed: {detail}"


_MISSING_BUCKET_RE = re.compile(
    r"\b(?:404|1000[67])\b|does not exist|not found", re.IGNORECASE
)


def _is_missing_bucket_result(result):
    """Recognise wrangler's not-found response for ``r2 bucket info``."""
    text = _strip_ansi((result.stdout or "") + "\n" + (result.stderr or ""))
    return bool(_MISSING_BUCKET_RE.search(text))


class WranglerClient:
    """D1 and R2 operations through the owner's ``wrangler login`` session.

    Implements the same six-method interface as
    ``cloudflare.CloudflareClient`` so the setup orchestration does not branch
    on the transport. A ``runner`` callable receives a wrangler argv list and
    returns ``CliResult(stdout, exit_code, stderr)``; tests substitute a fake
    so no wrangler binary or Cloudflare account is touched.
    """

    def __init__(self, account_id="", runner=None):
        self.account_id = account_id
        self.runner = runner if runner is not None else self._default_runner
        self._env_warned = False

    def _default_runner(self, argv):
        env = dict(os.environ)
        ignored = [name for name in WRANGLER_SCRUBBED_ENV if name in env]
        for name in ignored:
            del env[name]
        if ignored and not self._env_warned:
            self._env_warned = True
            print(
                "warning: ignoring " + ", ".join(ignored) + " for the "
                "wrangler transport; using the 'wrangler login' session",
                file=sys.stderr,
            )
        if self.account_id:
            env["CLOUDFLARE_ACCOUNT_ID"] = self.account_id
        completed = subprocess.run(
            ["wrangler", *argv],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        return CliResult(completed.stdout, completed.returncode, completed.stderr)

    def _run(self, argv, step):
        result = self.runner(list(argv))
        if result.exit_code != 0:
            raise SetupError(step, _cli_failure_message(argv, result))
        return result

    def authenticate(self):
        """Verify the login and resolve ``account_id`` when it is blank."""
        result = self.runner(["whoami", "--json"])
        payload = _whoami_payload(result.stdout)
        ids = _whoami_account_ids(result.stdout)
        if (
            result.exit_code != 0
            or payload is None
            or payload.get("loggedIn") is False
            or not ids
        ):
            raise SetupError(
                "authenticate",
                "wrangler whoami --json reports you are not logged in or "
                "have no accounts; run 'wrangler login' first, then retry",
            )
        if _is_placeholder_account_id(self.account_id):
            raise SetupError(
                "authenticate",
                "account_id is the all-zero placeholder, not a real "
                "Cloudflare account ID; set your real account ID, or leave "
                "it blank to derive it from 'wrangler whoami --json'",
            )
        if self.account_id:
            normalized = self.account_id.lower()
            if normalized not in {account_id.lower() for account_id in ids}:
                raise SetupError(
                    "authenticate",
                    f"configured account_id {self.account_id} is not one of "
                    "the accounts wrangler is logged in to "
                    f"({', '.join(ids)}); set account_id to one of those, "
                    "or leave it blank to use the only account",
                )
            self.account_id = normalized
            return
        if len(ids) > 1:
            raise SetupError(
                "authenticate",
                "your login has more than one account; set account_id in the "
                "config file to choose one",
            )
        self.account_id = ids[0].lower()

    def list_d1_databases(self):
        result = self._run(["d1", "list", "--json"], "list D1 databases")
        try:
            data = json.loads(result.stdout)
        except (json.JSONDecodeError, TypeError) as exc:
            raise SetupError(
                "list D1 databases",
                f"could not parse 'wrangler d1 list --json' output: {exc}",
            ) from exc
        if not isinstance(data, list):
            raise SetupError(
                "list D1 databases",
                "unexpected 'wrangler d1 list --json' output (expected a list)",
            )
        return [database for database in data if isinstance(database, dict)]

    def create_d1_database(self, name):
        self._run(["d1", "create", name], "create D1 database")
        for database in self.list_d1_databases():
            if database.get("name") == name:
                return database
        raise SetupError(
            "create D1 database",
            f"wrangler d1 create {name!r} succeeded but the database is not "
            "in the listing",
        )

    def query_d1(self, database_id, sql):
        result = self._run(
            ["d1", "execute", database_id, "--remote", "--command", sql,
             "--json"],
            "apply migrations",
        )
        return _parse_d1_execute_rows(result.stdout, "apply migrations")

    def batch_d1(self, database_id, statements):
        sql = "\n".join(statements)
        if not sql.rstrip().endswith(";"):
            sql += ";"
        fd, path = tempfile.mkstemp(
            prefix="whatwasthatnow-migration-", suffix=".sql"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(sql + "\n")
            self._run(
                ["d1", "execute", database_id, "--remote", "--file", path,
                 "--json"],
                "apply migrations",
            )
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    def r2_bucket_exists(self, name):
        argv = ["r2", "bucket", "info", name, "--json"]
        result = self.runner(argv)
        if result.exit_code == 0:
            return True
        if _is_missing_bucket_result(result):
            return False
        raise SetupError(
            "check R2 bucket", _cli_failure_message(argv, result)
        )

    def create_r2_bucket(self, name):
        self._run(["r2", "bucket", "create", name], "create R2 bucket")


# --------------------------------------------------------------------------
# Offline demonstration transport
# --------------------------------------------------------------------------

class DemoTransport:
    """An in-memory Cloudflare account for offline demonstration and tests.

    Implements the same ``request(method, url, headers, body)`` seam as the
    real urllib transport, but keeps D1 databases, R2 buckets and one real
    in-memory SQLite database per D1 database entirely in process. It never
    opens a network connection, so ``--fake-transport`` is always safe to run.
    """

    def __init__(self, databases=None, buckets=None, fail_on=None):
        # ``databases`` maps a name to its uuid, ``buckets`` is an iterable of
        # bucket names, and ``fail_on`` maps a step key to either an exception
        # to raise or an ``(status, text)`` error response to return.
        self.databases = dict(databases or {})
        self.buckets = set(buckets or ())
        self.fail_on = dict(fail_on or {})
        self.requests = []
        self._connections = {}
        self._next_uuid = len(self.databases) + 1

    def request(self, method, url, headers, body):
        parsed = urllib.parse.urlsplit(url)
        path = parsed.path.split("/client/v4", 1)[-1]
        query = urllib.parse.parse_qs(parsed.query)
        self.requests.append((method, path, body))

        if "/d1/database/" in path and path.endswith("/query"):
            return self._fail_or("apply_migration") or self._handle_query(
                path, body
            )
        if path.endswith("/d1/database"):
            if method == "GET":
                return self._fail_or("list_d1_databases") or self._list_d1(
                    query
                )
            if method == "POST":
                return self._fail_or("create_database") or self._create_d1(body)
        if path.endswith("/r2/buckets"):
            if method == "GET":
                return self._fail_or("list_r2_buckets") or self._list_r2(query)
            if method == "POST":
                return self._fail_or("create_bucket") or self._create_bucket(
                    body
                )
        return self._error(7000, f"unhandled fake route: {method} {path}")

    def _fail_or(self, step):
        failure = self.fail_on.get(step)
        if failure is None:
            return None
        if isinstance(failure, Exception):
            raise failure
        status, text = failure
        return status, text

    def _ok(self, result, result_info=None):
        data = {"success": True, "errors": [], "messages": [],
                "result": result}
        if result_info is not None:
            data["result_info"] = result_info
        return 200, json.dumps(data)

    def _error(self, code, message):
        return 400, json.dumps(
            {
                "success": False,
                "errors": [{"code": code, "message": message}],
                "messages": [],
                "result": None,
            }
        )

    def _list_d1(self, query):
        page = int((query.get("page") or ["1"])[0])
        per_page = int((query.get("per_page") or ["100"])[0])
        databases = [
            {"uuid": uuid, "name": name, "created_at": "2026-01-01T00:00:00Z"}
            for name, uuid in self.databases.items()
        ]
        start = (page - 1) * per_page
        page_databases = databases[start:start + per_page]
        return self._ok(
            page_databases,
            {
                "page": page,
                "per_page": per_page,
                "count": len(page_databases),
                "total_count": len(databases),
            },
        )

    def _create_d1(self, body):
        name = (json.loads(body or "{}") or {}).get("name")
        if name in self.databases:
            return self._error(10007, f"database {name!r} already exists")
        uuid = f"d1-{self._next_uuid:04d}"
        self._next_uuid += 1
        self.databases[name] = uuid
        return self._ok(
            {"uuid": uuid, "name": name, "created_at": "2026-01-01T00:00:00Z"}
        )

    def connection_for(self, database_id):
        """Return (creating if needed) the in-memory SQLite connection

        backing a fake D1 database. Intended for tests and offline scripts
        that pre-seed a fake account before a run.
        """
        return self._connection(database_id)

    def _connection(self, database_id):
        if database_id not in self._connections:
            connection = sqlite3.connect(":memory:")
            connection.isolation_level = None
            connection.execute("PRAGMA foreign_keys = ON")
            self._connections[database_id] = connection
        return self._connections[database_id]

    def _handle_query(self, path, body):
        database_id = path.rstrip("/").split("/")[-2]
        payload = json.loads(body or "{}") or {}
        connection = self._connection(database_id)
        if "batch" in payload:
            statements = [
                entry.get("sql", "") for entry in payload.get("batch") or []
            ]
            try:
                connection.execute("BEGIN")
                results = [self._run_statement(connection, sql)
                           for sql in statements]
                connection.execute("COMMIT")
            except sqlite3.Error as exc:
                try:
                    connection.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                return self._error(7500, str(exc))
            return self._ok(
                [
                    {"results": rows, "success": True, "meta": {}}
                    for rows in results
                ]
            )
        try:
            rows = self._run_statement(connection, payload.get("sql", ""))
        except sqlite3.Error as exc:
            return self._error(7500, str(exc))
        return self._ok([{"results": rows, "success": True, "meta": {}}])

    @staticmethod
    def _run_statement(connection, sql):
        cursor = connection.execute(sql)
        if cursor.description is None:
            return []
        columns = [column[0] for column in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def _list_r2(self, query):
        per_page = int((query.get("per_page") or ["100"])[0])
        cursor = (query.get("cursor") or ["0"])[0]
        start = int(cursor or "0")
        names = sorted(self.buckets)
        page_names = names[start:start + per_page]
        end = start + len(page_names)
        next_cursor = str(end) if end < len(names) else None
        return self._ok(
            {"buckets": [{"name": name} for name in page_names]},
            {"per_page": per_page, "cursor": next_cursor},
        )

    def _create_bucket(self, body):
        name = (json.loads(body or "{}") or {}).get("name")
        self.buckets.add(name)
        return self._ok({"name": name})


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------

def _redact(text, secrets):
    for secret in secrets:
        if secret:
            text = text.replace(secret, "<redacted>")
    return text


def build_client(config, token, transport=None):
    return cloudflare.CloudflareClient(
        config.account_id, token, transport=transport
    )


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="scripts/setup.py",
        description=(
            "Set up the WhatWasThatNow D1 database and R2 bucket from one "
            "configuration file."
        ),
    )
    parser.add_argument(
        "--config",
        default="config/setup.conf",
        help="path to the configuration file (default: config/setup.conf)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print what would be done without making any mutating call",
    )
    parser.add_argument(
        "--transport",
        choices=("rest", "wrangler"),
        default=None,
        help=(
            "how to reach Cloudflare: 'rest' reads the API token from the "
            "environment; 'wrangler' drives the wrangler CLI with the "
            "'wrangler login' session (no token). Overrides the config file's "
            "transport key."
        ),
    )
    parser.add_argument(
        "--fake-transport",
        action="store_true",
        help=(
            "use an in-memory fake Cloudflare account (offline demonstration "
            "only; never touches the network)"
        ),
    )
    return parser.parse_args(argv)


def main(argv=None, transport=None, environ=None, stdout=None, stderr=None,
         wrangler_runner=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    env = os.environ if environ is None else environ
    secrets = []
    try:
        config = load_config(args.config, allow_blank_account_id=True)
        transport_name = (
            args.transport if args.transport is not None else config.transport
        )
        if args.fake_transport:
            token = ""
            client = build_client(config, token, transport=DemoTransport())
        elif transport_name == "wrangler":
            client = WranglerClient(config.account_id, runner=wrangler_runner)
            client.authenticate()
        else:
            if not config.account_id:
                raise ConfigError(
                    "missing config field: account_id (or use "
                    "--transport wrangler)"
                )
            token = resolve_token(config, env)
            secrets = [token]
            client = build_client(config, token, transport=transport)
        for line in run(config, client, dry_run=args.dry_run):
            print(_redact(line, secrets), file=out)
        return 0
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=err)
        return 1
    except SetupError as exc:
        print(
            f"setup failed at step: {exc.step}: {_redact(exc.message, secrets)}",
            file=err,
        )
        return 1
    except Exception as exc:  # defensive: never leak a stack trace to the owner
        print(
            f"setup failed: {exc.__class__.__name__}: "
            f"{_redact(str(exc), secrets)}",
            file=err,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
