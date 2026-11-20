"""Text folding shared by everything that compares or searches Lithuanian text: address keys
(normalize.py), cross-source matching (classifier), keyword rules and filters (personal).

Plain Python on purpose (no Django import), like sources.py, so the scrapers can import it.
"""

from __future__ import annotations

import re
import unicodedata

_WORD_CHARS = re.compile(r"[^a-z0-9]+")


def fold(text: object) -> str:
    """Lower case, diacritics removed, whitespace collapsed: "Šventoji  g." -> "sventoji g.".

    Two portals that write the same place as "Kretingos r." and "kretingos R." fold to the
    same string, and "mišk" matches "miške" once both are folded."""
    decomposed = unicodedata.normalize("NFKD", str(text or ""))
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(stripped.lower().split())


def words(text: object) -> list[str]:
    """The folded words of `text`, punctuation dropped: "Vilniaus g. 12-3" ->
    ["vilniaus", "g", "12", "3"]."""
    return [word for word in _WORD_CHARS.split(fold(text)) if word]
