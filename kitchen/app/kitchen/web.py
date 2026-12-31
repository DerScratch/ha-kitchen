"""Web UI, served inside Home Assistant through ingress, and the MCP server next to it."""

import asyncio
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.datastructures import FormData
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.templating import Jinja2Templates

from . import catalog, cooked, plan, put_away, recipes, shopping, stock, supervisor, timers
from .access import MCP_PATH, RestrictAccess
from .assistant import create_server
from .catalog import Item
from .database import Database
from .discovery import announce
from .errors import KitchenError, NotFoundError
from .recipes import Choice, Ingredient, Recipe, Step
from .units import (
    COMMON_UNITS,
    STANDARD_UNITS,
    Conversion,
    conversion_factor,
    format_amount,
    is_weight,
    normalize_unit,
)

HERE = Path(__file__).parent


def base_path(request: Request) -> str:
    """Return the path below which ingress serves the app. It changes."""
    return request.headers.get("X-Ingress-Path", "")


def input_number(value: float | None) -> str:
    if value is None:
        return ""
    return f"{value:.3f}".rstrip("0").rstrip(".")


def format_clock(seconds: int) -> str:
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def format_day(day: str) -> str:
    return f"{date.fromisoformat(day):%-d %b %Y}"


def format_moment(moment: str) -> str:
    """Write the day of a stored time, in the time zone of Home Assistant."""
    return f"{datetime.fromisoformat(moment).astimezone():%-d %b %Y}"


def item_filters(item: Item, stockroom: str = "") -> dict[str, list[str]]:
    return {"Category": [catalog.category(item)], "Place": [stockroom or item.stockroom]}


templates = Jinja2Templates(
    directory=HERE / "templates",
    context_processors=[lambda request: {"base": base_path(request)}],
)
templates.env.filters |= {
    "amount": format_amount,
    "number": input_number,
    "day": format_day,
    "moment": format_moment,
    "clock": format_clock,
}
templates.env.globals |= {
    "describe_opened": stock.describe_opened,
    "is_weighed": stock.is_weighed,
    "item_filters": item_filters,
    "other_unit": recipes.other_unit,
    "package_size": stock.package_size,
    "use_amount": recipes.use_amount,
}
templates.env.trim_blocks = True
templates.env.lstrip_blocks = True


def text(form: FormData, name: str) -> str:
    return str(form.get(name, "")).strip()


def texts(form: FormData, name: str) -> list[str]:
    return [str(value).strip() for value in form.getlist(name)]


def number(value: str, what: str) -> float | None:
    """Read a number typed by a person, who may use a decimal comma."""
    if not value:
        return None
    try:
        return float(value.replace(",", "."))
    except ValueError:
        raise KitchenError(f"{what}: '{value}' is not a number.") from None


def whole_number(value: str, what: str) -> int | None:
    result = number(value, what)
    if result is None:
        return None
    if not result.is_integer():
        raise KitchenError(f"{what}: '{value}' is not a whole number.")
    return int(result)


def required_number(value: str, what: str) -> float:
    result = number(value, what)
    if result is None:
        raise KitchenError(f"{what} is missing.")
    return result


def item_from_form(form: FormData, item_id: int | None) -> Item:
    rows = zip(
        texts(form, "conversion_unit"),
        texts(form, "conversion_amount"),
        texts(form, "conversion_other"),
        strict=True,
    )
    return Item(
        id=item_id,
        name=text(form, "name"),
        stockroom=text(form, "stockroom"),
        tracking=text(form, "tracking"),
        # Estimated items have no unit field of their own.
        unit=text(form, "unit") or "pcs",
        tags=text(form, "tags").split(","),
        aliases=text(form, "aliases").split(","),
        min_amount=required_number(text(form, "min_amount") or "1", "Minimum"),
        rebuy_amount=required_number(text(form, "rebuy_amount") or "1", "Buy"),
        track_expiry="track_expiry" in form,
        track_opened="track_opened" in form,
        conversions=[
            Conversion(unit, required_number(amount, "The amount of a conversion"), other)
            for unit, amount, other in rows
            if unit or amount or other
        ],
    )


