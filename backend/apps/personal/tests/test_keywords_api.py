"""The keyword rules API at /api/keywords/."""

import pytest
from django.test import Client
from model_bakery import baker

from apps.listings.models import Listing
from apps.personal.models import KeywordRule

pytestmark = pytest.mark.django_db

URL = "/api/keywords/"


@pytest.fixture(autouse=True)
def no_seeded_rules():
    """The test database carries the seeded default rules; these tests want a clean slate."""
    KeywordRule.objects.all().delete()


@pytest.fixture
def client():
    return Client()


def post(client, path, body):
    return client.post(path, data=body, content_type="application/json")


def patch(client, path, body):
    return client.patch(path, data=body, content_type="application/json")


def make_ad(text="", **kwargs):
    kwargs.setdefault("description", "")
    kwargs.setdefault("address_raw", "")
    kwargs.setdefault("city", "")
    return baker.make(Listing, title=text, **kwargs)


def score_of(ad):
    return Listing.objects.get(pk=ad.pk).keyword_score


class TestListQueryCount:
    """GET /api/keywords/ counts the matches of every rule in one query, not one per rule
    (owner-layer review F12)."""

    STEMS = ["misk", "sulin", "gelezinkel", "upe", "pirt", "zidin", "garaz", "tvenkin"]

    def test_eight_rules_cost_two_queries(self, client, django_assert_num_queries):
        for stem in self.STEMS:
            baker.make(KeywordRule, label=stem, terms=[stem], weight=1)
        make_ad("Namas miške su pirtimi")
        make_ad("Sodyba prie upės, šulinys")

        with django_assert_num_queries(2):  # the rules, then one aggregate over the ads
            body = client.get(URL).json()

        counts = {row["label"]: row["match_count"] for row in body}
        assert counts == {
            "misk": 1,
            "sulin": 1,
            "gelezinkel": 0,
            "upe": 1,
            "pirt": 1,
            "zidin": 0,
            "garaz": 0,
            "tvenkin": 0,
        }

    def test_no_rules_cost_one_query(self, client, django_assert_num_queries):
        with django_assert_num_queries(1):
            assert client.get(URL).json() == []

    def test_each_count_equals_the_preview_count_of_its_stems(self, client):
        """The aggregate and the one-rule count (POST /preview) agree, rule by rule."""
        for stem in self.STEMS:
            baker.make(KeywordRule, label=stem, terms=[stem, "namas"], weight=1)
        make_ad("Namas miške su pirtimi")
        make_ad("Sodyba prie upės, šulinys")
        make_ad("Butas mieste")

        for row in client.get(URL).json():
            preview = post(client, f"{URL}preview", {"terms": row["terms"]}).json()
            assert row["match_count"] == preview["count"], row["label"]


class TestList:
    def test_lists_active_rules_heaviest_first_with_match_counts(self, client):
        baker.make(KeywordRule, label="Miškas", terms=["misk"], weight=2)
        baker.make(KeywordRule, label="Geležinkelis", terms=["gelezinkel"], weight=-3)
        baker.make(KeywordRule, label="Šulinys", terms=["sulin"], weight=3, is_active=False)
        make_ad("Namas miške")
        make_ad("Sklypas prie miško")
        make_ad("Namas miške", is_active=False)  # inactive ads are not counted
        make_ad("Namas mieste")

        resp = client.get(URL)

        assert resp.status_code == 200
        assert resp.json() == [
            {
                "id": KeywordRule.objects.get(label="Miškas").pk,
                "label": "Miškas",
                "terms": ["misk"],
                "weight": 2.0,
                "is_active": True,
                "match_count": 2,
            },
            {
                "id": KeywordRule.objects.get(label="Geležinkelis").pk,
                "label": "Geležinkelis",
                "terms": ["gelezinkel"],
                "weight": -3.0,
                "is_active": True,
                "match_count": 0,
            },
        ]

    def test_include_inactive_adds_switched_off_rules(self, client):
        baker.make(KeywordRule, label="Miškas", terms=["misk"], weight=2)
        baker.make(KeywordRule, label="Šulinys", terms=["sulin"], weight=3, is_active=False)

        resp = client.get(URL, {"include_inactive": "true"})

        assert [rule["label"] for rule in resp.json()] == ["Šulinys", "Miškas"]
        assert [rule["is_active"] for rule in resp.json()] == [False, True]

    def test_a_rule_without_stems_counts_zero(self, client):
        baker.make(KeywordRule, label="Tuščia", terms=[], weight=1)
        make_ad("Namas")

        assert client.get(URL).json()[0]["match_count"] == 0

    def test_empty(self, client):
        assert client.get(URL).json() == []


