"""A broker's signature never reaches a stored description (CLAUDE.md rule 6).

The saved skelbiu, alio, realu and domoplius pages end with an agency signature: a "call me"
sentence, the broker's name and phone, a licence number, a web address. The spiders cut those
lines before the item exists; `ScrubPipeline` stays the second net for phone numbers and
e-mails. The facts about the property stay: every other line comes through unchanged.
No network, no database.
"""

import re
import unittest

from spider_helpers import make_response, make_spider, read_fixture

from realestate_spiders.spiders.listings.alio import AlioSpider
from realestate_spiders.spiders.listings.capital import CapitalSpider, clean
from realestate_spiders.spiders.listings.domoplius import DomopliusSpider
from realestate_spiders.spiders.listings.realu import RealuSpider
from realestate_spiders.spiders.listings.skelbiu import SkelbiuSpider
from realestate_spiders.spiders.listings.text import clean_lines

URL = "https://example.invalid/listing"
DOMOPLIUS_PLOT = (
    "https://domoplius.lt/skelbimai/parduodamas-sklypas-kretingos-r-sav-kretingoje-sodziaus-g-"
    "8813536.html"
)
DOMOPLIUS_HOUSE = (
    "https://domoplius.lt/skelbimai/"
    "parduodamas-gyvenamasis-namas-kretingos-r-sav-kretingoje-8816944.html"
)
# What a signature carries: none of it may be stored.
SIGNATURE_WORDS = re.compile(
    r"kreip|skambin|susisiekite|broker|example\.invalid|\+370|www\.|https?://|el\.\s*p", re.I
)


def response(fixture: str, url: str = URL):
    return make_response(url, read_fixture(fixture))


def skelbiu_lines(fixture: str) -> list[str]:
    """The description's text lines as the page has them, before any filter."""
    nodes = response(fixture).xpath(
        '//div[contains(@class,"item-description")]//div[@class="description"]'
        "//text()[not(ancestor::a[contains(@class,'__cf_email__')])]"
    )
    return [" ".join(n.split()) for n in nodes.getall() if n.strip()]


def alio_lines(fixture: str) -> list[str]:
    nodes = response(fixture).css("#av2-desc .av2-desc__line").xpath(".//text()").getall()
    return [" ".join(n.split()) for n in nodes if n.strip()]


class SignatureCheck(unittest.TestCase):
    def assert_only_these_lines_dropped(
        self, raw: list[str], stored: str, dropped: list[str]
    ) -> None:
        """`stored` is `raw` without exactly `dropped`, every other line unchanged."""
        for line in dropped:
            self.assertIn(line, raw)  # the signature really is on the saved page
        self.assertEqual(stored.split("\n"), [line for line in raw if line not in dropped])
        self.assertIsNone(SIGNATURE_WORDS.search(stored), stored)


class SkelbiuSignatureTest(SignatureCheck):
    def test_the_brokers_signature_is_cut_and_the_facts_stay(self) -> None:
        stored = make_spider(SkelbiuSpider)._description(response("skelbiu_detail_house.html"))
        self.assert_only_these_lines_dropped(
            skelbiu_lines("skelbiu_detail_house.html"),
            stored,
            [
                "DĖL IŠSAMESNĖS INFORMACIJOS AR APŽIŪROS KREIPTIS Į NEKILNOJAMOJO TURTO BROKERĮ",
                "AGENTĄ PAVARDENĮ Tel.: +370 600 00000 arba el.p.: agent@example.invalid",
                "Netinka objektas? Kreipkitės – rasime alternatyvų.",
                "https://www.example.invalid/agent",
                "PARDUODATE? Kreipkitės dėl nemokamos konsultacijos, padėsime nustatyti Jūsų "
                "objekto rinkos kainą.",
                "NT agentams – kviečiame bendradarbiauti!",
            ],
        )
        self.assertIn("• Žemės sklypo plotas: 0.0634 ha;", stored)
        self.assertIn("PIRKĖJUI KOMISINIS MOKESTIS NETAIKOMAS!!!", stored)

    def test_a_contact_block_with_its_label(self) -> None:
        fixture = "skelbiu_detail_house_outside_area.html"
        stored = make_spider(SkelbiuSpider)._description(response(fixture))
        self.assert_only_these_lines_dropped(
            skelbiu_lines(fixture),
            stored,
            [
                "NT brokerius kviečiame bendradarbiauti.",
                "Kontaktai:",
                "El. paštas: agent@example.invalid",
                "Tel.: +370 600 00000 / +370 600 00000",
            ],
        )

    def test_a_more_information_by_phone_sentence(self) -> None:
        fixture = "skelbiu_detail_flat.html"
        stored = make_spider(SkelbiuSpider)._description(response(fixture))
        self.assert_only_these_lines_dropped(
            skelbiu_lines(fixture), stored, ["Daugiau informacijos telefonu +370 600 00000"]
        )


