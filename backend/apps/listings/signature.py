"""The broker's signature and other contact lines in a listing description. Pure Python, no
Django imports: the scraper containers import it.

CLAUDE.md rule 6: no phone numbers or contact info are stored. `scrub` removes phone numbers and
e-mails, but it cannot know that a line is an agent's name or a "call me" sentence, and the
agency sites sign their ads with exactly that. One filter decides which lines go:

- the spiders run `clean_lines` over a description's lines before the item exists
  (`realestate_spiders.spiders.listings.text` and `contact_lines` import it from here);
- the store asks `without_cut_signature` whether a stored text differs from a sighting's only
  by what this filter cuts (the parser's change, not the seller's), and
  `manage.py scrub_descriptions` applies `strip_signature` to the texts already stored.

A stored text was scrubbed before it was stored, and most were stored before this filter
existed. So the stored-text side reads it as this filter would have read the page: a line
whose phone number the scrub removed ends in the cue that introduced it ("Daugiau informacijos
telefonu"), and the text of the spiders that join their lines with spaces (realu, aruodas)
keeps no line breaks, so its sentences stand in for its lines.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

from apps.listings.scrub import EMAIL_RE, PHONE_RE

# --- The filter -------------------------------------------------------------------------------

# A contact request ("Dėl apžiūros kreipkitės", "skambinkite", "tel.", "mob."): with a phone
# number or e-mail on the same line, the whole line goes (`is_contact_line`).
CONTACT_CUE = re.compile(
    r"kreipk|kreipt|skambin|skamb|\btel\b|\btel\.|telefon|kontakt|susisiek|dėl apžiūros|"
    r"dėl informacijos|informacija tel|\bmob\b|\bmob\.",
    re.IGNORECASE,
)
# A line that is a contact label ("El.p.: ...", "Mob.: ...", "tel. Nr. ...") or a web link, or
# a "call me" sentence ("Kreipkitės", "Skambinkite", "Susisiekite"; not "susisiekimas", the
# transport links a description lists).
CONTACT_LINE = re.compile(
    r"^\W*(?:el\.?\s*(?:p\b|pašt)|e-?mail|mob\b|tel\b|telefonas|telefono\s+nr|kontakt\w*"
    r"|www\.|https?://)"
    r"|kreipkit|kreiptis|skambin|teirau|susisiek(?:ite|kite|ti)\b",
    re.IGNORECASE,
)
# A rule drawn with underscores or dashes between the ad and its signature.
SEPARATOR_LINE = re.compile(r"^[_\-=*~\s]{5,}$")
# "Nekilnojamojo turto ekspertė", "Pardavimų vadybininkė", "Sertifikuota brokerė nr. 0000000":
# the job title or licence that sits under a name. "Agentūrinis mokestis" is a fact, not a role.
ROLE_LINE = re.compile(
    r"ekspert|broker|konsultant|vadybinink|savininkė|savininkas|agent(?!ūr)|direktor|licencij",
    re.IGNORECASE,
)
# A role line longer than this is a sentence about the property, not a job title.
ROLE_LINE_MAX_CHARS = 60
# A line about who sells or lets ("Namą parduoda pats savininkas", "Savininkas parduoda be
# tarpininkų", "Butą parduoda savininkai") is a fact about the offer (no broker, no commission),
# never a job title. No signature on the saved pages has a selling or letting verb: "Įmonės
# savininkė", "Pardavimų vadybininkė", "Sertifikuota brokerė nr. ...", "NT agentams – kviečiame
# bendradarbiauti!". "parduo" is the verb (parduoda, parduodu, parduos), not "pardavimų", the
# sales department; "nuomoj" is the verb (nuomoja, išnuomojamas), not "nuomos".
WHO_SELLS = re.compile(r"parduo|nuomoj|be\s+tarpinink|\bpats\b|\bpati\b", re.IGNORECASE)
# Two or three capitalised words, nothing else: what an agent's name looks like on its own line.
NAME_LINE = re.compile(r"^[A-ZĄČĘĖĮŠŲŪŽ][a-ząčęėįšųūž]+(?:\s+[A-ZĄČĘĖĮŠŲŪŽ][a-ząčęėįšųūž-]+){1,2}$")
# A web address inside a line that is otherwise kept ("... puslapyje www.agency.lt."), and the
# placeholder Cloudflare leaves where it hid an e-mail ("[email protected]").
WEB_ADDRESS = re.compile(
    r"(?:https?://|www\.)\S+"
    r"|\b[\w-]+(?:\.[\w-]+)*\.(?:lt|com|eu|net|org|info)\b(?:/\S*)?"
    r"|\[email(?:\s|&#160;)*protected\]",
    re.IGNORECASE,
)
# What the scrub leaves of a contact line (stored texts only). The number came after its cue,
# so the line now ends in the cue ("Daugiau informacijos telefonu", "arba el. paštu:"), or
# only the separators between two numbers are left ("/" of "Tel.: +370 ... / +370 ...").
# The cue may be followed by the word that introduced the number ("telefonu Nr.", "tel. nr.:",
# "mob. numeriu").
SCRUBBED_CONTACT_END = re.compile(
    r"(?:\btel|telefon\w*|\bmob|\bel\.?\s*p(?:aštu|aštas|\.)?|e-?mail\w*)"
    r"(?:[\s.:;,/–-]*(?:nr|numeri\w*)\b)?[\s.:;,/–-]*$",
    re.IGNORECASE,
)
SCRUBBED_CONTACT_REST = re.compile(r"[\s/,;:|+–-]+")
# A line that says who sells: it names the owner (or "pats", "be tarpininkų") and has a selling
# or letting verb ("Parduoda savininkas, tel. ..."). Such a line keeps the fact and loses only
# its contact, also when the contact rule would cut a line with a cue and a number. The agency
# pitch on the saved pages ("PARDUODATE? Kreipkitės dėl nemokamos konsultacijos") names no
# owner and is a call-me line: still cut whole.
OWNER_WORD = re.compile(r"savinink|\bpats\b|\bpati\b|be\s+tarpinink", re.IGNORECASE)
SELLING_VERB = re.compile(r"parduo|nuomoj", re.IGNORECASE)
# What is left of the contact at the end of such a line once the number or e-mail is out: the
# cue words that introduced it and the separators ("…, tel.", "… telefonu .", "…, el. p.").
CONTACT_TAIL = re.compile(
    r"(?:[\s,;:/–-]|\b(?:arba|tel|mob|telefon\w*|e-?mail\w*|nr|numeri\w*)\b\.?"
    r"|\bel\.?\s*p(?:aštu|aštas)?\b\.?)+[.!]?$",
    re.IGNORECASE,
)


def is_contact_line(line: str) -> bool:
    """A contact request with a phone number or e-mail on the same line."""
    return bool(CONTACT_CUE.search(line)) and bool(PHONE_RE.search(line) or EMAIL_RE.search(line))


def without_contact_lines(lines: Iterable[str]) -> list[str]:
    return [line for line in lines if not is_contact_line(line)]


def _is_scrubbed_contact(line: str) -> bool:
    return bool(SCRUBBED_CONTACT_END.search(line) or SCRUBBED_CONTACT_REST.fullmatch(line))


def _says_who_sells(line: str) -> bool:
    return bool(OWNER_WORD.search(line) and SELLING_VERB.search(line))


def _verdicts(
    lines: Sequence[str], *, scrubbed: bool = False
) -> tuple[list[str | None], list[int]]:
    """What the filter makes of each line: its kept text ("" for a blank line), or None when
    the whole line is cut; and the indexes of the lines kept, in order (a blank line only when
    it follows a kept line with text: one blank line between paragraphs).

    `scrubbed`: the lines come from a stored text, so a contact line may have lost its number
    to the scrub (SCRUBBED_CONTACT_END); such a line is cut like any contact line.

    A line that says who sells (`_says_who_sells`) is never cut by the contact rules: it loses
    its number, e-mail and CONTACT_TAIL and keeps the fact, in a page and a stored text alike."""
    texts: list[str | None] = []
    kept: list[int] = []
    for raw in lines:
        index = len(texts)
        line = raw.strip()
        if not line:
            texts.append("")
            if kept and texts[kept[-1]]:
                kept.append(index)
            continue
        contact = is_contact_line(line) or (scrubbed and _is_scrubbed_contact(line))
        if (
            CONTACT_LINE.search(line)
            or SEPARATOR_LINE.match(line)
            or (contact and not _says_who_sells(line))
        ):
            texts.append(None)
            continue
        if (
            ROLE_LINE.search(line)
            and len(line) < ROLE_LINE_MAX_CHARS
            and not WHO_SELLS.search(line)
        ):
            # the line above a job title is the person's name
            if kept and NAME_LINE.match(texts[kept[-1]] or ""):
                texts[kept.pop()] = None
            texts.append(None)
            continue
        line = EMAIL_RE.sub("", PHONE_RE.sub("", line)).strip()
        if _says_who_sells(line):
            line = CONTACT_TAIL.sub("", line).strip()
        without_web = WEB_ADDRESS.sub("", line)
        if without_web != line:
            line = re.sub(r"\s{2,}", " ", without_web).strip()
        texts.append(line or None)
        if line:
            kept.append(index)
    return texts, kept


def clean_lines(lines: list[str]) -> str:
    """Join description lines, dropping contact lines, an agent's name and job title, and any
    phone number, email or web address left inside a line that is otherwise kept.

    A line is never dropped only because it has a number in it: a phone number goes whole
    with its line only when the line also reads as a contact request (`is_contact_line`)."""
    texts, kept = _verdicts(lines)
    joined = [texts[i] or "" for i in kept]
    while joined and not joined[-1]:
        joined.pop()
    return "\n".join(joined)


# --- Stored texts -----------------------------------------------------------------------------

_WORD = re.compile(r"\S+")
_TRAILING_MARKS = re.compile(r"[,.;:!?]+$")
_SENTENCE_END = re.compile(r"[.!?]")


@dataclass(frozen=True)
class _Token:
    """A word of a text (its trailing punctuation a token of its own), where it stands, and
    what it is compared by: Unicode NFKC, case folded."""

    start: int
    end: int
    key: str
    line: int


@dataclass(frozen=True)
class _Piece:
    """Tokens of a stored text the filter would cut, together: a whole line (or sentence),
    or the web address inside a line that is kept. A piece inside a line is looked for in a
    sighting with the word next to it (`before`, else `after`): a lone "," left of a contact is
    in almost every text, after "savininkas" it is not."""

    tokens: tuple[_Token, ...]
    before: tuple[_Token, ...] = ()
    after: tuple[_Token, ...] = ()

    def needle(self) -> str:
        return _joined(t.key for t in (*self.before, *self.tokens, *self.after))


def _joined(keys: Iterable[str]) -> str:
    """Keys between separators, so a substring test matches whole tokens only."""
    return "\x00" + "\x00".join(keys) + "\x00"


def _tokens(text: str) -> list[_Token]:
    tokens: list[_Token] = []
    offset = 0
    for number, line in enumerate(text.split("\n")):
        for match in _WORD.finditer(line):
            start, end = offset + match.start(), offset + match.end()
            marks = _TRAILING_MARKS.search(match.group())
            cut = end - len(marks.group()) if marks and marks.start() > 0 else end
            for a, b in ((start, cut), (cut, end)):
                if a < b:
                    key = unicodedata.normalize("NFKC", text[a:b]).casefold()
                    tokens.append(_Token(a, b, key, number))
        offset += len(line) + 1
    return tokens


def _units(text: str, tokens: list[_Token]) -> list[list[_Token]]:
    """What the filter judges one at a time: the lines of the text; for a text with no line
    breaks (a spider joined its lines with spaces), its sentences and the separator rules
    between them, which stand in for the lines it had."""
    if "\n" not in text.strip():
        units: list[list[_Token]] = [[]]
        for index, token in enumerate(tokens):
            word = text[token.start : token.end]
            if SEPARATOR_LINE.match(word):
                units.extend([[token], []])
                continue
            units[-1].append(token)
            following = tokens[index + 1] if index + 1 < len(tokens) else None
            if (
                following is not None
                and _SENTENCE_END.search(word)
                and not word[0].isalnum()
                and text[following.start].isupper()
            ):
                units.append([])
        return [unit for unit in units if unit]
    by_line: dict[int, list[_Token]] = {}
    for token in tokens:
        by_line.setdefault(token.line, []).append(token)
    return [by_line.get(number, []) for number in range(text.count("\n") + 1)]


def _inline_pieces(text: str, unit: list[_Token]) -> list[_Piece]:
    """The runs of tokens of a kept line that are a web address, phone number or e-mail, or,
    on a line that says who sells, the contact's leftover at its end (CONTACT_TAIL)."""
    start, end = unit[0].start, unit[-1].end
    piece = text[start:end]
    covered: set[int] = set()
    for pattern in (WEB_ADDRESS, PHONE_RE, EMAIL_RE):
        for match in pattern.finditer(piece):
            covered.update(range(start + match.start(), start + match.end()))
    if _says_who_sells(piece):
        tail = CONTACT_TAIL.search(piece)
        if tail:
            covered.update(range(start + tail.start(), start + tail.end()))
    runs: list[list[int]] = []
    for index, token in enumerate(unit):
        chars = range(token.start, token.end)
        alnum = [i for i in chars if text[i].isalnum()]
        if all(i in covered for i in (alnum or chars)):
            if runs and runs[-1][-1] == index - 1:
                runs[-1].append(index)
            else:
                runs.append([index])
    pieces: list[_Piece] = []
    for run in runs:
        first, last = run[0], run[-1]
        tokens = tuple(unit[first : last + 1])
        if first > 0:
            pieces.append(_Piece(tokens, before=(unit[first - 1],)))
        elif last + 1 < len(unit):
            pieces.append(_Piece(tokens, after=(unit[last + 1],)))
        else:
            pieces.append(_Piece(tokens))
    return pieces


