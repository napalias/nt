"""apps/listings/signature.py on stored texts: what `strip_signature` cuts, and when
`without_cut_signature` calls a difference the parser's. Pure Python, no database."""

from apps.listings.signature import (
    clean_lines,
    only_short_cuts,
    strip_signature,
    without_cut_signature,
)

FACTS = "Parduodamas namas su 12 a sklypu.\nŠildymas dujinis."
# A signature as the old spiders stored it: the phone numbers are gone (the scrub took them),
# their cue and the agent's name and title are left.
SIGNED = (
    f"{FACTS}\n"
    "Agentas Pavardenis\n"
    "Nekilnojamojo turto ekspertė\n"
    "Daugiau informacijos telefonu\n"
    "Dėl apžiūros kreipkitės.\n"
    "Daugiau nuotraukų rasite www.nt-pliusas.lt\n"
    "/"
)
# realu and aruodas join their lines with spaces: no line breaks are left.
SIGNED_ONE_LINE = (
    "Parduodamas namas su 12 a sklypu. Šildymas dujinis. ________ Sodas prižiūrėtas. "
    "Sertifikuota brokerė nr. 0000000 Dėl apžiūros skambinkite www.nt-pliusas.lt"
)


class TestStripSignature:
    def test_cuts_the_signature_and_keeps_the_facts(self):
        assert strip_signature(SIGNED) == f"{FACTS}\nDaugiau nuotraukų rasite"

    def test_a_text_joined_with_spaces_is_judged_by_its_sentences(self):
        assert strip_signature(SIGNED_ONE_LINE) == (
            "Parduodamas namas su 12 a sklypu. Šildymas dujinis. Sodas prižiūrėtas."
        )

    def test_a_call_me_word_never_takes_a_whole_one_line_text(self):
        text = "Namas su sodu ir garažu. Skambinkite vakarais."
        assert strip_signature(text) == "Namas su sodu ir garažu."

    def test_a_text_with_nothing_to_cut_comes_back_byte_for_byte(self):
        text = "Namas  su sodu. \n\n\t• Garažas\nPatogus susisiekimas su miestu"
        assert strip_signature(text) is text

    def test_untouched_lines_keep_their_formatting(self):
        text = "Namas  su sodu. \nSkambinkite.\n\t• Garažas"
        assert strip_signature(text) == "Namas  su sodu. \n\t• Garažas"

    def test_it_is_idempotent(self):
        for text in (SIGNED, SIGNED_ONE_LINE):
            once = strip_signature(text)
            assert strip_signature(once) == once

    def test_it_cuts_at_least_what_the_spiders_filter_cuts(self):
        """And the lines the scrub left of a contact line ("... telefonu", "/") as well."""
        by_the_spiders = clean_lines(SIGNED.split("\n")).split("\n")
        kept = strip_signature(SIGNED).split("\n")
        assert set(kept) <= set(by_the_spiders)
        assert set(by_the_spiders) - set(kept) == {"Daugiau informacijos telefonu", "/"}


class TestWithoutCutSignature:
    def test_the_signature_the_sighting_lost_is_taken_out(self):
        assert (
            without_cut_signature(SIGNED, FACTS).split()
            == (f"{FACTS}\nDaugiau nuotraukų rasite").split()
        )

    def test_a_piece_the_sighting_still_has_stays(self):
        incoming = f"{FACTS}\nDaugiau informacijos telefonu"
        kept = without_cut_signature(SIGNED, incoming)
        assert "Daugiau informacijos telefonu" in kept
        assert "kreipkitės" not in kept

    def test_a_stored_text_with_nothing_to_cut_comes_back_unchanged(self):
        stored = f"{FACTS}\nSodas prižiūrėtas."
        assert without_cut_signature(stored, FACTS) is stored

    def test_the_web_address_inside_a_kept_line(self):
        stored = "Visus skelbimus rasite puslapyje www.nt-pliusas.lt. Kviečiame apsilankyti!"
        incoming = "Visus skelbimus rasite puslapyje Kviečiame apsilankyti!"
        assert without_cut_signature(stored, incoming).split() == incoming.split()

    def test_empty_texts(self):
        assert without_cut_signature("", "Namas.") == ""
        assert strip_signature("") == ""


# Who is selling is a fact about the offer (no broker, no commission), not a job title.
SELLER_LINES = (
    "Namą parduoda pats savininkas",
    "Parduoda savininkas.",
    "Savininkas parduoda be tarpininkų",
    "Savininkė nuomoja trumpam laikui.",
)
OWNER_SIGNED = "\n".join(
    [
        "Parduodamas namas su 12 a sklypu.",
        *SELLER_LINES,
        "Agentas Pavardenis",
        "Įmonės savininkė",
    ]
)


class TestWhoIsSelling:
    def test_a_line_saying_who_sells_is_kept_and_the_title_under_a_name_is_cut(self):
        expected = "\n".join(["Parduodamas namas su 12 a sklypu.", *SELLER_LINES])
        assert clean_lines(OWNER_SIGNED.split("\n")) == expected
        assert strip_signature(OWNER_SIGNED) == expected

    def test_a_name_above_a_line_saying_who_sells_is_not_taken_for_a_signature(self):
        lines = ["Jonas Petraitis", "Parduoda savininkas."]
        assert clean_lines(lines) == "Jonas Petraitis\nParduoda savininkas."

    def test_a_text_joined_with_spaces_keeps_the_sentence_too(self):
        text = "Namas su sodu. Namą parduoda pats savininkas. Sertifikuota brokerė nr. 0000000"
        assert strip_signature(text) == "Namas su sodu. Namą parduoda pats savininkas."


