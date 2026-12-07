"""The built-in rule set (U6).

Five rules, each a claim about a relation the curated data actually has:

* ``part_of`` is transitive (a cell is part of a plant, a plant is part of
  ecology, so a cell is part of ecology *through* the chain).
* ``causes`` is transitive, and the derived edge keeps a distinct name so a
  direct causation is never confused with an indirect one.
* ``broader`` is transitive.
* one numeric ordering rule per attribute, generated from the fact table.

Every rule is data, not a closure, so a failing benchmark can point at a rule id
and a test can enumerate what the engine is allowed to derive.
"""

from __future__ import annotations

from collections.abc import Iterable

from engines.reasoning.model import NumericOrderRule, Rule

__all__ = ["BUILT_IN_RULES", "numeric_rules"]

#: A derived causation is recorded separately: "gravity causes tides" is curated,
#: "gravity causes erosion (via tides)" is derived, and the answer says which.
INDIRECT_CAUSES = "causes_indirectly"

BUILT_IN_RULES: tuple[Rule, ...] = (
    Rule(
        id="part_of.transitive",
        description="If a is part of b and b is part of c, a is part of c.",
        relation="part_of",
        conclusion="part_of",
    ),
    Rule(
        id="causes.transitive",
        description="If a causes b and b causes c, a causes c indirectly.",
        relation="causes",
        conclusion=INDIRECT_CAUSES,
    ),
    Rule(
        id="broader.transitive",
        description="If a is broader than b and b is broader than c, a is broader than c.",
        relation="broader",
        conclusion="broader",
    ),
)

#: Attributes worth ordering. Each one is a number in a canonical unit in the
#: fact table, so a comparison never mixes metres with feet.
ORDERABLE_ATTRIBUTES: tuple[str, ...] = (
    "height_m",
    "diameter_km",
    "area_km2",
    "population",
    "length_km",
    "depth_m",
    "moons",
    "distance_from_sun_million_km",
)


def numeric_rules(attributes: Iterable[str]) -> tuple[NumericOrderRule, ...]:
    """One ordering rule per numeric attribute the fact table actually has."""

    wanted = set(attributes)
    return tuple(
        NumericOrderRule(
            id=f"order.{attribute}",
            description=f"Order two entities by {attribute}.",
            attribute=attribute,
        )
        for attribute in ORDERABLE_ATTRIBUTES
        if attribute in wanted
    )