class AlioSignatureTest(SignatureCheck):
    def test_licence_phone_web_address_and_call_me_lines_are_cut(self) -> None:
        stored = make_spider(AlioSpider)._description(response("alio_detail_house.html"))
        self.assert_only_these_lines_dropped(
            alio_lines("alio_detail_house.html"),
            stored,
            [
                "Sertifikuota brokerė nr. 0000000",
                "Mob. +370 600 00000",
                "www.example.invalid",
                "Norite, kad Jūsų nekilnojamojo turto skelbimas būtų toks pat reprezentatyvus ir "
                "plačiai reklamuojamas? Skambinkite ir mes tuo pasirūpinsime!",
                "Reikia profesionalios fotosesijos, publikavimo ar NT atstovavimo? — Susisiekite.",
            ],
        )
        for fact in ("Plotas: 9 arai", "Bendras plotas: 66,39 m²", "Kaina: 34 500 eurų."):
            self.assertIn(fact, stored.split("\n"))


class OtherSpidersSignatureTest(unittest.TestCase):
    """realu and domoplius had the same gap: realu dropped only a contact line with a number
    in it, domoplius stored the text as given."""

    def test_realu_plot_signature(self) -> None:
        sp = make_spider(RealuSpider, target="plot")
        stored = sp._description(response("realu_detail_site_vydmantai.html"))
        self.assertIsNone(SIGNATURE_WORDS.search(stored), stored)
        for gone in ("stanislovasnt", "facebook", "email", "PAVARDEN", "agentams"):
            self.assertNotIn(gone, stored)
        self.assertIn("PIRKĖJUI KOMISINIS MOKESTIS NETAIKOMAS!!!", stored)
        self.assertIn("Daugiau nuotraukų šio objekto rasite:", stored)

    def test_realu_web_address_inside_a_line(self) -> None:
        stored = make_spider(RealuSpider)._description(response("realu_detail_house_reserved.html"))
        self.assertNotIn("capital.lt", stored)
        self.assertIn("mūsų internetiniame puslapyje", stored)  # the rest of the line stays

    def test_domoplius_call_me_sentence(self) -> None:
        sp = make_spider(DomopliusSpider, target="plot")
        items = list(sp.parse_detail(response("domoplius_detail_plot.html", DOMOPLIUS_PLOT)))
        stored = items[0]["description"]
        self.assertNotIn("Susisiekite", stored)
        # A fact for the buyer, though it sits in the agency's block: kept.
        self.assertIn("Pirkimo atveju taikomas tarpininkavimo mokestis", stored)
        self.assertIn("Kretingos miesto infrastruktūra pasiekiama automobiliu.", stored)


