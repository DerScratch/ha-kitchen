"""The catalog of items that recipes use and that can be bought, and the stockrooms."""

import difflib
import math
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from sqlite3 import Connection

from .errors import KitchenError, NotFoundError
from .units import (
    STANDARD_UNITS,
    Conversion,
    check_amount,
    conversion_factor,
    normalize_unit,
)

STAPLE = "staple"
MEASURED = "measured"
ESTIMATE = "estimate"
TRACKING_MODES = (STAPLE, MEASURED, ESTIMATE)

# The Stock page groups items by these tags, in this order. An item with several of them is
# in the first group.
CATEGORIES = {
    "cooked": "Cooked",
    "vegetable": "Vegetables",
    "fruit": "Fruit",
    "meat": "Meat",
    "fish": "Fish",
    "egg": "Eggs",
    "cheese": "Cheese",
    "dairy": "Dairy",
    "bread": "Bread & wraps",
    "pasta": "Pasta",
    "rice": "Rice",
    "grain": "Grains",
    "legume": "Beans & lentils",
    "canned": "Cans & jars",
    "ready meal": "Ready meals",
    "breakfast": "Breakfast",
    "spread": "Spreads & syrups",
    "baking": "Baking",
    "oil": "Oil & vinegar",
    "vinegar": "Oil & vinegar",
    "sauce": "Sauces",
    "spice": "Spices & seasoning",
    "snack": "Snacks & sweets",
    "drink": "Drinks",
    "alcohol": "Wine, beer & spirits",
    "pet food": "Pet food",
}
NO_CATEGORY = "Other"

MAX_NAME_LENGTH = 100

# Packages this close to a whole number are whole. The rest comes from converting units.
WHOLE_TOLERANCE = 0.005


@dataclass
class Item:
    name: str
    stockroom: str
    tracking: str = MEASURED
    unit: str = "pcs"
    tags: list[str] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)
    # Only staples use these two: buy rebuy_amount once fewer than min_amount are left.
    min_amount: float = 1
    rebuy_amount: float = 1
    # Only staples: keep an opened package in stock, with how much is left of it.
    track_opened: bool = True
    track_expiry: bool = False
    conversions: list[Conversion] = field(default_factory=list)
    id: int | None = None
    # False if nobody has said yet where it belongs. The stockroom is a guess then.
    has_stockroom: bool = True

    @property
    def has_opened(self) -> bool:
        """Whether stock is split into closed packages and an opened one."""
        return self.tracking == STAPLE and self.track_opened


def clean_name(text: str, what: str = "The name") -> str:
    name = " ".join(text.split())
    if not name:
        raise KitchenError(f"{what} is missing.")
    if len(name) > MAX_NAME_LENGTH:
        raise KitchenError(f"{what} is longer than {MAX_NAME_LENGTH} characters.")
    return name


def name_key(name: str) -> str:
    """Return the form in which names are compared: "KÄSE" and "Käse" are the same."""
    return " ".join(name.split()).casefold()


def clean_tags(tags: Iterable[str]) -> list[str]:
    return sorted({clean_name(tag, "A tag").lower() for tag in tags if tag.strip()})


def category(item: Item) -> str:
    """Return the group of the item on the Stock page."""
    for tag, name in CATEGORIES.items():
        if tag in item.tags:
            return name
    return item.tags[0].capitalize() if item.tags else NO_CATEGORY


# Stockrooms


def stockrooms(db: Connection) -> list[dict]:
    rows = db.execute(
        """SELECT id, name,
            (SELECT count(*) FROM item WHERE stockroom_id = stockroom.id) AS items,
            (SELECT count(*) FROM stock WHERE stockroom_id = stockroom.id) AS entries
        FROM stockroom ORDER BY id"""
    )
    return [dict(row) for row in rows]


