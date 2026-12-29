from datetime import date

import pytest

from kitchen import stock
from kitchen.errors import KitchenError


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
    assert [name for name, row in rows.items() if row["low"]] == ["Milk", "Rice"]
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
