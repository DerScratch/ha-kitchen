import re
from dataclasses import replace

import pytest
from starlette.testclient import TestClient

from kitchen import put_away, stock
from kitchen.access import INGRESS_PROXY
from kitchen.catalog import Item, find_item_id, get_item, item_by_name, save_item
from kitchen.errors import KitchenError
from kitchen.put_away import Purchase
from kitchen.shopping import Entry
from kitchen.units import Conversion
from kitchen.web import create_app

LIST = "todo.einkaufsliste"


@pytest.fixture
def kitchen(database, home_assistant):
    with database.connect() as db:
        size = [Conversion("pcs", 150, "g")]
        save_item(db, Item("Onion", "Pantry", aliases=["Zwiebel"], conversions=size))
        save_item(db, Item("Guanciale", "Fridge", unit="g", track_expiry=True))
        save_item(db, Item("Bacon", "Fridge", unit="g", track_expiry=True))
        save_item(db, Item("Rice", "Pantry", "estimate"))
        save_item(db, Item("Butter", "Fridge", "staple", "package", rebuy_amount=2))
        save_item(db, Item("Parsley", "Fridge", unit="bunch"))
    return database


def in_stock(database):
    with database.connect() as db:
        return {
            (entry["stockroom"], entry["item_id"]): entry["amount"] or entry["level"]
            for entry in stock.entries(db)
        }


@pytest.mark.parametrize(
    ("name", "quantity", "item", "amount"),
    [
        ("onion", "3 pcs", "Onion", 3),
        ("3 Zwiebel", "", "Onion", 3),
        ("500 g onion", "", "Onion", 3),
        ("Onion", "", "Onion", None),
        ("Onion", "a few", "Onion", None),
        ("Butter", "", "Butter", 2),
        ("Butter", "1 package", "Butter", 1),
        ("Parsley", "", "Parsley", 1),
        ("Guanciale", "0,15 kg", "Guanciale", 150),
        ("Rice", "1 kg", "Rice", None),
        ("Buter", "", None, None),
    ],
)
def test_suggestions(kitchen, name, quantity, item, amount):
    with kitchen.connect() as db:
        bought = put_away.suggest(db, Entry("1", name, quantity))
    assert (bought.item and bought.item.name) == item
    assert bought.amount == amount
    if item is None:
        assert bought.similar == ["Butter"]


def test_stores_everything_or_nothing(kitchen, home_assistant):
    home_assistant.tick_off(("Onion", ""), ("Butter", ""))
    purchases = [Purchase("Butter", 1, uid="uid-Butter"), Purchase("Onion", uid="uid-Onion")]
    with pytest.raises(put_away.PurchaseErrors) as caught:
        put_away.put_away(kitchen, purchases, [])
    assert list(caught.value.errors) == [1]
    assert in_stock(kitchen) == {} and len(home_assistant.entries) == 2
    with pytest.raises(KitchenError, match="not both"):
        put_away.put_away(kitchen, purchases[:1], ["uid-Butter"])
    assert len(home_assistant.entries) == 2


def test_never_stores_an_entry_twice(kitchen, home_assistant):
    home_assistant.tick_off(("Butter", ""), ("Rice", ""))
    butter = [Purchase("Butter", 1, uid="uid-Butter")]
    home_assistant.removal_fails = True
    result = put_away.put_away(kitchen, butter, [])
    assert result.list_error and len(home_assistant.entries) == 2
    # It is stored, so it is not offered again, although it is still on the list.
    assert [line.entry.name for line in put_away.ticked_off(kitchen, LIST)] == ["Rice"]
    with pytest.raises(KitchenError, match="has changed"):
        put_away.put_away(kitchen, butter, [])
    assert list(in_stock(kitchen).values()) == [1]

    home_assistant.removal_fails = False
    put_away.ticked_off(kitchen, LIST)
    assert [entry["summary"] for entry in home_assistant.entries] == ["Rice"]
    with kitchen.connect() as db:
        assert db.execute("SELECT * FROM put_away_entry").fetchall() == []


def test_open_entries_can_not_be_removed(kitchen, home_assistant):
    home_assistant.entries = [{"uid": "open", "summary": "Milk"}]
    assert put_away.ticked_off(kitchen, LIST) == []
    with pytest.raises(KitchenError, match="has changed"):
        put_away.put_away(kitchen, [], ["open"])
    assert len(home_assistant.entries) == 1


@pytest.fixture
def client(kitchen):
    app = create_app(kitchen, "0.1.0")
    with TestClient(app, client=(INGRESS_PROXY, 1234)) as client:
        yield client


def rows(*changes):
    """Return the form fields as the page sends them."""
    empty = dict.fromkeys("uid item new amount unit stockroom expires_on skip".split(), "")
    full = [{**empty, "level": "plenty", **change} for change in changes]
    return {name: [row[name] for row in full] for name in full[0]}


