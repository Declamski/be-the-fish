import uuid

import pymssql
import pytest
from conftest import TEST_DATABASE_URL

import db
import migrate


def test_migration_files_are_sorted():
    files = migrate.list_migration_files()
    assert files[0] == "001_init.sql"
    assert files == sorted(files)


def test_startup_recorded_every_migration(conn):
    # The app fixture already started the service once, which applied the migrations.
    assert migrate.list_applied_migrations(conn) == migrate.list_migration_files()


def test_second_run_applies_nothing(conn):
    assert migrate.apply_migrations(conn) == []


def test_health_check_row_exists(conn):
    row = db.query_one(conn, "SELECT id FROM health_check WHERE id = 1")
    assert row is not None


# --- 002_add_dive_number on a database that already holds dives ---

@pytest.fixture
def database_at_001(app, monkeypatch):
    """A separate, empty scratch database with only 001_init.sql applied, like the Azure
    database before 002 was deployed. It is thrown away after the test."""
    args = db.parse_database_url(TEST_DATABASE_URL)
    name = args["database"] + "_m002_" + uuid.uuid4().hex[:8]
    master = pymssql.connect(**{**args, "database": "master"}, autocommit=True)
    master.cursor().execute("EXEC('CREATE DATABASE ' + %s)", (name,))

    conn = db.get_connection(TEST_DATABASE_URL.rsplit("/", 1)[0] + "/" + name)
    monkeypatch.setattr(migrate, "list_migration_files", lambda: ["001_init.sql"])
    migrate.apply_migrations(conn)
    monkeypatch.undo()
    yield conn

    conn.close()
    # Test-only cleanup of the scratch database created above; the app never drops anything.
    master.cursor().execute("EXEC('DROP DATABASE ' + %s)", (name,))
    master.close()


def insert_old_dive(conn, user_id, started_at):
    """A dive row as 001 stored it, without dive_number."""
    return db.insert(
        conn,
        "INSERT INTO dives (user_id, started_at, discipline, max_depth_m, duration_s) "
        "OUTPUT INSERTED.id VALUES (%s, %s, 'scuba', 10, 600)",
        (user_id, started_at),
    )


def test_002_numbers_existing_dives_and_keeps_every_row(database_at_001):
    conn = database_at_001
    # Logged out of date order on purpose: numbers follow started_at, not the id.
    second = insert_old_dive(conn, 1, "2026-02-01T10:00:00")
    first = insert_old_dive(conn, 1, "2026-01-01T10:00:00")
    other_user = insert_old_dive(conn, 2, "2026-03-01T10:00:00")

    assert migrate.apply_migrations(conn) == ["002_add_dive_number.sql"]

    rows = db.query_all(conn, "SELECT id, user_id, started_at, dive_number FROM dives")
    numbers = {row["id"]: row["dive_number"] for row in rows}
    assert len(rows) == 3
    assert numbers == {first: 1, second: 2, other_user: 1}
    # The old columns are untouched.
    assert db.query_one(conn, "SELECT started_at FROM dives WHERE id = %s",
                        (first,))["started_at"] == "2026-01-01T10:00:00"
