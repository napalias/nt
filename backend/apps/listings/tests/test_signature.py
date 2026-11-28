"""apps/listings/signature.py on stored texts: what `strip_signature` cuts, and when
`without_cut_signature` calls a difference the parser's. Pure Python, no database."""

import time

from apps.listings.scrub import scrub_text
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


# --- A "call me" word is judged by its sentence, not by its line (28 Nov) -------------------
# Real sentences about the property from the ads the whole-line rule cut on 28 Nov (no names
# in them); every person, agency and contact below is made up.

HOMESTEAD = (
    "SKAMBINKIT, DERĖKIMĖS, TEGUL SVAJONĖS PILDOSI. Sodyboje gausu vaismedžių ir vaiskrūmių: "
    "trešnės, vyšnios, serbentai, avietės, šilauogės, obelys, kriaušės, slyvos, lazdyno ir "
    "graikinių riešutų medžiai. Namui priklauso – ūkinis pastatas (garažas, daržinė, malkinė), "
    "priestatas – pavėsinė su židiniu (55 kv.m.), terasa. Kieme yra šulinys, supynės, voljeras "
    "šunims. Namas dalinai renovuotas: keistas ir apšiltintas stogas, pakeistos durys, langai, "
    "yra kieto kuro krosnis (Išsaugota senovinė koklinė krosnis), oras-oras sistema. "
    "BENDRA INFORMACIJA - Bendras namo plotas 106,13 kv.m.; - Kambarių skaičius 4. "
    "- Statybos metai – 1975 m.; ŪKINIS PASTATAS – Garažas 33 kv.m., Daržinė 39 kv.m."
)
HOMESTEAD_FACTS = HOMESTEAD.removeprefix("SKAMBINKIT, DERĖKIMĖS, TEGUL SVAJONĖS PILDOSI. ")
NEIGHBOUR_PLOTS = (
    "Yra galimybė įsigyti ir gretimus sklypus – jei reikia didesnio ploto (1.6188 ha) arba "
    "ieškote kelių sklypų vienoje vietoje, susisiekite, aptarsime galimybes!"
)
UTILITIES = (
    "Komunikacijos: miesto tinklai – vanduo šalia sklypo, nuotekos kiek toliau (reikia kreiptis "
    "į Kretingos savivaldybę dėl prisijungimo sąlygų)"
)
HANDED_OVER = (
    "- Namas bus priduotas 100 proc. ( dėl namo statybos detalių ir terminų kreiptis atskirai)."
)
NEGOTIABLE = "Kaina galime derinti,arba galite siūlyti savo kainaParduoda savininkas"
# As stored (the scrub took the number after "telefonu") and as the page has it.
OWNER_LINE = f"Daugiau informacijos telefonu. Skambinti galite bet kada.{NEGOTIABLE}"
OWNER_PAGE_LINE = (
    f"Daugiau informacijos telefonu +370 600 00000. Skambinti galite bet kada.{NEGOTIABLE}"
)
HEAD = "Parduodama sodyba Kretingos rajone."
TAIL = "Vanduo: šulinys, vietinis vandentiekis"


def both_readings(line: str, page_line: str | None = None) -> tuple[str, str]:
    """(the spiders' filter over a page with this line, the stored-side reading of the text)."""
    page = clean_lines([HEAD, page_line or line, TAIL])
    stored = strip_signature("\n".join([HEAD, line, TAIL]))
    return page, stored