def recipe_from_form(form: FormData, recipe_id: int | None) -> Recipe:
    ingredients = zip(
        texts(form, "ingredient_item"),
        texts(form, "ingredient_amount"),
        texts(form, "ingredient_unit"),
        texts(form, "ingredient_note"),
        texts(form, "ingredient_optional"),
        texts(form, "ingredient_option"),
        choices_of_ingredients(form),
        strict=True,
    )
    steps = zip(
        texts(form, "step_text"), texts(form, "step_timer"), texts(form, "step_option"), strict=True
    )
    choices = zip(
        texts(form, "choice_name"),
        texts(form, "choice_pick"),
        texts(form, "choice_optional"),
        texts(form, "choice_amount"),
        texts(form, "choice_unit"),
        strict=True,
    )
    return Recipe(
        id=recipe_id,
        title=text(form, "title"),
        description=text(form, "description"),
        category=text(form, "category"),
        servings=required_number(text(form, "servings"), "Servings"),
        source=text(form, "source"),
        keeps_days=whole_number(text(form, "keeps_days"), "Keeps (days)"),
        tags=text(form, "tags").split(","),
        ingredients=[
            Ingredient(name, number(amount, name), unit, note, bool(optional), choice, option)
            for name, amount, unit, note, optional, option, choice in ingredients
            if name or amount or note or option
        ],
        steps=[Step(step, number(timer, "Timer"), option) for step, timer, option in steps if step],
        choices=[
            # The total is hidden while only one can be picked.
            Choice(
                name, pick, bool(optional), number(amount, name) if pick == "any" else None, unit
            )
            for name, pick, optional, amount, unit in choices
        ],
    )


def choices_of_ingredients(form: FormData) -> list[str]:
    """Return the choice of every ingredient. The fields of a choice come before its rows."""
    choices = []
    choice = ""
    for name, value in form.multi_items():
        if name == "choice_name":
            choice = str(value).strip()
        elif name == "ingredient_item":
            choices.append(choice)
    return choices


def filter_values(
    rows: Iterable[dict[str, list[str]]], order: Iterable[str]
) -> dict[str, list[str]]:
    """Return the values that rows can be filtered by: known ones in their order, then others."""
    found: dict[str, set[str]] = {}
    for row in rows:
        for heading, values in row.items():
            found.setdefault(heading, set()).update(values)
    ranks = {value: rank for rank, value in enumerate(order)}
    return {
        heading: sorted(values, key=lambda value: (ranks.get(value, len(ranks)), value.casefold()))
        for heading, values in found.items()
        if values
    }


def pick_field(position: int) -> str:
    return f"pick-{position}"


