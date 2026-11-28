"""Contact-data scrub rules (apps.listings.scrub). All phone numbers here are fake."""

import json
import random
import re
import time

import pytest

from apps.listings.scrub import (
    _PHONE_PATTERNS,
    EMAIL_RE,
    MAX_RAW_DATA_BYTES,
    PHONE_RE,
    TRUNCATED_KEY,
    cap_size,
    is_contact_key,
    scrub_raw_data,
    scrub_text,
)


class TestScrubText:
    @pytest.mark.parametrize(
        "text",
        [
            "Skambinkite +370 600 00001 dabar",
            "Skambinkite +37060000001 dabar",
            "Skambinkite +370-600-00001 dabar",
            "Skambinkite 00370 600 00001 dabar",
            "Skambinkite 370 600 00001 dabar",
            "Skambinkite 8 600 00001 dabar",
            "Skambinkite 860000001 dabar",
            "Skambinkite 8-600-00001 dabar",
            "Skambinkite (8 5) 200 0004 dabar",
            "Skambinkite +370 (5) 200 0004 dabar",
            "Skambinkite +370 dabar",
            "Skambinkite 8+37060000001 dabar",  # a national 8 typed before +370 (a stored ad)
            "Skambinkite 8 +370 600 00001 dabar",
            "Skambinkite 0+37060000001 dabar",  # the same with a 0 (a stored ad)
            "Skambinkite 060000001 dabar",  # a mobile with 0 for the national 8 (stored ads)
            "Skambinkite 060 000 001 dabar",
        ],
    )
    def test_phone_numbers_removed(self, text):
        out = scrub_text(text)
        assert "370" not in out
        assert not any(c.isdigit() for c in out)
        assert out.startswith("Skambinkite")
        assert out.endswith("dabar")
        assert "  " not in out

    def test_email_removed(self):
        out = scrub_text("Rašykite pardavejas@example.lt arba Jonas.J+nt@mail.example.com ačiū")
        assert "@" not in out
        assert "ačiū" in out

    def test_label_removed_with_number(self):
        assert scrub_text("Parduodamas namas. Tel. +370 600 00001") == "Parduodamas namas."
        assert scrub_text("Mob.: 8 600 00001, namas") == "namas"

    def test_facts_survive(self):
        text = (
            "Namas 2015 m., 120 kv.m, 12 arų sklypas, kaina 125 000 EUR, 8 kambariai, "
            "kadastro nr. 4400-1234-5678-0012. Energijos klasė B."
        )
        assert scrub_text(text) == text

    def test_numbers_that_are_not_phones_survive_the_8_plus_370_spelling(self):
        text = (
            "Unikalus nr. 4400-1111-2222; kadastro nr. 5600/0001:123; kaina 83 700 Eur; "
            "plotas 837 kv. m; 8 370 000 Eur; 2018 m.; 8+370 m2 aplink; nr. 0600-1234; "
            "2026-06-01; kaina 60 000 Eur; 0,6 ha."
        )
        assert scrub_text(text) == text

    def test_word_containing_tel_is_not_a_label(self):
        assert scrub_text("Viešbutis hotel 8 600 00001") == "Viešbutis hotel"

    def test_idempotent(self):
        once = scrub_text("Namas, tel. +370 600 00001, a@b.lt, 8 600 00002.\nKita eilutė")
        assert scrub_text(once) == once

    def test_none_and_empty(self):
        assert scrub_text(None) == ""
        assert scrub_text("") == ""

    def test_line_breaks_kept(self):
        assert scrub_text("Pirma\n+370 600 00001\nAntra") == "Pirma\n\nAntra"


class TestContactKeys:
    @pytest.mark.parametrize(
        "key",
        [
            "contact",
            "Contact",
            "sellerName",
            "seller",
            "phone",
            "phoneNumber",
            "email",
            "e-mail",
            "telefonas",
            "mobile",
            "kontaktai",
            "pardavėjas",
            "tel",
            "agent",
        ],
    )
    def test_contact_keys(self, key):
        assert is_contact_key(key)

    @pytest.mark.parametrize("key", ["price", "namo tipas", "hotel", "heating", "title", "area"])
    def test_other_keys(self, key):
        assert not is_contact_key(key)


