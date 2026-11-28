"""The broker's signature and other contact lines in a listing description. Pure Python, no
Django imports: the scraper containers import it.

CLAUDE.md rule 6: no phone numbers or contact info are stored. `scrub` removes phone numbers and
e-mails, but it cannot know that a line is an agent's name or a "call me" sentence, and the
agency sites sign their ads with exactly that. One filter decides what goes: whole lines for a
contact label, a separator, a contact with its number, a short job title and the name above it;
single sentences for a "call me" (on real pages a line can be a whole paragraph, and a call-me
word can sit in a fact: "reikia kreiptis į savivaldybę"). It is used in three places:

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
# A line that is a contact label ("El.p.: ...", "Mob.: ...", "tel. Nr. ...") or a web link.
# The case forms a seller writes go too ("Telefonu : 8+370…", "Telefonai:"), and one agency's
# lone "e.l.;" above its e-mail; "Telefono ryšys geras" is about the line, not a label.
LABEL_LINE = re.compile(
    r"^\W*(?:el\.?\s*(?:p\b|pašt)|e-?mail|mob\b|tel\b|telefon(?:as|ai|u)\b|telefono\s+nr"
    r"|kontakt\w*|e\.\s?l\.(?!\w)|www\.|https?://)",
    re.IGNORECASE,
)
# A "call me" word ("Kreipkitės", "Skambinkite", "Teiraukitės", "Susisiekite"; not
# "susisiekimas", the transport links a description lists). Judged by the sentence that holds
# it (`_cuts_call_me`), never by its line: on real pages a line can be a whole paragraph.
CALL_ME = re.compile(r"kreipkit|kreiptis|skambin|teirau|susisiek(?:ite|kite|ti)\b", re.IGNORECASE)
# A rule drawn with underscores or dashes between the ad and its signature.
SEPARATOR_LINE = re.compile(r"^[_\-=*~\s]{5,}$")
# "Nekilnojamojo turto ekspertė", "Pardavimų vadybininkė", "Sertifikuota brokerė nr. 0000000":
# the job title or licence that sits under a name. "Agentūrinis mokestis" is a fact, not a role.
# "Pardavimų vadovė": the noun's forms only (VADOVAS), never "vadovaujantis detaliuoju planu".
VADOVAS = r"\bvadov(?:as|ė|o|ės|ui|ei|u|e|ą|ai|ų|ams|ėms|us|es)\b"
ROLE_LINE = re.compile(
    r"ekspert|broker|konsultant|vadybinink|savininkė|savininkas|agent(?!ūr)|direktor|licencij"
    rf"|{VADOVAS}",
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


# The cue words right before a phone number or e-mail ("tel.", "telefonu", "mob.:", "el. p.:",
# "e-mail", "nr."): they go with it. PHONE_RE takes "tel", "mob", "telefonas", "kontaktai" and
# "kreiptis" itself, as the scrub does.
_CUE_BEFORE = re.compile(
    r"(?:\b(?:telefon\w*|tel|mob\w*|el\.?\s*p(?:aštu|aštas)?|e-?mail\w*|nr|numeri\w*)\b"
    r"\.?[\s:]*)+$",
    re.IGNORECASE,
)
# What may stand between two contacts that go together ("tel. ... arba el. p. ...", " / ").
_BETWEEN_CONTACTS = re.compile(r"[\s,;/]*(?:(?:arba|ir)\b[\s,;/]*)?", re.IGNORECASE)


def _contact_spans(text: str) -> list[tuple[int, int]]:
    """The (start, end) of each phone number or e-mail in `text`, with the cue words just
    before it; two contacts with only "arba" or a separator between them are one span."""
    found: list[tuple[int, int]] = []
    for pattern in (PHONE_RE, EMAIL_RE):
        for match in pattern.finditer(text):
            start = match.start()
            cue = _CUE_BEFORE.search(text, max(0, start - 30), start)
            found.append((cue.start() if cue else start, match.end()))
    spans: list[tuple[int, int]] = []
    for start, end in sorted(found):
        if spans and (
            start <= spans[-1][1] or _BETWEEN_CONTACTS.fullmatch(text, spans[-1][1], start)
        ):
            spans[-1] = (spans[-1][0], max(end, spans[-1][1]))
        else:
            spans.append((start, end))
    return spans


def _name_beside_contact(sentence: str) -> bool:
    """Whether a capitalised word stands right after a contact, or right before it and not at
    the head of the sentence: it may be a person's name, which cannot be told from a place."""
    for start, end in _contact_spans(sentence):
        after = re.match(r"[\s,;:–-]*(\w+)", sentence[end : end + 60])
        if after and after.group(1)[0].isupper():
            return True
        words = re.findall(r"\w+", sentence[:start])
        if len(words) > 1 and words[-1][0].isupper():
            return True
    return False


def _tidy_gaps(text: str) -> str:
    """What a removed contact leaves, read as plain punctuation: no blank before a mark, no
    comma before a full stop, one comma for two (the scrub stops at ",." and ",,"; the
    stored side cuts the same marks, `_inline_pieces`)."""
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"[ \t]+([,.;:!?])", r"\1", text)
    text = re.sub(r"[,;:]+(?=[.!?](?!\.))", "", text)
    text = re.sub(r"([,;:])[,;:]+", r"\1", text)
    return re.sub(r"^[\s,;:]+|[\s,;:–-]+$", "", text)