def create_app(database: Database, version: str) -> Starlette:
    server = create_server(database, version)

    def page(request: Request, name: str, status_code: int = 200, **context: Any) -> Response:
        return templates.TemplateResponse(
            request, name, {"version": version, **context}, status_code=status_code
        )

    def go(request: Request, path: str) -> Response:
        return RedirectResponse(base_path(request) + path, 303)

    def show_error(request: Request, error: Exception) -> Response:
        status = 404 if isinstance(error, NotFoundError) else 400
        return page(request, "error.html", status, error=error)

    # Stock

    def stock_path(view: str) -> str:
        return "/?view=place" if view == "place" else "/"

    def stock_page(request: Request) -> Response:
        by_category = request.query_params.get("view") != "place"
        with database.connect() as db:
            rows = [row for row in stock.overview(db) if row["in_stock"]]
            rooms = [room["name"] for room in catalog.stockrooms(db)]
        for row in rows:
            row["text"] = stock.describe(row["item"], row["amount"], row["level"], row["opened"])
            marks = {"Use soon": row["expires_soon"], "Opened": row["opened"], "Low": row["low"]}
            row["filters"] = {
                "Status": [mark for mark, applies in marks.items() if applies],
                **item_filters(row["item"], row["stockroom"]),
            }
        if by_category:
            groups = stock.by_category(rows)
        else:
            groups = [(room, [row for row in rows if row["stockroom"] == room]) for room in rooms]
        return page(
            request,
            "stock.html",
            by_category=by_category,
            groups=[(name, found) for name, found in groups if found],
            filters=filter_values(
                (row["filters"] for row in rows),
                ["Use soon", "Opened", "Low", *catalog.CATEGORIES.values(), *rooms],
            ),
            warning_days=stock.EXPIRY_WARNING.days,
            attention=[row for row in rows if row["expires_soon"]],
        )

    async def quick_change(request: Request) -> Response:
        form = await request.form()
        with database.connect() as db:
            item = catalog.get_item(db, int(text(form, "item")))
            room = text(form, "stockroom")
            match text(form, "action"):
                case "open":
                    stock.open_package(db, item, room)
                case "finish":
                    stock.set_opened(db, item, 0, stockroom=room)
                case "":  # Choosing what is left does not press a button.
                    left = required_number(text(form, "left"), item.name)
                    stock.set_opened(db, item, left, stockroom=room)
                case "add":
                    stock.add(db, item, 1, stockroom=room)
                case "use":
                    stock.use(db, item, 1, stockroom=room)
                case level:
                    stock.set_level(db, item, level, room)
        return go(request, stock_path(text(form, "view")))

    def count_page(request: Request) -> Response:
        with database.connect() as db:
            rows = stock.overview(db)
            listed = {row["item"].id for row in rows}
            rows += [
                {"item": item, "stockroom": item.stockroom, "amount": 0, "level": None, "opened": 0}
                for item in catalog.items(db)
                if item.id not in listed
            ]
            rooms = [room["name"] for room in catalog.stockrooms(db)]
        rows.sort(key=lambda row: row["item"].name.casefold())
        return page(
            request,
            "count.html",
            rooms=[(room, [row for row in rows if row["stockroom"] == room]) for room in rooms],
            filters=filter_values(
                (item_filters(row["item"], row["stockroom"]) for row in rows),
                [*catalog.CATEGORIES.values(), *rooms],
            ),
            levels=stock.LEVELS,
        )

    async def save_count(request: Request) -> Response:
        form = await request.form()
        rows = zip(
            texts(form, "item"),
            texts(form, "stockroom"),
            texts(form, "was"),
            texts(form, "now"),
            texts(form, "opened_was"),
            texts(form, "opened_now"),
            strict=True,
        )
        with database.connect() as db:
            for item_id, room, was, now, opened_was, opened_now in rows:
                item = catalog.get_item(db, int(item_id))
                if opened_now != opened_was:
                    unit = "g" if stock.is_weighed(item) else None
                    left = number(opened_now, item.name) or 0
                    stock.set_opened(db, item, left, unit, room)
                if now == was or not now:
                    continue
                if item.tracking == catalog.ESTIMATE:
                    stock.set_level(db, item, now, room)
                else:
                    stock.set_total(db, item, required_number(now, item.name), stockroom=room)
        return go(request, "/")

    async def update_entry(request: Request) -> Response:
        form = await request.form()
        entry_id = request.path_params["entry_id"]
        with database.connect() as db:
            item_id = stock.get_entry(db, entry_id)["item_id"]
            if "delete" in form:
                stock.delete_entry(db, entry_id)
            else:
                stock.update_entry(
                    db,
                    entry_id,
                    amount=number(text(form, "amount"), "Amount"),
                    unit=text(form, "unit"),
                    stockroom=text(form, "stockroom"),
                    expires_on=text(form, "expires_on"),
                    opened_on=text(form, "opened_on"),
                    cooked_on=text(form, "cooked_on"),
                )
        return go(request, f"/items/{item_id}")

    # Items

    def items_page(request: Request) -> Response:
        with database.connect() as db:
            items = catalog.items(db)
            rooms = [room["name"] for room in catalog.stockrooms(db)]
        filters = filter_values(map(item_filters, items), [*catalog.CATEGORIES.values(), *rooms])
        return page(request, "items.html", items=items, filters=filters)

    def item_page(request: Request) -> Response:
        item_id = request.path_params["item_id"]
        with database.connect() as db:
            item = catalog.get_item(db, item_id)
            return page(
                request,
                "item.html",
                item=item,
                entries=stock.entries(db, item_id),
                summary=stock.summary(db, item),
                piece_weight=conversion_factor(item.unit, "g", item.conversions),
                has_pieces=item.tracking == catalog.MEASURED and item.unit not in STANDARD_UNITS,
                recipes=catalog.recipes_using(db, item_id),
                rooms=[room["name"] for room in catalog.stockrooms(db)],
                levels=stock.LEVELS,
            )

    async def add_stock(request: Request) -> Response:
        form = await request.form()
        item_id = request.path_params["item_id"]
        with database.connect() as db:
            item = catalog.get_item(db, item_id)
            room = text(form, "stockroom")
            if item.tracking == catalog.ESTIMATE:
                stock.set_level(db, item, text(form, "level"), room)
            else:
                amount = required_number(text(form, "amount"), "The amount")
                unit = normalize_unit(text(form, "unit"))
                expires_on = text(form, "expires_on")
                pieces = number(text(form, "pieces"), "The number of pieces")
                if pieces is not None and is_weight(unit):
                    stock.add_weighed(db, item, amount, unit, pieces, room, expires_on)
                else:
                    stock.add(db, item, amount, unit, room, expires_on)
        return go(request, f"/items/{item_id}")

    async def edit_item(request: Request) -> Response:
        item_id = request.path_params.get("item_id")
        error = None
        item = None
        if request.method == "POST":
            form = await request.form()
            try:
                item = item_from_form(form, item_id)
                with database.connect() as db:
                    item_id = catalog.save_item(db, item)
                return go(request, f"/items/{item_id}")
            except NotFoundError:
                raise
            except KitchenError as caught:
                error = caught
        with database.connect() as db:
            if item is None and item_id is not None:
                item = catalog.get_item(db, item_id)
            return page(
                request,
                "item_edit.html",
                400 if error else 200,
                item=item,
                item_id=item_id,
                error=error,
                rooms=[room["name"] for room in catalog.stockrooms(db)],
                units=COMMON_UNITS,
                tags=list(
                    dict.fromkeys(
                        [
                            *catalog.CATEGORIES,
                            *sorted({tag for other in catalog.items(db) for tag in other.tags}),
                        ]
                    )
                ),
            )

    def delete_item(request: Request) -> Response:
        with database.connect() as db:
            catalog.delete_item(db, request.path_params["item_id"])
        return go(request, "/items")

    # Recipes

    def recipe_groups(db: Any) -> dict[str, Any]:
        """Return the recipes by category, and what they can be filtered by."""
        rows = recipes.recipe_list(db)
        reserved = plan.reserved(db)
        for row in rows:
            missing = recipes.is_missing_items(db, row["id"], reserved)
            row["filters"] = {
                "Stock": [] if missing else ["Nothing missing"],
                "Category": [row["category"] or recipes.NO_CATEGORY],
                "Tags": row["tags"],
            }
        groups = recipes.by_category(rows)
        filters = filter_values((row["filters"] for row in rows), [name for name, _ in groups])
        return {"groups": groups, "filters": filters}

    def recipes_page(request: Request) -> Response:
        with database.connect() as db:
            return page(request, "recipes.html", **recipe_groups(db))

    def read_picks(form: Any, recipe: Recipe) -> dict[str, list[str]]:
        """Return what is picked in a form or address, by choice."""
        return {
            choice.name: [name.strip() for name in form.getlist(pick_field(position)) if name]
            for position, choice in enumerate(recipe.choices)
            if pick_field(position) in form
        }

    @dataclass
    class View:
        """A recipe with the servings and picks from the address, or else from the plan."""

        original: Recipe
        whole: Recipe
        recipe: Recipe
        # The planned meal it belongs to, if any
        meal: plan.Meal | None
        reserved: recipes.Reserved
        error: str | None

        def state(self, servings: float | None = None) -> list[tuple[str, str]]:
            """Return meal, servings and picks as fields, to keep them from page to page."""
            state = []
            servings = servings or self.recipe.servings
            if self.meal:
                state.append(("meal", str(self.meal.id)))
            if self.meal or servings != self.original.servings:
                state.append(("servings", input_number(servings)))
            return state + pick_state(self.recipe)

        def query(self, servings: float | None = None) -> str:
            state = self.state(servings)
            return f"?{urlencode(state)}" if state else ""

        @property
        def changed(self) -> bool:
            """Whether it differs from what is planned."""
            planned = self.meal.recipe if self.meal else self.recipe
            return planned.servings != self.recipe.servings or (
                pick_state(planned) != pick_state(self.recipe)
            )

    def pick_state(recipe: Recipe) -> list[tuple[str, str]]:
        return [
            (pick_field(position), name)
            for position, choice in enumerate(recipe.choices)
            for name in list(recipes.options(recipe, choice)) or [""]
        ]

    def view_recipe(db: Any, request: Request, new_meal: bool = False) -> View:
        original = recipes.get_recipe(db, request.path_params["recipe_id"])
        params = request.query_params
        meal_id = params.get("meal", "")
        meal = None
        if not new_meal:
            meal = plan.find(db, original.id, int(meal_id) if meal_id.isdecimal() else None)
        servings = number(params.get("servings", ""), "Servings")
        if servings is None and meal:
            servings = meal.recipe.servings
        whole = original if servings is None else recipes.scale(original, servings)
        picks, unknown = recipes.known_picks(db, whole, read_picks(params, whole))
        if meal:
            planned = {
                choice.name: list(recipes.options(meal.recipe, choice)) for choice in whole.choices
            }
            picks = planned | picks
        reserved = plan.reserved(db, before=meal.id if meal else None)
        return View(
            original,
            whole,
            recipes.pick(db, whole, picks, reserved),
            meal,
            reserved,
            catalog.unknown_items_message(db, unknown) if unknown else None,
        )

    def choice_rows(whole: Recipe, picked: Recipe) -> list[dict]:
        """Return the choices with all their options, including other items that were added."""
        rows = []
        for position, choice in enumerate(whole.choices):
            used = recipes.options(picked, choice)
            rows.append(
                {
                    "choice": choice,
                    "field": pick_field(position),
                    "options": recipes.options(whole, choice) | used,
                    "picked": used,
                }
            )
        return rows

    def ingredient_context(db: Any, view: View) -> dict[str, Any]:
        """Return what ingredients.html shows."""
        can_add = any(choice.pick == recipes.ANY for choice in view.whole.choices)
        return {
            "needs": by_item(recipes.needs(db, view.recipe, view.reserved)),
            # What is not picked shows what there is of it.
            "others": by_item(recipes.needs(db, view.whole, view.reserved)),
            "choices": choice_rows(view.whole, view.recipe),
            "items": catalog.items(db) if can_add else [],
        }

    def by_item(needs: list[recipes.Need]) -> dict[int, recipes.Need]:
        return {need.item.id: need for need in needs}

    def recipe_page(request: Request) -> Response:
        with database.connect() as db:
            view = view_recipe(db, request)
            recipe = view.recipe
            ingredients = ingredient_context(db, view)
        return page(
            request,
            "recipe.html",
            recipe=recipe,
            original=view.original,
            meal=view.meal,
            changed=view.changed,
            **ingredients,
            error=view.error,
            state=view.state(),
            query=view.query(),
            unscaled_query=view.query(view.original.servings),
            timers=step_timers(recipe),
        )

    def step_timers(recipe: Recipe) -> dict[int, timers.Timer]:
        """Return the recipe's timers that are running, by step number."""
        if not any(step.timer_minutes for step in recipe.steps):
            return {}
        try:
            running = timers.running()
        except KitchenError as error:
            # The recipe must stay readable while Home Assistant restarts.
            print(error, flush=True)
            return {}
        names = {step.number: timers.timer_name(recipe.title, step.number) for step in recipe.steps}
        return {step: running[name] for step, name in names.items() if name in running}

    async def change_timer(request: Request) -> Response:
        form = await request.form()
        recipe_id, step = request.path_params["recipe_id"], request.path_params["step"]
        with database.connect() as db:
            recipe = recipes.get_recipe(db, recipe_id)
        minutes = recipe.steps[step - 1].timer_minutes if 0 < step <= len(recipe.steps) else None
        if minutes is None:
            raise NotFoundError("This step has no timer. The recipe may have changed.")
        name = timers.timer_name(recipe.title, step)
        if "cancel" in form:
            await asyncio.to_thread(timers.cancel, name)
        else:
            user_id = request.headers.get("X-Remote-User-Id", "")
            await asyncio.to_thread(timers.start, name, minutes, user_id)
        servings = number(text(form, "servings"), "Servings")
        state = [("servings", input_number(servings))] if servings else []
        state += [
            (name, value)
            for name, value in form.multi_items()
            if name == "meal" or name.startswith("pick-")
        ]
        query = f"?{urlencode(state)}" if state else ""
        return go(request, f"/recipes/{recipe_id}{query}")

    async def edit_recipe(request: Request) -> Response:
        recipe_id = request.path_params.get("recipe_id")
        error = None
        recipe = None
        unknown: list[str] = []
        if request.method == "POST":
            form = await request.form()
            try:
                recipe = recipe_from_form(form, recipe_id)
                with database.connect() as db:
                    unknown = recipes.unknown_items(db, recipe)
                    if "create_items" in form:
                        create_missing_items(db, recipe, unknown)
                    recipe_id = recipes.save_recipe(db, recipe)
                return go(request, f"/recipes/{recipe_id}")
            except NotFoundError:
                raise
            except KitchenError as caught:
                error = caught
        with database.connect() as db:
            if recipe is None and recipe_id is not None:
                recipe = recipes.get_recipe(db, recipe_id)
            known = recipes.recipe_list(db)
            return page(
                request,
                "recipe_edit.html",
                400 if error else 200,
                recipe=recipe,
                recipe_id=recipe_id,
                error=error,
                unknown=unknown,
                items=catalog.items(db),
                units=COMMON_UNITS,
                categories=sorted({other["category"] for other in known} - {""}),
            )

    def create_missing_items(db: Any, recipe: Recipe, names: list[str]) -> None:
        """Add ingredients to the catalog with simple defaults."""
        room = catalog.default_stockroom(db)
        totals = {choice.name: choice.unit for choice in recipe.choices if choice.amount}
        units = {
            catalog.name_key(line.item): line.unit or totals.get(line.choice)
            for line in recipe.ingredients
        }
        for name in names:
            unit = units[catalog.name_key(name)] or "pcs"
            catalog.save_item(db, Item(name=name, stockroom=room, unit=unit, has_stockroom=False))

    def delete_recipe(request: Request) -> Response:
        with database.connect() as db:
            recipes.delete_recipe(db, request.path_params["recipe_id"])
        return go(request, "/recipes")

    def cook_page(request: Request) -> Response:
        with database.connect() as db:
            view = view_recipe(db, request)
            needs = recipes.needs(db, view.recipe)
            totals = {need.item.id: stock.total(db, need.item.id) for need in needs}
            cooked_item = cooked.find_item(db, view.recipe)
            room = cooked.usual_stockroom(db, cooked_item)
            fridge = cooked.fridge(db)
            expires_on = cooked.expiry(db, view.recipe, room)
            rooms = [room["name"] for room in catalog.stockrooms(db)]
        return page(
            request,
            "cook.html",
            recipe=view.recipe,
            meal=view.meal,
            needs=needs,
            # Everything there is of an item, in the unit of its field
            totals={
                need.item.id: recipes.in_use_unit(need.item, totals[need.item.id])[0]
                for need in needs
            },
            cooked_item=cooked_item,
            room=room,
            rooms=rooms,
            fridge=fridge,
            expires_on=expires_on,
            today=date.today().isoformat(),
            levels=stock.LEVELS,
            picked=picked_options(view.recipe),
            query=view.query(),
        )

    def picked_options(recipe: Recipe) -> list[str]:
        return list(dict.fromkeys(line.option for line in recipe.ingredients if line.option))

    async def cook(request: Request) -> Response:
        form = await request.form()
        with database.connect() as db:
            # Before the stock changes, because it can depend on that what is picked.
            view = view_recipe(db, request)
            for item_id in texts(form, "item"):
                item = catalog.get_item(db, int(item_id))
                left = text(form, f"left-{item_id}")
                if left == "new":
                    stock.set_opened(db, item, 0)
                    stock.open_package(db, item)
                elif left == "none":
                    stock.use(db, item, stock.total(db, item.id))
                elif left:
                    stock.set_opened(db, item, required_number(left, item.name))
                value = text(form, f"use-{item_id}")
                if not value:
                    continue
                if item.tracking == catalog.ESTIMATE:
                    stock.set_level(db, item, value)
                else:
                    unit = text(form, f"unit-{item_id}")
                    stock.use(db, item, required_number(value, item.name), unit)
            servings = number(text(form, "store_servings"), "Servings to store")
            if servings:
                cooked.store(
                    db,
                    view.recipe,
                    servings,
                    text(form, "store_stockroom"),
                    text(form, "cooked_on"),
                    text(form, "expires_on"),
                )
            if view.meal:
                plan.finish(db, view.meal.id, view.recipe.servings)
        return go(request, "/plan" if view.meal else "/")

    # Meal plan

    def plan_page(request: Request) -> Response:
        with database.connect() as db:
            meals = plan.meals(db)
            return page(
                request,
                "plan.html",
                meals=[
                    {
                        "meal": meal,
                        "query": urlencode({"meal": meal.id}),
                        "picked": picked_options(meal.recipe),
                    }
                    for meal in meals
                ],
                to_buy=shopping.to_buy(meals),
                cooked=plan.cooked(db),
                has_recipes=bool(recipes.recipe_list(db)),
            )

    def add_meals_page(request: Request) -> Response:
        with database.connect() as db:
            planned: dict[int, list[float]] = {}
            for meal in plan.meals(db):
                planned.setdefault(meal.recipe.id, []).append(meal.recipe.servings)
            return page(
                request,
                "add_meals.html",
                planned=planned,
                with_choices=recipes.with_choices(db),
                **recipe_groups(db),
            )

    def choose_page(request: Request) -> Response:
        """Let the person pick from the choices of a recipe before it is planned."""
        with database.connect() as db:
            view = view_recipe(db, request, new_meal=True)
            return page(
                request,
                "choose.html",
                recipe=view.recipe,
                error=view.error,
                **ingredient_context(db, view),
            )

    async def plan_meal(request: Request) -> Response:
        form = await request.form()
        recipe_id = text(form, "recipe")
        if not recipe_id:
            raise KitchenError("Choose a recipe first.")
        with database.connect() as db:
            recipe = recipes.get_recipe(db, int(recipe_id))
            servings = number(text(form, "servings"), "Servings")
            picks = read_picks(form, recipe)
            known, unknown = recipes.known_picks(db, recipe, picks)
            if unknown or any(
                known.get(choice.name) == [] and not choice.optional for choice in recipe.choices
            ):
                # The page says what is wrong with the picks.
                fields = [(name, value) for name, value in form.multi_items() if name != "recipe"]
                return go(request, f"/plan/add/{recipe.id}?{urlencode(fields)}")
            plan.add(db, recipe.id, servings, picks)
        # On the page for it, people often add several meals.
        return go(request, "/plan/add" if "more" in form else "/plan")

    async def change_meal(request: Request) -> Response:
        form = await request.form()
        meal_id = request.path_params["meal_id"]
        with database.connect() as db:
            if "remove" in form:
                plan.remove(db, meal_id)
            else:
                meal = next((meal for meal in plan.meals(db) if meal.id == meal_id), None)
                if meal is None:
                    raise NotFoundError("This meal is no longer planned.")
                recipe = recipes.get_recipe(db, meal.recipe.id)
                servings = number(text(form, "servings"), "Servings")
                plan.update(db, meal_id, servings, read_picks(form, recipe))
        return go(request, "/plan")

    # Shopping list

    def shopping_page(request: Request) -> Response:
        lists: dict[str, str] = {}
        chosen = error = None
        ticked_off = 0
        try:
            if supervisor.available():
                lists = shopping.todo_lists()
                chosen = shopping.chosen_list(database, lists)
            if chosen:
                ticked_off = len(put_away.ticked_off(database, chosen))
            purchases = shopping.missing(database, chosen)
        except KitchenError as caught:
            # What is missing is useful without Home Assistant too.
            error = caught
            chosen = None
            purchases = shopping.missing(database, None)
        return page(
            request,
            "shopping.html",
            ticked_off=ticked_off,
            purchases=purchases,
            chosen=chosen,
            list_name=lists.get(chosen),
            error=error,
        )

    async def update_shopping_list(request: Request) -> Response:
        form = await request.form()
        wanted = {int(item_id) for item_id in texts(form, "item")}
        await asyncio.to_thread(add_to_shopping_list, wanted)
        return go(request, "/shopping")

    def add_to_shopping_list(item_ids: set[int]) -> None:
        entity_id, _ = shopping.require_list(database)
        purchases = shopping.missing(database, entity_id)
        # The list may have changed since the page was opened.
        wanted = [line for line in purchases if line.item.id in item_ids and not line.listed]
        shopping.put_on_list(entity_id, wanted)

    # Putting the shopping away

    def usual_stockroom(item: Item) -> str:
        return item.stockroom if item.has_stockroom else ""

    def put_away_rows(entity_id: str | None) -> list[dict[str, Any]]:
        """Return what is ticked off as rows of the form, with the suggested values."""
        bought = put_away.ticked_off(database, entity_id) if entity_id else []
        return [
            {
                "entry": line.entry,
                "uid": line.entry.uid,
                "item": line.item.name if line.item else "",
                "amount": input_number(line.amount),
                "unit": line.item.unit if line.item else "",
                "level": stock.PLENTY,
                "stockroom": usual_stockroom(line.item) if line.item else "",
                "expires_on": "",
                "new": "",
                "skip": "",
                "similar": line.similar,
            }
            for line in bought
        ]

    def show_put_away(
        request: Request,
        sent: list[dict[str, Any]] | None = None,
        error: KitchenError | None = None,
        sent_errors: dict[int, str] | None = None,
    ) -> Response:
        """Show the form, with what the person has entered if it could not be stored."""
        lists: dict[str, str] = {}
        chosen = None
        rows: list[dict[str, Any]] = []
        try:
            if supervisor.available():
                lists = shopping.todo_lists()
                chosen = shopping.chosen_list(database, lists)
            rows = put_away_rows(chosen)
        except KitchenError as caught:
            # Other items can be stored without the list.
            error = error or caught
        by_uid = {row["uid"]: row for row in rows}
        extra = []
        for position, row in enumerate(sent or []):
            row["error"] = (sent_errors or {}).get(position)
            if not row["uid"]:
                extra.append(row)
            elif row["uid"] in by_uid:
                by_uid[row["uid"]].update(row)
        days: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            completed = row["entry"].completed
            days.setdefault(format_moment(completed) if completed else "", []).append(row)
        with database.connect() as db:
            items = catalog.items(db)
            rooms = [room["name"] for room in catalog.stockrooms(db)]
        return page(
            request,
            "put_away.html",
            400 if sent is not None else 200,
            days=days,
            extra=extra,
            error=error,
            chosen=chosen,
            list_name=lists.get(chosen),
            choose_list=bool(lists) and not chosen,
            items=items,
            by_name={catalog.name_key(item.name): item for item in items}
            | {catalog.name_key(alias): item for item in items for alias in item.aliases},
            name_key=catalog.name_key,
            usual_amount=put_away.usual_amount,
            usual_stockroom=usual_stockroom,
            rooms=rooms,
            levels=stock.LEVELS[:2],
            units=COMMON_UNITS,
            stored=request.query_params.get("stored"),
            removed=request.query_params.get("removed"),
            still_listed="later" in request.query_params,
        )

    def put_away_page(request: Request) -> Response:
        return show_put_away(request)

    async def store_shopping(request: Request) -> Response:
        form = await request.form()
        return await asyncio.to_thread(store_rows, request, form)

    def store_rows(request: Request, form: FormData) -> Response:
        names = "uid item new amount unit level stockroom expires_on skip".split()
        columns = [texts(form, name) for name in names]
        rows = [dict(zip(names, row, strict=True)) for row in zip(*columns, strict=True)]
        purchases: list[put_away.Purchase] = []
        positions: list[int] = []
        errors: dict[int, str] = {}
        for position, row in enumerate(rows):
            # Without an item, an entry stays on the list for later.
            if row["skip"] or not (row["item"] or row["amount"]):
                continue
            try:
                if not row["item"]:
                    raise KitchenError("Which item is this?")
                purchases.append(
                    put_away.Purchase(
                        item=row["item"],
                        amount=number(row["amount"], row["item"]),
                        unit=row["unit"],
                        level=row["level"],
                        stockroom=row["stockroom"],
                        expires_on=row["expires_on"],
                        uid=row["uid"],
                        create=bool(row["new"]),
                    )
                )
                positions.append(position)
            except KitchenError as caught:
                errors[position] = str(caught)
        remove = [row["uid"] for row in rows if row["skip"] and row["uid"]]
        something_wrong = KitchenError("Nothing is stored yet. Correct the marked items first.")
        if errors:
            return show_put_away(request, rows, something_wrong, errors)
        try:
            result = put_away.put_away(database, purchases, remove)
        except put_away.PurchaseErrors as caught:
            errors = {positions[index]: message for index, message in caught.errors.items()}
            return show_put_away(request, rows, something_wrong, errors)
        except KitchenError as caught:
            return show_put_away(request, rows, caught)
        state = {"stored": len(result.stored), "removed": len(result.removed)}
        if result.list_error:
            print(result.list_error, flush=True)
            state["later"] = 1
        return go(request, f"/put-away?{urlencode(state)}")

    # Settings

    def settings_page(request: Request) -> Response:
        lists: dict[str, str] = {}
        error = None
        try:
            if supervisor.available():
                lists = shopping.todo_lists()
        except KitchenError as caught:
            # The other settings work without Home Assistant too.
            error = caught
        with database.connect() as db:
            rooms = catalog.stockrooms(db)
        return page(
            request,
            "settings.html",
            rooms=rooms,
            lists=lists,
            chosen=shopping.chosen_list(database, lists),
            error=error,
            history=database.version_history(),
        )

    async def choose_shopping_list(request: Request) -> Response:
        form = await request.form()
        entity_id = text(form, "list")
        if entity_id:
            database.set_shopping_list(entity_id)
        return go(request, "/settings")

    async def save_stockroom(request: Request) -> Response:
        form = await request.form()
        room_id = request.path_params.get("room_id")
        with database.connect() as db:
            if "delete" in form:
                catalog.delete_stockroom(db, room_id)
            else:
                catalog.save_stockroom(db, text(form, "name"), room_id)
        return go(request, "/settings")

    def health(request: Request) -> Response:
        database.version_history()
        return JSONResponse({"status": "ok", "version": version})

    mcp_app = server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        # Every request needs the access key, which a website can't know. The app's host
        # name differs between installations, so it can't be checked here.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        async with server.session_manager.run():
            await asyncio.to_thread(announce, database.access_key())
            yield

    post = ["POST"]
    both = ["GET", "POST"]
    return Starlette(
        routes=[
            Route("/", stock_page),
            Route("/stock/quick", quick_change, methods=post),
            Route("/stock/count", count_page),
            Route("/stock/count", save_count, methods=post),
            Route("/stock/{entry_id:int}", update_entry, methods=post),
            Route("/items", items_page),
            Route("/items/new", edit_item, methods=both),
            Route("/items/{item_id:int}", item_page),
            Route("/items/{item_id:int}/edit", edit_item, methods=both),
            Route("/items/{item_id:int}/stock", add_stock, methods=post),
            Route("/items/{item_id:int}/delete", delete_item, methods=post),
            Route("/recipes", recipes_page),
            Route("/recipes/new", edit_recipe, methods=both),
            Route("/recipes/{recipe_id:int}", recipe_page),
            Route("/recipes/{recipe_id:int}/edit", edit_recipe, methods=both),
            Route("/recipes/{recipe_id:int}/delete", delete_recipe, methods=post),
            Route("/recipes/{recipe_id:int}/steps/{step:int}/timer", change_timer, methods=post),
            Route("/recipes/{recipe_id:int}/cook", cook_page),
            Route("/recipes/{recipe_id:int}/cook", cook, methods=post),
            Route("/plan", plan_page),
            Route("/plan", plan_meal, methods=post),
            Route("/plan/add", add_meals_page),
            Route("/plan/add/{recipe_id:int}", choose_page),
            Route("/plan/{meal_id:int}", change_meal, methods=post),
            Route("/shopping", shopping_page),
            Route("/shopping", update_shopping_list, methods=post),
            Route("/put-away", put_away_page),
            Route("/put-away", store_shopping, methods=post),
            Route("/settings", settings_page),
            Route("/settings/shopping-list", choose_shopping_list, methods=post),
            Route("/settings/stockrooms", save_stockroom, methods=post),
            Route("/settings/stockrooms/{room_id:int}", save_stockroom, methods=post),
            Route("/health", health),
            Mount("/static", StaticFiles(directory=HERE / "static")),
            *mcp_app.routes,
        ],
        middleware=[Middleware(RestrictAccess, database=database)],
        exception_handlers={KitchenError: show_error},
        lifespan=lifespan,
    )
