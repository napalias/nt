# Official and built-in channels, site by site

Research note, 2026-11-20 (all live checks and web reads below happened that day). Question: before
scraping a portal, what does it already offer for getting listings out: an API or partner
programme, an RSS feed, a sitemap, or built-in alerts? This builds on `ACCESS_OPTIONS.md` (paid
unblockers, aruodas/PerimeterX, legal background) and does not repeat it. No spider code was written.

## How this was checked

- **Live requests:** plain `curl`, user agent `nt-personal-research/1.0`, one request at a time,
  at least 4 s between requests to the same host, 8 or fewer per host (counts per host are in the
  last section). robots.txt was fetched first for every host and obeyed. No logins, forms or
  sign-ups, nothing personal in any request. aruodas.lt disallows everything for `*`, so only its
  robots.txt was fetched; everything else about aruodas comes from web search.
- **A 403 or a challenge page is recorded as the answer** ("blocked for plain HTTP"), not worked around.
- **unverified** = I did not see it myself; the source is named next to the claim.
- Numbers from sitemaps are a snapshot taken between 21:25 and 22:00 UTC on 2026-11-20.
- Scratch copies of the fetched files live in the agent scratchpad, not in the repo.

## Summary

| Site | Best channel found | Verdict |
|---|---|---|
| aruodas.lt | None reachable. robots.txt disallows all for `*`. Saved-search e-mail alerts exist (third-party source, **unverified**). Only paid route to aruodas-derived data is the RaskNT API. | **blocked** |
| skelbiu.lt | Built-in saved search with "Ekrane / El. paštu" alerts (seen on the live search page). Sitemap listed in robots.txt but returns a Cloudflare captcha page to plain curl. No RSS. | **usable with limits** |
| domoplius.lt | **Sitemap with individual listing URLs, per-URL `lastmod`, photo URLs, slug that encodes type and municipality.** Its ToS forbids robots for content collection. | **usable with limits** (technically a clear "use it", legally limited) |
| alio.lt | Sitemap listed in robots.txt but Cloudflare "Just a moment" challenge on the sitemap and on the home page for plain curl. | **blocked** |
| realu.lt | **Sitemap with 2,499 listing URLs per page, newest first by ID**, slug with type, place, municipality, area, rooms. RSS feed is news, not listings. | **use it** |
| capital.lt | Sitemap parts exist, but the realty part lists only 100 listings nationwide, no `lastmod`, none in Kretinga. No RSS. | **nothing found** |
| rasknt.lt | Documented paid REST API (EUR 400 + VAT a month) that includes aruodas.lt as a source and has a changes feed. Sitemap is SEO landing pages only. | **usable with limits** (paid) |
| meguvosbustas.lt | robots.txt allows all. No sitemap (404), no feed. | **nothing found** |
| pamario-nt.lt | robots.txt asks for a 10 s crawl delay. `/sitemap.xml` redirects to the home page. No feed. | **nothing found** |
| alginosnt.lt | Sitemap with all 493 listing IDs (Lithuanian and Russian URLs), no useful `lastmod`. | **usable with limits** |
| kretingosskelbimai.lt | `sitemap.php` lists category pages with a real timestamp per category, so "did the houses category change?" is one cheap request. | **usable with limits** |
| ntseptynetas.lt | WordPress blog: RSS and sitemap cover blog posts, not listings. | **nothing found** (for listings) |

Two things differ from what `ACCESS_OPTIONS.md` recorded, see "Surprises" at the end.

## Per site

### aruodas.lt (UAB Diginet LTU, Baltic Classifieds Group)