def _without_contacts(text: str) -> str:
    """`text` without its contacts (`_contact_spans`), the gaps tidied; unchanged without."""
    spans = _contact_spans(text)
    if not spans:
        return text
    pieces, position = [], 0
    for start, end in spans:
        pieces.append(text[position:start])
        position = end
    pieces.append(text[position:])
    return _tidy_gaps("".join(pieces))


def _without_inline_contacts(line: str) -> str:
    """A kept line or sentence without the phone numbers and e-mails in it (with the cue word
    before each), web addresses and names with a job title (NAME_WITH_ROLE) and, when it says
    who sells, without the contact's leftover at its end (CONTACT_TAIL)."""
    line = _without_contacts(line).strip()
    without_name = NAME_WITH_ROLE.sub("", line)
    if without_name != line:
        line = re.sub(r"\s{2,}", " ", without_name).strip()
    if _says_who_sells(line):
        line = CONTACT_TAIL.sub("", line).strip()
    without_web = WEB_ADDRESS.sub("", line)
    if without_web != line:
        line = re.sub(r"\s{2,}", " ", without_web).strip()
    return line


# --- Sentences --------------------------------------------------------------------------------

_UPPER = "A-ZĄČĘĖĮŠŲŪŽ"
# A sentence mark, the blanks after it, and what may open the next sentence before its capital
# letter: a dash ("? — Susisiekite", "4. - Statybos metai"), a quote or a bracket.
# Only where a run of marks starts, and the runs taken whole: a line of 20 000 dots (an agency's
# separator) is read once, not once per dot.
_BREAK = re.compile(rf"(?<![.!?…])([.!?…]++)(\s*+)(?=[\"'„“«(\[–—-]?\s*[{_UPPER}])")
_NEXT_WORD = re.compile(r"[\"'„“«(\[–—-]?\s*(\w+)")
_WORD_BEFORE = re.compile(r"\w+$")
# A full stop after one of these is not the end of a sentence, also before a capital letter
# ("Plotas 120 kv.m. Namas" stays one sentence; "Kretingos r. sav.", "100 proc. ( dėl",
# "tel. Nr.", "El. p."). Neither is one after a single letter: an initial ("J. Pavardenei") or
# "g.", "k.", "r.", "m.". Joining too much only keeps a sentence with its neighbour; splitting
# at an initial would part a name from the call-me sentence it belongs to.
_ABBREVIATIONS = frozenset(
    {"kv", "proc", "val", "sav", "nr", "tel", "mob", "el", "str", "pvz", "vnt", "aukšt", "kamb"}
    | {"sk", "apyl", "sen", "raj", "mln", "tūkst", "kt", "pan", "plg", "vad", "pr", "pl", "al"}
)


def _breaks_here(mark: str, blank: str, word: str, following: str) -> bool:
    """Whether a sentence ends at `mark`: `word` is the word right before it, `blank` the
    blanks after it, `following` the rest of the line."""
    next_word = _NEXT_WORD.match(following)
    if next_word and next_word.group(1)[0].isupper() and CALL_ME.match(next_word.group(1)):
        return True  # "... 120 kv.m. Skambinkite": a capitalised call-me opens a sentence
    if any(m in mark for m in "!?…"):
        return True
    if not blank:
        # "kada.Kaina": a seller who types no space after a full stop
        return (
            len(word) >= 3
            and word.isalpha()
            and word[-1].islower()
            and (word.casefold() not in _ABBREVIATIONS)
        )
    return not (word.isalpha() and (len(word) == 1 or word.casefold() in _ABBREVIATIONS))


def _sentence_spans(line: str) -> list[tuple[int, int]]:
    """The (start, end) of each sentence of a line, blanks between them left out."""
    spans: list[tuple[int, int]] = []
    start = 0
    for match in _BREAK.finditer(line):
        before = _WORD_BEFORE.search(line, max(0, match.start() - 40), match.start())
        word = before.group() if before else ""
        if _breaks_here(match.group(1), match.group(2), word, line[match.end() :]):
            spans.append((start, match.end(1)))
            start = match.end()
    spans.append((start, len(line)))
    return [(a, b) for a, b in spans if line[a:b].strip()]


# --- What a "call me" sentence is -------------------------------------------------------------

