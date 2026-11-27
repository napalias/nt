"""What the land-plot targets share: the land facts kept in `raw_data`.

The plot size in ares is read by `fields.plot_ares`, the one reader every listing spider uses.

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

PROPERTY_TYPE = "plot"

# Stems of the utilities a buyer asks about: power, water, sewer, gas.
UTILITY_STEMS = ("elektr", "vand", "kanaliz", "nuotek", "duj")


def split_features(text: str) -> list[str]:
    """A structured feature field split into entries: "Elektra, Vanduo" -> ["Elektra", "Vanduo"]."""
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
