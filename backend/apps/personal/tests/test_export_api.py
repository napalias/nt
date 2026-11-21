"""The CSV export at /api/export/listings.csv: it lists exactly what the list lists (one row per
property, same filters, views and order), in a format a Lithuanian spreadsheet opens, with no
contact details, a guard against formula injection, a row cap and a fixed number of queries."""

import csv
import io
from decimal import Decimal

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from model_bakery import baker

from apps.listings.models import Listing, PriceChange
from apps.personal.export_api import HEADERS
from apps.personal.models import ListingMark
from apps.personal.tests.test_feed import (
    KLAIPEDA,
    PALANGA,
    cluster,
    dislike,
    make,
    set_home,
)
from apps.search.models import SavedSearch

pytestmark = pytest.mark.django_db

URL = "/api/export/listings.csv"
APP_LINK = HEADERS.index("Nuoroda programoje")


@pytest.fixture
def client():
    return Client()


def download(client, **params):
    resp = client.get(URL, params)
    assert resp.status_code == 200, resp.content
    return resp, b"".join(resp.streaming_content)


def parse(raw: bytes) -> list[list[str]]:
    assert raw.startswith(b"\xef\xbb\xbf")
    return list(csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), delimiter=";"))


def exported(client, **params) -> list[dict[str, str]]:
    """The data rows of an export as dicts keyed by header (a cap line is not a data row)."""
    _, raw = download(client, **params)
    lines = parse(raw)
    assert lines[0] == HEADERS
    return [dict(zip(HEADERS, cells, strict=True)) for cells in lines[1:] if len(cells) > 1]


def exported_ids(client, **params) -> list[int]:
    return [int(r["Nuoroda programoje"].rsplit("/", 1)[1]) for r in exported(client, **params)]


def listed_ids(client, **params) -> list[int]:
    resp = client.get("/api/listings/", {**params, "page_size": 200})
    assert resp.status_code == 200, resp.content
    return [row["id"] for row in resp.json()["results"]]


class TestFormat:
    def test_headers_bom_separator_and_file_name(self, client):
        make()

        resp, raw = download(client)

        assert raw.startswith(b"\xef\xbb\xbf")  # UTF-8 byte-order mark
        assert resp["Content-Type"] == "text/csv; charset=utf-8"
        today = timezone.localdate().isoformat()
        assert resp["Content-Disposition"] == f'attachment; filename="skelbimai-{today}.csv"'
        first_line = raw.decode("utf-8-sig").split("\r\n")[0]
        assert first_line == ";".join(HEADERS)
        assert len(HEADERS) == 24

    def test_a_row_uses_decimal_comma_dates_and_lithuanian_words(self, client, settings):
        settings.APP_BASE_URL = "http://localhost:5173/"
        set_home(PALANGA)
        listing = make(
            title="Namas prie miško",
            price=Decimal("150000"),
            area_sqm=Decimal("100.5"),
            plot_area_ares=Decimal("12.25"),
            rooms=5,
            year_built=1998,
            city="Kretinga",
            municipality="Kretingos r. sav.",
            address_raw="Vilniaus g. 1",
            keyword_score=2.5,
            source_url="https://www.domoplius.lt/skelbimai/1.html",
            first_seen_days_ago=10,
        )
        ListingMark.objects.create(
            listing=listing,
            is_favourite=True,
            note="Paskambinti\nsavininkui; rytoj",
            stage=ListingMark.Stage.VIEWING_PLANNED,
            viewing_at=timezone.now(),
        )
        PriceChange.objects.create(listing=listing, old_price=None, new_price=Decimal("160000"))
        PriceChange.objects.create(
            listing=listing, old_price=Decimal("160000"), new_price=Decimal("150000")
        )

        [row] = exported(client)

        assert row["Pavadinimas"] == "Namas prie miško"
        assert row["Kaina, €"] == "150000"
        assert row["Kaina už m² (sklypams už arą), €"] == "1492,54"  # 150000 / 100.5
        assert row["Gyvenamasis plotas, m²"] == "100,5"
        assert row["Sklypo plotas, a"] == "12,25"
        assert row["Kambariai"] == "5"
        assert row["Statybos metai"] == "1998"
        assert row["Tipas"] == "Namas"
        assert row["Vietovė"] == "Kretinga, Kretingos r. sav."
        assert row["Adresas"] == "Vilniaus g. 1"
        metres = client.get("/api/listings/").json()["results"][0]["home_distance_m"]
        assert row["Atstumas nuo namų, km"] == f"{metres / 1000:.1f}".replace(".", ",")
        listing.refresh_from_db()
        assert (
            row["Pirmą kartą matytas"]
            == timezone.localtime(listing.first_seen_at).date().isoformat()
        )
        assert row["Dienos rinkoje"] == "10"
        assert row["Kainos sumažinimai"] == "1"
        assert row["Rezervuotas"] == "Ne"
        assert row["Etapas"] == "Suplanuota apžiūra"
        assert row["Apžiūros data"] == timezone.localdate().isoformat()
        assert row["Mėgstamas"] == "Taip"
        assert row["Pastaba"] == "Paskambinti\nsavininkui; rytoj"  # quoted, survives the parse
        assert row["Raktažodžių įvertis"] == "2,5"
        assert row["Aktualus"] == "Taip"
        assert row["Nuoroda į skelbimą"] == "https://www.domoplius.lt/skelbimai/1.html"
        assert row["Nuoroda programoje"] == f"http://localhost:5173/listings/{listing.pk}"

    def test_a_plot_is_priced_per_are(self, client):
        make(property_type="plot", price=Decimal("30000"), plot_area_ares=Decimal("12"))

        [row] = exported(client)

        assert row["Tipas"] == "Sklypas"
        assert row["Kaina už m² (sklypams už arą), €"] == "2500"
        assert row["Gyvenamasis plotas, m²"] == ""

    def test_missing_values_are_empty_cells(self, client):
        make(price=None, area_sqm=None, rooms=None, year_built=None, plot_area_ares=None)

        [row] = exported(client)

        for header in ("Kaina, €", "Gyvenamasis plotas, m²", "Kambariai", "Atstumas nuo namų, km"):
            assert row[header] == ""
        assert row["Apžiūros data"] == ""

    def test_no_photos_description_or_contact_details(self, client):
        make(
            description="Skambinkite +37060000000 arba rašykite pardavejas@example.test",
            photo_urls=["https://img.example.test/a.jpg"],
            raw_data={"phone": "+37061111111", "email": "x@example.test"},
        )

        _, raw = download(client)
        text = raw.decode("utf-8")

        for leak in ("37060000000", "37061111111", "example.test/a.jpg", "pardavejas", "x@example"):
            assert leak not in text
        lowered = " ".join(HEADERS).lower()
        for word in ("telef", "el. pašt", "email", "phone", "nuotrauk", "aprašym"):
            assert word not in lowered


