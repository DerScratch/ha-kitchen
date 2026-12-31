from datetime import date

import pytest

from kitchen import catalog, cooked, recipes, stock
from kitchen.catalog import Item, save_item
from kitchen.errors import KitchenError
from kitchen.recipes import Ingredient, Recipe


def add_recipe(db, title):
    recipe = Recipe(title, 8, ingredients=[Ingredient("Oil", 1, "bottle")])
    return recipes.get_recipe(db, recipes.save_recipe(db, recipe))


def test_servings_get_an_item_that_stays_with_the_recipe(db):
    recipe = add_recipe(db, "Chimichurri")
    item = cooked.store(db, recipe, 6, cooked_on="2026-12-30", expires_on="2027-01-05")
    assert (item.name, item.stockroom, catalog.category(item)) == (
        "Chimichurri",
        "Fridge",
        "Cooked",
    )

    recipe.title = "Chimichurri Sauce"
    recipes.save_recipe(db, recipe)
    assert cooked.store(db, recipe, 2, "Freezer").id == item.id
    assert [
        (entry["amount"], entry["stockroom"], entry["cooked_on"], entry["expires_on"])
        for entry in stock.entries(db, item.id)
    ] == [
        (6, "Fridge", "2026-12-30", "2027-01-05"),
        (2, "Freezer", date.today().isoformat(), None),
    ]


def test_days_are_kept_apart_and_the_oldest_is_used_first(db):
    recipe = add_recipe(db, "Soup")
    cooked.store(db, recipe, 2, cooked_on="2026-12-31")
    cooked.store(db, recipe, 1, cooked_on="2026-12-31")
    item = cooked.store(db, recipe, 2, cooked_on="2026-12-29")
    stock.use(db, item, 1)
    assert stock.summary(db, item) == "4 servings"
    found = [(entry["amount"], entry["cooked_on"]) for entry in stock.entries(db, item.id)]
    assert found == [(1, "2026-12-29"), (3, "2026-12-31")]
    stock.use(db, item, 3)
    assert stock.summary(db, item) == "1 serving"


def test_expiry_follows_from_the_recipe_in_the_fridge_only(db):
    recipe = add_recipe(db, "Curry")
    assert cooked.expiry(db, recipe) is None
    recipe.keeps_days = 3
    recipes.save_recipe(db, recipe)
    recipe = recipes.get_recipe(db, recipe.id)
    assert cooked.expiry(db, recipe, cooked_on="2026-12-30") == "2027-01-02"
    assert cooked.expiry(db, recipe, "Freezer") is None

    recipe.keeps_days = 0
    with pytest.raises(KitchenError):
        recipes.save_recipe(db, recipe)


def test_bought_items_with_the_same_name_stay_separate(db):
    save_item(db, Item("BBQ Sauce", "Pantry", "staple", "bottle"))
    recipe = add_recipe(db, "BBQ Sauce")
    item = cooked.store(db, recipe, 8)
    assert item.name == "BBQ Sauce (cooked)"

    # After deleting the item or the recipe, storing works again.
    catalog.delete_item(db, item.id)
    item = cooked.store(db, recipe, 8)
    recipes.delete_recipe(db, recipe.id)
    assert cooked.store(db, add_recipe(db, "BBQ Sauce"), 1).id == item.id