def _cut_pieces(text: str) -> list[_Piece]:
    """Everything in a stored text that the filter cuts, as pieces."""
    tokens = _tokens(text)
    units = _units(text, tokens)
    lines = [text[unit[0].start : unit[-1].end] if unit else "" for unit in units]
    verdicts, _ = _verdicts(lines, scrubbed=True)
    pieces: list[_Piece] = []
    for unit, verdict in zip(units, verdicts, strict=True):
        if not unit:
            continue
        if verdict is None:
            pieces.append(_Piece(tuple(unit)))
        else:
            pieces.extend(_inline_pieces(text, unit))
    return pieces


def _without(text: str, pieces: Sequence[_Piece]) -> str:
    """`text` with the pieces taken out. A line that loses every word goes; a line that loses
    some has its gaps closed; every other line is kept byte for byte."""
    gone = {token for piece in pieces for token in piece.tokens}
    by_line: dict[int, list[_Token]] = {}
    for token in _tokens(text):
        by_line.setdefault(token.line, []).append(token)
    result: list[str] = []
    dropped_line = False
    offset = 0
    for number, line in enumerate(text.split("\n")):
        on_line = by_line.get(number, [])
        removed = [t for t in on_line if t in gone]
        if not removed:
            result.append(line)
        elif len(removed) == len(on_line):
            dropped_line = True
        else:
            kept = line
            for token in sorted(removed, key=lambda t: -t.start):
                kept = kept[: token.start - offset] + kept[token.end - offset :]
            result.append(re.sub(r"[ \t]{2,}", " ", kept).strip())
        offset += len(line) + 1
    joined = "\n".join(result)
    if dropped_line:
        joined = re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", joined)
    return joined.strip()