class TestFactsAroundACallMeWordAreKept:
    """K1 of the 28 Nov fix: the whole-line rule cut these facts, silently."""

    def test_a_paragraph_that_opens_with_a_call_me_sentence(self):
        for kept in both_readings(HOMESTEAD):
            assert kept == "\n".join([HEAD, HOMESTEAD_FACTS, TAIL])

    def test_the_same_paragraph_in_a_text_joined_with_spaces(self):
        assert strip_signature(f"{HEAD} {HOMESTEAD} {TAIL}") == f"{HEAD} {HOMESTEAD_FACTS} {TAIL}"

    def test_a_sentence_offering_the_neighbouring_plots_is_kept_whole(self):
        for kept in both_readings(NEIGHBOUR_PLOTS):
            assert NEIGHBOUR_PLOTS in kept.split("\n")

    def test_applying_to_the_municipality_is_not_a_call_me(self):
        for kept in both_readings(UTILITIES):
            assert UTILITIES in kept.split("\n")

    def test_a_handover_fact_with_a_contact_aside_keeps_the_fact(self):
        for kept in both_readings(HANDED_OVER):
            assert "Namas bus priduotas 100 proc." in kept

    def test_a_run_on_line_keeps_the_price_and_who_sells(self):
        for kept in both_readings(OWNER_LINE, OWNER_PAGE_LINE):
            assert kept == "\n".join([HEAD, NEGOTIABLE, TAIL])

    def test_the_one_line_readings_of_the_same_facts(self):
        """realu and aruodas join their lines with spaces: the stored text has no line breaks."""
        facts = "Žemės ūkio naudmenų našumo balas: 45.8; Atlikti kadastriniai matavimai."
        contact = (
            "Dėl išsamesnės informacijos ar apžiūros kreiptis: Vardenė Pavardenė | "
            "Agentūra Pavyzdys El. p.: [email protected]"
        )
        kept = strip_signature(f"{facts} {NEIGHBOUR_PLOTS} {contact}")
        assert kept == f"{facts} {NEIGHBOUR_PLOTS}"
        windows = (
            "Langų rėmai iš vidaus balti, iš lauko tamsiai pilkos (antracito) spalvos. - Lauko "
            f"durys - atitinkančios A+ klasę. {HANDED_OVER} INŽINERINIAI TINKLAI: - Šildymas"
        )
        assert strip_signature(windows) == windows


