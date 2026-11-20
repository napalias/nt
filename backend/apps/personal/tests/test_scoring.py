"""Keyword scoring: the pure scorer, the stored score on ads, re-scoring when a rule changes,
the default rules and their seed migration."""

import importlib
import logging
from types import SimpleNamespace

import pytest
from django.apps import apps as django_apps
from django.contrib.gis.geos import Point
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from model_bakery import baker

from apps.listings.models import Listing
from apps.listings.textnorm import fold
from apps.personal.models import KeywordRule
from apps.personal.scoring import active_rules, rescore_all, rescore_listing, score_text

pytestmark = pytest.mark.django_db

seed_migration = importlib.import_module("apps.personal.migrations.0002_seed_keyword_rules")


def rule(label, terms, weight=1.0, *, is_active=True, pk=None):
    """An unsaved rule: score_text never touches the database."""
    return KeywordRule(id=pk, label=label, terms=terms, weight=weight, is_active=is_active)


def text_of(sentence: str) -> str:
    return fold(sentence)


def make_ad(text: str = "", **kwargs) -> Listing:
    """A listing whose whole searchable text is `text` (title), saved through save()."""
    kwargs.setdefault("description", "")
    kwargs.setdefault("address_raw", "")
    kwargs.setdefault("city", "")
    return baker.make(Listing, title=text, **kwargs)


def fresh(listing: Listing) -> Listing:
    return Listing.objects.get(pk=listing.pk)


@pytest.fixture
def no_rules():
    KeywordRule.objects.all().delete()


@pytest.fixture
def defaults():
    """The default rules, whether or not the test database was seeded by the migration."""
    seed_migration.seed_keyword_rules(django_apps)
    return {r.label: r for r in KeywordRule.objects.all()}


# --- score_text -------------------------------------------------------------------------------

FOREST = rule("Miškas", ["misk"], 2, pk=1)
WELL = rule("Šulinys", ["sulin", "grezin"], 2, pk=2)
RAIL = rule("Geležinkelis", ["gelezinkel"], -3, pk=3)
POWER = rule("Elektra", ["elektra ivest", "elektros ivad"], 1.5, pk=4)


@pytest.mark.parametrize(
    ("sentence", "labels", "score"),
    [
        # Inflections of one stem, diacritics in the ad and in the rule.
        ("Sklypas miške, šalia ramybė", {"Miškas"}, 2),
        ("Šalia pušyno ir miško", {"Miškas"}, 2),
        ("Miškų masyvas už tvoros", {"Miškas"}, 2),
        ("MIŠKAS ŠALIA", {"Miškas"}, 2),
        # The stem must start a word.
        ("Namas Kamiškių kaime", set(), 0),
        ("Sklypas Pamiškėje", set(), 0),
        # Two stems of one rule: it counts once.
        ("Šulinys ir gręžinys sklype", {"Šulinys"}, 2),
        # Several rules add up, negatives subtract.
        ("Miškas, šulinys, geležinkelis už 2 km", {"Miškas", "Šulinys", "Geležinkelis"}, 1),
        # A phrase stem needs the words together, in order.
        ("Elektra įvesta, įvadas yra", {"Elektra"}, 1.5),
        ("Elektros įvadas sutvarkytas", {"Elektra"}, 1.5),
        ("Įvesta vanduo, elektra kitur", set(), 0),
        ("", set(), 0),
    ],
)
def test_score_text_table(sentence, labels, score):
    got_score, hits = score_text(text_of(sentence), [FOREST, WELL, RAIL, POWER])

    assert {hit["label"] for hit in hits} == labels
    assert got_score == score


def test_hits_carry_id_label_and_weight_heaviest_first():
    got_score, hits = score_text(text_of("geležinkelis, miškas ir šulinys"), [RAIL, FOREST, WELL])

    assert hits == [  # equal weights: by label
        {"rule_id": 1, "label": "Miškas", "weight": 2},
        {"rule_id": 2, "label": "Šulinys", "weight": 2},
        {"rule_id": 3, "label": "Geležinkelis", "weight": -3},
    ]
    assert got_score == 1