class TestScrubRawData:
    def test_contact_keys_dropped_at_every_depth(self):
        data = {
            "price": "125000",
            "contact": {"phone": "+370 600 00001", "name": "Jonas"},
            "listing": {"id": 7, "seller": {"email": "a@b.lt"}, "phones": ["+370 600 00002"]},
            "list": [{"phone": "+370 600 00003", "rooms": 4}],
        }
        out = scrub_raw_data(data)
        assert out == {"price": "125000", "listing": {"id": 7}, "list": [{"rooms": 4}]}

    def test_numbers_in_string_values_removed(self):
        embedded = json.dumps({"x": {"mobile": "+370 600 00004"}, "note": "tel +370 600 00005"})
        out = scrub_raw_data({"page_json": embedded, "info": "skambinti 8 600 00006"})
        assert "+370" not in json.dumps(out, ensure_ascii=False)
        assert "600 000" not in json.dumps(out, ensure_ascii=False)

    def test_size_capped_largest_keys_dropped_first(self):
        data = {"small": "keep me", "big": "x" * 50_000, "medium": "y" * 2_000}
        out = scrub_raw_data(data)
        assert len(json.dumps(out, ensure_ascii=False).encode()) <= MAX_RAW_DATA_BYTES
        assert out["small"] == "keep me"
        assert out["medium"] == "y" * 2_000
        assert "big" not in out
        assert out[TRUNCATED_KEY] == ["big"]

    def test_within_cap_untouched(self):
        data = {"a": 1, "b": "two"}
        assert scrub_raw_data(data) == data

    def test_idempotent(self):
        data = {
            "contact": {"phone": "+370 600 00001"},
            "big": "z" * 40_000,
            "info": "tel. 8 600 00002",
            "keep": "value",
        }
        once = scrub_raw_data(data)
        assert scrub_raw_data(once) == once

    def test_non_dict_becomes_empty(self):
        assert scrub_raw_data(None) == {}
        assert scrub_raw_data("text") == {}


# --- complexity -----------------------------------------------------------------------------
#
# Scrubbing runs on every scraped ad and on crawl log tails, so one long line of text must not
# stall it. These inputs made the old regexes quadratic: 70 kB took ~25 s, 200 kB would take
# minutes. The bound is absolute and generous (5 s for work that takes tens of milliseconds
# when linear, even on a throttled machine) instead of a ratio between two timings: a ratio of
# millisecond timings is noisy, a bound with 100x room on the linear side and 10^3x or more on
# the quadratic side is not.

N = 200_000
TIME_BOUND_S = 5.0