def stockroom_id(db: Connection, name: str) -> int:
    row = db.execute("SELECT id FROM stockroom WHERE key = ?", (name_key(name),)).fetchone()
    if row is None:
        known = ", ".join(room["name"] for room in stockrooms(db))
        raise KitchenError(f"There is no stockroom '{name}'. Stockrooms: {known}.")
    return row["id"]


def default_stockroom(db: Connection) -> str:
    """Return where new items go if nothing else is known."""
    rooms = [room["name"] for room in stockrooms(db)]
    return "Pantry" if "Pantry" in rooms else rooms[0]


def save_stockroom(db: Connection, name: str, room_id: int | None = None) -> None:
    name = clean_name(name)
    key = name_key(name)
    other = db.execute(
        "SELECT 1 FROM stockroom WHERE key = ? AND id IS NOT ?", (key, room_id)
    ).fetchone()
    if other:
        raise KitchenError(f"There already is a stockroom '{name}'.")
    if room_id is None:
        db.execute("INSERT INTO stockroom (key, name) VALUES (?, ?)", (key, name))
    else:
        db.execute("UPDATE stockroom SET key = ?, name = ? WHERE id = ?", (key, name, room_id))


def delete_stockroom(db: Connection, room_id: int) -> None:
    rooms = {room["id"]: room for room in stockrooms(db)}
    if room_id not in rooms:
        raise NotFoundError("This stockroom no longer exists.")
    room = rooms[room_id]
    if len(rooms) == 1:
        raise KitchenError("Keep at least one stockroom.")
    if room["items"] or room["entries"]:
        raise KitchenError(f"Move the items and stock out of '{room['name']}' first.")
    db.execute("DELETE FROM stockroom WHERE id = ?", (room_id,))


# Items


def items(db: Connection, item_id: int | None = None) -> list[Item]:
    """Return all items by name, or only the one with this id."""
    tags: dict[int, list[str]] = {}
    for row in db.execute("SELECT item_id, tag FROM item_tag ORDER BY tag"):
        tags.setdefault(row["item_id"], []).append(row["tag"])
    aliases: dict[int, list[str]] = {}
    for row in db.execute("SELECT item_id, name FROM item_alias ORDER BY key"):
        aliases.setdefault(row["item_id"], []).append(row["name"])
    conversions: dict[int, list[Conversion]] = {}
    for row in db.execute("SELECT * FROM item_conversion ORDER BY rowid"):
        conversions.setdefault(row["item_id"], []).append(
            Conversion(row["unit"], row["amount"], row["other_unit"])
        )
    return [
        Item(
            id=row["id"],
            name=row["name"],
            stockroom=row["stockroom"],
            tracking=row["tracking"],
            unit=row["unit"],
            tags=tags.get(row["id"], []),
            aliases=aliases.get(row["id"], []),
            min_amount=row["min_amount"],
            rebuy_amount=row["rebuy_amount"],
            track_expiry=bool(row["track_expiry"]),
            track_opened=bool(row["track_opened"]),
            has_stockroom=bool(row["has_stockroom"]),
            conversions=conversions.get(row["id"], []),
        )
        for row in db.execute(
            """SELECT item.*, stockroom.name AS stockroom
            FROM item JOIN stockroom ON stockroom.id = item.stockroom_id
            WHERE ? IS NULL OR item.id = ? ORDER BY item.key""",
            (item_id, item_id),
        )
    ]


def get_item(db: Connection, item_id: int) -> Item:
    found = items(db, item_id)
    if not found:
        raise NotFoundError(f"There is no item with id {item_id}.")
    return found[0]


def find_item_id(db: Connection, name: str) -> int | None:
    """Return the item with this name or alias."""
    row = db.execute(
        """SELECT id FROM item WHERE key = :key
        UNION SELECT item_id FROM item_alias WHERE key = :key""",
        {"key": name_key(name)},
    ).fetchone()
    return row and row[0]


def item_by_name(db: Connection, name: str) -> Item:
    item_id = find_item_id(db, name)
    if item_id is None:
        raise NotFoundError(unknown_items_message(db, [name]))
    return get_item(db, item_id)


