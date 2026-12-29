"""Recipes, and how they compare with what is in stock."""

from dataclasses import dataclass, field, replace
from sqlite3 import Connection

from . import stock
from .catalog import (
    ESTIMATE,
    STAPLE,
    Item,
    clean_name,
    clean_tags,
    find_item_id,
    items,
    name_key,
    unknown_items_message,
)
from .errors import KitchenError, NotFoundError
from .units import check_amount, conversion_factor, normalize_unit

# How an ingredient compares with the stock
ENOUGH = "enough"
MISSING = "missing"
CHECK = "check"  # The app can't tell, for example because an opened pack may be left.


@dataclass
class Ingredient:
    item: str
    amount: float | None = None
    unit: str | None = None
    note: str = ""
    optional: bool = False
    item_id: int | None = None


@dataclass
class Step:
    text: str
    timer_minutes: float | None = None


@dataclass
class Recipe:
    title: str
    servings: float
    description: str = ""
    category: str = ""
    source: str = ""
    tags: list[str] = field(default_factory=list)
    ingredients: list[Ingredient] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    id: int | None = None


@dataclass
class Need:
    """What a recipe needs of one item, compared with the stock."""

    item: Item
    status: str
    in_stock: str
    reason: str = ""
    # In the item's unit. None if the recipe has no amount or it can't be converted.
    amount: float | None = None
    optional: bool = False


def recipe_list(db: Connection) -> list[dict]:
    """Return title, category, servings and tags of all recipes."""
    tags: dict[int, list[str]] = {}
    for row in db.execute("SELECT recipe_id, tag FROM recipe_tag ORDER BY tag"):
        tags.setdefault(row["recipe_id"], []).append(row["tag"])
    rows = db.execute("SELECT id, title, category, servings, description FROM recipe ORDER BY key")
    return [{**dict(row), "tags": tags.get(row["id"], [])} for row in rows]


