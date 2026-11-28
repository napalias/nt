"""The first scan after the scrapers' signature filter (apps/listings/signature.py): a
description that lost only the broker's signature is the parser's change. The store writes the
new text and hash quietly (no ListingChange row, the AI-cleaned text kept); any other
difference is the seller's, as before. The saved pages of each spider: scrapers/tests/
test_description_rescan.py."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.listings.models import Listing, ListingChange, PriceChange
from apps.listings.signature import clean_lines, strip_signature
from apps.listings.store import _text_excerpts, save_scraped
from apps.listings.tests.test_store import fields

pytestmark = pytest.mark.django_db

FACTS = "Parduodamas namas su 12 a sklypu.\nŠildymas dujinis."
SIGNED = (
    f"{FACTS}\n"
    "Agentas Pavardenis\n"
    "Nekilnojamojo turto ekspertė\n"
    "Daugiau informacijos telefonu\n"
    "Dėl apžiūros kreipkitės.\n"
    "www.nt-pliusas.lt"
)
SIGNED_ONE_LINE = (
    "Parduodamas namas su 12 a sklypu. Šildymas dujinis. Sertifikuota brokerė nr. 0000000 "
    "Dėl apžiūros skambinkite www.nt-pliusas.lt"
)
ONE_LINE = "Parduodamas namas su 12 a sklypu. Šildymas dujinis."
CLEAN = "Namas su 12 a sklypu, šildymas dujinis."


def held(description_raw: str, *, clean: str = CLEAN) -> Listing:
    """An ad saved by an earlier scan, its text AI-cleaned since."""
    listing, _ = save_scraped(fields(description_raw=description_raw), run_id=None)
    if clean:
        Listing.objects.filter(pk=listing.pk).update(description_clean=clean, description=clean)
    listing.refresh_from_db()
    return listing


def rescan(description_raw: str, content_hash: str = "hash-2", **overrides):
    return save_scraped(
        fields(content_hash=content_hash, description_raw=description_raw, **overrides),
        run_id=None,
    )


def rows(listing: Listing) -> list[tuple[str, str, str]]:
    return list(
        ListingChange.objects.filter(listing=listing).values_list("field", "old_value", "new_value")
    )


class TestSignatureOnly:
    @pytest.mark.parametrize(("stored", "incoming"), [(SIGNED, FACTS), (SIGNED_ONE_LINE, ONE_LINE)])
    def test_no_change_row_and_the_clean_text_is_kept(self, stored, incoming):
        listing = held(stored)
        _, outcome = rescan(incoming)

        assert outcome == "updated"
        assert rows(listing) == []
        listing.refresh_from_db()
        assert listing.description_raw == incoming
        assert listing.description_clean == CLEAN
        assert listing.description == CLEAN
        assert listing.content_hash == "hash-2"

    def test_the_next_identical_sighting_is_unchanged(self):
        listing = held(SIGNED)
        rescan(FACTS)
        _, outcome = rescan(FACTS)
        assert outcome == "unchanged"
        assert rows(listing) == []

    def test_without_a_clean_text_readers_see_the_new_raw_text(self):
        listing = held(SIGNED, clean="")
        rescan(FACTS)
        listing.refresh_from_db()
        assert listing.description == listing.description_raw == FACTS
        assert listing.description_clean == ""
        assert rows(listing) == []

    def test_other_changes_of_the_same_sighting_are_still_logged(self):
        listing = held(SIGNED)
        rescan(FACTS, rooms=5, price=110000)
        assert rows(listing) == [("rooms", "4", "5")]
        assert PriceChange.objects.filter(listing=listing).count() == 2
        listing.refresh_from_db()
        assert listing.description_clean == CLEAN


class TestTheSellersChanges:
    def test_a_real_edit_writes_its_row_and_drops_the_clean_text(self):
        listing = held(FACTS)
        rescan(f"{FACTS}\nNaujas stogas.")
        assert rows(listing) == [
            (
                "description",
                "…namas su 12 a sklypu. Šildymas dujinis.",
                "…namas su 12 a sklypu. Šildymas dujinis. Naujas stogas.",
            )
        ]
        listing.refresh_from_db()
        assert listing.description_clean == ""
        assert listing.description == f"{FACTS}\nNaujas stogas."

    def test_a_signature_removed_with_a_real_edit_logs_the_edit_only(self):
        listing = held(SIGNED)
        rescan(f"{FACTS}\nNaujas stogas.")
        ((field, old, new),) = rows(listing)
        assert field == "description"
        assert "Naujas stogas." in new
        for word in ("Pavardenis", "ekspertė", "telefonu", "kreipkitės", "pliusas"):
            assert word not in old
        listing.refresh_from_db()
        assert listing.description_clean == ""

    def test_a_deleted_line_of_an_ad_with_no_signature_is_logged(self):
        listing = held(FACTS)
        rescan("Parduodamas namas su 12 a sklypu.")
        assert rows(listing) == [
            (
                "description",
                "Parduodamas namas su 12 a sklypu. Šildymas dujinis.",
                "Parduodamas namas su 12 a sklypu.",
            )
        ]
        listing.refresh_from_db()
        assert listing.description_clean == ""

    def test_after_the_signature_went_a_deleted_line_is_the_sellers(self):
        listing = held(SIGNED)
        rescan(FACTS)
        rescan("Parduodamas namas su 12 a sklypu.", content_hash="hash-3")
        assert [field for field, _, _ in rows(listing)] == ["description"]

    def test_a_cuttable_piece_the_sighting_still_has_is_no_change(self):
        """Only pieces the sighting lost are taken out of the comparison: a stored line that
        reads like a scrubbed contact line, still on the page, compares as itself."""
        stored = f"{FACTS}\nInformacija telefonu"
        listing = held(stored)
        rescan(stored, content_hash="hash-1b", rooms=5)
        assert rows(listing) == [("rooms", "4", "5")]
        listing.refresh_from_db()
        assert listing.description_raw == stored and listing.description_clean == CLEAN


class TestFormattingOnly:
    def test_formatting_only_keeps_the_clean_text(self):
        """A formatting change was never logged; it no longer drops the AI-cleaned text."""
        listing = held(FACTS)
        rescan("Parduodamas  namas su 12 a sklypu .\n\nŠildymas dujinis.")
        assert rows(listing) == []
        listing.refresh_from_db()
        assert listing.description_clean == CLEAN


def test_the_excerpt_ignores_a_space_before_punctuation(settings):
    """The scrub tidied the gap a number left (",,"); the spider's filter now leaves ", ,".
    That is no change (_comparable), so the excerpt does not start there."""
    settings.LISTING_CHANGE_TEXT_CONTEXT = 0
    old, new = _text_excerpts("Grindys: laminatas,, PVC. Stogas.", "Grindys: laminatas, , PVC.")
    assert "Stogas." in old
    assert "PVC" not in old and "PVC" not in new


def test_a_line_saying_who_sells_stays_when_the_signature_beside_it_goes():
    """The page as the spider now reads it keeps "Namą parduoda pats savininkas"; the stored
    text loses only the name and title under it."""
    page = [*FACTS.split("\n"), "Namą parduoda pats savininkas", "Agentas Pavardenis"]
    page.append("Įmonės savininkė")
    stored = "\n".join(page)
    listing = held(stored)
    incoming = clean_lines(page)
    assert "Namą parduoda pats savininkas" in incoming

    rescan(incoming)

    assert rows(listing) == []
    listing.refresh_from_db()
    assert listing.description_raw == f"{FACTS}\nNamą parduoda pats savininkas"
    assert listing.description_clean == CLEAN


class TestScrubbingLeftovers:
    """Shapes from the first real scans after the merge (names as placeholders): what is left
    where a piece was cut, or at the end of the text, is not a seller's change."""

    def test_punctuation_left_where_a_piece_was_cut(self):
        listing = held("Namas su sklypu ir pastatais!, nt-pliusas.lt. Šildymas dujinis.")
        rescan("Namas su sklypu ir pastatais! Šildymas dujinis.")
        assert rows(listing) == []
        listing.refresh_from_db()
        assert listing.description_clean == CLEAN

    def test_a_full_stop_at_the_very_end(self):
        stored = "Kaina 50 000 Eur, e.l.; Pardavimų vadovė Vardenė Pavardenė."
        listing = held(stored)
        rescan(stored[:-1])
        assert rows(listing) == []
        listing.refresh_from_db()
        assert listing.description_clean == CLEAN

    def test_a_contact_cue_and_nr_left_by_the_scrub(self):
        stored = (
            "Namas be remonto.\nNEDOMINA.\nPARDUODA SAVININKAS.\nDaugiau informacijos telefonu Nr."
        )
        listing = held(stored)
        rescan("Namas be remonto.\nNEDOMINA.\nPARDUODA SAVININKAS.")
        assert rows(listing) == []
        listing.refresh_from_db()
        assert listing.description_clean == CLEAN

    def test_a_real_edit_next_to_a_leftover_is_still_logged(self):
        listing = held("Namas renovuotas 2010 m., 120 kv. m.!, nt-pliusas.lt. Šildymas dujinis.")
        rescan("Namas renovuotas 2021 m., 95,11 kv. m.! Šildymas dujinis.")
        ((field, old, new),) = rows(listing)
        assert field == "description" and "2010" in old and "2021" in new
        assert "pliusas" not in old
        listing.refresh_from_db()
        assert listing.description_clean == ""

    def test_a_punctuation_change_away_from_a_cut_is_still_logged(self):
        listing = held("Namas su sklypu. Šildymas dujinis. nt-pliusas.lt")
        rescan("Namas su sklypu! Šildymas dujinis.")
        assert [field for field, _, _ in rows(listing)] == ["description"]


