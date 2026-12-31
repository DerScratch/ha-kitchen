"""What to buy for the planned meals, and the shopping list in Home Assistant.

The list is an ordinary to-do list. An entry has the name of the item and, as its description,
the quantity. Entries that a person added are found by the name or an alias of the item.
"""

import json
import math
import re
from dataclasses import dataclass, field
from sqlite3 import Connection

from . import stock, supervisor
from .catalog import ESTIMATE, STAPLE, WHOLE_TOLERANCE, Item, find_item_id
from .database import Database
from .errors import KitchenError
from .plan import Meal, meals
from .recipes import ENOUGH, MISSING, Need
from .units import STANDARD_UNITS, conversion_factor, format_amount, normalize_unit

# Lists where entries can be added (1), removed (2), changed (4) and described (64)
LISTS_TEMPLATE = """
{%- set found = namespace(lists=[]) -%}
{%- for list in states.todo
    if list.attributes.get('supported_features', 0) | bitwise_and(71) == 71 -%}
{%- set found.lists = found.lists + [[list.entity_id, list.name]] -%}
{%- endfor -%}
{{ found.lists | to_json }}
"""

PURPOSE = "the shopping list"

# The status of entries in Home Assistant
OPEN = "needs_action"
TICKED_OFF = "completed"


@dataclass
class Entry:
    """An entry of the shopping list."""

    uid: str
    name: str
    quantity: str
    # When it was ticked off, if that is known
    completed: str = ""


@dataclass
class Purchase:
    item: Item
    # In the item's unit. None if it is not known how much is needed.
    amount: float | None
    # Whether a meal can't be cooked without it. Otherwise the person has to decide.
    needed: bool
    meals: list[str] = field(default_factory=list)
    reason: str = ""
    entry: Entry | None = None

    @property
    def quantity(self) -> str:
        if self.amount is None:
            return ""
        return f"{format_amount(self.amount)} {self.item.unit}"

    @property
    def listed(self) -> bool:
        """Whether the shopping list already has enough of it."""
        if self.entry is None:
            return False
        amount = parse_quantity(self.item, self.entry.quantity)
        # An entry without a readable quantity comes from a person, who knows how much to buy.
        return amount is None or self.amount is None or amount >= self.amount - WHOLE_TOLERANCE


def to_buy(planned: list[Meal]) -> list[Purchase]:
    """Return what the meals lack, one entry per item."""
    found: dict[int, list[tuple[Meal, Need]]] = {}
    for meal in planned:
        for need in meal.needs:
            if need.status != ENOUGH:
                found.setdefault(need.item.id, []).append((meal, need))
    purchases = []
    for lines in found.values():
        needed = any(need.status == MISSING and not need.optional for _, need in lines)
        if needed:
            lines = [(meal, need) for meal, need in lines if not need.optional]
        needs = [need for _, need in lines]
        reason = ""
        if not needed:
            reason = next((need.reason for need in needs if need.reason), "")
            reason = reason or ("Optional" if needs[0].optional else "Low")
        item = needs[0].item
        purchases.append(
            Purchase(
                item=item,
                amount=_amount_to_buy(item, sum(need.short for need in needs)),
                needed=needed,
                meals=list(dict.fromkeys(meal.recipe.title for meal, _ in lines)),
                reason=reason,
            )
        )
    return sorted(purchases, key=lambda line: (not line.needed, line.item.name.casefold()))


def _amount_to_buy(item: Item, short: float) -> float | None:
    if item.tracking == ESTIMATE:
        return None
    if item.tracking == STAPLE:
        return math.ceil(max(short - WHOLE_TOLERANCE, item.rebuy_amount, 1))
    if short < stock.SMALLEST_AMOUNT:
        return None
    if item.unit in STANDARD_UNITS and item.unit not in ("g", "ml"):
        return math.ceil(round(short * 100, 3)) / 100
    # Pieces, packages, grams and milliliters
    return max(1, math.ceil(short - WHOLE_TOLERANCE))


