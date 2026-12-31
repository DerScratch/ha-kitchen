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
