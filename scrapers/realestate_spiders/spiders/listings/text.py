"""Small text helpers the listing spiders share: contact-free descriptions.

Numbers and plot sizes are read in `fields`.

CLAUDE.md rule 6: no phone numbers or contact info are stored. The spiders cut an agent's
name, job title and "call me" sentences out of a description before the item exists, with
`clean_lines`; `ScrubPipeline` stays the second net. The filter itself lives in the backend's
`apps.listings.signature`, because the store and `manage.py scrub_descriptions` judge stored
texts by the same rules.
"""

from __future__ import annotations

from apps.listings.signature import clean_lines

__all__ = ["clean_lines", "with_sav"]


def with_sav(place: str) -> str:
    """ "Kretingos r." -> "Kretingos r. sav." so the geocoder recognises a district."""
    place = place.strip()
    return f"{place} sav." if place.endswith(" r.") else place
