import asyncio
import json

import pytest
from mcp import Client
from probatio import from_openapi, to_openapi

from kitchen.assistant import create_server

ITEMS = [
    {
        "name": "Onion",
        "stockroom": "Pantry",
        "tracking": "measured",
        "unit": "pcs",
        "conversions": [{"unit": "pcs", "amount": 150, "other_unit": "g"}],
    },
    {"name": "Rice", "stockroom": "Pantry", "tracking": "estimate", "unit": "g"},
]
RECIPE = {
    "title": "Onion rice",
    "servings": 4,
    "ingredients": [{"item": "onion", "amount": 0.3, "unit": "kg"}, {"item": "Rice"}],
    "steps": [{"text": "Simmer.", "timer_minutes": 20}],
}


@pytest.fixture
def call(database):
    """Call a tool the way Home Assistant does, with its checks of the arguments."""

    async def run(name, arguments):
        async with Client(create_server(database, "1.0.0")) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            checked = from_openapi(tools[name].input_schema)(arguments)
            return await client.call_tool(name, checked)

    def call(name, /, **arguments):
        result = asyncio.run(run(name, arguments))
        text = result.content[0].text
        return text if result.is_error or not text.startswith("{") else json.loads(text)

    return call


def test_import_cook_and_correct_a_recipe(call):
    assert "Adding a recipe" in call("kitchen_setup")["guide"]
    assert call("find_items", names=["Onion"])["not_found"] == [{"name": "Onion", "similar": []}]
    error = call("create_recipe", recipe=RECIPE)
    assert "Not in the item catalog: onion; Rice." in error and "Nothing was changed" in error

    call("create_items", items=ITEMS)
    recipe = call("create_recipe", recipe=RECIPE)
    call(
        "change_stock",
        changes=[
            {"item": "Onion", "action": "add", "amount": 3},
            {"item": "Rice", "action": "set", "level": "plenty"},
        ],
    )
    checked = call("check_recipe", recipe_id=recipe["id"], servings=8)["items"]
    assert [(line["status"], line["uses"]) for line in checked] == [
        ("missing", 4),
        ("enough", None),
    ]
    used = call("change_stock", changes=[{"item": "Onion", "action": "use", "amount": 4}])
    assert used["changed"][0]["in_stock"] == "0 pcs" and "1 pcs too small" in str(used)

    recipe = call("update_recipe", recipe_id=recipe["id"], changes={"keeps_days": 3})
    stored = call("store_cooked", recipe_id=recipe["id"], servings=2, cooked_on="2026-12-30")
    assert stored == {"item": "Onion rice", "in_stock": "2 servings", "expires_on": "2027-01-02"}
    assert call("get_stock", tag="cooked")["stock"][0]["cooked_on"] == "2026-12-30"

    changed = call("update_recipe", recipe_id=recipe["id"], changes={"category": "Main"})
    assert changed == {**recipe, "category": "Main"}
    changed = call("update_item", name="Rice", changes={"tags": ["Side"]})
    assert (changed["tags"], changed["stockroom"]) == (["side"], "Pantry")


def test_failed_changes_are_undone_together(call):
    call("create_items", items=ITEMS)
    error = call(
        "change_stock",
        changes=[
            {"item": "Onion", "action": "add", "amount": 3},
            {"item": "Rice", "action": "add", "amount": 3},
        ],
    )
    assert "Set its level" in error
    assert call("get_stock") == {"stock": []}


def test_schemas_survive_home_assistant(database):
    async def list_tools():
        async with Client(create_server(database, "1.0.0")) as client:
            return (await client.list_tools()).tools

    tools = {tool.name: tool for tool in asyncio.run(list_tools())}
    # The main MCP URL of Home Assistant can be limited to tools that only read.
    assert {name for name, tool in tools.items() if tool.annotations.read_only_hint} == {
        "check_recipe",
        "find_items",
        "get_meal_plan",
        "get_purchases",
        "get_recipe",
        "get_stock",
        "kitchen_setup",
        "list_recipes",
    }

    def passed_on(name):
        schema = to_openapi(from_openapi(tools[name].input_schema), openapi_version="3.1.0")
        return schema["properties"]

    ingredient = passed_on("create_recipe")["recipe"]["properties"]["ingredients"]["items"]
    assert ingredient["properties"]["amount"]["description"].startswith("Number.")
    change = passed_on("change_stock")["changes"]["items"]["properties"]
    assert change["action"]["enum"] == ["add", "use", "set", "open", "set_opened"]


