"""What is in stock. Staples count unopened packages only."""

from datetime import date, timedelta
from sqlite3 import Connection

from .catalog import (
    CATEGORIES,
    ESTIMATE,
    NO_CATEGORY,
    STAPLE,
    Item,
    category,
    get_item,
    items,
    stockroom_id,
)
from .errors import KitchenError, NotFoundError
from .units import check_amount, conversion_factor, format_amount

PLENTY = "plenty"
LOW = "low"
EMPTY = "empty"
LEVELS = (PLENTY, LOW, EMPTY)

EXPIRY_WARNING = timedelta(days=3)

# Amounts below this are rounding leftovers.
SMALLEST_AMOUNT = 0.0005


def parse_date(text: str | None) -> str | None:
    if not text:
        return None
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise KitchenError(f"'{text}' is not a date like 2026-12-31.") from None


def to_item_unit(item: Item, amount: float, unit: str | None) -> float:
    check_amount(amount)
    if not unit or unit == item.unit:
        return amount
    factor = conversion_factor(unit, item.unit, item.conversions)
    if factor is None:
        raise KitchenError(
            f"'{item.name}' is tracked in {item.unit}, and there is no conversion from {unit}."
        )
    return amount * factor


def entries(db: Connection, item_id: int | None = None) -> list[dict]:
    """Return stock entries in the order in which they should be used up."""
    rows = db.execute(
        """SELECT stock.id, item_id, stockroom.name AS stockroom, amount, level,
            expires_on, opened_on
        FROM stock JOIN stockroom ON stockroom.id = stock.stockroom_id
        WHERE ? IS NULL OR item_id = ?
        ORDER BY opened_on IS NULL, expires_on IS NULL, expires_on, stock.id""",
        (item_id, item_id),
    )
    return [dict(row) for row in rows]


def get_entry(db: Connection, entry_id: int) -> dict:
    for entry in entries(db):
        if entry["id"] == entry_id:
            return entry
    raise NotFoundError("This stock entry no longer exists.")


def total(db: Connection, item_id: int) -> float:
    return sum(entry["amount"] or 0 for entry in entries(db, item_id))


def level(db: Connection, item_id: int) -> str:
    """Return the best level of an estimated item over all stockrooms."""
    found = {entry["level"] for entry in entries(db, item_id)}
    return next((level for level in LEVELS if level in found), EMPTY)


def overview(db: Connection, today: date | None = None) -> list[dict]:
    """Return one row per item and stockroom, including staples that have run out."""
    today = today or date.today()
    all_items = {item.id: item for item in items(db)}
    rows: dict[tuple[int, str], dict] = {}

    def row_for(item: Item, stockroom: str) -> dict:
        return rows.setdefault(
            (item.id, stockroom),
            {
                "item": item,
                "stockroom": stockroom,
                "amount": None if item.tracking == ESTIMATE else 0,
                "level": None,
                "expires_on": None,
                "opened_on": None,
                "entries": 0,
            },
        )

    totals: dict[int, float] = {}
    for entry in entries(db):
        item = all_items[entry["item_id"]]
        row = row_for(item, entry["stockroom"])
        row["entries"] += 1
        if entry["level"]:
            row["level"] = entry["level"]
        else:
            row["amount"] += entry["amount"]
            totals[item.id] = totals.get(item.id, 0) + entry["amount"]
        for name in ("expires_on", "opened_on"):
            row[name] = min(filter(None, [row[name], entry[name]]), default=None)
    for item in all_items.values():
        if item.tracking == STAPLE and item.id not in totals:
            row_for(item, item.stockroom)

    for row in rows.values():
        item = row["item"]
        expires = row["expires_on"]
        row["in_stock"] = bool(row["amount"]) or row["level"] in (PLENTY, LOW)
        row["expired"] = bool(expires) and expires < today.isoformat()
        row["expires_soon"] = bool(expires) and expires <= (today + EXPIRY_WARNING).isoformat()
        row["low"] = row["level"] in (LOW, EMPTY) or (
            item.tracking == STAPLE and totals.get(item.id, 0) < item.min_amount
        )
    return sorted(rows.values(), key=lambda row: row["item"].name.casefold())


def by_category(rows: list[dict]) -> list[tuple[str, list[dict]]]:
    """Group rows of the overview: known categories first, then other tags, then the rest."""
    groups: dict[str, list[dict]] = {name: [] for name in CATEGORIES.values()}
    others: dict[str, list[dict]] = {}
    for row in rows:
        name = category(row["item"])
        (groups if name in groups else others).setdefault(name, []).append(row)
    last = others.pop(NO_CATEGORY, [])
    return [*groups.items(), *sorted(others.items()), (NO_CATEGORY, last)]