# Applying to an authority is a fact about the plot, not the seller's call-me: "reikia kreiptis
# į Kretingos savivaldybę dėl prisijungimo sąlygų".
AUTHORITY = re.compile(
    r"kreipt\w*\s+į\s+(?:\S+\s+){0,3}?(?:savivaldyb|seniūnij|registr|notar|\bESO\b|skirstymo"
    r"|tinkl|vandenys|vandentiek|dujų|bank|NŽT|žemės\s+tarnyb|architekt|kadastr)",
    re.IGNORECASE,
)
# A number with a unit of the property ("(1.6188 ha)", "100 proc.", "55 kv.m.", "1975 m.",
# "22 ARAI", "4 KM", "110 000 Eur"): a call-me sentence that holds one states a fact too.
# Contact hours ("nuo 15:00 iki 20:00 val.") and phone leftovers have none. The number is at
# most 22 characters ("1 250 000", "0,4047"), so a long run of digits is read in linear time.
MEASURE = re.compile(
    r"\d(?:[\d\s.,]{0,20}\d)?\s?(?:ha|a|ar[ųaiąo]\w*|kv\.?\s?m|m²|m2|km|m|proc|%|eur\w*|€|kamb\w*"
    r"|aukšt\w*)(?!\w)",
    re.IGNORECASE,
)
# Who a call-me sentence is about, and how to reach them: a job title, an agency (its name in
# quotes, "UAB", "agentūra"), a contact word, or a person's name (two capitalised words that do
# not open the sentence: "kreipkitės į Vardenę Pavardenę"). Such a sentence goes whole, whatever
# fact it also holds: a person's name or a contact is never stored (CLAUDE.md rule 6).
ROLE_WORD = re.compile(
    rf"ekspert|broker|konsultant|vadybinink|agent(?!ūr)|direktor|licencij|{VADOVAS}",
    re.IGNORECASE,
)
AGENCY_MARK = re.compile(r"[„“”\"]|,,|\bUAB\b|agentūr", re.IGNORECASE)
CONTACT_WORD = re.compile(
    r"\btel\b|telefon|\bmob\b|el\.?\s*p(?:\b|ašt)|e-?mail|kontakt|@|\[email", re.IGNORECASE
)
_TITLE_WORD = rf"[{_UPPER}][a-ząčęėįšųūž]+"
_PERSON = rf"\b{_TITLE_WORD}(?:-{_TITLE_WORD})?\s+{_TITLE_WORD}\b"
PERSON_NAME = re.compile(_PERSON)
# A name with its job title inside a line the filter keeps, where a spider that joins its lines
# with spaces glued the signature on ("... nekainuoja. Vardenė Pavardenė, NT brokerė Daugiau
# pasiūlymų", "Pardavimų vadybininkė Vardenė"): the name and title go, the rest stays. After a
# title, one capitalised word is a name only at the end of a clause ("brokerė Daugiau
# pasiūlymų" is not).
_JOB_TITLE = (
    r"(?:(?:NT|Pardavimų|[Ss]ertifikuot\w*|[Nn]ekilnojamojo\s+turto)\s+)*"
    rf"(?i:(?:ekspert|broker|konsultant|vadybinink|agent(?!ūr)|direktor)\w*|{VADOVAS})"
)
NAME_WITH_ROLE = re.compile(
    rf"{_PERSON}[\s,–-]+{_JOB_TITLE}"
    rf"|{_JOB_TITLE}[\s,:–-]+(?:{_PERSON}|{_TITLE_WORD}(?=\s*(?:$|[^\w\s])))"
)
# A call-me with a colon at the head of a sentence, and the name after it: "Teiraukitės
# telefonu: Vardenė". A spider that joins its lines with spaces glues the ad's heading on.
CONTACT_LEAD = re.compile(
    rf"^(?i:[^:.!?]*?(?:{CALL_ME.pattern})[^:.!?]*):\s*(?:{_TITLE_WORD}(?:\s+|$)){{0,3}}"
)
# What follows a contact lead is the ad's own text when it opens with a capital letter or a
# digit and runs at least this many words; a shorter rest is more of the contact (a title,
# the agency, hours) and goes with it.
LEAD_REST_MIN_WORDS = 8


def _outside_addresses(text: str) -> str:
    """`text` without its e-mail and web addresses. A job-title word inside one
    ("agent@example.lt", "www.brokeriai.lt") is part of a contact, not a job title: the stored
    text never had the address, so a title read from it would part the two readings."""
    return WEB_ADDRESS.sub(" ", EMAIL_RE.sub(" ", text))


def _names_someone(sentence: str) -> bool:
    if (
        ROLE_WORD.search(_outside_addresses(sentence))
        or AGENCY_MARK.search(sentence)
        or CONTACT_WORD.search(sentence)
    ):
        return True
    if PHONE_RE.search(sentence) or EMAIL_RE.search(sentence) or WEB_ADDRESS.search(sentence):
        return True
    opening = re.match(r"\W*", sentence).end()
    return any(m.start() > opening for m in PERSON_NAME.finditer(sentence))


# How an agency's call-me sentence opens: with the call-me itself, or with its lead-in ("Dėl
# išsamesnės informacijos ...", "Daugiau informacijos ...", "Jei norite ...", "Kviečiame ...",
# "Drąsiai ...", "Nedvejokite ..."). A call-me after anything else follows real content
# ("Kaina derinama, skambinkite."), and the sentence stays when it names no one.
CALL_ME_OPENING = re.compile(
    r"^\W*(?:dėl|daugiau|papildom\w*|išsamesn\w*|detalesn\w*|smulkesn\w*|informacij\w*"
    r"|jei|jeigu|norite|norint\w*|norėdami|kviečiame|kviečiu|kviečiam\w*"
    r"|todėl|drąsiai|turite|kyla|iškilus|sudomino|susidomėj\w*|nedvejok\w*|prašome|prašau"
    r"|maloniai|mielai|visais|visai|esant|papildomai|plačiau|išsamiau|galite|rašykite"
    r"|laukiame|laukiu)\b",
    re.IGNORECASE,
)


def _content_before_call_me(sentence: str) -> bool:
    call = CALL_ME.search(sentence)
    if not call or CALL_ME_OPENING.match(sentence):
        return False
    word = _WORD_BEFORE.search(sentence, 0, call.start())  # the call-me word's own start
    head = sentence[: word.start() if word else call.start()]
    return any(char.isalpha() for char in head)


def _call_me_is_a_fact(sentence: str) -> bool:
    """Whether a sentence with a call-me word in it states a fact about the offer: an
    authority to apply to, a measure, who sells, or content before the call-me; and names no
    one and no contact."""
    if _names_someone(sentence):
        return False
    if AUTHORITY.search(sentence) or MEASURE.search(sentence) or _says_who_sells(sentence):
        return True
    return _content_before_call_me(sentence)


