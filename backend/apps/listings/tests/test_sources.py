"""The source registry: one typed list of every site we scan (pure Python; only the
run_spider checks at the end use the DB)."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from apps.listings.models import Listing
from apps.listings.sources import (
    MIN_DELAY_S,
    PROPERTY_TYPES,
    SCAN_AREA,
    SOURCES,
    FetchMode,
    Kind,
    Schedule,
    Source,
    State,
    Target,
    crawl_command,
    get_source,
    oxylabs_configured,
    scheduled_sources,
)

LISTING_SPIDERS = {
    "aruodas",
    "realu",
    "domoplius",
    "alio",
    "skelbiu",
    "rasknt",
    "capital",
    "meguvosbustas",
    "pamario-nt",
    "ntseptynetas",
    "alginosnt",
    "kretingosskelbimai",
    "vakarurenta",
    "kampas",
    "avitera",
    "ntkomanda",
    "ortusnt",
    "duprocentai",
    "arasnt",
    "eaukcionai",
    "rinka",
    "naminta",
    "remax",
    "savasbustas",
    "facebook",
}
GOV_SPIDERS = {"infostatyba", "tpdris"}
NOT_BUILT = {
    "ntseptynetas",  # no listings on the site (#14): a note in the registry, no spider
}

# No spider on purpose: the site's data is behind a login (#13).
NEEDS_LOGIN = {"rasknt"}

# T14: plain-HTTP, single-feed sources with a for-sale land-plot target beside the houses.
# Plot start URLs as verified on 2026-11-21.
PLOT_START_URLS = {
    "domoplius": "https://domoplius.lt/skelbimai/sklypai/kretinga",
    "realu": "https://www.realu.lt/nekilnojamasis-turtas/pirkti/sklypas/kretingos-r-sav",
    "capital": "https://www.capital.lt/lt/nekilnojamas-turtas/pirkti/kretingos-r-sav/sklypai",
    "meguvosbustas": "https://meguvosbustas.lt/paieska",
    "pamario-nt": "https://www.pamario-nt.lt/lt/kretinga/sklypai-",
    "alginosnt": "https://alginosnt.lt/search?itemType=sklypas&region=25",
    "vakarurenta": "https://vakarurenta.lt/nt?paieska=1&savivaldybe_id=20",
    "kampas": "https://www.kampas.lt/sklypai-kretingoje",
    "avitera": "https://www.avitera.lt/lt/sklypai-zeme/psl=1",
    "ntkomanda": "https://ntkomanda.lt/paieska/sklypai",
    # Two lists, the site's own places for Kretinga: the town and the district's villages.
    "ortusnt": (
        "https://www.ortusnt.lt/state/kretingos-m/",
        "https://www.ortusnt.lt/state/kretingos-r/",
    ),
    "duprocentai": "https://duprocentai.lt/skelbimai/?state=kretingos-raj",
    "arasnt": "https://arasnt.lt/listings/skelbimai/",
    "eaukcionai": (
        "https://www.eaukcionai.lt/evs/pages/auctions.do?listType=1&page=0&estateType=1"
        "&municipality=127&stateType=PASKELBTA-IR-VYKSTA"
    ),
    # Two whole real-estate lists (the town's entry and the district's), walked by both scans.
    "rinka": (
        "https://www.rinka.lt/kretinga/nekilnojamojo-turto-skelbimai",
        "https://www.rinka.lt/kretingos-r/nekilnojamojo-turto-skelbimai",
    ),
    "naminta": "https://www.naminta.lt/lt/zemes-sklypai?select_tipe=12&select_savival=127",
    "remax": "https://remax.lt/paieska?type=land-sell&region=16",
    "savasbustas": "https://www.savasbustas.lt/objektai/sklypai/kretingos-rajone",
    # One group page holds both; the spider sorts the posts (registered off).
    "facebook": "https://www.facebook.com/groups/2488585661395710/",
}
PLOT_SOURCES = set(PLOT_START_URLS)
# Built, and off: switched on only after a real crawl's rows were read and the spider was
# audited by someone who did not build it (round 5, 5 Dec 2026). eaukcionai stays here until
# the owner decides how auction lots are shown.
BUILT_NOT_YET_ENABLED = {
    "ntkomanda",
    "ortusnt",
    "duprocentai",
    "arasnt",
    "eaukcionai",
    "rinka",
    "naminta",
    "remax",
    "savasbustas",
    "facebook",  # off until the owner signs in and switches it on himself
}
# Plot sources read in a browser from a feed of mixed posts: not plain, not single-kind.
BROWSER_READ_PLOT_SOURCES = {"facebook"}

# Issue #6 starting table: fetch mode per site; pamario-nt and ntseptynetas honour a
# 10 s robots Crawl-delay.
FETCH_MODES = {
    "aruodas": FetchMode.PLAYWRIGHT,
    "realu": FetchMode.PLAIN,
    "domoplius": FetchMode.PLAIN,
    "alio": FetchMode.CURL_CFFI,
    "skelbiu": FetchMode.CURL_CFFI,
    "rasknt": FetchMode.PLAIN,
    "capital": FetchMode.PLAIN,
    "meguvosbustas": FetchMode.PLAIN,
    "pamario-nt": FetchMode.PLAIN,
    "ntseptynetas": FetchMode.PLAIN,
    "alginosnt": FetchMode.PLAIN,
    "kretingosskelbimai": FetchMode.PLAIN,
    "vakarurenta": FetchMode.PLAIN,
    "kampas": FetchMode.PLAIN,
    "avitera": FetchMode.PLAIN,
    "ntkomanda": FetchMode.PLAIN,
    "ortusnt": FetchMode.PLAIN,
    "duprocentai": FetchMode.PLAIN,
    "arasnt": FetchMode.PLAIN,
    "eaukcionai": FetchMode.PLAIN,
    "rinka": FetchMode.PLAIN,
    "naminta": FetchMode.PLAIN,
    "remax": FetchMode.PLAIN,
    "savasbustas": FetchMode.PLAIN,
    "facebook": FetchMode.PLAYWRIGHT,
    "infostatyba": FetchMode.PLAYWRIGHT,
    "tpdris": FetchMode.PLAYWRIGHT,
}


def _by_kind(kind: Kind) -> set[str]:
    return {s.spider for s in SOURCES if s.kind == kind}


class TestRegistryContents:
    def test_listing_sources(self):
        assert _by_kind(Kind.LISTING) == LISTING_SPIDERS

    def test_gov_sources(self):
        assert _by_kind(Kind.GOV) == GOV_SPIDERS

    def test_spiders_are_unique(self):
        spiders = [s.spider for s in SOURCES]
        assert len(spiders) == len(set(spiders))

    @pytest.mark.parametrize("source", SOURCES, ids=lambda s: s.spider)
    def test_every_source_is_fully_configured(self, source: Source):
        assert source.label.strip()
        assert source.start_urls
        assert all(url.startswith("https://") for url in source.start_urls)
        assert isinstance(source.fetch_mode, FetchMode)
        assert source.delay_s >= MIN_DELAY_S
        assert isinstance(source.schedule, Schedule)
        assert isinstance(source.enabled, bool)
        assert all(isinstance(v, str) for v in source.spider_args.values())

    def test_fetch_modes_follow_issue_6(self):
        assert {s.spider: s.fetch_mode for s in SOURCES} == FETCH_MODES

    def test_crawl_delay_sites_wait_10_seconds(self):
        assert get_source("pamario-nt").delay_s == 10
        assert get_source("ntseptynetas").delay_s == 10

    def test_unbuilt_spiders_are_registered_but_disabled(self):
        unbuilt = {s.spider for s in SOURCES if not s.built}
        assert unbuilt == NOT_BUILT | NEEDS_LOGIN
        for spider in NOT_BUILT:
            source = get_source(spider)
            assert source.enabled is False
            assert source.state == State.NOT_BUILT

    def test_login_walled_sources_have_no_spider_and_say_why(self):
        assert {s.spider for s in SOURCES if s.needs_login} == NEEDS_LOGIN
        for spider in NEEDS_LOGIN:
            source = get_source(spider)
            assert not source.built and not source.enabled
            assert source.state == State.NEEDS_LOGIN
            assert "login" in source.note.lower()

    def test_realu_and_capital_are_built_and_on_the_schedule(self):
        for spider in ("realu", "capital"):
            source = get_source(spider)
            assert source.built and source.enabled
            assert source.state == State.SCHEDULED
        assert get_source("realu").target("house").start_urls == (
            "https://www.realu.lt/nekilnojamasis-turtas/pirkti/namas/kretingos-r-sav",
        )
        assert get_source("capital").target("house").start_urls == (
            "https://www.capital.lt/lt/nekilnojamas-turtas/pirkti/kretingos-r-sav/namai",
        )

    def test_rekvizitai_is_not_a_source(self):
        for source in SOURCES:
            text = " ".join((source.spider, source.label, *source.start_urls)).lower()
            assert "rekvizitai" not in text

    def test_facebook_is_one_group_registered_off(self):
        # Facebook's terms forbid automated collection: built, but the owner switches it on.
        facebook = [s for s in SOURCES if "facebook" in " ".join(s.start_urls)]
        assert [s.spider for s in facebook] == ["facebook"]
        source = get_source("facebook")
        assert source.built and not source.enabled
        assert source.mixed_feed
        assert source.spider_args["max_pages"] == "1"
        assert source.delay_s >= 30

    def test_facebook_stays_off_until_a_rule_for_feed_sources_exists(self):
        # Besides the owner's own decision: a feed has no last page, so every scan ends cut.
        # A scan with no sale among the newest posts is then recorded "empty" (two in a row
        # message the owner) and /scans shows the scan-cap warning every day. Whoever switches
        # this source on builds that rule first, and then changes this test.
        source = get_source("facebook")
        assert not source.enabled and source not in scheduled_sources()
        assert "rule for feed sources" in source.note

    def test_property_types_mirror_listing_model(self):
        assert set(PROPERTY_TYPES) == set(Listing.PropertyType.values)


class TestKretingaHousesScope:
    def test_scan_area_is_kretinga_district_and_criteria_villages(self):
        assert SCAN_AREA.slug == "kretinga"
        assert SCAN_AREA.municipality == "Kretingos r. sav."
        assert {
            "Kretinga",
            "Dupulčiai",
            "Klonaičiai",
            "Jakubavai",
            "Raguviškiai",
            "Kartena",
        } <= set(SCAN_AREA.places)

    @pytest.mark.parametrize(
        "source", [s for s in SOURCES if s.kind == Kind.LISTING], ids=lambda s: s.spider
    )
    def test_listing_sources_scan_kretinga_houses_for_sale(self, source: Source):
        expected = ["house", "plot"] if source.spider in PLOT_SOURCES else ["house"]
        assert [t.property_type for t in source.targets] == expected
        assert source.spider_args["region"] == "kretinga"

    def test_domoplius_keeps_its_site_vocabulary(self):
        args = get_source("domoplius").crawl_args(get_source("domoplius").target("house"), {})
        assert args["property_type"] == "namai"
        assert args["region"] == "kretinga"

    def test_gov_sources_have_one_untyped_target(self):
        for spider in GOV_SPIDERS:
            assert [t.property_type for t in get_source(spider).targets] == [""]

    def test_active_targets_follow_switched_on_property_types(self):
        domoplius = get_source("domoplius")
        assert [t.property_type for t in domoplius.active_targets(["house"])] == ["house"]
        assert [t.property_type for t in domoplius.active_targets(["plot"])] == ["plot"]
        assert [t.property_type for t in domoplius.active_targets(["house", "plot"])] == [
            "house",
            "plot",
        ]
        assert domoplius.active_targets(["flat"]) == ()
        # Gov sources are not split by property type: always scanned.
        assert len(get_source("tpdris").active_targets(["flat"])) == 1

    def test_unknown_property_type_is_rejected(self):
        with pytest.raises(ValueError, match="bogus"):
            get_source("domoplius").active_targets(["bogus"])


class TestLocalAgencySources:
    """#14: the five small local sources."""

    @pytest.mark.parametrize(
        "spider", ["meguvosbustas", "pamario-nt", "alginosnt", "kretingosskelbimai"]
    )
    def test_agency_spiders_are_built_and_scheduled(self, spider):
        source = get_source(spider)
        assert source.built and source.enabled
        assert source.state == State.SCHEDULED
        assert source.fetch_mode == FetchMode.PLAIN

    def test_ntseptynetas_has_no_spider_because_the_site_has_no_listings(self):
        source = get_source("ntseptynetas")
        assert source.state == State.NOT_BUILT
        assert "no property listings" in source.note.lower()

    def test_alginosnt_starts_at_the_district_filter_not_the_text_search(self):
        # "search=Kretinga" also returns Kretingale (Klaipeda district); region=25 is Kretingos r.
        urls = get_source("alginosnt").start_urls  # the house and the plot target
        assert len(urls) == 2
        for url in urls:
            assert "region=25" in url and "search=" not in url

    def test_vakarurenta_walks_one_district_search_for_both_scans(self):
        # savivaldybe_id=20 is Kretingos r. sav.; the site ignores the filter without paieska=1.
        # No objektas_tipas: a walk per kind ends "empty" for every kind the district has no ad
        # of, and a target with such a walk never has its removed ads told. The ad page's own
        # heading says what the object is.
        source = get_source("vakarurenta")
        district = "https://vakarurenta.lt/nt?paieska=1&savivaldybe_id=20"
        assert source.target("house").start_urls == (district,)
        assert source.target("plot").start_urls == (district,)
        assert source.built and source.enabled

    def test_avitera_walks_its_lists_twice_a_week(self):
        # No district filter a URL can carry: the spider opens every ad and the ad page's own
        # district row decides. The pager `psl=N` is a path part, so the plot list is registered
        # as its page 1. Twice a week: a scan opens every ad of the agency.
        source = get_source("avitera")
        assert source.target("house").start_urls == (
            "https://www.avitera.lt/lt/namai_klaipedoje",
            "https://www.avitera.lt/lt/sodai-sodybos",
        )
        assert source.target("plot").start_urls == ("https://www.avitera.lt/lt/sklypai-zeme/psl=1",)
        assert source.built and source.enabled
        assert source.state == State.SCHEDULED
        assert source.schedule.day_of_week == "mon,thu"

    def test_duprocentai_walks_the_one_district_list_for_both_scans(self):
        # state=kretingos-raj is the site's own "Savivaldybė" filter. No type=: a walk per type
        # ends "empty" for every type the district has no ad of, and the ad page's own type
        # terms say what each ad is. Off until the lead has read the proving crawl.
        source = get_source("duprocentai")
        district = "https://duprocentai.lt/skelbimai/?state=kretingos-raj"
        assert source.target("house").start_urls == (district,)
        assert source.target("plot").start_urls == (district,)
        assert source.built and not source.enabled

    def test_rinka_walks_the_town_and_district_lists_for_both_scans(self):
        # "Kretinga" and "Kretingos r." are two city entries of the site; posters pick one, and
        # the town's holds ads of villages of the district. Both whole real-estate lists, not
        # the category lists: most of those are empty, and a scan with an empty walk is never
        # complete. The ad page's own category and district row decide what is kept.
        source = get_source("rinka")
        lists = (
            "https://www.rinka.lt/kretinga/nekilnojamojo-turto-skelbimai",
            "https://www.rinka.lt/kretingos-r/nekilnojamojo-turto-skelbimai",
        )
        assert source.target("house").start_urls == lists
        assert source.target("plot").start_urls == lists
        assert source.built and not source.enabled
        assert source.state == State.PAUSED
        assert not source.mixed_feed
        # a schedule slot no other source holds
        assert [s.spider for s in SOURCES if s.schedule == source.schedule] == ["rinka"]

    def test_naminta_sends_the_district_form_for_each_scan(self):
        # The site filters by a POST form kept in the session: a start URL names the form's
        # fields (select_tipe 11 "Namai", 12 "Žemės sklypai"; select_savival 127 is Kretingos r.
        # sav.) and the spider posts them. Built, not yet switched on.
        source = get_source("naminta")
        base = "?select_tipe={}&select_savival=127"
        assert source.target("house").start_urls == (
            "https://www.naminta.lt/lt/namai" + base.format(11),
        )
        assert source.target("plot").start_urls == (
            "https://www.naminta.lt/lt/zemes-sklypai" + base.format(12),
        )
        assert source.built and not source.enabled

    def test_kretingosskelbimai_starts_at_house_sub_categories(self):
        urls = get_source("kretingosskelbimai").start_urls
        assert [u.rsplit("/", 1)[1] for u in urls] == ["namai", "sodybos"]


