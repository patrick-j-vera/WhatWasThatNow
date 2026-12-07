"""Tests for the P2-T2 setup script.

Every test builds its own fake Cloudflare account state and drives the real
``CloudflareClient`` and setup orchestration through the offline
``DemoTransport`` from ``scripts/setup.py``. No test opens a network
connection, and each test's fake state is independent, so the tests are
isolated and order-free.
"""

import importlib.util
import json
import tempfile
import unittest
from io import StringIO
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = REPO_ROOT / "db" / "migrations"

_SPEC = importlib.util.spec_from_file_location(
    "setup", REPO_ROOT / "scripts" / "setup.py"
)
setup = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(setup)

VALID_ACCOUNT_ID = "0" * 32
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


def run_setup(argv, transport=None, environ=None, token=TOKEN):
    """Run setup.main with captured output; return (exit_code, stdout, stderr)."""
    env = dict(environ) if environ is not None else {"CLOUDFLARE_API_TOKEN": token}
    out, err = StringIO(), StringIO()
    code = setup.main(
        argv, transport=transport, environ=env, stdout=out, stderr=err
    )
    return code, out.getvalue(), err.getvalue()


def query_bodies(transport):
    """Return the SQL string of every D1 query request, in order."""
    return [
        json.loads(body or "{}").get("sql", "")
        for method, path, body in transport.requests
        if method == "POST" and path.endswith("/query")
    ]


def requests_to(transport, method, suffix):
    return [
        (m, p, b) for m, p, b in transport.requests
        if m == method and p.endswith(suffix)
    ]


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
        after_first = len(transport.requests)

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

    def test_fake_transport_flag_runs_offline(self):
        config = str(self.config_path())
        code, out, err = run_setup(
            ["--config", config, "--dry-run", "--fake-transport"],
            transport=None,
        )
        self.assertEqual(code, 0, err)
        self.assertIn("would create D1 database 'whatwasthatnow-db'", out)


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
    def test_files_apply_in_numeric_order(self):
        log = []

        def execute(sql):
            log.append(sql)
            return []

        runner = setup.MigrationRunner(MIGRATIONS_DIR, execute)
        applied = runner.apply()
        expected = [path.name for path in sorted(MIGRATIONS_DIR.glob("*.sql"))]
        self.assertEqual([path.name for path in applied], expected)
        recorded = [
            sql.split("('", 1)[1].rsplit("')", 1)[0]
            for sql in log
            if sql.startswith("INSERT INTO schema_migrations")
        ]
        self.assertEqual(recorded, expected)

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


if __name__ == "__main__":
    unittest.main()