| Check | URL | Result | Verdict |
|---|---|---|---|
| robots.txt | `https://www.aruodas.lt/robots.txt` | 200 `text/plain`, 1,571 bytes. Last stanza is `User-Agent: *` / `Disallow: /`. Named bots (Googlebot, Bing, Facebook, archive.org) are allowed on most paths. Has a `Sitemap: https://www.aruodas.lt/sitemap.xml` line. | **blocked** |
| Sitemap | not fetched (disallowed for `*`) | The sitemap exists per robots.txt, but the same file bars us from reading it. | **blocked** |
| Official API / partner programme | web search "aruodas API / XML import / Baltic Classifieds data licensing", 2026-11-20 | Nothing found: no public API, no data product, no partner page. Results were analyst notes on BCG and a third-party Apify scraper (not sanctioned). A vendor claim of an agency upload API is still **unverified** (see `ACCESS_OPTIONS.md`). | **nothing found** |
| RSS | not checked (cannot fetch home or search pages) | n/a | **unverified** |
| Saved-search e-mail alerts | web search 2026-11-20 | Only secondary evidence: two articles on finonamai.lt (titled "Aruodas.lt skelbimų prenumerata: kaip veikia ir kaip išnaudoti maksimaliai?") say the site offers e-mail subscriptions for new listings matching a search, plus app push notifications. I could not read the articles (the fetch tool returned no text and the host reset my plain curl connection). Contents of the e-mail, whether an account is needed, and frequency are all **unverified**. | **unverified** |
| Paid third party | see rasknt.lt below | RaskNT's API lists `aruodas.lt` as a source domain. | usable with limits (paid) |

### skelbiu.lt (same operator as aruodas)

| Check | URL | Result | Verdict |
|---|---|---|---|
| robots.txt | `https://skelbiu.lt/robots.txt` | 200. `User-Agent: *` / `Allow: /`; disallows `/ajax/`, `/select/`, `/selector/` and a few query params (`keywords`, `orderBy`, `detailsSearch`). Blocks many AI bots by name. `Sitemap: https://www.skelbiu.lt/sitemap.xml`. | allowed |
| Sitemap | `https://www.skelbiu.lt/sitemap.xml` | **403**, `text/html`, 4,545 bytes: Cloudflare "Attention Required!" page with a captcha container. `server: cloudflare`. | **blocked** (plain HTTP) |
| RSS | `https://www.skelbiu.lt/rss` plus `<link rel=alternate>` scan of the home page | 404 "Puslapis nerastas". The home page has only language and mobile alternates, no feed link. | nothing found |
| Home and search page | `https://www.skelbiu.lt/` and `https://www.skelbiu.lt/paieska/namai-kretingoje/` | Both **200** to plain curl with the honest user agent (300 to 308 KB HTML). Search page shows "(355)" results and a `rel=next` link. Not fetched further. | reachable today |
| Official API / partner | not searched beyond the footer scan | No API, developer or partner link on the home page. Group-level: none found (see aruodas). | nothing found |
| Built-in alerts | live search page text | Verified in the page HTML: "Išsaugoti paiešką" with "Gauti naujus skelbimus: Ekrane / El. paštu" switches, and a browser-notification opt-in text ("Pranešimus apie naujus skelbimus matysite ekrano kampe..."). Whether an account is required, and what the e-mail contains: **unverified** (I did not sign up). | **use it** (needs owner action) |

Terms (not re-read today, from `ACCESS_OPTIONS.md`): 8.2.3 bans bots and scrapers. The robots.txt no
longer disallows the site for `*`, but that does not override the contract term.

### domoplius.lt (UAB Horizontal Media, per the footer)

