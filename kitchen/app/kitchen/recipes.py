"""Recipes, and how they compare with what is in stock."""

from dataclasses import dataclass, field, replace
from sqlite3 import Connection

from . import stock
from .catalog import (
    ESTIMATE,
    MEASURED,
    STAPLE,
    Item,
    clean_name,
    clean_tags,
    find_item_id,
    item_by_name,
    items,
    name_key,
    unknown_items_message,
)
from .errors import KitchenError, NotFoundError
from .units import (
    STANDARD_UNITS,
    check_amount,
    conversion_factor,
    format_amount,
    format_pieces,
    is_weight,
    normalize_unit,
)

# How an ingredient compares with the stock
ENOUGH = "enough"
MISSING = "missing"
CHECK = "check"  # The app can't tell, for example because an opened pack may be left.

# Weights of pieces are averages, so stock this close to the needed amount may be enough.
CLOSE_CALL = 0.85

# The order of categories on the pages, in English and German. A plural s is fine too.
CATEGORY_ORDER = (
    ("main", "main course", "main dish", "hauptgericht", "hauptspeise"),
    ("side", "side dish", "beilage"),
    ("salad", "salat"),
    ("soup", "suppe"),
    ("starter", "appetizer", "vorspeise"),
    ("breakfast", "frühstück"),
    (),  # All others
    ("dessert", "nachtisch", "nachspeise"),
    ("sauce", "dip", "soße"),
    ("drink", "getränk"),
    ("cocktail",),
)
NO_CATEGORY = "No category"

MAX_KEEPS_DAYS = 3650

# How many options of a choice can be picked
ONE = "one"
ANY = "any"


@dataclass
class Ingredient:
    item: str
    amount: float | None = None
    unit: str | None = None
    note: str = ""
    optional: bool = False
    # The names of the choice it belongs to and of the option, which is the item if left out.
    # Several ingredients can form one option.
    choice: str = ""
    option: str = ""
    item_id: int | None = None


@dataclass
class Choice:
    """Ingredients to pick from, such as rice or baguette as a side."""

    name: str
    pick: str = ONE
    optional: bool = False
    # A total that the picked options share evenly. Without it, each has its own amount.
    amount: float | None = None
    unit: str | None = None


@dataclass
class Step:
    text: str
    timer_minutes: float | None = None
    # The step is only needed with this option.
    option: str = ""
    # Its place in the whole recipe. It stays the same when steps before it are not needed.
    number: int = 0


@dataclass
class Recipe:
    title: str
    servings: float
    description: str = ""
    category: str = ""
    source: str = ""
    # How long it lasts in the fridge after cooking. Sides such as rice are cooked fresh.
    keeps_days: int | None = None
    tags: list[str] = field(default_factory=list)
    ingredients: list[Ingredient] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    choices: list[Choice] = field(default_factory=list)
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
    # How much of the amount there is not, in the item's unit
    short: float = 0


# How much of each item is meant for other meals, in the item's unit
type Reserved = dict[int, float]


def recipe_list(db: Connection) -> list[dict]:
    """Return title, category, servings and tags of all recipes."""
    tags: dict[int, list[str]] = {}
    for row in db.execute("SELECT recipe_id, tag FROM recipe_tag ORDER BY tag"):
        tags.setdefault(row["recipe_id"], []).append(row["tag"])
    rows = db.execute("SELECT id, title, category, servings, description FROM recipe ORDER BY key")
    return [{**dict(row), "tags": tags.get(row["id"], [])} for row in rows]


def with_choices(db: Connection) -> set[int]:
    """Return the ids of the recipes that have something to choose."""
    return {row["recipe_id"] for row in db.execute("SELECT recipe_id FROM recipe_choice")}


def by_category(rows: list[dict]) -> list[tuple[str, list[dict]]]:
    """Group rows of the list: what makes a meal first, cocktails last."""
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(row["category"] or NO_CATEGORY, []).append(row)
    return sorted(groups.items(), key=lambda group: (_category_rank(group[0]), group[0].casefold()))


def _category_rank(category: str) -> int:
    keys = {name_key(category), name_key(category).removesuffix("s")}
    ranks = (rank for rank, names in enumerate(CATEGORY_ORDER) if keys & set(names))
    return next(ranks, CATEGORY_ORDER.index(()))