def test_put_away_page(client, kitchen, home_assistant):
    home_assistant.tick_off(
        ("Guanciale", "150 g"), ("Buter", ""), ("Rice", ""), ("Water", ""), ("Cocoa", "")
    )
    page = client.get("/put-away").text
    assert "<h2>29 Dec 2026</h2>" in page and 'data-suggest="Butter"' in page
    assert re.search(r'name="item" value="Guanciale".*?name="amount" value="150"', page, re.S)
    assert "<option selected>Fridge</option>" in page
    assert "5 ticked off" in client.get("/shopping").text

    changes = [
        {"uid": "uid-Guanciale", "item": "Bacon", "amount": "120", "expires_on": "2027-01-15"},
        {"uid": "uid-Buter"},
        {"uid": "uid-Rice", "item": "Rice", "level": "low", "stockroom": "Fridge"},
        {"uid": "uid-Water", "skip": "1"},
        {"uid": "uid-Cocoa", "item": "Cocoa", "stockroom": "Pantry"},
        {"item": "onion", "amount": "1,5", "unit": "kg"},
        {},
    ]
    response = client.post("/put-away", data=rows(*changes))
    # Nothing is lost while something is wrong.
    assert response.status_code == 400 and in_stock(kitchen) == {}
    assert "Not in the item catalog: Cocoa" in response.text
    assert 'name="amount" value="120"' in response.text and "1,5" in response.text
    assert response.text.count("data-skipped") == 1
    # A new item needs an amount and a stockroom.
    changes[4]["new"] = "1"
    response = client.post("/put-away", data=rows(*changes))
    assert "&#39;Cocoa&#39;: enter how much" in response.text and "data-new" in response.text
    changes[4] |= {"amount": "2", "stockroom": ""}
    response = client.post("/put-away", data=rows(*changes))
    assert "&#39;Cocoa&#39;: choose a stockroom" in response.text
    changes[4] |= {"amount": "x", "stockroom": "Pantry"}
    assert "is not a number" in client.post("/put-away", data=rows(*changes)).text
    with kitchen.connect() as db:
        assert find_item_id(db, "Cocoa") is None

    changes[4]["amount"] = "2"
    page = client.post("/put-away", data=rows(*changes))
    assert page.url.path == "/put-away" and page.status_code == 200
    assert "Stored 4 items, removed 1 without storing." in page.text
    with kitchen.connect() as db:
        ids = {name: item_by_name(db, name).id for name in ("Onion", "Bacon", "Rice", "Cocoa")}
        assert stock.entries(db, ids["Bacon"])[0]["expires_on"] == "2027-01-15"
    assert in_stock(kitchen) == {
        ("Pantry", ids["Onion"]): 10,
        ("Fridge", ids["Bacon"]): 120,
        ("Fridge", ids["Rice"]): "low",
        ("Pantry", ids["Cocoa"]): 2,
    }
    # What has no item yet stays on the list.
    assert [entry["summary"] for entry in home_assistant.entries] == ["Buter"]


def test_put_away_without_home_assistant(client, kitchen, monkeypatch):
    monkeypatch.setenv("SUPERVISOR_URL", "http://127.0.0.1:1")
    page = client.get("/put-away")
    assert page.status_code == 200 and "be reached for the shopping list" in page.text
    page = client.post("/put-away", data=rows({"item": "Butter", "amount": "1"}))
    assert "Stored 1 item." in page.text
    assert len(in_stock(kitchen)) == 1


def test_first_stockroom_becomes_the_usual_one(client, kitchen):
    def usual():
        with kitchen.connect() as db:
            item = item_by_name(db, "Steak")
            return item.stockroom, item.has_stockroom

    # A recipe that needs it says nothing about where it is kept.
    form = {"title": "Steak", "servings": "2", "create_items": "1", "ingredient_item": "Steak"}
    form |= dict.fromkeys(("ingredient_amount", "ingredient_unit", "ingredient_note"), "")
    form |= dict.fromkeys(("ingredient_optional", "ingredient_option"), "")
    client.post("/recipes/new", data=form)
    assert usual() == ("Pantry", False)

    put_away.put_away(kitchen, [Purchase("Steak", 2, stockroom="Fridge")], [])
    assert usual() == ("Fridge", True)
    # From then on it stays, wherever it is stored.
    put_away.put_away(kitchen, [Purchase("Steak", 1, stockroom="Freezer")], [])
    assert usual() == ("Fridge", True)
    put_away.put_away(kitchen, [Purchase("Onion", 1, stockroom="Fridge")], [])
    with kitchen.connect() as db:
        assert item_by_name(db, "Onion").stockroom == "Pantry"
        # Saying it elsewhere counts too.
        new = save_item(db, Item("Leek", "Pantry", has_stockroom=False))
        save_item(db, replace(get_item(db, new), stockroom="Fridge"))
        assert get_item(db, new).has_stockroom