class TestScheduling:
    def test_enabled_sources_are_the_scheduled_ones(self):
        assert {s.spider for s in scheduled_sources()} == {s.spider for s in SOURCES if s.enabled}
        assert all(s.state == State.SCHEDULED for s in scheduled_sources())

    def test_aruodas_is_paused_without_oxylabs_credentials(self):
        # scripts/wt.sh blanks the credentials: aruodas (PerimeterX, #15) is off the schedule.
        source = get_source("aruodas")
        assert source.built and not source.enabled
        assert source.state == State.PAUSED
        assert source.note

    def test_oxylabs_needs_both_credentials(self):
        assert oxylabs_configured({"OXYLABS_USERNAME": "u", "OXYLABS_PASSWORD": "p"})
        for environ in (
            {},
            {"OXYLABS_USERNAME": "u"},
            {"OXYLABS_USERNAME": "u", "OXYLABS_PASSWORD": " "},
        ):
            assert not oxylabs_configured(environ)

    def test_alio_and_skelbiu_are_back_on_the_schedule(self):
        # repaired in #12: Kretinga-only URLs, listing-link patterns from recon
        for spider in ("alio", "skelbiu"):
            source = get_source(spider)
            assert source.built and source.enabled
            assert source.state == State.SCHEDULED
            assert source.fetch_mode == FetchMode.CURL_CFFI

    def test_skelbiu_reads_past_the_old_page_cap_slowly(self):
        # Six scans in a row stopped at 10 pages (2026-11-26): more pages, a longer gap
        # between requests, and the time that takes.
        source = get_source("skelbiu")
        assert int(source.spider_args["max_pages"]) >= 25
        assert source.delay_s >= 6
        assert source.timeout_s >= 7200

    def test_tpdris_runs_weekly(self):
        assert get_source("tpdris").schedule == Schedule(hour=4, minute=0, day_of_week="sun")

    def test_every_source_has_a_slot_of_its_own(self):
        # One worker runs one crawl at a time; a slot of its own keeps the order of the morning
        # readable and two builders from picking the same minute.
        slots = [(s.schedule.hour, s.schedule.minute) for s in SOURCES if s.built]
        assert len(slots) == len(set(slots))

    def test_schedule_renders_as_cron(self):
        assert str(Schedule(hour=6, minute=5)) == "5 6 * * *"
        assert Schedule(hour=4, day_of_week="sun").crontab_kwargs() == {
            "minute": 0,
            "hour": 4,
            "day_of_week": "sun",
        }