def get_recipe(db: Connection, recipe_id: int) -> Recipe:
    row = db.execute("SELECT * FROM recipe WHERE id = ?", (recipe_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"There is no recipe with id {recipe_id}.")
    choices = [
        Choice(line["name"], line["pick"], bool(line["optional"]), line["amount"], line["unit"])
        for line in db.execute(
            "SELECT * FROM recipe_choice WHERE recipe_id = ? ORDER BY position", (recipe_id,)
        )
    ]
    return Recipe(
        id=row["id"],
        title=row["title"],
        description=row["description"],
        category=row["category"],
        servings=row["servings"],
        source=row["source"],
        keeps_days=row["keeps_days"],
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
                choice="" if line["choice"] is None else choices[line["choice"]].name,
                option=line["option"],
            )
            for line in db.execute(
                """SELECT recipe_ingredient.*, item.name FROM recipe_ingredient
                JOIN item ON item.id = item_id WHERE recipe_id = ? ORDER BY position""",
                (recipe_id,),
            )
        ],
        steps=[
            Step(line["text"], line["timer_minutes"], line["option"], line["position"] + 1)
            for line in db.execute(
                "SELECT * FROM recipe_step WHERE recipe_id = ? ORDER BY position", (recipe_id,)
            )
        ],
        choices=choices,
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
        choices=[
            replace(choice, amount=None if choice.amount is None else choice.amount * factor)
            for choice in recipe.choices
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
    if recipe.keeps_days is not None and not 1 <= recipe.keeps_days <= MAX_KEEPS_DAYS:
        raise KitchenError(f"A recipe keeps for 1 to {MAX_KEEPS_DAYS} days, or leave it empty.")
    if unknown := unknown_items(db, recipe):
        raise KitchenError(unknown_items_message(db, unknown))

    choices = _clean_choices(recipe.choices)
    lines = _clean_options(db, choices, recipe.ingredients)
    positions = {choice.name: position for position, choice in enumerate(choices)}
    ingredients = []
    for line in lines:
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
                positions.get(line.choice),
                line.option,
            )
        )
    # A step may name an option the way it was entered, or by the item's name.
    option_names = {name_key(line.option): line.option for line in lines if line.choice}
    for entered, line in zip(recipe.ingredients, lines, strict=True):
        if line.choice:
            option_names.setdefault(name_key(entered.option or entered.item), line.option)
    steps = []
    for step in recipe.steps:
        if not step.text.strip():
            continue
        if step.timer_minutes is not None and check_amount(step.timer_minutes, "A timer") == 0:
            raise KitchenError("A timer must be longer than 0 minutes.")
        option = option_names.get(name_key(step.option), "")
        if step.option.strip() and not option:
            raise KitchenError(f"A step is for '{step.option}', but no choice has this option.")
        steps.append((step.text.strip(), step.timer_minutes, option))

    values = (
        name_key(title),
        title,
        recipe.description.strip(),
        " ".join(recipe.category.split()),
        recipe.servings,
        recipe.source.strip(),
        recipe.keeps_days,
    )
    if recipe.id is None:
        recipe_id = db.execute(
            """INSERT INTO recipe (key, title, description, category, servings, source, keeps_days)
            VALUES (?, ?, ?, ?, ?, ?, ?)""",
            values,
        ).lastrowid
    else:
        recipe_id = recipe.id
        changed = db.execute(
            """UPDATE recipe SET key = ?, title = ?, description = ?, category = ?, servings = ?,
            source = ?, keeps_days = ? WHERE id = ?""",
            (*values, recipe_id),
        ).rowcount
        if not changed:
            raise NotFoundError(f"There is no recipe with id {recipe_id}.")
        for table in ("recipe_tag", "recipe_ingredient", "recipe_step", "recipe_choice"):
            db.execute(f"DELETE FROM {table} WHERE recipe_id = ?", (recipe_id,))
    db.executemany(
        "INSERT INTO recipe_tag VALUES (?, ?)",
        [(recipe_id, tag) for tag in clean_tags(recipe.tags)],
    )
    db.executemany(
        "INSERT INTO recipe_choice VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (recipe_id, position, line.name, line.pick, line.optional, line.amount, line.unit)
            for position, line in enumerate(choices)
        ],
    )
    db.executemany(
        "INSERT INTO recipe_ingredient VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(recipe_id, position, *line) for position, line in enumerate(ingredients)],
    )
    db.executemany(
        "INSERT INTO recipe_step VALUES (?, ?, ?, ?, ?)",
        [(recipe_id, position, *step) for position, step in enumerate(steps)],
    )
    return recipe_id