def _contact_lead_end(sentence: str) -> int | None:
    """Where the contact lead of a sentence ends, when the ad's own text follows it."""
    lead = CONTACT_LEAD.match(sentence)
    if not lead:
        return None
    rest = sentence[lead.end() :]
    words = [w for w in rest.split() if any(c.isalnum() for c in w)]
    if len(words) < LEAD_REST_MIN_WORDS or not (rest[:1].isupper() or rest[:1].isdigit()):
        return None
    return lead.end()


def _is_contact(sentence: str, scrubbed: bool) -> bool:
    """A cue with a phone number or e-mail; in a stored text also what the scrub left of one
    (it ends in the cue, SCRUBBED_CONTACT_END)."""
    return is_contact_line(sentence) or (scrubbed and _is_scrubbed_contact(sentence))


def _without_contact(sentence: str, scrubbed: bool) -> str:
    """A contact sentence less its contact: the number or e-mail with its cue word, and in a
    stored text the cue the scrub left at its end."""
    sentence = _without_contacts(sentence)
    if scrubbed:
        end = SCRUBBED_CONTACT_END.search(sentence)
        if end:
            sentence = _tidy_gaps(sentence[: end.start()])
    return sentence


def _cuts_sentence(sentence: str, scrubbed: bool) -> bool:
    """Whether the filter cuts this sentence of a kept line.

    A contact sentence goes, unless it says who sells or holds a measure and no capitalised
    word beside the contact (`_name_beside_contact`): then only the contact goes, and what is
    left is judged like any sentence. A call-me sentence goes unless it is a fact
    (`_call_me_is_a_fact`); so does a signature sentence."""
    if _is_contact(sentence, scrubbed) and not _says_who_sells(sentence):
        rest = _without_contact(sentence, scrubbed)
        if not MEASURE.search(rest) or _name_beside_contact(sentence):
            return True
        sentence = rest
    elif _says_who_sells(sentence):
        sentence = _without_contact(sentence, scrubbed)
    return _cuts_call_me(sentence) or _cuts_signature(sentence)


def _cuts_call_me(sentence: str) -> bool:
    return bool(CALL_ME.search(sentence)) and not _call_me_is_a_fact(sentence)


def _cuts_signature(sentence: str) -> bool:
    """A job title with an agency or a contact beside it and no measure: the signature block a
    spider that joins its lines glued into one sentence ('NT brokeriai UAB "Pavyzdys" el. p.:
    ...'). A short one on its own line is a ROLE_LINE already. A title word that is only part
    of an address ("agent@example.lt") is no job title."""
    if not ROLE_WORD.search(_outside_addresses(sentence)):
        return False
    if MEASURE.search(sentence) or _says_who_sells(sentence):
        return False
    contact = PHONE_RE.search(sentence) or EMAIL_RE.search(sentence) or WEB_ADDRESS.search(sentence)
    return bool(AGENCY_MARK.search(sentence) or CONTACT_WORD.search(sentence) or contact)


def _is_lead_in(sentence: str) -> bool:
    """A question before a call-me ("PARDUODATE?", "Netinka objektas?", "Norite
    apžiūrėti?"): the agency's pitch. One with a number in it may be a fact, and stays."""
    return sentence.rstrip(' )»“"').endswith("?") and not any(c.isdigit() for c in sentence)


def _is_lead_in_line(text: str) -> bool:
    """A kept line that is nothing but such questions."""
    spans = _sentence_spans(text)
    return bool(spans) and all(_is_lead_in(text[a:b]) for a, b in spans)


def _sentence_cuts(line: str, scrubbed: bool) -> list[tuple[int, int, bool]]:
    """The sentences of a line that is not cut whole, as (start, end, cut)."""
    parts: list[tuple[int, int, bool]] = []
    for start, end in _sentence_spans(line):
        sentence = line[start:end]
        lead = _contact_lead_end(sentence) if CALL_ME.search(sentence) else None
        if lead is not None:
            parts.append((start, start + lead, True))
            start += lead
            sentence = line[start:end]
        cut = _cuts_sentence(sentence, scrubbed)
        if cut and CALL_ME.search(sentence):
            # the pitch's questions before a call-me go with it
            index = len(parts)
            while (
                index
                and not parts[index - 1][2]
                and _is_lead_in(line[slice(*parts[index - 1][:2])])
            ):
                index -= 1
                parts[index] = (*parts[index][:2], True)
        parts.append((start, end, cut))
    # a bare name beside a contact that goes, goes with it ("Vardenė Pavardenė. Tel. ...")
    for index, (start, end, cut) in enumerate(parts):
        if cut or not NAME_LINE.match(line[start:end].strip(" .,;:")):
            continue
        beside = [parts[i] for i in (index - 1, index + 1) if 0 <= i < len(parts)]
        if any(gone and _is_contact(line[a:b], scrubbed) for a, b, gone in beside):
            parts[index] = (start, end, True)
    return parts


# --- Lines ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Verdict:
    """What the filter makes of one line: its kept text ("" for a blank line, None when the
    whole line goes), and for a line it keeps, the (start, end) of the sentences it cuts from
    it and of those it keeps, in the stripped line."""

    text: str | None
    cut: tuple[tuple[int, int], ...] = ()
    kept: tuple[tuple[int, int], ...] = ()
    # the line opens with a call-me the filter cut: a question line above it is its lead-in
    opens_with_call_me: bool = False
    # the line goes as a job title or a contact: a lone name right beside it goes too
    contact_or_title: bool = False


_CUT = _Verdict(None)
_CONTACT_OR_TITLE_CUT = _Verdict(None, contact_or_title=True)