def strip_signature(text: str) -> str:
    """A stored text with everything the filter cuts taken out (`scrub_descriptions`).
    A text with nothing to cut comes back unchanged."""
    pieces = _cut_pieces(text or "")
    return _without(text, pieces) if pieces else (text or "")


def _has_word(key: str) -> bool:
    return any(char.isalnum() for char in key)


def _words_and_gaps(
    tokens: Sequence[_Token], gone: frozenset[_Token] = frozenset()
) -> tuple[list[str], list[str], set[int]]:
    """The words of a text, the punctuation between them (gap 0 before the first word, gap
    i + 1 after word i), and the gaps where a token in `gone` was taken out."""
    words: list[str] = []
    gaps: list[str] = [""]
    cut_at: set[int] = set()
    for token in tokens:
        if token in gone:
            cut_at.add(len(words))
        elif _has_word(token.key):
            words.append(token.key)
            gaps.append("")
        else:
            gaps[-1] += token.key
    return words, gaps, cut_at


def _differs_only_by_leftovers(stored: str, gone: Sequence[_Piece], incoming: str) -> bool:
    """Whether the stored text without `gone` and `incoming` have the same words, and differ in
    punctuation only where a piece was cut out or after the last word: what a cut leaves
    behind (",." where a web address went, a full stop the spider no longer ends on). A
    punctuation change anywhere else stays a change."""
    taken = frozenset(token for piece in gone for token in piece.tokens)
    words, gaps, cut_at = _words_and_gaps(_tokens(stored), taken)
    new_words, new_gaps, _ = _words_and_gaps(_tokens(incoming))
    if words != new_words:
        return False
    last = len(words)
    return all(
        old == new or index in cut_at or index == last
        for index, (old, new) in enumerate(zip(gaps, new_gaps, strict=True))
    )