def _clean_choices(choices: list[Choice]) -> list[Choice]:
    cleaned: dict[str, Choice] = {}
    for choice in choices:
        name = clean_name(choice.name, "The name of a choice")
        if name_key(name) in cleaned:
            raise KitchenError(f"There are two choices with the name '{name}'.")
        if choice.pick not in (ONE, ANY):
            raise KitchenError(f"'{name}': pick must be {ONE} or {ANY}.")
        unit = None
        if choice.amount is not None:
            if choice.pick == ONE:
                raise KitchenError(
                    f"'{name}': only a choice where you can pick several has a total. "
                    "Give each option its own amount."
                )
            if check_amount(choice.amount, f"The total of '{name}'") == 0:
                raise KitchenError(f"The total of '{name}' must be more than 0.")
            unit = normalize_unit(choice.unit or "") or "pcs"
        cleaned[name_key(name)] = replace(choice, name=name, unit=unit)
    return list(cleaned.values())


def _clean_options(
    db: Connection, choices: list[Choice], ingredients: list[Ingredient]
) -> list[Ingredient]:
    """Check how the ingredients belong to the choices, and name every option."""
    by_key = {name_key(choice.name): choice for choice in choices}
    names = {item.id: item.name for item in items(db)}
    owners: dict[str, str] = {}
    cleaned = []
    for line in ingredients:
        if not line.choice.strip():
            if line.option.strip():
                raise KitchenError(f"{line.item} is an option, but its choice is missing.")
            cleaned.append(replace(line, choice="", option=""))
            continue
        choice = by_key.get(name_key(line.choice))
        if choice is None:
            raise KitchenError(f"{line.item}: there is no choice '{line.choice}'.")
        if line.optional:
            raise KitchenError(
                f"{line.item} can't be optional within '{choice.name}'. "
                "Make the whole choice optional instead."
            )
        option = clean_name(line.option.strip() or names[find_item_id(db, line.item)])
        key = name_key(option)
        if owners.setdefault(key, choice.name) != choice.name:
            raise KitchenError(f"Two choices have the option '{option}'. Rename one of them.")
        # Spell an option the same way in all its ingredients.
        option = next((other.option for other in cleaned if name_key(other.option) == key), option)
        if choice.amount is not None:
            if line.amount is not None:
                raise KitchenError(
                    f"{line.item} shares the total of '{choice.name}', so leave out its own amount."
                )
            if any(other.option == option for other in cleaned):
                raise KitchenError(
                    f"'{choice.name}' has a total, so '{option}' can only be one ingredient."
                )
        cleaned.append(replace(line, choice=choice.name, option=option))
    for choice in choices:
        count = list(owners.values()).count(choice.name)
        if count < (1 if choice.optional else 2):
            raise KitchenError(
                f"'{choice.name}' needs an option."
                if choice.optional
                else f"'{choice.name}' needs at least two options, or make it optional."
            )
    return cleaned


def delete_recipe(db: Connection, recipe_id: int) -> None:
    if not db.execute("DELETE FROM recipe WHERE id = ?", (recipe_id,)).rowcount:
        raise NotFoundError(f"There is no recipe with id {recipe_id}.")


def options(recipe: Recipe, choice: Choice) -> dict[str, list[Ingredient]]:
    """Return the ingredients of a choice by option."""
    found: dict[str, list[Ingredient]] = {}
    for line in recipe.ingredients:
        if line.choice == choice.name:
            found.setdefault(line.option, []).append(line)
    return found


def find_option(db: Connection, recipe: Recipe, choice: Choice, name: str) -> str | None:
    """Return the option of a choice with this name, or for the item with this name."""
    found = options(recipe, choice)
    for option in found:
        if name_key(option) == name_key(name):
            return option
    item_id = find_item_id(db, name)
    for option, lines in found.items():
        if item_id is not None and [line.item_id for line in lines] == [item_id]:
            return option
    return None


def picks_by_choice(db: Connection, recipe: Recipe, names: list[str]) -> dict[str, list[str]]:
    """Find the choice that each picked option belongs to."""
    picks: dict[str, list[str]] = {}
    for name in names:
        matches = [
            choice for choice in recipe.choices if find_option(db, recipe, choice, name) is not None
        ]
        # An item that is not an option can only go where several can be picked.
        matches = matches or [choice for choice in recipe.choices if choice.pick == ANY]
        if not matches:
            raise KitchenError(f"'{name}' is not an option of '{recipe.title}'.")
        picks.setdefault(matches[0].name, []).append(name)
    return picks