def test_a_rule_with_no_usable_stems_matches_nothing():
    blank = rule("Tuščia", ["", "   "], 5)
    empty = rule("Nieko", [], 5)

    assert score_text("miskas sulinys", [blank, empty]) == (0, [])


def test_a_rule_that_is_off_is_skipped():
    off = rule("Miškas", ["misk"], 2, is_active=False)

    assert score_text("miskas", [off]) == (0, [])


def test_float_weights_do_not_leave_float_noise():
    a = rule("A", ["aaa"], 0.1, pk=1)
    b = rule("B", ["bbb"], 0.2, pk=2)

    assert score_text("aaa bbb", [a, b])[0] == 0.3


def test_stems_with_regex_characters_are_literal():
    odd = rule("Skliaustai", ["(vand", "a.b"], 1)

    assert score_text("(vandens", [odd])[0] == 0  # "(" is not a word character: no word starts
    assert score_text("axb", [odd])[0] == 0  # "." is not "any character"
    assert score_text("a.b", [odd])[0] == 1


# --- The default rules ------------------------------------------------------------------------

# label -> (a sentence the rule must match, a sentence that looks similar and must not).
DEFAULT_CASES = {
    "Savas vanduo (šulinys ar gręžinys)": (
        "Sklype iškastas šulinys, vandens gręžinys 40 m.",
        "Sklypas Šulių kaime, vanduo iš vandentiekio.",
    ),
    "Miškas šalia": (
        "Sklypas prie miško, ramu.",
        "Šalia Kamiškių kaimo.",
    ),
    "Elektra yra (įvesta ar prijungta)": (
        "Elektra įvesta, į sklypą pravesta elektra.",
        "Šalia elektrinė, kartais triukšmas.",
    ),
    "Vandentiekis": (
        "Miesto vandentiekis prijungtas.",
        "Sklype yra šulinys.",
    ),
    "Kanalizacija ar nuotekų sistema": (
        "Centralizuota kanalizacija ir nuotekų valymo įrenginys.",
        "Šalia kanalas ir pieva.",
    ),
    "Dujos": (
        "Šildymas dujomis, dujotiekis gatvėje.",
        "Dūmtraukis ir katilas.",
    ),
    "Asfaltuotas privažiavimas": (
        "Privažiavimas asfaltuotas.",
        "Privažiavimas neasfaltuotas, žvyras.",
    ),
    "Ežeras, upė ar tvenkinys šalia": (
        "Namas prie ežero, taip pat sklypas prie upės.",
        "Ežero g. 5, Ežerėlis. Upelio g. 3.",
    ),
    "Jūra ar pajūris": (
        "Iki jūros 800 m, Pajūrio kraštas.",
        "Juridinis asmuo, Jūratės g. 4.",
    ),
    "Namų valda (galima statyti namą)": (
        "Namų valdos paskirtis, galima statyti gyvenamąjį namą.",
        "Negalima statyti, tik poilsiui.",
    ),
    "Detalusis planas": (
        "Parengtas detalusis planas, pagal detaliojo plano sprendinius.",
        "Detalus aprašymas ir planas.",
    ),
    "Geodeziniai matavimai": (
        "Atlikti geodeziniai matavimai.",
        "Geografinė padėtis gera.",
    ),
    "Geležinkelis šalia": (
        "Šalia geležinkelio linija, girdisi traukiniai.",
        "Geležinkelio g. 12, Kretinga.",
    ),
    "Aukštos įtampos linija ar vėjo jėgainė": (
        "Per sklypo kraštą eina aukštos įtampos linija. Netoli vėjo jėgainė.",
        "Žemos įtampos elektra prijungta.",
    ),
    "Žemės ūkio paskirtis": (
        "Žemės ūkio paskirties sklypas.",
        "Žemės sklypas, namų valdos paskirtis.",
    ),
    "Magistralinis kelias šalia": (
        "Šalia magistralinio kelio.",
        "Ramus žvyrkelis.",
    ),
    "Bendraturčiai ar tik dalis turto": (
        "Parduodama namo dalis, yra bendraturčių.",
        "Didžioji dalis sklypo apsodinta sodu.",
    ),
    "Areštas ar varžytynės": (
        "Turtas areštuotas, vyksta varžytynės.",
        "Arti Kretingos, arklidė šalia.",
    ),
    "Elektros nėra": (
        "Elektros nėra, jungtis už 200 m.",
        "Elektra yra, Žemos įtampos įvadas.",
    ),
    "Pelkėta ar užliejama vieta": (
        "Sklypas pelkėtas, pavasarį užliejamas.",
        "Neužliejamas sklypas.",
    ),
}