# A name on a line of its own: two or three words, in Title Case or in capitals ("Vardenė
# Pavardenė", "VARDENĖ PAVARDENĖ"). Only directly beside a line cut as a job title or a
# contact is it taken for a name (`_is_lone_name`); a heading word never is.
_CAPS_WORD = rf"[{_UPPER}]{{3,}}"  # "NT" of "NT PIRKIMAS" is no name
LONE_NAME = re.compile(
    rf"(?:{_TITLE_WORD}(?:-{_TITLE_WORD})?)(?:\s+{_TITLE_WORD}(?:-{_TITLE_WORD})?){{1,2}}"
    rf"|(?:{_CAPS_WORD}(?:-{_CAPS_WORD})?)(?:\s+{_CAPS_WORD}(?:-{_CAPS_WORD})?){{1,2}}"
)
# Words of the headings ads use, which a two-word capital line beside a contact may be.
HEADING_WORDS = frozenset(
    {"bendra", "bendroji", "pagrindinė", "informacija", "privalumai", "komunikacijos"}
    | {"aprašymas", "kaina", "sklypas", "sklypo", "namas", "namo", "butas", "sodyba", "vieta"}
    | {"aplinka", "įrengimas", "apdaila", "šildymas", "inžineriniai", "tinklai", "atstumai"}
    | {"papildoma", "svarbu", "dėmesio", "parduodama", "parduodamas", "kontaktai", "apie"}
    | {"objektas", "objektą", "nauja", "statyba", "ypatybės", "detalės", "planas", "projektas"}
    | {"pirkimas", "pardavimas", "nuoma", "paslaugos", "finansavimas"}
)


def _is_lone_name(text: str) -> bool:
    """A lone name line (LONE_NAME), not a heading: no heading word, no closing colon."""
    if text.rstrip().endswith(":"):
        return False
    words = text.strip(" .,;").strip()
    if not LONE_NAME.fullmatch(words):
        return False
    return not any(word.casefold() in HEADING_WORDS for word in re.split(r"[\s-]+", words))


def _line_verdict(line: str, scrubbed: bool) -> _Verdict:
    """A stripped, non-blank line that no whole-line rule cut: its call-me, contact and
    signature sentences go, the rest stays, each kept sentence through
    `_without_inline_contacts`. A line where nothing changes is kept byte for byte."""
    parts = _sentence_cuts(line, scrubbed)
    cut = tuple((a, b) for a, b, gone in parts if gone)
    kept = tuple((a, b) for a, b, gone in parts if not gone)
    opens = (
        bool(cut)
        and parts[0][2]
        and any(gone and CALL_ME.search(line[a:b]) for a, b, gone in parts)
    )
    pieces: list[str] = []
    position = 0
    changed = False
    for start, end, gone in parts:
        pieces.append(line[position:start])
        text = "" if gone else _without_inline_contacts(line[start:end])
        changed = changed or text != line[start:end]
        pieces.append(text)
        position = end
    pieces.append(line[position:])
    text = "".join(pieces)
    if changed:
        text = re.sub(r"\s{2,}", " ", text).strip()
    if not text:
        contact = any(gone and _is_contact(line[a:b], scrubbed) for a, b, gone in parts)
        return _Verdict(None, opens_with_call_me=opens, contact_or_title=contact)
    return _Verdict(text, cut, kept, opens_with_call_me=opens)


def _is_role_line(line: str) -> bool:
    """A short job-title line, measured without its contact (the page has the number, the
    stored text not). When the title is part of a name with its title (NAME_WITH_ROLE) and
    other text is left beside it, the line is a fact with a signature glued on ("Šildymas
    dujinis. e.l.; Pardavimų vadovė Vardenė Pavardenė"): that phrase goes inline instead.

    The title is looked for in the line without its contact too: "agent@example.lt" holds
    "agent", and an address is a contact, not the line's job title (the stored text never had
    it, so the two readings would part)."""
    bare = _without_contacts(line)
    titled = _outside_addresses(bare)
    if not ROLE_LINE.search(titled) or WHO_SELLS.search(line):
        return False
    if len(bare) >= ROLE_LINE_MAX_CHARS:
        return False
    rest = NAME_WITH_ROLE.sub("", titled)
    return not any(c.isalpha() for c in rest) or bool(ROLE_LINE.search(rest))


def _is_name_and_number(line: str) -> bool:
    """A line that is a lone name and a phone number or e-mail, no cue ("Vardenė Pavardenė
    060000001"): a contact line, name and all."""
    return bool(_contact_spans(line)) and _is_lone_name(_without_contacts(line))


def _cut_a_lone_name_above(verdicts: list[_Verdict], kept: list[int], index: int) -> None:
    """Line `index` goes as a job title or a contact: the line directly above it goes too
    when it is a lone name (`_is_lone_name`)."""
    if kept and kept[-1] == index - 1 and _is_lone_name(verdicts[kept[-1]].text or ""):
        verdicts[kept.pop()] = _CUT


