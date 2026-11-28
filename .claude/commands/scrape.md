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
   Which sites exist is `pnpm sites` (the owner's `sites.yml`). Which property types are scanned
   is `SCAN_PROPERTY_TYPES` in `.env` (houses and plots by default). The spiders read no other
   argument: there is no `region` or `property_type` to pass.
2. **Report** the per-source counts the command prints at the end, and any source it lists as
   failed (details on `/scans`).
3. **Classify** — run `/evaluate` on the new listings.