class TestCrawlCommand:
    def test_forwards_registry_args_target_and_delay(self):
        source = get_source("pamario-nt")
        cmd = crawl_command(source, source.target("house"), {})
        assert cmd[:3] == ["scrapy", "crawl", "pamario-nt"]
        assert cmd[3:5] == ["-s", "DOWNLOAD_DELAY=10"]
        pairs = [cmd[i + 1] for i, part in enumerate(cmd) if part == "-a"]
        assert "region=kretinga" in pairs
        assert "target=house" in pairs

    def test_overrides_win_over_registry_args(self):
        source = get_source("domoplius")
        cmd = crawl_command(source, source.target("house"), {"max_pages": 1})
        pairs = [cmd[i + 1] for i, part in enumerate(cmd) if part == "-a"]
        assert "max_pages=1" in pairs
        assert "max_pages=10" not in pairs

    def test_gov_crawl_has_no_target_arg(self):
        source = get_source("infostatyba")
        cmd = crawl_command(source, source.target(None), {})
        pairs = [cmd[i + 1] for i, part in enumerate(cmd) if part == "-a"]
        assert pairs == ["max_pages=20"]

    def test_rejects_arg_names_scrapy_cannot_take(self):
        source = get_source("domoplius")
        with pytest.raises(ValueError, match="argument name"):
            crawl_command(source, source.target("house"), {"bad name": "x"})


