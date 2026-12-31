import re
from datetime import date, timedelta
from urllib.parse import urlencode

import pytest
from starlette.testclient import TestClient

from kitchen import catalog, stock
from kitchen.access import INGRESS_PROXY
from kitchen.catalog import Item, save_item
from kitchen.units import Conversion
from kitchen.web import create_app

INGRESS = {"X-Ingress-Path": "/api/hassio_ingress/abc"}


@pytest.fixture
def app(database):
    database.record_version("0.1.0")
    return create_app(database, "0.1.0")


@pytest.fixture
def client(app):
    with TestClient(app, client=(INGRESS_PROXY, 1234), follow_redirects=False) as client:
        yield client


@pytest.fixture
def onion(database):
    with database.connect() as db:
        return save_item(db, Item("Onion", "Pantry"))


def recipe_form(**fields):
    form = {
        "title": "Soup",
        "servings": "2,5",
        "ingredient_item": ["Onion", ""],
        "ingredient_amount": ["1,5", ""],
        "ingredient_unit": ["", ""],
        "ingredient_note": ["", ""],
        "ingredient_optional": ["", ""],
        "ingredient_option": ["", ""],
        "step_text": ["Cook."],
        "step_timer": ["10"],
        "step_option": [""],
    }
    return form | fields


def test_health(client):
    assert client.get("/health").json() == {"status": "ok", "version": "0.1.0"}


def test_every_page_opens_empty_and_filled(client, onion):
    client.post("/recipes/new", data=recipe_form())
    paths = "/ /stock/count /items /items/new /items/1 /items/1/edit /recipes /recipes/new"
    paths += " /recipes/1 /recipes/1?servings=5 /recipes/1/edit /recipes/1/cook /settings"
    paths += " /plan /plan/add /shopping /put-away"
    for path in paths.split():
        page = client.get(path, headers=INGRESS)
        assert page.status_code == 200, path
        # Links must stay below the ingress path, or Home Assistant can't open them.
        links = re.findall(r'(?:href|src|action)="(/[^"]*)"', page.text)
        assert links and all(link.startswith(INGRESS["X-Ingress-Path"]) for link in links)


def test_text_is_escaped(client):
    created = client.post(
        "/items/new", data={"name": "<b>Käse</b>", "stockroom": "Fridge", "tracking": "measured"}
    )
    assert created.status_code == 303
    assert "&lt;b&gt;Käse&lt;/b&gt;" in client.get(created.headers["location"]).text


def test_rejected_form_keeps_what_was_typed(client):
    response = client.post("/recipes/new", data=recipe_form(title="My soup"))
    assert response.status_code == 400
    assert "Not in the item catalog: Onion" in response.text
    assert 'value="My soup"' in response.text

    created = client.post("/recipes/new", data=recipe_form(create_items="1"))
    assert created.status_code == 303
    assert "2.5" in client.get(created.headers["location"]).text


def test_cooking_takes_out_only_what_is_confirmed(client, onion):
    client.post("/recipes/new", data=recipe_form())
    client.post(f"/items/{onion}/stock", data={"amount": "4", "stockroom": "Pantry"})
    assert 'value="1.5"' in client.get("/recipes/1/cook").text
    client.post("/recipes/1/cook", data={"item": onion, f"use-{onion}": "1"})
    assert "3 pcs" in client.get("/").text


