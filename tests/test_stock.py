from dataclasses import replace
from datetime import date

import pytest

from kitchen import stock
from kitchen.catalog import Item, save_item
from kitchen.errors import KitchenError
from kitchen.units import Conversion


def amounts(db, item):
    return [(entry["amount"], entry["expires_on"]) for entry in stock.entries(db, item.id)]


def test_stock_that_expires_first_is_used_first(db, item):
    meat = item("Minced meat")
    stock.add(db, meat, 500, expires_on="2027-01-05")
    stock.add(db, meat, 0.5, "kg", expires_on="2027-01-02")
    assert stock.use(db, meat, 600) == 0
    assert amounts(db, meat) == [(400, "2027-01-05")]


def test_using_more_than_there_is_reports_the_rest(db, item):
    stock.add(db, item("Onion"), 2)
    assert stock.use(db, item("Onion"), 5) == 3
    assert stock.entries(db, item("Onion").id) == []


def test_equal_stock_is_combined(db, item):
    stock.add(db, item("Onion"), 2)
    stock.add(db, item("Onion"), 300, "g")
    assert amounts(db, item("Onion")) == [(4, None)]


def test_count_corrects_one_stockroom_only(db, item):
    onion = item("Onion")
    stock.add(db, onion, 5)
    stock.add(db, onion, 3, stockroom="Fridge")
    stock.set_total(db, onion, 1, stockroom="fridge")
    assert stock.total(db, onion.id) == 6
    stock.set_total(db, onion, 0)
    assert stock.total(db, onion.id) == 0


def test_overview_marks_what_needs_attention(db, item):
    stock.add(db, item("Milk"), 1)
    stock.add(db, item("Minced meat"), 500, expires_on="2027-01-02")
    stock.set_level(db, item("Rice"), "low")

    rows = {row["item"].name: row for row in stock.overview(db, date(2026, 12, 29))}
    assert [name for name, row in rows.items() if row["low"]] == ["Milk", "Oil", "Pasta", "Rice"]
    assert not rows["Minced meat"]["expires_soon"]
    rows = {row["item"].name: row for row in stock.overview(db, date(2026, 12, 30))}
    assert rows["Minced meat"]["expires_soon"] and not rows["Minced meat"]["expired"]
    rows = {row["item"].name: row for row in stock.overview(db, date(2027, 1, 3))}
    assert rows["Minced meat"]["expired"]


def test_staples_that_ran_out_stay_visible(db, item):
    stock.add(db, item("Milk"), 1)
    stock.use(db, item("Milk"), 1)
    row = next(row for row in stock.overview(db) if row["item"].name == "Milk")
    assert (row["amount"], row["low"]) == (0, True)


def test_estimates_have_a_level_and_no_amount(db, item):
    with pytest.raises(KitchenError, match="Set its level"):
        stock.add(db, item("Rice"), 1)
    with pytest.raises(KitchenError, match="Set its amount"):
        stock.set_level(db, item("Onion"), "low")


@pytest.mark.parametrize("amount", [-1, float("nan"), float("inf"), 0])
def test_impossible_amounts_are_refused(db, item, amount):
    with pytest.raises(KitchenError):
        stock.add(db, item("Onion"), amount)


def packages(db, item):
    return [(entry["amount"], bool(entry["opened"])) for entry in stock.entries(db, item.id)]


def test_using_a_staple_opens_the_next_package(db, item):
    pasta = item("Pasta")
    stock.add(db, pasta, 1, "kg")
    assert stock.use(db, pasta, 100, "g") == 0
    assert packages(db, pasta) == [(pytest.approx(0.8), True), (1, False)]
    assert stock.summary(db, pasta) == "1 pack + 400 g open"
    assert stock.use(db, pasta, 650, "g") == 0
    assert packages(db, pasta) == [(pytest.approx(0.5), True)]
    assert stock.use(db, pasta, 300, "g") == pytest.approx(0.1)
    assert packages(db, pasta) == []


def test_a_package_is_opened_and_emptied(db, item):
    oil = item("Oil")
    stock.add(db, oil, 2, expires_on="2027-05-01")
    assert stock.open_package(db, oil) == 0
    entry = stock.entries(db, oil.id)[0]
    assert (entry["amount"], entry["expires_on"]) == (1, "2027-05-01")
    assert entry["opened_on"] == date.today().isoformat()
    with pytest.raises(KitchenError, match="Mark it empty first"):
        stock.open_package(db, oil)
    stock.set_opened(db, oil, 0.25)
    assert stock.summary(db, oil) == "1 bottle + ¼ open"
    stock.set_opened(db, oil, 0)
    assert packages(db, oil) == [(1, False)]
    with pytest.raises(KitchenError, match="more is left than fits"):
        stock.set_opened(db, oil, 1.5)


def test_only_closed_packages_count_for_restocking(db, item):
    stock.set_opened(db, item("Oil"), 0.5)
    row = next(row for row in stock.overview(db) if row["item"].name == "Oil")
    assert (row["amount"], row["opened"], row["low"], row["in_stock"]) == (0, 0.5, True, True)


def test_closed_packages_are_whole(db, item):
    with pytest.raises(KitchenError, match="One pack is 500 g"):
        stock.add(db, item("Pasta"), 750, "g")


def test_counting_closed_packages_keeps_the_opened_one(db, item):
    stock.set_opened(db, item("Oil"), 0.5)
    stock.set_total(db, item("Oil"), 3)
    stock.set_total(db, item("Oil"), 1)
    assert packages(db, item("Oil")) == [(0.5, True), (1, False)]


def test_measured_stock_becomes_packages(db, item):
    flour = Item("Flour", "Pantry", unit="g")
    flour.id = save_item(db, flour)
    stock.add(db, flour, 1180)
    stock.add(db, flour, 80, stockroom="Fridge")
    as_packs = replace(
        flour, tracking="staple", unit="pack", conversions=[Conversion("pack", 500, "g")]
    )
    save_item(db, as_packs)
    assert sorted(packages(db, flour)) == [
        (pytest.approx(0.16), True),
        (pytest.approx(0.36), True),
        (2, False),
    ]
    save_item(db, replace(as_packs, track_opened=False))
    assert packages(db, flour) == [(2, False)]


def test_staples_are_not_counted_in_grams(db):
    with pytest.raises(KitchenError, match="1 pack = 500 g"):
        save_item(db, Item("Flour", "Pantry", "staple", "g"))


def test_bought_by_weight_and_counted(db, item):
    stock.add(db, item("Onion"), 1, "kg")
    assert stock.total(db, item("Onion").id) == 7
    stock.add_weighed(db, item("Onion"), 1, "kg", 7)
    assert item("Onion").conversions == [Conversion("pcs", 150, "g")]
    stock.add_weighed(db, item("Onion"), 1, "kg", 10)
    assert item("Onion").conversions == [Conversion("pcs", 100, "g")]
    assert stock.total(db, item("Onion").id) == 24
