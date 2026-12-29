import pytest

from kitchen.units import Conversion, conversion_factor, format_amount, normalize_unit


@pytest.mark.parametrize(
    ("source", "target", "factor"),
    [
        ("kg", "g", 1000),
        ("tbsp", "l", 0.015),
        ("g", "ml", None),
        ("can", "can", 1),
        ("can", "g", None),
    ],
)
def test_standard_units(source, target, factor):
    assert conversion_factor(source, target, []) == (factor and pytest.approx(factor))


def test_item_conversions_combine_in_both_directions():
    conversions = [Conversion("can", 400, "g"), Conversion("pack", 6, "can")]
    assert conversion_factor("kg", "can", conversions) == pytest.approx(2.5)
    assert conversion_factor("pack", "kg", conversions) == pytest.approx(2.4)
    assert conversion_factor("ml", "can", conversions) is None


def test_units_are_normalized():
    assert [normalize_unit(unit) for unit in ("EL", " Stück ", "KG", "Fl  Oz", "clove")] == [
        "tbsp",
        "pcs",
        "kg",
        "fl oz",
        "clove",
    ]


def test_amounts_are_short():
    assert [format_amount(amount) for amount in (0, 2.0, 0.3333, 12.34, 1250.4, 100)] == [
        "0",
        "2",
        "0.33",
        "12.3",
        "1250",
        "100",
    ]
