"""Turn Lithuanian listing addresses into queries Nominatim can match.

Portals write places in the locative case ("Stančiuose" = "in Stančiai") and abbreviate
municipalities ("Klaipėdos r. sav."). Nominatim only knows nominative names, so the raw
address matches nothing. geocode_queries() returns candidate queries, most specific
first; the caller tries them in order and keeps the first hit.

Plain Python on purpose (no Django import): the backend (regeocode_listings) and the scrapers
(GeocodePipeline and the spiders, through the re-export in realestate_spiders/lt_address.py)
both use it.
"""

import re

# Street-type abbreviations used by Lithuanian portals (gatvė, alėja, prospektas, ...).
STREET_SUFFIXES = ("g.", "al.", "pr.", "pl.", "skg.", "kel.", "tak.", "a.")

# Locative ending → nominative ending(s). Longest endings first so "iuose" wins over "uose".
LOCATIVE_ENDINGS: list[tuple[str, tuple[str, ...]]] = [
    ("iuose", ("iai",)),  # Stančiuose → Stančiai
    ("uose", ("ai",)),  # Bikūnuose → Bikūnai
    ("iose", ("ios",)),
    ("ėse", ("ės",)),  # Sakiškėse → Sakiškės
    ("ose", ("os",)),
    ("yse", ("ys",)),  # Vėliučionyse → Vėliučionys
    ("oje", ("a",)),  # Kretingoje → Kretinga
    ("ėje", ("ė",)),  # Plungėje → Plungė
    ("yje", ("ys", "is")),
    ("uje", ("us",)),  # Vilniuje → Vilnius
]

# Genitive ending → nominative ending(s), longest first so "ių" wins over "ų".
GENITIVE_ENDINGS: list[tuple[str, tuple[str, ...]]] = [
    ("ių", ("iai", "ės", "ys")),  # Kluonalių → Kluonaliai (Sakiškių → Sakiškės)
    ("aus", ("us",)),  # Vilniaus → Vilnius
    ("ės", ("ė",)),  # Plungės → Plungė
    ("os", ("a",)),  # Kretingos → Kretinga
    ("io", ("is", "ys")),
    ("ų", ("ai", "os")),  # Kūlupėnų → Kūlupėnai, Salantų → Salantai
    ("o", ("as",)),  # Jokūbavo → Jokūbavas, Rozalimo → Rozalimas
]

# Municipality abbreviations → the full names Nominatim stores. "Kretingos r." without
# "sav." is the district municipality too.
MUNICIPALITY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\s+(?:r\.|raj\.|rajono)\s*sav\.?$", re.IGNORECASE), " rajono savivaldybė"),
    (re.compile(r"\s+(?:m\.|miesto)\s*sav\.?$", re.IGNORECASE), " miesto savivaldybė"),
    (re.compile(r"\s+sav\.?$", re.IGNORECASE), " savivaldybė"),
    (re.compile(r"\s+(?:r\.|raj\.|rajonas)$", re.IGNORECASE), " rajono savivaldybė"),
]

# Settlement kinds written after the name, which is then in the genitive: kaimas (k., km.),
# miestas (m.), miestelis (mstl.), viensėdis (vs.), gyvenvietė (gyv.), geležinkelio stotis
# (glž. st.). Like "r. sav." is expanded to the name Nominatim stores, "Kluonalių k." becomes
# the name OSM stores for the village, the nominative "Kluonaliai"; the kind is not a name.
_SETTLEMENT = re.compile(r"^(?P<name>.+?)\s+(?:k|km|m|mstl|vs|gyv|glž\.\s*st)\.$", re.IGNORECASE)
_ELDERATE = re.compile(r"^(?P<name>.+?)\s+sen\.$", re.IGNORECASE)
# A street: its name, its kind, and the house number if one is written ("Žinių g. 5",
# "Kalno g.3b", "Taikos pr. 12-4").
_STREET = re.compile(
    r"^(?P<name>.*?\S)\s*\b(?P<kind>"
    + "|".join(re.escape(s.rstrip(".")) for s in STREET_SUFFIXES)
    + r")\.\s*"
    r"(?P<number>\d+\s*[^\W\d_]?(?:\s*[-/]\s*\d+\s*[^\W\d_]?)?)?$",
    re.IGNORECASE,
)

MIN_STEM = 3  # don't strip endings off very short words

# Address parts that are portal category words, not places.
JUNK_WORDS = frozenset(
    {
        "namai",
        "kotedžai",
        "butai",
        "sklypai",
        "sodai",
        "pardavimui",
        "nuomai",
        "pardavimas",
        "nuoma",
        "komercinis",
        "garažai",
        "patalpos",
    }
)


def clean_address(address: str) -> str:
    """The address without the comma parts that are only portal category words."""
    parts = [p.strip() for p in address.split(",")]
    return ", ".join(p for p in parts if p.lower() not in JUNK_WORDS)


def nominative_variants(word: str) -> list[str]:
    """Nominative forms to try for one place-name word (the word itself if not locative)."""
    for ending, replacements in LOCATIVE_ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= MIN_STEM:
            stem = word[: -len(ending)]
            return [stem + r for r in replacements]
    return [word]