| Check | URL | Result | Verdict |
|---|---|---|---|
| robots.txt | `https://domoplius.lt/robots.txt` (`www.` 301-redirects here) | 200, 13,787 bytes, "last updated 2026-10-06". For `*`: blocks facet/query-parameter URLs (`?min_`, `?city`, `?sort` ...), `/api/`, account and payment paths, `/listing/`. Clean landing paths and the sitemap are open. Names AI search bots as allowed. `Sitemap: https://domoplius.lt/sitemap.xml`. | allowed |
| Sitemap index | `https://domoplius.lt/sitemap.xml` | 200 `application/xml`, 2,327 bytes. Lists `sitemap-pages`, **`sitemap-listings-01` to `-16`**, `sitemap-profiles`, `sitemap-articles`. All 16 listing files carry `lastmod` of the same day (21:26 to 21:41 UTC). `Cache-Control: max-age=300`. | **use it** |
| Listing sitemaps | `https://domoplius.lt/sitemap-listings-01.xml` and `-16.xml` | 200, 4.6 MB and 4.3 MB (uncompressed: I did not ask for gzip). Each holds about 2,000 `<url>` entries: **2,088 and 1,989**. Each listing appears **three times** (Lithuanian `/skelbimai/...`, English `/en/listings/...`, Russian `/ru/obyavleniya/...`), so about 696 and 663 distinct listings per file. Every entry has a `<lastmod>` date (day resolution) and `image:image` entries with the photo URLs (2,064 image locs in file 01). Response has `ETag` and `Last-Modified`. | **use it** |
| Sharding | derived from the two files | Listing ID mod 16 picks the file (file 01 holds only IDs divisible by 16, file 16 only IDs with remainder 15). So **one region is spread over all 16 files**; a full pass is 16 requests, about 70 MB uncompressed. | note |
| What the URL tells you | e.g. `/skelbimai/parduodamas-gyvenamasis-namas-kretingos-r-sav-kretingoje-8816944.html` | Slug = transaction + type + municipality + settlement (+ street) + numeric ID. Types seen: `gyvenamasis-namas`, `sodo-namas`, `sodyba`, `sublokuotas-namas`, `sklypas`, `N-kambariu-butas`, `...-nuoma` for rent. Municipality appears as both `kretingos-r-sav` and `kretingos-rajono-sav`; `kretingos-g` (a Klaipeda street) and `klaipedos-r-sav-kretingaleje` are false positives for a naive "kreting" match. Per file: about 8 Kretinga-district listings with a house or farmstead type (counted on the 2 files I read; the 16-file total of about 130 is an extrapolation, **unverified**). | **use it** |
| Freshness | `lastmod` distribution in the two files | In file 01: 936 of 2,088 entries have a November 2026 date, 357 October, oldest 2017. So `lastmod` moves with edits and refreshes, enough to pick "changed since last run". Day resolution only. | **use it** |
| Coverage sanity check | `https://domoplius.lt/informacija/sprendimai-verslui` | The site says "13 000+ aktyvių skelbimų per mėn." About 11k distinct listings in the sitemap (extrapolated from 2 of 16 files) is the same order of magnitude. | plausible |
| RSS / Atom | home page `<link rel=alternate>` scan | Only `hreflang` alternates (lt, en, ru). No feed. | nothing found |
| Official API / partner | `https://domoplius.lt/informacija/sprendimai-verslui`, home footer | A "Sprendimai verslui" page for partners ("300+ partnerių", new-build project management, "Domoplius PRO"). No API, feed or data-export product mentioned. Whether partners get an XML/CRM feed: **unverified**. | **nothing found** |
| Built-in alerts / app | home page and `robots.txt` | iOS and Android apps are linked in the footer. `robots.txt` disallows `/mano-paieskos` and `saved_search_id`, and the page data has `saved_search`, so saved searches exist. E-mail content and account requirement: **unverified**. | usable (needs owner action) |
| Terms | `https://domoplius.lt/informacija/taisykles` | Read the Lithuanian text. Clause 2.2 (the numbering is from the text order; I read the paragraph, not the page layout) says use of the site's content, design, software or databases by third parties without written permission is an IP infringement, and the same paragraph says: **"Draudžiama naudoti automatizuotas sistemas (robotus, programas) Svetainės turinio rinkimui"** (using automated systems, robots or programs for collecting the site's content is forbidden). | **ToS bans it** |

So the sitemap is technically open and invited by robots.txt, while the ToS contradicts that. This
replaces the "ToS not found: unverified" line for domoplius in `ACCESS_OPTIONS.md`.

### alio.lt

| Check | URL | Result | Verdict |
|---|---|---|---|
| robots.txt | `https://www.alio.lt/robots.txt` | 200, 2,769 bytes. `*`: `Allow: /` with a long list of disallowed paths (search helper endpoints, `*limit=*`, `/en/`, `/ru/paieska/`, `/prenumerata.html`, `/public/seekAdvertisements/*`, `/public/favoritesAds/*`). A comment says Meta's crawler made about 4.5M requests in two days in June 2026 and "saturated origin", so they blocked AI-training bots. `Sitemap: https://www.alio.lt/sitemap.xml`. | allowed |
| Sitemap | `https://www.alio.lt/sitemap.xml` | **403**, `text/html`, 5,402 bytes, header `cf-mitigated: challenge`, Cloudflare "Just a moment..." page. | **blocked** (plain HTTP) |
| Home page | `https://www.alio.lt/` | **403**, same Cloudflare challenge (5,348 bytes). | **blocked** |
| RSS, API, partner | not reachable | The disallowed `/prenumerata.html` and `/public/seekAdvertisements/*` paths hint at a built-in subscription and saved-search feature (inference from robots.txt only). | **unverified** |
| Web search | "alio.lt API XML RSS", 2026-11-20 | Nothing about alio.lt itself. | nothing found |