ADVERSARIAL_TEXTS = {
    "one long word": "x" * N,
    "one long dotted word": "a." * (N // 2),
    "long local part, no at": "Namas" + "a1" * (N // 2),
    "label then blanks": "tel" + " " * N + "x",
    "label colon blanks": "tel:" + " " * N + "x",
    "label tabs": "Mob." + "\t" * N + "x",
    "plus then blanks": "+" + " " * N + "x",
    "370 then separators": "+370" + " -" * (N // 2) + "x",
    "eight then separators": "8" + "( " * (N // 2) + "x",
    "many labels": "tel nr " * (N // 7),
    "many at signs": "a@" * (N // 2),
    "at then long domain": "a@" + "b" * N,
    "many real emails": "jonas@example.lt " * (N // 17),
    "many real phones": "tel. +370 600 00001, " * (N // 21),
    "digits": "8" * N,
    "spaced digits": "8 " * (N // 2),
    "plus signs": "a+" * (N // 2) + "@b.lt",
}


@pytest.mark.parametrize("name", list(ADVERSARIAL_TEXTS))
def test_scrub_text_is_linear_on_adversarial_input(name):
    text = ADVERSARIAL_TEXTS[name]
    started = time.perf_counter()
    scrub_text(text)
    EMAIL_RE.search(text)
    PHONE_RE.search(text)
    assert time.perf_counter() - started < TIME_BOUND_S


def test_scrub_raw_data_is_linear_in_the_number_of_keys():
    # 20 000 keys of ~60 bytes, cap 500 kB: about 18 000 keys are dropped one at a time
    data = {f"key{i}": "v" * 40 for i in range(20_000)}
    cap = 500_000
    started = time.perf_counter()
    out = scrub_raw_data(data, max_bytes=cap)
    assert time.perf_counter() - started < TIME_BOUND_S
    assert len(json.dumps(out, ensure_ascii=False).encode()) <= cap
    assert len(out[TRUNCATED_KEY]) + len(out) - 1 == 20_000


def test_scrub_raw_data_is_linear_on_one_huge_string_value():
    blanks = "tel" + " " * 1_000
    started = time.perf_counter()
    out = scrub_raw_data({"note": "x" * N, "keep": blanks})
    assert time.perf_counter() - started < TIME_BOUND_S
    assert out["keep"] == blanks
    assert out[TRUNCATED_KEY] == ["note"]


# --- same results as the original implementation --------------------------------------------
#
# The linear versions must remove exactly what the originals removed. The originals are kept
# here, verbatim, and compared on thousands of short random strings built from the pieces that
# matter to the patterns (separators, a "tel" label, "370", "8", "@", dots, blanks, newlines).
# On short strings the originals are fast.

_OLD_LABEL = r"(?:\b(?:tel|mob|telefonas|tel\.?\s*nr|kontaktai|kreiptis)\b\.?\s*:?\s*)?"
_OLD_PHONE_RE = re.compile(
    _OLD_LABEL + "(?:" + "|".join(f"(?:{p})" for p in _PHONE_PATTERNS) + ")", re.IGNORECASE
)
_OLD_EMAIL_RE = re.compile(r"[\w.+\-]+\s?@\s?[\w\-]+(?:\.[\w\-]+)+")

_PIECES = [
    "a", "b", "x", "ab", "š", "_", "1", "8", "0", "3", "7", "6", "370", "+370", "00370", "8 6",
    "tel", "Tel.", "mob", "tel nr", "telefonas", "kontaktai", "hotel",
    " ", "  ", "   ", "\t", "\n", "\r\n", ":", ".", ",", ";", "-", "+", "(", ")", "!", "?",
    "@", "@", "a@b.lt", "x@y.zz", ".lt", ".com", "a.b@", "+x@", "@d.ee", " @", "@ ",
]  # fmt: skip


def _old_scrub_text(text):
    if not text:
        return text or ""
    cleaned = _OLD_PHONE_RE.sub("", text)
    cleaned = _OLD_EMAIL_RE.sub("", cleaned)
    if cleaned == text:
        return text
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"[ \t]+([,.;:!?])", r"\1", cleaned)
    cleaned = re.sub(r"[ \t]+$", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"^[ \t]*[,;:]\s*", "", cleaned, flags=re.MULTILINE)
    return cleaned.strip()


def _old_cap_size(data, max_bytes):
    def size(value):
        return len(json.dumps(value, ensure_ascii=False, default=str).encode())

    if size(data) <= max_bytes:
        return data
    kept = dict(data)
    dropped = list(kept.pop(TRUNCATED_KEY, []))
    while kept and size({**kept, TRUNCATED_KEY: dropped}) > max_bytes:
        largest = max(kept, key=lambda k: size(kept[k]))
        kept.pop(largest)
        dropped.append(str(largest))
    kept[TRUNCATED_KEY] = dropped
    return kept


def _random_texts(count, seed):
    rng = random.Random(seed)
    for _ in range(count):
        yield "".join(rng.choice(_PIECES) for _ in range(rng.randint(0, 22)))


def test_scrub_text_matches_the_original_on_random_strings():
    for text in _random_texts(6_000, seed=1):
        assert scrub_text(text) == _old_scrub_text(text), repr(text)


def test_email_regex_matches_the_original_on_random_strings():
    for text in _random_texts(6_000, seed=2):
        assert EMAIL_RE.sub("", text) == _OLD_EMAIL_RE.sub("", text), repr(text)
        assert bool(EMAIL_RE.search(text)) == bool(_OLD_EMAIL_RE.search(text)), repr(text)


def test_email_match_ending_inside_a_run_still_starts_the_next_match_there():
    # "a@b.c" ends on a "." with no label after it, and ".+x@y.zz" starts right there
    text = "a@b.c.+x@y.zz end"
    assert _OLD_EMAIL_RE.sub("", text) == " end"
    assert EMAIL_RE.sub("", text) == " end"
    assert scrub_text(text) == "end"


def test_phone_regex_matches_the_original_on_random_strings():
    for text in _random_texts(6_000, seed=3):
        assert [m.span() for m in PHONE_RE.finditer(text)] == [
            m.span() for m in _OLD_PHONE_RE.finditer(text)
        ], repr(text)


def _random_dict(rng):
    keys = ["a", "b", "c", "dd", "š", "k1", "k2", "k3", "long key name", TRUNCATED_KEY, 7]
    out = {}
    for key in rng.sample(keys, rng.randint(0, len(keys))):
        kind = rng.choice(["str", "str", "int", "list", "dict", "unicode", "none"])
        if key == TRUNCATED_KEY:
            out[key] = [rng.choice(["x", "yy", "š"]) for _ in range(rng.randint(0, 3))]
        elif kind == "str":
            out[key] = "v" * rng.randint(0, 120)
        elif kind == "int":
            out[key] = rng.randint(0, 10**6)
        elif kind == "list":
            out[key] = ["w" * rng.randint(0, 30) for _ in range(rng.randint(0, 6))]
        elif kind == "dict":
            out[key] = {"n": "z" * rng.randint(0, 40), "m": [1, 2, None]}
        elif kind == "unicode":
            out[key] = "ąčęėįšųūž" * rng.randint(0, 15)
        else:
            out[key] = None
    return out


def test_cap_size_matches_the_original_on_random_dicts():
    rng = random.Random(4)
    for _ in range(3_000):
        data = _random_dict(rng)
        cap = rng.choice([0, 2, 20, 60, 120, 250, 400, 1_000])
        new, old = cap_size(data, cap), _old_cap_size(data, cap)
        assert list(new.items()) == list(old.items()), (data, cap)
