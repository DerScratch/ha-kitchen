import pytest

from kitchen import catalog, recipes, stock
from kitchen.errors import KitchenError
from kitchen.recipes import Ingredient, Recipe, Step


def save(db, *ingredients, **fields):
    recipe = Recipe("Bolognese", 4, ingredients=list(ingredients), **fields)
    return recipes.get_recipe(db, recipes.save_recipe(db, recipe))


def test_recipe_is_kept_and_scaled(db):
    recipe = save(
        db,
        Ingredient("zwiebel", 300, "G", "chopped"),
        Ingredient("Rice"),
        steps=[Step("Fry."), Step("Simmer.", 90)],
        tags=["Pasta", "pasta "],
    )
    assert recipe.ingredients[0].item == "Onion"
    assert recipe.tags == ["pasta"]
    assert recipe.steps[1].timer_minutes == 90

    scaled = recipes.scale(recipe, 6)
    assert [line.amount for line in scaled.ingredients] == [450, None]


def test_unknown_ingredients_save_nothing(db):
    with pytest.raises(KitchenError, match="Not in the item catalog: Saffron"):
        save(db, Ingredient("Onion", 1), Ingredient("Saffron"))
    assert recipes.recipe_list(db) == []


def test_titles_are_unique(db):
    recipe = save(db)
    with pytest.raises(KitchenError, match="already is a recipe"):
        recipes.save_recipe(db, Recipe("BOLOGNESE", 2))
    recipes.save_recipe(db, recipe)


def test_used_items_cannot_be_deleted(db, item):
    recipe = save(db, Ingredient("Onion", 1))
    with pytest.raises(KitchenError, match="Bolognese"):
        catalog.delete_item(db, item("Onion").id)
    recipes.delete_recipe(db, recipe.id)
    catalog.delete_item(db, item("Onion").id)


def test_needs_compare_with_the_stock(db, item):
    recipe = save(
        db,
        Ingredient("Onion", 300, "g"),
        Ingredient("Onion", 1, "pcs"),
        Ingredient("Milk", 200, "ml"),
        Ingredient("Minced meat", 1, "kg"),
        Ingredient("Rice", 1, "cup"),
    )

    def statuses():
        return {need.item.name: need.status for need in recipes.needs(db, recipe)}

    assert statuses() == {
        "Onion": "missing",
        "Milk": "check",
        "Minced meat": "missing",
        "Rice": "missing",
    }
    stock.add(db, item("Onion"), 3)
    stock.add(db, item("Milk"), 1)
    stock.add(db, item("Minced meat"), 999)
    stock.set_level(db, item("Rice"), "low")
    assert statuses() == {
        "Onion": "enough",
        "Milk": "enough",
        "Minced meat": "missing",
        "Rice": "check",
    }
    onion = recipes.needs(db, recipe)[0]
    assert onion.amount == pytest.approx(3)


def test_units_without_conversion_must_be_checked(db, item):
    stock.add(db, item("Minced meat"), 500)
    need = recipes.needs(db, save(db, Ingredient("Minced meat", 2, "pack")))[0]
    assert (need.status, need.reason) == ("check", "No conversion from pack to g.")