def _verdicts(
    lines: Sequence[str], *, scrubbed: bool = False, sentences: bool = False
) -> tuple[list[_Verdict], list[int]]:
    """What the filter makes of each line, and the indexes of the lines kept, in order (a blank
    line only when it follows a kept line with text: one blank line between paragraphs).

    Whole lines go when they are a contact label or a web link, a separator, or a short job
    title (with the name above it). Any other line is judged by its sentences
    (`_cuts_sentence`): a contact sentence goes (a lone name beside it too), unless it holds a
    measure and no capitalised word beside the contact, when only the contact goes; a call-me
    sentence goes unless it states a fact and names no one (`_call_me_is_a_fact`), with the
    questions that lead into it; so does a signature sentence (`_cuts_signature`). The line
    keeps the rest, less any contact and name with its job title left in it. A line that is
    one contact sentence goes whole, as it always did.

    `scrubbed`: the lines come from a stored text, so a contact line or sentence may have lost
    its number to the scrub (SCRUBBED_CONTACT_END); it is cut like any contact.

    `sentences`: the "lines" are the sentences of a text with no line breaks (`_units`), so a
    question before a call-me sentence goes with it as it does inside one line. A question line
    above a call-me line of a page stays, as it always did.

    A line or sentence that says who sells (`_says_who_sells`) is never cut by the contact
    rules: it loses its number, e-mail and CONTACT_TAIL and keeps the fact, in a page and a
    stored text alike."""
    verdicts: list[_Verdict] = []
    kept: list[int] = []
    for raw in lines:
        index = len(verdicts)
        line = raw.strip()
        if not line:
            verdicts.append(_Verdict(""))
            if kept and verdicts[kept[-1]].text:
                kept.append(index)
            continue
        if SEPARATOR_LINE.match(line):
            verdicts.append(_CUT)
            continue
        if LABEL_LINE.search(line) or _is_role_line(line) or _is_name_and_number(line):
            # the line above a job title is the person's name
            if kept and NAME_LINE.match(verdicts[kept[-1]].text or ""):
                verdicts[kept.pop()] = _CUT
            _cut_a_lone_name_above(verdicts, kept, index)
            verdicts.append(_CONTACT_OR_TITLE_CUT)
            continue
        verdict = _line_verdict(line, scrubbed)
        if verdict.text is None and verdict.contact_or_title:
            _cut_a_lone_name_above(verdicts, kept, index)
        elif (
            verdict.text
            and index
            and verdicts[index - 1].contact_or_title
            and _is_lone_name(verdict.text)
        ):
            verdict = _CUT  # the name under a job title or a contact; never itself one
        if sentences and verdict.opens_with_call_me:
            # the pitch's question before a call-me goes with it ("PARDUODATE? Kreipkitės"),
            # as it does inside a line
            while kept and _is_lead_in_line(verdicts[kept[-1]].text or ""):
                verdicts[kept.pop()] = _CUT
        verdicts.append(verdict)
        if verdict.text:
            kept.append(index)
    return verdicts, kept


def clean_lines(lines: list[str]) -> str:
    """Join description lines, dropping contact lines, an agent's name and job title, call-me
    and contact sentences, and any phone number, email or web address left inside a line that
    is otherwise kept.

    A line is never dropped only because it has a number in it: a phone number goes whole
    with its line only when the line also reads as a contact request (`is_contact_line`)."""
    verdicts, kept = _verdicts(lines)
    joined = [verdicts[i].text or "" for i in kept]
    while joined and not joined[-1]:
        joined.pop()
    return "\n".join(joined)


# --- Stored texts -----------------------------------------------------------------------------

_WORD = re.compile(r"\S+")
_TRAILING_MARKS = re.compile(r"[,.;:!?]+$")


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


def _glued_breaks(line: str) -> set[int]:
    """Where a sentence ends with no blank before the next one ("kada.Kaina"): a token ends
    there, so a cut sentence is a run of whole tokens."""
    spans = _sentence_spans(line)
    return {end for (_, end), (start, _) in zip(spans, spans[1:], strict=False) if end == start}


def _tokens(text: str) -> list[_Token]:
    tokens: list[_Token] = []
    offset = 0
    for number, line in enumerate(text.split("\n")):
        glued = _glued_breaks(line)
        for match in _WORD.finditer(line):
            inside = sorted(p for p in glued if match.start() < p < match.end())
            bounds = [match.start(), *inside, match.end()]
            for word_start, word_end in zip(bounds, bounds[1:], strict=False):
                start, end = offset + word_start, offset + word_end
                marks = _TRAILING_MARKS.search(text[start:end])
                cut = end - len(marks.group()) if marks and marks.start() > 0 else end
                # each trailing mark a token of its own: ",." where a number went loses only ","
                for a, b in ((start, cut), *((i, i + 1) for i in range(cut, end))):
                    if a < b:
                        key = unicodedata.normalize("NFKC", text[a:b]).casefold()
                        tokens.append(_Token(a, b, key, number))
        offset += len(line) + 1
    return tokens


def _units(text: str, tokens: list[_Token]) -> list[list[_Token]]:
    """What the filter judges one at a time: the lines of the text; for a text with no line
    breaks (a spider joined its lines with spaces), its sentences (`_sentence_spans`) and the
    separator rules between them, which stand in for the lines it had."""
    if "\n" not in text.strip():
        units: list[list[_Token]] = []
        spans = iter(_sentence_spans(text))
        span_end = -1
        for token in tokens:
            if token.start >= span_end:
                span_end = next((end for _, end in spans if end > token.start), len(text))
                units.append([])
            if SEPARATOR_LINE.match(text[token.start : token.end]):
                units.extend([[token], []])
                continue
            units[-1].append(token)
        return [unit for unit in units if unit]
    by_line: dict[int, list[_Token]] = {}
    for token in tokens:
        by_line.setdefault(token.line, []).append(token)
    return [by_line.get(number, []) for number in range(text.count("\n") + 1)]