def known_picks(
    db: Connection, recipe: Recipe, picks: dict[str, list[str]]
) -> tuple[dict[str, list[str]], list[str]]:
    """Leave out picks that are gone, for example after the recipe was edited.

    Also returns the names that are not in the catalog.
    """
    known: dict[str, list[str]] = {}
    unknown = []
    for choice in recipe.choices:
        if choice.name not in picks:
            continue
        names = picks[choice.name]
        found = []
        for name in names:
            if find_option(db, recipe, choice, name) is not None:
                found.append(name)
            elif choice.pick == ANY:
                (unknown if find_item_id(db, name) is None else found).append(name)
        if found or not names:
            known[choice.name] = found[:1] if choice.pick == ONE else found
    return known, unknown


def pick(
    db: Connection,
    recipe: Recipe,
    picks: dict[str, list[str]] | None = None,
    reserved: Reserved | None = None,
) -> Recipe:
    """Return the recipe with only the picked options, and the steps for them.

    Where several can be picked, any other item of the catalog is possible too. For choices
    that are not in picks, this picks what is in stock.
    """
    picks = picks or {}
    all_items = {item.id: item for item in items(db)}
    lines = [line for line in recipe.ingredients if not line.choice]
    picked: set[str] = set()
    for choice in recipe.choices:
        found = options(recipe, choice)
        if choice.name not in picks:
            names = _suggest(db, all_items, choice, found, reserved or {})
        else:
            names = []
            for name in picks[choice.name]:
                option = find_option(db, recipe, choice, name)
                if option is None:
                    if choice.pick == ONE:
                        raise KitchenError(f"'{name}' is not an option of '{choice.name}'.")
                    item = item_by_name(db, name)
                    option = item.name
                    found[option] = [
                        Ingredient(option, item_id=item.id, choice=choice.name, option=option)
                    ]
                if option not in names:
                    names.append(option)
            if choice.pick == ONE and len(names) > 1:
                raise KitchenError(f"Pick only one option of '{choice.name}'.")
        names = [name for name in found if name in names]
        for name in names:
            lines += _share_total(choice, found[name], len(names))
        picked.update(names)
    return replace(
        recipe,
        ingredients=lines,
        steps=[step for step in recipe.steps if not step.option or step.option in picked],
    )


def _share_total(choice: Choice, lines: list[Ingredient], count: int) -> list[Ingredient]:
    if choice.amount is None:
        return lines
    return [replace(line, amount=choice.amount / count, unit=choice.unit) for line in lines]


def _suggest(
    db: Connection,
    all_items: dict[int, Item],
    choice: Choice,
    found: dict[str, list[Ingredient]],
    reserved: Reserved,
) -> list[str]:
    """Pick what is in stock. Of several that fit, one that expires soon goes first."""
    if choice.optional:
        return []

    def rank(name: str, count: int = 1) -> int:
        lines = _share_total(choice, found[name], count)
        return max(
            (ENOUGH, CHECK, MISSING).index(need.status)
            for need in _needs(db, all_items, lines, reserved)
        )

    def expires_on(name: str) -> str:
        dates = [
            entry["expires_on"]
            for line in found[name]
            for entry in stock.entries(db, line.item_id)
            if entry["expires_on"]
        ]
        return min(dates, default="9999")

    if choice.pick == ONE:
        return [min(found, key=lambda name: (rank(name), expires_on(name)))]

    def available(item_id: int) -> bool:
        if not stock.available(db, item_id):
            return False
        planned = reserved.get(item_id, 0)
        return not planned or stock.total(db, item_id) - planned >= stock.SMALLEST_AMOUNT

    in_stock = [name for name in found if all(available(line.item_id) for line in found[name])]
    # Use as many as possible that each cover their share of the total.
    for count in range(len(in_stock), 0, -1):
        enough = [name for name in in_stock if rank(name, count) < 2]
        if len(enough) >= count or (choice.amount is None and enough):
            return enough
    return in_stock or [next(iter(found))]