def test_every_default_rule_has_a_case_and_the_list_is_short_enough_to_maintain():
    labels = [label for label, _terms, _weight in seed_migration.DEFAULT_RULES]

    assert set(labels) == set(DEFAULT_CASES)
    assert len(labels) == len(set(labels))
    assert 15 <= len(labels) <= 20


def test_default_weights_stay_on_the_small_scale():
    for label, _terms, weight in seed_migration.DEFAULT_RULES:
        assert -3 <= weight <= 3, label


def test_default_stems_are_folded_and_long_enough():
    for label, terms, _weight in seed_migration.DEFAULT_RULES:
        for term in terms:
            assert term == fold(term), (label, term)
            assert len(term) >= 3, (label, term)


@pytest.mark.parametrize("label", sorted(DEFAULT_CASES))
def test_default_rule_matches_its_sentence_and_not_the_lookalike(label, defaults):
    must, must_not = DEFAULT_CASES[label]
    rules = active_rules()

    assert label in {hit["label"] for hit in score_text(text_of(must), rules)[1]}
    assert label not in {hit["label"] for hit in score_text(text_of(must_not), rules)[1]}


@pytest.mark.parametrize(
    ("sentence", "labels"),
    [
        # Traps: stems that look right and are not.
        ("Juridinis asmuo parduoda namą", set()),  # not "jur"
        ("Šalia elektrinė", set()),  # a power plant is not electricity in the house
        ("Netoli Ežerėlio miestelio", set()),  # not "ezer"
        ("Jūratės g. 4, Palanga", set()),  # not "jura"
        ("Kamiškių k., Upės g. 3", set()),  # not a forest, not a river
        ("Neasfaltuotas kelias", set()),
        ("Negalima statyti gyvenamojo namo", set()),
        ("Detalus aprašymas pateikiamas", set()),
        ("Dūmų detektorius ir upė?", set()),  # "upė" alone: only "prie upės" and friends
        # Real ads.
        (
            "Parduodamas sklypas prie miško. Elektra įvesta, gręžinys, detalusis planas.",
            {
                "Miškas šalia",
                "Elektra yra (įvesta ar prijungta)",
                "Savas vanduo (šulinys ar gręžinys)",
                "Detalusis planas",
            },
        ),
        (
            "Žemės ūkio paskirties sklypas šalia geležinkelio, elektros nėra.",
            {"Žemės ūkio paskirtis", "Geležinkelis šalia", "Elektros nėra"},
        ),
        (
            "Namo dalis, parduodama su bendraturčiais. Turtas areštuotas.",
            {"Bendraturčiai ar tik dalis turto", "Areštas ar varžytynės"},
        ),
        (
            "Namų valda su šulinyje vandeniu, kanalizacija ir dujomis. Privažiavimas "
            "asfaltuotas, iki jūros 500 m.",
            {
                "Namų valda (galima statyti namą)",
                "Savas vanduo (šulinys ar gręžinys)",
                "Kanalizacija ar nuotekų sistema",
                "Dujos",
                "Asfaltuotas privažiavimas",
                "Jūra ar pajūris",
            },
        ),
    ],
)
def test_default_rules_on_real_phrases(sentence, labels, defaults):
    _score, hits = score_text(text_of(sentence), active_rules())

    assert {hit["label"] for hit in hits} == labels


