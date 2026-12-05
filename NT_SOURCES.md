# Nekilnojamojo turto svetaines ir agenturos Kretingoje bei aplinkoje

Sis sarasas apima pagrindinius Lietuvos NT portalus (kaip Aruodas.lt) ir vietines agenturos/brokerius Kretingos rajone. Duomenys is 2026 m. geguzes, aktyvus skelbimai keiciasi.

## Pagrindiniai NT portalai (agregatoriai)

- [Aruodas.lt](https://www.aruodas.lt) - didziausia baze, paieska "Kretinga"
- [Realu.lt](https://www.realu.lt) - kokybiski skelbimai
- [Domoplius.lt](https://domoplius.lt) - pardavimas/nuoma
- [Alio.lt](https://www.alio.lt/nekilnojamas-turtas/kretingos-r-sav.html) - 228 skelbimai Kretingos r.
- [RaskNT.lt](https://rasknt.lt/nekilnojamasis-turtas/kretinga/) - 1780+ skelbimu Kretingoje
- [Capital.lt](https://www.capital.lt/lt/nekilnojamas-turtas/kretinga) - Kretingos skiltis

## Vietines NT agenturos ir brokeriu svetaines

- [MeguvosBustas.lt](https://meguvosbustas.lt) - Kretinga, Palanga
- [Pamario-NT.lt](https://www.pamario-nt.lt) - Klaipeda/Kretinga
- [NTSeptynetas.lt](https://ntseptynetas.lt) - Brokere Raimonda Vaitkuviene
- [AlginosNT.lt](https://alginosnt.lt) - Kretingos r. objektai
- [KretingosSkelbimai.lt](https://www.kretingosskelbimai.lt/skelbimai/nekilnojamas-turtas/7.html) - Lokalus skelbimai

## Kretingos NT imones (is Rekvizitai.lt, 23+)

- Green Invest (J. K. Chodkeviciaus 10-225A)
- Arideima (J. Basanaviciaus 45)
- K. Stonciaus II (Tiekeju 7A)
- UAB "Karelia Real Estate" (J. K. Chodkeviciaus 10)
- V. Ruzgailos KUI (Meguvos 2-4)
- Tove (Vytauto 114A)
- Aurija (Zemaiciu 4)
- UAB Nekilnojamojo turto agentura "Centras"

Pilnas sarasas: [Rekvizitai.lt Kretinga](https://rekvizitai.vz.lt/imones/nekilnojamasis_turtas/kretinga/), [Rekvizitai.lt rajonas](https://rekvizitai.vz.lt/imones/nekilnojamasis_turtas/kretingos_rajonas/)

## Facebook ir kiti

- [NT Kretinga grupe](https://www.facebook.com/groups/2488585661395710/)
- [Rokas Montvilas](https://www.facebook.com/p/NT-brokeris-Rokas-Montvilas-61578329425194/)
- [Meguvos bustas FB](https://www.facebook.com/meguvosbustas.lt/)

**Pastaba:** Daug agenturu neturi atskiru svetainiu, bet skelbia portaluose. Atsisiuskite is Rekvizitai.lt Excel lentele detaliems kontaktams.

## Source search of 5 Dec 2026 (round 5)

Checked by plain requests, a few pages a site, on the night of 4 to 5 Dec 2026. Counts are what
the site's own pages said that night. "Built" means a crawler is in the app.

**State on the evening of 5 Dec:** every site in the two lists below that was worth a crawler has
one. Switched on after an audit by someone who did not build it and a full real crawl whose stored
rows were read: vakarurenta, kampas, avitera (twice a week), naminta, ntkomanda, ortusnt,
duprocentai, arasnt, rinka, remax, savasbustas. Built and switched off: eaukcionai (auction lots)
and the Facebook group reader. Not built: ehaus.lt and 1partner.lt (below). The "State" column and
the "not built" heading are that night's words; the numbers of each proving crawl are in
`IMPROVEMENTS_LOG.md` § 13, "Afternoon of 5 Dec".

### Worth reading

| Site | Kretinga district that night | State |
|---|---|---|
| [kampas.lt](https://www.kampas.lt/namai-kretingoje) | 30 houses, 8 homesteads (`/sodybos-kretingoje`), 76 plots (`/sklypai-kretingoje`); ads posted on kampas itself, plain HTML, no login | crawler being built this round |
| [vakarurenta.lt](https://vakarurenta.lt/nt?paieska=1&savivaldybe_id=20) | 2 ads (a homestead, a plot) | built and switched on (spider `vakarurenta`) |
| [naminta.lt](https://www.naminta.lt/lt/namai) | a Klaipėda agency: at least 5 district houses on page 1 of 12, many homesteads (the count is a guess: 15 to 25 of 48) | not built: its district filter is a POST form, so a crawler must walk every page or send the form |
| [eaukcionai.lt](https://www.eaukcionai.lt/evs/pages/auctions.do?listType=1&page=0&estateType=1&municipality=127&stateType=PASKELBTA-IR-VYKSTA) | the official auction portal (bailiffs, insolvency, Turto bankas, state land, municipal): 1 active lot, about 20 held or failed since August | built (spider `eaukcionai`) but OFF: an auction lot is not an ad (a start price, an end time, often a share of a plot), so how the app should show it is the owner's decision |

### Small or stale (not built)

- [arasnt.lt](https://arasnt.lt/listing_location/kretingos-r/): 3 plots, 1 commercial building.
- [avitera.lt](https://www.avitera.lt/lt/sklypai-zeme/psl=1): about 4 district plots, no district filter; houses "Objektų nerasta".
- [rinka.lt](https://www.rinka.lt/kretinga/nekilnojamojo-turto-skelbimai?per_page=200&page=1): 43 ads of every kind, about 9 houses and 3 plots; only 8 of 34 dated ads are from 2026.
- [duprocentai.lt](https://duprocentai.lt/skelbimai/?state=kretingos-raj): 1 homestead.
- ehaus.lt (same platform as naminta), ntkomanda.lt (client-side filter), ortusnt.lt (1 plot): counts unknown.

### Looked at and dropped

- sutarta.lt: every Kretinga link points to domoplius (a re-list).
- ober-haus.lt: "Rezultatų nerasta" for the district. ntportalas.lt: filter needs a per-session token, no Kretinga ad on the first page.
- ntpulsas.lt, jurosnt.lt: Palanga and Šventoji only. puse.lt: a private copy of the official auctions.
- kretinga.lt/nekilnojas-turtas: PDF lists of municipal property, a watch-list and not a feed. Švyturys newspaper: no property ads.
- Could not be reached that night: bustas.lt, century21.lt, city24.lt, nt.plius.lt, finonamai.lt.
- Not looked at beyond the homepage: inreal.lt, remax.lt, resolution.lt, apus.lt, 1partner.lt, savasbustas.lt, adomax.lt.

## Facebook, measured on 4 Dec 2026

Read with a plain headless Chromium from this Mac, no account, optional cookies declined. Nothing
was signed in and the owner's own browser session was never used.

- **The public group** ["Nekilnojamas turtas Kretinga"](https://www.facebook.com/groups/2488585661395710/) (6.6k members): a plain HTTP request gets 400; a browser gets the page. After closing the login prompt the newest **10 posts** load, then a login wall locks the page at the second scroll. Of those 10: 2 were "wanted" posts, 2 flats, 1 homestead in Skuodas district, 1 rental, 3 not property, 1 unavailable. So that night the group held no house or plot for sale in Kretinga district among its newest posts.
- **Marketplace**: `/marketplace/kretinga/propertyforsale` is not known to Facebook (it shows San Francisco); a town needs Facebook's numeric location id, which was not found.
- **A page** (an agency's): not read. Facebook's robots.txt disallows `facebook.com/meguvosbustas.lt/` (inspector run of 5 Dec, nothing fetched). The group and Marketplace above were fetched on 4 Dec with the inspector's `--ignore-robots`; the same run for the page was refused by the working session's permission layer on 5 Dec and was not retried. So what a signed-out visitor sees on an agency's page is still unknown. The two pages stay `skip` in `sites.yml`.
- **By search**: no other Kretinga buy-and-sell group was found; search engines index Facebook groups poorly, so this proves nothing.

What follows: the group's newest posts can be read with no account, but a reader needs a filter (for sale, not wanted or rent; a house or a plot; a place in the district) much more than a login. Reading more than 10 posts needs a signed-in session, which is the owner's own step and his account's risk (Facebook's terms forbid automated collection). A reader with that filter is built and registered off (`facebook`, 5 Dec 2026; `scrapers/recon/SITES.md`, "facebook").
