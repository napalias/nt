"""Folding a property's marks (marks.fold_marks, fold_notes) on unsaved rows: no database."""

from datetime import timedelta

from django.utils import timezone

from apps.personal.marks import fold_marks, fold_notes
from apps.personal.models import ListingMark


def _mark(note: str = "", note_updated_at=None) -> ListingMark:
    return ListingMark(note=note, note_updated_at=note_updated_at)


class TestFoldNotes:
    def test_newest_edit_first_then_unstamped_in_the_given_order(self):
        now = timezone.now()
        marks = [
            _mark("Senas"),
            _mark("Vidurinis", now - timedelta(days=2)),
            _mark("Naujausias", now),
            _mark("Be datos"),
        ]

        assert fold_notes(marks) == "Naujausias\n\nVidurinis\n\nSenas\n\nBe datos"

    def test_empty_notes_and_repeats_are_left_out(self):
        now = timezone.now()
        marks = [_mark("Rūsys ", now), _mark("", now), _mark("  "), _mark("Rūsys")]

        assert fold_notes(marks) == "Rūsys "

    def test_a_single_note_is_returned_as_written(self):
        assert fold_notes([_mark("Pirma eilutė\n")]) == "Pirma eilutė\n"

    def test_no_notes(self):
        assert fold_notes([]) == ""
        assert fold_marks([_mark("")]).note == ""
