"""The owner's personal API, mounted at /api/me/: settings (default radius, home point, the
visit clock), disliked locations and marks on ads (seen, favourite, note).

Filled in by task T2 of the improvements run (see IMPROVEMENTS_LOG.md)."""

from ninja import Router

router = Router(tags=["personal"])