class WhoIsSellingTest(unittest.TestCase):
    """A line saying the owner sells is a fact about the offer (no broker, no commission);
    "Įmonės savininkė" under a name, as the pamario-nt pages sign, is a job title."""

    def test_the_seller_line_stays_and_the_agencys_title_goes(self) -> None:
        lines = [
            "Parduodamas namas su 12 a sklypu.",
            "Namą parduoda pats savininkas",
            "Parduoda savininkas.",
            "Agentas Pavardenis",
            "Įmonės savininkė",
        ]
        self.assertEqual(
            clean_lines(lines),
            "Parduodamas namas su 12 a sklypu.\nNamą parduoda pats savininkas\nParduoda savininkas.",
        )

    def test_the_saved_pamario_nt_signature_is_still_cut(self) -> None:
        """The name and title as the saved pages set them (in the broker box, which the spider
        does not read; the filter must still cut them where an agency types them as text)."""
        for fixture in ("pamario_nt_detail_house.html", "pamario_nt_detail_plot_gargzdai.html"):
            with self.subTest(fixture):
                box = response(fixture).css(".objektai_brokeriai .sus_inline_block")[0]
                lines = [t.strip() for t in box.css("span::text").getall()]
                self.assertEqual(lines, ["Agentas Pavardenis", "Įmonės savininkė"])
                self.assertEqual(clean_lines(["Namas su sodu.", *lines]), "Namas su sodu.")

    def test_the_saved_skelbiu_seller_sentence_stays(self) -> None:
        line = "Butą parduoda savininkai, kviečiame apžiūrėti, galbūt tai Jūsų naujieji namai?!"
        self.assertIn(line, skelbiu_lines("skelbiu_detail_flat.html"))
        singular = line.replace("savininkai", "savininkas")
        self.assertEqual(clean_lines([line, singular]), f"{line}\n{singular}")


class OrdinaryDescriptionTest(unittest.TestCase):
    """A description with no signature comes through exactly as the page has it."""

    def test_capital_house(self) -> None:
        page = response("capital_detail_darbenai.html")
        raw = [clean(t) for t in page.css("div.realty-description::text").getall()]
        raw = [line for line in raw if line and not line.startswith("Trumpa nuoroda")]
        self.assertEqual(make_spider(CapitalSpider)._description(page), "\n".join(raw))

    def test_realu_house(self) -> None:
        page = response("realu_detail_house.html")
        raw = " ".join(clean(p) for p in page.css("#accordion-3 .height-limit p ::text").getall())
        self.assertEqual(make_spider(RealuSpider)._description(page), clean(raw))

    def test_domoplius_plot_keeps_its_own_line_breaks_and_tabs(self) -> None:
        """Without the call-me line nothing is cut, so the portal's text is kept byte for
        byte (its tab bullets and trailing spaces too): the stored ad's hash does not move."""
        sp = make_spider(DomopliusSpider, target="plot")
        signature = "\\n\\nSusisiekite – padėsime rasti geriausią sprendimą!"
        markup = read_fixture("domoplius_detail_plot.html")
        self.assertIn(signature, markup)
        page = make_response(DOMOPLIUS_PLOT, markup.replace(signature, ""))
        stored = list(sp.parse_detail(page))[0]["description"]
        self.assertTrue(stored.startswith("Parduodamas 4,31 aro žemės sklypas"))
        self.assertIn("Sodžiaus gatvėje. \nSklypas skirtas", stored)  # the trailing space
        self.assertTrue(
            stored.endswith(
                "\t•\tPirkimo atveju taikomas tarpininkavimo mokestis už suteiktas paslaugas."
            )
        )

    def test_domoplius_house(self) -> None:
        items = list(
            make_spider(DomopliusSpider).parse_detail(
                response("domoplius_detail_house.html", DOMOPLIUS_HOUSE)
            )
        )
        self.assertEqual(
            items[0]["description"],
            "Kretingoje parduodamas namas 1969m statybos.Mūrinis namas 2a,134kv, reikalingas "
            "kapitalinis remontas,pl langai,virtuvė,7 kambariai,san mazgas,rūsys po namų, "
            "šildymas dujinis ir kietu kuru,miesto komunikacijos,šulinys, ūkinis pastatas,"
            "asfaltuotas privažiavimas",
        )


if __name__ == "__main__":
    unittest.main()