def _context_piece(unit: Sequence[_Token], first: int, last: int) -> _Piece:
    """unit[first..last] as a piece, with the token next to it to look it up by."""
    tokens = tuple(unit[first : last + 1])
    if first > 0:
        return _Piece(tokens, before=(unit[first - 1],))
    if last + 1 < len(unit):
        return _Piece(tokens, after=(unit[last + 1],))
    return _Piece(tokens)


def _inline_pieces(text: str, unit: Sequence[_Token]) -> list[_Piece]:
    """The runs of tokens of a kept sentence that are a web address, a phone number or e-mail
    with its cue (`_contact_spans`), a name with its job title, the cue the scrub left at the
    end of a contact sentence kept for its fact, or, on one that says who sells, the contact's
    leftover at its end (CONTACT_TAIL); and the marks a removed number left (",," and ",."),
    as `_tidy_gaps` reads them on the page."""
    start, end = unit[0].start, unit[-1].end
    piece = text[start:end]
    covered: set[int] = set()
    spans = [m.span() for pattern in (WEB_ADDRESS, NAME_WITH_ROLE) for m in pattern.finditer(piece)]
    spans.extend(_contact_spans(piece))
    for tail_pattern, applies in (
        (SCRUBBED_CONTACT_END, True),
        (CONTACT_TAIL, _says_who_sells(piece)),
    ):
        tail = tail_pattern.search(piece) if applies else None
        if tail:
            a, b = tail.span()
            if re.fullmatch(r"[\s,;:/–-]*[.!]", piece[a:b]):
                b -= 1  # only marks: ",." is a full stop, as the page reads it (`_tidy_gaps`)
            spans.append((a, b))
    for a, b in spans:
        covered.update(range(start + a, start + b))
    for index, token in enumerate(unit):
        if token.key not in ",;:":
            continue
        after = unit[index + 1] if index + 1 < len(unit) else None
        then = unit[index + 2] if index + 2 < len(unit) else None
        before = unit[index - 1] if index else None
        # a single closing mark ("savininkas,."), not a separator of dots ("įrengtas;......")
        closes = after and after.start == token.end and after.key in ".!?"
        if closes and then and then.start == after.end and then.key == ".":
            closes = False
        if closes or (before and before.end == token.start and before.key in ",;:"):
            covered.update(range(token.start, token.end))
    runs: list[list[int]] = []
    for index, token in enumerate(unit):
        chars = range(token.start, token.end)
        alnum = [i for i in chars if text[i].isalnum()]
        if all(i in covered for i in (alnum or chars)):
            if runs and runs[-1][-1] == index - 1:
                runs[-1].append(index)
            else:
                runs.append([index])
    return [_context_piece(unit, run[0], run[-1]) for run in runs]


def _within(unit: Sequence[_Token], origin: int, span: tuple[int, int]) -> list[int]:
    """The indexes of the tokens of `unit` inside `span` of the unit's text (at `origin`)."""
    return [
        i for i, t in enumerate(unit) if origin + span[0] <= t.start and t.end <= origin + span[1]
    ]


def _cut_pieces(text: str) -> list[_Piece]:
    """Everything in a stored text that the filter cuts, as pieces: whole lines (or sentences
    of a text with no line breaks), the call-me and contact sentences of a line it keeps, and
    what `_without_inline_contacts` takes out of a kept line or sentence."""
    tokens = _tokens(text)
    units = _units(text, tokens)
    lines = [text[unit[0].start : unit[-1].end] if unit else "" for unit in units]
    verdicts, _ = _verdicts(lines, scrubbed=True, sentences="\n" not in text.strip())
    pieces: list[_Piece] = []
    for unit, verdict in zip(units, verdicts, strict=True):
        if not unit:
            continue
        if verdict.text is None:
            pieces.append(_Piece(tuple(unit)))
            continue
        origin = unit[0].start
        for span in verdict.cut:
            inside = _within(unit, origin, span)
            if inside:
                pieces.append(_context_piece(unit, inside[0], inside[-1]))
        for span in verdict.kept:
            inside = _within(unit, origin, span)
            if inside:
                pieces.extend(_inline_pieces(text, unit[inside[0] : inside[-1] + 1]))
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


# --- RETIRED: the whole-line call-me rule (store._changes, until SIGNATURE_ROLLOUT_QUIET_UNTIL) ---
#
# Until 28 Nov 2026 a call-me word anywhere in a line cut the whole line. On real pages a line
# can be a paragraph, so that rule took facts with it (a 233-word paragraph that opened with
# "SKAMBINKIT, ..."; "reikia kreiptis į savivaldybę"), from the stored texts too
# (`scrub_descriptions` ran on them that day). Today's filter judges the sentence
# (`_cuts_call_me`), so the next sighting of such an ad brings text back. This copy of the old
# rule is kept for one comparison only, the one that says that is the parser's change and not
# the seller's (`without_retired_cuts`, `restores_whole_units`). It goes, with its one caller
# in `store._changes`, once SIGNATURE_ROLLOUT_QUIET_UNTIL has passed: by then every active ad
# has been scanned again. Never use it to cut anything.

# Its label and job-title words as they were on 28 Nov, frozen: later additions to LABEL_LINE
# and ROLE_LINE are today's filter, not what the retired rule cut.
_RETIRED_LABEL = (
    r"^\W*(?:el\.?\s*(?:p\b|pašt)|e-?mail|mob\b|tel\b|telefonas|telefono\s+nr|kontakt\w*"
    r"|www\.|https?://)"
)
_RETIRED_ROLE_LINE = re.compile(
    r"ekspert|broker|konsultant|vadybinink|savininkė|savininkas|agent(?!ūr)|direktor|licencij",
    re.IGNORECASE,
)
RETIRED_CONTACT_LINE = re.compile(f"{_RETIRED_LABEL}|{CALL_ME.pattern}", re.IGNORECASE)