def test_who_sells_left_by_the_scrub_against_todays_reading_is_no_change():
    """Row 25: the page's "Parduoda savininkas, tel. <number>", stored as the scrub left it
    and read today by the spiders' filter."""
    facts = "Atminimo vieta, koplytėlės, kryžiai."
    listing = held(f"{facts}\nParduoda savininkas,")
    incoming = clean_lines([facts, "Parduoda savininkas, tel. +370 600 00000"])
    assert incoming == f"{facts}\nParduoda savininkas"

    rescan(incoming)

    assert rows(listing) == []
    listing.refresh_from_db()
    assert listing.description_clean == CLEAN


def test_who_sells_in_the_middle_of_the_text_is_no_change_either():
    listing = held("Namas.\nParduoda savininkas,\nŠildymas dujinis.")
    rescan(clean_lines(["Namas.", "Parduoda savininkas, tel. +370 600 00000", "Šildymas dujinis."]))
    assert rows(listing) == []


STORED = "Namas su sodu. Daugiau informacijos Šildymas dujinis, vanduo miesto. Kaina 90 000 Eur."
INCOMING = "Namas su sodu. Šildymas dujinis, vanduo miesto. Kaina 90 000 Eur."


class TestRolloutWindow:
    """SIGNATURE_ROLLOUT_QUIET_UNTIL: a short deletion nothing else explains is the parser's
    change until the date, the seller's after it. A real edit is always logged."""

    def window_ends(self, settings, days_from_today: int) -> None:
        end = timezone.localdate() + timedelta(days=days_from_today)
        settings.SIGNATURE_ROLLOUT_QUIET_UNTIL = end.isoformat()

    def test_inside_the_window_the_new_text_is_stored_quietly(self, settings):
        self.window_ends(settings, 0)
        listing = held(STORED)
        rescan(INCOMING)
        assert rows(listing) == []
        listing.refresh_from_db()
        assert listing.description_raw == INCOMING
        assert listing.description_clean == CLEAN

    def test_one_day_after_the_window_the_same_input_logs_a_row(self, settings):
        self.window_ends(settings, -1)
        listing = held(STORED)
        rescan(INCOMING)
        assert [field for field, _, _ in rows(listing)] == ["description"]

    def test_an_empty_date_switches_it_off(self, settings):
        settings.SIGNATURE_ROLLOUT_QUIET_UNTIL = ""
        listing = held(STORED)
        rescan(INCOMING)
        assert [field for field, _, _ in rows(listing)] == ["description"]

    @pytest.mark.parametrize(
        "incoming",
        [
            STORED + " Naujas stogas.",  # a sentence added
            STORED.replace("90 000", "85 000"),  # a price word changed
            "Šildymas dujinis, vanduo miesto. Namas su sodu. Kaina 90 000 Eur.",  # moved
        ],
    )
    def test_a_real_edit_inside_the_window_is_logged(self, settings, incoming):
        self.window_ends(settings, 3)
        listing = held(STORED)
        rescan(incoming)
        assert [field for field, _, _ in rows(listing)] == ["description"]
        listing.refresh_from_db()
        assert listing.description_clean == ""

    def test_a_line_that_comes_back_is_an_addition_and_is_logged(self, settings):
        self.window_ends(settings, 3)
        listing = held(INCOMING)
        rescan(STORED)
        assert [field for field, _, _ in rows(listing)] == ["description"]


