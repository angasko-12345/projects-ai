"""Structured facts and comparisons over a small curated entity set.

This is deliberately not a general database. It covers countries, planets,
mountains, oceans and rivers with attributes that are useful in comparisons and
rankings, and it stays honest about estimates and changeable values such as
populations, moon counts and river lengths.

Everything here is a lookup: exact aliases, hand-written patterns and arithmetic
over the stored numbers. No models, no inference, no network.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

_ATTRIBUTE_LABELS = {
    "capital": "Capital",
    "population": "Population",
    "gdp_billion_usd": "GDP (nominal)",
    "area_km2": "Area",
    "currency": "Currency",
    "language": "Language",
    "continent": "Continent",
    "diameter_km": "Diameter",
    "distance_million_km": "Distance from the Sun",
    "moons": "Known moons",
    "orbital_years": "Orbital period",
    "height_m": "Height",
    "range": "Mountain range",
    "country": "Location",
    "depth_m": "Average depth",
    "length_km": "Length",
    "mouth": "Mouth",
}

_ATTRIBUTE_ALIASES = {
    "capital": "capital",
    "capital city": "capital",
    "population": "population",
    "people": "population",
    "inhabitants": "population",
    "gdp": "gdp_billion_usd",
    "gdp nominal": "gdp_billion_usd",
    "gross domestic product": "gdp_billion_usd",
    "economic output": "gdp_billion_usd",
    "economic size": "gdp_billion_usd",
    "economy": "gdp_billion_usd",
    "area": "area_km2",
    "size": "area_km2",
    "surface area": "area_km2",
    "currency": "currency",
    "money": "currency",
    "language": "language",
    "languages": "language",
    "continent": "continent",
    "diameter": "diameter_km",
    "distance": "distance_million_km",
    "distance from the sun": "distance_million_km",
    "moons": "moons",
    "moon count": "moons",
    "orbital period": "orbital_years",
    "year length": "orbital_years",
    "height": "height_m",
    "elevation": "height_m",
    "range": "range",
    "mountain range": "range",
    "country": "country",
    "countries": "country",
    "location": "country",
    "depth": "depth_m",
    "average depth": "depth_m",
    "length": "length_km",
    "mouth": "mouth",
}

_COMPARISON_METRICS = {
    "taller": ("height_m", "taller"),
    "highest": ("height_m", "taller"),
    "bigger": ("auto", "larger"),
    "larger": ("auto", "larger"),
    "smaller": ("auto", "smaller"),
    "closer": ("distance_million_km", "closer to the Sun"),
    "farther": ("distance_million_km", "farther from the Sun"),
    "further": ("distance_million_km", "farther from the Sun"),
    "more moons": ("moons", "has more known moons"),
    "wider": ("diameter_km", "wider"),
    "longer": ("length_km", "longer"),
    "deeper": ("depth_m", "deeper"),
    "more populous": ("population", "more populous"),
}

_SUPERLATIVES = {
    "tallest": ("height_m", "max"),
    "highest": ("height_m", "max"),
    "largest": ("auto", "max"),
    "biggest": ("auto", "max"),
    "smallest": ("auto", "min"),
    "deepest": ("depth_m", "max"),
    "longest": ("length_km", "max"),
    "shortest": ("length_km", "min"),
    "most populous": ("population", "max"),
    "least populous": ("population", "min"),
    "closest": ("distance_million_km", "min"),
    "farthest": ("distance_million_km", "max"),
    "furthest": ("distance_million_km", "max"),
    "most moons": ("moons", "max"),
}

# Superlatives of completeness: the fact table holds every planet and every
# ocean, so "smallest" is safe there. For countries, mountains and rivers the
# table is a sample, and a "smallest" answer would be actively misleading.
_COMPLETE_KINDS = {"planet", "ocean"}

# `which country has the largest population` names the metric after the
# superlative. The metric noun wins over the kind's default.
_SUPERLATIVE_METRICS = {
    "population": "population",
    "people": "population",
    "gdp": "gdp_billion_usd",
    "economy": "gdp_billion_usd",
    "wealth": "gdp_billion_usd",
    "area": "area_km2",
    "size": "area_km2",
    "moons": "moons",
    "length": "length_km",
    "depth": "depth_m",
    "height": "height_m",
}

_MAX_WORDS = {"largest", "biggest", "highest", "tallest", "most", "longest", "deepest", "widest"}
_MIN_WORDS = {"smallest", "shortest", "lowest", "least", "fewest"}

_AUTO_KEYS = {
    "country": "area_km2",
    "planet": "diameter_km",
    "mountain": "height_m",
    "ocean": "area_km2",
    "river": "length_km",
}

#: What "largest" means for a kind that has no explicit entry above. Only an
#: attribute that is numeric for every member of the kind qualifies, so adding a
#: new kind of entity is a data change: the physics table's kind nouns and this
#: default both derive from the entities themselves.
_AUTO_KEY_PREFERENCE = (
    "area_km2",
    "diameter_km",
    "height_m",
    "length_km",
    "depth_m",
    "population",
    "moons",
)

_KIND_NOUNS = {
    "country": "country",
    "countries": "country",
    "nation": "country",
    "nations": "country",
    "planet": "planet",
    "planets": "planet",
    "star": "star",
    "stars": "star",
    "mountain": "mountain",
    "mountains": "mountain",
    "peak": "mountain",
    "peaks": "mountain",
    "ocean": "ocean",
    "oceans": "ocean",
    "sea": "ocean",
    "seas": "ocean",
    "river": "river",
    "rivers": "river",
}

_KIND_PLURALS = {
    "country": "countries",
    "planet": "planets",
    "star": "stars",
    "mountain": "mountains",
    "ocean": "oceans",
    "river": "rivers",
}

_WHERE_KEYS = {
    "country": "continent",
    "mountain": "country",
    "river": "country",
    "ocean": None,
    "planet": None,
    "star": None,
}

@dataclass(frozen=True, slots=True)
class _Unit:
    """A unit the fact answers can convert into."""

    dimension: str
    singular: str
    plural: str
    factor: float  # base units per one of this unit


def _build_units() -> dict[str, _Unit]:
    table: dict[str, _Unit] = {}

    def add(
        aliases: tuple[str, ...],
        dimension: str,
        singular: str,
        plural: str,
        factor: float,
    ) -> None:
        unit = _Unit(dimension, singular, plural, factor)
        for alias in aliases:
            table[alias] = unit

    add(("m", "metre", "metres", "meter", "meters"), "length", "metre", "metres", 1.0)
    add(
        ("cm", "centimetre", "centimetres", "centimeter", "centimeters"),
        "length",
        "centimetre",
        "centimetres",
        0.01,
    )
    add(
        ("km", "kilometre", "kilometres", "kilometer", "kilometers"),
        "length",
        "kilometre",
        "kilometres",
        1_000.0,
    )
    add(("ft", "foot", "feet"), "length", "foot", "feet", 0.3048)
    add(("mi", "mile", "miles"), "length", "mile", "miles", 1_609.344)
    add(
        ("nmi", "nautical mile", "nautical miles"),
        "length",
        "nautical mile",
        "nautical miles",
        1_852.0,
    )
    add(
        (
            "km2",
            "sq km",
            "square kilometre",
            "square kilometres",
            "square kilometer",
            "square kilometers",
        ),
        "area",
        "square kilometre",
        "square kilometres",
        1_000_000.0,
    )
    add(
        ("m2", "sq m", "square metre", "square metres", "square meter", "square meters"),
        "area",
        "square metre",
        "square metres",
        1.0,
    )
    add(
        ("sq mi", "square mile", "square miles"),
        "area",
        "square mile",
        "square miles",
        2_589_988.110336,
    )
    add(("acre", "acres"), "area", "acre", "acres", 4_046.8564224)
    add(("ha", "hectare", "hectares"), "area", "hectare", "hectares", 10_000.0)
    return table


_UNITS = _build_units()

# Base units for each convertible attribute: metres, or square metres.
_LENGTH_BASE = {
    "height_m": 1.0,
    "depth_m": 1.0,
    "diameter_km": 1_000.0,
    "length_km": 1_000.0,
    "distance_million_km": 1_000_000_000.0,
}
_AREA_BASE = {"area_km2": 1_000_000.0}

_UNIT_SUFFIX = re.compile(r"(?P<base>.+) (?:in|as|to) (?P<unit>[a-z0-9 ]+)$")

_CARD_PREFIX = (
    r"(?:tell me about|facts? (?:about|on|for)|info (?:about|on)|stats? (?:about|for)|"
    r"show me (?:the )?facts? (?:about|for)|describe)"
)


@dataclass(frozen=True, slots=True)
class EntityFacts:
    """A named entity and its curated attributes."""

    name: str
    kind: str
    aliases: tuple[str, ...]
    attributes: tuple[tuple[str, float | str], ...]

    def get(self, key: str) -> float | str | None:
        for attribute, value in self.attributes:
            if attribute == key:
                return value
        return None

    @property
    def terms(self) -> tuple[str, ...]:
        return (self.name.lower(), *self.aliases)


def _country(
    name: str,
    aliases: tuple[str, ...],
    capital: str,
    population: int,
    area_km2: int,
    currency: str,
    language: str,
    continent: str,
) -> EntityFacts:
    return EntityFacts(
        name,
        "country",
        aliases,
        (
            ("capital", capital),
            ("population", population),
            ("area_km2", area_km2),
            ("currency", currency),
            ("language", language),
            ("continent", continent),
        ),
    )


def _planet(
    name: str,
    aliases: tuple[str, ...],
    diameter_km: int,
    distance_million_km: float,
    moons: int,
    orbital_years: float,
) -> EntityFacts:
    return EntityFacts(
        name,
        "planet",
        aliases,
        (
            ("diameter_km", diameter_km),
            ("distance_million_km", distance_million_km),
            ("moons", moons),
            ("orbital_years", orbital_years),
        ),
    )


def _star(
    name: str,
    aliases: tuple[str, ...],
    diameter_km: int,
    moons: int,
) -> EntityFacts:
    return EntityFacts(
        name,
        "star",
        aliases,
        (
            ("diameter_km", diameter_km),
            ("moons", moons),
        ),
    )


def _mountain(
    name: str,
    aliases: tuple[str, ...],
    height_m: float,
    mountain_range: str,
    country: str,
) -> EntityFacts:
    return EntityFacts(
        name,
        "mountain",
        aliases,
        (
            ("height_m", height_m),
            ("range", mountain_range),
            ("country", country),
        ),
    )


def _ocean(
    name: str,
    aliases: tuple[str, ...],
    area_km2: int,
    depth_m: int,
) -> EntityFacts:
    return EntityFacts(
        name,
        "ocean",
        aliases,
        (
            ("area_km2", area_km2),
            ("depth_m", depth_m),
        ),
    )


def _river(
    name: str,
    aliases: tuple[str, ...],
    length_km: int,
    mouth: str,
    countries: str,
    continent: str,
) -> EntityFacts:
    return EntityFacts(
        name,
        "river",
        aliases,
        (
            ("length_km", length_km),
            ("mouth", mouth),
            ("country", countries),
            ("continent", continent),
        ),
    )


# Rounded nominal GDP in billions of US dollars, 2024 estimates. Kept beside the
# country rows rather than inside them so the constructor stays unchanged.
_ECONOMY_GDP: dict[str, float] = {
    "France": 3_160,
    "Japan": 4_070,
    "Australia": 1_790,
    "Canada": 2_240,
    "Brazil": 2_330,
    "India": 3_890,
    "Egypt": 380,
    "United Kingdom": 3_590,
    "United States": 29_170,
    "Spain": 1_730,
    "China": 18_270,
    "Germany": 4_660,
    "Nigeria": 200,
    "Mexico": 1_850,
    "Russia": 2_100,
    "South Africa": 380,
    "Argentina": 640,
    "Italy": 2_380,
    "Norway": 500,
    "Indonesia": 1_400,
}


def _with_economy(
    entities: tuple[EntityFacts, ...],
) -> tuple[EntityFacts, ...]:
    """Append the GDP attribute to every country that has an estimate."""

    enriched: list[EntityFacts] = []
    for entity in entities:
        gdp = _ECONOMY_GDP.get(entity.name)
        if gdp is None:
            enriched.append(entity)
            continue
        enriched.append(
            EntityFacts(
                entity.name,
                entity.kind,
                entity.aliases,
                (*entity.attributes, ("gdp_billion_usd", gdp)),
            )
        )
    return tuple(enriched)


_ENTITIES: tuple[EntityFacts, ...] = _with_economy((
    # -- countries --------------------------------------------------------
    _country(
        "France",
        ("france", "french republic"),
        "Paris",
        68_400_000,
        551_695,
        "Euro (EUR)",
        "French",
        "Europe",
    ),
    _country(
        "Japan",
        ("japan", "nippon"),
        "Tokyo",
        124_000_000,
        377_975,
        "Japanese yen (JPY)",
        "Japanese",
        "Asia",
    ),
    _country(
        "Australia",
        ("australia", "commonwealth of australia"),
        "Canberra",
        26_700_000,
        7_692_024,
        "Australian dollar (AUD)",
        "English (de facto)",
        "Oceania",
    ),
    _country(
        "Canada",
        ("canada",),
        "Ottawa",
        41_000_000,
        9_984_670,
        "Canadian dollar (CAD)",
        "English and French",
        "North America",
    ),
    _country(
        "Brazil",
        ("brazil", "brasil"),
        "Brasília",
        212_000_000,
        8_515_767,
        "Brazilian real (BRL)",
        "Portuguese",
        "South America",
    ),
    _country(
        "India",
        ("india", "bharat"),
        "New Delhi",
        1_450_000_000,
        3_287_263,
        "Indian rupee (INR)",
        "Hindi and English (union level)",
        "Asia",
    ),
    _country(
        "Egypt",
        ("egypt", "arab republic of egypt"),
        "Cairo",
        114_000_000,
        1_001_450,
        "Egyptian pound (EGP)",
        "Arabic",
        "Africa",
    ),
    _country(
        "United Kingdom",
        ("united kingdom", "uk", "britain", "great britain"),
        "London",
        68_000_000,
        243_610,
        "Pound sterling (GBP)",
        "English",
        "Europe",
    ),
    _country(
        "United States",
        ("united states", "usa", "united states of america"),
        "Washington, D.C.",
        341_000_000,
        9_833_517,
        "US dollar (USD)",
        "English (de facto)",
        "North America",
    ),
    _country(
        "Spain",
        ("spain", "españa"),
        "Madrid",
        48_000_000,
        505_990,
        "Euro (EUR)",
        "Spanish",
        "Europe",
    ),
    _country(
        "China",
        ("china", "people's republic of china", "prc"),
        "Beijing",
        1_410_000_000,
        9_596_961,
        "Renminbi (CNY)",
        "Mandarin Chinese",
        "Asia",
    ),
    _country(
        "Germany",
        ("germany", "deutschland"),
        "Berlin",
        83_000_000,
        357_588,
        "Euro (EUR)",
        "German",
        "Europe",
    ),
    _country(
        "Nigeria",
        ("nigeria",),
        "Abuja",
        223_000_000,
        923_768,
        "Nigerian naira (NGN)",
        "English",
        "Africa",
    ),
    _country(
        "Mexico",
        ("mexico", "méxico"),
        "Mexico City",
        130_000_000,
        1_964_375,
        "Mexican peso (MXN)",
        "Spanish",
        "North America",
    ),
    _country(
        "Russia",
        ("russia", "russian federation"),
        "Moscow",
        144_000_000,
        17_098_246,
        "Russian ruble (RUB)",
        "Russian",
        "Europe and Asia",
    ),
    _country(
        "South Africa",
        ("south africa",),
        "Pretoria (executive)",
        60_000_000,
        1_221_037,
        "South African rand (ZAR)",
        "12 official languages",
        "Africa",
    ),
    _country(
        "Argentina",
        ("argentina",),
        "Buenos Aires",
        46_000_000,
        2_780_400,
        "Argentine peso (ARS)",
        "Spanish",
        "South America",
    ),
    _country(
        "Italy",
        ("italy", "italia"),
        "Rome",
        59_000_000,
        301_340,
        "Euro (EUR)",
        "Italian",
        "Europe",
    ),
    _country(
        "Norway",
        ("norway", "norge"),
        "Oslo",
        5_500_000,
        385_207,
        "Norwegian krone (NOK)",
        "Norwegian",
        "Europe",
    ),
    _country(
        "Indonesia",
        ("indonesia",),
        "Jakarta (Nusantara under development)",
        280_000_000,
        1_904_569,
        "Indonesian rupiah (IDR)",
        "Indonesian",
        "Asia",
    ),
    # -- planets ----------------------------------------------------------
    _planet("Mercury", ("mercury",), 4_879, 57.9, 0, 0.241),
    _planet("Venus", ("venus",), 12_104, 108.2, 0, 0.615),
    _planet("Earth", ("earth", "terra"), 12_742, 149.6, 1, 1.0),
    _planet("Mars", ("mars", "red planet"), 6_779, 227.9, 2, 1.881),
    _planet("Jupiter", ("jupiter",), 139_820, 778.5, 95, 11.86),
    _planet("Saturn", ("saturn",), 116_460, 1_434, 146, 29.45),
    _planet("Uranus", ("uranus",), 50_724, 2_871, 28, 84.02),
    _planet("Neptune", ("neptune",), 49_244, 4_495, 16, 164.8),
    # -- stars (so cross-kind comparisons such as Earth vs the Sun resolve) ---
    _star("The Sun", ("the sun", "sun"), 1_392_700, 0),
    # -- mountains (metres above sea level) -------------------------------
    _mountain(
        "Mount Everest", ("mount everest", "everest"), 8_848.86, "Himalayas", "Nepal and China"
    ),
    _mountain("K2", ("k2", "mount godwin-austen"), 8_611, "Karakoram", "Pakistan and China"),
    _mountain("Kangchenjunga", ("kangchenjunga",), 8_586, "Himalayas", "Nepal and India"),
    _mountain("Lhotse", ("lhotse",), 8_516, "Himalayas", "Nepal and China"),
    _mountain("Makalu", ("makalu",), 8_485, "Himalayas", "Nepal and China"),
    _mountain("Cho Oyu", ("cho oyu",), 8_188, "Himalayas", "Nepal and China"),
    _mountain("Dhaulagiri I", ("dhaulagiri", "dhaulagiri i"), 8_167, "Himalayas", "Nepal"),
    _mountain("Manaslu", ("manaslu",), 8_163, "Himalayas", "Nepal"),
    _mountain("Nanga Parbat", ("nanga parbat",), 8_126, "Himalayas", "Pakistan"),
    _mountain("Annapurna I", ("annapurna", "annapurna i"), 8_091, "Himalayas", "Nepal"),
    # -- oceans -----------------------------------------------------------
    _ocean("Pacific Ocean", ("pacific ocean", "pacific"), 165_250_000, 4_280),
    _ocean("Atlantic Ocean", ("atlantic ocean", "atlantic"), 106_460_000, 3_646),
    _ocean("Indian Ocean", ("indian ocean",), 70_560_000, 3_741),
    _ocean("Southern Ocean", ("southern ocean", "antarctic ocean"), 20_327_000, 3_270),
    _ocean("Arctic Ocean", ("arctic ocean", "arctic"), 14_060_000, 1_205),
    # -- rivers -----------------------------------------------------------
    _river(
        "Nile",
        ("nile", "river nile"),
        6_650,
        "Mediterranean Sea",
        "Egypt, Sudan, Uganda and eight others",
        "Africa",
    ),
    _river(
        "Amazon River",
        ("amazon river", "amazon"),
        6_400,
        "Atlantic Ocean",
        "Brazil, Peru and Colombia",
        "South America",
    ),
    _river("Yangtze", ("yangtze", "chang jiang"), 6_300, "East China Sea", "China", "Asia"),
    _river(
        "Mississippi–Missouri",
        ("mississippi", "missouri", "mississippi river"),
        6_275,
        "Gulf of Mexico",
        "United States",
        "North America",
    ),
    _river("Yenisei", ("yenisei", "yenisey"), 5_539, "Kara Sea", "Russia and Mongolia", "Asia"),
    _river(
        "Danube",
        ("danube",),
        2_850,
        "Black Sea",
        "Ten countries including Germany and Romania",
        "Europe",
    ),
))


def _format_value(key: str, value: float | str, unit: _Unit | None = None) -> str:
    converted = _convert(key, value, unit)
    if converted is not None and unit is not None:
        return _format_converted(converted, unit, million=key == "distance_million_km")
    if key == "population" and isinstance(value, (int, float)):
        return f"about {int(value):,}"
    if key == "gdp_billion_usd" and isinstance(value, (int, float)):
        return f"${value:,.0f} billion"
    if key == "area_km2" and isinstance(value, (int, float)):
        return f"{int(value):,} km²"
    if key == "height_m" and isinstance(value, (int, float)):
        return f"{value:,.2f} m"
    if key == "diameter_km" and isinstance(value, (int, float)):
        return f"{int(value):,} km"
    if key == "distance_million_km" and isinstance(value, (int, float)):
        return f"{value:,.1f} million km"
    if key == "moons" and isinstance(value, (int, float)):
        return f"{int(value)} known"
    if key == "orbital_years" and isinstance(value, (int, float)):
        return f"{value:g} Earth years"
    if key == "depth_m" and isinstance(value, (int, float)):
        return f"{int(value):,} m"
    if key == "length_km" and isinstance(value, (int, float)):
        return f"about {int(value):,} km"
    return str(value)


def _extract_unit(clean: str) -> tuple[str, _Unit | None]:
    """Split a trailing `in feet` style unit off the question."""

    match = _UNIT_SUFFIX.fullmatch(clean)
    if not match:
        return clean, None
    unit = _UNITS.get(_normalise(match.group("unit")))
    base = match.group("base").strip()
    if unit is None or not base:
        return clean, None
    return base, unit


def _convert(key: str, value: float | str | None, unit: _Unit | None) -> float | None:
    """Convert a stored attribute into the requested unit, or None if impossible."""

    if unit is None or not isinstance(value, (int, float)):
        return None
    factor = (_LENGTH_BASE if unit.dimension == "length" else _AREA_BASE).get(key)
    if factor is None:
        return None
    return float(value) * factor / unit.factor


def _format_converted(value: float, unit: _Unit, *, million: bool = False) -> str:
    label = unit.plural if abs(value) != 1 else unit.singular
    if million and abs(value) >= 1_000_000:
        return f"{value / 1_000_000:,.1f} million {label}"
    if abs(value) >= 100_000:
        text = f"{value:,.0f}"
    elif abs(value) >= 1_000:
        text = f"{value:,.1f}"
    elif abs(value) >= 10:
        text = f"{value:,.2f}"
    else:
        text = f"{value:,.3f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return f"{text} {label}"


def _source_note(keys: Iterable[str]) -> str:
    used = set(keys)
    notes = ["Source: R-AGI's curated fact table."]
    if "population" in used:
        notes.append("Population figures are rounded 2024 estimates.")
    if "gdp_billion_usd" in used:
        notes.append("GDP figures are rounded 2024 nominal estimates in US dollars.")
    if "moons" in used:
        notes.append("Moon counts change as new satellites are confirmed.")
    if "length_km" in used:
        notes.append("River lengths are approximate and disputed between sources.")
    if "depth_m" in used:
        notes.append("Ocean depths are averages, not the deepest soundings.")
    return " ".join(notes)


class FactEngine:
    """Answer attribute, comparison, ranking and card questions."""

    def __init__(self) -> None:
        self.entities = _ENTITIES
        self._aliases: dict[str, EntityFacts] = {}
        for entity in self.entities:
            for term in entity.terms:
                self._aliases[_normalise(term)] = entity
        # Every kind in the table can be named in a ranking question. Deriving the
        # nouns from the entities means a new kind needs no parser change; the
        # curated aliases ("peak", "sea", "nation") stay on top.
        self._kind_nouns = dict(_KIND_NOUNS)
        for kind in sorted({entity.kind for entity in self.entities}):
            self._kind_nouns.setdefault(kind, kind)
            self._kind_nouns.setdefault(_KIND_PLURALS.get(kind, f"{kind}s"), kind)

    # -- public API -------------------------------------------------------
    def answer(self, text: str) -> str | None:
        """Answer an attribute, comparison or ranking question, or return None."""

        clean = _normalise(text)
        if not clean:
            return None
        clean, unit = _extract_unit(clean)
        for parser in (
            self._attribute_answer,
            self._comparison_answer,
            self._superlative_answer,
        ):
            reply = parser(clean, unit)
            if reply is not None:
                return reply
        return None

    def card(self, text: str) -> str | None:
        """Return a full attribute card for `tell me about X` or a bare name."""

        entity = self.card_entity(text)
        return self.describe(entity) if entity is not None else None

    def card_entity(self, text: str) -> EntityFacts | None:
        clean = _normalise(text)
        if not clean:
            return None
        match = re.fullmatch(rf"{_CARD_PREFIX} (?P<entity>.+)", clean)
        if match:
            return self._entity(match.group("entity"))
        return self._entity(clean)

    def describe(self, entity: EntityFacts) -> str:
        """Format every attribute the table holds for one entity."""

        keys = [key for key in _ATTRIBUTE_LABELS if entity.get(key) is not None]
        rows = [
            f"- **{_ATTRIBUTE_LABELS[key]}:** {_format_value(key, entity.get(key))}"  # type: ignore[arg-type]
            for key in keys
        ]
        return (
            f"**{entity.name}** — {entity.kind}\n\n"
            + "\n".join(rows)
            + "\n\n"
            + _source_note(keys)
        )

    def count(self, kind: str | None = None) -> int:
        if kind is None:
            return len(self.entities)
        return sum(1 for entity in self.entities if entity.kind == kind)

    def find(self, name: str) -> EntityFacts | None:
        """Public alias lookup, used by the semantic layer."""

        return self._entity(name)

    def of_kind(self, kind: str) -> list[EntityFacts]:
        return [entity for entity in self.entities if entity.kind == kind]

    def attributes_of(self, entity: EntityFacts) -> dict[str, float | str]:
        return {key: value for key, value in entity.attributes}

    def members(
        self, kind: str, scope: str | None = None
    ) -> list[EntityFacts]:
        """Every entity of one kind, optionally restricted to a scope."""

        items = [entity for entity in self.entities if entity.kind == kind]
        if scope:
            items = [entity for entity in items if _matches_scope(entity, scope)]
        return items

    def rank(
        self,
        kind: str,
        key: str,
        *,
        direction: str = "max",
        scope: str | None = None,
        limit: int | None = None,
    ) -> list[EntityFacts]:
        """Entities of one kind ordered by a numeric attribute."""

        if key not in _ATTRIBUTE_LABELS:
            return []
        candidates = [
            entity
            for entity in self.entities
            if entity.kind == kind and isinstance(entity.get(key), (int, float))
        ]
        if scope:
            candidates = [entity for entity in candidates if _matches_scope(entity, scope)]
        candidates.sort(key=lambda entity: entity.get(key), reverse=direction == "max")
        return candidates[:limit] if limit else candidates

    def topic(self, text: str) -> str | None:
        """Name the entity an answerable question is about, for follow-up tracking."""

        clean = _normalise(text)
        if not clean:
            return None
        clean, _unit = _extract_unit(clean)
        target = self._attribute_query(clean)
        if target is not None and target[0].get(target[1]) is not None:
            return target[0].name
        picked = self._superlative_pick(clean)
        if picked is not None:
            return picked[3].name
        return None

    # -- attribute questions ----------------------------------------------
    def _entity(self, value: str) -> EntityFacts | None:
        return self._aliases.get(_normalise(value))

    def _attribute_answer(self, clean: str, unit: _Unit | None = None) -> str | None:
        target = self._attribute_query(clean)
        if target is None:
            return None
        entity, key = target
        value = entity.get(key)
        if value is None:
            return None
        if unit is not None and _convert(key, value, unit) is None:
            # The question asked for a unit this attribute cannot be measured in.
            return None
        label = _ATTRIBUTE_LABELS[key]
        headline = (
            f"{entity.name} — {label}" if " of " in label else f"{label} of {entity.name}"
        )
        return (
            f"**{headline}:** {_format_value(key, value, unit)}\n\n" + _source_note({key})
        )

    def _attribute_query(self, clean: str) -> tuple[EntityFacts, str] | None:
        fixed_patterns: tuple[tuple[str, str], ...] = (
            (r"how many people (?:live|are there) in (?P<entity>.+)", "population"),
            (r"how (?:tall|high) is (?P<entity>.+)", "height_m"),
            (r"how many moons (?:does|do) (?P<entity>.+?) have", "moons"),
            (r"how far is (?P<entity>.+?) from (?:the )?sun", "distance_million_km"),
            (r"how deep is (?P<entity>.+)", "depth_m"),
            (r"how long is (?P<entity>.+)", "length_km"),
            (r"what continent (?:is|are) (?P<entity>.+?)(?: (?:in|on))?", "continent"),
        )
        for pattern, key in fixed_patterns:
            match = re.fullmatch(pattern, clean)
            if not match:
                continue
            entity = self._entity(match.group("entity"))
            return (entity, key) if entity else None

        currency = re.fullmatch(r"what currency (?:is used )?in (?P<entity>.+)", clean)
        if currency:
            entity = self._entity(currency.group("entity"))
            return (entity, "currency") if entity else None

        language = re.fullmatch(
            r"what language(?:s)? (?:is|are) spoken in (?P<entity>.+)", clean
        ) or re.fullmatch(r"what language does (?P<entity>.+?) speak", clean)
        if language:
            entity = self._entity(language.group("entity"))
            return (entity, "language") if entity else None

        where = re.fullmatch(r"where (?:is|are) (?P<entity>.+?)(?: located)?", clean)
        if where:
            entity = self._entity(where.group("entity"))
            if entity is None:
                return None
            key = _WHERE_KEYS.get(entity.kind)
            return (entity, key) if key else None

        patterns = (
            r"(?:what is|whats|tell me) (?:the )?(?P<attr>[a-z ]+?) of (?P<entity>.+)",
            r"(?P<attr>[a-z ]+?) of (?P<entity>.+)",
        )
        for pattern in patterns:
            match = re.fullmatch(pattern, clean)
            if not match:
                continue
            attr = _ATTRIBUTE_ALIASES.get(match.group("attr").strip())
            if attr is None:
                continue
            entity = self._entity(match.group("entity"))
            if entity is None:
                continue
            return entity, attr
        return None

    # -- comparisons -------------------------------------------------------
    def _comparison_answer(self, clean: str, unit: _Unit | None = None) -> str | None:
        comparison = self._comparison_query(clean)
        if comparison is None:
            return None
        left, right, metric, label = comparison
        if label == "compared":
            return self._compare_table(left, right, headline=f"{left.name} vs {right.name}")
        if metric == "auto":
            metric = self._auto_metric(left, right)
        if metric is None:
            return None
        if unit is not None and _convert(metric, left.get(metric), unit) is None:
            return None
        return self._compare(left, right, metric, label, unit)

    def _comparison_query(
        self, clean: str
    ) -> tuple[EntityFacts, EntityFacts, str, str] | None:
        compare = re.fullmatch(
            r"compare (?P<left>.+?)(?: and | with | vs\.? | versus )(?P<right>.+)", clean
        )
        if compare:
            left = self._entity(compare.group("left"))
            right = self._entity(compare.group("right"))
            if left and right:
                return left, right, "auto", "compared"

        # Longest metric phrase first, so `more populous` beats `more`.
        for phrase in sorted(_COMPARISON_METRICS, key=len, reverse=True):
            metric = re.fullmatch(
                rf"which is {re.escape(phrase)},? (?P<left>.+?) or (?P<right>.+)", clean
            )
            if not metric:
                continue
            left = self._entity(metric.group("left"))
            right = self._entity(metric.group("right"))
            if left and right:
                key, label = _COMPARISON_METRICS[phrase]
                return left, right, key, label
        return None

    @staticmethod
    def _auto_metric(left: EntityFacts, right: EntityFacts) -> str | None:
        for key in ("area_km2", "diameter_km", "height_m", "length_km", "depth_m"):
            if left.get(key) is not None and right.get(key) is not None:
                return key
        return None

    def _compare(
        self,
        left: EntityFacts,
        right: EntityFacts,
        metric: str,
        label: str,
        unit: _Unit | None = None,
    ) -> str:
        left_value = left.get(metric)
        right_value = right.get(metric)
        if not (
            isinstance(left_value, (int, float))
            and isinstance(right_value, (int, float))
        ):
            return self._compare_table(left, right, headline=f"{left.name} vs {right.name}")

        lower_is_better = label in {
            "smaller",
            "closer to the Sun",
            "has fewer known moons",
        }
        if lower_is_better:
            winner = left if left_value < right_value else right
            loser = right if winner is left else left
            best = min(left_value, right_value)
            other = max(left_value, right_value)
        else:
            winner = left if left_value > right_value else right
            loser = right if winner is left else left
            best = max(left_value, right_value)
            other = min(left_value, right_value)
        difference = abs(left_value - right_value)

        if unit is not None:
            converted = _convert(metric, difference, unit)
            if converted is None:
                return self._compare_table(
                    left, right, headline=f"{left.name} vs {right.name}"
                )
            detail = (
                f"{_format_value(metric, best, unit)} vs {_format_value(metric, other, unit)}"
            )
            difference_text = _format_converted(
                converted, unit, million=metric == "distance_million_km"
            )
            verb = label if label != "compared" else "is greater"
            return (
                f"**{winner.name}** {verb}: {detail} for **{loser.name}**.\n\n"
                f"The difference is {difference_text}. {_source_note([metric])}"
            )

        if metric == "population":
            detail = f"{_format_value(metric, best)} vs {_format_value(metric, other)}"
            difference_text = f"about {int(difference):,} people"
        elif metric == "area_km2":
            detail = f"{int(best):,} km² vs {int(other):,} km²"
            difference_text = f"{int(difference):,} km²"
        elif metric == "height_m":
            detail = f"{best:,.2f} m vs {other:,.2f} m"
            difference_text = f"{difference:,.2f} m"
        elif metric == "diameter_km":
            detail = f"{int(best):,} km vs {int(other):,} km"
            difference_text = f"{int(difference):,} km"
        elif metric == "distance_million_km":
            detail = f"{best:,.1f} million km vs {other:,.1f} million km"
            difference_text = f"{difference:,.1f} million km"
        elif metric == "moons":
            detail = f"{int(best)} known vs {int(other)} known"
            difference_text = f"{int(difference)}"
        elif metric == "depth_m":
            detail = f"{int(best):,} m vs {int(other):,} m average depth"
            difference_text = f"{int(difference):,} m"
        elif metric == "length_km":
            detail = f"{int(best):,} km vs {int(other):,} km"
            difference_text = f"{int(difference):,} km"
        else:
            return self._compare_table(left, right, headline=f"{left.name} vs {right.name}")

        verb = label if label != "compared" else "is greater"
        return (
            f"**{winner.name}** {verb}: {detail} for **{loser.name}**.\n\n"
            f"The difference is {difference_text}. {_source_note([metric])}"
        )

    def _compare_table(self, left: EntityFacts, right: EntityFacts, *, headline: str) -> str:
        keys = [key for key in _ATTRIBUTE_LABELS if left.get(key) is not None and right.get(key) is not None]
        rows = [
            f"- **{_ATTRIBUTE_LABELS[key]}:** {_format_value(key, left.get(key))} · "
            f"{_format_value(key, right.get(key))}"  # type: ignore[arg-type]
            for key in keys
        ]
        return (
            f"**{headline}**\n\n"
            + "\n".join(rows)
            + "\n\n"
            + _source_note(keys)
        )

    # -- rankings ----------------------------------------------------------
    def _superlative_answer(self, clean: str, unit: _Unit | None = None) -> str | None:
        picked = self._superlative_pick(clean)
        if picked is None:
            return None
        kind, superlative, key, winner, count, scope = picked
        value = winner.get(key)
        if unit is not None and _convert(key, value, unit) is None:  # type: ignore[arg-type]
            return None
        plural = _KIND_PLURALS.get(kind, f"{kind}s")
        label = _headline(kind, superlative)
        return (
            f"**{label}:** {winner.name} — {_format_value(key, value, unit)}\n\n"  # type: ignore[arg-type]
            f"Ranked across the {count} {plural} in my fact table"
            + (f" that match “{scope}”" if scope else "")
            + ". "
            + _source_note([key])
        )

    def _superlative_pick(
        self, clean: str
    ) -> tuple[str, str, str, EntityFacts, int, str | None] | None:
        """Resolve a ranking question into its winner and candidate count."""

        parsed = self._superlative_query(clean)
        if parsed is None:
            return None
        kind, superlative, scope = parsed
        config = _SUPERLATIVES.get(superlative) or _named_metric_superlative(superlative)
        if config is None:
            return None
        key, direction = config
        if direction == "min" and kind not in _COMPLETE_KINDS:
            # "Smallest mountain" would be true only of this table, not the world.
            return None
        if key == "auto":
            auto_key = self._auto_key(kind)
            if auto_key is None:
                return None
            key = auto_key

        candidates: list[EntityFacts] = [
            entity
            for entity in self.entities
            if entity.kind == kind and isinstance(entity.get(key), (int, float))
        ]
        if scope:
            candidates = [entity for entity in candidates if _matches_scope(entity, scope)]
        if len(candidates) < 2:
            return None

        pick = max if direction == "max" else min
        winner = pick(candidates, key=lambda entity: entity.get(key))  # type: ignore[arg-type]
        return kind, superlative, key, winner, len(candidates), scope

    def _auto_key(self, kind: str) -> str | None:
        """The metric "largest"/"smallest" means for ``kind``."""

        explicit = _AUTO_KEYS.get(kind)
        if explicit is not None:
            return explicit
        members = [entity for entity in self.entities if entity.kind == kind]
        if not members:
            return None
        for key in _AUTO_KEY_PREFERENCE:
            if all(isinstance(member.get(key), (int, float)) for member in members):
                return key
        return None

    def _superlative_query(self, clean: str) -> tuple[str, str, str | None] | None:
        patterns = (
            r"(?:what|which) (?P<noun>[a-z]+) (?:has|have) (?:the )?"
            r"(?P<superlative>[a-z ]+?)(?: (?:in|on) (?P<scope>.+))?",
            r"(?:what|which) (?P<noun>[a-z]+) is (?P<superlative>[a-z ]+?) "
            r"(?:to|from) (?:the )?sun",
            # "which planet is the largest": the kind is named before the verb, the
            # superlative after it. Without this the kind had to come first or the
            # sentence had to use "has", so half the natural phrasings fell through.
            r"(?:what|which) (?P<noun>[a-z]+) (?:is|are) (?:the )?"
            r"(?P<superlative>[a-z ]+?)(?: (?:in|on) (?P<scope>.+))?",
            r"(?:what|which)(?: is| are)? (?:the )?(?P<superlative>[a-z ]+?) "
            r"(?P<noun>[a-z]+)(?: (?:in|on) (?P<scope>.+))?",
        )
        for pattern in patterns:
            match = re.fullmatch(pattern, clean)
            if not match:
                continue
            kind = self._kind_nouns.get(match.group("noun"))
            if kind is None:
                continue
            scope = match.groupdict().get("scope")
            if scope is not None and _normalise(scope) in {
                "",
                "sun",
                "world",
                "earth",
                "planet",
                "planet earth",
            }:
                scope = None
            return kind, match.group("superlative").strip(), scope
        return None


def _named_metric_superlative(superlative: str) -> tuple[str, str] | None:
    """Resolve `largest population` or `most people` into a metric and direction."""

    words = superlative.split()
    if len(words) < 2:
        return None
    metric = _SUPERLATIVE_METRICS.get(words[-1])
    if metric is None:
        return None
    head = words[0]
    if head in _MAX_WORDS:
        return metric, "max"
    if head in _MIN_WORDS:
        return metric, "min"
    return None


def _headline(kind: str, superlative: str) -> str:
    if superlative in {"most populous", "least populous"}:
        return f"{superlative.capitalize()} {kind}"
    if re.search(r"\b(?:moons?|population|people|area|length|depth|height)$", superlative):
        return f"{kind.capitalize()} with the {superlative}"
    return f"{superlative.capitalize()} {kind}"


def _matches_scope(entity: EntityFacts, scope: str) -> bool:
    needle = _normalise(scope)
    if not needle or needle in {"world", "earth", "planet", "planet earth"}:
        return True
    for key in ("continent", "country", "range"):
        value = entity.get(key)
        if isinstance(value, str) and needle in _normalise(value):
            return True
    return False


def _normalise(text: str) -> str:
    clean = re.sub(r"['’]", "", (text or "").lower())
    clean = re.sub(r"[^a-z0-9 .+-]", " ", clean)
    clean = re.sub(r"\s+", " ", clean).strip(" .?!")
    return re.sub(r"^(?:the )", "", clean)


# -- public helpers for other layers -----------------------------------------
ATTRIBUTE_LABELS = _ATTRIBUTE_LABELS


def attribute_label(key: str) -> str:
    """Human label for a stored attribute key."""

    return _ATTRIBUTE_LABELS.get(key, key.replace("_", " ").title())


def format_value(key: str, value: float | str) -> str:
    """Format one stored attribute the way the fact cards do."""

    return _format_value(key, value)


def format_attribute(
    key: str, value: float | str, unit: str | None = None
) -> str:
    """Format an attribute, optionally converted into a named unit."""

    unit_object = _UNITS.get(_normalise(unit)) if unit else None
    return _format_value(key, value, unit_object)


def known_units() -> tuple[str, ...]:
    return tuple(sorted(_UNITS))


def convert_units(
    value: float, source: str, target: str
) -> tuple[float, str] | None:
    """Convert between two known units of the same dimension."""

    source_unit = _UNITS.get(_normalise(source))
    target_unit = _UNITS.get(_normalise(target))
    if source_unit is None or target_unit is None:
        return None
    if source_unit.dimension != target_unit.dimension:
        return None
    converted = float(value) * source_unit.factor / target_unit.factor
    label = target_unit.plural if abs(converted) != 1 else target_unit.singular
    return converted, label


__all__ = [
    "EntityFacts",
    "FactEngine",
    "ATTRIBUTE_LABELS",
    "attribute_label",
    "format_attribute",
    "format_value",
    "known_units",
    "convert_units",
]