def add(
    db: Connection,
    item: Item,
    amount: float,
    unit: str | None = None,
    stockroom: str | None = None,
    expires_on: str | None = None,
) -> None:
    if item.tracking == ESTIMATE:
        raise KitchenError(f"'{item.name}' is tracked as {', '.join(LEVELS)}. Set its level.")
    amount = to_item_unit(item, amount, unit)
    if amount < SMALLEST_AMOUNT:
        raise KitchenError("The amount must be more than 0.")
    room = stockroom_id(db, stockroom or item.stockroom)
    expires_on = parse_date(expires_on)
    same = db.execute(
        """SELECT id FROM stock WHERE item_id = ? AND stockroom_id = ? AND expires_on IS ?
        AND opened_on IS NULL""",
        (item.id, room, expires_on),
    ).fetchone()
    if same:
        db.execute("UPDATE stock SET amount = amount + ? WHERE id = ?", (amount, same["id"]))
    else:
        db.execute(
            "INSERT INTO stock (item_id, stockroom_id, amount, expires_on) VALUES (?, ?, ?, ?)",
            (item.id, room, amount, expires_on),
        )


def use(
    db: Connection,
    item: Item,
    amount: float,
    unit: str | None = None,
    stockroom: str | None = None,
) -> float:
    """Take an amount out, opened and soon expiring stock first.

    Returns how much was missing, because the recorded stock is often not exact.
    """
    if item.tracking == ESTIMATE:
        raise KitchenError(f"'{item.name}' is tracked as {', '.join(LEVELS)}. Set its level.")
    if stockroom:
        stockroom_id(db, stockroom)
    left = to_item_unit(item, amount, unit)
    for entry in entries(db, item.id):
        if stockroom and entry["stockroom"].casefold() != stockroom.casefold():
            continue
        taken = min(left, entry["amount"])
        _set_amount(db, entry["id"], entry["amount"] - taken)
        left -= taken
        if left < SMALLEST_AMOUNT:
            return 0
    return left


def set_total(
    db: Connection,
    item: Item,
    amount: float,
    unit: str | None = None,
    stockroom: str | None = None,
) -> None:
    """Correct the amount after counting, in one stockroom or over all of them."""
    if item.tracking == ESTIMATE:
        raise KitchenError(f"'{item.name}' is tracked as {', '.join(LEVELS)}. Set its level.")
    if stockroom:
        stockroom_id(db, stockroom)
    amount = to_item_unit(item, amount, unit)
    current = sum(
        entry["amount"]
        for entry in entries(db, item.id)
        if not stockroom or entry["stockroom"].casefold() == stockroom.casefold()
    )
    if amount - current >= SMALLEST_AMOUNT:
        add(db, item, amount - current, stockroom=stockroom)
    elif amount < current:
        use(db, item, current - amount, stockroom=stockroom)


def set_level(db: Connection, item: Item, level: str, stockroom: str | None = None) -> None:
    """Set the level in one stockroom. Without one, where the item is or belongs."""
    if item.tracking != ESTIMATE:
        raise KitchenError(f"'{item.name}' is tracked in {item.unit}. Set its amount.")
    if level not in LEVELS:
        raise KitchenError(f"The level must be one of: {', '.join(LEVELS)}.")
    existing = entries(db, item.id)
    if stockroom is None:
        stockroom = existing[0]["stockroom"] if len(existing) == 1 else item.stockroom
    room = stockroom_id(db, stockroom)
    changed = db.execute(
        "UPDATE stock SET level = ? WHERE item_id = ? AND stockroom_id = ?", (level, item.id, room)
    ).rowcount
    if not changed:
        db.execute(
            "INSERT INTO stock (item_id, stockroom_id, level) VALUES (?, ?, ?)",
            (item.id, room, level),
        )


def update_entry(
    db: Connection,
    entry_id: int,
    *,
    amount: float | None,
    stockroom: str,
    expires_on: str | None,
    opened_on: str | None,
) -> None:
    entry = get_entry(db, entry_id)
    item = get_item(db, entry["item_id"])
    room = stockroom_id(db, stockroom)
    if item.tracking == ESTIMATE:
        clash = db.execute(
            "SELECT 1 FROM stock WHERE item_id = ? AND stockroom_id = ? AND id <> ?",
            (item.id, room, entry_id),
        ).fetchone()
        if clash:
            raise KitchenError(f"'{item.name}' already has an entry in '{stockroom}'.")
    db.execute(
        "UPDATE stock SET stockroom_id = ?, expires_on = ?, opened_on = ? WHERE id = ?",
        (room, parse_date(expires_on), parse_date(opened_on), entry_id),
    )
    if item.tracking != ESTIMATE:
        if amount is None:
            raise KitchenError("The amount is missing.")
        _set_amount(db, entry_id, check_amount(amount))


def delete_entry(db: Connection, entry_id: int) -> None:
    db.execute("DELETE FROM stock WHERE id = ?", (entry_id,))


def describe(item: Item, amount: float | None, level: str | None) -> str:
    if item.tracking == ESTIMATE:
        return level or EMPTY
    return f"{format_amount(amount or 0)} {item.unit}"


def _set_amount(db: Connection, entry_id: int, amount: float) -> None:
    if amount < SMALLEST_AMOUNT:
        delete_entry(db, entry_id)
    else:
        db.execute("UPDATE stock SET amount = ? WHERE id = ?", (amount, entry_id))