class TestCutOnEitherSide:
    """A piece the filter cuts is the parser's, whichever text has it. The page side keeps a
    line that only reads like a scrubbed contact line ("Visą platesnę informaciją suteiksiu
    telefonu.", no number on the page); the stored-side reading cuts it. So
    `scrub_descriptions` takes it out of a stored text and the next sighting brings it back:
    on 28 Nov that would have logged a false row on 37 active ads."""

    PAGE = f"{FACTS}\nVisą platesnę informaciją suteiksiu telefonu."

    def test_the_page_keeps_the_line_and_the_stored_reading_cuts_it(self):
        assert clean_lines(self.PAGE.split("\n")) == self.PAGE
        assert strip_signature(self.PAGE) == FACTS

    def test_the_line_comes_back_without_a_row_and_the_clean_text_stays(self):
        listing = held(FACTS)  # what scrub_descriptions left of PAGE
        rescan(self.PAGE)
        assert rows(listing) == []
        listing.refresh_from_db()
        assert listing.description_raw == self.PAGE
        assert listing.description_clean == CLEAN

    def test_the_same_one_day_after_the_rollout_window(self, settings):
        settings.SIGNATURE_ROLLOUT_QUIET_UNTIL = (
            timezone.localdate() - timedelta(days=1)
        ).isoformat()
        listing = held(FACTS)
        rescan(self.PAGE)
        assert rows(listing) == []

    def test_a_real_edit_beside_the_line_is_logged(self):
        listing = held(FACTS)
        rescan(self.PAGE + "\nNaujas stogas.")
        assert [field for field, _, _ in rows(listing)] == ["description"]