def test_opened_packages_and_counted_pieces(call):
    size = [{"unit": "pack", "amount": 500, "other_unit": "g"}]
    pasta = {"name": "Pasta", "stockroom": "Pantry", "tracking": "staple", "unit": "pack"}
    call("create_items", items=[{**pasta, "conversions": size}, ITEMS[0]])
    changed = call(
        "change_stock",
        changes=[
            {"item": "Pasta", "action": "add", "amount": 2},
            {"item": "Pasta", "action": "open"},
            {"item": "Pasta", "action": "set_opened", "amount": 80, "unit": "g"},
            {"item": "Onion", "action": "add", "amount": 1, "unit": "kg", "pieces": 10},
        ],
    )["changed"]
    assert [line["in_stock"] for line in changed] == [
        "2 pack",
        "1 pack + 1 open",
        "1 pack + 80 g open",
        "10 pcs",
    ]
    assert call("get_stock")["stock"][1]["in_stock"] == "1 pack + 80 g open"
    onion = call("find_items", names=["Onion"])["items"][0]
    assert onion["conversions"][0]["amount"] == 100


def test_recipe_with_choices(call):
    pasta = {"name": "Pasta", "stockroom": "Pantry", "tracking": "measured", "unit": "g"}
    call("create_items", items=[*ITEMS, pasta])
    recipe = {
        "title": "Ragout",
        "servings": 2,
        "choices": [{"name": "Side", "pick": "one"}],
        "ingredients": [
            {"item": "Pasta", "amount": 200, "unit": "g", "choice": "Side"},
            {"item": "Rice", "choice": "Side"},
        ],
        "steps": [{"text": "Cook the rice.", "option": "Rice"}],
    }
    saved = call("create_recipe", recipe=recipe)
    assert saved["ingredients"][1]["option"] == saved["steps"][0]["option"] == "Rice"
    # What get_recipe returns can be sent back.
    changes = {name: saved[name] for name in ("choices", "ingredients", "steps")}
    assert call("update_recipe", recipe_id=1, changes=changes) == saved

    call("change_stock", changes=[{"item": "Rice", "action": "set", "level": "plenty"}])
    checked = call("check_recipe", recipe_id=1)
    assert checked["choices"][0]["picked"] == ["Rice"]
    assert checked["choices"][0]["not_picked"] == [
        {"option": "Pasta", "in_stock": {"Pasta": "0 g"}}
    ]
    checked = call("check_recipe", recipe_id=1, picks=["pasta"], servings=4)
    assert [(line["item"], line["uses"]) for line in checked["items"]] == [("Pasta", 400)]
    assert "not an option" in call("check_recipe", recipe_id=1, picks=["Onion"])


def test_plan_meals_and_shop(call, home_assistant):
    call("create_items", items=ITEMS)
    call("create_recipe", recipe=RECIPE)
    assert call("plan_meal", recipe_id=1)["servings"] == 4
    changed = call("change_meal", meal_id=1, action="update", servings=8)
    assert (changed["servings"], changed["possible"]) == (8, False)
    assert changed["missing"] == ["Onion", "Rice"]
    assert call("get_meal_plan")["to_buy"][0]["quantity"] == "4 pcs"

    assert "Not in the item catalog" in call("update_shopping_list", items=["Saffron"])
    assert len(call("update_shopping_list", items=["Onion"])["added_or_corrected"]) == 1
    listed = call("update_shopping_list")
    assert listed["shopping_list"] == "Einkaufsliste" and listed["already_listed"] == ["Onion"]
    assert [entry["summary"] for entry in home_assistant.entries] == ["Onion", "Rice"]

    assert call("change_meal", meal_id=1, action="cooked") == {"cooked": "Onion rice"}
    plan = call("get_meal_plan")
    assert (plan["meals"], plan["cooked_last"][0]["servings"]) == ([], 8)
    assert "no planned meal" in call("change_meal", meal_id=1, action="remove")


