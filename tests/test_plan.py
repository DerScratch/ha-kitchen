import pytest
from starlette.testclient import TestClient

from kitchen import plan, recipes, shopping, stock
from kitchen.access import INGRESS_PROXY
from kitchen.catalog import Item, item_by_name, save_item
from kitchen.errors import KitchenError, NotFoundError
from kitchen.recipes import Choice, Ingredient, Recipe
from kitchen.shopping import Entry
from kitchen.web import create_app


def save(db, title, *ingredients, **fields):
    return recipes.save_recipe(db, Recipe(title, 2, ingredients=list(ingredients), **fields))


def buy(db):
    lines = shopping.to_buy(plan.meals(db))
    return {line.item.name: (line.quantity, line.needed) for line in lines}


def test_meals_share_the_stock(db, item):
    soup = save(db, "Soup", Ingredient("Onion", 3))
    salad = save(db, "Salad", Ingredient("Onion", 2))
    stock.add(db, item("Onion"), 4)
    plan.add(db, soup)
    second = plan.add(db, salad)
    assert [meal.missing for meal in plan.meals(db)] == [[], ["Onion"]]
    assert plan.meals(db)[1].needs[0].in_stock == "4 pcs, 3 pcs planned"
    assert buy(db) == {"Onion": ("1 pcs", True)}

    plan.update(db, second, 1)
    assert [meal.missing for meal in plan.meals(db)] == [[], []]
    plan.remove(db, second)
    assert plan.reserved(db) == {item("Onion").id: 3}


def test_servings_follow_the_recipe_until_they_are_set(db):
    soup = save(db, "Soup", Ingredient("Onion", 3))
    first, second = plan.add(db, soup), plan.add(db, soup, 6)
    recipes.save_recipe(db, Recipe("Soup", 4, id=soup, ingredients=[Ingredient("Onion", 4)]))
    assert [meal.recipe.servings for meal in plan.meals(db)] == [4, 6]
    assert [meal.needs[0].amount for meal in plan.meals(db)] == [4, 6]
    with pytest.raises(KitchenError):
        plan.update(db, first, 0)

    plan.finish(db, first, 4)
    assert [meal.id for meal in plan.meals(db)] == [second]
    assert [row["title"] for row in plan.cooked(db)] == ["Soup"]
    with pytest.raises(NotFoundError):
        plan.remove(db, first)
    recipes.delete_recipe(db, soup)
    assert plan.meals(db) == []


def test_picks_are_kept_and_may_disappear(db, item):
    options = [Ingredient("Rice", choice="Side"), Ingredient("Pasta", 200, "g", choice="Side")]
    dish = save(db, "Curry", *options, choices=[Choice("Side", "one")])
    stock.set_level(db, item("Rice"), "plenty")
    plan.add(db, dish)
    picked = plan.add(db, dish, picks={"Side": ["Pasta"]})
    assert [meal.recipe.ingredients[0].item for meal in plan.meals(db)] == ["Rice", "Pasta"]
    # Of the choice, only what was picked is bought.
    assert buy(db) == {"Pasta": ("1 pack", True)}

    options[1] = Ingredient("Oil", choice="Side")
    recipes.save_recipe(
        db, Recipe("Curry", 2, id=dish, ingredients=options, choices=[Choice("Side", "one")])
    )
    assert plan.find(db, dish, picked).recipe.ingredients[0].item == "Rice"


def test_what_to_buy(db, item):
    save_item(db, Item("Flour", "Pantry", unit="kg"))
    save_item(db, Item("Cheese", "Fridge", unit="package"))
    dish = save(
        db,
        "Feast",
        Ingredient("Onion", 200, "g"),
        Ingredient("Minced meat", 0.4, "kg"),
        Ingredient("Pasta", 700, "g"),
        Ingredient("Flour", 123, "g"),
        Ingredient("Cheese", 0.5, "package"),
        Ingredient("Rice"),
        Ingredient("Milk", 1, "l"),
        Ingredient("Oil", 1, "tbsp", optional=True),
    )
    stock.add(db, item("Minced meat"), 149.5)
    stock.add(db, item("Pasta"), 1)
    stock.set_level(db, item("Rice"), "low")
    plan.add(db, dish)
    assert buy(db) == {
        "Cheese": ("1 package", True),
        "Flour": ("0.13 kg", True),
        "Minced meat": ("251 g", True),
        "Onion": ("2 pcs", True),
        "Pasta": ("1 pack", True),
        # These are for the person to decide.
        "Milk": ("1 carton", False),
        "Oil": ("1 bottle", False),
        "Rice": ("", False),
    }
    # Only the total is rounded up to whole packages.
    plan.add(db, save(db, "Noodles", Ingredient("Pasta", 100, "g")))
    assert buy(db)["Pasta"] == ("1 pack", True)