def test_defaults_score_a_good_plot_above_a_bad_one(defaults):
    good = "Sklypas prie miško, elektra įvesta, šulinys, namų valda, detalusis planas."
    bad = "Žemės ūkio paskirties sklypas prie geležinkelio, bendraturčiai, elektros nėra."
    rules = active_rules()

    assert score_text(text_of(good), rules)[0] == 2 + 2 + 2 + 3 + 2
    assert score_text(text_of(bad), rules)[0] == -2 - 2 - 3 - 2


# --- The seed migration -----------------------------------------------------------------------


def test_seed_is_idempotent(no_rules):
    seed_migration.seed_keyword_rules(django_apps)
    first = list(KeywordRule.objects.order_by("pk").values_list("pk", "label", "terms", "weight"))
    seed_migration.seed_keyword_rules(django_apps)

    assert (
        list(KeywordRule.objects.order_by("pk").values_list("pk", "label", "terms", "weight"))
        == first
    )
    assert len(first) == len(seed_migration.DEFAULT_RULES)


def test_seed_does_not_overwrite_an_edited_rule(no_rules):
    seed_migration.seed_keyword_rules(django_apps)
    edited = KeywordRule.objects.get(label="Miškas šalia")
    edited.terms = ["pusyn"]
    edited.weight = 0.5
    edited.is_active = False
    edited.save()

    seed_migration.seed_keyword_rules(django_apps)

    again = KeywordRule.objects.get(label="Miškas šalia")
    assert (again.terms, again.weight, again.is_active) == (["pusyn"], 0.5, False)
    assert KeywordRule.objects.filter(label="Miškas šalia").count() == 1


def test_seed_reverse_is_a_noop(no_rules):
    seed_migration.seed_keyword_rules(django_apps)
    count = KeywordRule.objects.count()

    assert seed_migration.Migration.operations[0].reverse_code is not None
    seed_migration.Migration.operations[0].reverse_code(django_apps, None)

    assert KeywordRule.objects.count() == count


# --- The stored score on an ad ----------------------------------------------------------------


@pytest.fixture
def forest_rule(no_rules):
    return baker.make(KeywordRule, label="Miškas", terms=["misk"], weight=2, is_active=True)