class TestCallMeSentencesStillGo:
    """K2: a sentence whose whole point is "call me" goes, however long, and whoever it names;
    so do a contact label, a separator and a name with its title under it."""

    FACTS = "Namas su sodu."

    def assert_cut(self, line: str, kept: str = "") -> None:
        expected = "\n".join(part for part in (self.FACTS, kept) if part)
        assert clean_lines([self.FACTS, line]) == expected, line
        assert strip_signature(f"{self.FACTS}\n{line}") == expected, line

    def test_call_me_sentences(self):
        for line in (
            "PARDUODATE? Kreipkitės dėl nemokamos konsultacijos, padėsime nustatyti Jūsų "
            "objekto rinkos kainą.",
            "Netinka objektas? Kreipkitės – rasime alternatyvų.",
            "Reikia profesionalios fotosesijos, publikavimo ar NT atstovavimo? — Susisiekite.",
            "Dėl išsamesnės informacijos ar apžiūros kreiptis į nekilnojamojo turto brokerę "
            "Vardenę Pavardenę.",
            "DĖL IŠSAMESNĖS INFORMACIJOS AR APŽIŪROS KREIPTIS Į NT BROKERĘ VARDENĘ PAVARDENĘ.",
            "Todėl kviečiame kreiptis tiesiai į „Pavyzdžio būstą“, nes išsamesnę ir dar "
            "detalesnę informaciją Jūs sužinosite pokalbio ar susitikimo metu.",
            "DĖL SMULKESNĖS informacijos paskambinkite man žemiau nurodytu telefonu, mielai "
            "atsakysiu į visus Jūsų klausimus, turiu planus, ir kitą informaciją apie šį objektą.",
            "Dėl 12 a sklypo apžiūros kreipkitės į Vardenę Pavardenę.",
            "Dėl apžiūros skambinkite V. Pavardenei.",
            "Teiraukitės telefonu: Vardenė",
            "Dėl kainos ir apžiūros kreipkitės – Vardenė",
            "Sudomino šis objektas? Drąsiai kreipkitės skambučiu ar žinute, suteiksime visą jums "
            "reikalingą informaciją.",
            "DĖL IŠSAMESNĖS INFORMACIJOS AR APŽIŪROS KREIPTIS Tel. 060000000",
        ):
            self.assert_cut(line)

    def test_a_pitch_keeps_only_what_is_not_call_me(self):
        self.assert_cut(
            "PIRKĖJAI, kyla klausimų? Norite apžiūrėti? Skambinkite ar rašykite! "
            "Susitarsime dėl apžiūros.",
            kept="Susitarsime dėl apžiūros.",
        )

    def test_labels_separators_and_a_titled_name(self):
        for line in ("El. p.: [email protected]", "Tel.: +370 600 00000", "www.pavyzdys.lt"):
            self.assert_cut(line)
        lines = [self.FACTS, "-----------", "Vardenė Pavardenė", "Sertifikuota NT brokerė"]
        assert clean_lines(lines) == self.FACTS
        assert strip_signature("\n".join(lines)) == self.FACTS

    def test_a_contact_lead_glued_to_the_ads_heading(self):
        """realu joins the lines with spaces: the call-me, the name and the heading run together.
        The lead goes, the heading stays, the name does not come back."""
        heading = "22 ARAI VOS 4 KM IKI PALANGOS – VIETA, KURIĄ GALITE PERKURTI PAGAL SAVE"
        kept = strip_signature(f"Teiraukitės telefonu: Vardenė {heading} Jeigu ieškote vietos.")
        assert kept == f"{heading} Jeigu ieškote vietos."

    def test_no_sentence_split_after_an_initial_or_an_abbreviation(self):
        text = "Dėl apžiūros skambinkite J. Pavardenei. Plotas 120 kv.m. ir 6 a sklypas."
        assert strip_signature(text) == "Plotas 120 kv.m. ir 6 a sklypas."
        assert clean_lines([text]) == "Plotas 120 kv.m. ir 6 a sklypas."

    def test_a_name_with_its_title_glued_into_a_kept_sentence(self):
        """realu joins its lines with spaces: the signature runs into the next sentence."""
        text = (
            "Pirkėjams paslaugos nekainuoja. Vardenė Pavardenė, NT brokerė Daugiau pasiūlymų "
            "rasite svetainėje. Pardavimų vadybininkė Vardenė"
        )
        kept = strip_signature(text)
        assert "Pavardenė" not in kept and "Vardenė" not in kept
        assert "Daugiau pasiūlymų rasite svetainėje." in kept
        rest = "Daugiau pasiūlymų rasite mūsų svetainėje ir socialiniuose tinkluose."
        assert clean_lines([f"Vardenė Pavardenė, NT brokerė {rest}"]) == rest
        # a short line too: the name and title go, the rest is not a job title (third pass;
        # the first pass cut the whole line)
        assert clean_lines(["Vardenė Pavardenė, NT brokerė Daugiau pasiūlymų."]) == (
            "Daugiau pasiūlymų."
        )
        # a title line with nothing else on it still goes whole
        assert clean_lines(["Vardenė Pavardenė, NT brokerė"]) == ""

    def test_a_signature_glued_into_one_sentence(self):
        text = 'Namas su sodu. NT brokeriai UAB "Pavyzdys" el. p.: [email protected] Vardenė'
        assert strip_signature(text) == "Namas su sodu."

    def test_a_question_before_a_call_me_sentence_of_a_text_joined_with_spaces(self):
        text = "Namas su sodu. PARDUODATE? Kreipkitės dėl nemokamos konsultacijos."
        assert strip_signature(text) == "Namas su sodu."

    def test_a_question_line_above_a_call_me_line_stays_as_it_always_did(self):
        """Noise, but the retired rule kept it too: cutting it now would make the first scan of
        every such ad differ from its stored text."""
        lines = ["Namas su sodu.", "Norite parduoti?", "Skambinkite mums."]
        assert clean_lines(lines) == "Namas su sodu.\nNorite parduoti?"


