"""What the land-plot targets share: plot size in ares, and the land facts kept in `raw_data`.

A plot ad carries no building, so a plot item has no living area, rooms or building fields.
What decides whether the owner can live there is the land purpose ("namų valda", "žemės ūkio",
"miškų ūkio", "sodų") and whether utilities reach the plot. Both go to `raw_data` under the
same keys for every source:

- `land_purpose`: the purpose as the page states it ("Namų valda"), only when it does.
- `features`: the page's structured feature list ("Elektra", "Vanduo", "Geodeziniai matavimai"),
  only when the page has such a field.
- `utilities`: the entries of that field that name a utility. Present (possibly empty) exactly
  when the page has a structured field, so `[]` means "the page lists features and no utility",
  and a missing key means "the page has no such field" (look in the description instead).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from realestate_spiders.spiders.listings.fields import ares, number

PROPERTY_TYPE = "plot"

# "1 200 m²", "1200 m2", "1200 kv. m": square metres (100 m² = 1 a).
_SQUARE_METRES = re.compile(r"(?:m²|m2|kv\.?\s*m)", re.IGNORECASE)
# Stems of the utilities a buyer asks about: power, water, sewer, gas.
UTILITY_STEMS = ("elektr", "vand", "kanaliz", "nuotek", "duj")


def plot_ares(text: object) -> float | None:
    """A plot size in ares from "17.00 a", "13 a.", "0,25 ha" or "1 200 m²"; None if unreadable."""
    if isinstance(text, bool):
        return None
    if isinstance(text, (int, float)):
        return float(text)
    if _SQUARE_METRES.search(str(text or "")):
        value = number(text)
        value = value / 100 if value is not None else None
    else:
        value = ares(text)
    # Rounded so "0.1201 ha" is 12.01, not 12.010000000000002.
    return round(value, 4) if value is not None else None


def split_features(text: str) -> list[str]:
    """ "Elektra, Vanduo, Geodeziniai matavimai" -> ["Elektra", "Vanduo", "Geodeziniai matavimai"]."""
    return [part.strip() for part in re.split(r"[,;]", text or "") if part.strip()]


def utilities_in(features: Iterable[str]) -> list[str]:
    """The entries of a structured feature list that name a utility, in page order."""
    return [f for f in features if any(stem in f.lower() for stem in UTILITY_STEMS)]


def land_facts(purpose: str | None, features: list[str] | None) -> dict[str, object]:
    """The `raw_data` keys described in the module docstring, for one plot page."""
    facts: dict[str, object] = {}
    if purpose and purpose.strip():
        facts["land_purpose"] = purpose.strip()
    if features is not None:
        facts["features"] = features
        facts["utilities"] = utilities_in(features)
    return facts