class TestCreate:
    def test_creates_folds_the_stems_and_rescores(self, client):
        ad = make_ad("Namas miške")

        resp = post(
            client,
            URL,
            {"label": " Miškas  šalia ", "terms": ["Mišk", "MISK", " ", "šulin"], "weight": 2},
        )

        assert resp.status_code == 201
        body = resp.json()
        assert body["label"] == "Miškas šalia"
        assert body["terms"] == ["misk", "sulin"]  # folded, blank dropped, de-duplicated
        assert (body["weight"], body["is_active"], body["match_count"]) == (2.0, True, 1)
        assert score_of(ad) == 2

    def test_weight_defaults_to_one_and_a_rule_can_start_off(self, client):
        body = post(client, URL, {"label": "A", "terms": ["abc"], "is_active": False}).json()

        assert (body["weight"], body["is_active"]) == (1.0, False)

    @pytest.mark.parametrize(
        ("body", "needle"),
        [
            ({"label": "A", "terms": []}, "bent vieno"),
            ({"label": "A", "terms": ["  ", ""]}, "bent vieno"),
            ({"label": "A", "terms": ["up"]}, "per trumpas"),
            ({"label": "A", "terms": ["Ū"]}, "per trumpas"),  # folds to "u"
            ({"label": "A", "terms": ["abc", "x" * 61]}, "per ilgas"),
            ({"label": "A", "terms": ["..."]}, "neturi raidžių"),
            ({"label": "A", "terms": [f"abc{i}" for i in range(31)]}, "Per daug"),
            ({"label": "A", "terms": ["abc"], "weight": 11}, "Svoris"),
            ({"label": "A", "terms": ["abc"], "weight": -10.5}, "Svoris"),
            ({"label": "   ", "terms": ["abc"]}, "tuščias"),
            ({"label": "x" * 101, "terms": ["abc"]}, "per ilgas"),
        ],
    )
    def test_validation_errors_are_422(self, client, body, needle):
        resp = post(client, URL, body)

        assert resp.status_code == 422
        assert needle in str(resp.json()["detail"])
        assert KeywordRule.objects.count() == 0

    @pytest.mark.parametrize(
        "body", [{"terms": ["abc"]}, {"label": "A"}, {"label": "A", "terms": "abc"}]
    )
    def test_missing_or_mistyped_fields_are_422(self, client, body):
        assert post(client, URL, body).status_code == 422

    def test_weight_at_the_limit_is_accepted(self, client):
        assert post(client, URL, {"label": "A", "terms": ["abc"], "weight": 10}).status_code == 201
        assert post(client, URL, {"label": "B", "terms": ["abc"], "weight": -10}).status_code == 201

    def test_a_duplicate_label_is_422_with_a_clear_detail(self, client):
        baker.make(KeywordRule, label="Miškas", terms=["misk"])

        resp = post(client, URL, {"label": "miškas", "terms": ["abc"]})  # case ignored

        assert resp.status_code == 422
        assert resp.json() == {"detail": "Taisyklė tokiu pavadinimu jau yra."}
        assert KeywordRule.objects.count() == 1


class TestUpdate:
    def test_changes_only_the_fields_sent_and_rescores(self, client):
        rule = baker.make(KeywordRule, label="Miškas", terms=["misk"], weight=2)
        ad = make_ad("Namas miške")
        assert score_of(ad) == 2

        resp = patch(client, f"{URL}{rule.pk}", {"weight": -1})

        assert resp.status_code == 200
        body = resp.json()
        assert (body["label"], body["terms"], body["weight"]) == ("Miškas", ["misk"], -1.0)
        assert body["match_count"] == 1
        assert score_of(ad) == -1

    def test_new_terms_are_folded_and_match_counts_follow(self, client):
        rule = baker.make(KeywordRule, label="Vanduo", terms=["misk"], weight=1)
        make_ad("Sklypas su šulinio vandeniu")

        body = patch(client, f"{URL}{rule.pk}", {"terms": ["Šulin"]}).json()

        assert body["terms"] == ["sulin"]
        assert body["match_count"] == 1

    def test_switching_off_rescores_and_keeps_the_rule(self, client):
        rule = baker.make(KeywordRule, label="Miškas", terms=["misk"], weight=2)
        ad = make_ad("Namas miške")

        resp = patch(client, f"{URL}{rule.pk}", {"is_active": False})

        assert resp.json()["is_active"] is False
        assert score_of(ad) == 0
        assert KeywordRule.objects.filter(pk=rule.pk).exists()
        assert client.get(URL).json() == []
        assert len(client.get(URL, {"include_inactive": "true"}).json()) == 1

    def test_switching_back_on(self, client):
        rule = baker.make(KeywordRule, label="Miškas", terms=["misk"], weight=2, is_active=False)
        ad = make_ad("Namas miške")
        assert score_of(ad) == 0

        patch(client, f"{URL}{rule.pk}", {"is_active": True})

        assert score_of(ad) == 2

    def test_renaming_to_a_taken_label_is_422(self, client):
        baker.make(KeywordRule, label="Miškas", terms=["misk"])
        other = baker.make(KeywordRule, label="Šulinys", terms=["sulin"])

        resp = patch(client, f"{URL}{other.pk}", {"label": "MIŠKAS"})

        assert resp.status_code == 422
        assert resp.json() == {"detail": "Taisyklė tokiu pavadinimu jau yra."}
        other.refresh_from_db()
        assert other.label == "Šulinys"

    def test_keeping_its_own_label_is_fine(self, client):
        rule = baker.make(KeywordRule, label="Miškas", terms=["misk"], weight=1)

        resp = patch(client, f"{URL}{rule.pk}", {"label": "Miškas", "weight": 2})

        assert resp.status_code == 200

    @pytest.mark.parametrize(
        "body",
        [
            {"terms": ["up"]},
            {"terms": []},
            {"weight": 99},
            {"label": ""},
            {"label": None},
            {"terms": None},
            {"weight": None},
            {"is_active": None},
        ],
    )
    def test_validation_errors_are_422_and_change_nothing(self, client, body):
        rule = baker.make(KeywordRule, label="Miškas", terms=["misk"], weight=2)

        assert patch(client, f"{URL}{rule.pk}", body).status_code == 422

        rule.refresh_from_db()
        assert (rule.label, rule.terms, rule.weight, rule.is_active) == (
            "Miškas",
            ["misk"],
            2,
            True,
        )

    def test_unknown_rule_is_404(self, client):
        assert patch(client, f"{URL}99999", {"weight": 1}).status_code == 404

    def test_there_is_no_delete(self, client):
        rule = baker.make(KeywordRule, label="Miškas", terms=["misk"])

        resp = client.delete(f"{URL}{rule.pk}")

        assert resp.status_code in (404, 405)
        assert KeywordRule.objects.filter(pk=rule.pk).exists()


