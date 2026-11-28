"""Drop the "contact me" lines from a listing description before it becomes an item.

`apps.listings.scrub` removes phone numbers and emails from text, but a line such as
"Dėl apžiūros kreipkitės – <first name> +370 ..." keeps the agent's name once the number is gone.
CLAUDE.md rule 6 is no contact info, so a line that has a phone number or email and also reads as a
contact request is dropped whole. A line with a number but no such cue is left for the scrub
pipeline, which removes the number and keeps the rest.

The rule lives in the backend's `apps.listings.signature` with the rest of the filter.
"""

from __future__ import annotations

from apps.listings.signature import CONTACT_CUE, is_contact_line, without_contact_lines

__all__ = ["CONTACT_CUE", "is_contact_line", "without_contact_lines"]