class TestScrubbedContactWithNumberWord:
    def test_a_cue_followed_by_nr_or_numeriu_is_a_scrubbed_contact_line(self):
        for line in (
            "Daugiau informacijos telefonu Nr.",
            "Teirautis tel. nr.:",
            "Rašykite mob. numeriu",
        ):
            assert strip_signature(f"Namas.\n{line}") == "Namas."

    def test_a_number_word_without_a_cue_stays(self):
        text = "Namas.\nButo Nr."
        assert strip_signature(text) is text


class TestLeftoverPunctuation:
    def test_only_at_a_cut_or_the_end(self):
        stored = "Namas su sklypu. Šildymas dujinis!, nt-pliusas.lt. Garažas."
        incoming = "Namas su sklypu. Šildymas dujinis! Garažas"
        assert without_cut_signature(stored, incoming) == incoming
        elsewhere = "Namas su sklypu! Šildymas dujinis! Garažas."
        assert without_cut_signature(stored, elsewhere) != elsewhere


class TestWhoSellsWithAContact:
    """A line saying who sells loses its contact and keeps the fact (row 25 of the live scans)."""

    def test_the_spiders_filter_keeps_the_fact(self):
        for line in (
            "Parduoda savininkas, tel. +370 600 00000",
            "Parduoda savininkas telefonu +370 600 00000.",
            "Savininkas parduoda be tarpininkų, el. p. agent@example.invalid",
        ):
            kept = clean_lines(["Namas.", line])
            assert kept.split("\n")[0] == "Namas."
            assert "600" not in kept and "@" not in kept and "tel" not in kept.lower()
            assert kept.split("\n")[1].rstrip(".").endswith(("savininkas", "tarpininkų"))

    def test_the_stored_reading_cuts_the_same_leftover(self):
        assert strip_signature("Namas.\nParduoda savininkas,") == "Namas.\nParduoda savininkas"
        assert strip_signature("Namas.\nParduoda savininkas telefonu") == (
            "Namas.\nParduoda savininkas"
        )

    def test_a_pure_contact_line_and_the_agency_pitch_are_still_cut_whole(self):
        for line in (
            "Daugiau informacijos tel. +370 600 00000",
            "Skambinkite +370 600 00000",
            "PARDUODATE? Kreipkitės dėl nemokamos konsultacijos.",
        ):
            assert clean_lines(["Namas.", line]) == "Namas."


class TestOnlyShortCuts:
    """The rollout quiet rule's test: the sighting is the stored text with a few short runs
    of words deleted, nothing added, replaced or moved (words only: punctuation never counts)."""

    LIMITS = {"max_run_words": 25, "max_share": 0.5}
    TEXT = (
        "Parduodamas namas su 12 a sklypu ir papildomais pastatais. Šildymas dujinis. "
        "Daugiau informacijos Kretingos centre, šalia mokyklos ir parduotuvės."
    )

    def short(self, stored: str, incoming: str, **limits) -> bool:
        return only_short_cuts(stored, incoming, **{**self.LIMITS, **limits})

    def test_the_four_live_rows_shapes(self):
        """Rows 22 to 25 as the change log showed them (excerpts, so a description body in
        front, as the full texts had)."""
        body = "Parduodamas namas Kretingoje su 12 a sklypu, šildymas dujinis, vanduo miesto. "
        for stored, incoming in (
            ("…ir papildomais pastatais!,.", "…ir papildomais pastatais!"),
            ("Pardavimų vadovė Vardenė Pavardenė.", "Pardavimų vadovė Vardenė Pavardenė"),
            (
                "NEDOMINA. PARDUODA SAVININKAS. Daugiau informacijos telefonu Nr.",
                "NEDOMINA. PARDUODA SAVININKAS.",
            ),
            (
                "Atminimo vieta, koplytėlės, kryžiai. Parduoda savininkas,",
                "Atminimo vieta, koplytėlės, kryžiai.",
            ),
        ):
            assert self.short(body + stored, body + incoming), stored

    def test_a_leftover_lost_from_the_middle_of_one_paragraph(self):
        stored = "Namas su sodu. Daugiau informacijos Šildymas dujinis, vanduo miesto."
        assert self.short(stored, "Namas su sodu. Šildymas dujinis, vanduo miesto.")

    def test_refusals(self):
        assert not self.short(self.TEXT, self.TEXT + " Naujas stogas.")  # a word added
        assert not self.short(self.TEXT, self.TEXT.replace("12 a", "15 a"))  # replaced
        assert not self.short(self.TEXT, "Šildymas dujinis.", max_run_words=5)  # run too long
        assert not self.short(self.TEXT, "Šildymas dujinis.", max_share=0.2)  # share too big
        moved = (
            "Šildymas dujinis. Parduodamas namas su 12 a sklypu ir papildomais pastatais. "
            "Daugiau informacijos Kretingos centre, šalia mokyklos ir parduotuvės."
        )
        assert not self.short(self.TEXT, moved)  # a sentence moved
