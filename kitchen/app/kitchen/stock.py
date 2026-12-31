"""What is in stock.

Staples are counted in packages. If an item tracks the opened one, that is a stock entry of
its own whose amount is the part that is left. Otherwise opening a package uses it up.
"""

import math
from dataclasses import replace
from datetime import date, timedelta
from sqlite3 import Connection

from .catalog import (
    CATEGORIES,
    ESTIMATE,
    MEASURED,
    NO_CATEGORY,
    STAPLE,
    WHOLE_TOLERANCE,
    Item,
    category,
    get_item,
    items,
    save_item,
    stockroom_id,
)
from .errors import KitchenError, NotFoundError
from .units import (
    SERVINGS,
    STANDARD_UNITS,
    Conversion,
    check_amount,
    conversion_factor,
    format_amount,
    format_share,
    is_weight,
)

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


def package_size(item: Item) -> tuple[float, str] | None:
    """Return what a package holds, such as (500, "g"), if the item has a conversion for it."""
    for unit in ("g", "ml"):
        if factor := conversion_factor(item.unit, unit, item.conversions):
            return factor, unit
    return None


def is_weighed(item: Item) -> bool:
    """Whether to weigh what is left of a package. Bottles are easier to estimate."""
    size = package_size(item)
    return size is not None and size[1] == "g"


def whole_packages(item: Item, amount: float) -> int:
    whole = round(amount)
    if abs(amount - whole) > WHOLE_TOLERANCE:
        size = package_size(item)
        holds = f" One {item.unit} is {format_amount(size[0])} {size[1]}." if size else ""
        raise KitchenError(
            f"'{item.name}' is counted in whole closed packages.{holds} "
            "Set what is left of the opened one separately."
        )
    return whole


