"""The meals that are planned, and whether the stock is enough for all of them together."""

import json
from dataclasses import dataclass, field
from sqlite3 import Connection, Row

from . import recipes
from .database import now
from .errors import NotFoundError
from .recipes import CHECK, MISSING, Need, Recipe, Reserved


@dataclass
class Meal:
    id: int
    # With the servings and picks of the meal
    recipe: Recipe
    needs: list[Need] = field(default_factory=list)

    def items(self, status: str) -> list[str]:
        """Return the names of items with this status that the meal can't do without."""
        return [
            need.item.name for need in self.needs if need.status == status and not need.optional
        ]

    @property
    def missing(self) -> list[str]:
        return self.items(MISSING)

    @property
    def check(self) -> list[str]:
        return self.items(CHECK)


def meals(db: Connection) -> list[Meal]:
    """Return the meals that are still to be cooked, compared with the stock.

    They share the stock: what an earlier meal needs is not there for the later ones.
    """
    return _meals(db)[0]


def reserved(db: Connection, before: int | None = None) -> Reserved:
    """Return what the planned meals need, or only those before the one with this id."""
    return _meals(db, before)[1]


def _meals(db: Connection, before: int | None = None) -> tuple[list[Meal], Reserved]:
    found = []
    planned: Reserved = {}
    for row in db.execute(
        "SELECT * FROM planned_meal WHERE cooked_at IS NULL AND (? IS NULL OR id < ?) ORDER BY id",
        (before, before),
    ).fetchall():
        recipe = recipes.get_recipe(db, row["recipe_id"])
        if row["servings"]:
            recipe = recipes.scale(recipe, row["servings"])
        picks, _ = recipes.known_picks(db, recipe, json.loads(row["picks"]))
        recipe = recipes.pick(db, recipe, picks, planned)
        needs = recipes.needs(db, recipe, planned)
        for need in needs:
            # Nothing is kept back for what a meal can do without.
            if need.amount and not need.optional:
                planned[need.item.id] = planned.get(need.item.id, 0) + need.amount
        found.append(Meal(row["id"], recipe, needs))
    return found, planned


def find(db: Connection, recipe_id: int, meal_id: int | None = None) -> Meal | None:
    """Return this planned meal of the recipe, or else the first one."""
    found = [meal for meal in meals(db) if meal.recipe.id == recipe_id]
    return next((meal for meal in found if meal.id == meal_id), found[0] if found else None)


def cooked(db: Connection, limit: int = 10) -> list[Row]:
    """Return the meals that were cooked last."""
    return db.execute(
        """SELECT planned_meal.*, recipe.title FROM planned_meal
        JOIN recipe ON recipe.id = recipe_id WHERE cooked_at IS NOT NULL
        ORDER BY cooked_at DESC, planned_meal.id DESC LIMIT ?""",
        (limit,),
    ).fetchall()


def add(
    db: Connection,
    recipe_id: int,
    servings: float | None = None,
    picks: dict[str, list[str]] | None = None,
) -> int:
    """Plan a meal. Without picks, it uses what is in stock."""
    values = _values(db, recipe_id, servings, picks or {})
    return db.execute(
        "INSERT INTO planned_meal (recipe_id, servings, picks, planned_at) VALUES (?, ?, ?, ?)",
        (recipe_id, *values, now()),
    ).lastrowid


def update(
    db: Connection,
    meal_id: int,
    servings: float | None,
    picks: dict[str, list[str]] | None = None,
) -> None:
    """Change the servings, None for those of the recipe, and the picks if there are any."""
    row = _row(db, meal_id)
    values = _values(db, row["recipe_id"], servings, json.loads(row["picks"]) | (picks or {}))
    db.execute("UPDATE planned_meal SET servings = ?, picks = ? WHERE id = ?", (*values, meal_id))


def remove(db: Connection, meal_id: int) -> None:
    _row(db, meal_id)
    db.execute("DELETE FROM planned_meal WHERE id = ?", (meal_id,))


def finish(db: Connection, meal_id: int, servings: float) -> None:
    """Tick off a meal, with the servings that were really cooked."""
    _row(db, meal_id)
    db.execute(
        "UPDATE planned_meal SET cooked_at = ?, servings = ? WHERE id = ?",
        (now(), servings, meal_id),
    )


def _row(db: Connection, meal_id: int) -> Row:
    row = db.execute(
        "SELECT * FROM planned_meal WHERE id = ? AND cooked_at IS NULL", (meal_id,)
    ).fetchone()
    if row is None:
        raise NotFoundError("This meal is no longer planned.")
    return row


def _values(
    db: Connection, recipe_id: int, servings: float | None, picks: dict[str, list[str]]
) -> tuple[float | None, str]:
    recipe = recipes.get_recipe(db, recipe_id)
    if servings is not None:
        recipes.scale(recipe, servings)  # Checks the number.
        if servings == recipe.servings:
            servings = None
    known, _ = recipes.known_picks(db, recipe, picks)
    return servings, json.dumps(known, ensure_ascii=False)
