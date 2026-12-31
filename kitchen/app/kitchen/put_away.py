"""Putting the shopping away: what is ticked off on the shopping list becomes stock.

Stock is in the database and the list in Home Assistant, so they can't change together. The
database remembers which entries are dealt with until they are off the list. An entry is
therefore never stored twice, even if Home Assistant fails in between.
"""

import threading
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from sqlite3 import Connection

from . import catalog, shopping, stock
from .catalog import ESTIMATE, STAPLE, Item
from .database import Database
from .errors import KitchenError
from .shopping import Entry
from .units import STANDARD_UNITS, normalize_unit

# From reading the list until the entries are off it. Otherwise two people could store the same.
_lock = threading.Lock()


@dataclass
class Bought:
    """A ticked-off entry, with what Kitchen suggests to store."""

    entry: Entry
    # None if the catalog does not have it
    item: Item | None
    # In the item's unit. None if the person has to say it, and for estimated items.
    amount: float | None = None
    # Items that may be meant if none was found
    similar: list[str] = field(default_factory=list)


@dataclass
class Purchase:
    """Something to store. It may come from the list or not."""

    item: str
    amount: float | None = None
    # The item's own unit if it is empty
    unit: str = ""
    # If bought by weight: the number of pieces that were counted
    pieces: float | None = None
    # Only for estimated items
    level: str = stock.PLENTY
    # The item's own stockroom if it is empty. If it has none yet, this becomes its own.
    stockroom: str = ""
    expires_on: str | None = None
    # The entry of the shopping list it belongs to
    uid: str = ""
    # Add the item to the catalog if it is not there
    create: bool = False


@dataclass
class Stored:
    item: Item
    stockroom: str
    in_stock: str


@dataclass
class Result:
    stored: list[Stored]
    removed: list[Entry]
    # Why the entries are still on the list, if they are
    list_error: KitchenError | None = None


class PurchaseErrors(KitchenError):
    """Some purchases can't be stored, so none was."""

    def __init__(self, errors: dict[int, str]) -> None:
        super().__init__(" ".join(errors.values()))
        # By position of the purchase
        self.errors = errors


def usual_amount(item: Item) -> float | None:
    """Return how much was probably bought if nobody wrote it down."""
    if item.tracking == ESTIMATE:
        return None
    if item.tracking == STAPLE:
        return max(item.rebuy_amount, 1)
    # One bunch or package. But nobody buys one onion or one gram.
    return None if item.unit == "pcs" or item.unit in STANDARD_UNITS else 1


def suggest(db: Connection, entry: Entry) -> Bought:
    found = shopping.find_item(db, entry)
    if found is None:
        return Bought(entry, None, similar=catalog.similar_names(db, entry.name))
    item = catalog.get_item(db, found[0])
    if item.tracking == ESTIMATE:
        return Bought(entry, item)
    if not found[1]:
        return Bought(entry, item, usual_amount(item))
    # A quantity that can't be read is for the person.
    amount = shopping.parse_quantity(item, found[1])
    if amount and (item.tracking == STAPLE or item.unit == "pcs"):
        amount = max(round(amount), 1)  # It may come from a weight.
    return Bought(entry, item, amount)


def ticked_off(database: Database, entity_id: str) -> list[Bought]:
    """Return what was bought and is not put away yet, the latest day first."""
    with _lock:
        entries = _open_purchases(database, entity_id)
    with database.connect() as db:
        return [suggest(db, entry) for entry in entries]