def _pairs(cmd: list[str]) -> list[str]:
    return [cmd[i + 1] for i, part in enumerate(cmd) if part == "-a"]


def _with_plot_target(target_sets) -> set[str]:
    """Spiders whose target set (one per source, in SOURCES order) holds a plot target."""
    return {
        source.spider
        for source, targets in zip(SOURCES, target_sets, strict=True)
        if any(t.property_type == "plot" for t in targets)
    }


class TestPlotTargets:
    """T14: land plots are a target beside the houses, built but off until switched on."""

    def test_plot_sources_are_the_plain_single_feed_ones(self):
        assert _with_plot_target(s.targets for s in SOURCES) == PLOT_SOURCES
        # Every plot source but the browser-read ones is a plain, single-kind feed. The exemption
        # is by name: a built-but-off source is still checked.
        for spider in PLOT_SOURCES - BROWSER_READ_PLOT_SOURCES:
            source = get_source(spider)
            assert source.fetch_mode == FetchMode.PLAIN
            assert not source.mixed_feed
        for spider in PLOT_SOURCES:
            source = get_source(spider)
            assert source.built and (source.enabled or spider in BUILT_NOT_YET_ENABLED)

    def test_eaukcionai_is_off_until_the_owner_decides_and_shares_one_list(self):
        # An auction lot is not an ad: the owner decides how lots are shown. Houses and plots
        # share one list (the lot's own objects decide); it is the announced-and-running
        # filter, never a finished auction.
        source = get_source("eaukcionai")
        assert not source.enabled and source not in scheduled_sources()
        assert source.delay_s >= 5  # a government portal
        assert "stateType=PASKELBTA-IR-VYKSTA" in PLOT_START_URLS["eaukcionai"]
        assert source.target("house").start_urls == source.target("plot").start_urls
        assert "owner" in source.note.lower()

    def test_mixed_feed_and_blocked_sources_have_no_plot_target(self):
        for spider in ("alio", "skelbiu", "kretingosskelbimai", "aruodas"):
            assert [t.property_type for t in get_source(spider).targets] == ["house"]

    @pytest.mark.parametrize("spider", sorted(PLOT_SOURCES))
    def test_plot_target_starts_at_the_verified_url(self, spider):
        expected = PLOT_START_URLS[spider]
        assert get_source(spider).target("plot").start_urls == (
            (expected,) if isinstance(expected, str) else expected
        )

    @pytest.mark.parametrize("spider", sorted(PLOT_SOURCES))
    def test_plot_crawl_command(self, spider):
        source = get_source(spider)
        cmd = crawl_command(source, source.target("plot"), {})
        assert cmd[:5] == ["scrapy", "crawl", spider, "-s", f"DOWNLOAD_DELAY={source.delay_s:g}"]
        pairs = _pairs(cmd)
        assert "target=plot" in pairs
        assert "target=house" not in pairs
        assert "region=kretinga" in pairs
        assert f"max_pages={source.spider_args['max_pages']}" in pairs

    def test_domoplius_plot_target_names_its_site_category(self):
        source = get_source("domoplius")
        pairs = _pairs(crawl_command(source, source.target("plot"), {}))
        assert "property_type=sklypai" in pairs
        assert "property_type=namai" not in pairs

    def test_pamario_plot_crawl_keeps_the_robots_delay(self):
        source = get_source("pamario-nt")
        assert crawl_command(source, source.target("plot"), {})[3:5] == ["-s", "DOWNLOAD_DELAY=10"]

    @pytest.mark.parametrize("source", SOURCES, ids=lambda s: s.spider)
    def test_houses_setting_scans_no_plots(self, source: Source):
        assert "plot" not in [t.property_type for t in source.active_targets(["house"])]

    def test_plots_are_scanned_only_when_switched_on(self):
        on = _with_plot_target(s.active_targets(["house", "plot"]) for s in SOURCES)
        assert on == PLOT_SOURCES
        assert _with_plot_target(s.active_targets(["house"]) for s in SOURCES) == set()


