"""Units and conversions between them.

Weights convert to weights and volumes to volumes. Everything else depends on the
item, so an item can carry its own conversions, such as "1 carton = 1000 ml" or
"1 pcs = 150 g". They combine: with "1 can = 400 g", 0.8 kg is 2 cans.
"""

import math
from collections import deque
from typing import NamedTuple

from .errors import KitchenError

# Unit: (base unit, how many of the base unit it is)
STANDARD_UNITS: dict[str, tuple[str, float]] = {
    "g": ("g", 1),
    "mg": ("g", 0.001),
    "kg": ("g", 1000),
    "oz": ("g", 28.3495),
    "lb": ("g", 453.592),
    "ml": ("ml", 1),
    "cl": ("ml", 10),
    "dl": ("ml", 100),
    "l": ("ml", 1000),
    "tsp": ("ml", 5),
    "tbsp": ("ml", 15),
    "fl oz": ("ml", 29.5735),
}

ALIASES = {
    "gram": "g",
    "grams": "g",
    "gramm": "g",
    "liter": "l",
    "litre": "l",
    "teaspoon": "tsp",
    "teaspoons": "tsp",
    "tl": "tsp",
    "teelöffel": "tsp",
    "tablespoon": "tbsp",
    "tablespoons": "tbsp",
    "el": "tbsp",
    "esslöffel": "tbsp",
    "pc": "pcs",
    "piece": "pcs",
    "pieces": "pcs",
    "stk": "pcs",
    "stück": "pcs",
}

# Offered in the UI. Any other word is allowed too.
COMMON_UNITS = ["pcs", "g", "kg", "ml", "l", "tsp", "tbsp", "pack", "can", "bottle", "carton"]


class Conversion(NamedTuple):
    """1 unit = amount other_unit."""

    unit: str
    amount: float
    other_unit: str


def normalize_unit(text: str) -> str:
    unit = " ".join(text.split()).lower().rstrip(".")
    return ALIASES.get(unit, unit)


def conversion_factor(source: str, target: str, conversions: list[Conversion]) -> float | None:
    """Return how many target units one source unit is, or None if that is unknown."""
    edges = [Conversion(unit, f, base) for unit, (base, f) in STANDARD_UNITS.items()]
    edges += conversions
    neighbours: dict[str, list[tuple[str, float]]] = {}
    for unit, amount, other in edges:
        neighbours.setdefault(unit, []).append((other, amount))
        neighbours.setdefault(other, []).append((unit, 1 / amount))

    queue = deque([(source, 1.0)])
    seen = {source}
    while queue:
        unit, factor = queue.popleft()
        if unit == target:
            return factor
        for other, step in neighbours.get(unit, []):
            if other not in seen:
                seen.add(other)
                queue.append((other, factor * step))
    return None


def check_amount(amount: float, what: str = "The amount") -> float:
    if not math.isfinite(amount) or amount < 0 or amount > 1e9:
        raise KitchenError(f"{what} must be a number that is not negative.")
    return amount


def format_amount(amount: float) -> str:
    digits = 0 if amount >= 100 else 1 if amount >= 10 else 2
    text = f"{amount:.{digits}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text