def test_cooking_can_use_everything_and_store_servings(client, database, onion):
    with database.connect() as db:
        oil = save_item(db, Item("Oil", "Pantry", "staple", "bottle"))
        stock.add(db, catalog.get_item(db, oil), 2)
        stock.add(db, catalog.get_item(db, onion), 4)
    form = recipe_form(
        ingredient_item=["Onion", "Oil"], ingredient_amount=["1,5", ""], ingredient_unit=["", ""]
    )
    client.post("/recipes/new", data=form)
    page = client.get("/recipes/1/cook").text
    assert f'data-all="4" aria-controls="use-{onion}"' in page
    assert "None left at all" in page

    used = {"item": [onion, oil], f"use-{onion}": "4", f"left-{oil}": "none"}
    # Nothing is stored unless somebody enters servings.
    store = {"store_servings": "0", "store_stockroom": "Fridge", "cooked_on": "2026-12-30"}
    client.post("/recipes/1/cook", data={**used, **store})
    assert "Nothing in stock" in client.get("/").text

    store |= {"store_servings": "2,5", "expires_on": "2027-01-04"}
    assert client.post("/recipes/1/cook", data=store).status_code == 303
    page = client.get("/").text
    assert "<h2>Cooked</h2>" in page and "2.5 servings" in page
    assert "Cooked 30 Dec 2026" in page and "4 Jan 2027" in page

    # Correcting the entry keeps the day it was cooked.
    entry = {"amount": "2", "stockroom": "Freezer", "cooked_on": "2026-12-30"}
    item_page = client.get("/items/3").text
    assert 'name="cooked_on" value="2026-12-30"' in item_page
    entry_id = re.search(r'action="/stock/(\d+)"', item_page)[1]
    client.post(f"/stock/{entry_id}", data=entry)
    assert "Cooked 30 Dec 2026" in client.get("/").text

    wrong = client.post("/recipes/1/cook", data={**store, "cooked_on": "yesterday"})
    assert wrong.status_code == 400


def test_recipe_suggests_the_expiry_date(client, onion):
    assert client.post("/recipes/new", data=recipe_form(keeps_days="1,5")).status_code == 400
    client.post("/recipes/new", data=recipe_form(keeps_days="4"))
    assert 'name="keeps_days" value="4"' in client.get("/recipes/1/edit").text
    assert "Keeps 4 days" in client.get("/recipes/1").text
    expires_on = date.today() + timedelta(days=4)
    page = client.get("/recipes/1/cook").text
    assert f'name="expires_on" value="{expires_on}" data-keeps="4" data-fridge="Fridge"' in page


def test_count_changes_only_corrected_rows(client, onion):
    client.post(f"/items/{onion}/stock", data={"amount": "4", "stockroom": "Pantry"})
    row = {"item": onion, "stockroom": "Pantry", "was": "4", "opened_was": "", "opened_now": ""}
    client.post("/stock/quick", data={**row, "action": "use"})
    client.post("/stock/count", data={**row, "now": "4"})
    assert "3 pcs" in client.get("/").text
    client.post("/stock/count", data={**row, "now": "7"})
    assert "7 pcs" in client.get("/").text


def test_stock_page_hides_what_has_run_out(client, database):
    with database.connect() as db:
        milk = save_item(db, Item("Milk", "Fridge", "staple", "carton"))
        rice = save_item(db, Item("Rice", "Pantry", "estimate"))
    milk_row = {"item": milk, "stockroom": "Fridge"}
    rice_row = {"item": rice, "stockroom": "Pantry"}

    def shown():
        return re.findall(r">(Milk|Rice)</a>", client.get("/").text)

    assert shown() == []
    counted = client.get("/stock/count").text
    assert "Milk" in counted and "Rice" in counted

    client.post(
        "/stock/count",
        data={**milk_row, "was": "0", "now": "1", "opened_was": "", "opened_now": ""},
    )
    client.post(f"/items/{rice}/stock", data={"level": "low", "stockroom": "Pantry"})
    assert sorted(shown()) == ["Milk", "Rice"]

    client.post("/stock/quick", data={**milk_row, "action": "use"})
    client.post("/stock/quick", data={**rice_row, "action": "empty"})
    assert shown() == []