# --- Second pass: the contact rule is judged by the sentence too (28 Nov) ---------------------


def page_and_stored(line: str) -> tuple[str, str]:
    """(the spiders' filter over a page line with its number, the stored-side reading of what
    the scrub made of that line earlier)."""
    return clean_lines([line]), strip_signature(scrub_text(line))


class TestAContactSentenceTakesOnlyItself:
    """Item 1: a call-me usually carries its number, so a line with a cue and a number in it
    loses only the sentence that is the contact."""

    def test_the_contact_sentence_at_the_end_of_a_paragraph(self):
        for line, kept in (
            (
                "Namas mūrinis, 120 kv.m., šildomas dujomis. Sklypas 12 arų. "
                "Daugiau informacijos tel. +370 600 00000.",
                "Namas mūrinis, 120 kv.m., šildomas dujomis. Sklypas 12 arų.",
            ),
            (
                "Parduodamas mūrinis namas su 10 arų sklypu. Skambinkite +370 600 00000.",
                "Parduodamas mūrinis namas su 10 arų sklypu.",
            ),
            (
                "SKAMBINKIT, DERĖKIMĖS, TEGUL SVAJONĖS PILDOSI. Sodyboje gausu vaismedžių ir "
                "vaiskrūmių. Kieme yra šulinys. Tel. +370 600 00000",
                "Sodyboje gausu vaismedžių ir vaiskrūmių. Kieme yra šulinys.",
            ),
        ):
            page, stored = page_and_stored(line)
            assert page == kept, line
            # The scrub took "tel." with the number: the stored side keeps the facts and may
            # keep "Daugiau informacijos." (the leftover the rollout rule is for).
            assert stored.startswith(kept), line

    def test_the_stored_remnant_of_a_contact_sentence(self):
        text = "Namas mūrinis, 120 kv.m.\nSklypas 12 arų. Daugiau informacijos tel."
        assert strip_signature(text) == "Namas mūrinis, 120 kv.m.\nSklypas 12 arų."

    def test_one_sentence_with_a_fact_and_a_contact_keeps_the_fact(self):
        line = "Yra elektra ir vanduo, tel. +370 600 00000, sklypas aptvertas, 8 arai."
        kept = "Yra elektra ir vanduo, sklypas aptvertas, 8 arai."
        assert page_and_stored(line) == (kept, kept)

    def test_a_capitalised_word_beside_the_contact_takes_the_sentence(self):
        """It may be a name: the sentence goes whole, fact and all."""
        for line in (
            "Yra elektra, tel. +370 600 00000 Vardenė, 8 arai.",
            "Yra elektra, Vardenė tel. +370 600 00000, 8 arai.",
        ):
            assert clean_lines([line]) == "", line

    def test_a_name_sentence_beside_a_contact_sentence_goes_with_it(self):
        assert clean_lines(["Namas su sodu. Vardenė Pavardenė. Tel. +370 600 00000"]) == (
            "Namas su sodu."
        )
        assert clean_lines(["Tel. +370 600 00000. Vardenė Pavardenė"]) == ""

    def test_a_job_title_line_is_measured_without_its_contact(self):
        """The page line has the number and is long; what the scrub stored is short. Both
        readings must take it for the job-title line it is (a saved skelbiu page)."""
        line = "NT agentams – kviečiame bendradarbiauti! Tel. +370 600 00000."
        assert page_and_stored(line) == ("", "")

    def test_one_sentence_of_contact_only_still_goes_whole(self):
        """On the page. The scrub took "tel." with the number, so the stored side keeps
        "Daugiau informacijos": the leftover the rollout rule is for (unchanged)."""
        for line in ("Daugiau informacijos tel. +370 600 00000", "Skambinkite +370 600 00000"):
            assert clean_lines([line]) == "", line

    def test_a_fact_with_a_unit_beside_a_call_me_and_its_number(self):
        """First pass: cut whole (the number made it a contact). Now the number and its cue
        go; the fact and the call-me after it stay (item 2)."""
        line = "Sklypas 12 a, skambinkite tel. +370 600 00000"
        assert page_and_stored(line) == ("Sklypas 12 a, skambinkite", "Sklypas 12 a, skambinkite")


