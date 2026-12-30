import pytest

from kitchen import catalog, recipes, stock
from kitchen.errors import KitchenError
from kitchen.recipes import Choice, Ingredient, Recipe, Step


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


def test_packages_are_compared_by_amount(db, item):
    recipe = save(db, Ingredient("Pasta", 600, "g"), Ingredient("Oil", 2, "tbsp"))

    def statuses():
        return [need.status for need in recipes.needs(db, recipe)]

    assert statuses() == ["missing", "missing"]
    stock.add(db, item("Pasta"), 1)
    stock.set_opened(db, item("Oil"), 0.5)
    assert statuses() == ["missing", "check"]
    stock.set_opened(db, item("Pasta"), 100, "g")
    stock.add(db, item("Oil"), 1)
    assert statuses() == ["enough", "enough"]
    assert recipes.use_amount(recipes.needs(db, recipe)[0]) == (pytest.approx(600), "g")


def test_average_weights_leave_room_for_doubt(db, item):
    recipe = save(db, Ingredient("Onion", 500, "g"), Ingredient("Minced meat", 500, "g"))
    stock.add(db, item("Onion"), 3)
    stock.add(db, item("Minced meat"), 480)
    assert [need.status for need in recipes.needs(db, recipe)] == ["check", "missing"]


@pytest.mark.parametrize(
    ("name", "amount", "unit", "text"),
    [
        ("Onion", 360, "g", "about 2–3 pcs"),
        ("Onion", 2, "pcs", "about 300 g"),
        ("Onion", 2, "tbsp", ""),
        ("Minced meat", 300, "g", ""),
        ("Onion", None, None, ""),
    ],
)
def test_amounts_are_also_shown_in_the_other_unit(item, name, amount, unit, text):
    assert recipes.other_unit(item(name), Ingredient(name, amount, unit)) == text


SIDE = Choice("Side")
SHARED = Choice("Vegetables", "any", amount=600, unit="g")


def test_choice_picks_what_is_in_stock_and_expires_first(db, item):
    recipe = save(
        db,
        Ingredient("Onion", 1),
        Ingredient("Pasta", 200, "g", choice="side"),
        Ingredient("Rice", choice="Side"),
        Ingredient("Minced meat", 100, "g", choice="Side", option="Meatballs"),
        Ingredient("Milk", 100, "ml", choice="Side", option="meatballs"),
        steps=[Step("Boil it.", 8, "pasta"), Step("Roll them.", option="Meatballs"), Step("Eat.")],
        choices=[SIDE],
    )

    def used(picks=None):
        picked = recipes.pick(db, recipe, picks)
        return [line.item for line in picked.ingredients], [step.number for step in picked.steps]

    assert used() == (["Onion", "Pasta"], [1, 3])  # Nothing is there, so it is the first one.
    stock.set_level(db, item("Rice"), "plenty")
    assert used() == (["Onion", "Rice"], [3])
    stock.add(db, item("Minced meat"), 100, expires_on="2030-01-01")
    stock.add(db, item("Milk"), 1)
    assert used() == (["Onion", "Minced meat", "Milk"], [2, 3])
    assert used({"Side": ["Pasta"]}) == (["Onion", "Pasta"], [1, 3])
    for wrong in (["Pasta", "Rice"], ["Oil"]):
        with pytest.raises(KitchenError):
            recipes.pick(db, recipe, {"Side": wrong})


def test_picked_options_share_the_total(db, item):
    recipe = save(
        db,
        *[Ingredient(name, choice="Vegetables") for name in ("Onion", "Minced meat", "Pasta")],
        choices=[SHARED],
    )

    def amounts(picks=None, servings=4):
        picked = recipes.pick(db, recipes.scale(recipe, servings), picks)
        return {line.item: line.amount for line in picked.ingredients}

    assert amounts() == {"Onion": 600}
    stock.add(db, item("Onion"), 2)
    stock.add(db, item("Minced meat"), 300)
    stock.add(db, item("Pasta"), 1)
    assert amounts() == {"Onion": 200, "Minced meat": 200, "Pasta": 200}
    stock.set_total(db, item("Onion"), 1)  # 150 g are not enough for a third.
    assert amounts() == {"Minced meat": 300, "Pasta": 300}
    assert amounts(servings=2) == {"Onion": 100, "Minced meat": 100, "Pasta": 100}
    # Any other item can join, and an alias finds the option.
    assert amounts({"Vegetables": ["Zwiebel", "Rice"]}) == {"Onion": 300, "Rice": 300}
    assert amounts({"Vegetables": []}) == {}


def test_optional_choice_is_left_out(db):
    choice = Choice("Variant", optional=True)
    lines = [Ingredient(name, choice="Variant", option="Rich") for name in ("Oil", "Milk")]
    recipe = save(db, *lines, choices=[choice])
    assert recipes.pick(db, recipe).ingredients == []
    assert len(recipes.pick(db, recipe, {"Variant": ["rich"]}).ingredients) == 2


@pytest.mark.parametrize(
    ("choices", "lines", "steps", "message"),
    [
        ([SIDE], [Ingredient("Rice", choice="Side")], [], "at least two options"),
        ([SIDE, SIDE], [], [], "two choices"),
        ([], [Ingredient("Rice", choice="Side")], [], "no choice 'Side'"),
        ([Choice("Side", amount=5)], [], [], "only a choice where you can pick several"),
        ([SHARED], [Ingredient("Rice", 5, choice="Vegetables")], [], "leave out its own amount"),
        ([SIDE], [Ingredient("Rice", choice="Side", optional=True)], [], "can't be optional"),
        ([], [Ingredient("Rice")], [Step("Cook.", option="Rice")], "no choice has this option"),
    ],
)
def test_wrong_choices_are_explained(db, choices, lines, steps, message):
    with pytest.raises(KitchenError, match=message):
        save(db, *lines, choices=choices, steps=steps)


def test_categories_start_with_meals_and_end_with_cocktails():
    names = ["Cocktail", "", "Sauce", "Grillen", "Dessert", "Salat", "Mains", "side dish"]
    groups = recipes.by_category([{"category": name} for name in names])
    assert [name for name, _ in groups] == [
        *("Mains", "side dish", "Salat"),
        *("Grillen", "No category"),
        *("Dessert", "Sauce", "Cocktail"),
    ]
