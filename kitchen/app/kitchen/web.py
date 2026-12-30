"""Web UI, served inside Home Assistant through ingress, and the MCP server next to it."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any

from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.datastructures import FormData
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.templating import Jinja2Templates

from . import catalog, recipes, stock, timers
from .access import MCP_PATH, RestrictAccess
from .assistant import create_server
from .catalog import Item
from .database import Database
from .discovery import announce
from .errors import KitchenError, NotFoundError
from .recipes import Ingredient, Recipe, Step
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


templates = Jinja2Templates(
    directory=HERE / "templates",
    context_processors=[lambda request: {"base": base_path(request)}],
)
templates.env.filters |= {
    "amount": format_amount,
    "number": input_number,
    "day": format_day,
    "clock": format_clock,
}
templates.env.globals |= {
    "describe_opened": stock.describe_opened,
    "is_weighed": stock.is_weighed,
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
        strict=True,
    )
    steps = zip(texts(form, "step_text"), texts(form, "step_timer"), strict=True)
    return Recipe(
        id=recipe_id,
        title=text(form, "title"),
        description=text(form, "description"),
        category=text(form, "category"),
        servings=required_number(text(form, "servings"), "Servings"),
        source=text(form, "source"),
        tags=text(form, "tags").split(","),
        ingredients=[
            Ingredient(name, number(amount, name), unit, note, bool(optional))
            for name, amount, unit, note, optional in ingredients
            if name or amount or note
        ],
        steps=[Step(step, number(timer, "Timer")) for step, timer in steps if step],
    )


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
        return "/?view=category" if view == "category" else "/"

    def stock_page(request: Request) -> Response:
        by_category = request.query_params.get("view") == "category"
        with database.connect() as db:
            rows = [row for row in stock.overview(db) if row["in_stock"]]
            rooms = [room["name"] for room in catalog.stockrooms(db)]
        for row in rows:
            row["text"] = stock.describe(row["item"], row["amount"], row["level"], row["opened"])
        if by_category:
            groups = stock.by_category(rows)
        else:
            groups = [(room, [row for row in rows if row["stockroom"] == room]) for room in rooms]
        return page(
            request,
            "stock.html",
            by_category=by_category,
            groups=[(name, found) for name, found in groups if found],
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
                )
        return go(request, f"/items/{item_id}")

    # Items

    def items_page(request: Request) -> Response:
        with database.connect() as db:
            return page(request, "items.html", items=catalog.items(db))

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

    def recipes_page(request: Request) -> Response:
        with database.connect() as db:
            return page(request, "recipes.html", recipes=recipes.recipe_list(db))

    def scaled_recipe(request: Request, recipe: Recipe) -> Recipe:
        servings = number(request.query_params.get("servings", ""), "Servings")
        return recipe if servings is None else recipes.scale(recipe, servings)

    def recipe_page(request: Request) -> Response:
        with database.connect() as db:
            original = recipes.get_recipe(db, request.path_params["recipe_id"])
            recipe = scaled_recipe(request, original)
            needs = {need.item.id: need for need in recipes.needs(db, recipe)}
        return page(
            request,
            "recipe.html",
            recipe=recipe,
            original=original,
            needs=needs,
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
        names = {
            step: timers.timer_name(recipe.title, step) for step in range(1, len(recipe.steps) + 1)
        }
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
        query = f"?servings={input_number(servings)}" if servings else ""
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
        rooms = [room["name"] for room in catalog.stockrooms(db)]
        room = "Pantry" if "Pantry" in rooms else rooms[0]
        units = {catalog.name_key(line.item): line.unit for line in recipe.ingredients}
        for name in names:
            unit = units[catalog.name_key(name)] or "pcs"
            catalog.save_item(db, Item(name=name, stockroom=room, unit=unit))

    def delete_recipe(request: Request) -> Response:
        with database.connect() as db:
            recipes.delete_recipe(db, request.path_params["recipe_id"])
        return go(request, "/recipes")

    def cook_page(request: Request) -> Response:
        with database.connect() as db:
            recipe = scaled_recipe(
                request, recipes.get_recipe(db, request.path_params["recipe_id"])
            )
            needs = recipes.needs(db, recipe)
        return page(request, "cook.html", recipe=recipe, needs=needs, levels=stock.LEVELS)

    async def cook(request: Request) -> Response:
        form = await request.form()
        with database.connect() as db:
            for item_id in texts(form, "item"):
                item = catalog.get_item(db, int(item_id))
                left = text(form, f"left-{item_id}")
                if left == "new":
                    stock.set_opened(db, item, 0)
                    stock.open_package(db, item)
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
        return go(request, "/")

    # Settings

    def settings_page(request: Request) -> Response:
        with database.connect() as db:
            rooms = catalog.stockrooms(db)
        return page(request, "settings.html", rooms=rooms, history=database.version_history())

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
            Route("/settings", settings_page),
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