def _retired_whole_line_cuts(lines: Sequence[str]) -> list[bool]:
    """For each line of a stored text, whether the retired rule cut it whole: a contact label,
    a call-me word anywhere in it, a separator, a contact (number gone to the scrub) that does
    not say who sells, or a short job title with the name above it."""
    cut: list[bool] = []
    last_kept: int | None = None
    for raw in lines:
        line = raw.strip()
        if not line:
            cut.append(False)
            last_kept = None  # a blank line parts a name from the title under it
            continue
        contact = is_contact_line(line) or _is_scrubbed_contact(line)
        if (
            RETIRED_CONTACT_LINE.search(line)
            or SEPARATOR_LINE.match(line)
            or (contact and not _says_who_sells(line))
        ):
            cut.append(True)
            continue
        if (
            _RETIRED_ROLE_LINE.search(line)
            and len(line) < ROLE_LINE_MAX_CHARS
            and not WHO_SELLS.search(line)
        ):
            if last_kept is not None and NAME_LINE.match(lines[last_kept].strip()):
                cut[last_kept] = True
            cut.append(True)
            last_kept = None
            continue
        cut.append(False)
        last_kept = len(cut) - 1
    return cut


def _unit_texts(text: str) -> list[str]:
    """The units of a text (lines; sentences of a text with no line breaks), as text."""
    units = _units(text, _tokens(text))
    return [text[unit[0].start : unit[-1].end] if unit else "" for unit in units]


def back_from_retired_rule(
    old: str,
    incoming: str,
    *,
    stored: str,
    max_run_words: int,
    max_share: float,
    call_me_sentences: bool = True,
    whole_lines: bool = True,
) -> bool:
    """Whether `incoming` is `old` (the stored text, or it less what today's filter cuts) with
    what the retired rule cut put back, words only. Every run of words `incoming` adds must be
    (each kind only when its flag is on; the store gives each its own date):

    - `call_me_sentences`: inside a unit of `incoming` the retired rule cuts whole, holding
      the call-me word it cut that unit for: a call-me sentence today's filter keeps as a fact
      ("..., susisiekite, aptarsime galimybes!" after the plots on offer). Words added
      elsewhere in such a unit, without one, are the seller's. The stored text is then what
      that rule made of the sighting; beside it `old` may lack a few short runs (at most
      `max_run_words` each, `max_share` of its words together), what the stored reading of a
      text joined with spaces keeps of a signature; or
    - `whole_lines`: whole lines of a text with line breaks, when `stored` holds no line with a
      call-me word left in it (the retired rule cut every one, so it could have written this
      text), and then nothing may be missing: a line the retired rule cut whole that comes
      back less the call-me sentence today's filter cuts (the paragraph after "SKAMBINKIT,
      DERĖKIMĖS, ...").

    A line the seller added has the second shape too: the two texts cannot tell them apart. So
    the store asks for it only until SIGNATURE_RETIRED_LINES_QUIET_UNTIL, a short date
    (store._retired_rule_quiet). A sentence added to a text with no line breaks is never
    taken for it."""
    old_words = _word_keys(old or "")
    incoming = incoming or ""
    units = _unit_texts(incoming)
    retired = _retired_whole_line_cuts(units)
    new_words: list[str] = []
    unit_of: list[int] = []
    for number, unit in enumerate(units):
        keys = _word_keys(unit)
        new_words.extend(keys)
        unit_of.extend([number] * len(keys))
    runs: list[range] = []
    gone: set[int] = set()
    matcher = SequenceMatcher(None, old_words, new_words, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if i2 - i1 > max_run_words:
            return False
        gone.update(range(i1, i2))
        if j2 > j1:
            runs.append(range(j1, j2))
    deleted = len(gone)
    if not runs:
        return False  # nothing came back: the rules for deletions decide
    added = {j for run in runs for j in run}
    has_lines = "\n" in incoming.strip()
    written = not any(CALL_ME.search(unit) for unit in _unit_texts(stored or ""))
    whole = {
        u for u in range(len(units)) if all(j in added for j, n in enumerate(unit_of) if n == u)
    }
    by_whole_line = False
    for run in runs:
        # the call-me sentence the retired rule cut its unit for, and today's filter keeps
        if (
            call_me_sentences
            and all(retired[unit_of[j]] for j in run)
            and any(CALL_ME.search(new_words[j]) for j in run)
        ):
            continue
        if not (whole_lines and has_lines and written and all(unit_of[j] in whole for j in run)):
            return False
        by_whole_line = True
    if by_whole_line and deleted and not _only_lone_names(old or "", gone):
        return False
    return deleted <= max_share * len(old_words)


def _only_lone_names(text: str, gone: set[int]) -> bool:
    """Whether the words of `text` at the indexes in `gone` are whole lines, each a lone name
    (`_is_lone_name`): what today's filter now cuts beside a job title or a contact, never a
    seller's fact, so it may go while whole lines come back."""
    unit_of: list[int] = []
    units = _unit_texts(text)
    for number, unit in enumerate(units):
        unit_of.extend([number] * len(_word_keys(unit)))
    touched = {unit_of[i] for i in gone}
    return all(
        _is_lone_name(units[u]) and all(i in gone for i, n in enumerate(unit_of) if n == u)
        for u in touched
    )