Practical note: the operator is sensitive to crawler load (see the robots.txt comment).

### realu.lt

| Check | URL | Result | Verdict |
|---|---|---|---|
| robots.txt | `https://www.realu.lt/robots.txt` | 200, 723 bytes. Blocks account, checkout, search and sort/filter parameter URLs. `Sitemap: https://www.realu.lt/sitemap.xml`. | allowed |
| Sitemap index | `https://www.realu.lt/sitemap.xml` | 200 `application/xml`, 27 KB. Lists `base`, `estates&page=1..7`, `filters` and more (OpenCart `google_sitemap` feed). The `lastmod` on the estates pages is a fixed `2026-01-01`, so it carries no information. | use with care |
| Estates page 1 | `https://www.realu.lt/index.php?route=extension/feed/google_sitemap/estates&page=1` | 200 `application/xml`, 984 KB, **5,000 URLs = 2,499 listings × (Lithuanian + `/en/`)**. IDs run from `realu234374` down to `realu229893`, **strictly descending (checked)**, so page 1 is the newest. No `lastmod`, no images. Slug example: `parduodamas-namas-parazes-k-kretingos-r-sav-140-m2-ploto-2-aukstai-realu233934` (type, place, municipality, area, floors or rooms). 20 listings with `kretingos-r-sav` on this page, 6 of them houses. | **use it** |
| RSS | `https://www.realu.lt/rss_feed.xml` (from `<link rel=alternate type="application/rss+xml">` on the home page) | 200 `text/xml`, 122 KB, 16 items. It is a **news and market-statistics feed** (e.g. the October 2026 sale-transaction and "1PI" price-index article), not listings. | usable for market context only |
| API / partner | home page scan | None. "Išsaugotos paieškos" (saved searches) is in the account menu; alert contents **unverified**. | nothing found |

### capital.lt (Capital agency network)

| Check | URL | Result | Verdict |
|---|---|---|---|
| robots.txt | `https://www.capital.lt/robots.txt` | 200, 2,850 bytes. Cloudflare-managed block of AI-training crawlers, a content-signal reservation text (`ai-train=no`, citing Art. 4 of the EU DSM Directive), and a few `Disallow` lines for `/app` and two project pages. No `Sitemap:` line. | allowed |
| Sitemap | `https://www.capital.lt/sitemap.xml` | 200, 2.3 KB, a list of 16 "parts" (per language: informations, realty, projects, offices, brokers ...). | exists |
| Realty part | `https://www.capital.lt/lt/common/sitemap/parts?lang=lt&realty=1` | 200, 18.8 KB, **only 101 URLs** nationwide, no `lastmod`, none containing "kreting". Not paged (no `realty=2` in the index). Looks like a sample, not the stock. | **nothing found** |
| RSS, API, partner | home page scan (622 KB) | None. Only links to sister companies (construction, insurance, valuation). | nothing found |

### rasknt.lt (aggregator)