def without_cut_signature(stored: str, incoming: str) -> str:
    """`stored` without the pieces the filter cuts from it that `incoming` no longer has.

    When the result and `incoming` agree, the two texts differ only by the filter: the parser
    changed, the seller did not. That includes the punctuation a cut leaves behind, at the
    place of the cut or at the end of the text (`_differs_only_by_leftovers`): then `incoming`
    itself is returned. Otherwise the result is what to show as the old text, with the
    signature already out of it; a stored text with nothing the filter cuts and more than a
    final punctuation mark of difference comes back unchanged."""
    stored, incoming = stored or "", incoming or ""
    pieces = _cut_pieces(stored)
    haystack = _joined(t.key for t in _tokens(incoming))
    gone = [piece for piece in pieces if piece.needle() not in haystack]
    if stored != incoming and _differs_only_by_leftovers(stored, gone, incoming):
        return incoming
    return _without(stored, gone) if gone else stored


# --- The rollout quiet rule (store._changes, settings.SIGNATURE_ROLLOUT_*) -------------------

_WORD_CHARS = re.compile(r"[^\W_]+")


def _word_keys(text: str) -> list[str]:
    """The words of a text (runs of letters and digits), NFKC, case folded."""
    return [unicodedata.normalize("NFKC", w).casefold() for w in _WORD_CHARS.findall(text)]


def only_short_cuts(stored: str, incoming: str, *, max_run_words: int, max_share: float) -> bool:
    """Whether `incoming` is `stored` with a few short runs of words deleted and nothing added,
    replaced or moved. Words only: punctuation and spacing never count, so a text that differs
    in them alone passes. Each deleted run is at most `max_run_words` words, all deleted words
    together at most `max_share` of the stored text's words.

    The page side cuts a contact line by what only the page has (a number next to its cue);
    the scrubbed stored text keeps a leftover no stored-side rule can know for one ("Daugiau
    informacijos" of "Daugiau informacijos tel. +370 ..."). This is what such a cut looks like."""
    old, new = _word_keys(stored or ""), _word_keys(incoming or "")
    if old == new:
        return True
    deleted = 0
    matcher = SequenceMatcher(None, old, new, autojunk=False)
    for tag, start, end, _, _ in matcher.get_opcodes():
        if tag == "equal":
            continue
        if tag != "delete" or end - start > max_run_words:
            return False
        deleted += end - start
    return deleted <= max_share * len(old)