def test_stock_page_groups_by_category(client, database):
    def headings(path):
        return re.findall(r"<h2>(.*?)</h2>", client.get(path).text)

    assert headings("/") == []
    with database.connect() as db:
        for name, tags in [
            ("Soap", []),
            ("Candle", ["party"]),
            ("Gouda", ["dairy", "cheese"]),
            ("Penne", ["pasta"]),
            ("Balsamico", ["vinegar"]),
        ]:
            item = Item(name, "Pantry", tags=tags)
            stock.add(db, catalog.get_item(db, save_item(db, item)), 2)
    groups = ["Use soon", "Cheese", "Pasta", "Oil &amp; vinegar", "Party", "Other"]
    assert headings("/") == groups
    assert "Nothing expires in the next 3 days" in client.get("/").text
    assert headings("/?view=place") == ["Pantry"]

    with database.connect() as db:
        stock.add(db, catalog.item_by_name(db, "Penne"), 1, expires_on="2020-01-01")
    assert "Expired 1 Jan 2020" in client.get("/").text

    # A quick change must not switch back to the other view.
    row = {"item": 1, "stockroom": "Pantry", "action": "use"}
    assert client.post("/stock/quick", data=row).headers["location"] == "/"
    changed = client.post("/stock/quick", data={**row, "view": "place"})
    assert changed.headers["location"] == "/?view=place"


def test_missing_things_are_not_found(client):
    for path in ("/items/9", "/recipes/9", "/recipes/9/edit"):
        assert client.get(path).status_code == 404


def test_other_clients_are_rejected(app):
    other = TestClient(app, client=("172.30.33.5", 1234))
    headers = {"X-Forwarded-For": INGRESS_PROXY}
    assert other.get("/", headers=headers).status_code == 403
    assert other.post("/settings/stockrooms", data={"name": "x"}).status_code == 403


def test_mcp_server_needs_the_key_from_every_client(app, database):
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    headers = {"Accept": "application/json, text/event-stream"}
    with TestClient(app, client=("172.30.32.1", 1234)) as core:
        assert core.post("/mcp", json=message, headers=headers).status_code == 401
        headers["Authorization"] = "Bearer wrong"
        assert core.post("/mcp", json=message, headers=headers).status_code == 401
        headers["Authorization"] = f"Bearer {database.access_key()}"
        response = core.post("/mcp", json=message, headers=headers)
        assert response.status_code == 200
        assert len(response.json()["result"]["tools"]) == 21


def test_opened_package_on_every_page(client, database):
    with database.connect() as db:
        size = [Conversion("pack", 500, "g")]
        pasta = save_item(db, Item("Pasta", "Pantry", "staple", "pack", conversions=size))
        oil = save_item(db, Item("Oil", "Pantry", "staple", "bottle"))
    pasta_row = {"item": pasta, "stockroom": "Pantry"}
    oil_row = {"item": oil, "stockroom": "Pantry"}
    for item_id in (pasta, oil):
        client.post(f"/items/{item_id}/stock", data={"amount": "2", "stockroom": "Pantry"})

    client.post("/stock/quick", data={**oil_row, "action": "open"})
    client.post("/stock/quick", data={**oil_row, "left": "0.25"})
    assert "1 bottle + ¼ open" in client.get("/").text
    opened = {"opened_was": "", "opened_now": "80", "was": "2", "now": "2"}
    client.post("/stock/count", data={**pasta_row, **opened})
    assert "2 pack + 80 g open" in client.get("/").text
    assert 'value="80"' in client.get("/stock/count").text
    assert "80" in client.get(f"/items/{pasta}").text

    form = recipe_form(
        ingredient_item=["Pasta", "Oil"], ingredient_amount=["200", "1"], ingredient_unit=["g", ""]
    )
    client.post("/recipes/new", data=form)
    assert 'value="200"' in client.get("/recipes/1/cook").text
    used = {f"use-{pasta}": "200", f"unit-{pasta}": "g", f"left-{oil}": "new"}
    client.post("/recipes/1/cook", data={"item": [pasta, oil], **used})
    page = client.get("/").text
    assert "1 pack + 380 g open" in page and "1 open" in page

    client.post("/stock/quick", data={**oil_row, "left": "1", "action": "finish"})
    assert "Oil" not in client.get("/").text


