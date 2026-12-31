"""MCP server that lets AI assistants manage the catalog, stock and recipes."""

from collections.abc import Callable
from dataclasses import replace
from functools import wraps
from sqlite3 import Connection
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import Tool, ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

from . import catalog, cooked, plan, put_away, recipes, shopping, stock
from .database import Database
from .errors import KitchenError
from .units import STANDARD_UNITS, Conversion, format_amount, normalize_unit

INSTRUCTIONS = f"""\
Kitchen holds one household's item catalog, stock, recipes and meal plan.

If this guide names a tool or field that your tools don't have, such as choices in update_recipe,
your list of tools is from an older version. Don't work around it. Ask the user to choose
"Refresh tools list" for this connector in the settings of Claude, and to start a new chat.

Adding a recipe:
1. Rewrite it as the user wants it. Use metric units and short, clear steps. Set servings
   to what one batch really makes: the user usually cooks for 2 to 3 days and likes
   amounts that use up whole packages.
2. Match every ingredient to the catalog with find_items. Put preparation such as "finely
   chopped" in the ingredient's note, not in the item name.
3. Show the user the finished recipe and the items you would add. Save only once they agree.
4. Create missing items with create_items, then save with create_recipe.

Choices are for recipes with variations. Give the recipe a choice, and name it in each
ingredient that belongs to it:
- pick "one", such as a side of rice or baguette. Each option has its own amounts. Several
  ingredients form one option if you give them the same option name.
- pick "any", such as the vegetables in fried rice. Set the choice's amount to the total that
  the picked ones share, and leave out the amounts of its ingredients. Only without a total does
  each have its own amount. List the vegetables that suit the recipe. For the share to be
  compared with the stock, items need a conversion to the unit of the total.
Make a choice optional if the recipe also works without it. For a step that only one option
needs, such as cooking the rice, set the step's option. Before the user cooks, ask what they
pick, and pass it as picks to check_recipe. A planned meal has its picks already.

Items are generic products ("Onion", not "2 chopped onions"), in the language the catalog
already uses. How an item is tracked:
- staple: comes in packages and is kept in reserve, like milk, oil, rice or pasta. Counted in
  closed packages, in a unit such as carton or bottle, plus how much is left of the opened
  one. Add the package size as a conversion, such as 1 pack = 500 g, so that recipes can take
  out exact amounts. Every package counts as this size: a 1 kg bag is 2 packs. min_amount
  counts closed packages only. Turn off track_opened for things like salt or yeast: then
  opening a package takes it out of stock.
- measured: an exact amount, like 10 pcs of onions or 500 g of minced meat.
- estimate: only plenty, low or empty, for things nobody wants to count.
Give every item one of these tags, which group the stock: {", ".join(catalog.CATEGORIES)}.
Add other tags only if none of these fits.
Turn on track_expiry only for things that spoil, mainly meat and dairy.

Units: {", ".join(STANDARD_UNITS)}, or any singular word such as pcs, can, clove or
bunch. Weights and volumes convert by themselves. If a recipe uses another kind of unit than
the item, give the item a conversion, such as 1 pcs = 150 g for onions. Count vegetables and
fruit in pcs. When they were bought by weight, add the weight and, if the user counted them,
the pieces: Kitchen then learns the average weight.

Never take ingredients out of stock on your own. After the user has cooked, propose the
changes from check_recipe and call change_stock once they confirm. If the meal was planned,
then also tick it off with change_meal. If they want to keep cooked servings, such as leftovers or
a sauce, put them into the stock with store_cooked.

If the user moves stock, such as leftovers to the freezer, or corrects an expiry date, use
change_batches. The old date rarely fits after freezing: ask for a new one, or remove it.

The meal plan lists what the user wants to cook, without dates. Planned meals share the stock:
what one needs does not count for the later ones. update_shopping_list puts what they lack on
the user's shopping list in Home Assistant. Tell the user first what you would add.

After shopping, the user has ticked off what they bought. Putting it away:
1. get_purchases returns what is ticked off, with the item, amount and stockroom that Kitchen
   suggests. Old entries may be in stock already: ticked_off_on tells the day.
2. Show the user the list. Ask about amounts that are missing, and match entries without an
   item to the catalog, or create the item. Bought amounts often differ from the list, and
   sometimes it was another item. Ask for the expiry date of items that track it.
3. Once they confirm, call put_away_purchases once with everything. This stores it and takes
   the entries off the list. What they don't want in stock, such as baking paper, goes under
   remove.
Purchases that were never on the list go into the same call, without an entry_id.
"""

READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
CREATE = ToolAnnotations(destructive_hint=False, open_world_hint=False)
CHANGE = ToolAnnotations(destructive_hint=True, open_world_hint=False)

Tracking = Literal["staple", "measured", "estimate"]
Level = Literal["plenty", "low", "empty"]