def entries(db: Connection, item_id: int | None = None) -> list[dict]:
    """Return stock entries in the order in which they should be used up."""
    rows = db.execute(
        """SELECT stock.id, item_id, stockroom.name AS stockroom, amount, level,
            expires_on, opened_on, opened, cooked_on
        FROM stock JOIN stockroom ON stockroom.id = stock.stockroom_id
        WHERE ? IS NULL OR item_id = ?
        ORDER BY opened DESC, opened_on IS NULL, expires_on IS NULL, expires_on,
            cooked_on IS NULL, cooked_on, stock.id""",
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


def summary(db: Connection, item: Item) -> str:
    """Describe the whole stock of an item, over all stockrooms."""
    if item.tracking == ESTIMATE:
        return level(db, item.id)
    found = entries(db, item.id)
    closed = sum(entry["amount"] for entry in found if not entry["opened"])
    opened = sum(entry["amount"] for entry in found if entry["opened"])
    return describe(item, closed, None, opened)


def level(db: Connection, item_id: int) -> str:
    """Return the best level of an estimated item over all stockrooms."""
    found = {entry["level"] for entry in entries(db, item_id)}
    return next((level for level in LEVELS if level in found), EMPTY)


def available(db: Connection, item_id: int) -> bool:
    return any(entry["amount"] or entry["level"] in (PLENTY, LOW) for entry in entries(db, item_id))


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
                "opened": 0,
                "expires_on": None,
                "opened_on": None,
                "cooked_on": None,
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
        elif entry["opened"]:
            row["opened"] += entry["amount"]
            totals.setdefault(item.id, 0)
        else:
            row["amount"] += entry["amount"]
            totals[item.id] = totals.get(item.id, 0) + entry["amount"]
        for name in ("expires_on", "opened_on", "cooked_on"):
            row[name] = min(filter(None, [row[name], entry[name]]), default=None)
    for item in all_items.values():
        if item.tracking == STAPLE and item.id not in totals:
            row_for(item, item.stockroom)

    for row in rows.values():
        item = row["item"]
        expires = row["expires_on"]
        row["in_stock"] = bool(row["amount"] or row["opened"]) or row["level"] in (PLENTY, LOW)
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
    cooked_on: str | None = None,
) -> None:
    if item.tracking == ESTIMATE:
        raise KitchenError(f"'{item.name}' is tracked as {', '.join(LEVELS)}. Set its level.")
    amount = to_item_unit(item, amount, unit)
    if amount < SMALLEST_AMOUNT:
        raise KitchenError("The amount must be more than 0.")
    if item.has_opened:
        amount = whole_packages(item, amount)
    elif item.unit == "pcs" and is_weight(unit or "") and amount >= 1:
        amount = round(amount)  # The average weight can't tell parts of a piece.
    room = stockroom_id(db, stockroom or item.stockroom)
    expires_on = parse_date(expires_on)
    cooked_on = parse_date(cooked_on)
    same = db.execute(
        """SELECT id FROM stock WHERE item_id = ? AND stockroom_id = ? AND expires_on IS ?
        AND cooked_on IS ? AND opened_on IS NULL AND NOT opened""",
        (item.id, room, expires_on, cooked_on),
    ).fetchone()
    if same:
        db.execute("UPDATE stock SET amount = amount + ? WHERE id = ?", (amount, same["id"]))
    else:
        db.execute(
            """INSERT INTO stock (item_id, stockroom_id, amount, expires_on, cooked_on)
            VALUES (?, ?, ?, ?, ?)""",
            (item.id, room, amount, expires_on, cooked_on),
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
        remaining = entry["amount"] - taken
        if item.has_opened and not entry["opened"]:
            closed = math.floor(remaining + WHOLE_TOLERANCE)
            if remaining - closed > WHOLE_TOLERANCE:
                _insert_opened(db, item, entry, remaining - closed)
            remaining = closed
        _set_amount(db, entry["id"], remaining)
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
    """Correct the amount after counting, in one stockroom or over all of them.

    If the item tracks the opened package, this counts the closed ones only.
    """
    if item.tracking == ESTIMATE:
        raise KitchenError(f"'{item.name}' is tracked as {', '.join(LEVELS)}. Set its level.")
    if stockroom:
        stockroom_id(db, stockroom)
    amount = to_item_unit(item, amount, unit)
    found = [
        entry
        for entry in entries(db, item.id)
        if not stockroom or entry["stockroom"].casefold() == stockroom.casefold()
    ]
    if item.has_opened:
        amount = whole_packages(item, amount)
        found = [entry for entry in found if not entry["opened"]]
    current = sum(entry["amount"] for entry in found)
    if amount - current >= SMALLEST_AMOUNT:
        add(db, item, amount - current, stockroom=stockroom)
    elif amount < current:
        surplus = current - amount
        for entry in found:
            taken = min(surplus, entry["amount"])
            _set_amount(db, entry["id"], entry["amount"] - taken)
            surplus -= taken


def add_weighed(
    db: Connection,
    item: Item,
    weight: float,
    unit: str,
    pieces: float,
    stockroom: str | None = None,
    expires_on: str | None = None,
) -> None:
    """Add counted pieces that were bought by weight, and learn how much one weighs."""
    if item.tracking != MEASURED or item.unit in STANDARD_UNITS or not is_weight(unit):
        raise KitchenError(f"'{item.name}' is not counted in pieces that have a weight.")
    grams = check_amount(weight) * STANDARD_UNITS[unit][1]
    if grams == 0 or check_amount(pieces, "The number of pieces") < SMALLEST_AMOUNT:
        raise KitchenError("The weight and the number of pieces must be more than 0.")
    add(db, item, pieces, stockroom=stockroom, expires_on=expires_on)

    known = conversion_factor(item.unit, "g", item.conversions)
    if known and round(grams / known) == pieces:
        return  # This is what the known weight suggests.
    others = [
        conversion
        for conversion in item.conversions
        if not (
            item.unit in (conversion.unit, conversion.other_unit)
            and (is_weight(conversion.unit) or is_weight(conversion.other_unit))
        )
    ]
    # Leave a weight alone that follows from other conversions.
    if conversion_factor(item.unit, "g", others) is None:
        learned = Conversion(item.unit, round(grams / pieces, 1) or grams / pieces, "g")
        save_item(db, replace(item, conversions=[*others, learned]))


def open_package(db: Connection, item: Item, stockroom: str | None = None) -> float:
    """Open a closed package. Returns how many were missing from the recorded stock."""
    if item.tracking != STAPLE:
        raise KitchenError(f"'{item.name}' is not a staple that is counted in packages.")
    if not item.has_opened:
        return use(db, item, 1, stockroom=stockroom)
    if stockroom:
        stockroom_id(db, stockroom)
    found = [
        entry
        for entry in entries(db, item.id)
        if not stockroom or entry["stockroom"].casefold() == stockroom.casefold()
    ]
    if any(entry["opened"] for entry in found):
        raise KitchenError(f"'{item.name}' already has an opened {item.unit}. Mark it empty first.")
    if not found:
        set_opened(db, item, 1, stockroom=stockroom)
        return 1
    _insert_opened(db, item, found[0], 1)
    _set_amount(db, found[0]["id"], found[0]["amount"] - 1)
    return 0


def set_opened(
    db: Connection,
    item: Item,
    amount: float,
    unit: str | None = None,
    stockroom: str | None = None,
) -> None:
    """Set how much is left of the opened package. 0 removes it."""
    if not item.has_opened:
        raise KitchenError(f"'{item.name}' does not track an opened package.")
    if stockroom:
        stockroom_id(db, stockroom)
    share = _share(item, to_item_unit(item, amount, unit))
    found = [
        entry
        for entry in entries(db, item.id)
        if entry["opened"]
        and (not stockroom or entry["stockroom"].casefold() == stockroom.casefold())
    ]
    # Several are possible after moving one to another stockroom. Then keep the first.
    for entry in found[1:] if share else found:
        delete_entry(db, entry["id"])
    if share and found:
        _set_amount(db, found[0]["id"], share)
    elif share:
        db.execute(
            "INSERT INTO stock (item_id, stockroom_id, amount, opened) VALUES (?, ?, ?, 1)",
            (item.id, stockroom_id(db, stockroom or item.stockroom), share),
        )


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
    unit: str | None = None,
    stockroom: str,
    expires_on: str | None,
    opened_on: str | None,
    cooked_on: str | None,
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
        """UPDATE stock SET stockroom_id = ?, expires_on = ?, opened_on = ?, cooked_on = ?
        WHERE id = ?""",
        (room, parse_date(expires_on), parse_date(opened_on), parse_date(cooked_on), entry_id),
    )
    if item.tracking != ESTIMATE:
        if amount is None:
            raise KitchenError("The amount is missing.")
        amount = to_item_unit(item, amount, unit)
        if entry["opened"]:
            amount = _share(item, amount)
        elif item.has_opened:
            amount = whole_packages(item, amount)
        _set_amount(db, entry_id, amount)