| Check | URL | Result | Verdict |
|---|---|---|---|
| robots.txt | `https://rasknt.lt/robots.txt` and `https://system.rasknt.lt/robots.txt` | 200 both. `*` is `Allow: /` with admin, cache and parameter paths disallowed. Cloudflare content-signal block, AI-training crawlers disallowed. | allowed |
| Sitemap | `https://rasknt.lt/sitemap.xml` | 200, 878 KB, 1,817 URLs, but they are SEO landing pages (region × type, in lt/en/ru, including Kretinga pages), only 6 `lastmod` values. **No individual listing URLs.** | nothing found |
| **Official, documented API** | `https://system.rasknt.lt/api/v1/docs` (linked from the home page, "dokumentaciją galite peržiūrėti iš anksto") | 200, public docs. `GET /api/v1/listings` (filters: city, typeCode house/apartment/land..., price, area, `domain` e.g. `aruodas.lt`, `since`), `GET /api/v1/changes` (new listings, price changes, availability changes; `after_id` checkpoint), header key auth, **10,000 requests per day and 60 per minute**, up to 1,000 rows a page. A listing has `source.url` (the original portal ad) and `source.identity` (e.g. `aruodas.lt:1:3681404`), price, rooms, floor, year, photo URL, status; coordinates are `null` when unknown. | **usable with limits** |
| Price | docs page and home page | **EUR 400 + 84 VAT = EUR 484 a month** for the API plan. Cheaper plans (EUR 25 "Paprastas", EUR 79 "Pro" with an MCP connector for an AI chat) do not include the API. | paid |
| Scope claim | home page | "7+ NT skelbimų portalai", portal domain filter shown with `aruodas.lt` as the example. Exact portal list and Kretinga coverage: **unverified** (not published without a key). | **unverified** |
| Terms | not read | RaskNT is itself an aggregator of scraped portal data, so the legal chain behind its data (and what it lets a customer do with it) is **unverified**. | **unverified** |

### meguvosbustas.lt

| Check | URL | Result | Verdict |
|---|---|---|---|
| robots.txt | `https://meguvosbustas.lt/robots.txt` | 200, 13 bytes: `User-agent: *` and nothing else (everything allowed). | allowed |
| Sitemap | `https://meguvosbustas.lt/sitemap.xml` | 404 | nothing found |
| RSS, API | home page (31 KB) | No feed link, no API. A newsletter sign-up exists (generic, contents **unverified**). | **nothing found** |

### pamario-nt.lt

| Check | URL | Result | Verdict |
|---|---|---|---|
| robots.txt | `https://www.pamario-nt.lt/robots.txt` | 200, 30 bytes: `Crawl-delay: 10`, no disallow. | allowed (10 s delay) |
| Sitemap | `https://www.pamario-nt.lt/sitemap.xml` | 302 to the home page, so none. | nothing found |
| RSS, API | home page (72 KB) | No feed link, no API. | **nothing found** |

### alginosnt.lt

| Check | URL | Result | Verdict |
|---|---|---|---|
| robots.txt | `https://alginosnt.lt/robots.txt` | 200, 196 bytes. Blocks `/admin/`, `/login/`, `/register/`, `/vendor/`, `/storage/`. `Sitemap: https://alginosnt.lt/sitemap.xml`. | allowed |
| Sitemap | `https://alginosnt.lt/sitemap.xml` | 200, 194 KB, 996 URLs: **493 listing URLs** (`/nekilnojamas-turtas/skelbimas/<id>`) plus the same 493 under the Russian path, and a few static pages. Every `lastmod` is `2026-11-19` (a site-wide stamp, so no per-listing freshness). No region or type in the URL. | **usable with limits** |
| RSS, API | home page scan | No feed. A "partneriai" (partners) page exists, not read. | nothing found |

What it gives: the complete listing-ID inventory of one agency in one 194 KB request. A new or
missing ID is a new or removed listing.

### kretingosskelbimai.lt

| Check | URL | Result | Verdict |
|---|---|---|---|
| robots.txt | `https://www.kretingosskelbimai.lt/robots.txt` | 200, 104 bytes. Only `/cgi-bin/` disallowed. `Sitemap: .../sitemap.php`. | allowed |
| Sitemap | `https://www.kretingosskelbimai.lt/sitemap.php` | 200 `text/xml`, 19 KB, 110 URLs. **Category pages only, no ad URLs.** Each carries a real timestamp, e.g. `skelbimai/nekilnojamas-turtas/namai` and `.../sodybos` last changed 2026-11-20 09:41 (+03:00). One entry has the bogus value `0000-00-00`. | **usable with limits** |
| RSS, API | home page (16 KB) | None. | nothing found |

What it gives: a cheap "did the houses or farmsteads category change since last run?" check before
fetching the category pages.

### ntseptynetas.lt