def _municipality(part: str) -> str | None:
    for pattern, full in MUNICIPALITY_PATTERNS:
        if pattern.search(part):
            return pattern.sub(full, part).strip()
    return None


def genitive_variants(word: str) -> list[str]:
    """Nominative forms to try for a place-name word in the genitive, the case a settlement
    kind follows ("Kluonalių k." = the village of Kluonaliai). The word itself when no
    ending fits."""
    for ending, replacements in GENITIVE_ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= MIN_STEM:
            stem = word[: -len(ending)]
            return [stem + r for r in replacements]
    return [word]


# A word of two or more letters that is not cut short by a dot ("M.", "mstl.", "g." are
# abbreviations) and not glued to a digit ("3b"): what makes an address part a name.
_NAME_WORD = re.compile(r"\b[^\W\d_]{2,}\b(?!\.)")


def _has_name(part: str) -> bool:
    return _NAME_WORD.search(part) is not None


def is_place_query(query: str) -> bool:
    """True when every part of `query` names something: the guard against queries that are
    only a kind of place, a street kind or a number ("k.", "m.", "mstl.", "g.", "5",
    "m., Kretingos, ...") which Nominatim answers with whatever starts with that letter (a
    taxiway, a shop, "M. Valančiaus g."). The parser never emits one; the geocoder refuses
    one whoever sends it, cached or not."""
    parts = [p.strip() for p in query.split(",") if p.strip()]
    return bool(parts) and all(_has_name(p) for p in parts)


def _street(part: str) -> str | None:
    """The part as a street ("Žinių g.", "Žinių g. 5", "Kalno g. 3b" from "Kalno g.3b"), or
    None when it is not one. A street kind with no name before it is not a street."""
    match = _STREET.match(part)
    if match is None or not _has_name(match["name"]):
        return None
    street = f"{match['name']} {match['kind']}."
    return f"{street} {match['number'].replace(' ', '')}" if match["number"] else street


def _settlement(part: str) -> list[str] | None:
    """Nominative variants of a part written as "<name in the genitive> <kind>" ("Kluonalių
    k.", "Kretingos m.", "Rozalimo mstl."), or None when it is not one. Only the last word
    changes case; a name with several words keeps its first words as written."""
    match = _SETTLEMENT.match(part)
    if match is None or not _has_name(match["name"]):
        return None
    *first, last = match["name"].split()
    return [" ".join([*first, variant]) for variant in genitive_variants(last)]


def _elderate(part: str) -> str | None:
    """ "Kretingos sen." as the name Nominatim stores, "Kretingos seniūnija"."""
    match = _ELDERATE.match(part)
    if match is None or not _has_name(match["name"]):
        return None
    return f"{match['name']} seniūnija"


class Candidates(list[str]):
    """Candidate queries, most specific first, plus `anchor`: the municipality the address
    names ("" when it names none). Some candidates leave the municipality out, so a village
    or street name that exists elsewhere in Lithuania can match there; the geocoder keeps such
    a hit only near the anchor (apps/geo/geocoder.py)."""

    def __init__(self, queries: list[str], anchor: str = "") -> None:
        super().__init__(queries)
        self.anchor = anchor


def geocode_queries(address: str, city: str = "") -> Candidates:
    """Candidate Nominatim queries for an address, most specific first, original last. Every
    candidate names places only (is_place_query): a settlement kind goes with its name, a
    house number with its street, and a part that is only an abbreviation or a number is
    left out."""
    street = ""
    municipality = ""
    # One entry per place, most general first; each holds the nominative forms to try.
    places: list[list[str]] = []
    areas: list[str] = []  # elderates: wider than any place, narrower than the municipality
    given: list[str] = []

    for raw in address.split(","):
        part = raw.strip()
        if not part:
            continue
        given.append(part)
        if muni := _municipality(part):
            municipality = muni
        elif found := _street(part):
            street = found
        elif elderate := _elderate(part):
            areas.append(elderate)
        elif settlement := _settlement(part):
            places.append(settlement)
        else:
            # "Vilniuje Kairėnuose": each name word is a place, in the locative.
            places.extend(nominative_variants(w) for w in part.split() if _has_name(w))

    # "Vilniuje Kairėnuose" → specific place "Kairėnai", broader place "Vilnius".
    specific_variants = places[-1] if places else []
    broader = [variants[0] for variants in places[:-1]] + areas

    candidates: list[str] = []

    def add(*parts: str) -> None:
        query = ", ".join(p for p in parts if p)
        if query not in candidates and is_place_query(query):
            candidates.append(query)

    # Shape by shape, every form of the name before the next shape: all forms are tried with
    # the municipality before any is tried without it ("Kluonalės" is a guess at the ending
    # and must not be matched bare before "Kluonaliai" is tried with its district).
    for specific in specific_variants:
        add(street, specific, *broader, municipality)
    for specific in specific_variants:
        add(specific, *broader, municipality)
    for specific in specific_variants:
        add(street, specific)
    if street and specific_variants:
        for wider in broader:
            add(street, wider)
    for specific in specific_variants:
        add(specific, *broader)

    if city and not specific_variants:
        add(street, city)
        add(city)

    add(*given)  # the address as written, without empty parts: the last resort
    return Candidates(candidates, anchor=municipality)
