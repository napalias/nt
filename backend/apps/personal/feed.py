"""The unified listing feed, mounted at /api/listings/: one row per property (cross-source
duplicates folded into one, with every source link), carrying price drops, the owner's marks,
keyword score, hidden-by-disliked-area and distance from home.

Filled in by task T2 of the improvements run (see IMPROVEMENTS_LOG.md)."""

from ninja import Router

router = Router(tags=["listings"])