class Input(BaseModel):
    # A misspelled field must not be dropped without anyone noticing.
    model_config = ConfigDict(extra="forbid")


class ConversionInput(Input):
    """1 unit = amount other_unit, such as 1 carton = 1000 ml."""

    unit: str
    amount: float
    other_unit: str


class ItemInput(Input):
    name: str
    stockroom: Annotated[str, Field(description="Where it is normally kept, from kitchen_setup")]
    tracking: Tracking
    unit: Annotated[str, Field(description="Unit in which stock is counted. For staples: package")]
    tags: Annotated[list[str], Field(description="One from the guide, such as meat")] = []
    aliases: Annotated[
        list[str], Field(description="Other names for it, for example in another language")
    ] = []
    min_amount: Annotated[
        float, Field(description="Staples: restock when fewer unopened packages are left")
    ] = 1
    rebuy_amount: Annotated[float, Field(description="Staples: packages to buy at once")] = 1
    track_opened: Annotated[
        bool, Field(description="Staples: also track how much is left of the opened package")
    ] = True
    track_expiry: bool = False
    conversions: list[ConversionInput] = []


class ItemChanges(Input):
    """Only the fields to change. Lists replace the old list."""

    name: str | None = None
    stockroom: str | None = None
    tracking: Tracking | None = None
    unit: str | None = None
    tags: list[str] | None = None
    aliases: list[str] | None = None
    min_amount: float | None = None
    rebuy_amount: float | None = None
    track_opened: bool | None = None
    track_expiry: bool | None = None
    conversions: list[ConversionInput] | None = None


class IngredientInput(Input):
    item: Annotated[str, Field(description="Name or alias of a catalog item")]
    amount: Annotated[float | None, Field(description="Leave out for 'to taste'")] = None
    unit: Annotated[str | None, Field(description="pcs if left out")] = None
    note: Annotated[str, Field(description="Such as 'finely chopped' or 'for the sauce'")] = ""
    optional: Annotated[bool, Field(description="Not within a choice")] = False
    choice: Annotated[str, Field(description="Name of the choice it belongs to, if any")] = ""
    option: Annotated[
        str,
        Field(
            description="Within a choice: name of the option, the item's name if left out. "
            "Ingredients with the same option are used together"
        ),
    ] = ""


class ChoiceInput(Input):
    """Ingredients to pick from. The ingredients name the choice they belong to."""

    name: Annotated[str, Field(description="Such as Side or Vegetables")]
    pick: Literal["one", "any"]
    optional: Annotated[bool, Field(description="The recipe also works without it")] = False
    amount: Annotated[
        float | None, Field(description="Only with pick any: total that the picked ones share")
    ] = None
    unit: Annotated[str | None, Field(description="Unit of the total")] = None


class StepInput(Input):
    text: str
    timer_minutes: Annotated[
        float | None, Field(description="Only if the step needs a timer. One timer per step")
    ] = None
    option: Annotated[
        str, Field(description="Only if the step is just for one option of a choice: its name")
    ] = ""


KEEPS_DAYS = (
    "Days that cooked servings last in the fridge. Judge by the sauce or meat: sides such as "
    "rice and pasta are cooked fresh. Leave out for drinks and what can't be stored"
)


class RecipeInput(Input):
    title: str
    servings: float
    ingredients: list[IngredientInput]
    steps: list[StepInput]
    choices: list[ChoiceInput] = []
    description: str = ""
    category: Annotated[str, Field(description="Such as Main, Soup, Dessert or Cocktail")] = ""
    tags: list[str] = []
    source: Annotated[str, Field(description="Link or book the recipe comes from")] = ""
    keeps_days: Annotated[int | None, Field(description=KEEPS_DAYS)] = None


class RecipeChanges(Input):
    """Only the fields to change. Lists replace the whole old list."""

    title: str | None = None
    servings: Annotated[
        float | None, Field(description="Does not rescale the ingredients: send those too")
    ] = None
    ingredients: list[IngredientInput] | None = None
    steps: list[StepInput] | None = None
    choices: list[ChoiceInput] | None = None
    description: str | None = None
    category: str | None = None
    tags: list[str] | None = None
    source: str | None = None
    keeps_days: Annotated[int | None, Field(description=f"{KEEPS_DAYS}. 0 removes it")] = None


class StockChange(Input):
    item: Annotated[str, Field(description="Name or alias of a catalog item")]
    action: Annotated[
        Literal["add", "use", "set", "open", "set_opened"],
        Field(
            description="set corrects the total after counting (staples: closed packages), or "
            "sets the level. open opens a closed package of a staple. set_opened sets how much "
            "is left of the opened one, 0 if it is empty"
        ),
    ]
    amount: Annotated[
        float | None,
        Field(description="For staple and measured items. Not with open. 0.5 pack is half of it"),
    ] = None
    unit: Annotated[str | None, Field(description="The item's own unit if left out")] = None
    pieces: Annotated[
        float | None,
        Field(description="With add by weight, for items in pcs: how many the user counted"),
    ] = None
    level: Annotated[Level | None, Field(description="For estimated items, with set")] = None
    stockroom: Annotated[
        str | None, Field(description="Only if it differs from the item's stockroom")
    ] = None
    expires_on: Annotated[str | None, Field(description="With add, as 2026-12-31")] = None


