import pytest

from apps.listings.textnorm import fold, words


class TestFold:
    @pytest.mark.parametrize(
        ("text", "folded"),
        [
            ("Šventoji  g.", "sventoji g."),
            ("ĄČĘĖĮŠŲŪŽ ąčęėįšųūž", "aceeisuuz aceeisuuz"),
            ("  Kretingos\tr.\nsav. ", "kretingos r. sav."),
            ("", ""),
            (None, ""),
            (12, "12"),
        ],
    )
    def test_folds(self, text, folded):
        assert fold(text) == folded

    def test_a_stem_matches_every_inflection_once_folded(self):
        for form in ("miškas", "Miško", "MIŠKE", "miškų"):
            assert fold(form).startswith(fold("mišk"))


class TestWords:
    def test_splits_on_punctuation(self):
        assert words("Vilniaus g. 12-3, Kretinga") == ["vilniaus", "g", "12", "3", "kretinga"]

    def test_empty(self):
        assert words(None) == []