def test_put_shopping_away(call, home_assistant):
    bacon = {"name": "Bacon", "stockroom": "Fridge", "tracking": "measured", "unit": "g"}
    call("create_items", items=[*ITEMS, bacon])
    home_assistant.tick_off(
        ("Onion", "4 pcs"), ("Guanciale", "150 g"), ("Rice", ""), ("Baking paper", "")
    )
    found = call("get_purchases")
    assert found["shopping_list"] == "Einkaufsliste"
    onion, guanciale, rice, _ = found["purchases"]
    assert (onion["item"], onion["amount"], onion["stockroom"]) == ("Onion", 4, "Pantry")
    assert onion["ticked_off_on"] == "2026-12-29"
    assert (guanciale["item"], guanciale["quantity"]) == (None, "150 g")
    assert (rice["tracking"], rice["amount"]) == ("estimate", None)

    error = call("put_away_purchases", store=[{"entry_id": "uid-Guanciale"}])
    assert "not in the item catalog" in error and "Nothing was changed" in error
    error = call("put_away_purchases", store=[{"entry_id": "uid-Guanciale", "item": "Bacon"}])
    assert "how much" in error
    assert "entry_id or an item" in call("put_away_purchases", store=[{"amount": 1}])

    done = call(
        "put_away_purchases",
        store=[
            {"entry_id": "uid-Onion", "amount": 1, "unit": "kg", "pieces": 8},
            {"entry_id": "uid-Guanciale", "item": "Bacon", "amount": 100},
            {"entry_id": "uid-Guanciale", "item": "Bacon", "amount": 50, "stockroom": "Freezer"},
            {"entry_id": "uid-Rice"},
            {"item": "Onion", "amount": 2},
        ],
        remove=["uid-Baking paper"],
    )
    assert [line["in_stock"] for line in done["stored"]] == [
        "10 pcs",
        "150 g",
        "150 g",
        "plenty",
        "10 pcs",
    ]
    assert done["stored"][2]["stockroom"] == "Freezer"
    assert done["removed"] == ["Baking paper"] and "note" not in done
    assert home_assistant.entries == [] and call("get_purchases")["purchases"] == []
    assert "Call get_purchases again" in call(
        "put_away_purchases", store=[{"entry_id": "uid-Rice"}]
    )


def test_check_recipe_follows_the_plan(call):
    call("create_items", items=ITEMS)
    call("create_recipe", recipe=RECIPE)
    other = {"title": "Soup", "servings": 1, "steps": [], "ingredients": [{"item": "Onion"}]}
    other["ingredients"][0]["amount"] = 2
    call("create_recipe", recipe=other)
    call(
        "change_stock",
        changes=[
            {"item": "Onion", "action": "add", "amount": 3},
            {"item": "Rice", "action": "set", "level": "plenty"},
        ],
    )
    names = [recipe["title"] for recipe in call("list_recipes", nothing_missing=True)["recipes"]]
    assert names == ["Onion rice", "Soup"]
    assert call("check_recipe", recipe_id=2)["items"][0]["status"] == "enough"

    # The meal needs 2 of the 3 onions. It must not count against itself.
    call("plan_meal", recipe_id=1)
    checked = call("check_recipe", recipe_id=2)
    assert (checked["meal_id"], checked["items"][0]["status"]) == (None, "missing")
    checked = call("check_recipe", recipe_id=1)
    assert (checked["meal_id"], checked["items"][0]["status"]) == (1, "enough")
    assert call("list_recipes", nothing_missing=True)["recipes"] == []

    call("plan_meal", recipe_id=1, servings=2)
    checked = call("check_recipe", recipe_id=1, meal_id=2)
    assert (checked["servings"], checked["items"][0]["uses"]) == (2, 1)
    assert "not for 'Soup'" in call("check_recipe", recipe_id=2, meal_id=1)
    assert "no planned meal" in call("check_recipe", recipe_id=1, meal_id=9)