class BatchChange(Input):
    batch_id: Annotated[int, Field(description="From get_stock")]
    stockroom: Annotated[str | None, Field(description="Where it is now")] = None
    expires_on: Annotated[
        str | None, Field(description="As 2026-12-31. Empty text removes the date")
    ] = None
    amount: Annotated[
        float | None,
        Field(description="Only if a part of the batch changes, such as 4 of 8 servings"),
    ] = None
    unit: Annotated[str | None, Field(description="The item's own unit if left out")] = None


class PurchaseInput(Input):
    """Something the user bought. With an entry_id, what you leave out is as suggested."""

    entry_id: Annotated[
        str | None,
        Field(
            description="From get_purchases. Leave out if it was not on the list. Use it twice to "
            "split an entry, for example between two stockrooms"
        ),
    ] = None
    item: Annotated[
        str | None,
        Field(
            description="Name or alias of a catalog item. Needed without entry_id, or if the user "
            "bought something else than suggested"
        ),
    ] = None
    amount: Annotated[
        float | None,
        Field(description="What was really bought. Needed if none is suggested or item is given"),
    ] = None
    unit: Annotated[str | None, Field(description="The item's own unit if left out")] = None
    pieces: Annotated[
        float | None,
        Field(description="If bought by weight, for items in pcs: how many the user counted"),
    ] = None
    level: Annotated[
        Literal["plenty", "low"] | None,
        Field(description="Only for estimated items, plenty if left out"),
    ] = None
    stockroom: Annotated[
        str | None,
        Field(description="Only if it differs from the item's stockroom, or if it has none yet"),
    ] = None
    expires_on: Annotated[str | None, Field(description="As 2026-12-31")] = None


def simplify_schema(schema: Any, definitions: dict[str, Any]) -> Any:
    """Write a tool's input schema so that it survives the way through Home Assistant.

    Home Assistant converts schemas to its own format and back. On the way it drops
    references to definitions, and the type of numbers, but it keeps descriptions.
    """
    if isinstance(schema, list):
        return [simplify_schema(part, definitions) for part in schema]
    if not isinstance(schema, dict):
        return schema
    if reference := schema.get("$ref"):
        definition = definitions[reference.removeprefix("#/$defs/")]
        return simplify_schema(
            definition | {k: v for k, v in schema.items() if k != "$ref"}, definitions
        )
    simple = {
        key: {name: simplify_schema(part, definitions) for name, part in value.items()}
        if key == "properties"
        else simplify_schema(value, definitions)
        for key, value in schema.items()
        if key != "$defs" and not (key == "title" and isinstance(value, str))
    }
    kinds = {simple.get("type"), *(part.get("type") for part in simple.get("anyOf", []))}
    if kinds & {"number", "integer"}:
        simple["description"] = f"Number. {simple.get('description', '')}".strip()
    return simple


class KitchenServer(MCPServer):
    async def list_tools(self) -> list[Tool]:
        tools = await super().list_tools()
        return [
            tool.model_copy(
                update={
                    "input_schema": simplify_schema(
                        tool.input_schema, tool.input_schema.get("$defs", {})
                    )
                }
            )
            for tool in tools
        ]