class TestSameAsTheList:
    """The export answers with the properties and the order the list gives for the same
    parameters. Each case is one set of list parameters."""

    CASES = [
        {},
        {"view": "new"},
        {"view": "favourites"},
        {"view": "hidden"},
        {"view": "inactive"},
        {"show_hidden": "true", "include_inactive": "true"},
        {"min_price": "100000", "max_price": "250000"},
        {"property_types": "plot"},
        {"min_area_sqm": "90", "min_rooms": "4"},
        {"q": "miško"},
        {"sources": "skelbiu"},
        {"price_dropped": "true"},
        {"hide_reserved": "true"},
        {"stage": "any"},
        {"max_home_distance_m": "15000"},
        {"lat": "55.9175", "lng": "21.0686", "radius_m": "3000"},
        {"sort": "price_asc"},
        {"sort": "price_desc"},
        {"sort": "oldest"},
        {"sort": "score"},
        {"sort": "distance"},
        {"sort": "price_drop", "view": "all"},
        {"page": "2", "page_size": "2"},  # the file ignores paging: the list's own params work
    ]

    @pytest.fixture(autouse=True)
    def market(self):
        set_home(PALANGA)
        dislike(KLAIPEDA, radius_m=2000)
        a = make(price=Decimal("120000"), area_sqm=Decimal("100"), rooms=5, title="Namas miške")
        b = make(price=Decimal("300000"), area_sqm=Decimal("200"), rooms=7, source="skelbiu")
        c = make(
            property_type="plot",
            price=Decimal("40000"),
            plot_area_ares=Decimal("15"),
            first_seen_days_ago=40,
        )
        d = make(KLAIPEDA, price=Decimal("90000"), title="Klaipėdoje")
        e = make(PALANGA, price=Decimal("180000"), area_sqm=Decimal("120"), is_reserved=True)
        make(price=Decimal("110000"), is_active=False)
        f = make(price=Decimal("200000"), area_sqm=Decimal("150"), keyword_score=5)
        cluster(a, make(source="skelbiu", price=Decimal("121000")), canonical=a)
        ListingMark.objects.create(listing=b, is_favourite=True)
        ListingMark.objects.create(listing=c, stage=ListingMark.Stage.CALL)
        ListingMark.objects.create(listing=d, is_favourite=True)
        Listing.objects.filter(pk=e.pk).update(price_changed_at=timezone.now())
        PriceChange.objects.create(
            listing=f, old_price=Decimal("230000"), new_price=Decimal("200000")
        )
        Listing.objects.filter(pk=f.pk).update(
            previous_price=Decimal("230000"), price_changed_at=timezone.now()
        )

    @pytest.mark.parametrize(
        "params", CASES, ids=lambda p: "&".join(f"{k}={v}" for k, v in p.items()) or "default"
    )
    def test_same_properties_in_the_same_order(self, client, params):
        listed = listed_ids(client, **{k: v for k, v in params.items() if k != "page"})

        assert exported_ids(client, **params) == listed

    def test_the_cases_are_not_vacuous(self, client):
        """Most cases list something, and the filters change what is listed."""
        everything = exported_ids(client)
        sizes = [len(exported_ids(client, **case)) for case in self.CASES]

        assert len(everything) >= 4
        assert sum(1 for size in sizes if size > 0) >= len(self.CASES) - 4
        assert len({size for size in sizes}) >= 4

    def test_a_saved_filter_is_applied(self, client):
        search = baker.make(SavedSearch, max_price=Decimal("130000"), hide_disliked=False)

        ids = exported_ids(client, saved_search=search.pk)

        assert ids == listed_ids(client, saved_search=search.pk)
        assert 0 < len(ids) < len(exported_ids(client))

    def test_one_row_per_property(self, client):
        a = make(title="Kopija")
        b = make(title="Kopija", source="skelbiu", source_url="https://skelbiu.lt/x")
        cluster(a, b, canonical=a)

        rows = [r for r in exported(client) if r["Pavadinimas"] == "Kopija"]

        assert len(rows) == 1
        assert "Skelbiu" in rows[0]["Portalas"] or len(rows[0]["Portalas"].split(", ")) == 2

    def test_unknown_filter_value_is_the_lists_422(self, client):
        resp = client.get(URL, {"sources": "x", "property_types": "castle"})

        assert resp.status_code == 422
        assert "property_types" in resp.json()["detail"]


