"""Keyword scoring rules, mounted at /api/keywords/: list, add, edit and switch off the words
that rank ads higher or lower (apps/personal/scoring.py).

Filled in by task T11 of the improvements run (see IMPROVEMENTS_LOG.md)."""

from ninja import Router

router = Router(tags=["keywords"])