def parse_quantity(item: Item, text: str) -> float | None:
    """Read a quantity such as "3 pcs" or "0,5 kg" in the item's unit."""
    match = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*(.*)", text.strip())
    if not match:
        return None
    unit = normalize_unit(match[2]) or item.unit
    factor = conversion_factor(unit, item.unit, item.conversions)
    return factor and float(match[1].replace(",", ".")) * factor


def find_item(db: Connection, entry: Entry) -> tuple[int, str] | None:
    """Return the id of the item that an entry means, and the quantity."""
    # A person may also write "3 onions" or "500 g flour".
    words = entry.name.split()
    names = [(entry.name, entry.quantity)]
    if words and words[0][0].isdigit():
        for count in (1, 2):
            quantity = entry.quantity or " ".join(words[:count])
            names.append((" ".join(words[count:]), quantity))
    for name, quantity in names:
        if name and (item_id := find_item_id(db, name)) is not None:
            return item_id, quantity
    return None


def find_entries(db: Connection, purchases: list[Purchase], entries: list[Entry]) -> None:
    """Connect purchases with what is on the shopping list already."""
    by_item: dict[int, Entry] = {}
    for entry in entries:
        if found := find_item(db, entry):
            by_item.setdefault(found[0], entry)
    for purchase in purchases:
        purchase.entry = by_item.get(purchase.item.id)


# Home Assistant


def todo_lists() -> dict[str, str]:
    """Return the names of the possible shopping lists by entity id."""
    return dict(json.loads(_post("template", {"template": LISTS_TEMPLATE})))


def chosen_list(database: Database, lists: dict[str, str]) -> str | None:
    chosen = database.shopping_list()
    if chosen in lists:
        return chosen
    return next(iter(lists)) if len(lists) == 1 else None


def list_entries(entity_id: str, status: str) -> list[Entry]:
    data = {"entity_id": entity_id, "status": [status]}
    answer = json.loads(_post("services/todo/get_items?return_response", data))
    return [
        Entry(
            item["uid"],
            item["summary"],
            item.get("description") or "",
            item.get("completed") or "",
        )
        for item in answer["service_response"][entity_id]["items"]
    ]


def missing(database: Database, entity_id: str | None) -> list[Purchase]:
    """Return what to buy for the planned meals, and what of it is on the list."""
    # Home Assistant is asked first, because the database is locked while it is open.
    entries = list_entries(entity_id, OPEN) if entity_id else []
    with database.connect() as db:
        purchases = to_buy(meals(db))
        find_entries(db, purchases, entries)
    return purchases


def put_on_list(entity_id: str, purchases: list[Purchase]) -> None:
    """Add the purchases, or correct the quantity of those that are on the list."""
    for purchase in purchases:
        data = {"entity_id": entity_id}
        if purchase.quantity:
            data["description"] = purchase.quantity
        if purchase.entry is None:
            _post("services/todo/add_item", data | {"item": purchase.item.name})
        elif purchase.quantity:
            _post("services/todo/update_item", data | {"item": purchase.entry.uid})


def take_off_list(entity_id: str, uids: list[str]) -> None:
    """Remove entries. Home Assistant removes none if one of them does not exist."""
    _post("services/todo/remove_item", {"entity_id": entity_id, "item": uids})


def require_list(database: Database) -> tuple[str, str]:
    """Return the entity id and name of the shopping list."""
    if not supervisor.available():
        raise KitchenError("The shopping list needs Home Assistant.")
    lists = todo_lists()
    entity_id = chosen_list(database, lists)
    if entity_id is None:
        raise KitchenError("Choose the shopping list in the settings of Kitchen first.")
    return entity_id, lists[entity_id]


def _post(path: str, data: dict) -> str:
    return supervisor.home_assistant(path, data, PURPOSE)