class TestPreview:
    def test_counts_active_ads_and_samples_the_newest(self, client):
        for i in range(12):
            make_ad(f"Namas miške {i}")
        make_ad("Namas miške, nebegalioja", is_active=False)
        make_ad("Namas mieste")

        resp = post(client, f"{URL}preview", {"terms": ["Mišk"]})

        assert resp.status_code == 200
        body = resp.json()
        assert body["count"] == 12
        assert len(body["samples"]) == 10
        ids = [sample["id"] for sample in body["samples"]]
        assert all(Listing.objects.get(pk=pk).is_active for pk in ids)
        assert body["samples"][0]["title"].startswith("Namas miške")

    def test_no_match(self, client):
        make_ad("Namas mieste")

        assert post(client, f"{URL}preview", {"terms": ["xyzzy"]}).json() == {
            "count": 0,
            "samples": [],
        }

    def test_a_stem_must_start_the_word(self, client):
        make_ad("Namas Kamiškių kaime")

        assert post(client, f"{URL}preview", {"terms": ["misk"]}).json()["count"] == 0

    def test_uses_the_same_validation_as_saving(self, client):
        assert post(client, f"{URL}preview", {"terms": ["up"]}).status_code == 422
        assert post(client, f"{URL}preview", {"terms": []}).status_code == 422

    def test_saves_nothing(self, client):
        post(client, f"{URL}preview", {"terms": ["misk"]})

        assert KeywordRule.objects.count() == 0


class TestRescore:
    def test_rescores_everything_and_returns_counts(self, client):
        baker.make(KeywordRule, label="Miškas", terms=["misk"], weight=2)
        good = make_ad("Namas miške")
        make_ad("Namas mieste")
        Listing.objects.update(keyword_score=50, keyword_hits=[])  # as after a bulk import

        resp = post(client, f"{URL}rescore", {})

        assert resp.status_code == 200
        assert resp.json() == {"listings": 2, "changed": 2, "rules": 1}
        assert score_of(good) == 2

    def test_a_second_call_changes_nothing(self, client):
        baker.make(KeywordRule, label="Miškas", terms=["misk"], weight=2)
        make_ad("Namas miške")

        post(client, f"{URL}rescore", {})

        assert post(client, f"{URL}rescore", {}).json() == {"listings": 1, "changed": 0, "rules": 1}


def test_stored_scores_agree_with_the_per_rule_match_counts(client):
    """The Python scorer and the database regex behind match_count agree."""
    texts = [
        "Sklypas prie miško, šulinys",
        "Namas Kamiškių kaime",
        "Gręžinys ir miškas",
        "Namas mieste",
    ]
    for text in texts:
        make_ad(text)
    post(client, URL, {"label": "Miškas", "terms": ["mišk"], "weight": 2})
    post(client, URL, {"label": "Vanduo", "terms": ["šulin", "gręžin"], "weight": 1})

    counts = {rule["label"]: rule["match_count"] for rule in client.get(URL).json()}

    for label, count in counts.items():
        scored = sum(
            any(hit["label"] == label for hit in hits)
            for hits in Listing.objects.values_list("keyword_hits", flat=True)
        )
        assert scored == count
    assert counts == {"Miškas": 2, "Vanduo": 2}
