# Access options for blocked listing portals

Research note, 2026-11-18. Scope: how this app should get listings from portals that block automated
access, above all aruodas.lt, and whether a paid unblocking service is worth it. Nothing here was
run against a live listing page: no spider runs, no sign-ups. The only live fetches were aruodas
`robots.txt` (once) and public vendor, legal and documentation pages. Anything marked
**unverified** comes from a single secondary source or from inference.

## Recommendation (read this first)

1. **Do not pay for an unblocker to get aruodas, and do not build the cookie-replay "human-assisted
   session" from #15 as a scheduled source.** A paid unblocker would almost certainly get through
   (Bright Data, Zyte, Scrapfly and Oxylabs all advertise PerimeterX handling, and our volume would
   cost under $10 a month). The obstacle is legal, not technical. Aruodas disallows all crawlers in
   robots.txt and actively blocks bots, and its operator's sister site states a ToS ban on bots. A
   public product that shows its listings is close to the facts of *CV-Online v Melons* and the 2025
   Danish *BoligPortal v ReData* ruling. Paying a vendor moves the requests to someone else's IPs; the
   extraction and the legal risk stay ours. For the human-assisted session, HUMAN's own docs give the
   `_px2`/`_px3` session cookie a **5.5-minute** lifetime, so a session you solve by hand and replay
   from Scrapy cannot last "N days". It expires in minutes unless a real browser keeps running the
   PerimeterX script.
2. **Build coverage around aruodas instead.** Domoplius, alio, realu, capital, kretingosskelbimai and
   the agency sites already work over plain HTTP. Most agency stock is cross-posted, and agencies own
   their listings and want exposure. Ask the Kretinga agencies for the XML/CRM export they already
   push to aruodas. It is the cleanest legal channel in the whole market and costs nothing.
3. **Ask Diginet LTU (the aruodas and skelbiu operator, owned by Baltic Classifieds Group) for a data
   or partner agreement in writing.** Keep the ask small: Kretinga district, link-back only, no
   photos re-hosted, attribution. Expect a no or a price. A written no still settles the question.
4. **Re-check skelbiu now.** It belongs to the same operator as aruodas, and its terms (8.2.3)
   explicitly ban bots and scrapers. Our spider uses curl_cffi to get past a 403 on its listing
   pages. Today it is the riskiest source we run, riskier than the aruodas spider that is switched
   off. Pause it or keep it at the current tiny volume until the Diginet reply arrives (decision for
   the principal).
5. **Measure the gap before spending money on it.** Have the principal browse aruodas Kretinga houses
   by hand once (ordinary personal use) and count how many listings are missing from our other
   sources. If the gap is small, aruodas stops mattering. If it is large, that number is what you
   take into the Diginet conversation.

The paid-service question only reopens if Diginet licenses the data but asks us to fetch it ourselves
from their pages (unlikely), or if a lawyer signs off on a narrow "link-only index" use. Then Bright
Data Web Unlocker at pay-as-you-go is the cheapest test (see the cost table).

## Per-site status

Sources: `backend/apps/listings/sources.py` (registry), spider docstrings, `scrapers/recon/SITES.md`,
recon reports in `scrapers/recon/out/`, the local `listings_scraperun` table (last runs 2026-11-16).