class TestACallMeAfterContentStays:
    """Item 2: a fact without a unit shares its sentence with the call-me."""

    def test_content_before_the_call_me_keeps_the_sentence(self):
        for line in (
            "Kaina derinama, skambinkite.",
            "Namas šildomas dujomis, dėl apžiūros skambinkite.",
        ):
            assert clean_lines([line]) == line
            assert strip_signature(line) == line

    def test_these_may_stay_now_they_name_no_one(self):
        for line in (
            "Esame pasiruošę bendradarbiauti, todėl dėl nepriekaištingo būsto fotografavimo, "
            "publikavimo ir atstovavimo kviečiame susisiekti.",
            "Darbo dienomis geriau skambinti nuo 15:00 iki 20:00 val.",
        ):
            assert clean_lines([line]) == line

    def test_a_call_me_opening_its_sentence_or_after_a_lead_in_still_goes(self):
        """Shapes from the 112 runs the first pass still cut (names made up)."""
        facts = "Namas su sodu."
        for line, kept in (
            ("Jei norite parduoti, pirkti ar nuomoti savo turtą, skambinkite, visada padėsiu.", ""),
            ("Jeigu Jūs parduodate ar ieškote panašaus objekto – kreipkitės, mielai padėsiu.", ""),
            ("Susisiekite dėl išsamesnės informacijos, namo projekto ir apžiūros.", ""),
            ("Skambinkite ir suteiksiu daugiau informacijos, susitarsime dėl apžiūros.", ""),
            ("Kviečiame susisiekti dėl papildomos informacijos ir apžiūros.", ""),
            ("Dėl kainos, papildomos informacijos ir apžiūros kviečiame susisiekti.", ""),
            ("Susidomėjote? Kviečiame susisiekti ir atvykti apžiūrėti namo gyvai!", ""),
            (
                "Puiki vieta mieste! Turite klausimų? Nedvejokite ir susisiekite!",
                "Puiki vieta mieste!",
            ),
            ("Visais rūpimais klausimais galite kreiptis telefono numeriu ar el. paštu.", ""),
            ("Daugiau informacijos gausite paskambinę vadybininkei Vardenei.", ""),
            ("(Prašome rašyti asmeniškai arba skambinti – komentarų neseku)", ""),
            ("Norite parduoti? Kreipkitės - pasirūpinsime sklandžiu pardavimo procesu.", ""),
            ("Susisiekite su „Pavyzdžio grupė“ – suderinsime Jums patogų laiką.", ""),
            ("Drąsiai kreipkitės skambučiu ar žinute, suteiksime visą informaciją.", ""),
            ("Todėl kviečiame kreiptis tiesiai į Pavyzdžio būstą.", ""),
            ("Dėl išsamesnės informacijos ir namo apžiūros susisiekite telefonu.", ""),
            (
                "Tai objektas pajamoms. Paskambinkite ir įvertinkite tai gyvai.",
                "Tai objektas pajamoms.",
            ),
            (
                "Sudomino objektas? Skambinkite. Dirbame ir savaitgaliais.",
                "Dirbame ir savaitgaliais.",
            ),
        ):
            expected = "\n".join(part for part in (facts, kept) if part)
            assert clean_lines([facts, line]) == expected, line
            assert strip_signature(f"{facts}\n{line}") == expected, line