def test_planned_picks_and_days_can_be_removed(call):
    call("create_items", items=ITEMS)
    recipe = {
        "title": "Steak",
        "servings": 2,
        "keeps_days": 3,
        "choices": [{"name": "Side", "pick": "one", "optional": True}],
        "ingredients": [{"item": "Rice", "choice": "Side"}, {"item": "Onion", "amount": 1}],
        "steps": [],
    }
    call("create_recipe", recipe=recipe)
    assert call("list_recipes")["recipes"][0]["has_choices"] is True
    assert call("plan_meal", recipe_id=1, picks=["Rice"])["picked"] == ["Rice"]
    assert call("check_recipe", recipe_id=1)["choices"][0]["picked"] == ["Rice"]
    assert call("change_meal", meal_id=1, action="update", servings=4)["picked"] == ["Rice"]
    assert call("change_meal", meal_id=1, action="update", picks=[])["picked"] == []
    assert call("update_recipe", recipe_id=1, changes={"title": "Beef"})["keeps_days"] == 3
    assert call("update_recipe", recipe_id=1, changes={"keeps_days": 0})["keeps_days"] is None


def test_move_stock_and_correct_expiry_dates(call):
    pasta = {"name": "Pasta", "stockroom": "Pantry", "tracking": "staple", "unit": "pack"}
    call("create_items", items=[*ITEMS, pasta])
    recipe = {"title": "Chili", "servings": 8, "ingredients": [{"item": "Onion"}], "steps": []}
    call("create_recipe", recipe={**recipe, "keeps_days": 3})
    call("store_cooked", recipe_id=1, servings=8, cooked_on="2026-12-30")
    batch = call("get_stock", tag="cooked")["stock"][0]["batches"][0]
    dates = {"expires_on": "2027-01-02", "cooked_on": "2026-12-30"}
    assert batch == {"batch_id": batch["batch_id"], "in_stock": "8 servings", **dates}

    def change(**fields):
        result = call("change_batches", changes=[{"batch_id": batch["batch_id"], **fields}])
        if isinstance(result, str):
            return result
        return [
            (line["stockroom"], line["in_stock"], line.get("expires_on"))
            for line in result["changed"][0]["batches"]
        ]

    assert "only 8 servings" in change(amount=9, stockroom="Freezer")
    assert "needs a stockroom" in change(amount=2)
    assert "not a date" in change(expires_on="tomorrow")
    fridge = ("Fridge", "4 servings", "2027-01-02")
    freezer = ("Freezer", "4 servings", None)
    assert change(amount=4, stockroom="freezer", expires_on="") == [fridge, freezer]
    assert change(expires_on="2027-01-04") == [("Fridge", "4 servings", "2027-01-04"), freezer]
    # The rest joins what is in the freezer already, and keeps the day it was cooked.
    assert change(stockroom="Freezer", expires_on="") == [("Freezer", "8 servings", None)]
    assert call("get_stock", tag="cooked")["stock"][0]["cooked_on"] == "2026-12-30"
    assert "no longer exists" in change(stockroom="Fridge")

    call(
        "change_stock",
        changes=[
            {"item": "Rice", "action": "set", "level": "low"},
            {"item": "Pasta", "action": "add", "amount": 2},
            {"item": "Pasta", "action": "open"},
        ],
    )
    batches = {row["item"]: row["batches"] for row in call("get_stock")["stock"]}
    opened, closed = [line["batch_id"] for line in batches["Pasta"]]
    rice = batches["Rice"][0]["batch_id"]
    # One mistake undoes all changes.
    moves = [{"batch_id": number, "stockroom": "Fridge"} for number in (rice, opened)]
    wrong = {"batch_id": opened, "stockroom": "Fridge", "amount": 0.5}
    assert "as a whole" in call("change_batches", changes=[moves[0], wrong])
    assert call("get_stock", stockroom="Pantry")["stock"][1]["item"] == "Rice"
    moved = call("change_batches", changes=moves)["changed"]
    assert moved[0]["batches"] == [{"stockroom": "Fridge", "batch_id": rice, "in_stock": "low"}]
    assert [line["stockroom"] for line in moved[1]["batches"]] == ["Fridge", "Pantry"]
    assert "whole closed packages" in call(
        "change_batches", changes=[{"batch_id": closed, "stockroom": "Fridge", "amount": 0.5}]
    )
