import pytest

from kitchen.catalog import Item, item_by_name, save_item
from kitchen.database import Database
from kitchen.units import Conversion


@pytest.fixture
def database(tmp_path):
    database = Database(tmp_path / "kitchen.db")
    database.migrate()
    return database


@pytest.fixture
def db(database):
    """An open connection to a kitchen with some items."""
    with database.connect() as connection:
        for item in [
            Item("Onion", "Pantry", aliases=["Zwiebel"], conversions=[Conversion("pcs", 150, "g")]),
            Item("Milk", "Fridge", "staple", "carton", min_amount=2, track_opened=False),
            Item("Minced meat", "Fridge", unit="g", track_expiry=True),
            Item("Rice", "Pantry", "estimate"),
            Item("Pasta", "Pantry", "staple", "pack", conversions=[Conversion("pack", 500, "g")]),
            Item("Oil", "Pantry", "staple", "bottle"),
        ]:
            save_item(connection, item)
        yield connection


@pytest.fixture
def item(db):
    return lambda name: item_by_name(db, name)
