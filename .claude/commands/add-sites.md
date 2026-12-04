# Add sites

Build crawlers for the new sites in `sites.yml` (the owner's list, `backend/sites.yml`, linked at
the repo root). A site is new when it has no `spider` and no `status: skip`.

Follow CLAUDE.md and `.claude/agent-rules.md` throughout. Two things changed on 2 Dec 2026 by
the owner's own decisions, and this file follows them: CLAUDE.md no longer has a "no evasion"
rule (he removed rule 13), and the scans do not read robots.txt (`ROBOTSTXT_OBEY = False`).
What stays: at least 3 s between requests and one request at a time, no paid route he did not
set up himself (Oxylabs is for aruodas only), nothing that signs in as him or uses a browser
session he did not open, and no phone number, e-mail or name stored. A site you cannot read
within that gets `status: skip` with the measured reason.

## Steps

1. **List what is new.** Run `pnpm sites`. If it reports problems (the file and
   `backend/apps/listings/sources.py` disagree, a typo, a duplicate), fix or ask about those
   first. If nothing is new, say so and stop.

2. **For each new site, one at a time, decide whether it can be crawled:**
   - robots.txt is not a reason to skip (the scans do not read it). Read it for a
     `Crawl-delay` and keep to the longer of that and 3 s. `pnpm inspect <site>` still stops
     at a disallow; `--ignore-robots` is its switch for a site the scans fetch anyway.
   - A login wall or a paid wall: `status: skip` with what a signed-out request really got
     (measure it, do not assume). Facebook was measured on 4 Dec 2026: see the Facebook
     section of `NT_SOURCES.md`. Signing in is the owner's step, never yours.
   - Not a list of property ads (a directory, a services page, a single ad): `status: skip`,
     or ask the owner whether a different page of the site has the ads.
   - Is it already covered? If the same ads come from a portal we scan, say so and ask.

3. **Map the site** with `pnpm inspect <name>` and read `scrapers/recon/out/<name>-*/report.md`
   (cards, pagination, JSON endpoints, whether plain HTTP works). Add what you learn to
   `scrapers/recon/SITES.md`.

4. **Build it the way the existing spiders are built** (CLAUDE.md, "Scrapy"): pick the closest
   spider in `scrapers/realestate_spiders/spiders/listings/` as the model; plain Scrapy unless
   the site needs a browser. One spider named after the domain; spiders only extract; a
   registry entry in `backend/apps/listings/sources.py` (start URLs for the Kretinga area,
   houses and plots targets as the site allows, a delay of at least 3 s, a schedule, a note);
   `enabled=True` only once it works. Write its unittest in `scrapers/tests/` from a saved
   fixture page (tests never reach the portal).

5. **Link it in sites.yml:** add `spider: <name>` to the item, keep the owner's name, url and
   note.

6. **Check:** `pnpm sites` shows no problems; `bash scripts/wt.sh scrapers python -m unittest
   discover -s tests`; `bash scripts/wt.sh backend pytest -q --reuse-db apps/listings`; one
   short real crawl. Prove it first on a throwaway database (`bash scripts/wt.sh scrapers
   scrapy crawl <name> -a max_pages=1`, then read the stored rows); into the real database
   (`pnpm scrape <name> 1`, then `/scans`) only with the owner's go-ahead.

7. **Report to the owner** per site: built (and what it reads), skipped (and why), or a
   question. Commit with a clear message. A new beat entry needs `pnpm restart`.