def create_server(database: Database, version: str) -> MCPServer:
    server = KitchenServer(
        "kitchen", title="Kitchen", version=version, instructions=INSTRUCTIONS, log_level=None
    )

    def tool(annotations: ToolAnnotations) -> Callable:
        """Register a tool whose expected errors reach the assistant."""

        def decorator(function: Callable) -> Callable:
            @wraps(function)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                try:
                    return function(*args, **kwargs)
                except KitchenError as error:
                    unchanged = "" if annotations is READ else " Nothing was changed."
                    raise ToolError(f"{error}{unchanged}") from error

            return server.tool(annotations=annotations, structured_output=False)(wrapper)

        return decorator

    @tool(READ)
    def kitchen_setup() -> dict[str, Any]:
        """Call this first: how to use Kitchen, its stockrooms, and the tags in use."""
        with database.connect() as db:
            all_recipes = recipes.recipe_list(db)
            return {
                # Home Assistant does not pass on the instructions of an MCP server.
                "guide": INSTRUCTIONS,
                "stockrooms": [room["name"] for room in catalog.stockrooms(db)],
                "item_tags": sorted({tag for item in catalog.items(db) for tag in item.tags}),
                "recipe_tags": sorted({tag for recipe in all_recipes for tag in recipe["tags"]}),
                "recipe_categories": sorted({recipe["category"] for recipe in all_recipes} - {""}),
            }

    @tool(READ)
    def find_items(names: list[str] | None = None, tag: str | None = None) -> dict[str, Any]:
        """Look up catalog items by name or alias, or list all of them.

        Pass every ingredient of a recipe at once. Names that are not in the catalog are
        returned under not_found, with similar items that may be the same thing.
        """
        with database.connect() as db:
            not_found = []
            if names is None:
                found = catalog.items(db)
            else:
                found = []
                for name in names:
                    item_id = catalog.find_item_id(db, name)
                    if item_id is None:
                        similar = catalog.similar_names(db, name)
                        not_found.append({"name": name, "similar": similar})
                    elif item_id not in [item.id for item in found]:
                        found.append(catalog.get_item(db, item_id))
            if tag:
                found = [item for item in found if tag.lower() in item.tags]
            return {"items": [item_data(item) for item in found], "not_found": not_found}

    @tool(CREATE)
    def create_items(items: list[ItemInput]) -> dict[str, Any]:
        """Add items to the catalog. Either all of them are added or none."""
        with database.connect() as db:
            ids = [catalog.save_item(db, to_item(item)) for item in items]
            return {"created": [item_data(catalog.get_item(db, item_id)) for item_id in ids]}

    @tool(CHANGE)
    def update_item(name: str, changes: ItemChanges) -> dict[str, Any]:
        """Change a catalog item."""
        with database.connect() as db:
            item = replace(catalog.item_by_name(db, name), **changed_fields(changes))
            catalog.save_item(db, item)
            return item_data(catalog.get_item(db, item.id))

    @tool(CHANGE)
    def delete_item(name: str) -> str:
        """Delete a catalog item and its stock. Not possible while a recipe uses it."""
        with database.connect() as db:
            item = catalog.item_by_name(db, name)
            catalog.delete_item(db, item.id)
            return f"Deleted '{item.name}'."

    @tool(READ)
    def list_recipes(
        search: str | None = None,
        tag: str | None = None,
        category: str | None = None,
        nothing_missing: Annotated[
            bool,
            Field(description="Only what the stock is enough for, after what is planned already"),
        ] = False,
    ) -> dict[str, Any]:
        """List recipes without ingredients and steps. The search looks at titles."""
        with database.connect() as db:
            with_choices = recipes.with_choices(db)
            reserved = plan.reserved(db) if nothing_missing else {}
            return {
                "recipes": [
                    recipe | {"has_choices": recipe["id"] in with_choices}
                    for recipe in recipes.recipe_list(db)
                    if (not search or search.casefold() in recipe["title"].casefold())
                    and (not tag or tag.lower() in recipe["tags"])
                    and (not category or category.casefold() == recipe["category"].casefold())
                    and not (
                        nothing_missing and recipes.is_missing_items(db, recipe["id"], reserved)
                    )
                ]
            }

    @tool(READ)
    def get_recipe(recipe_id: int, servings: float | None = None) -> dict[str, Any]:
        """Get a whole recipe, scaled if you pass servings."""
        with database.connect() as db:
            recipe = recipes.get_recipe(db, recipe_id)
            return recipe_data(recipes.scale(recipe, servings) if servings else recipe)

    @tool(CREATE)
    def create_recipe(recipe: RecipeInput) -> dict[str, Any]:
        """Save a new recipe. All ingredients must be in the catalog already."""
        with database.connect() as db:
            new = recipes.Recipe(**recipe_fields(recipe.model_dump()))
            return recipe_data(recipes.get_recipe(db, recipes.save_recipe(db, new)))

    @tool(CHANGE)
    def update_recipe(recipe_id: int, changes: RecipeChanges) -> dict[str, Any]:
        """Change a recipe. Get it first if you change ingredients, choices or steps.

        Send the ingredients and steps back with their choice and option.
        """
        with database.connect() as db:
            fields = recipe_fields(changes.model_dump(exclude_none=True))
            if fields.get("keeps_days") == 0:
                fields["keeps_days"] = None
            recipes.save_recipe(db, replace(recipes.get_recipe(db, recipe_id), **fields))
            return recipe_data(recipes.get_recipe(db, recipe_id))

    @tool(CHANGE)
    def delete_recipe(recipe_id: int) -> str:
        """Delete a recipe for good."""
        with database.connect() as db:
            title = recipes.get_recipe(db, recipe_id).title
            recipes.delete_recipe(db, recipe_id)
            return f"Deleted '{title}'."

    @tool(READ)
    def check_recipe(
        recipe_id: int,
        servings: float | None = None,
        picks: Annotated[
            list[str] | None,
            Field(
                description="Options the user picked from the recipe's choices. Where any can be "
                "picked, other catalog items work too"
            ),
        ] = None,
        meal_id: Annotated[
            int | None,
            Field(description="From get_meal_plan. If left out, the first planned one of it"),
        ] = None,
    ) -> dict[str, Any]:
        """Compare a recipe with the stock that the planned meals leave.

        If the recipe is planned, servings and picks are those of the meal unless you pass others,
        and only the meals before it count. For choices without picks, Kitchen picks what is in
        stock. "choices" shows what is picked and what else there is.

        Status "check" means that the user has to look, for the given reason. "uses" is what
        cooking takes out of stock, in the given unit.
        """
        with database.connect() as db:
            recipe = recipes.get_recipe(db, recipe_id)
            by_choice = recipes.picks_by_choice(db, recipe, picks or [])
            if meal_id is not None and planned(db, meal_id).recipe.id != recipe_id:
                raise KitchenError(f"Meal {meal_id} is not for '{recipe.title}'.")
            meal = plan.find(db, recipe_id, meal_id)
            if meal:
                servings = servings or meal.recipe.servings
                by_choice = {
                    choice.name: list(recipes.options(meal.recipe, choice))
                    for choice in recipe.choices
                } | by_choice
            reserved = plan.reserved(db, before=meal.id if meal else None)
            whole = recipes.scale(recipe, servings) if servings else recipe
            recipe = recipes.pick(db, whole, by_choice, reserved)
            needs = [
                (need, *recipes.use_amount(need)) for need in recipes.needs(db, recipe, reserved)
            ]
            in_stock = {
                need.item.name: need.in_stock for need in recipes.needs(db, whole, reserved)
            }
            return {
                "title": recipe.title,
                "meal_id": meal.id if meal else None,
                "servings": recipe.servings,
                "items": [
                    {
                        "item": need.item.name,
                        "tracking": need.item.tracking,
                        "status": need.status,
                        "reason": need.reason,
                        "in_stock": need.in_stock,
                        "uses": rounded(amount),
                        "unit": unit,
                        "optional": need.optional,
                    }
                    for need, amount, unit in needs
                ],
                "choices": [
                    {
                        "name": choice.name,
                        "picked": list(recipes.options(recipe, choice)),
                        "not_picked": [
                            {
                                "option": option,
                                "in_stock": {line.item: in_stock[line.item] for line in lines},
                            }
                            for option, lines in recipes.options(whole, choice).items()
                            if option not in recipes.options(recipe, choice)
                        ],
                    }
                    for choice in recipe.choices
                ],
            }

    @tool(READ)
    def get_meal_plan() -> dict[str, Any]:
        """List the planned meals, whether the stock is enough for all of them, and what to buy.

        In to_buy, needed is false if the user has to decide, for the given reason.
        """
        with database.connect() as db:
            meals = plan.meals(db)
            return {
                "meals": [meal_data(meal) for meal in meals],
                "to_buy": [purchase_data(line) for line in shopping.to_buy(meals)],
                "cooked_last": [
                    {
                        "title": row["title"],
                        "servings": row["servings"],
                        "cooked_at": row["cooked_at"],
                    }
                    for row in plan.cooked(db)
                ],
            }

    @tool(CREATE)
    def plan_meal(
        recipe_id: int,
        servings: Annotated[
            float | None, Field(description="Those of the recipe if left out")
        ] = None,
        picks: Annotated[
            list[str] | None,
            Field(description="As in check_recipe. If left out, Kitchen picks what is in stock"),
        ] = None,
    ) -> dict[str, Any]:
        """Add a recipe to the meal plan."""
        with database.connect() as db:
            by_choice = recipes.picks_by_choice(db, recipes.get_recipe(db, recipe_id), picks or [])
            return planned_meal(db, plan.add(db, recipe_id, servings, by_choice))

    @tool(CHANGE)
    def change_meal(
        meal_id: Annotated[int, Field(description="From get_meal_plan, not the recipe's id")],
        action: Annotated[
            Literal["update", "cooked", "remove"],
            Field(
                description="update sets the servings or picks. cooked ticks the meal off, but "
                "takes nothing out of stock"
            ),
        ],
        servings: float | None = None,
        picks: Annotated[
            list[str] | None,
            Field(
                description="As in check_recipe. Choices that you name no option of stay as they "
                "are. An empty list leaves out all optional choices"
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Change a planned meal, tick it off after cooking, or remove it."""
        with database.connect() as db:
            meal = planned(db, meal_id)
            if action == "remove":
                plan.remove(db, meal_id)
                return {"removed": meal.recipe.title}
            servings = servings or meal.recipe.servings
            if action == "cooked":
                plan.finish(db, meal_id, recipes.scale(meal.recipe, servings).servings)
                return {"cooked": meal.recipe.title}
            recipe = recipes.get_recipe(db, meal.recipe.id)
            if picks == []:
                by_choice = {choice.name: [] for choice in recipe.choices if choice.optional}
            else:
                by_choice = recipes.picks_by_choice(db, recipe, picks or [])
            plan.update(db, meal_id, servings, by_choice)
            return planned_meal(db, meal_id)

    @tool(CHANGE)
    def update_shopping_list(
        items: Annotated[
            list[str] | None,
            Field(description="Items from to_buy of get_meal_plan. If left out, all needed ones"),
        ] = None,
    ) -> dict[str, Any]:
        """Put what the planned meals lack on the shopping list in Home Assistant.

        Items that are on the list with a smaller quantity are corrected, never added twice.
        """
        entity_id, name = shopping.require_list(database)
        purchases = shopping.missing(database, entity_id)
        if items is None:
            wanted = [line for line in purchases if line.needed]
        else:
            with database.connect() as db:
                ids = {catalog.item_by_name(db, item).id for item in items}
            wanted = [line for line in purchases if line.item.id in ids]
            if len(wanted) < len(ids):
                raise KitchenError("Only items that the planned meals lack can be added.")
        new = [line for line in wanted if not line.listed]
        shopping.put_on_list(entity_id, new)
        return {
            "shopping_list": name,
            "added_or_corrected": [purchase_data(line) for line in new],
            "already_listed": [line.item.name for line in wanted if line.listed],
        }

    @tool(READ)
    def get_purchases() -> dict[str, Any]:
        """List what is ticked off on the shopping list, but not put away into the stock yet.

        Each entry has the item, amount and stockroom that Kitchen suggests. An item of null
        means that the catalog has no such item; similar ones may be meant. An amount of null
        means that you have to ask, except for estimated items, which get a level. A stockroom
        of null means that the item has none yet: ask, and the answer becomes its usual one.
        """
        entity_id, name = shopping.require_list(database)
        bought = put_away.ticked_off(database, entity_id)
        return {"shopping_list": name, "purchases": [bought_data(line) for line in bought]}

    @tool(CHANGE)
    def put_away_purchases(
        store: Annotated[
            list[PurchaseInput], Field(description="What goes into the stock. May be empty")
        ],
        remove: Annotated[
            list[str] | None,
            Field(description="entry_ids to take off the shopping list without storing anything"),
        ] = None,
    ) -> dict[str, Any]:
        """Store what the user bought, and take it off the shopping list.

        Either everything is stored or nothing. To store an entry as get_purchases suggests,
        pass only its entry_id. Entries that you don't mention stay on the list. Ask the user
        to confirm first.
        """
        suggested = {}
        if any(line.entry_id and line.item is None for line in store):
            entity_id, _ = shopping.require_list(database)
            suggested = {line.entry.uid: line for line in put_away.ticked_off(database, entity_id)}
        purchases = [to_purchase(line, suggested) for line in store]
        result = put_away.put_away(database, purchases, remove or [])
        data = {
            "stored": [
                {"item": line.item.name, "stockroom": line.stockroom, "in_stock": line.in_stock}
                for line in result.stored
            ],
            "removed": [entry.name for entry in result.removed],
        }
        if result.list_error:
            data["note"] = (
                f"Everything is stored, but the entries are still on the list. {result.list_error} "
                "Kitchen takes them off later. Do not store them again."
            )
        return data

    @tool(READ)
    def get_stock(
        stockroom: str | None = None, tag: str | None = None, attention_only: bool = False
    ) -> dict[str, Any]:
        """List what is in stock.

        attention_only returns what is low, has run out, has expired or expires soon. Batches
        are parts of the same item with different dates. The dates outside are the earliest.
        """
        with database.connect() as db:
            if stockroom:
                catalog.stockroom_id(db, stockroom)
            batches: dict[tuple[int, str], list[dict]] = {}
            for entry in stock.entries(db):
                key = (entry["item_id"], entry["stockroom"])
                batches.setdefault(key, []).append(entry)
            return {
                "stock": [
                    {
                        "item": row["item"].name,
                        "stockroom": row["stockroom"],
                        "tracking": row["item"].tracking,
                        "in_stock": stock.describe(
                            row["item"], row["amount"], row["level"], row["opened"]
                        ),
                        "low": row["low"],
                        "expires_on": row["expires_on"],
                        "expired": row["expired"],
                        "opened_on": row["opened_on"],
                        "cooked_on": row["cooked_on"],
                        "batches": [
                            batch_data(row["item"], entry)
                            for entry in batches.get((row["item"].id, row["stockroom"]), [])
                        ],
                    }
                    for row in stock.overview(db)
                    if (not stockroom or row["stockroom"].casefold() == stockroom.casefold())
                    and (not tag or tag.lower() in row["item"].tags)
                    and (not attention_only or row["low"] or row["expires_soon"])
                ]
            }

    @tool(CREATE)
    def store_cooked(
        recipe_id: int,
        servings: float,
        stockroom: Annotated[
            str | None, Field(description="Where it was stored last time, or the fridge")
        ] = None,
        cooked_on: Annotated[str | None, Field(description="As 2026-12-31, or today")] = None,
        expires_on: Annotated[
            str | None,
            Field(
                description="As 2026-12-31. If left out, it follows from the recipe's keeps_days, "
                "but only in the fridge"
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Put cooked servings of a recipe into the stock.

        They get an item of their own in the catalog. This takes no ingredients out of stock.
        """
        with database.connect() as db:
            recipe = recipes.get_recipe(db, recipe_id)
            expires_on = expires_on or cooked.expiry(db, recipe, stockroom, cooked_on)
            item = cooked.store(db, recipe, servings, stockroom, cooked_on, expires_on)
            return {
                "item": item.name,
                "in_stock": stock.summary(db, item),
                "expires_on": expires_on,
            }

    @tool(CHANGE)
    def change_stock(changes: list[StockChange]) -> dict[str, Any]:
        """Add, use or correct stock. Either all changes are made or none."""
        with database.connect() as db:
            results = []
            for change in changes:
                item = catalog.item_by_name(db, change.item)
                missing = apply_change(db, item, change)
                item = catalog.get_item(db, item.id)
                result = {"item": item.name, "in_stock": stock.summary(db, item)}
                if missing:
                    result["note"] = (
                        "The recorded stock was "
                        f"{format_amount(missing)} {item.unit} too small for this."
                    )
                results.append(result)
            return {"changed": results}

    @tool(CHANGE)
    def change_batches(changes: list[BatchChange]) -> dict[str, Any]:
        """Move stock to another stockroom, or correct its expiry date.

        Either all changes are made or none.
        """
        with database.connect() as db:
            found = {}
            for change in changes:
                if change.stockroom is None and change.expires_on is None:
                    raise KitchenError("Each change needs a stockroom or an expires_on.")
                item = stock.move(
                    db,
                    change.batch_id,
                    change.amount,
                    normalize_unit(change.unit or ""),
                    change.stockroom,
                    change.expires_on,
                )
                found[item.id] = item
            return {
                "changed": [
                    {
                        "item": item.name,
                        "batches": [
                            {"stockroom": entry["stockroom"]} | batch_data(item, entry)
                            for entry in stock.entries(db, item.id)
                        ],
                    }
                    for item in found.values()
                ]
            }

    return server


def batch_data(item: catalog.Item, entry: dict) -> dict[str, Any]:
    """Describe a stock entry, with only the dates that it has."""
    if entry["opened"]:
        text = stock.describe(item, 0, None, entry["amount"])
    else:
        text = stock.describe(item, entry["amount"], entry["level"])
    dates = {name: entry[name] for name in ("expires_on", "opened_on", "cooked_on") if entry[name]}
    return {"batch_id": entry["id"], "in_stock": text} | dates


def apply_change(db: Connection, item: catalog.Item, change: StockChange) -> float:
    """Make the change and return how much was missing from the recorded stock."""
    if change.level is not None:
        if change.action != "set" or change.amount is not None:
            raise KitchenError(f"'{item.name}': use a level only with set and without an amount.")
        stock.set_level(db, item, change.level, change.stockroom)
        return 0
    if change.pieces is not None and change.action != "add":
        raise KitchenError(f"'{item.name}': pieces are only possible with add.")
    if change.action == "open":
        if change.amount not in (None, 1):
            raise KitchenError(f"'{item.name}': only one package can be opened at a time.")
        return stock.open_package(db, item, change.stockroom)
    if change.amount is None:
        raise KitchenError(f"'{item.name}': the amount or level is missing.")
    if change.expires_on and change.action != "add":
        raise KitchenError(f"'{item.name}': an expiry date is only possible with add.")
    unit = normalize_unit(change.unit or "")
    if change.pieces is not None:
        stock.add_weighed(
            db, item, change.amount, unit, change.pieces, change.stockroom, change.expires_on
        )
    elif change.action == "set_opened":
        stock.set_opened(db, item, change.amount, unit, change.stockroom)
    elif change.action == "add":
        stock.add(db, item, change.amount, unit, change.stockroom, change.expires_on)
    elif change.action == "set":
        stock.set_total(db, item, change.amount, unit, change.stockroom)
    else:
        return stock.use(db, item, change.amount, unit, change.stockroom)
    return 0


def planned(db: Connection, meal_id: int) -> plan.Meal:
    for meal in plan.meals(db):
        if meal.id == meal_id:
            return meal
    raise KitchenError(f"There is no planned meal with id {meal_id}.")


def planned_meal(db: Connection, meal_id: int) -> dict[str, Any]:
    return meal_data(planned(db, meal_id))


def meal_data(meal: plan.Meal) -> dict[str, Any]:
    return {
        "meal_id": meal.id,
        "recipe_id": meal.recipe.id,
        "title": meal.recipe.title,
        "servings": meal.recipe.servings,
        "picked": list(
            dict.fromkeys(line.option for line in meal.recipe.ingredients if line.option)
        ),
        "possible": not meal.missing,
        "missing": meal.missing,
        "check": meal.check,
    }


def bought_data(line: put_away.Bought) -> dict[str, Any]:
    data = {
        "entry_id": line.entry.uid,
        "entry": line.entry.name,
        "quantity": line.entry.quantity,
        "ticked_off_on": line.entry.completed[:10],
    }
    if line.item is None:
        return data | {"item": None, "similar": line.similar}
    return data | {
        "item": line.item.name,
        "tracking": line.item.tracking,
        "amount": rounded(line.amount),
        "unit": line.item.unit,
        "stockroom": line.item.stockroom if line.item.has_stockroom else None,
        "track_expiry": line.item.track_expiry,
    }


def to_purchase(line: PurchaseInput, suggested: dict[str, put_away.Bought]) -> put_away.Purchase:
    item, amount, unit = line.item, line.amount, line.unit
    if item is None:
        if line.entry_id is None:
            raise KitchenError("Each purchase needs an entry_id or an item.")
        if line.entry_id not in suggested:
            raise KitchenError(
                f"'{line.entry_id}' is not ticked off on the shopping list anymore, or was put "
                "away already. Call get_purchases again."
            )
        bought = suggested[line.entry_id]
        if bought.item is None:
            raise KitchenError(f"'{bought.entry.name}' is not in the item catalog. Pass an item.")
        item = bought.item.name
        if amount is None:
            if unit or line.pieces is not None:
                raise KitchenError(f"'{item}': a unit or pieces need an amount.")
            amount = bought.amount
    return put_away.Purchase(
        item=item,
        amount=amount,
        unit=unit or "",
        pieces=line.pieces,
        level=line.level or stock.PLENTY,
        stockroom=line.stockroom or "",
        expires_on=line.expires_on,
        uid=line.entry_id or "",
    )


def purchase_data(line: shopping.Purchase) -> dict[str, Any]:
    return {
        "item": line.item.name,
        "quantity": line.quantity,
        "needed": line.needed,
        "reason": line.reason,
        "for": line.meals,
    }


def rounded(amount: float | None) -> float | None:
    return None if amount is None else round(amount, 3)


def to_item(data: ItemInput) -> catalog.Item:
    fields = data.model_dump()
    fields["conversions"] = [Conversion(**conversion) for conversion in fields["conversions"]]
    return catalog.Item(**fields)


def changed_fields(changes: ItemChanges) -> dict[str, Any]:
    fields = changes.model_dump(exclude_none=True)
    if "conversions" in fields:
        fields["conversions"] = [Conversion(**conversion) for conversion in fields["conversions"]]
    return fields


def recipe_fields(fields: dict[str, Any]) -> dict[str, Any]:
    if "ingredients" in fields:
        fields["ingredients"] = [recipes.Ingredient(**line) for line in fields["ingredients"]]
    if "steps" in fields:
        fields["steps"] = [recipes.Step(**step) for step in fields["steps"]]
    if "choices" in fields:
        fields["choices"] = [recipes.Choice(**choice) for choice in fields["choices"]]
    return fields


def item_data(item: catalog.Item) -> dict[str, Any]:
    data = {
        "name": item.name,
        "stockroom": item.stockroom,
        "tracking": item.tracking,
        "unit": item.unit,
        "tags": item.tags,
        "aliases": item.aliases,
        "track_expiry": item.track_expiry,
        "conversions": [conversion._asdict() for conversion in item.conversions],
    }
    if item.tracking == catalog.STAPLE:
        data |= {
            "min_amount": item.min_amount,
            "rebuy_amount": item.rebuy_amount,
            "track_opened": item.track_opened,
        }
    return data


def recipe_data(recipe: recipes.Recipe) -> dict[str, Any]:
    return {
        "id": recipe.id,
        "title": recipe.title,
        "description": recipe.description,
        "category": recipe.category,
        "tags": recipe.tags,
        "servings": recipe.servings,
        "source": recipe.source,
        "keeps_days": recipe.keeps_days,
        "ingredients": [
            {
                "item": line.item,
                "amount": rounded(line.amount),
                "unit": line.unit,
                "note": line.note,
                "optional": line.optional,
            }
            | ({"choice": line.choice, "option": line.option} if line.choice else {})
            for line in recipe.ingredients
        ],
        "choices": [
            {
                "name": choice.name,
                "pick": choice.pick,
                "optional": choice.optional,
                "amount": rounded(choice.amount),
                "unit": choice.unit,
            }
            for choice in recipe.choices
        ],
        "steps": [
            {"text": step.text, "timer_minutes": step.timer_minutes}
            | ({"option": step.option} if step.option else {})
            for step in recipe.steps
        ],
    }