class TestTheGapAContactLeaves:
    """Item 4: what is left where a number went reads as plain punctuation."""

    def test_a_comma_before_a_full_stop(self):
        line = "Namas 100 kv.m. Parduoda savininkas, tel. +370 600 00000. Kaina derinama."
        kept = "Namas 100 kv.m. Parduoda savininkas. Kaina derinama."
        assert page_and_stored(line) == (kept, kept)

    def test_a_mark_before_a_separator_of_dots_is_not_a_gap(self):
        text = "Įrengimo lygis: įrengtas;............................ KOMUNIKACIJOS: vietinės."
        assert strip_signature(text) is text


def test_a_call_me_after_an_information_lead_in_goes():
    """What the scrub left of "Papildomos informacijos kreiptis šiais numeriais: <numbers>"."""
    text = "Namas su sodu.\nPapildomos informacijos kreiptis šiais numeriais:;;"
    assert strip_signature(text) == "Namas su sodu."


# --- Third pass: what the owner's stored texts still held (28 Nov) ---------------------------


def both_cut_to(lines: list[str], expected: str) -> None:
    """The page's lines and the same lines as stored (scrubbed) both give `expected`."""
    assert clean_lines(lines) == expected, lines
    assert strip_signature(scrub_text("\n".join(lines))) == expected, lines


class TestPhoneLabelsASellerWrites:
    """Items 1 and 2: "Telefonu : 8+370…" at the head of a line is a contact label."""

    def test_label_forms(self):
        for line in (
            "Telefonu : 8+37060000000",
            "Telefonu : 8 (600) 0-000 x",  # a spelling the scrub does not know (7 digits)
            "Telefonai: 8 600 00000, 8 600 00001",
            "Tel. nr. 8 600 00000",
        ):
            both_cut_to(["Namas su sodu.", line], "Namas su sodu.")

    def test_the_lone_e_mail_label_of_one_agency(self):
        both_cut_to(["Namas su sodu.", "e.l.;", "[email protected]"], "Namas su sodu.")

    def test_a_line_about_the_phone_line_is_not_a_label(self):
        line = "Telefono ryšys geras visame sklype."
        both_cut_to(["Namas su sodu.", line], f"Namas su sodu.\n{line}")


class TestAManagerIsAJobTitle:
    """Item 3: "vadovas / vadovė" is a job title; "vadovaujantis" is not."""

    def test_the_title_and_the_name_on_it_go(self):
        both_cut_to(
            ["Namas su sodu.", "e.l.;", "Pardavimų vadovė Vardenė Pavardenė"], "Namas su sodu."
        )

    def test_in_a_text_joined_with_spaces(self):
        text = "Namas su sodu. Šildymas dujinis. e.l.; Pardavimų vadovė Vardenė Pavardenė"
        kept = strip_signature(text)
        assert "Vardenė" not in kept and "Pavardenė" not in kept
        assert kept.startswith("Namas su sodu. Šildymas dujinis.")

    def test_following_a_plan_is_a_fact(self):
        line = "Vadovaujantis detaliuoju planu, sklype galima statyti namą."
        both_cut_to(["Namas su sodu.", line], f"Namas su sodu.\n{line}")

    def test_a_title_word_inside_an_e_mail_address_is_not_a_job_title(self):
        # "agent@..." holds "agent". The address is a contact, not the line's job title: the
        # line keeps its fact and loses the number and the address, on the page and as stored
        # (scrapers/tests/test_listing_text.py pins the page side of the same line).
        line = "Namas Kretingoje, +370 600 00000, arba agent@example.invalid, geras."
        for kept in (clean_lines([line]), strip_signature(scrub_text(line))):
            assert "Namas Kretingoje" in kept and "geras" in kept, kept
            assert "370" not in kept and "@" not in kept, kept


