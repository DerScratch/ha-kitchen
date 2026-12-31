"""SQLite storage. The file lives in /data, which Home Assistant backs up."""

import secrets
import sqlite3
import threading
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
    (
        "DROP TABLE note",
        "CREATE TABLE setting (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
        """CREATE TABLE stockroom (
            id INTEGER PRIMARY KEY,
            key TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL
        )""",
        """INSERT INTO stockroom (key, name)
            VALUES ('fridge', 'Fridge'), ('freezer', 'Freezer'), ('pantry', 'Pantry')""",
        # A key is the name in the form used to compare names. See catalog.name_key.
        """CREATE TABLE item (
            id INTEGER PRIMARY KEY,
            key TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            stockroom_id INTEGER NOT NULL REFERENCES stockroom,
            tracking TEXT NOT NULL CHECK (tracking IN ('staple', 'measured', 'estimate')),
            unit TEXT NOT NULL,
            min_amount REAL NOT NULL,
            rebuy_amount REAL NOT NULL,
            track_expiry INTEGER NOT NULL
        )""",
        """CREATE TABLE item_alias (
            key TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            item_id INTEGER NOT NULL REFERENCES item ON DELETE CASCADE
        )""",
        """CREATE TABLE item_tag (
            item_id INTEGER NOT NULL REFERENCES item ON DELETE CASCADE,
            tag TEXT NOT NULL,
            PRIMARY KEY (item_id, tag)
        )""",
        # 1 unit = amount other_unit
        """CREATE TABLE item_conversion (
            item_id INTEGER NOT NULL REFERENCES item ON DELETE CASCADE,
            unit TEXT NOT NULL,
            amount REAL NOT NULL CHECK (amount > 0),
            other_unit TEXT NOT NULL,
            PRIMARY KEY (item_id, unit, other_unit)
        )""",
        # Estimated items have a level, all others an amount in the item's unit.
        """CREATE TABLE stock (
            id INTEGER PRIMARY KEY,
            item_id INTEGER NOT NULL REFERENCES item ON DELETE CASCADE,
            stockroom_id INTEGER NOT NULL REFERENCES stockroom,
            amount REAL CHECK (amount > 0),
            level TEXT CHECK (level IN ('plenty', 'low', 'empty')),
            expires_on TEXT,
            opened_on TEXT,
            CHECK ((amount IS NULL) <> (level IS NULL))
        )""",
        "CREATE INDEX stock_item ON stock (item_id)",
        """CREATE TABLE recipe (
            id INTEGER PRIMARY KEY,
            key TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            category TEXT NOT NULL,
            servings REAL NOT NULL CHECK (servings > 0),
            source TEXT NOT NULL
        )""",
        """CREATE TABLE recipe_tag (
            recipe_id INTEGER NOT NULL REFERENCES recipe ON DELETE CASCADE,
            tag TEXT NOT NULL,
            PRIMARY KEY (recipe_id, tag)
        )""",
        """CREATE TABLE recipe_ingredient (
            recipe_id INTEGER NOT NULL REFERENCES recipe ON DELETE CASCADE,
            position INTEGER NOT NULL,
            item_id INTEGER NOT NULL REFERENCES item,
            amount REAL,
            unit TEXT,
            note TEXT NOT NULL,
            optional INTEGER NOT NULL,
            PRIMARY KEY (recipe_id, position)
        )""",
        "CREATE INDEX recipe_ingredient_item ON recipe_ingredient (item_id)",
        """CREATE TABLE recipe_step (
            recipe_id INTEGER NOT NULL REFERENCES recipe ON DELETE CASCADE,
            position INTEGER NOT NULL,
            text TEXT NOT NULL,
            timer_minutes REAL,
            PRIMARY KEY (recipe_id, position)
        )""",
    ),
    (
        # Existing staples keep counting unopened packages only.
        "ALTER TABLE item ADD COLUMN track_opened INTEGER NOT NULL DEFAULT 0",
        # The amount of an opened package is the part of it that is left.
        "ALTER TABLE stock ADD COLUMN opened INTEGER NOT NULL DEFAULT 0",
    ),
    (
        # The amount is a total that the picked options share.
        """CREATE TABLE recipe_choice (
            recipe_id INTEGER NOT NULL REFERENCES recipe ON DELETE CASCADE,
            position INTEGER NOT NULL,
            name TEXT NOT NULL,
            pick TEXT NOT NULL CHECK (pick IN ('one', 'any')),
            optional INTEGER NOT NULL,
            amount REAL,
            unit TEXT,
            PRIMARY KEY (recipe_id, position)
        )""",
        # The position of the choice, or NULL if the recipe always uses the ingredient.
        "ALTER TABLE recipe_ingredient ADD COLUMN choice INTEGER",
        "ALTER TABLE recipe_ingredient ADD COLUMN option TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE recipe_step ADD COLUMN option TEXT NOT NULL DEFAULT ''",
    ),
    (
        # Without servings, the meal follows the recipe. Picks are JSON, by name of the choice.
        """CREATE TABLE planned_meal (
            id INTEGER PRIMARY KEY,
            recipe_id INTEGER NOT NULL REFERENCES recipe ON DELETE CASCADE,
            servings REAL CHECK (servings > 0),
            picks TEXT NOT NULL,
            planned_at TEXT NOT NULL,
            cooked_at TEXT
        )""",
        "CREATE INDEX planned_meal_recipe ON planned_meal (recipe_id)",
    ),
    (
        # Entries of a to-do list that are dealt with, but that may still be on the list.
        """CREATE TABLE put_away_entry (
            list TEXT NOT NULL,
            uid TEXT NOT NULL,
            PRIMARY KEY (list, uid)
        )""",
    ),
    (
        # Whether somebody has said where the item belongs. Otherwise its stockroom is a guess.
        "ALTER TABLE item ADD COLUMN has_stockroom INTEGER NOT NULL DEFAULT 1",
    ),
    (
        "ALTER TABLE stock ADD COLUMN cooked_on TEXT",
        # The item that cooked servings of the recipe are stored as.
        """ALTER TABLE recipe ADD COLUMN cooked_item_id INTEGER
            REFERENCES item ON DELETE SET NULL""",
    ),
    (
        # In the fridge, without what is cooked fresh for it
        "ALTER TABLE recipe ADD COLUMN keeps_days INTEGER CHECK (keeps_days > 0)",
    ),
]


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class DatabaseTooNewError(RuntimeError):
    """The database was written by a newer app version."""


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Open a connection whose changes are saved together, or not at all.

        Only one is open at a time, so a change never works with outdated data.
        """
        with self._lock:
            connection = sqlite3.connect(self.path, autocommit=True)
            try:
                connection.row_factory = sqlite3.Row
                # This has no effect inside a transaction, so it comes first.
                connection.execute("PRAGMA foreign_keys = ON")
                connection.autocommit = False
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

    def shopping_list(self) -> str | None:
        """Return the to-do list in Home Assistant that was chosen for shopping."""
        with self.connect() as connection:
            row = connection.execute("SELECT value FROM setting WHERE key = 'shopping_list'")
            found = row.fetchone()
            return found and found["value"]

    def set_shopping_list(self, entity_id: str) -> None:
        with self.connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO setting VALUES ('shopping_list', ?)", (entity_id,)
            )

    def access_key(self) -> str:
        """Return the key for the MCP server. It is created on first use."""
        with self.connect() as connection:
            row = connection.execute("SELECT value FROM setting WHERE key = 'access_key'")
            if found := row.fetchone():
                return found["value"]
            key = secrets.token_urlsafe(32)
            connection.execute("INSERT INTO setting VALUES ('access_key', ?)", (key,))
            return key
