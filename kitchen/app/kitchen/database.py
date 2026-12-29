"""SQLite storage. The file lives in /data, which Home Assistant backs up."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

# Each entry upgrades the schema by one version. Only ever append: released
# entries have already run on real databases.
MIGRATIONS: list[tuple[str, ...]] = [
    (
        "CREATE TABLE version_history (version TEXT PRIMARY KEY, first_started_at TEXT NOT NULL)",
        "CREATE TABLE note (id INTEGER PRIMARY KEY CHECK (id = 1), text TEXT NOT NULL)",
    ),
    ("ALTER TABLE note ADD COLUMN saved_at TEXT",),
]


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class DatabaseTooNewError(RuntimeError):
    """The database was written by a newer app version."""


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Open a connection whose changes are saved together, or not at all."""
        connection = sqlite3.connect(self.path, autocommit=False)
        try:
            connection.row_factory = sqlite3.Row
            with connection:
                yield connection
        finally:
            connection.close()

    def migrate(self) -> None:
        with self.connect() as connection:
            current = connection.execute("PRAGMA user_version").fetchone()[0]
            if current > len(MIGRATIONS):
                raise DatabaseTooNewError(
                    f"The database has schema version {current}, but this app only knows "
                    f"{len(MIGRATIONS)}. Install the newer app version, or restore a backup."
                )
            for statements in MIGRATIONS[current:]:
                for statement in statements:
                    connection.execute(statement)
            connection.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")

    def record_version(self, version: str) -> None:
        with self.connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO version_history VALUES (?, ?)",
                (version, now()),
            )

    def version_history(self) -> list[sqlite3.Row]:
        with self.connect() as connection:
            return connection.execute(
                "SELECT version, first_started_at FROM version_history ORDER BY rowid DESC"
            ).fetchall()

    def note(self) -> sqlite3.Row | None:
        """Return the note. Its saved_at is empty if it was last saved before 0.1.1."""
        with self.connect() as connection:
            return connection.execute("SELECT text, saved_at FROM note").fetchone()

    def save_note(self, text: str) -> None:
        with self.connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO note (id, text, saved_at) VALUES (1, ?, ?)", (text, now())
            )