class TestInjectionGuard:
    @pytest.mark.parametrize("start", ["=", "+", "-", "@"])
    def test_text_starting_like_a_formula_gets_an_apostrophe(self, client, start):
        make(
            title=f'{start}HYPERLINK("http://x")',
            address_raw=f"{start}cmd",
            city=f"{start}Kretinga",
        )
        listing = Listing.objects.get()
        ListingMark.objects.create(listing=listing, note=f"{start}1+1")

        [row] = exported(client)

        assert row["Pavadinimas"] == f'\'{start}HYPERLINK("http://x")'
        assert row["Adresas"] == f"'{start}cmd"
        assert row["Vietovė"] == f"'{start}Kretinga"
        assert row["Pastaba"] == f"'{start}1+1"

    def test_normal_text_and_negative_scores_are_left_alone(self, client):
        make(title="Namas", keyword_score=-2.5)

        [row] = exported(client)

        assert row["Pavadinimas"] == "Namas"
        assert row["Raktažodžių įvertis"] == "-2,5"  # a number, not user text


class TestCap:
    def test_the_last_line_says_when_the_cap_was_hit(self, client, settings):
        settings.EXPORT_CSV_MAX_ROWS = 3
        for _ in range(5):
            make()

        lines = parse(download(client)[1])

        assert len(lines) == 1 + 3 + 1
        assert len(lines[-1]) == 1
        assert "pirmos 3 eilučių" in lines[-1][0]

    def test_no_line_when_everything_fits_exactly(self, client, settings):
        settings.EXPORT_CSV_MAX_ROWS = 3
        for _ in range(3):
            make()

        lines = parse(download(client)[1])

        assert len(lines) == 1 + 3
        assert all(len(cells) == len(HEADERS) for cells in lines)


def add_properties(count: int) -> None:
    """`count` more properties, each with a mark, every other one clustered with a second ad."""
    for i in range(count):
        listing = make(PALANGA if i % 3 == 0 else KLAIPEDA, price=Decimal(100000 + i))
        ListingMark.objects.create(listing=listing, note="x")
        if i % 2 == 0:
            cluster(listing, make(source="skelbiu"))


def queries_for(client, **params) -> tuple[int, int]:
    """(queries, data rows) of one download; the stream is read inside the counted block."""
    with CaptureQueriesContext(connection) as captured:
        _, raw = download(client, **params)
    return len(captured), len(parse(raw)) - 1


class TestQueryCount:
    def test_a_few_rows_and_many_rows_cost_the_same(self, client):
        set_home(PALANGA)
        add_properties(4)
        few_queries, few_rows = queries_for(client)

        add_properties(60)
        many_queries, many_rows = queries_for(client)

        assert few_rows >= 4 and many_rows >= 60
        assert many_queries == few_queries
        # settings row, the properties, sources (2), hiding areas, marks
        assert many_queries == 6

    def test_a_saved_filter_costs_one_more_query(self, client):
        add_properties(6)
        queries_for(client)  # the first request also creates the settings row
        base, _ = queries_for(client)
        search = baker.make(SavedSearch, hide_disliked=False)

        with_filter, _ = queries_for(client, saved_search=search.pk)

        assert with_filter == base + 1