# --- Facts the retired whole-line rule cut come back (28 Nov) ---------------------------------

from apps.listings.tests.test_signature import (  # noqa: E402
    HEAD,
    HOMESTEAD,
    NEGOTIABLE,
    NEIGHBOUR_PLOTS,
    OWNER_PAGE_LINE,
    TAIL,
)

# What the retired rule stored: the line with the call-me word went whole.
OVER_CUT = f"{HEAD}\n{TAIL}"


class TestFactsComeBack:
    """K3 (b) and K4: until SIGNATURE_ROLLOUT_QUIET_UNTIL (a call-me sentence kept as a fact)
    and SIGNATURE_RETIRED_LINES_QUIET_UNTIL (whole lines), a sighting that brings back what
    the retired whole-line rule cut is the parser's change: no row, the AI-cleaned text is
    kept. A real edit beside it is still logged, and after the window it is logged too."""

    def window_ends(self, settings, days_from_today: int) -> None:
        """Both windows end on the same day."""
        end = (timezone.localdate() + timedelta(days=days_from_today)).isoformat()
        settings.SIGNATURE_ROLLOUT_QUIET_UNTIL = end
        settings.SIGNATURE_RETIRED_LINES_QUIET_UNTIL = end

    def windows(self, settings, *, rollout: int, lines: int) -> None:
        today = timezone.localdate()
        settings.SIGNATURE_ROLLOUT_QUIET_UNTIL = (today + timedelta(days=rollout)).isoformat()
        settings.SIGNATURE_RETIRED_LINES_QUIET_UNTIL = (today + timedelta(days=lines)).isoformat()

    def test_whole_lines_come_back_quietly_on_their_own_last_day(self, settings):
        self.windows(settings, rollout=5, lines=0)
        listing = held(OVER_CUT)
        rescan(clean_lines([HEAD, HOMESTEAD, TAIL]))
        assert rows(listing) == []

    def test_whole_lines_are_logged_the_day_after_their_date(self, settings):
        """Inside the rollout window, but past the shorter date of whole lines."""
        self.windows(settings, rollout=5, lines=-1)
        listing = held(OVER_CUT)
        rescan(clean_lines([HEAD, HOMESTEAD, TAIL]))
        assert [field for field, _, _ in rows(listing)] == ["description"]

    def test_a_returning_call_me_sentence_keeps_the_longer_date(self, settings):
        self.windows(settings, rollout=5, lines=-1)
        listing = held(OVER_CUT)
        rescan(clean_lines([HEAD, NEIGHBOUR_PLOTS, TAIL]))
        assert rows(listing) == []

    def test_a_name_the_filter_now_cuts_may_go_while_a_line_comes_back(self, settings):
        """One broker's ads (third pass): the old rule kept her name under a contact line and
        cut her pitch line whole; today's reading cuts the name and brings the pitch's last
        sentence back. A deleted line that is not a lone name is still the seller's."""
        self.window_ends(settings, 0)
        listing = held(f"{HEAD}\nVARDENĖ PAVARDENĖ\n{TAIL}")
        page = [HEAD, "Skambinkite ar rašykite! Susitarsime dėl apžiūros.", "Mob. +370 600 00000"]
        rescan(clean_lines([*page, "VARDENĖ PAVARDENĖ", TAIL]))
        assert rows(listing) == []

    def test_a_deleted_fact_line_beside_a_returning_line_is_logged(self, settings):
        self.window_ends(settings, 0)
        listing = held(f"{HEAD}\nŠildymas dujinis\n{TAIL}")
        rescan(clean_lines([HEAD, "Skambinkite ar rašykite! Susitarsime dėl apžiūros.", TAIL]))
        assert [field for field, _, _ in rows(listing)] == ["description"]

    @pytest.mark.parametrize(
        "line",
        [
            NEIGHBOUR_PLOTS,  # today's filter keeps the call-me sentence: the retired rule cuts it
            HOMESTEAD,  # today's filter cuts the call-me sentence, the paragraph comes back
            OWNER_PAGE_LINE,  # two call-me sentences go, the price and who sells come back
        ],
    )
    def test_the_facts_come_back_quietly_and_the_clean_text_stays(self, settings, line):
        self.window_ends(settings, 0)
        listing = held(OVER_CUT)
        incoming = clean_lines([HEAD, line, TAIL])
        assert incoming != OVER_CUT
        _, outcome = rescan(incoming)
        assert outcome == "updated"
        assert rows(listing) == []
        listing.refresh_from_db()
        assert listing.description_raw == incoming
        assert listing.description_clean == CLEAN
        assert listing.description == CLEAN

    def test_in_a_text_joined_with_spaces(self, settings):
        self.window_ends(settings, 0)
        listing = held(f"{HEAD} {TAIL}")
        rescan(f"{HEAD} {NEIGHBOUR_PLOTS} {TAIL}")
        assert rows(listing) == []
        listing.refresh_from_db()
        assert listing.description_clean == CLEAN

    GLUED_FACTS = "Žemės ūkio naudmenų našumo balas: 45.8; Atlikti kadastriniai matavimai;"

    @pytest.mark.parametrize(
        ("incoming", "logged"),
        [
            (f"{GLUED_FACTS} {NEIGHBOUR_PLOTS}", []),
            (
                f"{GLUED_FACTS.replace('Atlikti', 'Atlikti nauji')} {NEIGHBOUR_PLOTS}",
                ["description"],
            ),
        ],
    )
    def test_in_one_glued_sentence_only_the_call_me_coming_back_is_quiet(
        self, settings, incoming, logged
    ):
        """A text joined with spaces: the plots sentence runs on from the facts before it (no
        full stop after ";"), so the retired rule cut the whole run. Only the call-me sentence
        coming back is the parser's; a word the seller adds to the facts is not."""
        self.window_ends(settings, 0)
        listing = held(self.GLUED_FACTS)
        rescan(incoming)
        assert [field for field, _, _ in rows(listing)] == logged

    def test_one_day_after_the_window_the_return_is_logged(self, settings):
        self.window_ends(settings, -1)
        listing = held(OVER_CUT)
        rescan(clean_lines([HEAD, HOMESTEAD, TAIL]))
        assert [field for field, _, _ in rows(listing)] == ["description"]

    @pytest.mark.parametrize("line", [NEIGHBOUR_PLOTS, HOMESTEAD])
    def test_a_real_edit_beside_the_return_is_logged(self, settings, line):
        self.window_ends(settings, 3)
        listing = held(OVER_CUT)
        rescan(clean_lines([HEAD.replace("sodyba", "sodyba su tvenkiniu"), line, TAIL]))
        ((field, old, new),) = rows(listing)
        assert field == "description" and "tvenkiniu" in new
        listing.refresh_from_db()
        assert listing.description_clean == ""

    def test_a_deleted_line_beside_the_return_is_logged(self, settings):
        self.window_ends(settings, 3)
        listing = held(f"{HEAD}\nŠildymas dujinis, vanduo miesto, nuotekos vietinės.\n{TAIL}")
        rescan(clean_lines([HEAD, NEGOTIABLE, TAIL]))
        assert [field for field, _, _ in rows(listing)] == ["description"]

    def test_not_for_a_text_the_retired_rule_never_wrote(self, settings):
        """A stored text that still holds a line the retired rule cuts was not written by it:
        a line that appears beside that line's going is the seller's."""
        self.window_ends(settings, 3)
        listing = held(f"{HEAD}\nDėl apžiūros skambinkite.\n{TAIL}")
        rescan(f"{HEAD}\nNaujas stogas, sutvarkytas kiemas.\n{TAIL}")
        assert [field for field, _, _ in rows(listing)] == ["description"]

    def test_the_known_limit_a_whole_line_added_inside_the_window(self, settings):
        """What the two texts cannot tell apart: today's filter cut a call-me sentence from a
        line the retired rule cut whole, or the seller added that line. Inside the window it
        is taken for the first; after it, for the second (test above)."""
        self.window_ends(settings, 3)
        listing = held(OVER_CUT)
        rescan(f"{HEAD}\nNaujas stogas, sutvarkytas kiemas.\n{TAIL}")
        assert rows(listing) == []
