"""Tests for the P2-T2 setup script.

Every test builds its own fake Cloudflare account state and drives the real
``CloudflareClient`` and setup orchestration through the offline
``DemoTransport`` from ``scripts/setup.py``. No test opens a network
connection, and each test's fake state is independent, so the tests are
isolated and order-free.
"""

import contextlib
import importlib.util
import json
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = REPO_ROOT / "db" / "migrations"

_SPEC = importlib.util.spec_from_file_location(
    "setup", REPO_ROOT / "scripts" / "setup.py"
)
setup = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(setup)

VALID_ACCOUNT_ID = "0123456789abcdef0123456789abcdef"
DATABASE_NAME = "whatwasthatnow-db"
BUCKET_NAME = "whatwasthatnow-files"
TOKEN = "test-token-not-a-real-secret"

EXPECTED_TABLES = [
    "source_file", "page", "communication", "appearance", "identifier",
    "participant", "passage", "passage_fts", "correction", "pipeline_run",
]

DEFAULTS = {
    "account_id": VALID_ACCOUNT_ID,
    "database_name": DATABASE_NAME,
    "r2_bucket_name": BUCKET_NAME,
    "migrations_dir": str(MIGRATIONS_DIR),
    "api_token_env": "CLOUDFLARE_API_TOKEN",
}


def write_config(directory, **overrides):
    """Write a setup config file, applying ``overrides`` (``None`` omits a key)."""
    values = dict(DEFAULTS)
    for key, value in overrides.items():
        if value is None:
            values.pop(key, None)
        else:
            values[key] = value
    path = Path(directory) / "setup.conf"
    path.write_text(
        "".join(f"{key} = {value}\n" for key, value in values.items()),
        encoding="utf-8",
    )
    return path


def run_setup(argv, transport=None, environ=None, token=TOKEN,
              wrangler_runner=None):
    """Run setup.main with captured output; return (exit_code, stdout, stderr)."""
    env = dict(environ) if environ is not None else {"CLOUDFLARE_API_TOKEN": token}
    out, err = StringIO(), StringIO()
    code = setup.main(
        argv, transport=transport, environ=env, stdout=out, stderr=err,
        wrangler_runner=wrangler_runner,
    )
    return code, out.getvalue(), err.getvalue()


def query_bodies(transport):
    """Return every SQL statement sent to D1, in order."""
    statements = []
    for method, path, body in transport.requests:
        if method != "POST" or not path.endswith("/query"):
            continue
        payload = json.loads(body or "{}") or {}
        if "batch" in payload:
            statements.extend(
                entry.get("sql", "") for entry in payload.get("batch") or []
            )
        else:
            statements.append(payload.get("sql", ""))
    return statements


def batch_sizes(transport):
    """Return the statement count of every D1 batch request, in order."""
    sizes = []
    for method, path, body in transport.requests:
        if method != "POST" or not path.endswith("/query"):
            continue
        payload = json.loads(body or "{}") or {}
        if "batch" in payload:
            sizes.append(len(payload.get("batch") or []))
    return sizes


def requests_to(transport, method, suffix):
    return [
        (m, p, b) for m, p, b in transport.requests
        if m == method and p.endswith(suffix)
    ]


class FakeWranglerCli:
    """A fake wrangler CLI seam for ``setup.WranglerClient``.

    Translates wrangler argv into the same operations on an in-memory
    ``setup.DemoTransport`` account, so REST-fake and wrangler-fake runs over
    the same logical account state converge identically. It never touches the
    network or a real wrangler binary.
    """

    BASE = "https://api.cloudflare.com/client/v4"

    def __init__(self, transport, account_id=VALID_ACCOUNT_ID, fail_on=None,
                 accounts=None):
        self.transport = transport
        self.account_id = account_id
        self.fail_on = dict(fail_on or {})
        self.accounts = accounts if accounts is not None else [
            {"name": "WhatWasThatNow", "id": account_id}
        ]
        self.calls = []
        self.rest = setup.cloudflare.CloudflareClient(
            account_id, "", transport=transport
        )

    def __call__(self, argv):
        argv = list(argv)
        self.calls.append(argv)
        failure = self._failure_for(argv)
        if failure is not None:
            return failure
        if argv == ["whoami", "--json"]:
            return setup.CliResult(
                json.dumps({
                    "loggedIn": True,
                    "authType": "OAuth Token",
                    "email": "owner@example.com",
                    "accounts": self.accounts,
                    "tokenPermissions": [],
                }),
                0,
                "",
            )
        if argv[:2] == ["d1", "list"]:
            return setup.CliResult(
                json.dumps(self.rest.list_d1_databases()), 0, ""
            )
        if argv[:2] == ["d1", "create"]:
            self.rest.create_d1_database(argv[2])
            return setup.CliResult("", 0, "")
        if argv[:2] == ["d1", "execute"]:
            if "--file" in argv:
                path = Path(argv[argv.index("--file") + 1])
                statements = setup.split_sql_statements(
                    path.read_text(encoding="utf-8")
                )
                self.rest.batch_d1(argv[2], statements)
                return setup.CliResult("[]", 0, "")
            sql = argv[argv.index("--command") + 1]
            rows = self.rest.query_d1(argv[2], sql)
            return setup.CliResult(
                json.dumps([{"results": rows, "success": True, "meta": {}}]),
                0,
                "",
            )
        if argv[:3] == ["r2", "bucket", "info"]:
            name = argv[3]
            if name not in self.rest.list_r2_buckets():
                return setup.CliResult(
                    "", 1, "Failed to fetch bucket - 404: Not Found;"
                )
            return setup.CliResult(
                json.dumps({
                    "name": name,
                    "created": "2026-01-01T00:00:00Z",
                    "location": "enam",
                    "default_storage_class": "Standard",
                }),
                0,
                "",
            )
        if argv[:3] == ["r2", "bucket", "create"]:
            self.rest.create_r2_bucket(argv[3])
            return setup.CliResult("", 0, "")
        return setup.CliResult("", 1, f"unhandled wrangler argv: {argv}")

    def _failure_for(self, argv):
        if argv == ["whoami", "--json"]:
            key = "whoami_json"
        elif argv[:2] == ["d1", "list"]:
            key = "list_d1"
        elif argv[:2] == ["d1", "create"]:
            key = "create_d1"
        elif argv[:2] == ["d1", "execute"]:
            key = "execute"
        elif argv[:3] == ["r2", "bucket", "info"]:
            key = "info_r2"
        elif argv[:3] == ["r2", "bucket", "create"]:
            key = "create_r2"
        else:
            return None
        failure = self.fail_on.get(key)
        if failure is None:
            return None
        exit_code, stderr = failure
        return setup.CliResult("", exit_code, stderr)


class SetupRunTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)

    def config_path(self, **overrides):
        return write_config(self.tmpdir.name, **overrides)

    def test_fresh_account_creates_everything_and_reports_success(self):
        transport = setup.DemoTransport()
        code, out, err = run_setup(
            ["--config", str(self.config_path())], transport
        )
        self.assertEqual(code, 0, err)
        self.assertIn("created D1 database 'whatwasthatnow-db'", out)
        self.assertIn("applied migration 0001_create_source_file.sql", out)
        self.assertIn("applied migration 0010_create_pipeline_run.sql", out)
        self.assertIn("created R2 bucket 'whatwasthatnow-files'", out)
        self.assertIn("setup complete", out)
        for table in EXPECTED_TABLES:
            self.assertIn(table, out)
        self.assertEqual(
            transport.databases, {"whatwasthatnow-db": "d1-0001"}
        )
        self.assertIn("whatwasthatnow-files", transport.buckets)
        # Every expected creating call happened exactly once.
        self.assertEqual(
            len(requests_to(transport, "POST", "/d1/database")), 1
        )
        self.assertEqual(
            len(requests_to(transport, "POST", "/r2/buckets")), 1
        )
        self.assertIn("CREATE TABLE source_file", "\n".join(query_bodies(transport)))

    def test_second_run_is_a_no_op(self):
        transport = setup.DemoTransport()
        config = str(self.config_path())
        code1, _, _ = run_setup(["--config", config], transport)
        self.assertEqual(code1, 0)
        after_first = len(query_bodies(transport))

        code2, out2, err2 = run_setup(["--config", config], transport)
        self.assertEqual(code2, 0, err2)
        self.assertIn("D1 database 'whatwasthatnow-db' already exists", out2)
        self.assertIn("no migrations to apply (10 already applied)", out2)
        self.assertIn("R2 bucket 'whatwasthatnow-files' already exists", out2)
        self.assertIn("setup complete", out2)

        # No creating call repeated: one create-database and one
        # create-bucket POST across both runs.
        self.assertEqual(
            len(requests_to(transport, "POST", "/d1/database")), 1
        )
        self.assertEqual(
            len(requests_to(transport, "POST", "/r2/buckets")), 1
        )
        # No migration statement is re-executed.
        bodies = "\n".join(query_bodies(transport))
        self.assertEqual(bodies.count("CREATE TABLE source_file"), 1)
        second_run_bodies = query_bodies(transport)[after_first:]
        self.assertNotIn(
            "CREATE TABLE source_file", "\n".join(second_run_bodies)
        )

    def test_partial_account_only_does_missing_work(self):
        transport = setup.DemoTransport(
            databases={"whatwasthatnow-db": "d1-9000"}, buckets=set()
        )
        # Pre-apply the first three migrations to the existing database.
        partial_dir = Path(self.tmpdir.name) / "partial_migrations"
        partial_dir.mkdir()
        first_three = sorted(MIGRATIONS_DIR.glob("*.sql"))[:3]
        for path in first_three:
            (partial_dir / path.name).write_text(path.read_text(), encoding="utf-8")
        connection = transport.connection_for("d1-9000")

        def execute(sql):
            cursor = connection.execute(sql)
            if cursor.description is None:
                return []
            columns = [column[0] for column in cursor.description]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]

        preapplied = setup.MigrationRunner(partial_dir, execute).apply()
        self.assertEqual(len(preapplied), 3)

        code, out, err = run_setup(
            ["--config", str(self.config_path())], transport
        )
        self.assertEqual(code, 0, err)
        self.assertIn("D1 database 'whatwasthatnow-db' already exists", out)
        self.assertNotIn("applied migration 0001_create_source_file.sql", out)
        self.assertNotIn("applied migration 0002_create_page.sql", out)
        self.assertNotIn("applied migration 0003_create_communication.sql", out)
        self.assertIn("applied migration 0004_create_identifier.sql", out)
        self.assertIn("applied migration 0010_create_pipeline_run.sql", out)
        self.assertIn("created R2 bucket 'whatwasthatnow-files'", out)
        # The existing database was reused and only the bucket was created.
        self.assertEqual(
            len(requests_to(transport, "POST", "/d1/database")), 0
        )
        self.assertEqual(
            len(requests_to(transport, "POST", "/r2/buckets")), 1
        )

    def test_dry_run_on_empty_account_makes_no_mutating_request(self):
        transport = setup.DemoTransport()
        code, out, err = run_setup(
            ["--config", str(self.config_path()), "--dry-run"], transport
        )
        self.assertEqual(code, 0, err)
        self.assertIn("would create D1 database 'whatwasthatnow-db'", out)
        self.assertIn("would apply migration 0001_create_source_file.sql", out)
        self.assertIn("would apply migration 0010_create_pipeline_run.sql", out)
        self.assertIn("would create R2 bucket 'whatwasthatnow-files'", out)
        self.assertIn("dry run: no changes made", out)
        mutating = [request for request in transport.requests
                    if request[0] != "GET"]
        self.assertEqual(mutating, [])
        self.assertEqual(transport.databases, {})
        self.assertEqual(transport.buckets, set())

    def test_fake_transport_flag_runs_offline_without_a_token(self):
        config = str(self.config_path())
        code, out, err = run_setup(
            ["--config", config, "--dry-run", "--fake-transport"],
            transport=None,
            environ={},
        )
        self.assertEqual(code, 0, err)
        self.assertIn("would create D1 database 'whatwasthatnow-db'", out)
        self.assertIn("would create R2 bucket 'whatwasthatnow-files'", out)

    def test_fake_transport_applies_without_a_token(self):
        config = str(self.config_path())
        code, out, err = run_setup(
            ["--config", config, "--fake-transport"],
            transport=None,
            environ={},
        )
        self.assertEqual(code, 0, err)
        self.assertIn("setup complete", out)

    def test_fake_transport_accepts_blank_account_id(self):
        config = str(self.config_path(account_id=""))
        code, out, err = run_setup(
            ["--config", config, "--dry-run", "--fake-transport"],
            transport=None,
            environ={},
        )
        self.assertEqual(code, 0, err)
        self.assertIn("would create D1 database 'whatwasthatnow-db'", out)
        self.assertIn("would create R2 bucket 'whatwasthatnow-files'", out)


class FailureTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)

    def config_path(self, **overrides):
        return write_config(self.tmpdir.name, **overrides)

    def test_create_database_failure_names_the_step(self):
        transport = setup.DemoTransport(fail_on={
            "create_database": (
                500,
                json.dumps({
                    "success": False,
                    "errors": [{"code": 1000, "message": "boom"}],
                    "messages": [],
                    "result": None,
                }),
            ),
        })
        code, out, err = run_setup(
            ["--config", str(self.config_path())], transport
        )
        self.assertEqual(code, 1)
        self.assertIn("setup failed at step: create D1 database", err)
        self.assertIn("1000: boom", err)

    def test_apply_migration_failure_names_the_step(self):
        transport = setup.DemoTransport(
            databases={"whatwasthatnow-db": "d1-9000"},
            fail_on={
                "apply_migration": (
                    400,
                    json.dumps({
                        "success": False,
                        "errors": [{"code": 7500, "message": "bad sql"}],
                        "messages": [],
                        "result": None,
                    }),
                ),
            },
        )
        code, out, err = run_setup(
            ["--config", str(self.config_path())], transport
        )
        self.assertEqual(code, 1)
        self.assertIn("setup failed at step: apply migrations", err)
        self.assertIn("7500: bad sql", err)

    def test_create_bucket_failure_names_the_step(self):
        transport = setup.DemoTransport(
            databases={"whatwasthatnow-db": "d1-9000"},
            fail_on={
                "create_bucket": (
                    409,
                    json.dumps({
                        "success": False,
                        "errors": [{"code": 10007, "message": "bucket exists"}],
                        "messages": [],
                        "result": None,
                    }),
                ),
            },
        )
        code, out, err = run_setup(
            ["--config", str(self.config_path())], transport
        )
        self.assertEqual(code, 1)
        self.assertIn("setup failed at step: create R2 bucket", err)
        self.assertIn("10007: bucket exists", err)


class ConfigValidationTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)

    def config_path(self, **overrides):
        return write_config(self.tmpdir.name, **overrides)

    def test_missing_account_id_fails_clearly(self):
        path = self.config_path(account_id=None)
        with self.assertRaises(setup.ConfigError) as ctx:
            setup.load_config(path)
        self.assertIn("missing config field: account_id", str(ctx.exception))

    def test_all_zero_account_id_is_rejected_as_a_placeholder(self):
        path = self.config_path(account_id="0" * 32)
        with self.assertRaises(setup.ConfigError) as ctx:
            setup.load_config(path)
        self.assertIn("all-zero placeholder", str(ctx.exception))

    def test_missing_bucket_name_fails_clearly(self):
        path = self.config_path(r2_bucket_name=None)
        with self.assertRaises(setup.ConfigError) as ctx:
            setup.load_config(path)
        self.assertIn("missing config field: r2_bucket_name", str(ctx.exception))

    def test_missing_credentials_fail_clearly(self):
        path = self.config_path()
        code, out, err = run_setup(
            ["--config", str(path)], transport=setup.DemoTransport(),
            environ={},
        )
        self.assertEqual(code, 1)
        self.assertIn("configuration error: missing credentials", err)
        self.assertIn("CLOUDFLARE_API_TOKEN", err)

    def test_malformed_migrations_dir_fails_clearly(self):
        path = self.config_path(
            migrations_dir=str(Path(self.tmpdir.name) / "does-not-exist")
        )
        with self.assertRaises(setup.ConfigError) as ctx:
            setup.load_config(path)
        self.assertIn("malformed migrations_dir", str(ctx.exception))

    def test_bucket_name_length_boundaries(self):
        for name in ("abc", "a" * 63, "a-b", "0a0"):
            with self.subTest(name=name):
                self.assertEqual(
                    setup.load_config(self.config_path(r2_bucket_name=name))
                    .r2_bucket_name,
                    name,
                )
        for name in (
            "ab",
            "a" * 64,
            "a.",
            ".ab",
            "a.b",
            "-ab",
            "ab-",
            "a_b",
            "Abc",
        ):
            with self.subTest(name=name):
                with self.assertRaises(setup.ConfigError) as ctx:
                    setup.load_config(self.config_path(r2_bucket_name=name))
                self.assertIn("malformed r2_bucket_name", str(ctx.exception))


class PaginationTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)

    def config_path(self, **overrides):
        return write_config(self.tmpdir.name, **overrides)

    def test_database_listing_follows_every_page(self):
        databases = {
            f"unrelated-db-{index:03d}": f"d1-{index:04d}"
            for index in range(120)
        }
        databases[DATABASE_NAME] = "d1-target"
        transport = setup.DemoTransport(
            databases=databases, buckets={BUCKET_NAME}
        )
        code, out, err = run_setup(
            ["--config", str(self.config_path())], transport
        )
        self.assertEqual(code, 0, err)
        self.assertIn("D1 database 'whatwasthatnow-db' already exists", out)
        self.assertEqual(len(requests_to(transport, "GET", "/d1/database")), 2)
        self.assertEqual(len(requests_to(transport, "POST", "/d1/database")), 0)

    def test_bucket_listing_follows_every_page(self):
        buckets = {f"unrelated-bucket-{index:03d}" for index in range(120)}
        buckets.add(BUCKET_NAME)
        transport = setup.DemoTransport(
            databases={DATABASE_NAME: "d1-target"}, buckets=buckets
        )
        code, out, err = run_setup(
            ["--config", str(self.config_path())], transport
        )
        self.assertEqual(code, 0, err)
        self.assertIn("R2 bucket 'whatwasthatnow-files' already exists", out)
        self.assertEqual(len(requests_to(transport, "GET", "/r2/buckets")), 2)
        self.assertEqual(len(requests_to(transport, "POST", "/r2/buckets")), 0)


class SecretSafetyTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)

    def config_path(self, **overrides):
        return write_config(self.tmpdir.name, **overrides)

    def test_error_output_never_contains_the_token(self):
        secret = "sekret-token-abc-1234567890"
        transport = setup.DemoTransport(fail_on={
            "create_database": setup.cloudflare.CloudflareError(
                f"request rejected for token {secret}"
            ),
        })
        code, out, err = run_setup(
            ["--config", str(self.config_path())],
            transport,
            environ={"CLOUDFLARE_API_TOKEN": secret},
        )
        self.assertEqual(code, 1)
        self.assertNotIn(secret, out)
        self.assertNotIn(secret, err)
        self.assertIn("<redacted>", err)

    def test_dry_run_output_never_contains_the_token(self):
        secret = "sekret-token-abc-1234567890"
        code, out, err = run_setup(
            ["--config", str(self.config_path()), "--dry-run"],
            setup.DemoTransport(),
            environ={"CLOUDFLARE_API_TOKEN": secret},
        )
        self.assertEqual(code, 0, err)
        self.assertNotIn(secret, out)
        self.assertNotIn(secret, err)


class MigrationRunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)

    def client_for(self, transport, migrations_dir=MIGRATIONS_DIR):
        config = setup.Config(
            account_id=VALID_ACCOUNT_ID,
            database_name=DATABASE_NAME,
            r2_bucket_name=BUCKET_NAME,
            migrations_dir=migrations_dir,
            api_token_env="CLOUDFLARE_API_TOKEN",
            transport="rest",
        )
        return setup.build_client(config, TOKEN, transport=transport)

    def runner_for(self, client, migrations_dir=MIGRATIONS_DIR):
        return setup.MigrationRunner(
            migrations_dir,
            lambda sql: client.query_d1("d1-9000", sql),
            lambda statements: client.batch_d1("d1-9000", statements),
        )

    def test_files_apply_in_numeric_order_and_are_recorded(self):
        transport = setup.DemoTransport(databases={DATABASE_NAME: "d1-9000"})
        client = self.client_for(transport)
        applied = self.runner_for(client).apply()
        expected = [path.name for path in sorted(MIGRATIONS_DIR.glob("*.sql"))]
        self.assertEqual([path.name for path in applied], expected)
        rows = client.query_d1(
            "d1-9000", "SELECT version FROM schema_migrations ORDER BY version"
        )
        self.assertEqual([row["version"] for row in rows], expected)

    def test_each_migration_is_one_batch_including_its_version_row(self):
        transport = setup.DemoTransport()
        client = self.client_for(transport)
        applied = self.runner_for(client).apply()
        expected = [path.name for path in sorted(MIGRATIONS_DIR.glob("*.sql"))]
        self.assertEqual([path.name for path in applied], expected)
        self.assertEqual(len(batch_sizes(transport)), len(expected))
        for path, size in zip(applied, batch_sizes(transport)):
            statements = setup.split_sql_statements(
                path.read_text(encoding="utf-8")
            )
            self.assertEqual(size, len(statements) + 1)

    def test_failed_batch_records_neither_statements_nor_version(self):
        migrations = Path(self.tmpdir.name) / "migrations"
        migrations.mkdir()
        (migrations / "0001_good.sql").write_text(
            "CREATE TABLE good (id INTEGER);\n", encoding="utf-8"
        )
        (migrations / "0002_bad.sql").write_text(
            "CREATE TABLE should_not_exist (id INTEGER);\n"
            "INSERT INTO no_such_table (id) VALUES (1);\n",
            encoding="utf-8",
        )
        transport = setup.DemoTransport()
        client = self.client_for(transport, migrations)
        with self.assertRaises(setup.cloudflare.CloudflareError):
            self.runner_for(client, migrations).apply()
        connection = transport.connection_for("d1-9000")
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        self.assertIn("good", tables)
        self.assertNotIn("should_not_exist", tables)
        versions = [
            row[0]
            for row in connection.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            )
        ]
        self.assertEqual(versions, ["0001_good.sql"])

    def test_batch_query_returns_rows_like_single_query(self):
        transport = setup.DemoTransport()
        client = self.client_for(transport)
        batch_rows = client.batch_d1(
            "d1-9000", ["CREATE TABLE t (a INTEGER)", "SELECT 1 AS a"]
        )
        self.assertEqual(batch_rows, [{"a": 1}])
        self.assertEqual(
            batch_rows, client.query_d1("d1-9000", "SELECT 1 AS a")
        )

    def test_already_recorded_version_is_skipped(self):
        log = []
        applied_state = {"0001_create_source_file.sql"}

        def execute(sql):
            log.append(sql)
            if sql.strip().startswith("SELECT version FROM schema_migrations"):
                return [{"version": v} for v in sorted(applied_state)]
            return []

        runner = setup.MigrationRunner(MIGRATIONS_DIR, execute)
        applied = runner.apply()
        self.assertNotIn(
            "0001_create_source_file.sql", [path.name for path in applied]
        )
        skipped = setup.split_sql_statements(
            (MIGRATIONS_DIR / "0001_create_source_file.sql").read_text(
                encoding="utf-8"
            )
        )
        for statement in skipped:
            self.assertNotIn(statement, log)


class WranglerTransportTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)

    def config_path(self, **overrides):
        return write_config(self.tmpdir.name, **overrides)

    def run_wrangler(self, fake, argv, environ=None):
        return run_setup(
            argv,
            transport=None,
            environ={} if environ is None else environ,
            wrangler_runner=fake,
        )

    def test_unauthenticated_whoami_failure_stops_with_login_message(self):
        for account_id in (VALID_ACCOUNT_ID, ""):
            with self.subTest(account_id=account_id):
                fake = FakeWranglerCli(
                    setup.DemoTransport(),
                    fail_on={"whoami_json": (1, '{"loggedIn":false}')},
                )
                code, out, err = self.run_wrangler(
                    fake,
                    ["--config", str(self.config_path(account_id=account_id)),
                     "--transport", "wrangler"],
                )
                self.assertEqual(code, 1)
                self.assertIn("setup failed at step: authenticate", err)
                self.assertIn("wrangler login", err)
                self.assertNotIn("setup complete", out)
                # Authentication is checked first; nothing else runs.
                self.assertEqual(fake.calls, [["whoami", "--json"]])

    def test_logged_out_whoami_payload_is_rejected_even_on_exit_zero(self):
        fake = FakeWranglerCli(setup.DemoTransport())

        def runner(argv):
            if argv == ["whoami", "--json"]:
                return setup.CliResult(
                    json.dumps({"loggedIn": False, "accounts": []}), 0, ""
                )
            return fake(argv)

        client = setup.WranglerClient(VALID_ACCOUNT_ID, runner=runner)
        with self.assertRaises(setup.SetupError) as ctx:
            client.authenticate()
        self.assertIn("wrangler login", str(ctx.exception))

    def test_fresh_account_calls_in_order_and_cleans_temp_files(self):
        fake = FakeWranglerCli(setup.DemoTransport())
        created = []
        real_mkstemp = setup.tempfile.mkstemp

        def recording_mkstemp(*args, **kwargs):
            fd, path = real_mkstemp(*args, **kwargs)
            created.append(path)
            return fd, path

        setup.tempfile.mkstemp = recording_mkstemp
        try:
            code, out, err = self.run_wrangler(
                fake,
                ["--config", str(self.config_path()),
                 "--transport", "wrangler"],
            )
        finally:
            setup.tempfile.mkstemp = real_mkstemp
        self.assertEqual(code, 0, err)
        self.assertIn("created D1 database 'whatwasthatnow-db'", out)
        self.assertIn("created R2 bucket 'whatwasthatnow-files'", out)
        self.assertIn("setup complete", out)

        def first_index(predicate):
            return next(i for i, c in enumerate(fake.calls) if predicate(c))

        whoami = first_index(lambda c: c == ["whoami", "--json"])
        list_d1 = first_index(lambda c: c[:2] == ["d1", "list"])
        create_d1 = first_index(lambda c: c[:2] == ["d1", "create"])
        file_execute = first_index(lambda c: "--file" in c)
        info_r2 = first_index(lambda c: c[:3] == ["r2", "bucket", "info"])
        create_r2 = first_index(
            lambda c: c[:3] == ["r2", "bucket", "create"]
        )
        self.assertLess(whoami, list_d1)
        self.assertLess(list_d1, create_d1)
        self.assertLess(create_d1, file_execute)
        self.assertLess(file_execute, info_r2)
        self.assertLess(info_r2, create_r2)
        self.assertEqual(
            sum(1 for c in fake.calls if "--file" in c),
            len(list(MIGRATIONS_DIR.glob("*.sql"))),
        )
        self.assertEqual(
            sum(1 for c in fake.calls if c[:2] == ["d1", "create"]), 1
        )
        self.assertEqual(
            sum(1 for c in fake.calls
                if c[:3] == ["r2", "bucket", "create"]),
            1,
        )
        # Every migration temp file is removed, even on success.
        migration_temps = [
            path for path in created
            if "whatwasthatnow-migration-" in str(path)
        ]
        self.assertGreater(len(migration_temps), 0)
        for path in migration_temps:
            self.assertFalse(Path(path).exists())

    def test_second_run_repeats_no_create_or_migration(self):
        transport = setup.DemoTransport()
        config = str(self.config_path())
        first = FakeWranglerCli(transport)
        code1, _, _ = self.run_wrangler(
            first, ["--config", config, "--transport", "wrangler"]
        )
        self.assertEqual(code1, 0)

        second = FakeWranglerCli(transport)
        code2, out2, err2 = self.run_wrangler(
            second, ["--config", config, "--transport", "wrangler"]
        )
        self.assertEqual(code2, 0, err2)
        self.assertIn("D1 database 'whatwasthatnow-db' already exists", out2)
        self.assertIn("no migrations to apply (10 already applied)", out2)
        self.assertIn("R2 bucket 'whatwasthatnow-files' already exists", out2)
        self.assertIn("setup complete", out2)
        self.assertEqual(
            sum(1 for c in second.calls if c[:2] == ["d1", "create"]), 0
        )
        self.assertEqual(
            sum(1 for c in second.calls
                if c[:3] == ["r2", "bucket", "create"]),
            0,
        )
        self.assertEqual(
            sum(1 for c in second.calls if "--file" in c), 0
        )

    def test_half_provisioned_account_does_only_missing_work(self):
        transport = setup.DemoTransport(
            databases={"whatwasthatnow-db": "d1-9000"}, buckets=set()
        )
        partial_dir = Path(self.tmpdir.name) / "partial_migrations"
        partial_dir.mkdir()
        first_three = sorted(MIGRATIONS_DIR.glob("*.sql"))[:3]
        for path in first_three:
            (partial_dir / path.name).write_text(
                path.read_text(encoding="utf-8"), encoding="utf-8"
            )
        connection = transport.connection_for("d1-9000")

        def execute(sql):
            cursor = connection.execute(sql)
            if cursor.description is None:
                return []
            columns = [column[0] for column in cursor.description]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]

        preapplied = setup.MigrationRunner(partial_dir, execute).apply()
        self.assertEqual(len(preapplied), 3)

        fake = FakeWranglerCli(transport)
        code, out, err = self.run_wrangler(
            fake, ["--config", str(self.config_path()),
                   "--transport", "wrangler"]
        )
        self.assertEqual(code, 0, err)
        self.assertIn("D1 database 'whatwasthatnow-db' already exists", out)
        self.assertNotIn("applied migration 0001_create_source_file.sql", out)
        self.assertIn("applied migration 0004_create_identifier.sql", out)
        self.assertIn("created R2 bucket 'whatwasthatnow-files'", out)
        self.assertEqual(
            sum(1 for c in fake.calls if c[:2] == ["d1", "create"]), 0
        )
        self.assertEqual(
            sum(1 for c in fake.calls
                if c[:3] == ["r2", "bucket", "create"]),
            1,
        )
        self.assertEqual(
            sum(1 for c in fake.calls if "--file" in c),
            len(list(MIGRATIONS_DIR.glob("*.sql"))) - 3,
        )

    def test_list_d1_failure_names_the_step(self):
        fake = FakeWranglerCli(
            setup.DemoTransport(), fail_on={"list_d1": (1, "listing boom")}
        )
        code, out, err = self.run_wrangler(
            fake, ["--config", str(self.config_path()),
                   "--transport", "wrangler"]
        )
        self.assertEqual(code, 1)
        self.assertIn("setup failed at step: list D1 databases", err)
        self.assertIn("listing boom", err)
        self.assertNotIn("setup complete", out)

    def test_create_d1_failure_names_the_step(self):
        fake = FakeWranglerCli(
            setup.DemoTransport(), fail_on={"create_d1": (1, "create boom")}
        )
        code, out, err = self.run_wrangler(
            fake, ["--config", str(self.config_path()),
                   "--transport", "wrangler"]
        )
        self.assertEqual(code, 1)
        self.assertIn("setup failed at step: create D1 database", err)
        self.assertIn("create boom", err)
        self.assertNotIn("setup complete", out)
        self.assertEqual(
            sum(1 for c in fake.calls if c[:2] == ["d1", "execute"]), 0
        )

    def test_execute_failure_names_the_step(self):
        fake = FakeWranglerCli(
            setup.DemoTransport(), fail_on={"execute": (1, "execute boom")}
        )
        code, out, err = self.run_wrangler(
            fake, ["--config", str(self.config_path()),
                   "--transport", "wrangler"]
        )
        self.assertEqual(code, 1)
        self.assertIn("setup failed at step: apply migrations", err)
        self.assertIn("execute boom", err)
        self.assertNotIn("setup complete", out)

    def test_check_r2_failure_names_the_step(self):
        fake = FakeWranglerCli(
            setup.DemoTransport(), fail_on={"info_r2": (1, "r2 info boom")}
        )
        code, out, err = self.run_wrangler(
            fake, ["--config", str(self.config_path()),
                   "--transport", "wrangler"]
        )
        self.assertEqual(code, 1)
        self.assertIn("setup failed at step: check R2 bucket", err)
        self.assertIn("r2 info boom", err)
        self.assertNotIn("setup complete", out)

    def test_bucket_info_probe_finds_existing_bucket(self):
        buckets = {f"unrelated-bucket-{index:03d}" for index in range(120)}
        buckets.add(BUCKET_NAME)
        transport = setup.DemoTransport(
            databases={DATABASE_NAME: "d1-target"}, buckets=buckets
        )
        fake = FakeWranglerCli(transport)
        code, out, err = self.run_wrangler(
            fake, ["--config", str(self.config_path()),
                   "--transport", "wrangler"]
        )
        self.assertEqual(code, 0, err)
        self.assertIn("R2 bucket 'whatwasthatnow-files' already exists", out)
        self.assertEqual(
            sum(1 for c in fake.calls
                if c[:3] == ["r2", "bucket", "create"]),
            0,
        )
        self.assertIn(
            ["r2", "bucket", "info", BUCKET_NAME, "--json"], fake.calls
        )

    def test_json_error_stdout_is_reported_as_failure_detail(self):
        transport = setup.DemoTransport(
            databases={DATABASE_NAME: "d1-9000"}
        )
        fake = FakeWranglerCli(transport)

        def runner(argv):
            if argv[:2] == ["d1", "execute"]:
                return setup.CliResult(
                    json.dumps({"error": {
                        "text": "D1_ERROR: table source_file already exists"
                    }}),
                    1,
                    "",
                )
            return fake(argv)

        code, out, err = self.run_wrangler(
            runner, ["--config", str(self.config_path()),
                     "--transport", "wrangler"]
        )
        self.assertEqual(code, 1)
        self.assertIn("setup failed at step: apply migrations", err)
        self.assertIn("D1_ERROR: table source_file already exists", err)
        self.assertNotIn("exit code 1", err)
        self.assertNotIn("setup complete", out)

    def test_unparseable_execute_json_fails_named_step(self):
        transport = setup.DemoTransport(
            databases={DATABASE_NAME: "d1-9000"}
        )
        fake = FakeWranglerCli(transport)

        def runner(argv):
            if argv[:2] == ["d1", "execute"] and "--command" in argv:
                return setup.CliResult("not json", 0, "")
            return fake(argv)

        code, out, err = self.run_wrangler(
            runner, ["--config", str(self.config_path()),
                     "--transport", "wrangler"]
        )
        self.assertEqual(code, 1)
        self.assertIn("setup failed at step: apply migrations", err)
        self.assertIn("could not parse 'wrangler d1 execute --json'", err)
        self.assertNotIn("setup complete", out)
        self.assertEqual(
            sum(1 for c in fake.calls if "--file" in c), 0
        )

    def test_create_r2_failure_names_the_step(self):
        fake = FakeWranglerCli(
            setup.DemoTransport(),
            fail_on={"create_r2": (1, "r2 create boom")},
        )
        code, out, err = self.run_wrangler(
            fake, ["--config", str(self.config_path()),
                   "--transport", "wrangler"]
        )
        self.assertEqual(code, 1)
        self.assertIn("setup failed at step: create R2 bucket", err)
        self.assertIn("r2 create boom", err)
        self.assertNotIn("setup complete", out)

    def test_dry_run_issues_no_mutating_command(self):
        fake = FakeWranglerCli(setup.DemoTransport())
        code, out, err = self.run_wrangler(
            fake,
            ["--config", str(self.config_path()), "--dry-run",
             "--transport", "wrangler"],
        )
        self.assertEqual(code, 0, err)
        self.assertIn("would create D1 database 'whatwasthatnow-db'", out)
        self.assertIn("would create R2 bucket 'whatwasthatnow-files'", out)
        self.assertIn("dry run: no changes made", out)
        mutating = [
            c for c in fake.calls
            if c[:2] == ["d1", "create"]
            or c[:3] == ["r2", "bucket", "create"]
            or "--file" in c
        ]
        self.assertEqual(mutating, [])

    def test_rest_and_wrangler_report_identical_outcomes(self):
        config = str(self.config_path())

        rest_transport = setup.DemoTransport()
        code1, out1, err1 = run_setup(
            ["--config", config], transport=rest_transport
        )

        wrangler_fake = FakeWranglerCli(setup.DemoTransport())
        code2, out2, err2 = self.run_wrangler(
            wrangler_fake,
            ["--config", config, "--transport", "wrangler"],
        )
        self.assertEqual(code1, 0, err1)
        self.assertEqual(code2, 0, err2)
        self.assertEqual(out1, out2)

    def test_blank_account_id_derives_from_whoami(self):
        fake = FakeWranglerCli(setup.DemoTransport(), account_id="a" * 32)
        code, out, err = self.run_wrangler(
            fake,
            ["--config", str(self.config_path(account_id="")),
             "--transport", "wrangler"],
        )
        self.assertEqual(code, 0, err)
        self.assertIn("setup complete", out)
        self.assertIn(["whoami", "--json"], fake.calls)

    def test_configured_account_id_wins_when_whoami_lists_it(self):
        fake = FakeWranglerCli(
            setup.DemoTransport(), account_id=VALID_ACCOUNT_ID
        )
        client = setup.WranglerClient(VALID_ACCOUNT_ID, runner=fake)
        client.authenticate()
        self.assertEqual(client.account_id, VALID_ACCOUNT_ID)
        self.assertIn(["whoami", "--json"], fake.calls)

    def test_configured_uppercase_account_id_matches_case_insensitively(self):
        fake = FakeWranglerCli(
            setup.DemoTransport(), account_id=VALID_ACCOUNT_ID
        )
        client = setup.WranglerClient(
            VALID_ACCOUNT_ID.upper(), runner=fake
        )
        client.authenticate()
        self.assertEqual(client.account_id, VALID_ACCOUNT_ID)

    def test_configured_account_id_not_reported_by_whoami_fails(self):
        logged_in_id = "a" * 32
        fake = FakeWranglerCli(
            setup.DemoTransport(), account_id=logged_in_id
        )
        client = setup.WranglerClient(VALID_ACCOUNT_ID, runner=fake)
        with self.assertRaises(setup.SetupError) as ctx:
            client.authenticate()
        message = str(ctx.exception)
        self.assertIn(VALID_ACCOUNT_ID, message)
        self.assertIn(logged_in_id, message)

    def test_multiple_accounts_requires_config_account_id(self):
        fake = FakeWranglerCli(
            setup.DemoTransport(),
            accounts=[
                {"name": "One", "id": "1" * 32},
                {"name": "Two", "id": "2" * 32},
            ],
        )
        client = setup.WranglerClient("", runner=fake)
        with self.assertRaises(setup.SetupError) as ctx:
            client.authenticate()
        self.assertIn("more than one account", str(ctx.exception))

    def test_default_runner_strips_cloudflare_credentials_from_child_env(self):
        client = setup.WranglerClient(VALID_ACCOUNT_ID)
        captured = {}

        class Completed:
            stdout = "[]"
            stderr = ""
            returncode = 0

        def fake_run(argv, **kwargs):
            captured["argv"] = argv
            captured["env"] = kwargs["env"]
            return Completed()

        scrubbed = {
            "CLOUDFLARE_API_TOKEN": "stale-token",
            "CLOUDFLARE_API_KEY": "stale-key",
            "CLOUDFLARE_API_USER_SERVICE_KEY": "stale-service-key",
            "CLOUDFLARE_EMAIL": "owner@example.com",
            "CLOUDFLARE_ACCOUNT_ID": "f" * 32,
        }
        err = StringIO()
        with mock.patch.dict(setup.os.environ, scrubbed):
            with mock.patch.object(setup.subprocess, "run", fake_run):
                with contextlib.redirect_stderr(err):
                    self.assertEqual(client.list_d1_databases(), [])

        child_env = captured["env"]
        for name in scrubbed:
            if name != "CLOUDFLARE_ACCOUNT_ID":
                self.assertNotIn(name, child_env)
        self.assertEqual(child_env["CLOUDFLARE_ACCOUNT_ID"], VALID_ACCOUNT_ID)
        for name in scrubbed:
            self.assertIn(name, err.getvalue())

    def test_whoami_without_accounts_asks_for_login(self):
        fake = FakeWranglerCli(setup.DemoTransport(), accounts=[])
        client = setup.WranglerClient("", runner=fake)
        with self.assertRaises(setup.SetupError) as ctx:
            client.authenticate()
        self.assertIn("wrangler login", str(ctx.exception))

    def test_config_transport_wrangler_is_used_without_flag(self):
        fake = FakeWranglerCli(setup.DemoTransport())
        path = self.config_path()
        path.write_text(
            path.read_text(encoding="utf-8") + "transport = wrangler\n",
            encoding="utf-8",
        )
        code, out, err = self.run_wrangler(fake, ["--config", str(path)])
        self.assertEqual(code, 0, err)
        self.assertIn("setup complete", out)

    def test_transport_flag_overrides_config(self):
        path = self.config_path()
        path.write_text(
            path.read_text(encoding="utf-8") + "transport = wrangler\n",
            encoding="utf-8",
        )
        code, out, err = run_setup(
            ["--config", str(path), "--transport", "rest"],
            transport=setup.DemoTransport(),
            environ={},
        )
        self.assertEqual(code, 1)
        self.assertIn("missing credentials", err)

    def test_malformed_transport_fails_clearly(self):
        path = self.config_path()
        path.write_text(
            path.read_text(encoding="utf-8") + "transport = spaceship\n",
            encoding="utf-8",
        )
        with self.assertRaises(setup.ConfigError) as ctx:
            setup.load_config(path)
        self.assertIn("malformed transport", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