@pytest.mark.django_db
class TestRunSpiderPropertyTypes:
    """What `run_spider` crawls for each SCAN_PROPERTY_TYPES value (subprocess mocked)."""

    @staticmethod
    def _crawled_targets(spider: str) -> list[str]:
        from apps.listings.tasks import run_spider

        done = MagicMock(returncode=0, stdout="", stderr="")
        with patch("subprocess.run", return_value=done) as run:
            result = run_spider(spider)
        targets = [
            pair.split("=", 1)[1]
            for call in run.call_args_list
            for pair in _pairs(call.args[0])
            if pair.startswith("target=")
        ]
        assert [c["property_type"] for c in result["crawls"]] == targets
        return targets

    @pytest.mark.parametrize("spider", sorted(PLOT_SOURCES))
    def test_houses_only_setting_crawls_the_house_target_only(self, settings, spider):
        settings.SCAN_PROPERTY_TYPES = ["house"]
        assert self._crawled_targets(spider) == ["house"]

    def test_switching_plots_on_adds_one_plot_crawl(self, settings):
        settings.SCAN_PROPERTY_TYPES = ["house", "plot"]
        assert self._crawled_targets("capital") == ["house", "plot"]

    def test_plots_switched_on_leave_house_only_sources_alone(self, settings):
        settings.SCAN_PROPERTY_TYPES = ["house", "plot"]
        assert self._crawled_targets("alio") == ["house"]

    def test_the_settings_default_is_houses_and_plots(self):
        # The code default (the owner's env var, if they set one, wins on purpose).
        from config.settings import base

        text = Path(base.__file__).read_text(encoding="utf-8")
        assert 'env.list("SCAN_PROPERTY_TYPES", default=["house", "plot"])' in text