def put_away(database: Database, purchases: list[Purchase], remove: list[str]) -> Result:
    """Store all purchases or none, and take their entries off the shopping list.

    The entries in remove are taken off without storing anything.
    """
    uids = list(dict.fromkeys([*(line.uid for line in purchases if line.uid), *remove]))
    if not uids:
        with database.connect() as db:
            return Result(_store(db, purchases), [])
    entity_id, _ = shopping.require_list(database)
    with _lock:
        entries = {entry.uid: entry for entry in _open_purchases(database, entity_id)}
        if any(uid not in entries for uid in uids):
            raise KitchenError(
                "The shopping list has changed: something is not ticked off there anymore, or was "
                "put away already. Check the current list."
            )
        both = {line.uid for line in purchases} & set(remove)
        if both:
            names = ", ".join(entries[uid].name for uid in both)
            raise KitchenError(f"Either store or remove these, not both: {names}.")
        with database.connect() as db:
            stored = _store(db, purchases)
            db.executemany(
                "INSERT INTO put_away_entry VALUES (?, ?)", [(entity_id, uid) for uid in uids]
            )
        result = Result(stored, [entries[uid] for uid in dict.fromkeys(remove)])
        try:
            _take_off(database, entity_id, uids)
        except KitchenError as error:
            result.list_error = error
    return result


def _open_purchases(database: Database, entity_id: str) -> list[Entry]:
    """Return the ticked-off entries, and finish taking others off the list."""
    entries = shopping.list_entries(entity_id, shopping.TICKED_OFF)
    with database.connect() as db:
        rows = db.execute("SELECT uid FROM put_away_entry WHERE list = ?", (entity_id,))
        done = {row["uid"] for row in rows}
    if done:
        listed = {entry.uid for entry in entries}
        _forget(database, entity_id, done - listed)
        try:
            _take_off(database, entity_id, done & listed)
        except KitchenError as error:
            print(error, flush=True)  # The next time may work.
    left = [entry for entry in entries if entry.uid not in done]
    return sorted(left, key=lambda entry: entry.completed[:10], reverse=True)


def _take_off(database: Database, entity_id: str, uids: Iterable[str]) -> None:
    if uids:
        shopping.take_off_list(entity_id, list(uids))
        _forget(database, entity_id, uids)


def _forget(database: Database, entity_id: str, uids: Iterable[str]) -> None:
    """Forget entries that are off the list."""
    with database.connect() as db:
        db.executemany(
            "DELETE FROM put_away_entry WHERE list = ? AND uid = ?",
            [(entity_id, uid) for uid in uids],
        )


def _store(db: Connection, purchases: list[Purchase]) -> list[Stored]:
    stored: list[tuple[int, str]] = []
    errors: dict[int, str] = {}
    for position, line in enumerate(purchases):
        try:
            item_id = catalog.find_item_id(db, line.item)
            if item_id is None and line.create:
                room = catalog.default_stockroom(db)
                new = Item(line.item, room, unit=line.unit or "pcs", has_stockroom=False)
                item_id = catalog.save_item(db, new)
            elif item_id is None:
                raise KitchenError(catalog.unknown_items_message(db, [line.item]))
            item = catalog.get_item(db, item_id)
            if not item.has_stockroom:
                item = _set_stockroom(db, item, line.stockroom)
            _store_one(db, item, line)
            stored.append((item_id, line.stockroom or item.stockroom))
        except KitchenError as error:
            errors[position] = str(error)
    if errors:
        # This also undoes what was stored before.
        raise PurchaseErrors(errors)
    result = []
    for item_id, room in stored:
        item = catalog.get_item(db, item_id)
        result.append(Stored(item, room, stock.summary(db, item)))
    return result


def _set_stockroom(db: Connection, item: Item, room: str) -> Item:
    """Remember where the item belongs, now that somebody says it for the first time."""
    if not room:
        raise KitchenError(f"'{item.name}': choose a stockroom. Kitchen remembers it.")
    catalog.save_item(db, replace(item, stockroom=room, has_stockroom=True))
    return catalog.get_item(db, item.id)


def _store_one(db: Connection, item: Item, line: Purchase) -> None:
    room = line.stockroom or None
    if item.tracking == ESTIMATE:
        stock.set_level(db, item, line.level, room)
        return
    if line.amount is None:
        raise KitchenError(f"'{item.name}': enter how much you bought.")
    unit = normalize_unit(line.unit)
    if line.pieces is None:
        stock.add(db, item, line.amount, unit, room, line.expires_on)
    else:
        stock.add_weighed(db, item, line.amount, unit, line.pieces, room, line.expires_on)
