from dataclasses import replace

import pytest

from kitchen import catalog, stock
from kitchen.errors import KitchenError
from kitchen.units import Conversion


def test_items_are_found_by_name_and_alias(db, item):
    assert item("ZWIEBEL").name == "Onion"
    assert catalog.similar_names(db, "Onions") == ["Onion"]
    with pytest.raises(KitchenError, match=r"Onions \(similar: Onion\)"):
        item("Onions")


def test_a_name_belongs_to_one_item(db):
    with pytest.raises(KitchenError, match="already used by the item 'Onion'"):
        catalog.save_item(db, catalog.Item("zwiebel", "Pantry"))
    with pytest.raises(KitchenError, match="already used by the item 'Onion'"):
        catalog.save_item(db, catalog.Item("Shallot", "Pantry", aliases=["onion"]))


def test_changing_the_unit_converts_the_stock(db, item):
    stock.add(db, item("Onion"), 2)
    catalog.save_item(db, replace(item("Onion"), unit="kg"))
    assert stock.total(db, item("Onion").id) == pytest.approx(0.3)

    with pytest.raises(KitchenError, match="Add a conversion from kg to ml"):
        catalog.save_item(db, replace(item("Onion"), unit="ml"))
    with pytest.raises(KitchenError, match="Remove the stock"):
        catalog.save_item(db, replace(item("Onion"), tracking="estimate"))


@pytest.mark.parametrize(
    "conversions",
    [
        [Conversion("kg", 900, "g")],
        [Conversion("can", 400, "g"), Conversion("can", 1, "kg")],
        [Conversion("can", 0, "g")],
    ],
)
def test_contradicting_conversions_are_refused(db, item, conversions):
    with pytest.raises(KitchenError):
        catalog.save_item(db, replace(item("Milk"), conversions=conversions))


def test_only_empty_stockrooms_can_be_deleted(db):
    rooms = {room["name"]: room["id"] for room in catalog.stockrooms(db)}
    with pytest.raises(KitchenError, match="Move the items"):
        catalog.delete_stockroom(db, rooms["Pantry"])
    catalog.delete_stockroom(db, rooms["Freezer"])
    assert len(catalog.stockrooms(db)) == 2
