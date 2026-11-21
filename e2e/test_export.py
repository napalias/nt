"""CSV export and the print sheet: the export button downloads exactly what the list shows,
a filtered export is shorter, and /listings/<id>/print is a paper page without the app's
navigation. Numbers come from e2e/seed.py (10 properties on "Visi", 3 of them plots).

The list page does not carry the export button yet (another change places it); the button is
driven where it is shown, on the /ui kitchen-sink page."""

import csv
import io
import re
import urllib.request

from support import BASE, E2ETestCase, digits, expect

VISI = 10
PLOTS = 3
HOUSE = "Mūrinis namas Vilniaus g. 12, Kretinga"


def data_rows(raw: bytes) -> list[list[str]]:
    """The data lines of an export file (header and a possible cap line left out)."""
    assert raw.startswith(b"\xef\xbb\xbf"), "the file must start with a UTF-8 byte-order mark"
    lines = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), delimiter=";"))
    return [cells for cells in lines[1:] if len(cells) > 1]


def fetch(path: str) -> bytes:
    with urllib.request.urlopen(f"{BASE}{path}", timeout=30) as response:
        return response.read()


class CsvExport(E2ETestCase):
    def test_the_button_downloads_one_row_per_property_the_list_shows(self):
        self.open("/ui")
        button = self.page.get_by_role("button", name="Eksportuoti CSV").first
        with self.page.expect_download() as info:
            button.click()
        download = info.value
        self.assertRegex(download.suggested_filename, r"^skelbimai-\d{4}-\d{2}-\d{2}\.csv$")
        with open(download.path(), "rb") as handle:
            rows = data_rows(handle.read())

        listed = self.api.listings()
        self.assertEqual(VISI, listed["count"])
        self.assertEqual(listed["count"], len(rows))
        # The last column links to the app's own ad page: the same ads, in the list's order.
        self.assertEqual(
            [f"{BASE}/listings/{row['id']}" for row in listed["results"]],
            [cells[-1] for cells in rows],
        )
        # The merged house is one row, with both portals named.
        house = [cells for cells in rows if cells[0] == HOUSE]
        self.assertEqual(1, len(house))
        self.assertEqual("125000", digits(house[0][1]))
        self.assertIn(",", house[0][2])  # decimal comma
        self.assertIn("Aruodas.lt", house[0][21])
        self.assertIn("Domoplius.lt", house[0][21])

    def test_a_filtered_export_is_shorter(self):
        everything = data_rows(fetch("/api/export/listings.csv"))
        plots = data_rows(fetch("/api/export/listings.csv?property_types=plot&sort=price_asc"))
        favourites = data_rows(fetch("/api/export/listings.csv?view=favourites"))

        self.assertEqual(VISI, len(everything))
        self.assertEqual(PLOTS, len(plots))
        self.assertLess(len(plots), len(everything))
        self.assertEqual(0, len(favourites))
        self.assertEqual({"Sklypas"}, {cells[7] for cells in plots})
        prices = [int(digits(cells[1])) for cells in plots]
        self.assertEqual(sorted(prices), prices)  # the list's sort order is kept


class PrintSheet(E2ETestCase):
    def open_sheet(self):
        listing_id = self.api.listing_id("Vilniaus g. 12")
        self.open(f"/listings/{listing_id}/print")
        title = self.page.get_by_role("heading", name=HOUSE, level=1)
        expect(title).to_be_visible()
        return listing_id

    def test_the_sheet_has_the_ad_its_price_and_the_original_link(self):
        self.open_sheet()
        page = self.page
        expect(page.get_by_text(re.compile(r"125\s000\s€")).first).to_be_visible()
        # The original link is written out as text, not hidden behind a label.
        expect(
            page.get_by_text("https://aruodas.e2e.invalid/skelbimas/vilniaus12-a")
        ).to_be_visible()
        expect(page.get_by_role("heading", name="Apžiūros pastabos")).to_be_visible()
        expect(page.get_by_role("heading", name="Ką pažiūrėti")).to_be_visible()
        expect(page.get_by_role("button", name="Spausdinti")).to_be_visible()

    def test_on_paper_the_app_navigation_and_the_button_are_gone(self):
        self.open_sheet()
        page = self.page
        # On screen the shell is there ...
        expect(page.get_by_role("banner").first).to_be_visible()
        # ... and on paper it is not, nor is the print button; the sheet itself stays.
        page.emulate_media(media="print")
        expect(page.get_by_role("banner").first).to_be_hidden()
        expect(page.get_by_role("button", name="Spausdinti")).to_be_hidden()
        expect(page.get_by_role("heading", name=HOUSE, level=1)).to_be_visible()
        expect(page.get_by_role("heading", name="Apžiūros pastabos")).to_be_visible()

    def test_leaving_the_sheet_brings_the_navigation_back(self):
        listing_id = self.open_sheet()
        page = self.page
        page.get_by_role("link", name=re.compile("Atgal į skelbimą")).click()
        expect(page).to_have_url(re.compile(rf"/listings/{listing_id}$"))
        page.emulate_media(media="print")
        expect(page.get_by_role("banner").first).to_be_visible()
