# Scrape new listings

Scan the listing sites now and save the ads to the database.

## Steps

1. **Run the scan** through the stack's own command. It goes through the source registry
   (`backend/apps/listings/sources.py`: start URLs, house and plot targets, delays), the retries
   and the scan bookkeeping, and sends a browser source to the live browser:
   ```bash
   pnpm scrape                  # domoplius skelbiu alio realu, 2 pages each
   pnpm scrape alio 5           # one source, 5 pages
   ```
   Which sites exist is `pnpm sites` (the owner's `sites.yml`). The area, the start URLs and the
   house and plot targets come from the registry, so pass no `-a region=` or `-a property_type=`
   (the registry already sets what a spider takes, and a hand-typed value does not pick a
   target). Which types are scanned is `SCAN_PROPERTY_TYPES` in `.env` (houses and plots by
   default).
2. **Report** the per-source counts the command prints at the end, and any source it lists as
   failed (details on `/scans`).
3. **Classify** — run `/evaluate` on the new listings.