def move(
    db: Connection,
    entry_id: int,
    amount: float | None = None,
    unit: str | None = None,
    stockroom: str | None = None,
    expires_on: str | None = None,
) -> Item:
    """Change the stockroom or expiry date of an entry, or of a part of it.

    What is None stays as it is. An empty expiry date removes it.
    """
    entry = get_entry(db, entry_id)
    item = get_item(db, entry["item_id"])
    room = stockroom_id(db, stockroom or entry["stockroom"])
    expires_on = entry["expires_on"] if expires_on is None else parse_date(expires_on)
    if amount is not None and (item.tracking == ESTIMATE or entry["opened"]):
        raise KitchenError(f"'{item.name}': this can only be changed as a whole.")
    if item.tracking == ESTIMATE:
        clash = db.execute(
            "SELECT 1 FROM stock WHERE item_id = ? AND stockroom_id = ? AND id <> ?",
            (item.id, room, entry_id),
        ).fetchone()
        if clash:
            raise KitchenError(f"'{item.name}' already has an entry in '{stockroom}'.")
    if amount is not None:
        part = to_item_unit(item, amount, unit)
        if item.has_opened:
            part = whole_packages(item, part)
        if part < SMALLEST_AMOUNT:
            raise KitchenError("The amount must be more than 0.")
        rest = entry["amount"] - part
        if rest <= -SMALLEST_AMOUNT:
            there = describe(item, entry["amount"], None)
            raise KitchenError(f"'{item.name}': there is only {there} of this.")
        if rest >= SMALLEST_AMOUNT:
            _set_amount(db, entry_id, rest)
            entry_id = db.execute(
                """INSERT INTO stock (item_id, stockroom_id, amount, opened_on, cooked_on)
                VALUES (?, ?, ?, ?, ?)""",
                (item.id, room, part, entry["opened_on"], entry["cooked_on"]),
            ).lastrowid
    db.execute(
        "UPDATE stock SET stockroom_id = ?, expires_on = ? WHERE id = ?",
        (room, expires_on, entry_id),
    )
    if item.tracking != ESTIMATE and not entry["opened"]:
        _merge(db, entry_id)
    return item