| Check | URL | Result | Verdict |
|---|---|---|---|
| robots.txt | `https://ntseptynetas.lt/robots.txt` | 200, 30 bytes: `Crawl-delay: 10`. | allowed (10 s delay) |
| Sitemap | `https://ntseptynetas.lt/sitemap.xml` | 200, 3 KB, a WordPress sitemap index of blog posts and pages by month (Google XML Sitemaps plugin). No listing URLs. | nothing found |
| RSS | `https://ntseptynetas.lt/feed/` (from `<link rel=alternate type="application/rss+xml">`; not fetched) | A WordPress post feed. The sitemap shows posts, not listings. | nothing found (for listings) |

### Other portals in NT_SOURCES.md

Nothing else is worth a row. The Kretinga agency names in the Rekvizitai list have no listing
sites of their own ("Daug agentūrų neturi atskirų svetainių, bet skelbia portaluose"), Facebook and
Rekvizitai are excluded in `sources.py`. The two government sources (`planuojustatyti.lt`,
`tpdris.lt`) are out of scope for this task.

## Ranked recommendations (buildable)

1. **Domoplius sitemap-driven discovery and change detection.**
   *Plan:* fetch `sitemap.xml`, then the 16 `sitemap-listings-NN.xml` files once a day, keep only
   `/skelbimai/` URLs whose slug has `kretingos-r-sav` or `kretingos-rajono-sav` and a house-like
   type (`gyvenamasis-namas`, `sodo-namas`, `sodyba`, `sublokuotas-namas`, `namo-dalis`), compare ID
   and `lastmod` with the database, and fetch detail pages only for new or changed IDs. An ID that
   vanishes from all 16 files is a removed listing, which replaces domoplius's share of the 100-a-day
   validity checker.
   *Evidence it works:* the index, both sampled files, the slug format and the `lastmod` values were
   all read today (see the domoplius table). The listing count (about 11k) is consistent with the
   site's own "13 000+" claim.
   *What it does not give:* price, area, coordinates and description (still need the detail page; the
   `div#app[data-page]` JSON from the current spider covers that). It does give photo URLs. It costs
   about 70 MB a day uncompressed (16 files; gzip was not tried), more bytes than the 3 index pages
   it replaces, so the win is completeness and cheap removal detection, not bandwidth. `lastmod` has
   day resolution only. **Caveat that blocks it:** the ToS forbids robots collecting content
   (clause quoted above). Ask Domoplius first (the `sprendimai-verslui` page lists a contact) for
   written permission or a partner feed. If the answer is no, do not build this.

2. **Realu sitemap as a "new listings since last ID" feed.**
   *Plan:* once a day fetch `estates&page=1` (984 KB), take IDs above the highest `realuNNNNNN`
   stored, keep slugs with `kretingos-r-sav` and a house type, fetch those detail pages. Page 1
   covered IDs 229893 to 234374 and was strictly descending, so new listings only ever appear at the
   top.
   *Evidence:* verified descending order and slug fields on the live file; 6 Kretinga houses on
   page 1. robots.txt lists the sitemap and does not block that path.
   *What it does not give:* no `lastmod`, so price changes and removals are invisible (the page
   only shows what is currently listed, so a listing missing from pages 1 to 7 could be treated as
   removed, but I did not verify that the 7 pages are the whole stock). No price, no coordinates, no
   photos. Realu's ToS was not read (**unverified**), so check it before building.

3. **Built-in saved-search alerts as an inbox feed, starting with skelbiu.**
   *Plan:* the owner subscribes by hand, in an ordinary logged-in browser session, to a saved search
   for Kretinga houses on skelbiu.lt, domoplius.lt and aruodas.lt (and realu.lt, which has saved
   searches). The app reads the mailbox (IMAP, an app password) and extracts the link, title and
   price from each mail. This is the one channel that reaches aruodas without scraping or a
   circumvention tool, and it is what the portals offer to a user.
   *Evidence:* skelbiu's search page shows the "Gauti naujus skelbimus: El. paštu" control (read
   live); domoplius and realu have saved searches (robots.txt and page text); the aruodas e-mail
   subscription is claimed by a third-party article (**unverified**).
   *What it does not give:* the content of any alert mail was not seen (fields, frequency, whether a
   price is included are **unverified**), only listings that match the saved search and appear while
   it is active, no history, and it needs a few minutes of owner action per portal. Each listing
   still has to be opened once for full detail, and that fetch is subject to the portal's rules.
   First step: have the owner forward one sample mail per portal so the parser can be designed from
   real text.

