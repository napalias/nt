# Recon v2: fetch verdicts for the NT sources

Scope: **houses for sale in Kretinga district**. Measured 2026-11-15 with `pnpm inspect <preset>`
(`scrapers/recon/inspect_site.py`), which fetches each URL with plain HTTP (the spiders' user agent),
`curl_cffi` (Chrome TLS impersonation) and headless Chromium, and compares what each one saw.

- **Verdict** is the cheapest method that still sees the listing page: `plain` < `curl_cffi` <
  `playwright`; `blocked` when none of them gets listing content or robots.txt forbids the URL. A
  plain/curl fetch counts as seeing the listing only if its HTML holds at least 90% of the same-site
  links the browser ended up with, so a JS shell wrapped in a big menu does not pass.
- **Wall** is `captcha`, `login`, `cookie_wall` or `none`.
- **Report** paths are local run output (`scrapers/recon/out/` is gitignored, so they exist only on the
  machine that ran the recon). Everything a spider author needs is copied below. Rerun with
  `pnpm inspect <preset>` (3 s between requests to a host, 10 s for `pamario-nt` and `ntseptynetas`;
  robots.txt is read first and a disallowed URL is not fetched).
- Gaps in the tool: it detects cards as repeated containers around `<a href>` links, so it cannot see
  cards that navigate with `onclick` (alginosnt). The card selectors below were checked by hand against
  the saved HTML or the browser DOM.
- The issue says 11 sites but lists 12 rows (the source registry from #4 had not landed). All 12 have a
  preset. `infostatyba` and `tpdris` presets (gov sources) are unchanged and not measured here.

## Summary

| Site | Verdict | Wall | Kretinga houses start URL | Card selector | Pagination | Report |
|---|---|---|---|---|---|---|
| aruodas | `blocked` | none (robots.txt) | `https://www.aruodas.lt/namai/kretingoje/` | not fetched | not fetched | `out/aruodas-20261115-213708/report.md` |
| realu | `playwright` | none | `https://www.realu.lt/nekilnojamasis-turtas/pirkti/namas/kretingos-r-sav` | `div.card-product` (link `a.info`) | `?page=N` (button `.pagination-nav`) | `out/realu-20261115-213707/report.md` |
| domoplius | `plain` | none | `https://domoplius.lt/skelbimai/namai-kotedzai-sodai/kretinga` | `article.listing-card` | `?page=N`, 20 per page | `out/domoplius-20261115-213708/report.md` |
| alio | `plain` | none | `https://www.alio.lt/paieska/kretingos-r-sav/?category_id=1433` | `a.main_a_c_b` | `/paieska/kretingos-r-sav/N/?category_id=1433` | `out/alio-20261115-213708/report.md` |
| skelbiu | `plain` (on this URL) | none | `https://www.skelbiu.lt/paieska/namai-kretingoje/` | `a.standard-list-item` | `/paieska/namai-kretingoje/N` | `out/skelbiu-20261115-213707/report.md` |
| rasknt | `plain` (index only) | login (detail) | `https://rasknt.lt/namai/kretinga/` | `article.listing` | none seen (9 cards) | `out/rasknt-20261115-213708/report.md` |
| capital | `plain` | none | `https://www.capital.lt/lt/nekilnojamas-turtas/pirkti/kretingos-r-sav/namai` | `a.realty-item` | none seen (12 cards) | `out/capital-20261115-213708/report.md` |
| meguvosbustas | `plain` | none | `https://meguvosbustas.lt/paieska` | `div.listing-wrapper > a` | `/paieska/puslapis-N` | `out/meguvosbustas-20261115-213708/report.md` |
| pamario-nt | `plain` | none | `https://www.pamario-nt.lt/lt/kretinga/namai---` | `a[href*="/lt/nta/"]` (unverified) | unverified | `out/pamario-nt-20261115-213707/report.md` |
| ntseptynetas | `plain` | none | none found | none | none | `out/ntseptynetas-20261115-213707/report.md` |
| alginosnt | `plain` | none | `https://alginosnt.lt/search?itemType=namas&search=Kretinga` | `div.item.desktop2` | `?page=N` (not exercised) | `out/alginosnt-20261115-213708/report.md` |
| kretingosskelbimai | `plain` | none | `https://www.kretingosskelbimai.lt/skelbimai/nekilnojamas-turtas/1.html` | `div.sk-item` | `/skelbimai/nekilnojamas-turtas/N.html` (1 to 9) | `out/kretingosskelbimai-20261115-213708/report.md` |

## Per site

### aruodas: blocked
robots.txt (read 2026-11-15) disallows `/namai/kretingoje/`, so the tool does not fetch it; that is the
finding. Per the epic's decision this goes to the human-assisted session (#15), not a bypass. The
earlier single-request probe saw a PerimeterX 403.

### realu: playwright
The listing page is server-rendered chrome with an empty results area. Cards are filled in by a script
that POSTs to `index.php?route=product/category/getEstates` and gets JSON back (`total, per_page,
current_page, last_page, view, view_projects, ...`; `view` is the cards' HTML). Plain and curl_cffi
each held 43% of the browser's links, so the verdict is `playwright`. The tool's read-only guard blocks
POSTs, so the preset runs with `--allow-post getEstates` (this one search POST and nothing else). A
spider can either render with Playwright or POST the same endpoint directly (needs the form fields
`op_slug`, `estate_type_slug`, `municipality_slug`, `page`; not tried). Detail links look like
`/parduodamas-namas-<place>-<sav>-<m2>-ploto-<floors>-realu<id>`. Slugs: `pirkti/namas/<sav>`, here
`kretingos-r-sav`; the page title confirms "Parduodami namai, Kretingos r. sav.".

### domoplius: plain
Inertia app: the server HTML carries the data as JSON in `div#app[data-page]`
(`props.properties` = 20 items, `props.pagination` = `{current_page, per_page: 20, total: 40,
last_page: 2}`), and the cards also render as `article.listing-card`. Page 2 is `?page=2` (checked,
20 cards). The tool's redirect for `?action_type=1` dropped that parameter; every card on page 1 was a
"parduodam..." (sale) slug, but the title says "pardavimas ir nuoma", so #9 should filter sale
explicitly. A second JSON API, `/api/listings/namai-kotedzai-sodai?...&bounds[...]`, backs the map.

### alio: plain
The starting evidence said Playwright; measured otherwise: plain, curl_cffi and the browser all saw the
same 159 links. `/nekilnojamas-turtas/kretingos-r-sav.html` mixes flats and plots; category 1433
(houses, farmsteads, garden houses for sale) at `/paieska/kretingos-r-sav/?category_id=1433` is the
Kretinga district houses list: 24 cards per page, all "Namas / Sodyba / Sodo namas ... Kretingos r. sav.".
Pagination links look like `/paieska/kretingos-r-sav/2/?category_id=1433`. Cards carry m2, plot (a),
year, heating, wall type, price and EUR/m2 in the link text.

### skelbiu: plain on the search URL, curl_cffi on the category URL
Two URLs, two outcomes. The category URL
`/skelbimai/nekilnojamasis-turtas/namai-kotedzai-sodai/` (nationwide, no Kretinga filter reachable
without the JS city picker) gave plain HTTP 403 with a captcha wall, curl_cffi 200 and browser 200
(run `out/skelbiu-20261115-212524`). The keyword search `/paieska/namai-kretingoje/` (found via web
search; the city id for the `cities=` filter was not found) returned plain 200 with 86 links,
identical to the browser. It is a keyword search, so results include land and unrelated ads (page 1
shows 23 cards): #12 must filter on the detail page or card text. Treat plain as likely but fall back to
curl_cffi, since the same host blocked plain on the other path. Alternative keyword URLs seen:
`/paieska/namai-kretingos-raj/`, `/paieska/parduodamas-namas-kretingos-r/`.

### rasknt: plain, but unusable as a source (needs-login)
The index page (`/namai/kretinga/`) is plain-fetchable: 9 `article.listing` cards, each with a source
label ("Kampas"), place title, price, EUR/m2, area, rooms. Every link on a card (both the "view" and
"analysis" buttons) points to `system.rasknt.lt` (a login/register redirect), which is never requested.
So the card has no link to the original ad, and the project rule is that every listing keeps a
`source_url`. It is also an aggregator of other portals (the label shows where it came from). Result:
park as `needs-login` unless #13 finds the original ad URL elsewhere. No pagination links seen.

### capital: plain
District-wide houses page `/lt/nekilnojamas-turtas/pirkti/kretingos-r-sav/namai` returned 12
`a.realty-item` cards, all houses; the city page `.../kretingos-r-sav/kretinga/namai` returns 5.
No pagination or "load more" at this size. The starting URL
`/lt/nekilnojamas-turtas/kretinga` mixes flats and plots. Cottages are separate categories
(`pirkti/kotedzai`, `sodybos-/-vasarnamiai`).

### meguvosbustas: plain
`/paieska` lists every object type (houses `/parduodami-namai/<region>/...`, plots `/sklypai/...`,
flats `/parduodami-butai/...`) in the Kretinga and Klaipeda districts, 9 `div.listing-wrapper > a`
cards per page, pages at `/paieska/puslapis-N`. Filter houses by href prefix `/parduodami-namai/`.
robots.txt is 13 bytes (no rules).

### pamario-nt: plain (Crawl-delay 10)
robots.txt asks for a 10 s delay (30 bytes). `/lt/kretinga/namai---` is the site's own "Kretinga houses"
link, but on 2026-11-15 it redirected straight to the single house's detail page
(`/lt/nta/37229-namas-kretinga`), meaning it holds one house. Because of that, the card selector
`a[href*="/lt/nta/"]` (detail links look like `/lt/nta/<id>-<type>-<place>`) and the pagination of a
multi-house result are unverified. `/lt/kretinga/namai-kretingos-rajone` has no listings. The browser
ran document-only on this host (one request per fetch).

### ntseptynetas: plain, no listing page
robots.txt: `Crawl-delay: 10`, nothing disallowed. The WordPress site (Divi theme, WPL plugin loaded)
exposes only Paslaugos, Komanda, NT verte, Partneriai and Kontaktai; no for-sale listing page was
found: `/property-listing/`, `/wp-sitemap.xml` and `/sitemap_index.xml` are all 404 and the home page
links to no object. Nothing to scrape; recommend dropping it from the spider list in #14 unless a listing
URL turns up.

### alginosnt: plain
`/nekilnojamas-turtas/namas` is nationwide (15 pages). A text search works over GET:
`/search?itemType=namas&search=Kretinga` returned 4 houses (Kretingale in the Klaipeda district among
them, since it is a substring match). Cards are `div.item.desktop2` (a `div.item.mobile2` duplicate sits
next to each) and are **not links**: the target is in an `onclick="location='.../nekilnojamas-turtas/skelbimas/<id>'"`
on the image, title and button, so a spider has to read the onclick or build the URL from the
`ID: <n>` span. Pagination on the nationwide list is `?page=N`; not exercised on the search.

### kretingosskelbimai: plain
`/skelbimai/nekilnojamas-turtas/N.html`, pages 1 to 9, `div.sk-item` cards (about 25 per page) with
detail URLs `/skelbimas/<id>-<slug>.html`. It is a local classifieds board and the category mixes ad
types (page 1 had building materials), so the house-ad filter is needed.

**Spider built (#14, 2026-11-16).** The category has sub-categories (`/skelbimai/nekilnojamas-turtas/namai`,
`.../sodybos`, ...). The spider starts at `namai` (12 ads, one page, no pager) and `sodybos` instead of the
nine mixed pages, and still filters (the `namai` page held an energy-certificate ad, concrete work and a
"wanted" ad). The poster's phone, email and name sit in the description's signature and in `div.sk_contacts`;
the spider reads only that block's `Vietove` tag.

**Other agency spiders (#14), measured the same day.**
- meguvosbustas: 3 pages, 27 objects, 3 Kretinga houses on page 1. The firewall answers 403 to `%20` in the
  card hrefs (`/parduodami-namai/Kretingos r./...`) and 200 to `+`; the spider sends `+`.
- pamario-nt: the Kretinga houses URL still redirects to the one house. The multi-object list shape was
  taken from the Klaipeda houses page (`a.paieska_nt_inline`, "Rasti: N objektai"); no paging scheme seen.
- ntseptynetas: no spider. `/wp-json/wp/v2/types` lists only `post` and `page`; there is no listing page.
- alginosnt: `/search?itemType=namas&region=25` is the Kretingos r. filter (3 houses); the text search
  `search=Kretinga` also returns Kretingale (Klaipeda district). Pages are `&page=N`.

## Starting-table cells now resolved

| Site | Was | Is |
|---|---|---|
| aruodas | blocked, robots disallow | confirmed by the tool: robots disallows, not fetched |
| realu | URL unverified, plain | URL found; **playwright** (JS-rendered via a search POST) |
| domoplius | plain, embedded JSON | confirmed: plain, `data-page` JSON |
| alio | playwright, try curl_cffi | **plain** works |
| skelbiu | URL unknown, playwright | search URL found; plain works there, category URL needs curl_cffi |
| rasknt | plain, index only | confirmed, and cards have no original-ad link (system.rasknt.lt only) |
| capital | path unverified, plain | path found; plain |
| meguvosbustas | plain | confirmed |
| pamario-nt | plain, 10 s | confirmed; Kretinga page redirects to the single house |
| ntseptynetas | listing unverified, plain, 10 s | no listing page exists on the public site |
| alginosnt | plain | confirmed; cards use onclick, Kretinga via `search=` |
| kretingosskelbimai | plain, mixed ads | confirmed |

## Land plots (T14, 2026-11-21)

Scope: **land plots for sale in Kretinga district**, as a second registry target (`plot`) beside the
houses. Plots are scanned by default (`SCAN_PROPERTY_TYPES` default `["house", "plot"]`); setting it
to `house` switches them off. Covered: the six plain-HTTP sources with no mixed feed. Not covered:
aruodas (blocked), and alio, skelbiu and kretingosskelbimai, whose "is this a house ad?" screen is
house-specific.

Recon: plain `curl`, user agent `nt-personal-research/1.0`, robots.txt read first on every host, at
least 3 s between requests to a host (10 s on pamario-nt), at most 6 requests per host. No 403 on any
of them. After this run the owner ruled out further live requests, and any request at all to
capital.lt, whose robots.txt names Claude's crawlers (decision D6). So what is unverified below
stays unverified until a real scan shows it.

| Site | Plot start URL | Paging | Requests | Verified | Not verified |
|---|---|---|---|---|---|
| domoplius | `https://domoplius.lt/skelbimai/sklypai/kretinga` | `?page=N`, 20 a page (23 plots, 2 pages) | 3 | index JSON (same shape as houses); one plot page: `type: "sites"`, `details.landSizeA`, `details.purpose`, pin | page 2; the filled-in shape of `waterSupply`, `gas`, `sewerage` (all null on the page seen). Kretinga town only, like the houses URL |
| realu | `https://www.realu.lt/nekilnojamasis-turtas/pirkti/sklypas/kretingos-r-sav` | form field `page`, 31 a page (98 plots, 4 pages) | 5 | the form (`estate_type=site`), getEstates page 1, two plot pages: size in the "Plotas" row, a "Sklypo paskirtis" row (on one of them), map pin | pages 2-4; how often the purpose row is missing (then the title gives it, when it names one) |
| capital | `https://www.capital.lt/lt/nekilnojamas-turtas/pirkti/kretingos-r-sav/sklypai` | none: 14 plots on one page | 3 | the list (card slugs vary, one says "namai", so the page's "Tipas" decides); one plot page: "Tipas: Sklypas", "Paskirtis", size, `var point` pin | whether the pin is on the plot or on the town |
| meguvosbustas | `https://meguvosbustas.lt/paieska` (the mixed agency list; `/sklypai` is a 404) | `/paieska/puslapis-N` | 3 | one plot page: "Sklypo plotas", "Paskirtis", "Ypatybės"; the card shape is from the 2026-11-16 index fixture | today's index; the site has no pin |
| pamario-nt | `https://www.pamario-nt.lt/lt/kretinga/sklypai-` (the site's own Kretinga > Sklypai link) | unknown: the list was empty | 5 | the empty Kretinga list ("Rasti: 0"); the one-object redirect and the plot page shape from a Gargzdai plot: "Sklypo plotas", "Sklypo paskirtis", sold badge | any Kretinga plot; a list of several plots |
| alginosnt | `https://alginosnt.lt/search?itemType=sklypas&region=25` | `&page=N` from the pager (one plot, no pager) | 3 | the list and its one plot page: "Sklypo plotas", "Patalpų paskirtis" (the site's label, even on plots), "Ypatybės" naming utilities | a second page |

What a plot item carries (`spiders/listings/plots.py`): `property_type="plot"`, `listing_type="sale"`,
`plot_area_ares` (a, ha and m² converted), no living area, rooms or building fields. In `raw_data`:
`land_purpose` as the page states it, and `features` and `utilities` when the page has a structured
feature field (alginosnt, meguvosbustas, domoplius). Sold and reserved badges (pamario-nt
"Parduotas", capital, realu, skelbiu, domoplius) are handled for houses and plots alike, in
`realestate_spiders/availability.py` and `AvailabilityPipeline` (2026-11-21).

## vakarurenta (2026-12-04, proved by a real crawl on 2026-12-05)

Scope: houses and plots of the agency in Kretinga district. Plain HTTP, no wall (`pnpm inspect
vakarurenta`, then four more single requests: three ad pages and one list). The site is a Laravel app.
On 2026-12-05 eleven more single requests, 4 s apart: the district's empty cottages search, one
unfiltered list of each kind not seen yet and its first ad, to read the site's own headings. The
proving crawl (`bash scripts/wt.sh scrapers scrapy crawl vakarurenta -a max_pages=1`, then
`-a target=plot`; 3 requests each, a throwaway database) ended ok with a complete walk and stored
both district ads with street-level pins.

- **List and filter.** `https://vakarurenta.lt/nt` is a GET form. It filters only when `paieska=1` is
  sent; without it every ad of the agency comes back (about 25 Klaipeda ads a page). `savivaldybe_id=20`
  is Kretingos r. sav.; `objektas_tipas` is `butai`, `namai`, `kotedzai`, `sodybos`, `sodai`, `sklypai`,
  `namu_dalys`, `patalpos` or `bendrabuciai`. Kretingos r. sav. returned 2 ads in all (a sodyba and a
  plot).
- **One walk for both scans.** Both the house and the plot scan start at
  `?paieska=1&savivaldybe_id=20` and open every ad; the ad page's heading decides. A walk per kind
  (`objektas_tipas`) was built first and dropped: a kind with no ad in the district is an empty first
  page, an empty first page is never a complete walk, and a scan that is never complete never has its
  removed ads told.
- **Kinds** (the ad page's `h2 > span`, one ad of each read): `Namas`, `Sodyba`, `Kotedžas` (house
  scan), `Sklypas` (plot scan), `Butas`, `Patalpa`, `Bendrabutis` (skipped). The agency had no
  `sodai` and no `namu_dalys` ad anywhere, so `Sodas` and `Namo dalis` are expected headings, not
  seen. Any other heading is logged as an error (the run turns partial) and skipped.
- **Empty search.** No words for it: the heading `Paieškos rezultatai` over an empty
  `div.nt-items` (the district's cottages, 2026-12-05). The spider reads exactly that as "the site
  lists none" (`site_says_none`).
- **Cards.** `div.nt-items > div.nt-item`; the ad link is `div.list-photo a[href="/nt/id/<id>"]`
  (also `p.more a`). A card says nothing about the kind of object.
- **Pagination.** `?page=N` (the unfiltered list has 14 pages of 25). The pager is
  `div.pagination-wp ul.pagination` with the current page in `li.active`; it is **not drawn at all**
  when there is one page (the lists of 1, 2 and 14 cards have none), which the spider reads as "the
  whole list" only for a first page shorter than 25 cards. Page 2 of a filtered list was never
  requested, so what the site answers past the last page is unknown.
- **Ad page** `/nt/id/<id>`: the same card template with one card. `div.main-block > h2 > span` is the
  kind; `div.list-info > h3` the street; `div.list-info > p` rows are
  the description (the row with no `<strong>`; `<br>` line breaks) and `<strong>Label</strong>: value`
  facts: `Skelbimo ID`, `Vietovė`, `Kaina` ("€ 120000"), `Kambarių skaičius`, `Aukštų skaičius`,
  `Namo tipas`, `Bendras plotas` (m², no unit), `Sklypo plotas` ("247 a"), `Metai`, `Paskirtis` (plots),
  `Naujos statybos` (a flag row with no value). A row is absent when the ad has no value. Photos:
  `a.fancybox` hrefs (`/nuotraukos/dideles/...`), the first one twice.
- **Missing on the site.** No district on the ad page (the search was for it), no map pin or
  coordinates, no heating row seen, no structured utility list, no energy class, no sold or reserved
  badge (one ad opens its description with "REZERVUOJAMAS", the seller's text). The plot size row is a
  whole number of ares ("4 a" where the text says 4,31 aro, "11 a" for 11,12 a).
- **Contact data.** Every ad page has a broker box (`div.vadybininkas`: first name, phone) and the
  header and footer carry the agency's phone; the spider reads none of them. The description ends in the
  agency's standing text ("Profesionalios nekilnojamojo turto konsultacijos! ... Susisiekite ..."),
  cut line by line.

## kampas (2026-12-05, proved by a real crawl the same day)

Scope: houses, homesteads and plots for sale in Kretinga district on kampas.lt, a national portal
whose ads are posted on the site itself. Plain HTTP, server-rendered Nuxt, no wall. Six pages were
saved by the first builder (three lists, three ads); the proving crawls
(`bash scripts/wt.sh scrapers scrapy crawl kampas -a max_pages=1`, then `-a target=plot`; 23 and 19
requests, 3 s apart, a throwaway database) stored 21 houses and 18 plots with no error.

- **Lists.** `/namai-kretingoje` (30 houses), `/sodybos-kretingoje` (8 homesteads),
  `/sklypai-kretingoje` (76 plots), counted 2026-12-05. The district is in the address, so no
  filter is sent. A homestead is on the house list too; the house scan walks both lists and follows
  an ad once (26 cards on the two first pages, 21 ads).
- **Cards.** `div[data-testid="search-results-list"] div[data-testid="listing-card-<id>"]`, the ad
  link `a[href="/skelbimai/<slug>-<id>"]`; 18 a page.
- **Pagination.** `?page=N`. A page says where it is twice: `[data-testid="search-results-count"]`
  ("Rodoma: 19 - 30 iš 30 rezultatų") and a page line ("2 psl. iš 2"). The walk ends only when both
  agree and the page line names the page that was asked for. A one-page list has both lines and no
  pager. What the site answers past the last page was not requested.
- **Similar ads.** Under a last page's results the site adds "Panašūs skelbimai" in a second
  `search-results-list`: other ads, never followed.
- **Empty list.** Never seen, so nothing is claimed for it (`site_says_none` is the default); a
  list that turns empty will read as an empty walk, not a complete one.
- **Ad page.** Heading "<kind> pardavimui, <district>, <place>, <street> id:<id> ...". Kinds stored
  by the crawl: `Namas`, `Sodyba`, `Kotedžas`, `Sodo Namas`, `Namo Dalis` (house scan), `Sklypas`
  (plot scan). `Butas`, `Patalpa`, `Garažas` are the expected words of the kinds that are skipped,
  not seen on a page; any other kind is logged as an error and skipped. Facts are
  `Label: <strong>value</strong>` rows under "Objekto informacija": `Plotas m²`, `Kambariai`,
  `Aukštų skaičius`, `Statybų metai`, `Konstrukcija` (Plytinis, Mūrinis, Medinis, Rąstinis),
  `Šildymas`, `Įrengimas`, `Energetinė Klasė` (1 house of 21), `Sklypo plotas (a)` or
  `Sklypo plotas (ha)`, and on plots `Plotas a` or `Plotas ha`, `Paskirtis`, `€/a`, `€/ha`. The
  decimal mark is a dot. The price is `meta[itemprop="price"]`.
- **Not stated.** A row the seller left out reads "nenurodyta" or "nenustatyta" (12 of 18 plots
  had no purpose, 9 of 21 houses no structure, 8 no heating); an ad with no text reads
  "Nėra aprašymo". None of those is stored.
- **Data block.** `script#__NUXT_DATA__`: a flat array in which an object's values are indexes
  into the same array. It gives the map pin (`details.coordinates`), `dealStatus` ("active" on
  every ad of the crawl; "reserved" and "sold" are the expected other values, not seen) and the
  feature names (`taxonomyTerms` with `taxonomySlug` "features"). Every stored ad got a pin inside
  Lithuania; several ads of one village share one pin, so a pin is the street's or the village's,
  not the house's.
- **Photos.** The `photo` list of the page's `ld+json` (3 to 40 an ad on the crawl); nothing else
  of that block is read.
- **Contact data.** The broker card (`[data-testid="classified-broker-card"]`) and the `ld+json`
  seller carry a name, a phone and an e-mail. Neither is read; no stored description or
  `raw_data` of the crawl held a phone, an e-mail or "tel.".
- **Odd values kept as the site gives them.** One house states a plot of 0.17 a (most likely
  hectares typed into the ares field); it is stored as stated.
- **Not proven.** Page 2 and later of any list on a real crawl (the saved page 2 is tested); the
  "reserved" and "sold" values; an empty list; what the list shows for an ad in another district
  (the ad page's heading must name Kretingos r. sav. itself; any other first part, also a city
  municipality written with no "sav." such as "Palanga", is skipped and counted).

## avitera (2026-12-05, proved by a real crawl on 2026-12-05)

Scope: houses and plots of a Klaipeda-area agency (Klaipeda, Klaipeda district, Palanga, Gargzdai,
Kretinga, Silute, Rietavas), of which a few are in Kretinga district. Plain HTTP, no wall, a PHP CMS
with PHPSESSID cookies (the same URL shape, `/lt/nta/<id>-<slug>`, and fact labels as pamario-nt, but a
different template). 15 single requests by hand, 3 s or more apart, a normal browser user agent: the
plot list (pages 1 and 2), the houses list, the gardens list, four sub-lists, one POST of the search
form with its follow-up GET, five ad pages. The proving crawls then sent 9 (houses) and 41 (plots,
`max_pages=1`) requests.

- **Lists** (all sale): `/lt/sklypai-zeme/psl=1` (75 plots: 40 on page 1, 35 on page 2),
  `/lt/namai_klaipedoje` (7 houses), `/lt/sodai-sodybos` (none: `Objektų nerasta`). The sub-lists
  `namai_klaipedoje/namai-kretingoje`, `/kotedzai`, `/namo-dalys` and `sodai-sodybos/sodybos` were all
  empty; the parent list holds every house, so the spider walks the parents only.
- **No district filter in a URL.** The search form (`Savivaldybė`, Kretingos r. sav. = 127) is a POST
  to the same path. Its answer is one page of three groups (Butai, Namai, Žemės sklypai), no pager,
  and the next GET of a list is unfiltered again (40 cards), so no page link keeps it. It also did
  not agree with the ads' own district: of its 8 results one was a house in Silute district and the
  plot in Saipiai was in Klaipedos r. sav. on its page.
- **Cards name no district.** `div.div_btn2_container > a.div_btn2` (href `/lt/nta/<id>-<slug>`):
  an image, `Sklypas <street>`, `Kaina: 120 000 €` and the first 75 characters of the text. So every
  card is opened, and the ad page's `Savivaldybė` row decides (`Kretingos r. sav.`); on the first 40
  plots 2 were Kretinga, on the 7 houses none (Klaipeda town and district, Silute, Palanga).
- **Pagination.** The page number is a path part: `/lt/sklypai-zeme/psl=2`. The pager
  `div.psltbldvi1` holds `a.psl_numeris` (the others) and `a.psl_numeris_active` (this page), and is
  not drawn for one page (the 7-card houses list, the empty lists). Page 2 is the last: its pager
  has no later page. What the site answers past the last page was not requested.
- **Empty list.** `<p>Objektų nerasta</p>` in `div.div_table1rink2`, no card (`site_says_none`).
- **Ad page** `div.firsttbldiv1`: table 1 is the heading (`h3`: `Sklypas pardavimui`, `Namas
  pardavimui`; no other read) and the facts, the label in `span.text5` and the value in `strong`:
  `Skelbimo ID` (the agency's own, not the URL's), `Savivaldybė`, `Adresas` ("Kiauleikiai, Lazdynų g.":
  place first, the street may be missing), `Plotas` (house, "92 m²"), `Sklypo plotas` ("88.56 a.",
  "9.7 a."), `Sklypo paskirtis` (plot: "Kita", "Namo statybai"), `Komunikacijos` (plot: "Yra" or
  "Nėra", a yes/no), `Kambarių skaičius`, `Aukštų` (no colon), `Pastatymo metai`, `Namo tipas`,
  `Šildymas`, `Būklė`, `Kaina` ("120000 €" in `strong`, "1355.01 €/a." beside it). Numbers use the
  dot as decimal mark. Further tables: an optional one-line note ("Nauja statyba", "Geras
  privažiavimas, yra elektra, ..."), the description (`<br>` breaks) and the broker's table (name,
  two phones, e-mail with a `mailto:` link), which the spider never reads. Photos:
  `a.skelbimas_photo` hrefs relative to `<base href="https://www.avitera.lt/">`, full size.
- **Missing on the site.** No map pin or coordinates, no sold or reserved badge on any of the 75
  list cards or 5 ad pages (an ad's own text may say "parduoti" of other plots), no energy class.
  The agency keeps plots of several districts online under one list.
- **Contact data.** Each ad page has the broker table and a phone number may stand in the
  description ("Daugiau informacijos tel.+370 ..."): cut by `clean_lines`.
- **Cost.** About 85 requests a scan (2 plot list pages, 1 houses, 1 gardens, one per ad), 3 s
  apart: about 4.5 minutes.

## ntkomanda (2026-12-05)

Scope: houses and plots of a Klaipeda-region agency in Kretinga district. Plain HTTP, no wall: 8
single requests, 3 s apart or more, a browser User-Agent (the home page, the three list pages,
three ad pages and robots.txt, which allows everything but `/valdymas/`). The site is a Next.js app
on Vercel; the lead's search had found that its list "filters in the browser", and it does: there
is no district parameter and no JSON endpoint, the data is in the page.

- **Where the data is.** Every list page (`/paieska` flats, `/paieska/namai-kotedzai`,
  `/paieska/sklypai`) is about 3 MB. Its HTML holds the first 20 cards of the tab; its Next.js
  payload (`self.__next_f.push([1,"..."])` chunks, joined and decoded as JS strings) holds a client
  component with `{"listings":[...],"searchData":{...},"initialTab":"namai"}`: **every ad of the
  agency, all three kinds**, 357 on 2026-12-05 (283 flats, 63 houses, 11 plots), the same on all
  three pages. Each entry has `id`, `slug`, `title`, `type` (`butai`, `namai`, `sklypai`), `city`,
  `place`, `district`, `street`, `price`, `area`, `areaLand` (ares), `rooms`, `floorCount`, `year`,
  `status` (null, `rezervuotas`, `parduotas`), `lat`/`lng` (null on some), `description` (HTML),
  `photos` and the broker's name, phone and e-mail (never read).
- **Count.** The tab prints "63 skelbimai" twice (a `span` in the toolbar and a `p` over the
  cards): the number of its ads, sold ones included; 63 houses, 11 plots and 283 flats equal the
  payload's counts. The default `/paieska` tab is the flats.
- **District.** `city` is the municipality the site files the ad under: `Kretingos raj. sav.`
  (villages, id 7) or `Kretingos m. sav.` (the town, id 3); the other values are `Klaipėdos m. sav.`,
  `Klaipėdos raj. sav.`, `Palangos m. sav.`, `Šilutės m.`. Counts on 2026-12-05: **houses in
  Kretingos raj. sav.: 1** (id 100091, Darbėnai, 139.8 m², 39 a, 89 900 €, status `rezervuotas`),
  houses in Kretingos m. sav.: 0, **plots in either: 0** (the 11 plots are 10 in Palanga and 1 in
  Klaipeda), one flat in Kretingos m. sav. (id 1227, out of scope). Two Klaipeda flats carry
  `place` "Kretingos m." with `city` "Klaipėdos m. sav." (their street is in Klaipeda): the spider
  goes by `city`, which is also what the ad page prints first.
- **Ad pages** `/nt/namai-kotedzai/<slug>` and `/nt/sklypai/<slug>`: server-rendered. Breadcrumb
  `nav[aria-label="Naršymo kelias"]`, second link is the kind (`Namai ir sodybos`, `Sklypai`; the
  flats' was not read). `span` "Objekto ID: N"; `h1` the title; the next `p` the address line
  ("Kretingos raj. sav., Darbėnai"; a Palanga one "Palangos m. sav., Nemirseta, Gilių g.,"); fact
  boxes are `div`s of two `div`s, value then label (`Kambariai`, `Plotas` in m² with a dot, `Sklypas`
  in ares, `Statybos metai`, `Šildymas`, `Namo tipas` = `Gyvenamieji namai` / `Kotedžai / blokuoti
  namai` / `Namai soduose`, `Būklė`; plots: `Sklypas`, `Paskirtis`); the description is the `div`
  after the `h2` "Aprašymas"; the price the `p` after "Kaina" in the `aside`. Photos: `div[role=group]`
  images, each a `/_next/image?url=<supabase URL>` link (the first photo several times); the
  "Panašūs objektai" strip lower down has other ads' photos. A sold or reserved ad wears a badge
  span ("Parduotas", "Rezervuotas") in the gallery.
- **Not on the page.** A map pin (the payload has one on some ads, not on the district's house),
  floors (payload `floorCount`), a district, an energy class, a structured utility list.
- **Contact data.** The header and footer carry the agency's phone and e-mail, the broker's box a
  name, phone and photo, the payload the broker's e-mail; the spider reads none of them. The
  description ends in standing sentences ("PIRKĖJAMS NT ... PASLAUGOS NEMOKAMOS", "Sudomino
  objektas? Skambinkite ...", "Padėsime sutvarkyti ..."), cut line by line.
- **Rentals.** Only sales were seen on the house and plot tabs; a rental on the house tab would be
  stored as a sale (nothing on a card or ad page marks sale or rent).

## ortusnt (2026-12-05, proved by a real crawl the same day)

Scope: houses and plots of the agency in Kretinga district. Plain HTTP, no wall. The site is
WordPress with the Houzez theme (`ortusnt.lt` redirects to `www.ortusnt.lt`). 13 single requests
(plus that redirect hop), 3 s or more apart, a browser User-Agent with `curl`: the home page,
`/objektai/`, the WordPress REST route for ads (404: not exposed), three place lists
(`kretingos-m`, `kretingos-r`, `lazdininku-k`), four ad pages, two more lists to see the pager
(Klaipėdos r. pages 1 and 3) and Šilutė's list of one ad; then 8 more in the two proving crawls.

- **What is in Kretinga district today: 2 ads, both plots, no house.** The site lists 49 ads in all
  (`/objektai/`, one page, "49 Rasti objektai"; many are marked sold; most are in Klaipėda,
  Klaipėdos r., Palanga, Šventoji and Skuodas). Its place tags ("state": `/state/<slug>/`) for
  Kretinga are `kretingos-m` (1 ad: a 6 a plot in the SB "Žemaitija" garden society, marked
  PARDUOTAS) and `kretingos-r` (1 ad, which is also the whole of its child place `lazdininku-k`: a
  153 a agricultural plot in Lazdininkai, no status label, 24 500 €). The place list of the search
  form holds no other place of Kretinga district. 9 of the 49 cards on `/objektai/` have an empty
  address (their titles name Klaipėdos r., Slengiai, Purmaliai and the like); none was opened, so an
  ad of Kretinga district that the agency left out of these two places would not be seen.
- **No district filter.** The search form on `/objektai/` (a Houzez half-map page filled by AJAX)
  has a type select and a place select (`states[]`), whose places include Kretingos m., Kretingos r.
  and Lazdininkų k. The plain place lists (`/state/<slug>/`) are server-rendered, so the spider walks
  `kretingos-m` and `kretingos-r`. A parent place's list holds its children's ads (`kretingos-r`
  shows the Lazdininkai ad, and so does `lazdininku-k`).
- **Cards** (`div.listing-view div.item-listing-wrap`): ad link `h2.item-title a`, address
  `address.item-address` (Nominatim's "..., Kretingos rajono savivaldybė, ...", or empty), status
  labels (`a.label-status`: "Parduodama", "Naujas skelbimas", "Naujos statybos", "REZERVUOTAS",
  "PARDUOTAS"), price. A card says nothing reliable about the kind of object.
- **Pagination.** 10 cards a page; later pages are a path, `/state/<slug>/page/N/` (page 1 is the
  bare list). The pager (`ul.pagination`, current `li.page-item.active a`, an `a.page-link` for every
  other page and the arrows) is **not drawn** when there is one page (the lists of 1 ad have none).
  Every list also shows its count in `div.listing-tabs`: "1 Objektas", "22 Objektai" (Klaipėdos r.:
  pages of 10, 10 and 2). The last page's pager has no "Next" arrow. What the site answers for a
  place with no ad was not seen (every place requested had one), so "the site lists none" is unknown
  and an empty first page is an empty walk, never a complete one.
- **Ad page** `/property/<slug>/`: `div.property-title-price-wrap h1` (title), `li.item-price`;
  `div.detail-wrap li` rows `<strong>Label:</strong> <span>value</span>`: `Kaina` ("24,500€"),
  `Objekto plotas` ("83.69 m2", building), `Sklypo plotas` ("153 a", "6a", "5.81 a"), `Miegamasis`
  (bedrooms), `Kambariai`, `Vonios kambarys`, `Statybos metai`, `Objekto tipas` (`Sklypai`, `Namai`,
  `Sodybos` seen; the form also offers `Butai`, `Namo dalis`, `Patalpos`), `Objekto būklė` (status:
  "Naujas skelbimas, Parduodama", "PARDUOTAS"). A row is absent when the ad has no value. The
  description is `#property-description-wrap` (`<p>`, `<br>`, `<ul>`); some end with a "Dėl
  išsamesnės informacijos ... susisiekite:" paragraph holding a name and a phone, and the agency's
  "Planuojate parduoti, pirkti ar išnuomoti ..." pitch. Address:
  `div.page-title-wrap address.item-address`, and `li.detail-state` ("Lazdininkų k., Kretingos r.",
  "Decekliai", "Žiaukų k., Klaipėdos r."). Map pin: the script's `houzez_single_property_map`
  (`property_id`, `lat`, `lng`, as strings). Photos: `#lightbox-slider-js img` (2 on the Lazdininkai
  ad). **Below the ad are cards of other ads with their own status labels**; the spider reads only
  `div.property-labels-wrap` and the status row.
- **Sold and reserved.** A sold ad has "PARDUOTAS" in the header label and the status row; the site
  keeps it online. The spider passes both as `_status_marks`, and a sold ad is dropped by
  AvailabilityPipeline (proved in the plot crawl: the Kretinga town plot was "Sold on the portal").
  "REZERVUOTAS" is the site's reserved word, seen on cards and not on a Kretinga ad page.
- **Numbers.** The price writes a comma for thousands ("24,500€", "118,000€"), areas a dot for
  decimals ("83.69 m2", "5.81 a"); the descriptions write decimals with a comma. So the spider's
  DECIMAL_MARK is a dot and only the structured rows are read.
- **Rentals (audit fix, 2026-12-05).** The agency also rents out ("parduoti, pirkti ar išnuomoti")
  and the Houzez theme has a rent status. No rental ad was seen, so its wording is unknown: the
  spider skips a page when a word of its status row or of a header label starts with "nuom"
  ("Nuomojama", "Nuomai", any case) and counts it in `nt/details_skipped`. "Išnuomota" (let) stays
  a sold mark. The tests prove it on a for-sale page edited by hand (they say so).
- **An empty place list, still unseen (audit fix, 2026-12-05).** When the agency removes the sold
  `kretingos-m` ad that walk comes back empty, and `site_says_none` stays False. The place list of
  the search form has about 40 places (Girgantiškės k., Skuodas, Šilutės r. and so on), but none of
  the saved pages shows which one holds no ad: a place's tag is the agency's own and an ad's
  address does not tell it (the footer's list of five places leaves out two places that hold an ad).
  So no empty list was requested, and no code reads one. Probe when a place list is known to be
  empty (for instance `kretingos-m` itself after the sold ad goes).
- **District match.** `in_scan_area` takes the word "Kretingos" at the start of the district
  ("Kretingos rajono", "Kretingos r."); "Kretingalės" (a village of Klaipėdos r.) is another district.
- **The type row and the title can disagree.** One Klaipėdos r. ad is titled "Parduodamas žemės ūkio
  paskirties sklypas ..." and typed `Sodybos` (it has rooms, a build year and 42 m² of building). The
  spider goes by the type row, the site's own structured word.
- **Contact data.** Every ad has an agent box (`div.agent-details`: name, phone, social links), the
  header and footer carry the agency's phone and e-mail, and some descriptions end with a name and a
  phone or a "call ..." line. The spider reads none of the boxes; the description goes through
  `clean_lines`.

## duprocentai (2026-12-05, not yet proved by a crawl of the real database)

`duprocentai.lt`, "Du procentai 2%", a low-commission agency in Šiauliai with ads from all over
Lithuania (251 on the whole site). WordPress with the Essential Real Estate plugin and Elementor,
plain HTML, no login, no block seen: 10 requests with a browser User-Agent, 3 s apart, all answered
with a page (the first one with HTTP 200 and `server: cloudflare`; the saved pages are outside the repo, the fixtures are trimmed copies).

- **List** `https://duprocentai.lt/skelbimai/`, 21 cards a page. The search form is a GET form whose
  fields are the query: `state` (the "Savivaldybė" slug; `kretingos-raj` is Kretingos r. sav.),
  `city` (the "Gyvenvietė" slug), `type` (the "Objekto tipas" slug), area, price and room bounds.
  `?state=kretingos-raj` is the district list: heading "NT skelbimai (1)", one card (a homestead in
  Laukžemės k.). `?city=kretinga`, `?city=salantai`, `?city=darbenai` and `?city=kartena` each say
  "(0)" (some of those slugs may not exist).
- **Result count.** The heading carries it: `div.ere-archive-property h2 sub` = "(1)", "(251)"
  unfiltered, "(49)" for `?type=sklypas`. The spider compares it with the cards the walk has seen.
- **Empty search.** "(0)" and `div.item-not-found`: "Pagal nurodytus paieškos kriterijus nerastas
  nei vienas skelbimas. Pabandykite patikslinti paieškos kriterijus." (`?city=kretinga`), read as
  "the site lists none" (`site_says_none`).
- **Pager** `div.paging-navigation > div.pag-div`: the current page is
  `span.page-numbers.current`, the other numbers `a.page-numbers`, the arrows `a.prev` and
  `a.next`. Pages are a path segment, the filter stays in the query:
  `/skelbimai/page/2/?type=sklypas`. Page 1 of a list of 3 pages shows "1 2 3 next"; page 3 (the
  last, 7 of 49 cards) shows "prev 1 2 3" and no next; the unfiltered list shows "1 2 ... 12
  next". **No pager is drawn for a single page** (the district's one-card list has none). Past the
  last page was never requested.
- **Ad page** `/skelbimas/<slug>/` (the card links are slugs; one list link was `/skelbimas/32408/`).
  Elementor template; `div.elementor-location-single` carries the site's taxonomies as classes:
  `property-type-<slug>` (several per ad), `property-state-<slug>`, `property-city-<slug>`,
  `property-label-<slug>`, `property-feature-<slug>`. Title `.post-title h1`; "Skelbimo Nr. 32051";
  price `div.sale-price` ("468000 €", digits only); location chip `div.skelbimai-links` (the
  settlement, "Laukžemės k."); facts as label (`p`) and value (`span.elementor-post-info__item`)
  rows in `div.info-post-container` and `div.post-info-container-right`, drawn twice (desktop and
  mobile) with different rows filled: `Plotas` ("135 m²"), `Kambariai`/`Kambarių sk.`,
  `Statybos metai`, `Sklypo plotas` ("100 a", "14.34 a": **a full stop is the decimal mark**),
  `Aukštų sk.` / `Aukštas` (no value on either page), `Pastato tipas` (the type terms),
  `Namo tipas` (a house's material "Medinis"; a plot's land purpose "Žemės ūkio", from the
  `property-label` taxonomy), `Šildymas`, `Vanduo`, `Įrengimas` (empty on both pages), and the
  "Ypatybės" feature terms (`div.remove-commas`). The map link
  `https://maps.google.com/maps?q=Ilgoji g. 5, Laukžemės k.` is the street and place (the plot has
  none); the map embed's `q` is a Sydney default on both pages (no pin). Photos: `div.swiper-skelb
  a.swiper-slide` hrefs (full size; the thumbnail strip repeats them without links).
- **Kinds.** The type terms of the search form: Butai nuomai, Butai pardavimui, Butai trumpalaikė
  nuoma, Garažai nuomai, Garažai pardavimui, Geoterminis šildymas (a feature, not a kind), Namai
  nuomai, Namai pardavimui, Namo dalis, Namo projektas, Patalpos, Patalpos nuomai, Sklypas, Sodo namas,
  Sodyba, Sublokuotas namas. An ad carries one or more: the homestead has "Geoterminis šildymas,
  Namai pardavimui, Sodyba"; plots carry "Sklypas"; one multi-ad (32408) carries "Butai pardavimui",
  "Patalpos" and "Sklypas". Only Sodyba, Namai pardavimui and Sklypas were read on ad pages; the
  form's own labels settle the rest (saved as `duprocentai_search_form_types.html`): the option
  `namas-gyvenamasis` is labelled "Namai nuomai", so it is rent like the other `*nuoma*` options;
  spider takes the rest of the form's words by what they say, and logs an error (the run turns
  partial) for a term it does not know, an ad with no kind term, and an ad with terms of two kinds.
  "Namo projektas" is left out on purpose (a house design, not a house).
- **Missing state.** 13 of the 49 cards on three list pages carry no `property-state-*` class (8 of
  21 on page 1 of the whole list, 3 of 21 and 2 of 7 on the plot list); 6 of them carry no city
  either. An ad filed without a state is not found by `?state=`. The one plot ad read (34002, in
  Kelmė district) has neither state nor city. Whether any Kretinga ad is among them was not measured:
  that needs the whole list (12 pages) and an ad page for every card with no state.
- **Not on the site, as far as the pages read.** No sold or reserved badge (none on 3 list pages and
  2 ad pages); no energy class; no cadastral number as a field; no district in words on the ad page.
- **Contact data.** The ad page has the broker's box (`div[data-elementor-type="loop-item"]`
  after the content: name, photo, phone, e-mail), the site header and footer carry the
  agency's phone and e-mail, and the description ends in the broker's signature (name, job title,
  an office address, "Mob.", a Cloudflare-protected e-mail link). The spider reads none of them: a
  paragraph with a mail or phone link goes whole, `clean_lines` cuts the rest, and the lines that
  name the agency ("NT agentūra "DU PROCENTAI" 2% siūlo!") go.

## arasnt (2026-12-05, proved by a real crawl on 2026-12-05)

Scope: plots and houses of the agency in Kretinga district. Plain HTTP, no wall, no login (13 single
requests, at least 3 s apart, a normal browser User-Agent with `curl`: the district page, the plots
category, the whole list, 7 ad pages, 2 location pages and `/page/2/` of the whole list). The site is
a WordPress listing theme (HomeRadar) behind LiteSpeed; it has a WP JSON API (`/wp-json/`) which was
not needed. The proving crawl (`bash scripts/wt.sh scrapers scrapy crawl arasnt -a max_pages=1`, then
`-a target=plot`; 5 requests each, a throwaway database) ended ok with a complete walk (`nt/walks_ended`
1); the house crawl stored nothing (the district has no house), the plot crawl stored 3 plots.

- **Every ad of the agency is one list** (`https://arasnt.lt/listings/skelbimai/`): 17 ads on
  2026-12-05, all on one page, of every kind and place (Klaipėda, Palanga, Giruliai, Liepāja,
  Kretinga district). Categories (`/listing_cat/<slug>/`): Butai, Komercinės patalpos, Kotedžas,
  Namai, Sklypai, Sodybos; only Sklypai (6), Komercinės patalpos (2), Kotedžas (1) and Butai (8) have ads
  today. Kretinga district: 3 plots and 1 commercial building; no house, cottage or homestead.
- **District filter is not used.** `/listing_location/kretingos-r/` is a hand-tagged taxonomy: it
  listed the 4 ads above and nothing else, but `/listing_location/02-vydmantai/` held 2 ads (the
  commercial one and "sklypas prie Vydmantų karjero", which is under no other term), and
  `/listing_location/03-kretinga/` held none although a plot in Kretinga town is under Kretingos r.
  So the spider walks the whole list and reads each card's own address.
- **Cards.** `#listing-items div.listing-item[data-postid][data-lmap]`; `data-lmap` is url-encoded
  JSON (`url`, `cat`, `title`, `ID`, `price`, `thumbnail`, `latitude`, `longitude`, `address`, and
  `lstatus` on the one card that has a status label). The address is
  `Pamario g., Kretinga 97179, Kretingos rajono savivaldybė, Lietuva` for Kretinga district ads,
  `Vytauto g. 184, Palanga 00151, Lietuva` or `... Palangos miesto savivaldybė ...` elsewhere, and
  empty for the Vydmantai quarry plot, which is seen and not followed (no address and no pin on
  the card or the page: left out on purpose, never guessed into the district). A card whose
  address names no municipality and is not the district (`Vytauto g. 184, Palanga 00151,
  Lietuva`, a county only) is not followed and logs a warning; the district is also read from
  `Kretingos r.`, `Kretingos raj.`, `Kretingos m.` and `Kretinga <postcode>`, never from a street
  named after the town (`Kretingos g. 52, Palanga 00151`). The visible card address is short (`Pamario g., Kretinga
  97179`) and names no district. The link is `h3.title-sin_item a`.
- **Result count and pager.** `div.lresults-data` (display:none) holds the list's count: 17 for the
  whole list, 4 for the district, 0 for an empty location. `div.listings-pagination-wrap` is empty on
  every saved page. `/listings/skelbimai/page/2/` answered 200 with the same 17 cards again, so the
  page scheme past the first page is unknown (the walk ends "failed" at such a repeat and is never
  complete). An empty location: `div.no-results-search` ("Nėra skelbimų") and a count of 0.
  The walk ends when the cards seen equal `div.lresults-data`; on every saved list that number
  equals the cards of that one page, so when the list first passes about 20 ads someone checks
  that the number is still the whole list's total and not one page's count.
- **Ad page.** `a.cat-opt` links over the heading: `a.cat-opt.status-opt` is the status ("Pardavimas"
  on one old flat; the four Kretinga ads have none) and the other one the category. `h1.lhead-title`;
  address row `div.lhead-top-left` (the Google-maps link is the address; on some ads the broker's
  `tel:` and `mailto:` links are in the same row, on one ad the phone alone); price
  `.list-single-header-price` ("99 800 €"); `div.cus-field-item` rows under "Ypatybės" (only
  "Paskirtis" on plots: "Žemės ūkio", "Namų valda"); description `.ldesc-block` with `<br>` lines;
  gallery `.lphotos-block a.gal-link` (full size); map `div.singleMap[data-lat][data-lng][data-loc]`
  (missing when the ad has no address); the ad's id in `span.breadcrumb-current` (class
  `breadcrumb-item-<id>`) and the form's `listing_id`.
- **Sizes.** The theme's facts block (`.lfact-title` / `.lfact-num`) is read first: "Plotas 217 arų",
  "Elektra Nėra", "Paskirtis", "Geodeziniai matavimai" on a plot, and on a flat "Plotas (m²) 244",
  "Kambarių skaičius 4", "Statybos metai 2002", "Šildymas Dujinis", "Namo tipas Mūrinis"; not every ad
  has it. A line of the text is the fallback ("Sklypo plotas – 49,30 aro.", "Plotas – 2,17 ha"); an
  ad that gives neither (several plots in one ad) has no size. A house line seen once: "Plotas: 125
  kv. m", "Aukštų skaičius: 1". On a house "Plotas" is the living area only when it is in m²; an ha or
  a ares value is the plot. Decimal mark: comma.
- **Contact data.** The address row, a `contats-list` box and the header carry the broker's phone and
  e-mail; the spider reads only the maps link of the address row and the description (through
  `clean_lines`); the agency's closing lines ("Svarstome visus protingus pasiūlymus!", "Patikėkite
  būsto pardavimą mums!", "Rasime geriausią sprendimą Jums!", "Daugiau NT skelbimų rasite:
  arasnt.lt") are cut. One description holds a "Tel.:+370 ...(WhatsApp)" line (the flat in Klaipėda).
- **Not seen:** a sold, reserved or rental ad (the filter's statuses are Nuoma, Pardavimas, Parduota,
  Trumpalaikė nuoma; only Pardavimas was on a page), a "Namai" or "Sodybos" ad, any page past the
  first of the list, a plot with a structured utility list.

## eaukcionai (2026-12-05)

Scope: announced and running auctions of houses and plots in Kretingos r. sav. on the state's
electronic auction portal (eaukcionai.lt, `/evs/pages/...`, Registrų centras; bailiffs, insolvency
administrators, Turto bankas, state land, municipal property). Plain server-rendered HTML, no wall, no
cookie needed (a JSESSIONID is set and not required). A government site: nine single requests, 5 s or
more apart, a browser user agent, only public `auctions.do` and `auction.do` pages. Not used: the
`/evap-image/` photos, the `api/public/...` scripts the page loads, anything of Turto bankas' own
site.

- **List.** `auctions.do` is a GET form. Real estate is `estateType=1` ("Nekilnojamas turtas": its
  subtypes are Sklypai, Pastatai, Patalpos/Butai, Kiti statiniai); vehicles are 2, movables 3.
  `municipality=127` is Kretingos r. sav. `stateType` is `ATSAUKTOS`, `BAIGTOS`, `IVYKUSIOS`,
  `NEIVYKUSIOS`, `PASKELBTOS`, `VYKSTANCIOS` or the combined `PASKELBTA-IR-VYKSTA` ("Paskelbta ir
  Vyksta"), which the spider uses. `listType=1`. **`page` counts from 0.**
- **Counts on 2026-12-05.** Kretingos r. sav., real estate, announced and running: 1 lot (a 1/6 share
  of a plot in Gintarai, a bailiff's second auction, running, start price 323 Eur, ends 2026-12-21).
  Announced only (`PASKELBTOS`): none. Finished (`IVYKUSIOS`): 8 lots since September (flats and
  premises, an administrative building with land, plots, a residential house), all of the three
  organiser kinds. The whole country, announced and running: 936 lots, 47 pages.
- **Cards.** `ul.bid_list > li`: `a.foto` (an `img` whose `alt` is the first object's subtype, or, with
  no photo, a CSS class instead), `h2.no a` = `/evs/pages/auction.do?id=<id>&number=<number>` with the
  lot number as its text ("Nr. 910702"), state label `div.label-primary` ("Vykstančios", "Įvykusios",
  "Įvykęs") and the kind-of-organiser label `div.label-default` ("Antstolių varžytynės", "Turto banko
  aukcionai", "Kiti aukcionai"), start / end / time left, start price and last bid, and a list of the
  objects sold ("Žemės sklypas 1/6 dalis, 102 a. (1,02 ha.)" with its address). A card's `alt` is
  not the kind of the lot: lots whose alt is "Sklypai" also list a residential house and farm
  buildings.
- **Pagination.** 20 lots a page. `nav > ul.pagination` is drawn only when there is more than one page
  (the saved lists of 1 and 8 cards have none). It appears above and below the list; links are
  `href="#"` with `data-page` (0-based), the current page is `li.active`, the next arrow
  (`aria-label="Kitas puslapis"`) is `li.disabled` on the last page (page 46: 16 lots). The page's own
  result count is not shown.
- **Empty list.** `div.msg.error` "Pagal nurodytus kriterijus rezultatų nerasta." inside the form, no
  `ul.bid_list` (read from `stateType=PASKELBTOS`, 2026-12-05).
- **The list shows its own filters.** Every list page holds the search form with the selects
  `estateType`, `stateType` and `municipality`, the option asked for marked `selected="selected"`
  (a list with no municipality has none selected). The spider reads them back and fails the walk when
  they are not the start URL's, or when a page that links a later page holds other than 20 cards.
  The five saved lists keep these three selects as the site drew them.
- **Shares and sizes.** A lot that sells a share lists "Parduodama turto dalis" ("1/6"), the whole
  property's "Bendras turto plotas" (102 a.) and "Parduodamo turto dalies plotas" (17 a.): the start
  price is the share's, so the item's size is the third row. It is on every saved object that has a
  size (the yard structures of the Turto bankas lot have none).
- **Lot page** `auction.do?id=<id>&number=<number>`. `main > h2` "Nr. <number>"; `div.load_block
  ul.list` rows: "Tipas" (Pirmosios, Antrosios, Pirminis kiti aukcionai), "Būsena" (state label and
  organiser-kind label), "Pagrindas" (the first auction, on a repeat), "Pradžios data", "Pabaigos data"
  ("2026-12-21 12:26:59", no zone stated; the running page can extend it after a bid), "Dalyvio
  mokestis", "Pradinė pardavimo kaina" ("323 Eur", "157 312 Eur"). Turto bankas and "Kiti aukcionai"
  lots add registration dates, the guarantee, a bid step and, under `ul.additional_info`, "Apie
  objektą" (the lot's own text), "Sutarčių projektai", "Atsiskaitymo sąlygos". One `div.product_desc`
  per object sold: `h2` "Parduodamas turtas: <name>" and rows "Parduodama turto dalis" ("1/6", "1/1"),
  "Bendras turto plotas" ("102 a. (1,02 ha.)", "68,35 kv. m"), "Parduodamo turto dalies plotas",
  "Turto potipis", "Aprašymas" (HTML, may be empty), "Savininkai", "Unikalus Nr.", "Kadastrinis Nr."
  (land), "Adresas" ("Kretingos r. sav. Abakų k. Pavyzdžio g. 1"). Photos: `a.fancybox-gallery` hrefs
  `/evap-image/image/<id>/<image>/hd`. Decimal mark `,` ("68,35", "32,30 Eur"); the free text also
  writes `1.0200 ha`.
- **Names seen.** Object names under "Pastatai" on ad pages: Gyvenamasis namas, Administracinis
  pastatas; on list cards also Gyvenamas namas, Cechas, Kruopų fasavimo cechas, Atliekų saugykla,
  Ūkinis pastatas, Garažas, Viralinė, Tvartas, Daržinė, Butas; "Kiemo statiniai" is a "Kiti statiniai"
  object. A lot has one or several objects (an administrative building + yard structures + a plot).
- **Missing on the site.** No coordinates (the map is an image), no utility list, no heating row, no
  sold / reserved mark on a running lot (finished lots are not on the spider's list). Only the
  objects' own "Aprašymas" and "Apie objektą" carry text, and the latter is absent on a bailiff's lot.
- **Contact data.** The lot has an executor box (`div.additional_block`: bailiff or contact person, phone,
  e-mail, office), "Savininkai" (a private person on a bailiff's lot), "Turto apžiūra" and the
  agreements row (staff names, phones, e-mails). The spider reads none of them.
- **Not seen.** A Turto bankas / "Kiti aukcionai" lot that is announced or running; the state label of
  an announced lot ("Paskelbtos" / "Paskelbtas" are expected, not seen); a lot of a house with a
  share; the pager of exactly one full page.

## rinka (2026-12-05, 24 requests 3 s or more apart, curl with a browser User-Agent)

General classifieds site (Laravel, behind Cloudflare, plain HTML, no JavaScript needed;
robots.txt: `Disallow:` empty). Houses and plots for sale are a small part of its real-estate
category.

- **"Kretinga" is two lists.** A poster picks a city from a list of 101 places, and the list holds
  both "Kretinga" (the town, id 69) and "Kretingos r." (the district, id 57). The URLs are
  `/kretinga/nekilnojamojo-turto-skelbimai` (43 ads) and `/kretingos-r/nekilnojamojo-turto-skelbimai`
  (3 ads); `/kretingos-raj/...` and `/kretingos-r-sav/...` are 404. The town's list also holds ads of
  villages in the district ("Kretingos raj. Kurmaičių k."): a card's `span.city` ("Kretinga") is
  only the poster's choice. It holds ads of other districts too (a plot in Veiviržėnai, Klaipėdos r.
  sav.; flats "in Palanga"; "Parduodamas šalia Palangos" was in Kretingos r. sav. after all). So the
  ad page's own district row decides.
- **Category lists** (`.../kretinga/nekilnojamojo-turto-skelbimai/<category>`): `parduodami-namai`
  (15 ads), `parduodami-sklypai` (10), `parduodamos-sodybos` (0: "Rasta 0 skelbimų" and
  "Skelbimų nerasta."); under `/kretingos-r/`: namai 0, sklypai 1, sodybos 0. Not used as start URLs:
  an empty first page ends a walk "empty" and a scan with such a walk is never complete. A homestead
  ad was filed under `parduodami-sklypai` and a cottage ("Butas/Kotedžas") under `parduodami-namai`,
  so the lists' categories are the posters' choice as well; the ad page's breadcrumb names the
  category the site holds it under.
- **Start URLs for both scans:** the two whole lists. 12 ads a page, `?page=N` (the pager's own links
  say `?query=*&page=N`; `?page=N` alone gives the same list, checked on page 2 of `parduodami-namai`
  and page 4 of the town list). `?per_page=200` answered 32 ads with a pager of 2 pages: not used.
- **Result count and pager.** The list header says `Rasta 43 skelbimų`. The pager is
  `ul.pagging` (current page `li.active > span`, others `a` with `page=N`, `rel="next"` / `rel="prev"`
  arrows) and is **not drawn at all** on a single page (the 10-ad and 3-ad lists have none): the
  count is then the evidence. The last page (page 4 of the town list, 7 ads) has `li.active` 4 and
  no later link. 12 + 12 + 12 + 7 = 43. An empty list has `div.alert-info` "Skelbimų nerasta." and
  no pager.
- **Cards.** `#adsBlock div.ad`; link `a.title` (`/skelbimas/<slug>-id-<id>`), `span.price`,
  `span.city`, `span.date` ("Įkelta: 2026 06 23"). The same card markup is also used for the block
  "Naujausi skelbimai" below the list, outside `#adsBlock`.
- **Ad page** (`#adFullBlock`): `h1`; `div.infoBlock` ("Kretinga | 2023 06 21": city and posting
  date); `div.attributesBlock dl` rows (`dt` label with a colon, `dd` value);
  `p[itemprop=description]` with `<br />` line breaks; `span.price` ("Kaina: 89000,00 €", or
  "Kaina: Nenurodyta"); `div.galleryBlock img` (`...-gallery_preview.jpg`). The breadcrumb's last
  link is the category ("Parduodami namai", "Parduodami sklypai", "Parduodami butai", "Butų
  nuoma"; the whole menu is on every list page). A wanted ad carries a fourth link, a
  sub-category that is in no menu ("Ieško nekilnojamojo turto" > "Perka garažus", met by the
  first full crawl on 2026-12-05), so the spider takes the first breadcrumb name it knows, not
  the last. Rows in the houses category: "Statybos metai",
  "Būklė", "Bendras plotas, m²" ("76", "86.74": a dot), "Kambarių skaičius", "Šildymas",
  "Komunikacijos, kanalizacija, vanduo", "Žemės sklypas" (ares), "Ką parduoda" ("Namą", "Dalį
  namo", "Kotedžą"), "Pastato tipas", "Miestas / Rajonas" ("Kretingos r. sav."), "Mikrorajonas /
  Gyvenvietė" (settlement), "Gatvė" ("-" when none). Plots: "Komunikacijos, kanalizacija,
  vanduo", "Sklypo paskirtis", "Sklypo plotas arais", "Kitos ypatybės" plus the three place rows.
- **Not on the site.** No map pin or coordinates, no sold or reserved mark ("Prekė parduota" is
  only an option of the report form), no expiry date, no structured floor count of a house.
- **Contact data.** The seller's box (first name, profile link, phone button with the number in
  `data-number`) is not read; the descriptions often end with the agent's name, job title, e-mail
  (Cloudflare-obfuscated) and phone, cut by `clean_lines`. A bare number as the last line, and a
  "Kreiptis+<number>" line, were also seen.
- **Age of the ads.** The town's list of 43 holds ads posted 2021-02-23 to 2026-10-19; the houses
  for sale in it were posted 2021-02 to 2024-04, the plots 2021-06 to 2026-06. Nothing on a page
  says an old ad is expired or sold.
- **Rentals and wanted ads under sale categories (audit, 2026-12-05).** Posters file rental,
  wanted and swap ads ("Ūkininkas ieško išsinuomoti žemės", "ieškau išsinuomoti") under the sale
  categories with "Ką parduoda" filled in, so category and that row do not tell them apart. Both
  scans skip an ad whose title holds nuom / išnuomoj / ieškom / ieškau / ieško / pirktum / pirksiu
  / perku / keičiu, or whose first 200 characters of text hold a wanted word; "nuom" is judged on
  the title only (a house for sale may say in its text that it is rented out). A title with a
  sale house that has "nuomininkai" in it is skipped as well: stems, not meanings.
- **A page with no "Miestas / Rajonas" row** is an error (not counted as a skip): the label has
  been renamed or the page was not read.

## naminta (2026-12-05)

Scope: houses (homesteads, garden houses, parts of houses) and plots of a Klaipėda agency's own site in
Kretinga district. Plain HTTP with a normal browser User-Agent, no wall, no login (about 35 single
requests 3 s apart, in the order: the houses list, the site's JS, the district's houses search with its
redirect and pages 1 to 4, the plots search and page 2, the sodybos and sodai searches, the premises
search, eight ad pages). The site is the webmod platform (`webmod.lt` in the page head); PHP, a
`PHPSESSID` cookie.

- **Filter.** The district filter is a POST form, `select_tipe` (10 butai, 11 namai, 12 žemės sklypai,
  13 patalpos, 14 sodybos, 15 sodai, 60/61/63 rentals), `select_savival` (127 = Kretingos r. sav., 115
  Klaipėdos r. sav., 112 Klaipėdos m. sav.), `select_rajonas=0`, `nta_search=ieškoti`. The answer is
  kept in the **session**: the POST (to the list page it was sent from) is a 302 to
  `/lt/paieskos-rezultatai`, and `/lt/paieskos-rezultatai/psl=N` is page N of the search of that
  cookie. A plain GET of `/lt/namai` is the whole site's list again (12 pages, 25 a page).
- **Why a walk of the whole list does not work.** The list cards name a place ("Namas, Kretinga",
  "Namas, Žiaukos") and no district, so a card cannot be sorted by its own address. The search is the
  filter, and the ad page's "Savivaldybė" row is the check.
- **Counts on 2026-12-05.** The site's own option list says Kretingos r. sav. holds 21 flats, 84
  houses/homesteads/garden houses (`data-t2`), 48 plots (`data-t4`), no premises. Measured: type 11 gave
  84 cards (3 pages of 25 and 9), type 12 gave 47 (25 and 22), type 13 "Objektų nerasta". The sodybos
  (14) search gave 23 cards and the sodai (15) search 19, **all of them inside the 84 of type 11**
  (checked by ad id), so type 11 is the one houses walk. One plot of the site's 48 was not in the 47
  listed (cause not seen).
- **Filter echo.** Every results page has `var session_area="127"` and `nta_type_search = "11"` in its
  head script, the filter it was drawn for, and `session_city=""`, `session_street=""` and
  `session_miesto_rajon="0"` (the same on all six saved district pages). A walk must read all five (a
  lost session shows another list, a session holding a city filter a narrower one).
- **Pager.** `div.object_pages`: numbered `a.object_page` links, the current one `a.object_page_active`,
  a dead `<a href="">...</a>` when the list is long (page 1 of the whole list reads `1 2 3 4 ... 12`).
  A list of **fewer than a page draws no pager at all** (19, 23 and 0 cards saved). What the pager looks
  like on a middle page of a long list, or on page 12, was not seen. What `psl=N` past the last page
  answers was not asked. The spider takes a page that links a later page and holds other than 25 cards
  for cut short (the walk fails), and a short page 1 with no pager for the whole list only when the
  footer's copyright line (`footer#footer div.copyright`, drawn after the cards) is on the page.
- **Cards.** `a.second_menu2` (the ad link in its `href`: `/lt/objektai/<id>-<slug>`), `.ssd_title`
  ("Namas, Kretinga", "Sodyba, Šlaveitai", "Sklypas, Kretinga Laumės g."), `.ssd_description` (cut),
  `.ssd_price` ("165 000 €"). A card has no district and no sold badge.
- **Ad page** `/lt/objektai/<id>-<slug>`: `h1.object_title` ("Kretinga, Laumės g. <span>Sklypas
  pardavimui</span>": the kinds read were `Namas`, `Sodyba`, `Sklypas`); `table.object_info_table` with
  rows `Skelbimo ID`, `Adresas` ("Kretinga, Laumės g."; "Kretinga,  " when there is no street),
  `Savivaldybė`, `Plotas` ("94 m²"), `Sklypo plotas` ("6 a.", "8.6 a.", "6.12 a."), `Kambarių skaičius`,
  `Aukštų` (no colon), `Namo tipas`, `Šildymas`, `Būklė`, `Pastatymo metai`, `Sodų bendrija`, `Sklypo
  paskirtis` (plots: "Namo statybai", "Žemės ūkiui"); `span.object_price b` ("165000€") followed by the
  price per m² or per are with a **dot** decimal ("1755.32 €/m²", "909.09 /a."); the description `p`
  after the first `span.object_description_title`; photos as `a[data-lightbox="gallery"]` hrefs relative
  to the site root (`images/...`, `images_mod/namai/...`), the first twice; a plot may have none.
- **Missing on the site.** No map pin, no structured utility list, no energy class, no sold or reserved
  badge on any of 131 cards or 8 ad pages (older ads are kept: ids from 9189 up are in the district's
  list). The page has `<base href="https://www.naminta.lt/">`.
- **Contact data.** Every ad page has a broker box (`div.contacts_container_2`: name, "Vadybininkė",
  phone, e-mail) after the description; the spider never reads it. Phones in descriptions were looked
  for in four pages and not found.
- **ehaus.lt** (same agency software vendor, checked 2026-12-05 with 4 requests): not the same
  template. `POST select_tipe=11&select_savival=127` redirects to `/lt/paieskos_rezultatai` (an
  underscore), cards are `div.object_line` with `/lt/nta/<id>-<slug>` links and "(Viso: 100)" results,
  and its photos come from naminta.lt and ntpulsas.lt: it re-lists other agencies' ads (the first ad of
  its Kretinga houses has naminta's photo and price of 50772, so it looks like the same ad). Not built: a different template, and the ads are copies.

## remax (2026-12-05, proved by real crawls on 2026-12-05)

Scope: houses and plots of RE/MAX Lithuania (remax.lt), the franchise's own site; Kretingos r.
sav. had 2 houses and 6 plots. Plain HTTP, Apache, no wall seen; reCAPTCHA is only on
the contact, price-suggestion and report-download forms (never touched). 12 single requests by hand, 3 s or more
apart, a normal browser user agent: the two district lists, the nationwide house list (pages 1
and 9), two district ad pages of houses, three of plots, one Pakruojo homestead, and two lists of
districts with few ads (one with 1 house, one empty). The proving crawls then sent 3 (houses) and 7
(plots, `max_pages=1`) requests.

- **District filter in the URL.** `https://remax.lt/paieska?type=<kind>&region=<id>`; the search
  form's region select lists "Kretingos r. sav." as `16` (it also lists Palangos m. sav. 14,
  Klaipėdos r. sav. 24, Šilutės r. sav. 15 and others). Kinds (`type`): `apartment-sell`,
  `house-sell`, `land-sell`, `premises-sell`, `garage-sell`, all five read from the form's select;
  only the house and land lists were fetched.
- **Lists.** `type=house-sell&region=16` (2) and `type=land-sell&region=16` (6). A homestead sits in
  the house list: the one seen (Pakruojo, nationwide list) is typed "Namas" on its card and its ad
  page, so the house list holds every house kind and no separate list was found for homesteads.
- **Count and pager.** 12 cards a page (`div.items-list > div.list-item`), the count in
  `span.search-results-label strong` ("Paieškos rezultatai: 99" nationwide). The pager
  `div.pagination` is drawn only for more than one page: `span.current`, `span.page` links, `span.next`
  and `span.last` (`>>`) while a later page exists, `span.first`/`span.previous` on page 9. Page 9
  of 9 (3 cards, 8 x 12 + 3 = 99) has `span.current` 9 and neither a next nor a last link. The district
  lists have no pager. What the site answers past the last page was not requested.
- **Empty list.** "Paieškos rezultatai: 0" and `<p class="tac">Skelbimų pagal Jūsų paieškos kriterijus
  neradome</p>` in the card box (`site_says_none`; read on `type=land-sell&region=32`).
- **Sale marker in the link.** On the saved district lists every house card links to
  `/namai-pardavimui/<slug>-<id>` and every plot card to `/sklypai/<slug>-<id>`. A house page says
  "Namas" for sale or rent alike, so the spider also requires the card's link path to start with its
  scan's sale path; any other card is seen and counted but not followed (`IndexLink(follow=False)`).
  The paths of rental ads were never seen; the rule only keeps a drifted `type=` filter from
  storing a rental as a sale.
- **Card.** The ad link in `a.list-item__link` (twice per card, one ends `#map`), the kind in
  `div.list-item__type` ("Namas", "Sklypai"), the address, the price and the attributes (rooms, year,
  area, plot size).
- **Ad page.** The heading `h1` is the address only: street, settlement and district, each set off by
  runs of spaces, the street and the settlement may be missing ("Želvių k.  Kretingos r. sav."); the
  district is the part that ends "sav.". The breadcrumb ("Nekilnojamas turtas > Namas" with a
  `?type=house` link, "Sklypai" with `?type=site`) and `div.object-type-location` ("Namas : Kretingos
  g.  Kretingos r. sav.") give the kind. `div.object-price` is the price ("140 000 €"; the per-area
  price beside it has the class `price-per-area`: "1 458,33€/m²", "2 175,88€/a"). The facts are the
  cells of `table.object-atributes__table`: `Label <strong>value</strong>`: "Kambarių sk.", "Statybos
  metai", "Plotas" ("96 m²" on a house, "11.03 a" on a plot), "Sklypo plotas" ("31 a", on a house).
  Decimal mark: a dot ("79.98 m²", "54.38 a"). `div.simple-content` holds the description (`<br />`
  line breaks) and, after `<h4>Ypatumai</h4>`, the features as `;`-separated words ("Elektra;
  Vandentiekis;"). A house may have no description at all. The photos are the full-size
  `a[data-fancybox]` links of `div.detailed-object__media` (6 to 52 on the pages seen; thumbnails repeat
  them as background images only). The map pin is the static-map slide's marker, `...|55.8282824,21.346011`
  (lat, lon); every ad page seen had one (6 of 6).
- **Missing on the site.** No sold or reserved mark on any of the 24 list cards or 6 ad pages seen
  (the lists probably drop such ads, but that was not observed), no structured heating, floors or
  land purpose (the purpose is in the description's words only), no publication date, no energy class.
- **Contact data.** The broker's box (name, picture, office, "Rodyti tel. numerį" button, a
  Cloudflare-protected e-mail link) and the contact form are never read. The e-mail is served as
  `<a href="/cdn-cgi/l/email-protection#HEX">` (the box) or, in the description,
  `<a href="/cdn-cgi/l/email-protection" class="__cf_email__" data-cfemail="HEX">` (a card's heading
  has the same link around a `<span class="__cf_email__" data-cfemail="HEX">`), never as `mailto:`.
  A broker's name, job title, office address, phone and e-mail also stand in one paragraph at the
  end of 5 of the 6 descriptions; the spider drops a paragraph (or bare list item) that holds such a
  link whole, and `clean_lines` cuts what is left (checked on the five unredacted pages).
- **Cost.** One request per list and one per ad: 3 requests for the houses, 7 for the plots; 3 s apart.

## savasbustas (2026-12-05, proved by real crawls the same day)

Scope: houses, homesteads, garden houses and plots for sale in Kretinga district on savasbustas.lt,
the site of a Šiauliai agency ("Savas būstas") with a few Kretinga district ads. Plain HTTP, Laravel,
no wall, no login; the site sets only its own session and XSRF cookies. 15 single requests by hand,
3 s or more apart, a normal browser user agent: the home page, the four district lists, an unfiltered
house list (pages 1 and 2), one empty list, seven ad pages. The proving crawls then sent 7 (houses,
`max_pages=1`) and 3 (plots) requests, both `finish_reason: finished`, no error.

- **Lists, with the district in the path.** `/objektai/<category>/kretingos-rajone`, counted
  2026-12-05: `namai-pardavimui` 1, `sodybos` 2, `sodai` 1, `sklypai` 2 ("Rasta: N objektai"). The
  home page's menu names no Kretinga link; the path works for any district all the same (the page's
  filter chip reads "Kretingos r."). Other categories (`butai-pardavimui`, `patalpos-pardavimui`,
  `garazai`, `kita`, the three `*-nuomai`) were not walked: the scan wants houses and plots for sale.
  The house scan walks `namai-pardavimui`, `sodybos` and `sodai`; the plot scan `sklypai`.
- **One record, three lists.** The Daubėnai garden house is three records, one per category: id 756
  in `sodai`, 132 in `namai-pardavimui`, 130 in `sodybos`, each with its own slug (`...-kretingos-r`,
  `-r-1`, `-r-2`), photos folder, publish date and a slightly different fact set. The Kopų g. plot is
  two (174 and 310, `-g` and `-g-1`) with different prices (17 900 and 19 200 €); the description
  text of the twin says 24 200 € under a header price of 19 200 €. No record was seen in two lists
  at once.
- **Cards.** `div.grid-3 a.card--vertical` (href `/objektas/<slug>`), 12 a page. A reserved ad's card
  is `card--closed card--reserved` with `span.card__status--reserved` "Rezervuota"; a sold one is
  `card--closed card--sold` with "Parduota" (seen only among the similar ads of an ad page).
- **Pagination.** `?page=N`, 12 ads a page; the unfiltered house list says "Rasta: 57 objektai" and
  has 5 pages (page 2 answered with its own canonical `?page=2`). The pager
  (`nav.pagination`, `span.pagination__mobile-info` "2 / 5") is drawn only past one page, so no
  district list has one. A list's own words give the end: `.results-bar__count strong` and the
  ItemList `numberOfItems` in its `ld+json` say N, and the walk must have seen N links. A pager,
  when drawn, must name the page asked for as the last. The last page of the 57 was not requested,
  so that case is tested on a page changed by hand.
- **Empty list.** "Rasta: 0 objektai" over "Nerasta objektų pagal pasirinktus filtrus." with no
  card and no `numberOfItems` (read on `/objektai/namai-nuomai/kretingos-rajone`).
- **Ad page.** `badge--type` over the heading is the category ("Namai pardavimui", "Sodybos",
  "Sodai", "Sklypai" seen). Under the heading an address line "Miško g. 76, Daubėnų k., Kretingos
  r." (street, settlement, district; "Platelių, Kretingos r." and "Kopų g., Kretingos r." too), the
  price (`listing-header__price`, "34 500 €") and `.specs-grid__item` label and value pairs in two
  grids ("Pagrindinė informacija", "Techninė informacija"): `Tipas` (not on every page: "Sodo
  namelis su sklypu" under "Sodai", "Sodo namas" under "Namai pardavimui" (the same object's
  other record, never under "Sodai"), "Sodyba" under "Sodybos", "Gyvenamasis namas"), `Vietovė` (not on every page and written three ways:
  "Kretingos raj.", "Kretingos r.", "Kretinga"), `Bendras plotas (m²)`, `Sklypo plotas (a)`,
  `Kambarių sk.`, `Namo aukštų sk.`, `Statybos data`, `Pastato tipas`, `Šildymas` (one page),
  `Žemės paskirtis`, `Vandentiekis`, `Kanalizacija`, `Dujos`. The decimal mark is a dot ("66.39
  m²", "8.95 a"). "Skelbimo ID: N" (`.listing-meta__id`) is the site's own id of the record.
  `ul.listing-features__list` holds the ticked features ("Elektra", "Šulinys"); a plot page had
  none. The description is `div.listing-description` with `<br>` breaks; its end is the agency's
  standing text, the broker's name with a licence number, phone and e-mail.
- **Map pin.** `var lat = 55.987993; var lng = 21.253063;` in an inline script; the three
  records of one object share it. Ads with no coordinates would show "Koordinatės neprieinamos".
  The Kopų g. plot's pin (55.9145, 21.1170) lies about 3 km east of Palanga's centre while its text
  says Kretinga town: not checked on a map. The Platelių ad's pin (56.0658, 21.5874) fits its text
  (Laivių k., 3 km from Salantai; "Platelių" is the street, not the town of Plateliai).
- **Photos.** `#listing-gallery[data-images]`, a JSON list of `{url, thumb, srcset, ...}` with
  relative `/storage/listings/<id>/<uuid>_large.webp` (23 on the Daubėnai ad).
- **Status.** The reserved ad (a Šiaulių r. house, read once) shows `span.badge.listing-status-badge`
  "Rezervuota" in `.listing-header__info`, an overlay in the gallery and `LimitedAvailability` in
  its `ld+json`; the Kretinga ads show none and say `InStock`. The page of a sold ad was not seen.
  A "similar ads" block under the ad holds cards of other ads (one was "Parduota"): never read.
- **Contact data.** The broker card (name, role, phone, e-mail, photo) and the description's last
  lines carry them: the card is never read, the lines are cut. The page's inline script holds a
  Google Maps key, which is not copied to a fixture.
- **District rule.** The scan keeps an ad only when the last part of its address line is
  "Kretingos r." (made "Kretingos r. sav."). The category list's filter is not trusted alone, and
  neither is the heading ("KRETINGOS R." stands in the Daubėnai headings and in the address).
- **Cost.** A scan opens 3 lists and 4 ads (houses) and 1 list and 2 ads (plots): 10 requests, about
  30 seconds at 3 s.
- **Not proven.** Page 2 or later of any district list (none has one); the last page of a list with
  a pager; the badge of a sold ad on an ad page; any category beyond the four read; a garden ad that
  is a plot only; a list entry that stays on a list after its ad was removed.

## facebook (the group "Nekilnojamas turtas Kretinga", measured 2026-12-04, proved 2026-12-05)

Scope: houses, homesteads, cottages, garden houses and plots for sale in Kretinga district posted in
the public group `https://www.facebook.com/groups/2488585661395710/` (about 6.6k members). Registered
**off** (`enabled=False`): Facebook's terms forbid automated collection, so running it is the
owner's decision. No account was used for any of this.

- **Fetch.** Plain HTTP answers 400 and `curl_cffi` 200 with no post links (`pnpm inspect`,
  2026-12-04); only a browser gets the feed. One page load a scan, never retried
  (`dont_retry`), with one page method (`read_feed`) doing what a reader does: decline the
  optional cookies ("Atmesti nebūtinus slapukus"), close the login prompt with its own
  "Uždaryti", wait until the feed stops growing (bounded), keep a copy, then scroll three steps
  of 1800 px with a random 5 to 9 s wait each, keeping a copy after every step. It stops at the
  first login wall (a password field inside a `div[role=dialog]`) and reads the last copy taken
  before it. It never removes or hides an overlay, never clicks "Žr. daugiau", never opens a post.
- **Signed out.** The wall comes at the second scroll step every time (the 4 Dec probe and all
  four proving loads). What the copy before it holds varies from load to load: 10 posts on
  4 Dec (a browser with the inspector's user agent), then 4, 7, 10 and 5 posts on 5 Dec (the
  project's own headless Chromium, its own user agent). The feed is still loading when the copy
  is taken; the bounded wait was added after the first two loads.
- **Markup** (read on the saved real page and in the proving loads): a post is a top-level
  `div[role=article]` inside `div[role=feed]` (comments are nested articles; loading
  placeholders have no permalink). Permalink: the first `a[href*="/groups/<id>/posts/<post id>/"]`
  without `comment_id`; the date Facebook shows ("2026 m. Gruodis 3 d., Ketvirtadienis, 12:17") is
  the `div` right before it. Text: `[data-ad-rendering-role=story_message]`, one `div[dir=auto]`
  per line; a cut text ends in "…" and a `div[role=button]` "Žr. daugiau". A sale post carries a
  Marketplace listing `a[href*="/commerce/listing/<id>/"]`: its first `span[dir=auto]` is
  "55 000 € · Darbėnai, KL" (price, place, county), its second the listing title; its
  "Siųsti pranešimą" sits in a `role=button` and is not read. Photos: `img[src*="scontent"]`.
  The poster's name (`[data-ad-rendering-role=profile_name]`, and the "Veiksmai ... su šiuo
  <name> įrašu" label) and profile link are in the post and are never read.
- **What the group holds.** In the 12 distinct posts seen over five loads (the probe and four crawls): wanted posts (3), a flat
  with land, a rental, a homestead in Skuodas district, a camper, lamps, a wallet, slippers, an
  unavailable post, and one more the spider read as outside the district (not seen in text). No
  house or plot for sale in Kretinga district, so no item was written by any load.
- **Filter.** `judge` in the spider: wanted, rent, flat, no house or plot word, not for sale
  (the judge may overrule these on the house scan, like kretingosskelbimai), then the scan's
  kind, the district and "no place" (hard). The place is an "X r." / "X rajone" in the text,
  else the first settlement of normalize.SETTLEMENTS the text names (not after "iki", "nuo",
  "netoli", "prie", ...; not before "g."), else the Marketplace place. The district's settlements
  are a list in the spider written from general knowledge; eight names whose district is not
  certain (Būbeliai, Drumulis, ...) say nothing either way.
- **No last page.** A feed has none: every walk ends "cut" after its one page, the run is never
  complete, and removed posts are never detected. Old posts stay active until
  `manage.py retire_listings --source facebook --not-seen-since <date>` switches them off.
- **Blocks.** A login or checkpoint page Facebook sends the browser to (by HTTP redirect or by
  script) is counted by the project's block detection (`login`, `challenge`). A login prompt that
  does not close leaves nothing to read: the walk ends "empty" with a warning naming the page,
  and the spider counts it as a `login` block itself (`nt/block/login` and `nt/needs_human`,
  the stats the middleware sets), because the page is a 200 on the group's own address that the
  middleware cannot tell from the group; the run is then blocked, not empty. No checkpoint,
  CAPTCHA or forced login was met in the five loads.
- **Filter rules (audit fixes, 5 Dec).** Wanted and rent words count only in the opening and
  only before the post's own sale verb (`parduodu/-a/-ame/-amas/-ama/-ami/-amos`, never
  `parduodate`); the first house or plot word decides the kind; a flat word with no house word
  before it is a flat ("... butas, mūrinio namo 3 aukšte"). The title is the first line of the
  cleaned text; a photo inside a link to a profile is never taken.
- **Photo links expire.** Stored photo URLs carry Facebook's `oe=` expiry and `oh=` signature and
  stop loading after some days; the post link stays.
- **Proving loads, 5 Dec 2026** (throwaway database `realestate_agent_a740b3709d9dfd45c`, each
  `bash scripts/wt.sh scrapers scrapy crawl facebook -s BROWSER_SESSION_SOURCES= ...`): one
  navigation each, HTTP 200, the cookie and prompt buttons found and clicked, the wall met at
  step 2, every walk "cut", ScrapeRun status `empty`, no block counted.
- **Signed in: unproven.** Nobody signed in. With the owner's own profile
  (`docs/BROWSER_SESSIONS.md`, "Facebook: signing in yourself") the same three steps would read
  further down the feed and meet no wall; whether the signed-in feed has the same markup, how
  many posts three steps load, and whether the "Žr. daugiau" cut is the same are not known.