def test_pieces_bought_by_weight(client, onion):
    bought = {"amount": "1", "unit": "kg", "pieces": "8", "stockroom": "Pantry"}
    client.post(f"/items/{onion}/stock", data=bought)
    page = client.get(f"/items/{onion}").text
    assert "8 pcs" in page and "1 pcs = 125 g" in page


def test_choices_from_editing_to_cooking(client, database, onion):
    with database.connect() as db:
        size = [Conversion("pcs", 100, "g")]
        for name in ("Rice", "Baguette", "Carrot", "Leek"):
            item = Item(name, "Pantry", conversions=size)
            stock.add(db, catalog.get_item(db, save_item(db, item)), 9)

    def ingredient(item, amount=""):
        row = {"item": item, "amount": amount, "unit": "", "note": "", "optional": "", "option": ""}
        return [(f"ingredient_{name}", value) for name, value in row.items()]

    def choice(name, pick, amount, unit):
        row = {"name": name, "pick": pick, "optional": "", "amount": amount, "unit": unit}
        return [(f"choice_{key}", value) for key, value in row.items()]

    fields = [("title", "Fried rice"), ("servings", "2"), *ingredient("Onion", "1")]
    fields += choice("Side", "one", "600", "g")  # Left over from picking any.
    fields += [*ingredient("Rice", "1"), *ingredient("Baguette", "2")]
    fields += choice("Vegetables", "any", "600", "g")
    fields += [*ingredient("Carrot"), *ingredient("Leek")]
    fields += [("step_text", "Cook the rice."), ("step_timer", "10"), ("step_option", "rice")]
    form = {"Content-Type": "application/x-www-form-urlencoded"}
    created = client.post("/recipes/new", content=urlencode(fields), headers=form)
    assert created.status_code == 303

    page = client.get("/recipes/1").text
    assert re.findall(r'value="(\w+)" data-submit checked', page) == ["Rice", "Carrot", "Leek"]
    assert "Cook the rice." in page
    picks = "pick-0=Baguette&pick-1=Leek&pick-1=onion"
    page = client.get(f"/recipes/1?servings=4&{picks}").text
    assert re.findall(r'value="(\w+)" data-submit checked', page) == ["Baguette", "Leek", "Onion"]
    assert "Cook the rice." not in page
    assert "/recipes/1/cook?servings=4&amp;pick-0=Baguette&amp;pick-1=Leek" in page

    page = client.get(f"/recipes/1/cook?servings=4&{picks}").text
    assert "with Baguette, Leek, Onion" in page and "Carrot" not in page
    assert client.get("/recipes/1/edit").text.count('name="choice_name"') == 3  # One is a template.

    page = client.get("/recipes/1?pick-0=Gone&pick-1=Saffron").text
    assert "Not in the item catalog: Saffron" in page
    assert 'value="Rice" data-submit checked' in page
    assert "Pick at least one." in client.get("/recipes/1?pick-1=").text


def test_lists_can_be_filtered(client, database, onion):
    with database.connect() as db:
        save_item(db, Item("Milk", "Fridge"))
    client.post("/recipes/new", data=recipe_form())
    page = client.get("/recipes").text
    assert 'data-filter="No category"' in page
    assert 'data-filter="Nothing missing"' not in page
    client.post(
        f"/items/{onion}/stock", data={"amount": "50", "unit": "pcs", "stockroom": "Pantry"}
    )
    assert 'data-filter="Nothing missing"' in client.get("/plan/add").text
    page = client.get("/").text
    assert 'data-filter="Pantry"' in page
    assert 'data-filter="Fridge"' not in page
    assert 'data-filter="Fridge"' in client.get("/items").text
    assert 'data-filter="Fridge"' in client.get("/stock/count").text
