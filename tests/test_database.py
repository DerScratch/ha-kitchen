import sqlite3

import pytest

from kitchen import database as database_module
from kitchen.catalog import stockrooms
from kitchen.database import Database, DatabaseTooNewError


def test_data_survives_an_update(database):
    database.record_version("0.1.0")
    key = database.access_key()

    updated = Database(database.path)
    updated.migrate()
    updated.record_version("0.2.0")

    assert updated.access_key() == key
    assert [row["version"] for row in updated.version_history()] == ["0.2.0", "0.1.0"]


@pytest.mark.parametrize("released", [1, 2, 3, 4, 5, 6, 7, 8, 9])
def test_upgrades_released_databases(tmp_path, monkeypatch, released):
    database = Database(tmp_path / "kitchen.db")
    with monkeypatch.context() as patch:
        patch.setattr(database_module, "MIGRATIONS", database_module.MIGRATIONS[:released])
        database.migrate()
        database.record_version("0.1.0")

    database.migrate()
    assert len(database.version_history()) == 1
    with database.connect() as db:
        assert [room["name"] for room in stockrooms(db)] == ["Fridge", "Freezer", "Pantry"]


def test_restart_does_not_repeat_the_version(database):
    database.record_version("0.1.0")
    database.record_version("0.1.0")
    assert len(database.version_history()) == 1


def test_failed_migration_changes_nothing(database, monkeypatch):
    key = database.access_key()
    broken = [*database_module.MIGRATIONS, ("DROP TABLE setting", "NOT SQL")]
    monkeypatch.setattr(database_module, "MIGRATIONS", broken)

    with pytest.raises(sqlite3.OperationalError):
        database.migrate()

    assert database.access_key() == key
    with database.connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == len(broken) - 1


def test_refuses_a_database_from_a_newer_version(database):
    with database.connect() as connection:
        connection.execute("PRAGMA user_version = 999")
    with pytest.raises(DatabaseTooNewError):
        database.migrate()