def similar_names(db: Connection, name: str) -> list[str]:
    """Return the names of items that may be meant by an unknown name."""
    key = name_key(name)
    known = {
        row["key"]: row["name"]
        for row in db.execute(
            """SELECT key, name FROM item UNION ALL
            SELECT item_alias.key, item.name FROM item_alias JOIN item ON item.id = item_id"""
        )
    }
    close = difflib.get_close_matches(key, known, n=3, cutoff=0.7)
    close += [other for other in known if len(other) > 2 and (other in key or key in other)]
    return list(dict.fromkeys(known[match] for match in close))[:5]


def unknown_items_message(db: Connection, names: list[str]) -> str:
    parts = []
    for name in names:
        similar = similar_names(db, name)
        hint = f" (similar: {', '.join(similar)})" if similar else ""
        parts.append(f"{name}{hint}")
    return f"Not in the item catalog: {'; '.join(parts)}."


def save_item(db: Connection, item: Item) -> int:
    """Create the item, or replace the one with the same id."""
    name = clean_name(item.name)
    aliases = {name_key(alias): clean_name(alias) for alias in item.aliases if alias.strip()}
    aliases.pop(name_key(name), None)
    for text in [name, *aliases.values()]:
        other = find_item_id(db, text)
        if other is not None and other != item.id:
            raise KitchenError(
                f"'{text}' is already used by the item '{get_item(db, other).name}'."
            )
    if item.tracking not in TRACKING_MODES:
        raise KitchenError(f"Tracking must be one of: {', '.join(TRACKING_MODES)}.")

    unit = normalize_unit(clean_name(item.unit, "The unit"))
    conversions = _clean_conversions(item.conversions)
    if item.has_opened and unit in STANDARD_UNITS:
        raise KitchenError(
            f"A staple is counted in packages, not in {unit}. Use a unit such as pack, and add "
            f"its size as a conversion, such as 1 pack = 500 g."
        )
    if item.id is not None:
        new = replace(item, unit=unit, conversions=conversions)
        old = get_item(db, item.id)
        _adapt_stock(db, old, new)
        if name_key(item.stockroom) != name_key(old.stockroom):
            item = replace(item, has_stockroom=True)

    values = {
        "id": item.id,
        "key": name_key(name),
        "name": name,
        "stockroom_id": stockroom_id(db, item.stockroom),
        "tracking": item.tracking,
        "unit": unit,
        "min_amount": check_amount(item.min_amount, "The minimum"),
        "rebuy_amount": check_amount(item.rebuy_amount, "The amount to buy"),
        "track_expiry": item.track_expiry,
        "track_opened": item.track_opened,
        "has_stockroom": item.has_stockroom,
    }
    if item.id is None:
        item_id = db.execute(
            """INSERT INTO item VALUES (:id, :key, :name, :stockroom_id, :tracking, :unit,
            :min_amount, :rebuy_amount, :track_expiry, :track_opened, :has_stockroom)""",
            values,
        ).lastrowid
    else:
        item_id = item.id
        db.execute(
            """UPDATE item SET key = :key, name = :name, stockroom_id = :stockroom_id,
            tracking = :tracking, unit = :unit, min_amount = :min_amount,
            rebuy_amount = :rebuy_amount, track_expiry = :track_expiry,
            track_opened = :track_opened, has_stockroom = :has_stockroom WHERE id = :id""",
            values,
        )

    for table in ("item_alias", "item_tag", "item_conversion"):
        db.execute(f"DELETE FROM {table} WHERE item_id = ?", (item_id,))
    db.executemany(
        "INSERT INTO item_alias VALUES (?, ?, ?)",
        [(key, alias, item_id) for key, alias in aliases.items()],
    )
    db.executemany(
        "INSERT INTO item_tag VALUES (?, ?)", [(item_id, tag) for tag in clean_tags(item.tags)]
    )
    db.executemany(
        "INSERT INTO item_conversion VALUES (?, ?, ?, ?)",
        [(item_id, *conversion) for conversion in conversions],
    )
    return item_id


