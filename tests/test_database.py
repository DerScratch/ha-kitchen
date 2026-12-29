import sqlite3

import pytest

from kitchen import database as database_module
from kitchen.database import Database, DatabaseTooNewError


@pytest.fixture
def database(tmp_path):
    database = Database(tmp_path / "kitchen.db")
    database.migrate()
    return database


def test_data_survives_an_update(database):
    database.record_version("0.1.0")
    database.save_note("Buy onions")

    updated = Database(database.path)
    updated.migrate()
    updated.record_version("0.2.0")

    assert updated.note() == "Buy onions"
    assert [row["version"] for row in updated.version_history()] == ["0.2.0", "0.1.0"]


def test_restart_does_not_repeat_the_version(database):
    database.record_version("0.1.0")
    database.record_version("0.1.0")
    assert len(database.version_history()) == 1


def test_failed_migration_changes_nothing(database, monkeypatch):
    database.save_note("Keep me")
    broken = [*database_module.MIGRATIONS, ("DROP TABLE note", "NOT SQL")]
    monkeypatch.setattr(database_module, "MIGRATIONS", broken)

    with pytest.raises(sqlite3.OperationalError):
        database.migrate()

    assert database.note() == "Keep me"
    with database.connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == len(broken) - 1


def test_refuses_a_database_from_a_newer_version(database):
    with database.connect() as connection:
        connection.execute("PRAGMA user_version = 999")
    with pytest.raises(DatabaseTooNewError):
        database.migrate()