class TestLookups:
    def test_unknown_spider(self):
        with pytest.raises(ValueError, match="nope"):
            get_source("nope")

    def test_missing_target(self):
        with pytest.raises(ValueError, match="flat"):
            get_source("domoplius").target("flat")

    def test_single_target_is_the_default(self):
        assert get_source("alio").target(None).property_type == "house"

    def test_house_is_the_default_beside_a_plot_target(self):
        # A bare `scrapy crawl domoplius` (no -a target) stays the house scan.
        assert get_source("domoplius").target(None).property_type == "house"


def _source(**overrides) -> Source:
    fields = {
        "spider": "example",
        "label": "Example",
        "kind": Kind.LISTING,
        "fetch_mode": FetchMode.PLAIN,
        "delay_s": 3,
        "schedule": Schedule(hour=6),
        "targets": (Target("house", ("https://example.lt/namai",)),),
    }
    fields.update(overrides)
    return Source(**fields)


class TestSourceInvariants:
    def test_valid_source_builds(self):
        assert _source().state == State.SCHEDULED

    @pytest.mark.parametrize(
        ("overrides", "message"),
        [
            ({"delay_s": 1}, "delay"),
            ({"built": False, "enabled": True}, "not built"),
            ({"needs_login": True}, "needs-login"),  # built=True by default
            ({"needs_login": True, "built": False, "enabled": True}, "not built"),
            ({"spider": "Bad Name"}, "spider name"),
            ({"spider": "x" * 33}, "spider name"),
            ({"label": " "}, "label"),
            ({"targets": ()}, "target"),
            ({"kind": Kind.GOV}, "gov"),
            ({"targets": (Target("", ("https://example.lt",)),)}, "property type"),
            (
                {
                    "targets": (
                        Target("house", ("https://example.lt/a",)),
                        Target("house", ("https://example.lt/b",)),
                    )
                },
                "duplicate",
            ),
            ({"spider_args": {"bad name": "x"}}, "argument name"),
            ({"timeout_s": 0}, "timeout"),
        ],
    )
    def test_invalid_source_is_rejected(self, overrides: dict, message: str):
        with pytest.raises(ValueError, match=message):
            _source(**overrides)

    @pytest.mark.parametrize(
        ("property_type", "urls", "message"),
        [
            ("house", ("http://example.lt",), "https"),
            ("house", (), "start URL"),
            ("villa", ("https://example.lt",), "property type"),
        ],
    )
    def test_invalid_target_is_rejected(self, property_type: str, urls: tuple, message: str):
        with pytest.raises(ValueError, match=message):
            Target(property_type, urls)

    def test_several_targets_need_an_explicit_property_type(self):
        source = _source(
            targets=(
                Target("flat", ("https://example.lt/butai",)),
                Target("plot", ("https://example.lt/sklypai",)),
            )
        )
        with pytest.raises(ValueError, match="several targets"):
            source.target(None)
        assert source.target("flat").start_urls == ("https://example.lt/butai",)

    def test_several_targets_with_a_house_default_to_it(self):
        source = _source(
            targets=(
                Target("plot", ("https://example.lt/sklypai",)),
                Target("house", ("https://example.lt/namai",)),
            )
        )
        assert source.target(None).property_type == "house"
        assert source.target("plot").start_urls == ("https://example.lt/sklypai",)

    def test_spider_args_are_read_only(self):
        source = _source(spider_args={"max_pages": "5"})
        with pytest.raises(TypeError):
            source.spider_args["max_pages"] = "6"  # type: ignore[index]

    def test_schedule_rejects_impossible_times(self):
        with pytest.raises(ValueError):
            Schedule(hour=24)
        with pytest.raises(ValueError):
            Schedule(hour=6, minute=60)