def get_recipe(db: Connection, recipe_id: int) -> Recipe:
    row = db.execute("SELECT * FROM recipe WHERE id = ?", (recipe_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"There is no recipe with id {recipe_id}.")
    return Recipe(
        id=row["id"],
        title=row["title"],
        description=row["description"],
        category=row["category"],
        servings=row["servings"],
        source=row["source"],
        tags=[
            tag["tag"]
            for tag in db.execute(
                "SELECT tag FROM recipe_tag WHERE recipe_id = ? ORDER BY tag", (recipe_id,)
            )
        ],
        ingredients=[
            Ingredient(
                item=line["name"],
                item_id=line["item_id"],
                amount=line["amount"],
                unit=line["unit"],
                note=line["note"],
                optional=bool(line["optional"]),
            )
            for line in db.execute(
                """SELECT recipe_ingredient.*, item.name FROM recipe_ingredient
                JOIN item ON item.id = item_id WHERE recipe_id = ? ORDER BY position""",
                (recipe_id,),
            )
        ],
        steps=[
            Step(line["text"], line["timer_minutes"])
            for line in db.execute(
                "SELECT * FROM recipe_step WHERE recipe_id = ? ORDER BY position", (recipe_id,)
            )
        ],
    )


def scale(recipe: Recipe, servings: float) -> Recipe:
    if check_amount(servings, "Servings") == 0:
        raise KitchenError("Servings must be more than 0.")
    factor = servings / recipe.servings
    return replace(
        recipe,
        servings=servings,
        ingredients=[
            replace(line, amount=None if line.amount is None else line.amount * factor)
            for line in recipe.ingredients
        ],
    )


def unknown_items(db: Connection, recipe: Recipe) -> list[str]:
    names = {name_key(line.item): line.item for line in recipe.ingredients}
    return [name for name in names.values() if find_item_id(db, name) is None]


def save_recipe(db: Connection, recipe: Recipe) -> int:
    """Create the recipe, or replace the one with the same id."""
    title = clean_name(recipe.title, "The title")
    other = db.execute(
        "SELECT id FROM recipe WHERE key = ? AND id IS NOT ?", (name_key(title), recipe.id)
    ).fetchone()
    if other:
        raise KitchenError(f"There already is a recipe '{title}' (id {other['id']}).")
    if check_amount(recipe.servings, "Servings") == 0:
        raise KitchenError("Servings must be more than 0.")
    if unknown := unknown_items(db, recipe):
        raise KitchenError(unknown_items_message(db, unknown))

    ingredients = []
    for line in recipe.ingredients:
        if line.amount is not None:
            check_amount(line.amount, f"The amount of {line.item}")
        unit = normalize_unit(line.unit or "")
        if line.amount is not None and not unit:
            unit = "pcs"
        ingredients.append(
            (
                find_item_id(db, line.item),
                line.amount,
                unit if line.amount is not None else None,
                line.note.strip(),
                line.optional,
            )
        )
    steps = []
    for step in recipe.steps:
        if not step.text.strip():
            continue
        if step.timer_minutes is not None and check_amount(step.timer_minutes, "A timer") == 0:
            raise KitchenError("A timer must be longer than 0 minutes.")
        steps.append((step.text.strip(), step.timer_minutes))

    values = (
        name_key(title),
        title,
        recipe.description.strip(),
        " ".join(recipe.category.split()),
        recipe.servings,
        recipe.source.strip(),
    )
    if recipe.id is None:
        recipe_id = db.execute(
            """INSERT INTO recipe (key, title, description, category, servings, source)
            VALUES (?, ?, ?, ?, ?, ?)""",
            values,
        ).lastrowid
    else:
        recipe_id = recipe.id
        changed = db.execute(
            """UPDATE recipe SET key = ?, title = ?, description = ?, category = ?, servings = ?,
            source = ? WHERE id = ?""",
            (*values, recipe_id),
        ).rowcount
        if not changed:
            raise NotFoundError(f"There is no recipe with id {recipe_id}.")
        for table in ("recipe_tag", "recipe_ingredient", "recipe_step"):
            db.execute(f"DELETE FROM {table} WHERE recipe_id = ?", (recipe_id,))
    db.executemany(
        "INSERT INTO recipe_tag VALUES (?, ?)",
        [(recipe_id, tag) for tag in clean_tags(recipe.tags)],
    )
    db.executemany(
        "INSERT INTO recipe_ingredient VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(recipe_id, position, *line) for position, line in enumerate(ingredients)],
    )
    db.executemany(
        "INSERT INTO recipe_step VALUES (?, ?, ?, ?)",
        [(recipe_id, position, *step) for position, step in enumerate(steps)],
    )
    return recipe_id


def delete_recipe(db: Connection, recipe_id: int) -> None:
    if not db.execute("DELETE FROM recipe WHERE id = ?", (recipe_id,)).rowcount:
        raise NotFoundError(f"There is no recipe with id {recipe_id}.")


def needs(db: Connection, recipe: Recipe) -> list[Need]:
    """Compare a recipe with the stock, one entry per item."""
    by_item: dict[int, list[Ingredient]] = {}
    for line in recipe.ingredients:
        by_item.setdefault(line.item_id, []).append(line)
    all_items = {item.id: item for item in items(db)}
    return [_need(db, all_items[item_id], lines) for item_id, lines in by_item.items()]


def _need(db: Connection, item: Item, lines: list[Ingredient]) -> Need:
    optional = all(line.optional for line in lines)
    if item.tracking == ESTIMATE:
        level = stock.level(db, item.id)
        status = {stock.PLENTY: ENOUGH, stock.LOW: CHECK, stock.EMPTY: MISSING}[level]
        return Need(item, status, level, optional=optional)

    in_stock = stock.total(db, item.id)
    text = stock.describe(item, in_stock, None)
    if item.tracking == STAPLE:
        if in_stock:
            return Need(item, ENOUGH, text, optional=optional)
        reason = "No unopened one left. Check the opened one."
        return Need(item, CHECK, text, reason, optional=optional)

    amount = 0.0
    for line in lines:
        if line.amount is None:
            continue
        factor = conversion_factor(line.unit, item.unit, item.conversions)
        if factor is None:
            if not in_stock:
                return Need(item, MISSING, text, optional=optional)
            reason = f"No conversion from {line.unit} to {item.unit}."
            return Need(item, CHECK, text, reason, optional=optional)
        amount += line.amount * factor
    enough = in_stock > 0 and in_stock - amount > -stock.SMALLEST_AMOUNT
    return Need(item, ENOUGH if enough else MISSING, text, amount=amount or None, optional=optional)