| Site | Owner / operator | What blocks us | Current spider state | Notes |
|---|---|---|---|---|
| aruodas.lt | UAB Diginet LTU (Baltic Classifieds Group) | **PerimeterX / HUMAN** challenge (HTTP 403 "Access to this page has been denied", px-cloud collector calls; recon `aruodas-20261115-125110`). robots.txt `User-agent: *` / `Disallow: /` (re-read 2026-11-18). | `enabled=False`; last run `blocked`. Spider sets `ROBOTSTXT_OBEY: False` and its docstring still says "Cloudflare" (wrong). | Robots allows only named bots (Googlebot, Bing, Facebook) on most paths. |
| skelbiu.lt | UAB Diginet LTU (same as aruodas) | Plain HTTP: 403 plus captcha wall on category and listing pages. curl_cffi (Chrome TLS) gets 200. | Scheduled, curl_cffi; last run ok (23 found, 10 saved). | ToS 8.2.2 bans copying for text/data mining; **8.2.3 bans automated tools, bots and scrapers**; 8.2.4 bans competing use. |
| domoplius.lt | "Horizontal media" (per the site's about page; ownership chain unverified) | None. Plain HTTP; data in `div#app[data-page]` JSON. | Scheduled, plain; last run ok (20 saved). | ToS not found: **unverified**. |
| alio.lt | unverified | Scrapy's own client gets a 403; curl_cffi and `requests` get 200. Probably TLS/UA fingerprinting (unverified). | Scheduled, curl_cffi; last run `empty` (0 items: worth a look). | ToS not found: **unverified**. |
| realu.lt | unverified | None; JS-rendered, but the spider POSTs the site's own `getEstates` JSON endpoint. | Scheduled, plain. | |
| capital.lt | Capital agency network | None. Plain. | Scheduled, plain. | Agency-owned stock. |
| rasknt.lt | aggregator | Login wall on detail; cards have no original-ad URL. | Not built (`needs-login`). | Aggregates other portals, so it cannot meet the `source_url` rule. |
| meguvosbustas.lt, pamario-nt.lt, alginosnt.lt | local agencies | None (robots allow; pamario asks for a 10 s crawl delay). | Scheduled, plain. | They own their listings and are the natural partners. |
| kretingosskelbimai.lt | local classifieds | None. | Scheduled, plain. | |
| ntseptynetas.lt | agency | No public listing page. | No spider. | |

Nobody here uses DataDome, Cloudflare Turnstile or reCAPTCHA. The only hard wall is PerimeterX on
aruodas. Skelbiu and alio use lighter fingerprint or 403 gates that curl_cffi gets through.

### Our volume (for the cost maths)

- Current scope (Kretinga district houses, aruodas registry entry `max_pages=3`): about 3 index pages
  a day, 5 to 15 new or changed detail pages, plus aruodas's share of the 100-a-day validity checker.
  That is **about 10 to 30 aruodas requests a day, roughly 300 to 900 a month**.
- National scale, as the brief assumes ("a few thousand listing pages a day"): **about 3,000 a day,
  roughly 90,000 a month**.

## Options

Cost columns use the two volumes above: Kretinga (about 900 requests a month) and national (about
90,000 a month). Prices are list prices found on 2026-11-18; vendor pages change often.

| # | Option | Aruodas coverage | Monthly cost (Kretinga / national) | Effort | Reliability | Legal risk |
|---|---|---|---|---|---|---|
| A | Official data or partner agreement with Diginet LTU / BCG | Full, if granted | Unknown (no public data product found) | Low (emails, contract) | High | **Low** |
| B | Agency feeds: the XML/CRM export agencies already push to aruodas, or their own sites | Agency share only (unmeasured; likely most of the Kretinga agency stock) | $0 | Low to medium | High | **Low** (agency owns the data and consents) |
| C | Other portals and agency sites already scraped (domoplius, alio, realu, capital, local) | Indirect: catches cross-posts, misses aruodas-only private sellers | $0 (running today) | Done | Medium to high | Low to medium (see skelbiu) |
| D | Saved-search email alerts from aruodas to the principal's inbox, parsed for URL, title and price only | New Kretinga listings as alerts | $0 | Medium (mail parser) | Medium (format drift) | Medium: personal-use alert re-used in a product; aruodas ToS not verified |
| E | Human-assisted session (#15): principal solves the challenge, spider replays cookies | 3 pages, once | $0 | Medium | **Does not hold**: `_px3` lives 5.5 min (HUMAN docs) and is bound to the user agent | **High** (circumvention, robots disallow) |
| F | Self-hosted stealth browser (Camoufox, nodriver, Patchright, SeleniumBase UC) + LT residential proxies | Probably works, with breakage | Proxies about $1 to $60 (LT residential $0.8 to $6.6/GB) / $50 to $500 | High, ongoing | Low to medium; PerimeterX updates break it | **High** |
| G | CAPTCHA solvers (2Captcha, CapSolver) | Not applicable | n/a | n/a | No documented PerimeterX press-and-hold task found (**unverified**); token solvers do not fit a behavioural check | High |
| H | Bright Data Web Unlocker | Very likely (docs list PerimeterX) | ~$0 (5K free requests/month, per the pricing page) / ~$135 ($1.50 per 1K successful) | Low: proxy endpoint, `meta["proxy"]` in Scrapy | High (independent tests about 98 to 99.8%, not PerimeterX-specific) | **High** (same act; the vendor does not take on our risk) |
| I | Zyte API (`scrapy-zyte-api` plugin) | Likely (automatic ban handling; PerimeterX not named in what I read) | ~$1 to $15 / $63 to $1,450, depending on the tier Zyte assigns (HTTP $0.13 to $1.27 per 1K; browser $1.01 to $16.08 per 1K) | Low (official Scrapy plugin) | High | High |
| J | Scrapfly (`asp=true`) | Likely (dedicated PerimeterX page) | $30 Discovery plan / ~$250 to $500 (ASP costs about 25 to 30 credits a call; **unverified**) | Low (SDK; Scrapy integration exists) | High (vendor claims) | High |
| K | ScraperAPI `ultra_premium` | Possible | $49 (100K credits = 3,300 calls at 30 credits) / ~$300 to $475 (**unverified** plan sizing) | Low | Unknown on PerimeterX | High |
| L | ScrapingBee stealth proxy | Possible | $49 (250K credits = 3,300 calls at 75 credits) / $600+ (**unverified**) | Low | Unknown on PerimeterX | High |
| M | Oxylabs Web Unblocker (Lithuanian company) | Likely | ~$10 to $75 (per-GB billing, $5.64 to $9.40/GB, plus plan minimum, **unverified**) / ~$250 to $420 | Low (proxy endpoint) | High | High |
| N | Third-party Apify actors for aruodas (`bovi/aruodas-scraper`) | Partial | $0.01 per item | Very low | **Low**: 50% run success, 2 users | High, plus a third party in the chain |
| O | Open data: Registrų centras transaction statistics, housing price index, NTKR cadastre | Market statistics, **not listings** | $0 | Medium | High | Low |

### What the paid options really buy

At our volume every unblocker is cheap: under $10 a month for Kretinga, roughly $60 to $500 a month
nationally. Bright Data and Zyte have the most credible independent numbers (AIMultiple and Proxyway
benchmarks put both near 98 to 99%). Neither number is PerimeterX-specific, and no independent
PerimeterX test was found. Scrapy integration is easy for all of them: Zyte ships an official
download handler (`scrapy-zyte-api`); Bright Data and Oxylabs are proxy endpoints set through
`request.meta["proxy"]` (Bright Data needs its CA certificate installed). What none of them buys is
permission. The decision therefore hangs on option A, not on comparing prices.

## Legitimate channels, site by site

- **Aruodas / skelbiu (Diginet LTU, BCG).** Searches found no public API, no data-licensing product,
  no partner or developer portal, and no Bright Data dataset for aruodas. BCG's 2025 reporting
  mentions bringing state-registry data into aruodas to improve listing quality, which points to a
  company that treats data as a moat and is not selling it (inference). Agencies do upload listings
  in bulk (a vendor blog mentions an Aruodas upload API, **unverified**; no official spec was found).
  The import side is inbound only, but every agency that uses it has a CRM export it can point at
  us too. Aruodas also runs saved-search email alerts and app push notifications (secondary source;
  setup steps unverified). Aruodas's own terms page could not be read: the site sits behind the same
  PerimeterX wall, and search engines do not index it. Its ToS text is therefore **unverified**.
  Sister-site terms (skelbiu 8.2.2 to 8.2.4) suggest the group's standard terms ban bots and data
  mining.
- **Domoplius (Horizontal media).** Works today over plain HTTP. Still worth a courtesy email asking
  for permission or a feed. It is the second-biggest portal and has a commercial reason to want
  traffic sent back to it.
- **Agencies (Kretinga list in `NT_SOURCES.md` plus the Rekvizitai list).** They own their listings.
  Ask each for (a) written OK to index with link-back and (b) the XML or CRM export they use for
  aruodas. Small agencies often use a shared Lithuanian CRM; one integration then covers several.
- **Open data.** Registrų centras publishes open datasets (cadastre CSV/JSON monthly, transaction
  statistics, the housing price index from register and transaction data). Good for context layers
  and price sanity checks. It contains no ads.

## Alternative paths and coverage overlap

There is no measured overlap figure, so this part is **unverified**. The general Lithuanian pattern
is that agencies cross-post one object to aruodas, domoplius and skelbiu, often through CRM export,
while private sellers lean on the free generalist boards (skelbiu, alio) or pay for aruodas. The
aruodas-only slice is therefore mostly private sellers who pay to list on aruodas alone, plus agency
objects that skip domoplius. Suggested measurement (no scraping): the principal opens
`aruodas.lt/namai/kretingoje/` in a normal browser on one day, notes the total count and 20 random
listings, and checks each against our database (address, area, price). That gives an overlap
percentage in about 30 minutes.

Google search results or cached copies of aruodas pages are not a way around this. Using them still
reproduces aruodas's database. Google's terms forbid automated querying. And it adds a second
operator's anti-bot (reCAPTCHA) to the problem.

## Self-hosted hardening and the #15 human-assisted session

- **How PerimeterX works here.** The sensor script POSTs fingerprint and behaviour data to
  `collector-*.px-cloud.net` (visible in our recon's blocked writes). HUMAN's cookie table gives
  `_px2`/`_px3` a **5.5-minute** lifetime and `_pxvid`/`_pxhd` one year. The SDK checks the `_px3`
  HMAC against the user agent, so a cookie replayed with a different UA fails. A clearance cookie
  copied into Scrapy therefore dies within minutes. Only a long-running real browser that keeps
  executing the sensor stays clear, and only while its behaviour score holds.
- **What would technically work.** A persistent, headed, real Chrome or Camoufox profile on a
  residential IP, the same profile every day, 3 pages, human-like pacing. Benchmarks of nodriver,
  Camoufox and Patchright are Cloudflare-centric. No independent PerimeterX press-and-hold result was
  found. That is a stealth-browser setup, which the #15 decision ("no captcha solving, no stealth
  plugins") already rules out.
- **Verdict for #15's write-up.** "Does not hold." Cookie reuse fails by design within about 5.5
  minutes. Keeping the session alive needs exactly the stealth-browser setup the principal excluded.
  Recommend closing that part of #15 with this finding and keeping the honest `blocked` status plus
  the notification.
- **curl_cffi.** It is the right tool for skelbiu and alio's TLS gates and useless against
  PerimeterX: no JavaScript, so no sensor and no cookie.

## Legal and ToS risk (EU / Lithuania)

This is not legal advice. Have a Lithuanian IP or data lawyer look at it before launching publicly
with any portal-derived data.

- **EU Database Directive, sui generis right (Art. 7).** A portal that invests substantially in
  getting, verifying and presenting listings has a database right. Re-using a "substantial part",
  or repeatedly and systematically extracting insubstantial parts (Art. 7(5)), infringes it.
  - *CV-Online Latvia v Melons* (CJEU C-762/19, 3 June 2021): a job-ad meta-search engine that copied
    and indexed a job portal's ads and sent users to them was "extraction" and "re-utilisation". It
    infringes **only if it harms the maker's investment**, a balance the national court must strike.
    Our app (show the listings on a map, link to the original) has essentially Melons's shape.
  - *BoligPortal v ReData* (Danish Maritime and Commercial Court, Oct 2025): systematic scraping of a
    rental portal infringed its database right and marketing law. A footer data policy that forbade
    scraping counted as an adequate rights reservation, *even with an open robots.txt*. BoligPortal
    proved copying with 12 planted fake listings. Expect a portal to do the same to us.
  - Lithuania: a Vilnius District Court ruling for carVertical says the maker must show real harm to
    its investment and a small revenue dip is not enough (the account comes from carVertical's own
    law firm; date and claimant not given). The Supreme Court ruled on sui generis protection in
    e3K-3-42-469/2024 (full text not read). Lithuanian case law here is thin.
- **Contract / ToS.** *Ryanair v PR Aviation* (CJEU C-30/14, 2015): when a database falls outside the
  Directive, the site's terms can still ban screen scraping by contract. Skelbiu's terms do exactly
  that (8.2.3), and the aruodas terms very likely do too (unverified).
- **Text and data mining exception (DSM Directive Art. 4).** It does not cover us. A rightsholder's
  machine-readable reservation switches it off (a robots.txt disallow-all is one), and it covers
  mining, not re-publishing listings to users.
- **GDPR.** Listings carry agents' names and sometimes private sellers' details. We already avoid
  storing contact data (CLAUDE.md, `ScrubPipeline`). The EDPB's draft *Guidelines 03/2026 on web
  scraping* (7 July 2026, written for AI training) say controllers should *exclude websites that
  oppose scraping with robots.txt or CAPTCHA*, and that people cannot reasonably expect to be scraped
  from such sites. That counts against the legitimate-interest balance for aruodas in particular.
  Keep not storing agent names unless needed.
- **Circumvention.** Getting past an anti-bot wall is not, by itself, a clear criminal offence under
  EU law (Directive 2013/40/EU targets access to information systems "without right"; whether a
  public site's bot wall counts is unsettled, **unverified** for Lithuania). It is very strong
  evidence of bad faith in a database-right, ToS or unfair-competition case. It also cuts against us
  in the GDPR balancing above.

**Risk ladder, low to high:**
1. Agency feeds with consent; official licence.
2. Agency sites and portals with open robots.txt and no ToS ban, plain HTTP, link-back only
   (domoplius, realu, capital, local sites).
3. Sites whose ToS ban bots but that we reach without bypassing anything.
4. Defeating a light gate with TLS impersonation on a site whose ToS ban bots (**skelbiu today**;
   alio partly).
5. Defeating PerimeterX on a robots disallow-all site, self-hosted or through a vendor (**aruodas**).
   Highest risk: an explicit block, an explicit disallow, the market leader with a listed parent
   company and lawyers, and a product that competes for the same users.

Paying a vendor does not lower step 5. It adds a contract with the vendor, whose terms usually make
us warrant that we have the right to collect the data.

## Next steps

1. **Email Diginet LTU / BCG** (contact via balticclassifieds.com or the aruodas business-client
   page). Ask for a data or partner agreement for Kretinga district houses: link-back only, no
   photos re-hosted, attribution, a fixed small daily volume. Ask whether a feed exists. Keep the
   reply.
2. **Email the Kretinga agencies** (meguvosbustas, pamario-nt, alginosnt, capital Kretinga, plus the
   Rekvizitai list). Ask for written OK to index with link-back, and whether their CRM can export the
   XML they send to aruodas to us as well.
3. **Courtesy email to domoplius** (Horizontal media) asking for permission or a feed. Low effort,
   and it protects the best-working source.
4. **Decide on skelbiu** (principal): pause, or keep at minimal volume until Diginet answers. Its ToS
   ban bots explicitly and it is aruodas's sister site.
5. **Read the alio and domoplius terms** in a browser and record the anti-scraping clauses here
   (they could not be found by search).
6. **Run the overlap measurement** described above.
7. **Close the #15 human-assisted session** as "does not hold" (5.5-minute `_px3`), keep the `blocked`
   status and notification, and fix the stale "Cloudflare" docstring in `aruodas.py`. Code change
   not made here.
8. **Only if a licence arrives that requires us to fetch pages ourselves:** trial Bright Data Web
   Unlocker (5K free requests a month, then $1.50 per 1K) as a Scrapy proxy, with Zyte API through
   `scrapy-zyte-api` as the fallback. Both fit the existing per-source `fetch_mode` design.

## Sources

Ownership and terms
- Konkurencijos taryba, Diginet LTU owns skelbiu.lt and aruodas.lt: https://kt.gov.lt/en/news/konkurencijos-taryba-clears-acquisition-of-classified-ads-websites-owner
- BCG brands and about: https://balticclassifieds.com/about , https://balticclassifieds.com/brands
- Apax on BCG: https://apax.com/partnerships/baltic-classifieds-group
- BCG H1 2025 (state-registry data in listings): https://onlinemarketplaces.com/?p=103640
- Trademark aruodas.lt, owner UAB Diginet LTU: https://search.vpb.lt/pdb/trademark/details/2017%202848?lang=en
- Skelbiu.lt terms (8.2.2 to 8.2.4, 6.1, 6.7): https://m.skelbiu.lt/naudojimo-taisykles.html
- Domoplius about page (Horizontal media): https://domoplius.lt/en/information/about-plius
- Aruodas robots.txt (fetched 2026-11-18): https://www.aruodas.lt/robots.txt
- Aruodas alerts (secondary): https://finonamai.lt/informacija/aruodas-skelbimu-prenumerata/
- Aruodas upload API mention (secondary, unverified): https://finonamai.lt/informacija/aruodas-integracija-api/

PerimeterX / HUMAN
- HUMAN cookie table (`_px3` 5.5 minutes): https://docs.humansecurity.com/applications-and-accounts/docs/use-of-cookies-web-storage
- HUMAN Challenge (press and hold): https://docs.humansecurity.com/docs/human-challenge
- PerimeterX Ruby SDK cookie validator (HMAC includes user agent): https://www.rubydoc.info/gems/perimeter_x/PxModule/PerimeterxCookieValidator
- Stealth browser benchmark (Cloudflare targets): https://ianlpaterson.com/blog/anti-detect-browser-benchmark-patchright-nodriver-curl-cffi/
- Solvers and PerimeterX (secondary): https://dev.to/agenthustler/best-captcha-solving-services-for-web-scraping-in-2026-tested-compared-3g3f

Vendors
- Bright Data Web Unlocker pricing: https://brightdata.com/pricing/web-unlocker
- Bright Data on PerimeterX: https://docs.brightdata.com/concepts/how-bright-data-handles-blocking.md , https://brightdata.com/products/web-unlocker/captcha-solver/perimeterx
- Bright Data Scrapy integration: https://docs.brightdata.com/integrations/scrapy
- Bright Data datasets (no aruodas): https://brightdata.com/products/datasets/real-estate
- Zyte pricing: https://www.zyte.com/pricing/
- scrapy-zyte-api: https://scrapy-zyte-api.readthedocs.io/en/latest/changes.html
- Scrapfly pricing and PerimeterX: https://scrapfly.io/pricing , https://scrapfly.io/bypass/perimeterx
- Scrapfly ASP cost variance (competitor source): https://spider.cloud/blog/spider-vs-scrapfly/
- ScraperAPI credit costs: https://docs.scraperapi.com/getting-started/quick-start/credits-and-requests-costs
- ScrapingBee credits (secondary): https://www.activepieces.com/blog/scrapingbee-pricing-2026-plans-and-credit-costs
- Oxylabs Web Unblocker pricing: https://www.g2.com/products/oxylabs/pricing , https://usagepricing.com/blueprint/activity/oxylabs-2026-06-04-web-unblocker-discount
- Independent unblocker benchmarks: https://aimultiple.com/web-unblockers , https://proxyway.com/?p=11981
- LT residential proxies: https://geonode.com/proxies-by-location/lithuania-proxy , https://soax.com/proxies/locations/lithuania , https://dataimpulse.com/proxies-by-location/residential-proxy/lt/
- Apify aruodas actor: https://apify.com/bovi/aruodas-scraper.md

Legal
- CV-Online Latvia v Melons, C-762/19: https://www.ippt.eu/sites/ippt/files/2021/IPPT20210603_CJEU_CV-Online_Latvia_v_Melons.pdf , https://www.twobirds.com/en/insights/2021/uk/cv-online-latvia-cjeu-complicates-the-enforcement-of-database-rights , https://copyrightblog.kluweriplaw.com/2021/06/17/access-to-information-and-competition-concerns-enter-the-sui-generis-rights-infringement-test-the-cjeu-redefines-the-database-right/?output=pdf
- Ryanair v PR Aviation, C-30/14: https://www.pinsentmasons.com/out-law/news/website-operators-can-prohibit-screen-scraping-of-unprotected-data-via-terms-and-conditions-says-eu-court-in-ryanair-case
- BoligPortal v ReData (DK, 2025): https://bdkadvokati.com/boligportal-v-redata-danish-court-finds-data-scraping-infringes-database-rights
- carVertical (Vilnius District Court): https://walless.com/deals/carvertical-court-victory-database-sui-generis-rights-are-not-meant-to-block-public-data-reuse/
- Lithuanian Supreme Court e3K-3-42-469/2024 commentary: https://cris.mruni.eu/cris/entities/publication/aed5c2ee-4f4c-4c97-9268-12810076280f
- EDPB Guidelines 03/2026 on web scraping (draft, 7 July 2026): https://www.edpb.europa.eu/system/files/2026-07/edpb_guidelines_2020603_webscraping_v1_en_0.pdf
- Registrų centras open data (secondary): https://finonamai.lt/informacija/nekilnojamojo-turto-duomenuatverimas/