def _merge(db: Connection, entry_id: int) -> None:
    """Join an entry with one that differs only in the amount."""
    same = db.execute(
        """SELECT other.id, entry.amount FROM stock AS entry JOIN stock AS other
        ON other.item_id = entry.item_id AND other.stockroom_id = entry.stockroom_id
        AND other.expires_on IS entry.expires_on AND other.opened_on IS entry.opened_on
        AND other.cooked_on IS entry.cooked_on AND NOT other.opened AND other.id <> entry.id
        WHERE entry.id = ?""",
        (entry_id,),
    ).fetchone()
    if same:
        delete_entry(db, entry_id)
        db.execute(
            "UPDATE stock SET amount = amount + ? WHERE id = ?", (same["amount"], same["id"])
        )


def delete_entry(db: Connection, entry_id: int) -> None:
    db.execute("DELETE FROM stock WHERE id = ?", (entry_id,))


def describe(item: Item, amount: float | None, level: str | None, opened: float = 0) -> str:
    if item.tracking == ESTIMATE:
        return level or EMPTY
    if opened:
        left = f"{describe_opened(item, opened)} open"
        return f"{format_amount(amount)} {item.unit} + {left}" if amount else left
    unit = "serving" if item.unit == SERVINGS and amount == 1 else item.unit
    return f"{format_amount(amount or 0)} {unit}"


def describe_opened(item: Item, share: float) -> str:
    """Write what is left as ½ if it is close to that, otherwise as 80 g or 0.33."""
    size = package_size(item)
    text = format_share(share)
    if size and text[0].isdigit() and share < 1 - WHOLE_TOLERANCE:
        return f"{format_amount(share * size[0])} {size[1]}"
    return text


def _share(item: Item, amount: float) -> float:
    if amount > 1 + WHOLE_TOLERANCE:
        raise KitchenError(f"'{item.name}': more is left than fits into one {item.unit}.")
    return amount if amount >= SMALLEST_AMOUNT else 0


def _insert_opened(db: Connection, item: Item, closed: dict, share: float) -> None:
    """Add an opened package that comes from a closed entry."""
    db.execute(
        """INSERT INTO stock (item_id, stockroom_id, amount, expires_on, opened_on, opened)
        VALUES (?, ?, ?, ?, ?, 1)""",
        (
            item.id,
            stockroom_id(db, closed["stockroom"]),
            share,
            closed["expires_on"],
            date.today().isoformat(),
        ),
    )


def _set_amount(db: Connection, entry_id: int, amount: float) -> None:
    if amount < SMALLEST_AMOUNT:
        delete_entry(db, entry_id)
    else:
        db.execute("UPDATE stock SET amount = ? WHERE id = ?", (amount, entry_id))