def delete_item(db: Connection, item_id: int) -> None:
    item = get_item(db, item_id)
    used = recipes_using(db, item_id)
    if used:
        titles = ", ".join(recipe["title"] for recipe in used)
        raise KitchenError(f"'{item.name}' is used in these recipes: {titles}.")
    db.execute("DELETE FROM item WHERE id = ?", (item_id,))


def recipes_using(db: Connection, item_id: int) -> list[dict]:
    rows = db.execute(
        """SELECT DISTINCT recipe.id, recipe.title FROM recipe
        JOIN recipe_ingredient ON recipe_id = recipe.id WHERE item_id = ? ORDER BY recipe.key""",
        (item_id,),
    )
    return [dict(row) for row in rows]


def _clean_conversions(conversions: list[Conversion]) -> list[Conversion]:
    cleaned: list[Conversion] = []
    for unit, amount, other_unit in conversions:
        unit = normalize_unit(clean_name(unit, "The unit of a conversion"))
        other_unit = normalize_unit(clean_name(other_unit, "The unit of a conversion"))
        text = f"'1 {unit} = {amount:g} {other_unit}'"
        if check_amount(amount, f"The amount in {text}") == 0:
            raise KitchenError(f"The amount in {text} must be more than 0.")
        # A second path between two units could contradict the first one.
        if conversion_factor(unit, other_unit, cleaned) is not None:
            raise KitchenError(f"{text} is not needed: the other conversions already cover it.")
        cleaned.append(Conversion(unit, amount, other_unit))
    return cleaned


def _adapt_stock(db: Connection, old: Item, new: Item) -> None:
    """Keep existing stock correct when an item changes how it is tracked."""
    db.execute(
        "DELETE FROM stock WHERE item_id = ? AND level = 'empty' AND ? <> 'estimate'",
        (old.id, new.tracking),
    )
    if not db.execute("SELECT 1 FROM stock WHERE item_id = ?", (old.id,)).fetchone():
        return
    if (old.tracking == ESTIMATE) != (new.tracking == ESTIMATE):
        raise KitchenError(f"Remove the stock of '{old.name}' before you change its tracking.")
    if new.tracking == ESTIMATE:
        return
    if new.unit != old.unit:
        factor = conversion_factor(old.unit, new.unit, new.conversions)
        if factor is None:
            raise KitchenError(
                f"'{old.name}' has stock in {old.unit}. Add a conversion from {old.unit} to "
                f"{new.unit}, or remove the stock first."
            )
        db.execute("UPDATE stock SET amount = amount * ? WHERE item_id = ?", (factor, old.id))
    if new.has_opened:
        _split_packages(db, old.id)
    elif new.tracking == STAPLE:
        db.execute("DELETE FROM stock WHERE item_id = ? AND opened", (old.id,))
    else:
        db.execute("UPDATE stock SET opened = 0 WHERE item_id = ?", (old.id,))


def _split_packages(db: Connection, item_id: int) -> None:
    """Turn 2.25 packages into 2 closed ones and an opened one that is a quarter full."""
    for row in db.execute("SELECT * FROM stock WHERE item_id = ?", (item_id,)).fetchall():
        closed = math.floor(row["amount"] + WHOLE_TOLERANCE)
        left = row["amount"] - closed
        if row["opened"] and row["amount"] <= 1 + WHOLE_TOLERANCE:
            continue
        db.execute("DELETE FROM stock WHERE id = ?", (row["id"],))
        for amount, opened in ((closed, False), (left, True)):
            if amount > WHOLE_TOLERANCE:
                db.execute(
                    """INSERT INTO stock (item_id, stockroom_id, amount, expires_on, opened_on,
                    opened) VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        item_id,
                        row["stockroom_id"],
                        amount,
                        row["expires_on"],
                        row["opened_on"] if opened else None,
                        opened,
                    ),
                )
