"""Cooked servings that go into the stock, as an item that belongs to the recipe."""

from datetime import date, timedelta
from sqlite3 import Connection

from . import catalog, stock
from .catalog import MAX_NAME_LENGTH, MEASURED, Item
from .errors import KitchenError
from .recipes import Recipe
from .units import SERVINGS

TAG = "cooked"
# For a recipe that has the name of something you can also buy, such as BBQ sauce.
SUFFIX = " (cooked)"


def find_item(db: Connection, recipe: Recipe) -> Item | None:
    """Return the item that servings of this recipe were stored as before."""
    row = db.execute("SELECT cooked_item_id FROM recipe WHERE id = ?", (recipe.id,)).fetchone()
    if row and row["cooked_item_id"]:
        return catalog.get_item(db, row["cooked_item_id"])
    return None


def store(
    db: Connection,
    recipe: Recipe,
    servings: float,
    stockroom: str | None = None,
    cooked_on: str | None = None,
    expires_on: str | None = None,
) -> Item:
    """Put servings into the stock. Without a day, they were cooked today."""
    item = find_item(db, recipe) or _create_item(db, recipe, stockroom)
    cooked_on = cooked_on or date.today().isoformat()
    stock.add(db, item, servings, SERVINGS, stockroom, expires_on, cooked_on)
    return item


def fridge(db: Connection) -> str:
    """Return the stockroom that the days a recipe keeps are for: the first one."""
    return catalog.stockrooms(db)[0]["name"]


def usual_stockroom(db: Connection, item: Item | None) -> str:
    """Return where servings go if nobody says it."""
    return item.stockroom if item else fridge(db)


def expiry(
    db: Connection, recipe: Recipe, stockroom: str | None = None, cooked_on: str | None = None
) -> str | None:
    """Return until when servings last, if the recipe says it. In a freezer, nobody knows."""
    room = stockroom or usual_stockroom(db, find_item(db, recipe))
    if not recipe.keeps_days or catalog.name_key(room) != catalog.name_key(fridge(db)):
        return None
    day = date.fromisoformat(stock.parse_date(cooked_on) or date.today().isoformat())
    return (day + timedelta(days=recipe.keeps_days)).isoformat()


def _create_item(db: Connection, recipe: Recipe, stockroom: str | None) -> Item:
    for name in (recipe.title, recipe.title[: MAX_NAME_LENGTH - len(SUFFIX)] + SUFFIX):
        item_id = catalog.find_item_id(db, name)
        if item_id is None:
            room = stockroom or usual_stockroom(db, None)
            new = Item(name, room, unit=SERVINGS, tags=[TAG], track_expiry=True)
            item_id = catalog.save_item(db, new)
        item = catalog.get_item(db, item_id)
        # It can be left from a recipe that was deleted.
        if item.tracking == MEASURED and item.unit == SERVINGS:
            db.execute("UPDATE recipe SET cooked_item_id = ? WHERE id = ?", (item.id, recipe.id))
            return item
    raise KitchenError(f"There already are other items with the name '{recipe.title}'.")