class TestALoneNameBesideATitleOrContact:
    """Item 4: a name line of two or three words, Title Case or capitals, directly above or
    below a line cut as a job title or a contact."""

    FACTS = "Namas su sodu."
    REST = "Šildymas dujinis."

    def test_below_a_title_in_capitals(self):
        both_cut_to(
            [self.FACTS, "NT brokerė", "VARDENĖ PAVARDENĖ", self.REST], f"{self.FACTS}\n{self.REST}"
        )

    def test_below_a_title_in_title_case(self):
        both_cut_to(
            [self.FACTS, "NT brokeris", "Vardenis Pavardenis", self.REST],
            f"{self.FACTS}\n{self.REST}",
        )

    def test_below_and_above_a_contact_line(self):
        assert clean_lines([self.FACTS, "Tel. +370 600 00000", "Vardenė Pavardenė", self.REST]) == (
            f"{self.FACTS}\n{self.REST}"
        )
        assert clean_lines([self.FACTS, "VARDENĖ PAVARDENĖ", "Mob. +370 600 00000"]) == self.FACTS

    def test_a_heading_beside_nothing_cut_stays(self):
        """ "PRIE JŪROS" is no heading word: only where it stands keeps it."""
        lines = [self.FACTS, "PRIE JŪROS", self.REST]
        both_cut_to(lines, "\n".join(lines))

    def test_a_heading_beside_a_contact_line_stays(self):
        """Common heading words are never a name, also directly under a contact line."""
        assert clean_lines(["Tel. +370 600 00000", "BENDRA INFORMACIJA", "Plotas 120 kv. m."]) == (
            "BENDRA INFORMACIJA\nPlotas 120 kv. m."
        )

    def test_a_heading_with_a_colon_or_a_short_word_beside_a_contact_stays(self):
        """Found by the replay: "NT PIRKIMAS:" under a contact line was taken for a name."""
        for heading in ("NT PIRKIMAS:", "NT PIRKIMAS", "PIRKĖJAMS:"):
            assert clean_lines(["Tel. +370 600 00000", heading, self.REST]) == (
                f"{heading}\n{self.REST}"
            ), heading

    def test_a_name_and_a_number_on_one_line_is_a_contact_line(self):
        """Found by the replay: a stored line of a name and a 06-spelled mobile, no cue. The
        stored text still holds the number (the old scrub missed it); once the scrub took it,
        a bare name is left that nothing marks, as with every scrubbed contact."""
        lines = [self.FACTS, "Vardenė Pavardenė 060000001", self.REST]
        expected = f"{self.FACTS}\n{self.REST}"
        assert clean_lines(lines) == expected
        assert strip_signature("\n".join(lines)) == expected
        # a fact with a number beside it is no such line
        lines = [self.FACTS, "Plotas 120 kv. m", self.REST]
        both_cut_to(lines, "\n".join(lines))

    def test_only_directly_beside(self):
        lines = ["NT brokerė", self.REST, "VARDENĖ PAVARDENĖ"]
        assert clean_lines(lines) == f"{self.REST}\nVARDENĖ PAVARDENĖ"

    def test_four_words_are_not_a_name(self):
        lines = ["NT brokerė", "Jauki Sodyba Prie Jūros", self.REST]
        assert clean_lines(lines) == f"Jauki Sodyba Prie Jūros\n{self.REST}"


# One long line must not stall the filter (the precedent and its bound: test_scrub.py). The
# sentence splitter and the measure test were quadratic on these: 20 000 dots took 22 s, a run
# of 20 000 digits 69 s; linear, each takes well under a second.
LONG_LINES = {
    "a separator of dots": "Namas. " + "." * 20_000 + " Skambinkite.",
    "a run of digits in a call-me": "Skambinkite " + "1 " * 20_000 + "x",
    "a call-me with no colon": "Skambinkite " + "žodis " * 20_000,
    "questions before a call-me": "Ar? " * 5_000 + "Skambinkite.",
}


def test_a_long_line_is_read_in_linear_time():
    for name, text in LONG_LINES.items():
        started = time.perf_counter()
        strip_signature(text)
        clean_lines([text])
        assert time.perf_counter() - started < 5.0, name