4. **Alginosnt ID inventory.** Fetch the 194 KB sitemap daily, diff the 493 IDs. New ID means fetch
   that listing; missing ID means removed. Evidence: file read today. Gives no region or type (the
   current spider already filters by region on the site); `lastmod` is useless (one date for all).
   Tiny win, tiny cost.

5. **Kretingosskelbimai category timestamp gate.** Read `sitemap.php` (19 KB), fetch the `namai` and
   `sodybos` category pages only if their `lastmod` moved since the last run. Evidence: file read
   today. Gives no listing detail; one entry has a `0000-00-00` timestamp, so handle bad dates.

6. **Ask for feeds, in writing.** Domoplius (partner programme), the Kretinga agencies (alginosnt,
   meguvosbustas, pamario-nt: they own their listings and none publishes a feed), and Diginet for
   aruodas and skelbiu. This is the only way to get price, area and coordinates in a structured
   form without scraping detail pages. Cost: an e-mail each. Expect a no or a price from the big two.

7. **RaskNT API (paid, only if the aruodas gap is large).** It is the one documented API that
   includes aruodas-derived listings with the original URL and a price-change feed. EUR 484 a month
   including VAT is far above this app's size, its legal chain (an aggregator of scraped data) is
   unverified, and `ACCESS_OPTIONS.md` already recommends measuring the aruodas gap first. Treat it
   as a number to put into the Diginet conversation, not a purchase.

Not recommended: any attempt on alio.lt or aruodas.lt sitemaps (Cloudflare challenge and robots
disallow). Both are blocked for plain HTTP and I stopped there.

## Surprises (vs ACCESS_OPTIONS.md)

- **skelbiu.lt served its home page and a search page (`/paieska/namai-kretingoje/`) with HTTP 200 to
  plain curl today.** `ACCESS_OPTIONS.md` records a 403 plus captcha wall on category and listing
  pages for plain HTTP. Only `/sitemap.xml` was blocked for me. The difference may depend on path,
  time, or rate; I did not investigate, and I did not touch listing detail pages. Do not read this
  as a green light: ToS 8.2.3 still bans bots.
- **Domoplius's ToS does ban automated collection**, which `ACCESS_OPTIONS.md` listed as unverified.
- **RaskNT has a real, public-docs API** (paid). `ACCESS_OPTIONS.md` classed rasknt as login-walled
  with no original-ad URLs; the API does return the source URL.
- alio.lt's robots.txt says it was flooded by an AI crawler in June 2026. Expect it to be touchy.

## What I could not verify

- Any aruodas page, feed, alert mail or terms (not fetchable under robots.txt; web only).
- Content, frequency and account requirements of any saved-search e-mail (I signed up for nothing).
- Whether the 16 domoplius sitemap files together cover every active listing (read 2 of 16, totals
  extrapolated), and the exact Kretinga count (about 8 per file, so about 130, extrapolated).
- Whether the realu sitemap's 7 pages are the whole stock, and the realu, capital, alio, alginosnt,
  meguvos, pamario and kretingosskelbimai terms of service (not read).
- Which portals RaskNT actually covers beyond the aruodas example, and its terms.
- The ToS of aruodas and alio, and skelbiu's clause 8.2.3 (carried over from `ACCESS_OPTIONS.md`).
- gzip behaviour of the domoplius sitemaps (I sent no `Accept-Encoding`).

## Request log (per host, all within the 8-request limit)

alginosnt.lt 3, domoplius.lt 8 (7 on `domoplius.lt` plus 1 redirected `www`), kretingosskelbimai.lt 3,
meguvosbustas.lt 3, ntseptynetas.lt 3, pamario-nt.lt 3, rasknt.lt 3 and system.rasknt.lt 2,
realu.lt 5, capital.lt 4, skelbiu.lt 5 (`skelbiu.lt` 1, `www.skelbiu.lt` 4), alio.lt 3,
aruodas.lt 1 (robots.txt only). `finonamai.lt` (a third-party article, not a portal) was tried
twice and the TLS connection was reset both times.