def needs(db: Connection, recipe: Recipe, reserved: Reserved | None = None) -> list[Need]:
    """Compare a recipe with the stock, one entry per item. Pick from its choices first."""
    return _needs(db, {item.id: item for item in items(db)}, recipe.ingredients, reserved or {})


def is_missing_items(db: Connection, recipe_id: int, reserved: Reserved) -> bool:
    """Whether something it can't do without is missing, with the best picks of its choices."""
    recipe = pick(db, get_recipe(db, recipe_id), reserved=reserved)
    return any(need.status == MISSING and not need.optional for need in needs(db, recipe, reserved))


def _needs(
    db: Connection, all_items: dict[int, Item], lines: list[Ingredient], reserved: Reserved
) -> list[Need]:
    by_item: dict[int, list[Ingredient]] = {}
    for line in lines:
        by_item.setdefault(line.item_id, []).append(line)
    return [
        _need(db, all_items[item_id], group, reserved.get(item_id, 0))
        for item_id, group in by_item.items()
    ]


def use_amount(need: Need) -> tuple[float | None, str]:
    """Return what cooking uses, for packages in g or ml if their size is known."""
    return in_use_unit(need.item, need.amount)


def in_use_unit(item: Item, amount: float | None) -> tuple[float | None, str]:
    if item.has_opened and (size := stock.package_size(item)):
        return amount and amount * size[0], size[1]
    return amount, item.unit


def other_unit(item: Item, line: Ingredient) -> str:
    """Write an amount in pieces also as a weight, and the other way round."""
    if line.amount is None or item.tracking != MEASURED:
        return ""
    if is_weight(line.unit):
        # Without a conversion of its own, the item is not counted in pieces.
        pieces = item.unit if item.unit not in STANDARD_UNITS else "pcs"
        factor = conversion_factor(line.unit, pieces, item.conversions)
        return f"about {format_pieces(line.amount * factor)} {pieces}" if factor else ""
    if line.unit in STANDARD_UNITS:
        return ""
    factor = conversion_factor(line.unit, "g", item.conversions)
    return f"about {format_amount(line.amount * factor)} g" if factor else ""


def _need(db: Connection, item: Item, lines: list[Ingredient], reserved: float) -> Need:
    optional = all(line.optional for line in lines)
    if item.tracking == ESTIMATE:
        level = stock.level(db, item.id)
        status = {stock.PLENTY: ENOUGH, stock.LOW: CHECK, stock.EMPTY: MISSING}[level]
        return Need(item, status, level, optional=optional)

    in_stock = stock.total(db, item.id)
    text = stock.summary(db, item)
    if reserved and in_stock:
        in_stock = max(0, in_stock - reserved)
        planned, unit = in_use_unit(item, reserved)
        text += f", {format_amount(planned)} {unit} planned"
    if item.has_opened:
        return _package_need(item, lines, in_stock, text, optional)
    if item.tracking == STAPLE:
        if in_stock:
            return Need(item, ENOUGH, text, optional=optional)
        reason = "No unopened one left. Check the opened one."
        return Need(item, CHECK, text, reason, optional=optional)

    amount = 0.0
    average = False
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
        average = average or conversion_factor(line.unit, item.unit, []) is None
    status, reason = MISSING, ""
    if in_stock > 0 and in_stock - amount > -stock.SMALLEST_AMOUNT:
        status = ENOUGH
    elif average and in_stock > 0 and in_stock >= amount * CLOSE_CALL:
        status, reason = CHECK, "Just short, but weights are averages. It may be enough."
    short = max(0, amount - in_stock)
    return Need(item, status, text, reason, amount or None, optional, short)


def _package_need(
    item: Item, lines: list[Ingredient], in_stock: float, text: str, optional: bool
) -> Need:
    amount = 0.0
    for line in lines:
        if line.amount is None:
            continue
        factor = conversion_factor(line.unit, item.unit, item.conversions)
        if factor is None:
            # As without tracking the opened one, a closed package counts as enough.
            status = ENOUGH if in_stock >= 1 else CHECK if in_stock else MISSING
            reason = f"No conversion from {line.unit} to {item.unit}." if status == CHECK else ""
            return Need(item, status, text, reason, optional=optional)
        amount += line.amount * factor
    enough = in_stock > 0 and in_stock - amount > -stock.SMALLEST_AMOUNT
    status = ENOUGH if enough else MISSING
    return Need(item, status, text, "", amount or None, optional, max(0, amount - in_stock))