def test_optional_ingredients_are_not_kept_back(db, item):
    stock.add(db, item("Onion"), 1)
    plan.add(db, save(db, "Toast", Ingredient("Onion", 1, optional=True)))
    plan.add(db, save(db, "Soup", Ingredient("Onion", 1)))
    assert [meal.missing for meal in plan.meals(db)] == [[], []]


@pytest.mark.parametrize(
    ("name", "quantity", "listed"),
    [
        ("onion", "3 pcs", True),
        ("Zwiebel", "", True),
        ("3 Zwiebel", "", True),
        ("500 g onion", "", True),
        ("Onion", "0,45 kg", True),
        ("Onion", "2", False),
        ("Onion", "some", True),
        ("Red onion", "3 pcs", False),
    ],
)
def test_finds_what_is_on_the_list(db, name, quantity, listed):
    plan.add(db, save(db, "Soup", Ingredient("Onion", 3)))
    purchases = shopping.to_buy(plan.meals(db))
    shopping.find_entries(db, purchases, [Entry("1", name, quantity)])
    assert purchases[0].listed == listed


@pytest.fixture
def client(database, home_assistant):
    with database.connect() as db:
        save_item(db, Item("Onion", "Pantry"))
        save_item(db, Item("Rice", "Pantry", "estimate"))
        stock.add(db, item_by_name(db, "Onion"), 4)
        save(db, "Soup", Ingredient("Onion", 3))
        save(db, "Curry", Ingredient("Onion", 2), Ingredient("Rice"))
    app = create_app(database, "0.1.0")
    with TestClient(app, client=(INGRESS_PROXY, 1234)) as client:
        yield client


def test_plan_shop_and_cook(client, home_assistant):
    client.post("/plan", data={"recipe": "1", "servings": ""})
    page = client.post("/plan", data={"recipe": "2", "servings": "4"}).text
    assert "Everything in stock" in page and "Missing: Onion, Rice" in page

    page = client.get("/shopping").text
    assert "3 pcs" in page and "Put on Einkaufsliste" in page
    page = client.post("/shopping", data={"item": ["1", "2"]}).text
    entries = [(entry["summary"], entry["description"]) for entry in home_assistant.entries]
    assert entries == [("Onion", "3 pcs"), ("Rice", None)]
    assert "On the list already" in page and "Put on" not in page

    # More servings need more, which corrects the entry instead of adding a second one.
    client.post("/plan/1", data={"servings": "4"})
    assert "On the list: 3 pcs" in client.get("/shopping").text
    client.post("/shopping", data={"item": ["1", "2"]})
    assert [entry["description"] for entry in home_assistant.entries] == ["6 pcs", None]

    # Cooking from the recipe list ticks off the planned meal too.
    page = client.get("/recipes/1").text
    assert "/recipes/1/cook?meal=1&amp;servings=4" in page and "Add to plan" not in page
    cook = "/recipes/1/cook?meal=1&servings=4"
    assert "ticks the meal off your plan" in client.get(cook).text
    done = client.post(cook, data={"item": "1", "use-1": "4"})
    assert done.url.path == "/plan"
    assert "Cooked" in done.text and "4 servings, " in done.text
    assert "Add to plan" in client.get("/recipes/1").text
    # A page that is still open must not tick off something else.
    assert client.post("/plan/1", data={"servings": "4"}).status_code == 404


