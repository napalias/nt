# Spider test fixtures

Saved pages the spider tests parse instead of the live site. They carry no contact data.

| File | Source | Fetched |
|------|--------|---------|
| `domoplius_index_kretinga_p1.html` | `https://domoplius.lt/skelbimai/namai-kotedzai-sodai/kretinga` (page 1, 20 listings) | 2026-11-15 |
| `domoplius_detail_house.html` | `https://domoplius.lt/skelbimai/parduodamas-gyvenamasis-namas-kretingos-r-sav-kretingoje-8816944.html` | 2026-11-15 |
| `meguvosbustas_index_p1.html` | `https://meguvosbustas.lt/paieska` (page 1, 9 cards: 3 houses, flats, plots) | 2026-11-16 |
| `meguvosbustas_detail_house.html` | `.../parduodami-namai/Kretingos+r./5-kambariu-/649/` (village house) | 2026-11-16 |
| `meguvosbustas_detail_house_town.html` | `.../parduodami-namai/Kretinga/2-kambariu-/624/` (half a house in town, price 0) | 2026-11-16 |
| `pamario_nt_detail_house.html` | `https://www.pamario-nt.lt/lt/nta/37229-namas-kretinga` (what `/lt/kretinga/namai---` redirects to) | 2026-11-16 |
| `pamario_nt_index_klaipeda_houses.html` | `https://www.pamario-nt.lt/lt/klaipeda/klpnamai` (5 cards; the only multi-object list shape seen, Kretinga has one house) | 2026-11-16 |
| `alginosnt_index_kretingos_r.html` | `https://alginosnt.lt/search?itemType=namas&region=25` (3 houses) | 2026-11-16 |
| `alginosnt_detail_house.html` | `https://alginosnt.lt/nekilnojamas-turtas/skelbimas/12083` | 2026-11-16 |
| `kretingosskelbimai_index_namai.html` | `https://www.kretingosskelbimai.lt/skelbimai/nekilnojamas-turtas/namai` (12 ads, 8 are houses for sale) | 2026-11-16 |
| `kretingosskelbimai_index_category_p1.html` | `.../skelbimai/nekilnojamas-turtas/1.html` (first 4 of 25 ads: building materials, and the pager) | 2026-11-16 |
| `kretingosskelbimai_detail_house.html` | `.../skelbimas/259896-parduodamas-jaukiai-skoningai-irengtas-namas-guobu-aklg.-kretingoje.html` | 2026-11-16 |
| `realu_search_page.html` | `https://www.realu.lt/nekilnojamasis-turtas/pirkti/namas/kretingos-r-sav` (the search form only) | 2026-11-16 |
| `realu_estates_p1.json` | POST `https://www.realu.lt/index.php?route=product/category/getEstates`, page 1 (first 10 of 31 cards, photo carousels dropped) | 2026-11-16 |
| `realu_detail_house.html` | `https://www.realu.lt/parduodamas-namas-jokubavo-k-kretingos-r-sav-66-m2-ploto-2-aukstai-realu113233` | 2026-11-16 |
| `realu_detail_plot.html` | `https://www.realu.lt/parduodamas-namas-mokyklos-g-rudaiciu-k-kretingos-r-sav-277-m2-ploto-2-aukstai-realu160471` | 2026-11-16 |
| `capital_index_kretinga.html` | `https://www.capital.lt/lt/nekilnojamas-turtas/pirkti/kretingos-r-sav/namai` (12 cards) | 2026-11-16 |
| `capital_detail_house.html` | `https://www.capital.lt/lt/parduodamas-namas-teresieciu-g-21-kretingoje-12722-kvm-ploto-2-aukstai-p356897` | 2026-11-16 |
| `capital_detail_darbenai.html` | `https://www.capital.lt/lt/parduodamas-namas-5-kambariu12156-kvadr-sodyba-su-42-aru-zeme-darbenuose-p284390` | 2026-11-16 |
| `alio_index_kretinga_p1.html` | `https://www.alio.lt/paieska/kretingos-r-sav/?category_id=1433` (page 1, 24 cards) | 2026-11-16 |
| `alio_detail_house.html` | a garden house in Daubėnai, `.../skelbimai/sodo-namas-kretingos-r.-sav.-daubenai/ID69851715.html` (no map pin) | 2026-11-16 |
| `alio_detail_house_part_pin.html` | a part of a house in Žutautai (`ID69532877`; has a map pin the page calls `city` precision, no description) | 2026-11-16 |
| `skelbiu_index_kretinga_p1.html` | `https://www.skelbiu.lt/paieska/namai-kretingoje/` (page 1, 24 cards, mixed ad types) | 2026-11-16 |
| `skelbiu_detail_house.html` | a garden house in Kumponai, `.../skelbimai/parduodamas-sodo-namas-su-ukiniu-pastatu-kumponuose-elniu-81518753.html` | 2026-11-16 |
| `skelbiu_detail_house_outside_area.html` | a house in Bruzdeilynas, Klaipėda district (`87188154`): in the search results, outside the scan area | 2026-11-16 |
| `skelbiu_detail_flat.html` | a flat in Kretinga (`86968032`): in the search results, wrong category | 2026-11-16 |
| `skelbiu_detail_timber.html` | a timber ad (`22612105`): in the search results, not property at all | 2026-11-16 |
| `domoplius_index_plots_kretinga_p1.html` | `https://domoplius.lt/skelbimai/sklypai/kretinga` (page 1, 20 of 23 plots) | 2026-11-21 |
| `domoplius_detail_plot.html` | `.../skelbimai/parduodamas-sklypas-kretingos-r-sav-kretingoje-sodziaus-g-8813536.html` | 2026-11-21 |
| `realu_search_page_sites.html` | `https://www.realu.lt/nekilnojamasis-turtas/pirkti/sklypas/kretingos-r-sav` (the search form only, `estate_type=site`) | 2026-11-21 |
| `realu_estates_sites_p1.json` | POST getEstates for that form, page 1 (first 8 of 31 cards, carousels dropped; real `total` 98, `last_page` 4) | 2026-11-21 |
| `realu_detail_site_jokubavas.html` | `.../parduodamas-sklypas-jokubavo-k-kretingos-r-sav-17-a-ploto-realu113612` (no purpose row) | 2026-11-21 |
| `realu_detail_site_vydmantai.html` | `.../parduodamas-12-01-a-namu-valdos-sklypas-vydmantuose-silo-g-4-realu227384` ("Sklypo paskirtis" row) | 2026-11-21 |
| `capital_index_plots_kretinga.html` | `https://www.capital.lt/lt/nekilnojamas-turtas/pirkti/kretingos-r-sav/sklypai` (14 cards) | 2026-11-21 |
| `capital_detail_plot.html` | `https://www.capital.lt/lt/parduodamas-1223-aru-sklypas-kluonaliu-k-kretingos-raj-p358389` | 2026-11-21 |
| `meguvosbustas_detail_plot.html` | `https://meguvosbustas.lt/sklypai/Kretingos+r./21,68-aru-/628/` | 2026-11-21 |
| `pamario_nt_index_kretinga_plots_empty.html` | `https://www.pamario-nt.lt/lt/kretinga/sklypai-` ("Rasti: 0", the result block only) | 2026-11-21 |
| `pamario_nt_detail_plot_gargzdai.html` | `https://www.pamario-nt.lt/lt/nta/37262-sklypas-gargzdai-pasienio-g` (what `/lt/gargzdai/sklypai---` redirects to; marked sold) | 2026-11-21 |
| `alginosnt_index_plots_kretingos_r.html` | `https://alginosnt.lt/search?itemType=sklypas&region=25` (1 plot) | 2026-11-21 |
| `alginosnt_detail_plot.html` | `https://alginosnt.lt/nekilnojamas-turtas/skelbimas/12701` | 2026-11-21 |
| `realu_detail_house_reserved.html` | `https://www.realu.lt/parduodamas-namas-kastonu-2-oji-g-kveciu-k-kretingos-r-sav-208-44-m2-ploto-2-aukstai-realu158249` (reserved: "Objektas rezervuotas" over the photos) | 2026-11-21 |
| `vakarurenta_index_kretingos_r.html` | `https://vakarurenta.lt/nt?paieska=1&savivaldybe_id=20` (2 cards: a plot and a sodyba; no pager, one page) | 2026-12-04 |
| `vakarurenta_index_empty.html` | `https://vakarurenta.lt/nt?paieska=1&savivaldybe_id=20&objektas_tipas=kotedzai` (a search that found nothing: the results heading over an empty results box; trimmed to that block, which holds no ad and no contact) | 2026-12-05 |
| `vakarurenta_index_pager.html` | `https://vakarurenta.lt/nt` (page 1 of the unfiltered list: first 3 of 25 cards, all in Klaipeda, and the page's own pager of 14 pages) | 2026-12-04 |
| `vakarurenta_detail_sodyba.html` | `https://vakarurenta.lt/nt/id/17303` (a homestead in Kiauleikiai, Kretinga district) | 2026-12-04 |
| `vakarurenta_detail_plot.html` | `https://vakarurenta.lt/nt/id/18415` (a plot in Kretinga town) | 2026-12-04 |
| `vakarurenta_detail_house.html` | `https://vakarurenta.lt/nt/id/18272` (a new house in Radailiai, Klaipeda district, reached through the unfiltered list; its description opens with "REZERVUOJAMAS", the seller's text; the one ad page with rooms and a "Naujos statybos" row) | 2026-12-04 |
| `kampas_index_namai_p1.html` | `https://www.kampas.lt/namai-kretingoje` (page 1 of 2: 3 of its 18 cards, the count line "1 - 18 iš 30", the page line and the pager) | 2026-12-05 |
| `kampas_index_namai_p2.html` | `https://www.kampas.lt/namai-kretingoje?page=2` (the last page: all 12 of its cards, 3 in full and 9 as their link only, "19 - 30 iš 30", "2 psl. iš 2", and the "Panašūs skelbimai" block of similar ads under the results) | 2026-12-05 |
| `kampas_index_sodybos.html` | `https://www.kampas.lt/sodybos-kretingoje` (a list of one page: all 8 of its cards, 3 in full and 5 as their link only, "1 - 8 iš 8", "1 psl. iš 1", no pager) | 2026-12-05 |
| `kampas_detail_house.html` | `https://www.kampas.lt/skelbimai/...-1083885` (a new cottage in Padvariai: facts, map pin and deal status in the page's data block, 3 of its photos) | 2026-12-05 |
| `kampas_detail_sodyba.html` | `https://www.kampas.lt/skelbimai/...-1085565` (a homestead in Klibiai with a decimal plot size, 43.3 a) | 2026-12-05 |
| `kampas_detail_plot.html` | `https://www.kampas.lt/skelbimai/...-1085200` (a 12 a plot in Jokūbavas with a purpose row and a feature list) | 2026-12-05 |
| `avitera_index_plots_p1.html` | `https://www.avitera.lt/lt/sklypai-zeme/psl=1` (5 of the 40 cards, and the page's own pager of 2 pages) | 2026-12-05 |
| `avitera_index_plots_p2.html` | `https://www.avitera.lt/lt/sklypai-zeme/psl=2` (3 of the 35 cards, and the pager with page 2 active: the last page) | 2026-12-05 |
| `avitera_index_houses.html` | `https://www.avitera.lt/lt/namai_klaipedoje` (all 7 cards; no pager is drawn for one page) | 2026-12-05 |
| `avitera_index_empty.html` | `https://www.avitera.lt/lt/sodai-sodybos` (the list box with "Objektų nerasta", objects not found) | 2026-12-05 |
| `avitera_detail_plot.html` | `https://www.avitera.lt/lt/nta/30683-sklypas-kiauleikiai-lazdynu-g` (a plot in Kiauleikiai, Kretingos r. sav.) | 2026-12-05 |
| `avitera_detail_plot_features.html` | `https://www.avitera.lt/lt/nta/28146-sklypas-kretinga-kastycio-g` (a plot in Kretinga town, Kretingos r. sav.; a one-line feature note above the description) | 2026-12-05 |
| `avitera_detail_plot_klaipedos_r.html` | `https://www.avitera.lt/lt/nta/36995-sklypas-baukstininkai` (a plot of Klaipedos r. sav.; its description ends in a "tel." sentence; the tests read it also with the district row changed to Kretinga) | 2026-12-05 |
| `avitera_detail_house.html` | `https://www.avitera.lt/lt/nta/34305-namas` (a house in Katyciai, Silutes r. sav.; the tests read it with the district row changed to Kretinga, there is no Kretinga house ad on the site) | 2026-12-05 |
| `avitera_detail_house_klaipedos_r.html` | `https://www.avitera.lt/lt/nta/36937-namas-mazuriskiai-sv-valentino-g` (a new house in Mazuriskiai, Klaipedos r. sav.; same district change in the tests) | 2026-12-05 |
| `remax_index_house_kretinga.html` | `https://remax.lt/paieska?type=house-sell&region=16` (both cards, "Paieškos rezultatai: 2", no pager) | 2026-12-05 |
| `remax_index_land_kretinga.html` | `https://remax.lt/paieska?type=land-sell&region=16` (all 6 cards, "Paieškos rezultatai: 6", no pager) | 2026-12-05 |
| `remax_index_house_all_p1.html` | `https://remax.lt/paieska?type=house-sell` (3 of the 12 cards of page 1 of the nationwide list, 99 results, the page's own pager: current 1, next and last links) | 2026-12-05 |
| `remax_index_house_all_p9.html` | `https://remax.lt/paieska?type=house-sell&page=9` (all 3 cards of the last page, the pager with current 9 and no next or last link) | 2026-12-05 |
| `remax_index_land_empty.html` | `https://remax.lt/paieska?type=land-sell&region=32` (a district with no plot: "Paieškos rezultatai: 0" and "Skelbimų pagal Jūsų paieškos kriterijus neradome"; Kazlų Rūdos, not ours: Kretinga's lists were not empty) | 2026-12-05 |
| `remax_detail_house.html` | `https://remax.lt/namai-pardavimui/parduodamas-namas-kretingos-g-jokubavas-96-kv-m-ploto-91004` (a house in Jokūbavas: street, settlement, district, facts, features, description ending in the broker's name, job title, phone and e-mail, the static-map pin) | 2026-12-05 |
| `remax_detail_house_no_text.html` | `https://remax.lt/namai-pardavimui/parduodamas-namas-drumulio-g-drumulis-307-kv-m-ploto-85776` (a house in Drumulis with no description, only the feature list; 52 photos) | 2026-12-05 |
| `remax_detail_house_pakruojo.html` | `https://remax.lt/namai-pardavimui/parduodama-sodyba-pakruojo-rajone-megucioniu-kaime-104809` (a homestead of Pakruojo r. sav., whose page calls it "Namas": the other-district case) | 2026-12-05 |
| `remax_detail_plot.html` | `https://remax.lt/sklypai/parduodamas-sklypas-11-03-a-ploto-88936` (a plot in Kluonaliai, size "11.03 a", two features, a description ending in the broker's phone and name) | 2026-12-05 |
| `remax_detail_plot_no_street.html` | `https://remax.lt/sklypai/parduodamas-sklypas-zelviai-100-a-ploto-85891` (a plot in Želviai: the heading has no street; a description ending in the broker's name, job title, phone and e-mail) | 2026-12-05 |

The avitera fixtures (2026-12-05) are trimmed to the part of the page the spider reads: the ad's
`div.firsttbldiv1` (heading, facts, description tables, broker table) and its `a.skelbimas_photo`
anchors, or the list's cards and pager, in a minimal shell with the page's `<base href>`. Headers,
the search form, menus, footers and scripts are not kept. The broker table is kept because the spider
must not read it, with the name replaced by `Agentas Pavardenis`, the phones by `+370 600 00000` and
the e-mail by `agent@example.invalid`; the same replacement was applied to a phone number written
into a description. Everything else is the site's own text. 15 requests, 3 s or more apart, a
normal browser user agent.
| `ntkomanda_index_namai.html` | `https://ntkomanda.lt/paieska/namai-kotedzai` (the houses tab; trimmed to the printed count and a rebuilt payload, see below) | 2026-12-05 |
| `ntkomanda_index_sklypai.html` | `https://ntkomanda.lt/paieska/sklypai` (the plots tab, same trimming; none of its ads is in Kretinga district) | 2026-12-05 |
| `ntkomanda_detail_house.html` | `https://ntkomanda.lt/nt/namai-kotedzai/parduodamas-namas-kretingos-raj-darbenuose` (the district's one house, a reserved house in Darbėnai; the page's "similar ads" strip is kept) | 2026-12-05 |
| `ntkomanda_detail_sold.html` | `https://ntkomanda.lt/nt/namai-kotedzai/parduodamas-namas-su-zemes-skypu-palangoje` (a sold house in Palanga, "Namai soduose": the one sold ad page read; outside the district) | 2026-12-05 |
| `ntkomanda_detail_plot.html` | `https://ntkomanda.lt/nt/sklypai/parduodamas-15-a-zemes-sklypas-su-statybos-leidimu-nemirsetoje` (a plot in Nemirseta, Palanga: the district has no plot, so the one plot page read is outside it) | 2026-12-05 |
| `duprocentai_index_kretingos_r.html` | `https://duprocentai.lt/skelbimai/?state=kretingos-raj` (the district list: heading "(1)", one card, no pager) | 2026-12-05 |
| `duprocentai_index_empty.html` | `https://duprocentai.lt/skelbimai/?city=kretinga` (a search that found nothing: "(0)" and the `item-not-found` notice; a city filter, not the district's, the district's own list is not empty) | 2026-12-05 |
| `duprocentai_index_pager.html` | `https://duprocentai.lt/skelbimai/?type=sklypas` (page 1 of the plot list of the whole site: first 3 of 21 cards, heading "(49)", the page's own pager "1 2 3 next") | 2026-12-05 |
| `duprocentai_index_last.html` | `https://duprocentai.lt/skelbimai/page/3/?type=sklypas` (the last page, first 2 of its 7 cards, the page's own pager "prev 1 2 3" with no next) | 2026-12-05 |
| `duprocentai_detail_sodyba.html` | `https://duprocentai.lt/skelbimas/parduodama-autentiska-pajurio-stiliaus-sodyba-su-1-ha-namu-valdos-sklypu/` (the homestead of Kretinga district, Laukžemės k.; type terms Geoterminis šildymas, Namai pardavimui, Sodyba) | 2026-12-05 |
| `duprocentai_detail_plot.html` | `https://duprocentai.lt/skelbimas/parduodamas-zemes-ukio-sklypas-kelmes-r-sav-bumbuliuku-k/` (a plot ad in Kelmė district, reached through the unfiltered plot list: the district has no plot to save; the page has no state, no city and no map link) | 2026-12-05 |
| `duprocentai_search_form_types.html` | the search form's "Objekto tipas" select (16 options, slug and label, e.g. `namas-gyvenamasis` = "Namai nuomai"), cut from `https://duprocentai.lt/skelbimai/?state=kretingos-raj` (the page of `duprocentai_index_kretingos_r.html`), in a minimal shell; it settles which type terms are rent | 2026-12-05 |
| `arasnt_index_all.html` | `https://arasnt.lt/listings/skelbimai/` (the whole list: 17 cards, each trimmed to its `data-lmap` map data, thumbnail link and title link, and the page's own count of 17; 4 cards are in Kretinga district) | 2026-12-05 |
| `arasnt_index_empty.html` | `https://arasnt.lt/listing_location/03-kretinga/` (a location with no ad: "Nėra skelbimų" and a count of 0; trimmed to that block) | 2026-12-05 |
| `arasnt_detail_plot.html` | `https://arasnt.lt/skelbimai/parduodamas-4930-a-sklypas-kretingoje/` (a plot in Kretinga town, 5 photos, size in a line of the text) | 2026-12-05 |
| `arasnt_detail_plots_several.html` | `https://arasnt.lt/skelbimai/salia-palangos-parduodami-namu-valdos-sklypai/` (several plots in Kiauleikiai/Vydmantai, no size given) | 2026-12-05 |
| `arasnt_detail_plot_no_address.html` | `https://arasnt.lt/skelbimai/parduodamas-sklypas-prie-vydmantu-karjero/` (a plot whose page and card name no address; "Plotas – 2,17 ha" in the text and "Plotas 217 arų" in the theme's facts block; its address row holds only the broker's phone) | 2026-12-05 |
| `arasnt_detail_commercial.html` | `https://arasnt.lt/skelbimai/parduodamos-300-kv-irengtos-patalpos-vydmantuose/` (commercial premises in Vydmantai: a kind the spider skips) | 2026-12-05 |
| `arasnt_detail_cottage_klaipeda.html` | `https://arasnt.lt/skelbimai/parduodamas-125-kv-kotedzas-giruliuose/` (the only house-kind page of the site, a cottage in Giruliai, Klaipėda: "Plotas: 125 kv. m", "Aukštų skaičius: 1" in the text; tests put a Kretinga address into it) | 2026-12-05 |
| `arasnt_detail_flat_with_status.html` | `https://arasnt.lt/skelbimai/kotedzas-melnrageje-salia-juros-ir-misko/` (a flat in Klaipėda: the one page with a status link "Pardavimas", the theme's facts block "Plotas (m²) 244", "Kambarių skaičius 4", "Statybos metai 2002", "Namo tipas Mūrinis", the broker's phone and e-mail as links in the address row and a "Tel.:" line in the text) | 2026-12-05 |

The arasnt fixtures (2026-12-05) are verbatim slices of the pages in a minimal HTML shell: the
list keeps each card's opening tag (with `data-lmap`) and its two links; an ad page keeps the
category and status links, the heading, address row, price, gallery, fact rows, description and
map box, the broker's name and contact list, and the hidden `listing_id` input. Scripts, menus,
forms, the similar-ads strip and the footer are not kept. The broker's name, phone
(`+370 600 00000`, in `tel:` links too), e-mail (`agent@example.invalid`) and author link are
placeholders, and so is the phone in the flat's text line. Tests assert none reaches an item.

| `eaukcionai_index_kretinga_running.html` | `https://www.eaukcionai.lt/evs/pages/auctions.do?listType=1&page=0&estateType=1&municipality=127&stateType=PASKELBTA-IR-VYKSTA` (the spider's own start URL: 1 running lot, no pager) | 2026-12-05 |
| `eaukcionai_index_kretinga_held.html` | the same list with `stateType=IVYKUSIOS` (8 finished lots, among them one card with no photo and the finished cards' extra registration rows; no pager) | 2026-12-05 |
| `eaukcionai_index_empty.html` | the same list with `stateType=PASKELBTOS` (nothing announced: the form and "Pagal nurodytus kriterijus rezultatų nerasta.") | 2026-12-05 |
| `eaukcionai_index_pager_first.html` | `.../auctions.do?listType=1&page=0&estateType=1&stateType=PASKELBTA-IR-VYKSTA` (no municipality: page 1 of 47, first 3 of 20 cards, the page's own two pagers) | 2026-12-05 |
| `eaukcionai_index_pager_last.html` | the same list, `page=46` (the last page: first 3 of its 16 cards, the active page and the disabled "Kitas puslapis" link) | 2026-12-05 |
| `eaukcionai_detail_plot_share.html` | `https://www.eaukcionai.lt/evs/pages/auction.do?id=910701&number=910702` (the one running lot: a 1/6 share of a plot in Gintarai, a bailiff's second auction) | 2026-12-05 |
| `eaukcionai_detail_house.html` | `.../auction.do?id=910401&number=910402` (a finished bailiff's auction of a house in Abakai; state "Įvykusios") | 2026-12-05 |
| `eaukcionai_detail_building_and_land.html` | `.../auction.do?id=337492&number=336747` (a finished Turto bankas auction: an administrative building, yard structures and a plot, three objects; state "Įvykęs") | 2026-12-05 |
| `eaukcionai_detail_plot_kiti.html` | `.../auction.do?id=339020&number=338688` (a finished "Kiti aukcionai" lot: a state plot in Kretinga, no share; state "Įvykęs") | 2026-12-05 |
| `rinka_index_city_p1.html` | `https://www.rinka.lt/kretinga/nekilnojamojo-turto-skelbimai` (page 1 of 4: 12 of the town list's 43 cards, "Rasta 43", and the page's own pager) | 2026-12-05 |
| `rinka_index_city_p4.html` | `.../kretinga/nekilnojamojo-turto-skelbimai?page=4` (the last page: 7 cards, pager with `li.active` 4 and no later page) | 2026-12-05 |
| `rinka_index_district.html` | `https://www.rinka.lt/kretingos-r/nekilnojamojo-turto-skelbimai` (3 cards, "Rasta 3", no pager) | 2026-12-05 |
| `rinka_index_empty.html` | `.../kretingos-r/nekilnojamojo-turto-skelbimai/parduodami-namai` (a list with no ad: "Rasta 0 skelbimų" and "Skelbimų nerasta."; not a start URL, saved as the one empty list shape) | 2026-12-05 |
| `rinka_detail_house.html` | `.../skelbimas/parduodamas-namas-kretingoje-id-5012387` (house in Kretinga town, 2023-06-21; "Ką parduoda: Namą") | 2026-12-05 |
| `rinka_detail_house_part.html` | `.../skelbimas/strategiskai-patogioje-kretingos-raj-dalyje-padvariu-km-...-id-5002459` (part of a house in Padvariai, area "86.74"; "Ką parduoda: Dalį namo") | 2026-12-05 |
| `rinka_detail_cottage.html` | `.../skelbimas/parduodamas-butaskotedzas-kretingos-raj-raguviskiu-k-lanko-g-id-5036526` (titled "Butas/Kotedžas", "Ką parduoda: Kotedžą", Raguviškiai; the description's last line is a bare phone number) | 2026-12-05 |
| `rinka_detail_plot.html` | `.../skelbimas/sklypas-kretingoje-id-5079213` (plot in Kretinga, 2026-06-23, "Kaina galutinė"; ends with a "Kreiptis+<number>" line) | 2026-12-05 |
| `rinka_detail_plot_sodyba.html` | `.../skelbimas/isskirtine-sodyba-salia-misko-...-id-4964881` (a homestead filed under "Parduodami sklypai" with 792 ares, Balsiškiai) | 2026-12-05 |
| `rinka_detail_plot_klaipeda.html` | `.../skelbimas/parduodamas-21a-sklypas-namu-valdos-klaipedos-r-veivirzenu-gyvenviete-id-5042067` (listed under "Kretinga", "Miestas / Rajonas: Klaipėdos r. sav.", price "Nenurodyta") | 2026-12-05 |
| `rinka_detail_flat.html` | `.../skelbimas/parduodamas-butas-kretingoje-savanoriu-g-id-5014243` (category "Parduodami butai") | 2026-12-05 |
| `rinka_detail_rent.html` | `.../skelbimas/buto-nuoma-id-5057965` (category "Butų nuoma") | 2026-12-05 |
| `rinka_detail_house_related.html` | the page of `rinka_detail_house.html` with the page's "Kiti vartotojo skelbimai" block (`div#adsBlock`: the same seller's other ads, each with its own price) left in, cut from the raw download; the first 3 of its cards (75000, 90000 and 160000 euro) | 2026-12-05 |
| `naminta_index_houses_p1.html` | `https://www.naminta.lt/lt/paieskos-rezultatai` page 1 of the houses search (POST `select_tipe=11&select_savival=127`; first 3 of 25 cards, the filter echo and the page's own pager of 4 pages) | 2026-12-05 |
| `naminta_index_houses_last.html` | `.../paieskos-rezultatai/psl=4` of the same search (first 3 of its 9 cards; pager with page 4 active) | 2026-12-05 |
| `naminta_index_plots_p1.html` | page 1 of the plots search (`select_tipe=12`, first 3 of 25 cards, pager of 2 pages) | 2026-12-05 |
| `naminta_index_plots_last.html` | `psl=2` of the plots search (first 3 of its 22 cards; pager with page 2 active) | 2026-12-05 |
| `naminta_index_single.html` | the district's garden-houses search (`select_tipe=15`, 19 cards, first 3 kept): a list of fewer than a page, **no pager**; its echo says type 15 and the tests edit it to 11 | 2026-12-05 |
| `naminta_index_empty.html` | the district's premises search (`select_tipe=13`): the results heading over "Objektų nerasta"; echo type 13 (the tests edit it to 11) | 2026-12-05 |
| `naminta_detail_house.html` | `https://www.naminta.lt/lt/objektai/50721-namas-kretingsodis` (a garden house, "Namas pardavimui", 18 photos, "6.12 a.") | 2026-12-05 |
| `naminta_detail_sodyba.html` | `.../objektai/9189-sodyba` ("Sodyba pardavimui"; the text says half a house; 8 photos; no year or heating row) | 2026-12-05 |
| `naminta_detail_plot.html` | `.../objektai/46758-sklypas-lazdininkai` (a plot, "Namo statybai", no photo) | 2026-12-05 |
| `naminta_detail_plot_street.html` | `.../objektai/50774-sklypas-kretinga-laumes-g` (a plot with a street, "8.6 a.", price per are "1104.65 /a.") | 2026-12-05 |
| `naminta_detail_plot_photo.html` | `.../objektai/13195-sklypas` (an agricultural plot, "Žemės ūkiui", one photo) | 2026-12-05 |
| `facebook_group_signed_out.html` | `https://www.facebook.com/groups/2488585661395710/` signed out: the feed after the login prompt was closed (10 posts and 2 loading placeholders; 2 wanted, 1 flat with land, a homestead in Skuodas district, 3 not property, 1 unavailable, 1 "wanted" with no text, 1 rental) | 2026-12-04 |
| `facebook_group_variants.html` | made up, not fetched: 9 posts in the markup of the file above (a house and a plot for sale in the district, a rental, a wanted post, a homestead with "Kaina sutartinė" and a cut text, houses in Palanga, Kretingalė and on a Kretingos g. in Klaipėda, a house that names no place) | made up 2026-12-05 |
| `facebook_group_photos.html` | made up, not fetched (hand-made): 2 posts in the same markup for the avatar tests: one profile picture drawn as an svg `image`, one as an `img` inside a link to a profile, each post with one real photo; every address is on `example.invalid`, the name is the placeholder | made up 2026-12-05 |

The vakarurenta fixtures (2026-12-04) are trimmed to the part of the page the spider reads: the
`div.main-block` with the result cards or the one ad card (and, on the pager fixture, the page's own
pager), in a minimal HTML shell. The page header, the search form (which holds the agency's phone,
a CSRF token and a JSON street list), the footer and scripts are not kept. The broker's box is kept
because the spider must not read it, with the name replaced by `Agentas Pavardenis` and the phone by
`+370 600 00000` (`tel:+37060000000`); each ad page's photo thumbs are cut to the first three. The
descriptions and the agency's standing ad text at their end are the site's own, unchanged. The three
ad pages were one request each, with the spiders' user agent, 4 s apart (so was
`objektas_tipas=sodybos`, whose one card is the sodyba, not kept); the index fixtures are trimmed from
the two list pages saved the evening before. The files were grepped for the original broker name and
both phones. Raw downloads stay outside the repo.

| File | Page | Saved |
|------|------|-------|
| `ortusnt_index_kretingos_r.html` | `https://www.ortusnt.lt/state/kretingos-r/` (1 card, the Lazdininkai plot; "1 Objektas", no pager) | 2026-12-05 |
| `ortusnt_index_kretingos_m.html` | `https://www.ortusnt.lt/state/kretingos-m/` (1 card, the Kretinga town plot, marked sold; no pager) | 2026-12-05 |
| `ortusnt_index_pager_p1.html` | `https://www.ortusnt.lt/state/klaipedos-r/` (page 1 of 3: the first 3 of 10 cards, all Klaipeda district, "22 Objektai", the page's own pager) | 2026-12-05 |
| `ortusnt_index_pager_p3.html` | `https://www.ortusnt.lt/state/klaipedos-r/page/3/` (the last page: 2 cards, the pager with no "Next") | 2026-12-05 |
| `ortusnt_detail_plot.html` | `https://www.ortusnt.lt/property/zemes-ukio-paskirties-sklypas-lazdininku-k-sausdravu-g/` (the plot for sale in Kretinga district; ends with a similar-ads card marked PARDUOTAS, kept on purpose) | 2026-12-05 |
| `ortusnt_detail_plot_sold.html` | `https://www.ortusnt.lt/property/parduodamas-6-aru-sklypas-kretingoje-sb-zemaitija-salia-tvenkinio/` (Kretinga town, marked PARDUOTAS in the header label and the status row) | 2026-12-05 |
| `ortusnt_detail_house.html` | `https://www.ortusnt.lt/property/parduodamas-murinis-sodo-namas-su-nauju-stogu-ir-581-a-sklypu-dercekliuose/` (a "Namai" ad in **Klaipeda** district: the site had no house in Kretinga district; the tests rewrite its district to prove the house path; its description ends with a name, a phone and the agency's pitch) | 2026-12-05 |
| `ortusnt_detail_sodyba_sold.html` | `https://www.ortusnt.lt/property/parduodama-sodyba-klaipedos-rajone/` (a "Sodybos" ad in **Klaipeda** district with an empty address, marked sold; titled as a plot, typed as a homestead) | 2026-12-05 |

The ortusnt fixtures (2026-12-05) are trimmed to what the spider reads, in a minimal HTML shell: on
a list page the result count, the card list (`data-images`, `srcset` and the tool icons cut) and the
pager; on an ad page the title/price/label/address block, the detail rows, the description, the
address block, the agent box, the lightbox photos, one card of the page's own "similar ads" strip
(the first one marked sold, so a test can prove it is not read) and the `houzez_single_property_map`
script. The agent box and the "item-author" lines of the cards are kept because the spider must not
read them, with the agent's name replaced by `Agentas Pavardenis`, phones by `+370 600 00000`
(`tel:+37060000000`), the agency e-mail by `agent@example.invalid`, the agent's photo and LinkedIn
links by placeholders (the WhatsApp link is `#`). Phones and the agent's name inside descriptions
are replaced the same way. The 8 pages were one request each, 3 s or more apart; the files were
grepped for the agent's name and both phones. Raw downloads stay outside the repo.

The duprocentai fixtures (2026-12-05) are trimmed to the part of the page the spider reads: the
results block (`div.ere-archive-property`) of a list page, or the ad's `elementor-location-single`
container with the broker's box that follows it (kept because the spider must not read it), in a
minimal HTML shell. Scripts, styles, svg, the header, the search form and the footer are not kept, nor
the Elementor `data-settings`, `data-id` and `data-element_type` attributes. The broker's name is
replaced by `Agentas Pavardenis`, every phone by `+370 600 00000` (`tel:+37060000000`), the
broker's photo file name by `agent.jpg`, and the Google Maps API key in the map embed by `REDACTED`.
The Cloudflare-protected e-mail links keep the live shapes (`<a href="/cdn-cgi/l/email-protection"
class="__cf_email__" data-cfemail="HEX">[email&#160;protected]</a>` in the signature, the same
`/cdn-cgi/l/email-protection#HEX` as the href of the broker box's links); only the HEX differs, it
encodes `agent@example.invalid` (first byte the key, each byte after it a character XOR the key;
the tests decode it). The signature paragraph's job title and office address are made-up text
(`Pareigos`, `Pavyzdžio g. 1, Miestas`) in the live markup; the repo is public, so no real person's
title or address is kept. The descriptions and the agency's standing text are the site's own,
unchanged. The index
fixtures are cut to the first cards. Ten requests in all, 3 s apart, with a browser User-Agent; the
files were grepped for the original broker names, phones and the key. Raw downloads stay outside the
repo.

The Facebook group fixture (2026-12-04) comes from the one signed-out probe of the group
(`scrapers/recon/out/fb/`, outside the repo): its `div[role=feed]` only, with scripts, styles,
classes and SVG drawings removed and wrapper `div`s that hold one child collapsed. Every person's
name (posters, commenters, and the names inside "Veiksmai ... su šiuo <name> įrašu" and
"Pakomentavo <name>" labels) is `Agentas Pavardenis`; every profile link is
`https://www.facebook.com/profile.placeholder?...`; tracking tokens (`__cft__`) are `AZ_redacted`;
post, listing and comment ids are made up (`9000000000000001` to `...20`); photo URLs are made up
on the same CDN host; one street number was dropped. The posts' texts and the Marketplace
titles and prices are the posters' own. The file was grepped for every original name, `+370`,
`@`, `tel:` and any `facebook.com/` path other than groups, commerce and the placeholder.
`facebook_group_variants.html` is written by hand in the same markup; its contact line and
e-mail are the placeholders, and tests assert none reaches an item.

`realu_detail_house_reserved.html` keeps, unchanged, only what the spider reads: the `og:title`, the
first photo slide of the main gallery with the reservation sticker, the `h1.title` block, the
`.meta` rows, the "Pagrindinė informacija" and "Papildoma informacija" accordions. The wrapping
`div`s are the page's own classes, closed by hand. The broker block, banners, scripts, the
similar-ads strip and the rest of the gallery are not kept, so the file carries no name, phone or
e-mail (it was grepped for `tel:`, `+370`, `@` and the broker's name). The description is the
agency's own text. The raw download was kept outside the repo and deleted.

Sold and reserved markers in the other fixtures (no new file needed): `pamario_nt_detail_plot_gargzdai.html`
has the "Parduotas" badge; `capital_index_kretinga.html` and `capital_index_plots_kretinga.html` each
have reserved cards (`realty-status-reserved`, `.realty-label.active` "Rezervuota");
`skelbiu_index_kretinga_p1.html` has one reserved card (the flat `86968032`, `.reserved-icon`); the
domoplius pages carry `isReserved: false`.

The plot fixtures (2026-11-21) are trimmed and redacted the same way as the house fixtures of their
site: agents, brokers and managers are `Agentas Pavardenis` (`Agentą Pavardenį` in a sentence),
phones `+370 600 00000` (`tel:+37060000000` on capital cards), emails `agent@example.invalid`, broker
photos `.../redacted.jpg`, a Google Maps key `REDACTED`; the domoplius `contact` block and index
`seller` values are `REDACTED` as before. Raw downloads were kept outside the repo, and each file
was grepped for the original names, phones and emails.

The agency fixtures (all but domoplius) are trimmed to the part of the page the spider reads
(cards, the specs table, the description, the contact box that must NOT be read) and redacted
by replacing, with the same text everywhere: agent names with `Agentas Pavardenis`, phones
with `+370 600 00000`, emails with `agent@example.invalid`, broker photo URLs with
`.../redacted.jpg`, and a Google Maps API key with `REDACTED`. Raw downloads were kept outside
the repo and deleted. The agency name and the advertiser's own listing text are unchanged.

How the domoplius fixtures differ from the live pages:

- Trimmed to a minimal HTML shell around `div#app[data-page]`, the only thing the spider reads.
  Inside the JSON, props the spider does not use (navigation, SEO blocks, chat, footer links)
  are dropped. The listing data (`properties`, `pagination`, `property`) is unchanged.
- Redacted: every seller name in the index (`seller`) is `REDACTED`; the listing page's
  `contact` block (name, phone, email, logo, website, profile) is replaced with `REDACTED`,
  `+370 600 00000` and `redacted@example.invalid`. Tests assert none of those values reach an item.
- The listing description is the advertiser's own text and carries no phone number or name.

- alio and skelbiu fixtures are trimmed the same way, to the sections the spider reads (title,
  price, fact rows, description, location, JSON-LD with at most 5 photo URLs; for index pages
  the result cards and pager). The seller blocks (`.av2-contact`, `.user-card`, contact
  buttons) are not kept. Phone numbers in descriptions are `+370 600 00000`, emails
  `agent@example.invalid`, a broker's name and social link are placeholders, a broker's licence
  number and web address are zeros and `example.invalid`, and the timber seller's map point is
  a generic Vilnius coordinate. Tests assert the placeholders are removed by `ScrubPipeline`.

To add a fixture: fetch one page politely (one request, the project user agent), keep
`div#app[data-page]`, replace every name, phone, email and logo URL, and grep the file for the
original values before committing.

Realu and Capital fixtures (2026-11-16):

- Trimmed to the parts the spiders read (search form, card list, facts, description, photos);
  scripts, banners, navigation and similar-ad strips are dropped.
- The broker block of each detail page was replaced, not redacted in place: `Agentas Pavardenis`,
  `+370 600 00000`, `agent@example.invalid`. The card `tel:` links in the Capital index are
  `tel:+37060000000`. The Capital description's closing "contact <name> <phone>" line carries the
  same placeholders. Tests assert none of these reach an item.
- `realu_detail_house.html` adds one synthetic "similar ads" anchor (`estate_999999`) to test that
  photos from other listings are not picked up.
- `realu_estates_p1.json` keeps the real `total`/`last_page` (110 houses, 4 pages) with 10 cards.

The kampas fixtures (2026-12-05) are trimmed to what the spider reads: the result list with three
cards in full, the count line, the page line and the pager on list pages; the heading, breadcrumb,
fact rows, description, feature list and the `ld+json` block on ad pages. The last page of the
house list and the one-page homestead list also keep every other card as its link only, so the
page's own count can be reached; page 1 of the house list was saved with 3 of its 18 cards, and
the tests that need them all add 15 link-only cards with made-up ids. The `__NUXT_DATA__` block
of an ad page is rebuilt by hand, not trimmed: it holds the keys the spider reads, checked against
the real block (several hundred entries, with `status` and `dealStatus` pointing at one value).
The broker card and the `ld+json` seller are kept because the spider must never read them, with
the name replaced by `Agentas Pavardenis`, the agency by `Agentūra`, the phone by
`+370 600 00000` and the e-mail by `agent@example.invalid`. The test file's
`SeenOnTheCrawlTest` cases are these pages with one fact row replaced by a row the proving crawl
of 2026-12-05 stored (hectares, "nenurodyta", "Nėra aprašymo", heating, energy class): the rows
are real, the pages around them are not those ads' own.

NT Komanda fixtures (2026-12-05):

- The ad pages are the `<main>` of the real page (header and footer are not kept), icons and
  inline styles stripped, and only the first three photos of the ad (the first stays repeated, as
  on the page); the "similar ads" strip is kept so a test can prove its photos are not read. The
  broker's box is kept but redacted: `Agentas Pavardenis`, `+370 600 00000`, `tel:+37060000000`,
  `agent@example.invalid`; the broker's photo is removed. Tests assert none of these reach an item.
- The list fixtures are not saved pages: a real list page is 3 MB (the whole agency in its
  payload). They keep the printed count in the page's own markup (`N<!-- --> <!-- -->skelbimai`,
  twice) and the payload row as the page sends it (`self.__next_f.push([1,"..."])`, split in two
  chunks), rebuilt from the real entries with only the keys the spider reads (id, slug, title,
  type, city, place, district, street, price, areas, rooms, floors, year, status, pin). Entries:
  the houses tab holds 5 real houses (one in Kretingos raj. sav., two sold in Palanga, two in the
  Klaipeda area), plus a flat in Kretingos m. sav., a flat in Klaipeda and a plot, as the real
  payload holds every type; the count is 5 where the real page said 63. The plots tab holds 3 real
  plots (all in Palanga), a house and a flat, count 3 where the real page said 11. Tests change
  a count or a `city` in these to test the walk end and the district.

The eaukcionai fixtures (2026-12-05) are trimmed to what the spider reads: the `<main>` of an ad page
(the lot's rows, every `div.product_desc` object, the one `auction.id` line; scripts, breadcrumb, map
slider and thumbnail strips are dropped) and, for a list, the search form's own tag, the pagers and
the result cards (or the "no results" message), and the form's selects `estateType`, `stateType`
and `municipality` as the site drew them (the spider checks them against the start URL; the other
filters and the page chrome are not kept). People are replaced, not redacted in place: the executor's / organiser's contact box (a bailiff's
name, office, phone and e-mail, or a Turto bankas / state agency contact person) is one box with
`Agentas Pavardenis`, `+370 600 00000` and `agent@example.invalid`; so are the owners row
("Savininkai": a private person, or "Lietuvos Respublika, 111105555", kept), the viewing text and the
agreements row (which named staff with phone and e-mail), and the payment-terms row (the organiser's
bank account) is dropped. Tests assert none of these reach an item. The bailiff / organiser box of
the Turto bankas and "Kiti aukcionai" pages (a "Kontaktinis asmuo" and an "Organizatorius" block) is
therefore the same one box in the fixtures: the kind of organiser is read from the state labels, which
are kept. The three finished lots are used as running ones by the tests, which change only the state
label ("Įvykusios" / "Įvykęs" to "Vykstančios"); no announced or running house lot was on the site.
The sales of private debtors carry made-up property data too (the repository is public): streets and
house or flat numbers are "Pavyzdžio g. N", the registry unique numbers are `4400-0000-000N`, the
cadastral number is `0000/0000:000`, and the auction ids and lot numbers are 91xxxx; the district and
the settlement are kept so the district check is still tested. Lots of the state and Turto bankas keep
their real ids.
Nine single requests in all, 5 s or more apart, with a browser user agent.

The rinka fixtures (2026-12-05) are trimmed to what the spider reads. An ad page keeps the page's
own `section` from the breadcrumb to the end of the photo gallery and the seller's box (the box is
kept because the spider must not read it); the header, the filter form, the footer, the "similar
ads" strips, the scripts and the report form are dropped. An index page keeps the `ads-listing`
section (breadcrumb, result count, cards) and the page's own count and pager below it. Redacted:
the agent's name (in the description's signature and in the seller's box) is `Agentas Pavardenis`
or `Agentas`, every phone number is `+370 600 00000` (the seller's phone button
`data-number="37060000000"`), the agent's e-mail is `agent@example.invalid` (the page served it
obfuscated, as a Cloudflare e-mail link), the agent's website is `www.example.invalid`, the
seller's profile id is 1. The masked call button ("+3706... rodyti visą") and the poster's
member-since date ("Nuo 2020 01 01") are placeholders too (the page served the first digits of the
real number and the real date). The files were grepped for the original names and numbers. 24 requests
were made to the site for the recon (3 s or more apart); raw downloads stay outside the repo.

The naminta fixtures (2026-12-05) are trimmed to the part of the page the spider reads: the head script
that echoes the filter (`session_area`, `session_city`, `session_street`, `session_miesto_rajon`,
`nta_type_search`, kept verbatim) and the `div.main_container` (the result cards cut to the first three
and the pager, or the ad's info block and the similar-ads strip) in a minimal HTML shell, with the
footer's copyright line on the list pages (the closing markup `is_last_page` looks for). The page
header, the search form (about 100 option lists) and the other scripts are not kept. A card image name
that began like a mobile number was replaced by `sklypas-nuotrauka-1` (the spider never reads card
images). The tests pad the three cards to a full page of 25 where a rule needs one. The broker's box of each ad page is kept because the spider must not
read it, with the name replaced by `Agentas Pavardenis`, the phone by `+370 600 00000` and the e-mail by
`agent@example.invalid`. The descriptions are the site's own, unchanged. The files were grepped for the
original broker names, phones and e-mails. The searches were a POST of the site's own form plus its
redirect and a cookie jar, 3 s apart; raw downloads stay outside the repo.

The remax fixtures (2026-12-05) are trimmed to what the spider reads: on list pages the count line,
the cards of `div.items-list` and the pager, in a minimal shell; on ad pages the heading and
breadcrumb, the gallery's full-size links and the static-map slide (the small thumbnails, which
only repeat the photos, are cut), the price, the type line, the attribute table, the description and
the feature list, and the broker's box, which the spider must never read. Every broker name is
`Agentas Pavardenis`, every phone `+370 600 00000`, every e-mail `agent@example.invalid`, the broker's
profile link `/brokeriai/agentas-pavardenis` and picture `example.invalid`, the phone button's
`data-broker-record-id` `0` (the site's internal record id was a handle to a real broker); the contact form, which
holds a reCAPTCHA, is not kept, and the favourite link's own id is dropped. The files were grepped
for every original name, phone and e-mail. 12 requests in all, 3 s or more apart, a normal browser
user agent. A throwaway script outside the repo built them from the saved pages. One more run,
of the spider over the five unredacted ad pages (kept outside the repo, not part of the tests),
found none of the original names, phones or e-mails in any item.

The savasbustas fixtures (2026-12-05) are real pages, trimmed to what the spider reads. Ad pages:
the gallery tag (first 4 photos, no `srcset`), the heading block, the spec grids, the description,
the feature list and the `listing-meta` id, the broker card (kept because the spider must never read
it) and the three `var` lines of the map script (the page's Google Maps key is dropped); the reserved
page also keeps its "similar ads" block, with a sold card. List pages: the count line, the ItemList
block, the cards (3 of 12 on the two unfiltered pages, with the count and the pager as the site
drew them) and the pager. Names are `Agentas Pavardenis`, phones `+370 600 00000`, e-mails
`agent@example.invalid`, licence numbers `0000000`, broker photos a placeholder path, the broker
card's role line `NT brokerė` (the site's real one named one person's post).
`savasbustas_detail_sodai/namai/sodyba` are the three records of one object (ids 756, 132, 130),
`savasbustas_detail_plot` and `_plot_twin` the two of one plot (174, 310),
`savasbustas_detail_plateliai` a homestead with no `Tipas` row and a street-less address (117),
`savasbustas_detail_reserved` a reserved house of Šiaulių r. (134). `savasbustas_index_empty` is the
district's rentals list, empty that day. The tests change these pages by hand for what the site was
not seen to do (a last page with a pager, a count that is not reached, a sold badge, other kinds).
