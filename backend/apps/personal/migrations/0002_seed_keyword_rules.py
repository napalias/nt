"""Default keyword rules for someone buying a home or a plot to build on.

Data only, no schema change. `get_or_create` by label: a rule the owner has edited, switched
off or re-weighted is never overwritten, and running this twice adds nothing. The reverse is
a no-op: the owner's rules are never deleted.

Stems are folded (lower case, no diacritics: "mišk" is "misk") and are matched at the start of
a word of the ad's folded text, so "misk" finds miškas, miško, miške but not "kamiškas".
A stem with a space is a phrase that starts a word: "elektra ivest" finds "elektra įvesta".
The traps each stem was chosen against are listed in test_scoring.py (every rule has a text it
must match and one it must not); stems like "jur" (juridinis), "up" or "elektr" (elektrinė, a
power plant) are left out on purpose.
"""

from django.db import migrations

# (label, stems, weight). Weights run from -3 (avoid) to +3 (what the owner wants most).
DEFAULT_RULES: list[tuple[str, list[str], float]] = [
    # --- Wanted ---
    # šulinys, šulinio, gręžinys, gręžinio. Also matches a sewer manhole ("kanalizacijos
    # šulinys"): a small, accepted false positive.
    ("Savas vanduo (šulinys ar gręžinys)", ["sulin", "grezin"], 2),
    # miškas, miško, miške, miškų. Also street names ("Miško g."): accepted.
    ("Miškas šalia", ["misk"], 2),
    # Phrases only: bare "elektr" also catches elektrinė (power plant), and bare "elektra"
    # catches "elektros nėra" (no electricity). Word order varies, hence both orders.
    (
        "Elektra yra (įvesta ar prijungta)",
        [
            "elektra ivest",
            "elektra pravest",
            "elektra prijungt",
            "elektra yra",
            "elektros ivad",
            "ivest elektr",
            "pravest elektr",
            "prijungt elektr",
            "yra elektra",
        ],
        2,
    ),
    # vandentiekis, vandentiekio; "vandens įvadas" (water inlet).
    ("Vandentiekis", ["vandentiek", "vandens ivad"], 1),
    # kanalizacija, kanalizacijos; nuotekos, nuotekų (valymo įrenginiai).
    ("Kanalizacija ar nuotekų sistema", ["kanalizac", "nuotek"], 1),
    # dujos, dujų, dujinis, dujotiekis. Nothing else in Lithuanian starts with "duj".
    ("Dujos", ["duj"], 1),
    # asfaltuotas, asfaltuota; not "neasfaltuotas" (a stem must start the word).
    ("Asfaltuotas privažiavimas", ["asfaltuot", "asfalto dang"], 1),
    # Not bare "ezer" (the street "Ežero g.", the town Ežerėlis) and not bare "upe"/"upelio"
    # (the street "Upelio g.").
    (
        "Ežeras, upė ar tvenkinys šalia",
        [
            "ezeras",
            "prie ezer",
            "salia ezer",
            "iki ezer",
            "ezero krant",
            "ezero pakrant",
            "ezero vaizd",
            "prie upes",
            "prie upel",
            "salia upes",
            "salia upel",
            "iki upes",
            "upes krant",
            "upes pakrant",
            "upelis",
            "tvenkinys",
            "prie tvenkin",
            "salia tvenkin",
        ],
        2,
    ),
    # Not bare "jur"/"jura": "juridinis", and "Jūratė" (a name and a street) start with it.
    (
        "Jūra ar pajūris",
        [
            "prie juros",
            "salia juros",
            "iki juros",
            "juros krant",
            "juros pakrant",
            "baltijos jur",
            "pajuri",
            "pajury",
        ],
        2,
    ),
    # A plot you may build a house on. "galima statyti" does not match "negalima statyti"
    # (the stem must start the word, and "negalima" starts with "ne").
    (
        "Namų valda (galima statyti namą)",
        ["namu vald", "vienbuciu", "galima statyti", "leidziama statyti"],
        3,
    ),
    # detalusis planas, detaliojo plano, detalųjį planą, detaliajame plane, detalaus plano.
    (
        "Detalusis planas",
        [
            "detalusis plan",
            "detalus plan",
            "detalaus plan",
            "detaliojo plan",
            "detaliuoju plan",
            "detaluji plan",
            "detaliaj plan",
        ],
        2,
    ),
    # geodezija, geodeziniai matavimai, geodezininkas.
    ("Geodeziniai matavimai", ["geodez"], 1),
    # --- Unwanted ---
    # Not bare "gelezinkel": the street "Geležinkelio g." and "geležinkelio stotis" (a plus).
    (
        "Geležinkelis šalia",
        [
            "gelezinkelis",
            "prie gelezinkel",
            "salia gelezinkel",
            "greta gelezinkel",
            "arti gelezinkel",
            "gelezinkelio linij",
            "gelezinkelio begi",
        ],
        -2,
    ),
    # aukštos įtampos linija; elektros perdavimo linija; vėjo elektrinė / jėgainė.
    (
        "Aukštos įtampos linija ar vėjo jėgainė",
        ["aukstos itamp", "elektros perdavimo", "vejo elektrin", "vejo jegain"],
        -3,
    ),
    # Plots that are farmland: no house unless the ad also says so ("namų valda" +3 offsets).
    ("Žemės ūkio paskirtis", ["zemes ukio paskirt", "zemes ukio naudmen"], -2),
    # magistralinis kelias, magistralė, automagistralė, greitkelis.
    ("Magistralinis kelias šalia", ["magistral", "automagistral", "greitkel"], -2),
    # bendraturčiai, bendros nuosavybės teise, namo dalis, sklypo dalis. Not bare "dalis":
    # "didžioji dalis sklypo apsodinta" is an ordinary sentence.
    (
        "Bendraturčiai ar tik dalis turto",
        [
            "bendratur",
            "bendros nuosavybes",
            "bendrosios nuosavybes",
            "namo dalis",
            "dalis namo",
            "sklypo dalis",
        ],
        -3,
    ),
    # areštas, areštuotas, varžytynės, antstolis.
    ("Areštas ar varžytynės", ["arest", "varzytyn", "antstol"], -3),
    ("Elektros nėra", ["elektros nera", "nera elektros", "be elektros", "neturi elektros"], -2),
    # pelkė, pelkėta; užliejama (not "neužliejama": the stem must start the word); potvynis.
    ("Pelkėta ar užliejama vieta", ["pelk", "uzliej", "potvyn", "auksto gruntin"], -2),
]


def seed_keyword_rules(apps, schema_editor=None) -> None:
    KeywordRule = apps.get_model("personal", "KeywordRule")
    for label, terms, weight in DEFAULT_RULES:
        KeywordRule.objects.get_or_create(
            label=label, defaults={"terms": terms, "weight": weight, "is_active": True}
        )


class Migration(migrations.Migration):

    dependencies = [
        ("personal", "0001_improvements_schema"),
    ]

    operations = [
        migrations.RunPython(seed_keyword_rules, migrations.RunPython.noop),
    ]
