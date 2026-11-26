# Add sites

Build crawlers for the new sites in `sites.yml` (the owner's list, `backend/sites.yml`, linked at
the repo root). A site is new when it has no `spider` and no `status: skip`.

Follow CLAUDE.md and `.claude/agent-rules.md` throughout. Above all rule 13: no evasion. No
stealth, no fingerprint or user-agent change, no CAPTCHA solver, robots.txt obeyed. A site you
may not crawl honestly gets `status: skip` with the reason, never a workaround.

## Steps

1. **List what is new.** Run `pnpm sites`. If it reports problems (the file and
   `backend/apps/listings/sources.py` disagree, a typo, a duplicate), fix or ask about those
   first. If nothing is new, say so and stop.

2. **For each new site, one at a time, decide whether it can be crawled:**
   - Read its robots.txt. A disallow on the ad pages: `status: skip`, note "robots.txt".
   - A login wall, a paid wall, or terms that forbid automated collection: `status: skip`
     with the reason. Facebook and other social networks fall here.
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
   short real crawl only with the owner's go-ahead (`pnpm scrape <name> 1`), then look at
   `/scans`.

7. **Report to the owner** per site: built (and what it reads), skipped (and why), or a
   question. Commit with a clear message. A new beat entry needs `pnpm restart`.