class TestSignalOnListing:
    def test_a_new_ad_is_scored(self, forest_rule):
        ad = make_ad("Sklypas prie miško")

        stored = fresh(ad)
        assert stored.keyword_score == 2
        assert stored.keyword_hits == [{"rule_id": forest_rule.pk, "label": "Miškas", "weight": 2}]
        assert (ad.keyword_score, ad.keyword_hits) == (stored.keyword_score, stored.keyword_hits)

    def test_an_ad_with_no_match_stays_at_zero(self, forest_rule):
        stored = fresh(make_ad("Namas mieste"))

        assert (stored.keyword_score, stored.keyword_hits) == (0, [])

    def test_the_description_and_address_count_too(self, forest_rule):
        assert fresh(make_ad("Namas", description="Šalia miško")).keyword_score == 2
        assert fresh(make_ad("Namas", address_raw="Miško g. 4")).keyword_score == 2

    def test_a_text_change_rescores(self, forest_rule):
        ad = make_ad("Namas mieste")
        ad.title = "Namas miške"
        ad.save()

        assert fresh(ad).keyword_score == 2

        ad.title = "Namas mieste"
        ad.save()

        assert (fresh(ad).keyword_score, fresh(ad).keyword_hits) == (0, [])

    def test_a_partial_save_of_a_text_rescores(self, forest_rule):
        ad = make_ad("Namas mieste")
        ad.description = "Aplink miškas"
        ad.save(update_fields=["description"])

        assert fresh(ad).keyword_score == 2

    def test_a_save_that_leaves_the_text_alone_does_not_look_at_rules(self, forest_rule):
        ad = make_ad("Namas miške")
        Listing.objects.filter(pk=ad.pk).update(keyword_score=99)  # a marker only a rescore moves
        ad = fresh(ad)

        ad.price = 123_000
        ad.save(update_fields=["price"])
        assert fresh(ad).keyword_score == 99

        ad.save()  # a full save may have changed anything: it looks, and corrects the marker
        assert fresh(ad).keyword_score == 2

    def test_an_unchanged_score_is_not_written_again(self, forest_rule):
        ad = make_ad("Namas miške")

        with CaptureQueriesContext(connection) as queries:
            ad.save()

        updates = [q["sql"] for q in queries if q["sql"].startswith('UPDATE "listings_listing"')]
        assert len(updates) == 1  # save() itself; the scorer wrote nothing

    def test_update_or_create_as_the_scrapers_call_it(self, forest_rule):
        defaults = {
            "title": "Namas mieste",
            "description": "",
            "address_raw": "",
            "city": "",
            "source_url": "https://example.test/x1",
            "content_hash": "h",
            "scraped_at": timezone.now(),
            "location": Point(21.2420, 55.8835, srid=4326),
        }
        ad, created = Listing.objects.update_or_create(
            source="domoplius", source_id="X-1", defaults=defaults
        )
        assert created
        assert fresh(ad).keyword_score == 0

        ad, created = Listing.objects.update_or_create(
            source="domoplius",
            source_id="X-1",
            defaults={**defaults, "description": "Prie miško"},
        )
        assert not created
        assert fresh(ad).keyword_score == 2

        ad, _ = Listing.objects.update_or_create(  # same text again: score stays
            source="domoplius",
            source_id="X-1",
            defaults={**defaults, "description": "Prie miško"},
        )
        assert fresh(ad).keyword_score == 2

        ad, _ = Listing.objects.update_or_create(  # price only: no text written
            source="domoplius", source_id="X-1", defaults={"price": 99_000}
        )
        assert fresh(ad).keyword_score == 2

    def test_a_failing_scorer_does_not_break_the_save(self, forest_rule, monkeypatch, caplog):
        def boom(listing):
            raise RuntimeError("scoring broke")

        monkeypatch.setattr("apps.personal.signals.rescore_listing", boom)

        with caplog.at_level(logging.ERROR, logger="apps.personal.signals"):
            ad = make_ad("Namas miške")

        assert Listing.objects.filter(pk=ad.pk).exists()
        assert "scoring broke" in caplog.text

    def test_a_database_error_in_the_scorer_does_not_poison_the_transaction(
        self, forest_rule, monkeypatch
    ):
        def bad_sql(listing):
            with connection.cursor() as cursor:
                cursor.execute("SELECT * FROM table_that_does_not_exist")

        monkeypatch.setattr("apps.personal.signals.rescore_listing", bad_sql)

        ad = make_ad("Namas miške")

        assert Listing.objects.filter(pk=ad.pk).count() == 1  # the connection is still usable

    def test_a_row_created_with_its_own_score_keeps_it(self, forest_rule):
        ad = make_ad("Namas miške", keyword_score=7, keyword_hits=[{"rule_id": 1}])

        assert fresh(ad).keyword_score == 7

    def test_an_inactive_ad_is_scored_too(self, forest_rule):
        assert fresh(make_ad("Namas miške", is_active=False)).keyword_score == 2


class TestRescoreListing:
    def test_moves_only_the_score_columns(self, forest_rule):
        ad = make_ad("Namas mieste")
        Listing.objects.filter(pk=ad.pk).update(search_text="namas miske")  # no save(): no signal
        ad = fresh(ad)
        before = Listing.objects.filter(pk=ad.pk).values().get()

        assert rescore_listing(ad) is True

        after = Listing.objects.filter(pk=ad.pk).values().get()
        changed = {key for key in before if before[key] != after[key]}
        assert changed == {"keyword_score", "keyword_hits"}  # updated_at, search_text: untouched

    def test_reports_no_change_when_it_is_right(self, forest_rule):
        ad = make_ad("Namas miške")

        assert rescore_listing(ad) is False

    def test_takes_the_rules_it_is_given(self, forest_rule):
        ad = make_ad("Namas mieste")
        Listing.objects.filter(pk=ad.pk).update(search_text="namas misko")

        rescore_listing(fresh(ad), rules=[rule("Kita", ["nam"], 5, pk=9)])

        assert fresh(ad).keyword_score == 5


# --- Re-scoring everything --------------------------------------------------------------------