def test_recipe_page_changes_the_planned_meal(client):
    client.post("/plan", data={"recipe": "1"})
    client.post("/plan", data={"recipe": "1", "servings": "6"})
    page = client.get("/recipes/1?meal=2").text
    assert 'name="servings" value="6"' in page and "Save to plan" not in page
    assert "4 pcs, 3 pcs planned" in page
    page = client.get("/recipes/1?meal=2&servings=2").text
    assert "Save to plan" in page and 'action="/plan/2"' in page
    page = client.post("/plan/2", data={"servings": "3"}).text
    assert 'name="servings" value="3"' in page
    assert client.post("/plan/2", data={"remove": "1"}).text.count('name="servings" value') == 1


def test_shopping_list_has_to_be_chosen(client, home_assistant, monkeypatch):
    client.post("/plan", data={"recipe": "2"})
    home_assistant.lists["todo.other"] = "Other"
    page = client.get("/shopping").text
    assert "choose the list in the" in page and "Put on" not in page
    assert client.post("/shopping", data={"item": "2"}).status_code == 400
    assert "Choose your shopping list" in client.get("/settings").text
    page = client.post("/settings/shopping-list", data={"list": "todo.other"}).text
    assert '<option value="todo.other" selected>' in page
    assert "Choose your shopping list" not in page
    assert "Put on Other" in client.get("/shopping").text

    monkeypatch.setenv("SUPERVISOR_URL", "http://127.0.0.1:1")
    page = client.get("/shopping")
    assert page.status_code == 200
    assert "be reached for the shopping list" in page.text and "Rice" in page.text
    page = client.get("/settings")
    assert page.status_code == 200
    assert "be reached for the shopping list" in page.text and "Stockrooms" in page.text


def test_add_several_meals(client):
    assert 'href="/plan/add"' in client.get("/plan").text
    page = client.post("/plan", data={"recipe": "1", "servings": "3", "more": "1"})
    assert page.url.path == "/plan/add"
    assert "On your plan: 3 servings" in page.text
    page = client.post("/plan", data={"recipe": "1", "servings": "2,5", "more": "1"}).text
    assert "On your plan: 3 + 2.5 servings" in page


def test_choose_options_before_adding(client, database):
    with database.connect() as db:
        save(
            db,
            "Bowl",
            Ingredient("Rice", choice="Base"),
            Ingredient("Onion", 1, choice="Base"),
            Ingredient("Onion", 2, option="Fried onions", choice="Toppings"),
            Ingredient("Onion", 2, option="Raw onions", choice="Toppings"),
            choices=[Choice("Base"), Choice("Toppings", "any")],
        )
        recipe_id = next(row["id"] for row in recipes.recipe_list(db) if row["title"] == "Bowl")
    page = client.get("/plan/add").text
    # Only recipes with choices ask.
    assert page.count("data-popup") == 1 and f'action="/plan/add/{recipe_id}"' in page

    choose = f"/plan/add/{recipe_id}"
    page = client.get(choose, params={"servings": "4"}).text
    assert 'name="servings" value="4"' in page
    assert 'value="Onion" data-submit checked' in page
    assert 'value="Rice" data-submit checked' in client.get(f"{choose}?pick-0=Rice").text

    meal = {"recipe": recipe_id, "servings": "4", "more": "1", "pick-0": "Rice"}
    # Nothing is planned while something is wrong with the picks.
    response = client.post("/plan", data=meal | {"pick-1": ""})
    assert response.url.path == choose and "Pick at least one." in response.text
    assert 'value="Rice" data-submit checked' in response.text
    response = client.post("/plan", data=meal | {"pick-1": ["Fried onions", "Unicorn"]})
    assert response.url.path == choose and "Unicorn" in response.text
    with database.connect() as db:
        assert plan.meals(db) == []

    response = client.post("/plan", data=meal | {"pick-1": ["Fried onions", ""]})
    assert response.url.path == "/plan/add" and "On your plan: 4 servings" in response.text
    assert "with Rice, Fried onions" in client.get("/plan").text
    # The choice stays, whatever is in stock later.
    with database.connect() as db:
        stock.set_level(db, item_by_name(db, "Rice"), "empty")
        assert plan.meals(db)[0].missing == ["Rice"]
        stock.add(db, item_by_name(db, "Onion"), 10)
    # Adding it again starts with what is in stock, not with the planned meal.
    assert 'value="Onion" data-submit checked' in client.get(choose).text