class TestRescoreAll:
    def test_creating_a_rule_rescores_existing_ads(self, no_rules):
        ad = make_ad("Namas miške")
        assert fresh(ad).keyword_score == 0

        baker.make(KeywordRule, label="Miškas", terms=["misk"], weight=2, is_active=True)

        assert fresh(ad).keyword_score == 2

    def test_changing_a_rule_rescores(self, forest_rule):
        ad = make_ad("Namas miške, šulinys")
        assert fresh(ad).keyword_score == 2

        forest_rule.weight = -1
        forest_rule.save()
        assert fresh(ad).keyword_score == -1

        forest_rule.terms = ["sulin"]
        forest_rule.save()
        assert fresh(ad).keyword_score == -1  # now it is the well that matches

        forest_rule.label = "Šulinys"
        forest_rule.save()
        assert fresh(ad).keyword_hits[0]["label"] == "Šulinys"

    def test_switching_a_rule_off_and_on(self, forest_rule):
        ad = make_ad("Namas miške")

        forest_rule.is_active = False
        forest_rule.save()
        assert (fresh(ad).keyword_score, fresh(ad).keyword_hits) == (0, [])

        forest_rule.is_active = True
        forest_rule.save()
        assert fresh(ad).keyword_score == 2

    def test_deleting_a_rule_in_the_admin_rescores(self, forest_rule):
        ad = make_ad("Namas miške")

        forest_rule.delete()

        assert fresh(ad).keyword_score == 0

    def test_returns_counts_and_a_second_run_changes_nothing(self, forest_rule):
        make_ad("Namas miške")
        make_ad("Namas mieste")
        Listing.objects.update(keyword_score=50)

        first = rescore_all()
        second = rescore_all()

        assert first == {"listings": 2, "changed": 2, "rules": 1}
        assert second == {"listings": 2, "changed": 0, "rules": 1}

    def test_a_clean_run_writes_nothing(self, forest_rule):
        for i in range(3):
            make_ad(f"Namas miške {i}")

        with CaptureQueriesContext(connection) as queries:
            rescore_all()

        assert not [q for q in queries if q["sql"].lstrip().startswith("UPDATE")]

    def test_batches_cover_every_row_and_group_the_writes(self, forest_rule):
        ads = [make_ad(f"Namas {'miške' if i % 2 else 'mieste'} {i}") for i in range(7)]
        Listing.objects.update(keyword_score=50, keyword_hits=[])

        with CaptureQueriesContext(connection) as queries:
            counts = rescore_all(batch_size=3)

        assert counts == {"listings": 7, "changed": 7, "rules": 1}
        assert [fresh(ad).keyword_score for ad in ads] == [0, 2, 0, 2, 0, 2, 0]
        updates = [q for q in queries if q["sql"].lstrip().startswith("UPDATE")]
        assert len(updates) <= 6  # one per distinct result per batch (3 batches x 2), not per row

    def test_only_active_leaves_inactive_ads_alone(self, forest_rule):
        live = make_ad("Namas miške")
        gone = make_ad("Namas miške", is_active=False)
        Listing.objects.update(keyword_score=50, keyword_hits=[])

        counts = rescore_all(only_active=True)

        assert counts["listings"] == 1
        assert fresh(live).keyword_score == 2
        assert fresh(gone).keyword_score == 50

    def test_a_failure_in_the_rule_signal_keeps_the_rule(self, no_rules, monkeypatch, caplog):
        def boom(**kwargs):
            raise RuntimeError("rescore broke")

        monkeypatch.setattr("apps.personal.signals.rescore_all", boom)

        with caplog.at_level(logging.ERROR, logger="apps.personal.signals"):
            saved = baker.make(KeywordRule, label="X", terms=["xxx"], weight=1)

        assert KeywordRule.objects.filter(pk=saved.pk).exists()
        assert "rescore broke" in caplog.text


def test_score_text_accepts_any_rule_like_object():
    like = SimpleNamespace(id=3, label="L", terms=["abc"], weight=1.0)

    assert score_text("abcd", [like]) == (1.0, [{"rule_id": 3, "label": "L", "weight": 1.0}])
