__review_status__ = "unreviewed"
__generated_by__ = "claude-code/claude-opus-5-5"
__generated_at__ = "2026-12-02"

import csv
import datetime as dt
import io
import json
import logging
import re
import subprocess
import threading
from http import HTTPStatus
from pathlib import Path
from urllib.parse import quote

import pypdfium2
import scrapy
from nutcracker import pdf_text
from nutcracker.exceptions import ConversionError
from scrapy.utils.defer import maybe_deferred_to_future
from scrapy.utils.project import data_path
from twisted.internet.threads import deferToThread

from generic_scrapy.base_spiders.base_spider import BaseSpider
from generic_scrapy.poland.common import (
    NOTICE_RE,
    POLISH_MONTHS,
    FetchMixin,
    parse_notices,
    polish_date,
    write_bytes,
)
from generic_scrapy.poland.ezamowienia import EZamowieniaMixin, bzp_notice_hit
from generic_scrapy.poland.notices import NOTICE_COLUMNS, notice_fields, notice_path
from generic_scrapy.poland.ted import TEDMixin

logger = logging.getLogger(__name__)

# PDFium isn't thread-safe.
PDFIUM_LOCK = threading.Lock()

# A text layer that is shorter than this, or in which fewer letters than this ratio have diacritics, is unusable.
# Some PDFs' fonts lack a Unicode map for Polish letters, so every word containing one is dropped.
MIN_TEXT_LENGTH = 200
MIN_DIACRITIC_RATIO = 0.025
OCR_DPI = 200

CONTROL_ID_RE = re.compile(r"(?<![A-Za-z])W?(KUD|KND|KU)[\s_\-]*(\d+)(?:[\s_\-]*(20\d\d|\d\d)(?!\d))?", re.IGNORECASE)

OBJECTIONS_RE = re.compile(
    r"zastrze[zż]e|ostateczn\w* (?:rozpatrz|rozstrzygn|wynik)|odniesieni\w* si[eę] do|odp\w* na zastrz", re.IGNORECASE
)
RESULT_RE = re.compile(r"info\w* o wyniku|protok[oó][lł] kontroli", re.IGNORECASE)
# Matched against the title and filename (with underscores as spaces), then the opening of the text. Order matters.
TITLE_KINDS = (
    ("not_controlled", re.compile(r"nie podlega kontroli", re.IGNORECASE)),
    ("kio_resolution", re.compile(r"uchwał|\bKIO\b", re.IGNORECASE)),
    ("recommendations_confirmation", re.compile(r"potwierdzeni", re.IGNORECASE)),
    ("correction", re.compile(r"sprostowani", re.IGNORECASE)),
    ("annex", re.compile(r"\bza[lł](?:\b|[aą]cznik)|subsydi", re.IGNORECASE)),
    ("objections_ruling", OBJECTIONS_RE),
    ("result", RESULT_RE),
)
TEXT_KINDS = (
    # A result's heading. It can follow a cover letter that mentions objections.
    ("result", re.compile(r"Informacja o wyniku kontroli (?:uprzedniej|doraźnej)")),
    ("recommendations_confirmation", re.compile(r"potwierdz\w* wykonani\w* zalece", re.IGNORECASE)),
    ("correction", re.compile(r"sprostowani", re.IGNORECASE)),
    ("annex", re.compile(r"^.{0,100}\bZałącznik nr|art\. 617e|subsydi", re.IGNORECASE)),
    ("objections_ruling", OBJECTIONS_RE),
    ("result", RESULT_RE),
    ("result", re.compile(r"stwierdz\w* narusze|Przedmiot zamówienia", re.IGNORECASE)),
)

# Header fields, matched against the first 8000 characters of the whitespace-normalised text.
FIELDS = {
    # The label can lack its colon, or follow the buyer's name.
    "authority": (
        r"(?:Zamawiaj\w+:|przedmiotem kontroli:\s*+(?:Zamawiaj\w++:?+)?+)\s*+((?:(?!Zamawiaj\w+:).)+?)"
        r"\s+(?:ul\.|al\.|Al\.|Aleje|Rodzaj|pl\.|Pl\.|\S+ \d+\S*,? \d{2}\s*-\s*\d{3}|\d{2}-\d{3})"
    ),
    # "budowalne" is a common typo. The label can be letter-spaced.
    "contract_type": r"Rodza ?j zamówienia:\s*((?i:dostaw\w*|usług\w*|robot\w* bud\w*))",
    "subject": r"Przedmiot zamówienia:\s*(.+?)\s+(?:Tryb|Rodzaj procedury|Data wszcz|Wszczęci)",
    "procedure_type": (
        r"Tryb (?:postępowania|udzielenia zamówienia):\s*(.+?)\s+(?:\d\s+)?(?:Data|Dat |Numer|Wartość|telefon)"
    ),
    # The label can be split around its value by the layout. The month can be a word.
    "procedure_start": (
        rf"(?:Dat\w* wszczęcia|Wszczęci\w*)\s*(?:postępowania:\s*)?"
        rf"(\d{{1,2}}[.\s]\d{{1,2}}[.\s]\d{{4}}|\d{{1,2}} (?:{'|'.join(POLISH_MONTHS)}) \d{{4}})"
    ),
    # The label can be "Numer ogłoszenia o zamiarze zawarcia umowy", or split around its value by the layout. A page
    # number can precede the letterhead.
    "notice": (
        r"Numer\w* ogłosze\w*(?: o (?:zamówieniu|zamiarze[^:]{0,30}))?:\s*(.+?)"
        r"\s+(?:\d\s+)?(?:Wartość|Środki|telefon|Szacunkowa|Tryb)"
        r"|Numer\w* ogłosze\w*(?: o)? (brak|.{0,60}?\d) (?:o )?(?:zamówieniu|zamiarze zawarcia umowy):"
    ),
    # Words can precede the figure, as in "zamówienie udzielane jako część zamówienia o wartości 57 427 406,96 zł".
    "value": r"Wartość zamówienia:[^\d:]{0,80}?(\d[\d\s.,]* ?(?:zł|PLN))",
    "result_date": r"Warszawa,\s*(?:dnia\s*)?(\d{1,2}[.\s]\w+[.\s]\d{4})",
}
FIELDS = {key: re.compile(pattern) for key, pattern in FIELDS.items()}
# A label that can follow a field's label, in a header table read column by column (all labels, then all values).
LABEL_RE = re.compile(r"(?:Rodzaj|Przedmiot|Tryb|Data|Dat |Numer|Wartość|Środki|Zamawiaj|Wszczęcie)[^:]{0,40}:")
# The label can lack its colon after the section's heading.
HEADER_RE = re.compile(r"(?:Zamawiaj\w+:\s*|przedmiotem kontroli:\s*Zamawiaj\w+\s+)(?!Rodzaj|Przedmiot|Tryb|Data)\S")
COLUMN_LABELS = (
    r"(?:Rodzaj zamówienia|Rodzaj procedury|Przedmiot zamówienia|Tryb (?:postępowania|udzielenia zamówienia)"
    r"|Data wszczęcia postępowania|Numer\w* ogłosze\w*(?: o (?:zamówieniu|zamiarze zawarcia umowy))?"
    r"|Wartość zamówienia|Środki UE):"
)
# A stray quote can precede the labels.
COLUMNS_RE = re.compile(
    rf"Zamawiaj\w+:?\s*[\"„”]?\s*((?:{COLUMN_LABELS}\s*)+)(.*?)\s*(?:telefon|Adres e-mail|2\.\s*Informacja|$)"
)
# A notice number split by its wrapping label, like "00773442- zamówieniu: 2023".
SPLIT_NOTICE_RE = re.compile(r"\b(\d{5,8}\s*[-\u2013])\s*(\w+:)\s*(20\d\d)\b")
# A buyer's name runs to its address: a street prefix, or a street, number and postcode.
STREET_RE = re.compile(r"(.+?)\s+(?:ul\.|al\.|Al\.|pl\.|Pl\.|PI\.|\S+ \d+\S*,? \d{2}\s*-\s*\d{3})")
POSTCODE_RE = re.compile(r"\d{2}\s*-\s*\d{3}")
CONTRACT_TYPE_RE = re.compile(r"\b(dostaw\w*|usług\w*|robot\w* bud\w*)", re.IGNORECASE)
SECTOR_RE = re.compile(r"^\W*z\w*ówienie (?:klasyczne|sektorowe)\W*", re.IGNORECASE)
NOTICE_NONE_RE = re.compile(r"\bbrak\b")
DATE_RE = re.compile(r"\d{1,2}[.\s]\d{1,2}[.\s]\d{4}")
VALUE_RE = re.compile(r"\d[\d\s.,]*\d\s*zł")
PROCEDURE_RE = re.compile(
    r"\b(?:przetarg \w+|tryb \w+|zamówienie z wolnej ręki|negocjacje \w+|dialog konkurencyjny|partnerstwo innowacyjne"
    r"|licytacja elektroniczna|zapytanie o cenę|brak stosowania)",
    re.IGNORECASE,
)
HEADER_OCR_DPI = 300
# The most a character's left edge can differ from the previous one's, in points, for it to be drawn over it.
OVERPRINT_TOLERANCE = 0.5
HEADER_OCR_PAGES = 4

# Section 2 of a result. Notice numbers are read from the header before it.
# Usually "2. Informacja o stwierdzeniu naruszeń lub ich braku". OCR can drop the number.
SECTION_2_RE = re.compile(r"(?:\d\.\s*)?Informacja o stwierdz(?:eniu|onych) narusze")
# The end of the header, in which notice numbers are searched. Older layouts lack it.
HEADER_END_RE = re.compile(r"2\.\s*Informacja o stwierdzeniu")
# An amount, like "1.622.017.349,55 zł" or "47 644 844, 47 euro". Notice numbers can precede it.
# An amount with decimals can lack thousands separators, like "50555691,54 zł", unless it follows digits and a space
# (a separator lost by OCR, like "432 751246,40 zł").
AMOUNT_RE = re.compile(
    r"(?<![\d.,])((?:\d{1,5}(?:([ .])\d{3}(?:\2\d{3})*)?|(?<!\d\s)\d{6,12}(?=,\s?\d{2}))(,\s?\d{2})?)(?![\d,])"
    r"\s*(zł|PLN|euro|EUR)?"
)
# The most characters between an amount in złoty and its equivalent in euro, like " (tj. ".
MAX_EURO_GAP = 60
VALUE_LABEL_RE = re.compile(r"Warto\w* zamówienia")
# Separates the labels of consecutive figures, like "…) - całkowita wartość zamówienia, w tym: - część 1: …".
DASHES = {"-", "\u2013", "\u2212"}
LABEL_SEPARATOR_RE = re.compile(r";|:|\s[-\u2013\u2212➢]\s|\bw tym\b|Środki UE|Rodzaj procedury")
# UZP's letterhead, which can fall within the header.
LETTERHEAD_RE = re.compile(
    r"telefon: [\d ]+|Adres e-mail: \S+|Strona www: \S+|Urząd Zamówień Publicznych,?|ul\. Postępu 17A,?"
    r"|(?:02-676 Warszawa|www\.uzp\.gov\.pl),?(?: \d(?= \D))?"
)
# Labels of the value of the whole contract or project, of which the controlled procedure can be a part.
WHOLE_VALUE_RE = re.compile(r"całk|całe|całość|łączn\w* wartoś|zamówienia o (?:łącznej )?wartości", re.IGNORECASE)
CONTROLLED_VALUE_RE = re.compile(
    r"kontrolowan|objęt\w* kontrol|przedmio\w* kontrol|przedmiotow\w* zamówieni|aktualnie udzielan", re.IGNORECASE
)
# "barak" is a typo in KU/96/25.
NO_BREACH_RE = re.compile(r"ba?rak\w* (?:stwierdzonych )?narusze|nie stwierdz\w* narusze", re.IGNORECASE)
BREACH_RE = re.compile(r"narusz", re.IGNORECASE)

BREACH_OPEN_RE = re.compile(
    # "stwierdza: PREZES URZĘDU ZAMÓWIEŃ PUBLICZNYCH 2 1. naruszenie" spans a page break.
    r"stwierdz(?:a|ił|ono)\W{0,3}(?:\S+\s+){0,6}?naruszeni|informuje o (?:stwierdzon|wykazan)\w* naruszeni"
    r"|informuje o stwierdzeniu\b(?! naruszeń lub)|stwierdzenia naruszeni",
    re.IGNORECASE,
)
BREACH_CLOSE_RE = re.compile(
    r"UZASADNIENIE|Uzasadnienie|Pismem z dnia|Zamawiający wniósł|W zastrzeżeniach|Odnosząc się|POUCZENIE"
)
BREACH_MAX_LENGTH = 4000
# An article or paragraph can have a letter, like "art. 5b" or "ust. 4a" (2004 Act). A range can have spaces around
# its dash.
# A letter followed by a number is "i" (and), as in "ust. 1i 2".
RANGE = r"\d+(?:[a-z](?!\s*\d))?(?:\s*[\-\u2013]\s*\d+)?"
CITE_RE = re.compile(
    rf"art\.\s*(\d+(?:[a-z](?![a-ząćęłńóśźż]))?)"
    rf"((?:\s*(?:ust\.|pkt|lit\.)\s*(?:{RANGE}|\w+)(?:\s*(?:i|oraz|,)\s*(?:ust\.\s*)?{RANGE})*)*)",
    re.IGNORECASE,
)
# A citation preceded by one of these describes the breach rather than being the breached article.
REFERENCE_RE = re.compile(
    r"(mowa w|określon\w* w|zgodnie z|na podstawie|wymienion\w* w|wskazan\w* w)\s*$", re.IGNORECASE
)
# Art. 596-620 are the control provisions themselves.
CONTROL_ARTICLES = range(596, 621)
# Any act other than the Public Procurement Acts of 2019 and 2004 (whose year can be left out), after its article's
# paragraphs ("§ 1 i 2").
OTHER_STATUTE_RE = re.compile(
    r"\s*(?:§\s*\d+(?:\s*(?:i|oraz|,)\s*\d+)*\s*)?(?:ustawy z dnia (?!11 września|29 stycznia)|ustawy Znk"
    r"|ustawy o (?:szczególnych|zwalczaniu)|u\.?\s?z\.?\s?n\.?\s?k|rozporządzenia|Kodeksu|k\.?\s?c\b)",
    re.IGNORECASE,
)
UST_RE = re.compile(rf"ust\.\s*({RANGE}(?:\s*(?:i|oraz|,)\s*(?:ust\.\s*)?{RANGE})*)")
PKT_RE = re.compile(r"pkt\s*(\d+)")
LAW_2004_RE = re.compile(r"29 stycznia 2004|Pzp\s*2004|ustawy z 2004")

# Columns of oecd-poland's uzp_manifest.csv, with this spider's additions marked.
CONTROL_COLUMNS = [
    "control_id",
    "kind",
    "year",
    "outcome",
    "authority",
    "contract_type",
    "subject",
    "procedure_type",
    "procedure_start",
    "notice",
    "notice_ids",
    "value",
    # Additions: the value's figures.
    "value_pln",
    "value_eur",
    "whole_value_pln",
    "whole_value_eur",
    "whole_value_label",
    "value_figures",
    # uzp_manifest.csv's again.
    "result_date",
    "files",
    "urls",
    # Additions.
    "file_kinds",
    "law",
    "breached_articles",
    "breach_statement",
    # Additions: the notice's values, from TED or e-Zamówienia (see notice_fields()).
    *NOTICE_COLUMNS,
]
VALUE_FIELDS = {
    "value_pln": None,
    "value_eur": None,
    "whole_value_pln": None,
    "whole_value_eur": None,
    "whole_value_label": None,
    "value_figures": [],
}
EMPTY_FIELDS = {
    **dict.fromkeys(FIELDS),
    "notice_ids": [],
    "outcome": None,
    "breach_statement": None,
    "breached_articles": [],
    "law": None,
    **VALUE_FIELDS,
}


def flatten(text):
    return " ".join(text.replace("\u200b", "").split())


def control_ids(title, year):
    """Return the normalised control IDs in a file title, like ``KU_12_25``. Use ``year`` if the title omits it."""
    matches = list(CONTROL_ID_RE.finditer(title))
    # "uchwała KIO_KU_10_26_dot_KUD_1_26" is a KIO resolution about KUD_1_26.
    between = title[matches[0].end() : matches[1].start()] if len(matches) > 1 else ""
    if re.search(r"(?<![a-z])dot(?![a-z])", between, re.IGNORECASE):
        matches = matches[1:]
    ids = []
    for match in matches:
        number = str(int(match[2]))
        yy = match[3][-2:] if match[3] else str(year)[-2:]
        ids.append(f"{match[1].upper()}_{number}_{yy}")
    return list(dict.fromkeys(ids))


def file_kind(title, filename, flat):
    for haystack, kinds in ((f"{title} {filename}".replace("_", " "), TITLE_KINDS), (flat[:1500], TEXT_KINDS)):
        for kind, pattern in kinds:
            if pattern.search(haystack):
                return kind
    return "other"


def usable(text):
    letters = len(re.findall(r"[^\W\d_]", text))
    diacritics = len(re.findall(r"[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]", text))
    return len(flatten(text)) >= MIN_TEXT_LENGTH and diacritics >= MIN_DIACRITIC_RATIO * letters


def outcome(flat):
    breach = BREACH_OPEN_RE.search(flat)
    if match := SECTION_2_RE.search(flat):
        section = flat[match.end() : match.end() + 1500]
        if NO_BREACH_RE.search(section):
            return "no_breach"
        if BREACH_RE.search(section) or breach:
            return "breach"
        return None
    # An objections ruling can quote the authority's claim of "brak naruszenia" after restating the breach.
    head = flat[:6000]
    no_breach = NO_BREACH_RE.search(head)
    if no_breach and (not breach or no_breach.start() < breach.start()):
        return "no_breach"
    if breach or BREACH_RE.search(head):
        return "breach"
    return None


def expand(numbers):
    out = []
    for raw in re.split(r"\s*(?:i|oraz|,)\s*", numbers):
        part = raw.replace("ust.", "").strip()
        if match := re.match(r"(\d+)\s*[\-\u2013]\s*(\d+)$", part):
            out.extend(str(i) for i in range(int(match[1]), int(match[2]) + 1))
        elif re.match(r"\d+[a-z]?$", part):
            out.append(part)
    return out


def breach_statement(flat):
    if not (match := BREACH_OPEN_RE.search(flat)):
        return None
    end = BREACH_CLOSE_RE.search(flat, match.end())
    return flat[match.start() : min(end.start() if end else len(flat), match.end() + BREACH_MAX_LENGTH)].strip()


def breached_articles(statement):
    """Return the Pzp articles cited in a breach statement, like ``art. 99 ust. 4``."""
    articles = []
    for match in CITE_RE.finditer(statement):
        if REFERENCE_RE.search(statement[max(0, match.start() - 40) : match.start()]):
            continue
        article = match[1]
        if int(re.sub(r"\D", "", article)) in CONTROL_ARTICLES or OTHER_STATUTE_RE.match(statement, match.end()):
            continue
        tail = match[2] or ""
        ust = UST_RE.search(tail)
        pkt = PKT_RE.search(tail)
        for u in expand(ust[1]) if ust else [""]:
            citation = f"art. {article}"
            if u:
                citation += f" ust. {u}"
            if pkt:
                citation += f" pkt {pkt[1]}"
            articles.append(citation)
    return list(dict.fromkeys(articles))


def amount(text):
    return f"{float(re.sub(r'[ .]', '', text).replace(',', '.')):.2f}"


def value_figures(text):
    """Return the amounts in a header's text, with their ``label``, ``pln`` and ``eur``."""
    text = LETTERHEAD_RE.sub("", text)
    # An amount without decimals needs a currency, so as not to be a year or a number.
    amounts = [match for match in AMOUNT_RE.finditer(text) if match[3] or match[4]]
    figures = []
    i = 0
    while i < len(amounts):
        current = amounts[i]
        following = amounts[i + 1] if i + 1 < len(amounts) else None
        if current[4] in {"euro", "EUR"}:
            figure = {"start": current.start(), "end": current.end(), "pln": None, "eur": amount(current[1])}
        elif following and following[4] in {"euro", "EUR"} and following.start() - current.end() <= MAX_EURO_GAP:
            figure = {"start": current.start(), "end": following.end(), "pln": amount(current[1])}
            figure["eur"] = amount(following[1])
            i += 1
        elif current[4]:
            figure = {"start": current.start(), "end": current.end(), "pln": amount(current[1]), "eur": None}
        else:
            # A percentage or other number, without a currency.
            i += 1
            continue
        figures.append(figure)
        i += 1

    # The text between two figures can open with the first's label after a dash, like "… euro) - łączna wartość
    # projektu;", and end with the second's, like "w tym: - część 1:". A label that ends with ":" or with a dash just
    # before the second figure, like "- prawo opcji - 20 635 890 zł", is the second's.
    ends = [0] + [figure["end"] for figure in figures]
    starts = [figure["start"] for figure in figures] + [len(text)]
    gaps = [text[a:b].lstrip(" ),.") for a, b in zip(ends, starts, strict=True)]
    segments = [[part for part in LABEL_SEPARATOR_RE.split(gap) if part.strip(" ,.()")] for gap in gaps]
    trailing = [False]
    for j, gap in enumerate(gaps[1:], 1):
        separator = LABEL_SEPARATOR_RE.search(gap, 1)
        trailing.append(
            gap[:1] in DASHES
            and bool(segments[j])
            and (
                separator[0] != ":" and (separator[0].strip() not in DASHES or bool(gap[separator.end() :].strip()))
                if separator
                else j == len(figures) or gap.rstrip().endswith(",")
            )
        )
    for j, figure in enumerate(figures):
        if trailing[j + 1]:
            # A label after its figure can run into the next text, so keep its start.
            label = " ".join(segments[j + 1][0].strip(" ,.()-\u2013\u2212").split())[:150]
        elif len(segments[j]) > trailing[j]:
            label = " ".join(segments[j][-1].strip(" ,.()-\u2013\u2212").split())[-150:]
        else:
            label = ""
        figure["label"] = label
    return [{key: figure[key] for key in ("label", "pln", "eur")} for figure in figures]


def value_fields(header):
    """Return the controlled procedure's value, and the whole contract's or project's value if the header gives it."""
    match = VALUE_LABEL_RE.search(header)
    # In a header laid out in columns, the figures can precede "Wartość zamówienia".
    figures = (match and value_figures(header[match.start() :])) or value_figures(header)
    if not figures:
        return VALUE_FIELDS
    value = next((f for f in figures if CONTROLLED_VALUE_RE.search(f["label"])), figures[0])
    whole = next(
        (f for f in figures if WHOLE_VALUE_RE.search(f["label"]) and not CONTROLLED_VALUE_RE.search(f["label"])), None
    )
    return {
        "value_pln": value["pln"],
        "value_eur": value["eur"],
        "whole_value_pln": whole and whole["pln"],
        "whole_value_eur": whole and whole["eur"],
        "whole_value_label": whole and whole["label"],
        "value_figures": [
            f"{f['label']}: " + " / ".join(f"{v} {c}" for c in ("pln", "eur") if (v := f[c])) for f in figures
        ],
    }


def has_header(text):
    """Return whether the text has the header table with its values, not only its labels."""
    return bool(HEADER_RE.search(flatten(text)))


def columns(head):
    """Return the fields of a header table read column by column: its labels, then their values in the same order."""
    if not (match := COLUMNS_RE.search(head)):
        return {}
    values = re.sub(COLUMN_LABELS, " ", match[2])
    fields = {}
    start = 0
    if street := STREET_RE.match(values):
        fields["authority"] = street[1]
        # The contract type follows the address, which ends with its postcode (a buyer's name can contain "Usług").
        postcode = POSTCODE_RE.search(values, street.end())
        start = postcode.end() if postcode else street.end()
    if not (contract_type := CONTRACT_TYPE_RE.search(values, start)):
        return fields
    fields["contract_type"] = contract_type[1]
    rest = SECTOR_RE.sub("", values[contract_type.end() :])
    # The other values follow the labels' order, which varies, so the subject runs to the first of them.
    procedure, date, notice = PROCEDURE_RE.search(rest), DATE_RE.search(rest), NOTICE_RE.search(rest)
    if ends := [m.start() for m in (procedure, date, notice) if m]:
        fields["subject"] = rest[: min(ends)].strip(" _-—")
    elif "Przedmiot" in match[1] and not re.search(r"Tryb|Data|Numer|Wartość", match[1]):
        # The subject's is the last of the table's labels, so it runs to the table's end.
        fields["subject"] = rest.strip(" _-—")
    if procedure:
        after = [m.start() for m in (date, notice, VALUE_RE.search(rest)) if m and m.start() > procedure.start()]
        fields["procedure_type"] = rest[procedure.start() : min(after) if after else None]
    if date:
        fields["procedure_start"] = date[0]
    # The notice's value is its numbers, or "brak" (none). Its label would otherwise match the first value.
    if "Numer" in match[1]:
        if numbers := list(NOTICE_RE.finditer(rest)):
            fields["notice"] = rest[numbers[0].start() : numbers[-1].end()]
        elif none := NOTICE_NONE_RE.search(rest):
            fields["notice"] = none[0]
    # The value follows the date and the notice numbers, whose digits would otherwise run into it.
    cut = max([0, *([date.end()] if date else []), *(m.end() for m in NOTICE_RE.finditer(rest))])
    if value := VALUE_RE.search(rest, cut):
        fields["value"] = value[0]
    return fields


def header_fields(head):
    """Return the header table's fields, read in either order. Missing fields are ``None``."""
    head = SPLIT_NOTICE_RE.sub(r"\1\3 \2", head)
    fields = {
        key: " ".join(value.split())[:300] or None
        for key, value in columns(head).items()
        if not LABEL_RE.match(value.strip())
    }
    end = len(header_end(head))
    for key, pattern in FIELDS.items():
        if not fields.get(key):
            # In a header read column by column, the first match can be the next label. Later matches past the header
            # are in the body.
            matches = [m for i, m in enumerate(pattern.finditer(head)) if not i or m.start() < end]
            # A pattern with alternatives captures the value in the matching one's group.
            match = next((m for m in matches if not LABEL_RE.match(m[m.lastindex])), None)
            fields[key] = " ".join(match[match.lastindex].split())[:300] if match else None
    return {key: fields[key] for key in FIELDS}


def header_end(flat):
    match = HEADER_END_RE.search(flat)
    return flat[: match.start()] if match else flat[:4000]


def parse_text(flat, header_flat=None):
    """
    Return the fields parsed from a control result's text. Missing fields are ``None``.

    ``header_flat`` is the text to read the header table from, if not ``flat``.
    """
    header_flat = header_flat or flat
    fields = header_fields(header_flat[:8000])
    if header_flat != flat:
        for key, value in header_fields(flat[:8000]).items():
            fields[key] = fields[key] or value
    # The label and number are often split by OCR or layout, so search the whole header.
    header = header_end(header_flat)
    notices = [
        n for text in (header, header_end(flat)) for n in NOTICE_RE.findall(SPLIT_NOTICE_RE.sub(r"\1\3 \2", text))
    ]
    fields["notice_ids"] = sorted(parse_notices(" ; ".join(notices)))
    # The figures' labels were matched against the crawl's text, so prefer it.
    values = value_fields(header_end(flat))
    fields.update(values if values["value_figures"] else value_fields(header))
    fields["outcome"] = outcome(flat)
    fields["breach_statement"] = statement = breach_statement(flat) if fields["outcome"] != "no_breach" else None
    fields["breached_articles"] = breached_articles(statement) if statement else []
    # The reasoning can cite the 2004 Act in passing, as for an earlier contract.
    cited = f"{header_end(header_flat)} {header_end(flat)} {statement or ''}"
    fields["law"] = "2004" if LAW_2004_RE.search(cited) else "2019"
    return fields


def tesseract(png, lang="pol"):
    result = subprocess.run(  # noqa: S603 # constant arguments
        ["tesseract", "stdin", "stdout", "-l", lang],  # noqa: S607 # on PATH
        input=png,
        capture_output=True,
        check=True,
    )
    return result.stdout.decode()


def render(page, dpi, *, grayscale=False):
    """Return a page's render as PNG."""
    buffer = io.BytesIO()
    page.render(scale=dpi / 72, grayscale=grayscale).to_pil().save(buffer, "PNG")
    return buffer.getvalue()


def ocr(body):
    """Return the text of a scanned PDF, by running tesseract on each page's render."""
    pdf = pypdfium2.PdfDocument(body)
    try:
        return "\n".join(tesseract(render(pdf[i], OCR_DPI)) for i in range(len(pdf)))
    finally:
        pdf.close()


def ocr_header(body):
    """Return the OCR text of a PDF's first pages, up to the one with the header table, in grayscale at higher DPI."""
    pages = []
    pdf = pypdfium2.PdfDocument(body)
    try:
        for i in range(min(len(pdf), HEADER_OCR_PAGES)):
            pages.append(tesseract(render(pdf[i], HEADER_OCR_DPI, grayscale=True)))
            if has_header(pages[-1]):
                break
    finally:
        pdf.close()
    return "\n".join(pages)


def page_lines(page):
    """Return a page's words line by line, top to bottom, each line's words left to right, like a table's rows."""
    textpage = page.get_textpage()
    words, current = [], []

    def flush():
        if current:
            words.append(
                (
                    min(c[1] for c in current),
                    min(c[2] for c in current),
                    max(c[3] for c in current),
                    "".join(c[0] for c in current),
                )
            )
            current.clear()

    try:
        for i in range(textpage.count_chars()):
            char = chr(pypdfium2.raw.FPDFText_GetUnicode(textpage.raw, i))
            if char.isspace() or char in "\x00\x02\ufffe":
                flush()
                continue
            left, bottom, _, top = textpage.get_charbox(i, loose=True)
            # A dash can be drawn over a letter, like "Đ" for "D".
            if char in DASHES and current and abs(left - current[-1][1]) < OVERPRINT_TOLERANCE:
                continue
            current.append((char, left, bottom, top))
        flush()
    finally:
        textpage.close()

    # A word is on a line if its middle is within the line's height. PDF coordinates run upward.
    lines = []
    for left, bottom, top, word in sorted(words, key=lambda w: (-w[2], w[0])):
        middle = (bottom + top) / 2
        if lines and lines[-1][0] <= middle <= lines[-1][1]:
            lines[-1][2].append((left, word))
        else:
            lines.append([bottom, top, [(left, word)]])
    return "".join(" ".join(word for _, word in sorted(line[2])) + "\n" for line in lines)


def cached_ocr(name, body, function):
    """Return ``function(body)``, from a cache that persists across crawls."""
    path = Path(data_path(f"data/{PolandUzpWynikiKontroli.name}/_ocrcache", createdir=True), f"{name}.txt")
    if path.exists():
        return path.read_text(encoding="utf-8")
    logger.info("OCR %s", name)
    text = function(body)
    path.write_text(text, encoding="utf-8")
    return text


def header_count(text):
    """Return the number of header fields read from the text."""
    return sum(value is not None for value in header_fields(flatten(text)[:8000]).values())


def header_text(uuid, body, text, *, ocr):
    """
    Return the text to read a result's header table from: ``text``, else the text layer in reading order, else the OCR.

    Reading order keeps a table's rows together, but splits a label that wraps from its colon. It's preferred if it
    gives more fields, as when the text layer has the values before their labels.
    """
    found = header_count(text) if has_header(text) else -1
    if found == len(FIELDS):
        return text
    try:
        pdf = pypdfium2.PdfDocument(body)
    except pypdfium2.PdfiumError:
        return text if found >= 0 else None
    try:
        ordered = "\n".join(page_lines(pdf[i]) for i in range(len(pdf)))
    finally:
        pdf.close()
    if found >= 0 and (not has_header(ordered) or header_count(ordered) <= found):
        return text
    if has_header(ordered):
        return ordered
    if ocr and has_header(header := cached_ocr(f"{uuid}.header", body, ocr_header)):
        return header
    return None


class PolandUzpWynikiKontroli(TEDMixin, EZamowieniaMixin, FetchMixin, BaseSpider):
    """
    UZP control results (Informacja o wyniku kontroli) from gov.pl/web/uzp, ex-ante 2023 onward, ad-hoc 2021 onward.

    Walks the year pages under the ex-ante and ad-hoc parent pages, downloads every file and extracts its text with
    pypdfium2 (and tesseract, with ``-a ocr=true``). Writes one JSONL row per file and control to ``files.json``, and
    a per-control rollup to ``controls.json`` and ``controls.csv``. Saves the PDFs and texts under ``files/``, and the
    controls' notices under ``ted/`` and ``bzp/``.
    """

    name = "poland_uzp_wyniki_kontroli"

    start_urls_by_kind = {
        "ex-ante": "https://www.gov.pl/web/uzp/kontrole-uprzednie",
        "ad-hoc": "https://www.gov.pl/web/uzp/kontrole-od-2021-roku",
    }

    # BaseSpider
    export_name = "files"

    custom_settings = {
        "CONCURRENT_REQUESTS_PER_DOMAIN": 4,
        "DOWNLOAD_DELAY": 0.25,
        "HTTPCACHE_ENABLED": True,
        "HTTPCACHE_DIR": "data/poland_uzp_wyniki_kontroli/_httpcache",
        "HTTPCACHE_EXPIRATION_SECS": 0,
        "HTTPCACHE_IGNORE_HTTP_CODES": [404, 500, 502, 503],
        "DOWNLOAD_MAXSIZE": 64 * 1024 * 1024,
    }

    def __init__(self, *args, ocr="false", **kwargs):
        super().__init__(*args, **kwargs)
        self.ocr = ocr.lower() in {"true", "1", "yes"}
        self.queued = 0
        self.rows = []
        self.notices = set()

    async def start(self):
        for kind, url in self.start_urls_by_kind.items():
            # The year pages can change, so don't cache the listings.
            yield scrapy.Request(url, callback=self.parse_parent, cb_kwargs={"kind": kind}, meta={"dont_cache": True})

    def parse_parent(self, response, kind):
        for link in response.xpath("//article//div[contains(@class, 'art-prev')]//a"):
            text = " ".join(link.xpath(".//text()").getall())
            if match := re.fullmatch(r"\s*Rok (20\d\d)\s*", text):
                yield response.follow(
                    link,
                    callback=self.parse_year,
                    cb_kwargs={"kind": kind, "year": int(match[1])},
                    meta={"dont_cache": True},
                )

    def parse_year(self, response, kind, year):
        for link in response.xpath("//article//a[contains(@class, 'file-download')]"):
            if self.sample and self.queued >= self.sample:
                return
            self.queued += 1
            url = response.urljoin(link.xpath("./@href").get())
            yield scrapy.Request(
                url,
                callback=self.parse_file,
                cb_kwargs={
                    "kind": kind,
                    "year": year,
                    "title": flatten(link.xpath("./text()").get() or ""),
                    "filename": flatten(link.xpath("./span[@class='extension']/text()").get() or ""),
                    "size": flatten(link.xpath("./span[@class='details']/text()").get() or ""),
                },
            )

    async def parse_file(self, response, kind, year, title, filename, size):
        uuid = response.url.rstrip("/").rsplit("/", 1)[-1]
        # PDFium and tesseract block, so run them outside the reactor.
        text, text_status, header = await maybe_deferred_to_future(
            deferToThread(self.extract_one, uuid, response.body, title, filename)
        )

        flat = flatten(text)
        fields = parse_text(flat, header and flatten(header)) if text_status != "empty" else EMPTY_FIELDS
        await self.save_notices(fields["notice_ids"])

        ids = control_ids(title, year) or control_ids(filename, year)
        if not ids:
            self.logger.warning("No control ID: %s (%s)", title, response.url)
            ids = [None]
        for control_id in ids:
            row = {
                "control_id": control_id,
                "kind": kind,
                "year": year,
                "title": title,
                "filename": filename,
                "url": response.url,
                "size": size,
                "file_kind": file_kind(title, filename, flat),
                "text_status": text_status,
                "path": f"files/{uuid}.pdf",
                **fields,
            }
            self.rows.append(row)
            yield row

    async def save_notices(self, notices):
        """Save each notice's TED XML, or its e-Zamówienia Board/Search hits and HTML, unless saved already."""
        directory = Path(self.settings["FILES_STORE"], self.name, self.crawl_directory)
        for notice in notices:
            if notice in self.notices or not (path := notice_path(directory, notice)) or path.exists():
                continue
            self.notices.add(notice)
            if path.suffix == ".xml":
                xml, error = await self.ted_notice_xml(path.stem, {})
                if xml:
                    write_bytes(path, xml.encode())
                else:
                    self.logger.warning("%s: %s", notice, error or "TED notice XML unavailable")
                continue
            hits = await self.board_search({"NoticeNumber": notice})
            if hits is None:
                self.logger.warning("%s: Board/Search failed", notice)
                continue
            if hit := bzp_notice_hit(hits, notice):
                response = await self.fetch(self.NOTICE_HTML_URL.format(n=quote(hit["noticeNumber"], safe="")))
                if response.status == HTTPStatus.OK:
                    write_bytes(path.with_suffix(".html"), response.body)
            # Written last, as its existence means the notice is saved.
            write_bytes(path, json.dumps(hits, ensure_ascii=False).encode())

    def extract_one(self, *args):
        """Run extract() for one file at a time."""
        with PDFIUM_LOCK:
            return self.extract(*args)

    def extract(self, uuid, body, title, filename):
        """Save the PDF and its text, and return the text, its ``text_status`` and the header table's text."""
        directory = Path(self.settings["FILES_STORE"], self.name, self.crawl_directory, "files")
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{uuid}.pdf").write_bytes(body)

        try:
            text = "\n".join(pdf_text(body))
        except ConversionError:
            self.logger.warning("Not a PDF: %s", uuid)
            text = ""
        text_status = "text"
        if not usable(text):
            text_status = "empty"
            if self.ocr and usable(ocr_text := cached_ocr(uuid, body, ocr)):
                text, text_status = ocr_text, "ocr"
        (directory / f"{uuid}.txt").write_text(text, encoding="utf-8")
        result = file_kind(title, filename, flatten(text)) == "result"
        return text, text_status, header_text(uuid, body, text, ocr=self.ocr and result)

    def closed(self, reason):
        controls = write_controls(Path(self.settings["FILES_STORE"], self.name, self.crawl_directory), self.rows)
        self.logger.info("Wrote %d controls (%s)", len(controls), reason)


def write_controls(directory, rows):
    """Write the per-control rollup of the file rows to ``controls.json`` and ``controls.csv``, and return it."""
    controls = rollup(rows)
    for control in controls:
        control.update(notice_fields(directory, control))
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "controls.json").open("w", encoding="utf-8") as f:
        f.writelines(json.dumps(control, ensure_ascii=False) + "\n" for control in controls)
    with (directory / "controls.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CONTROL_COLUMNS)
        writer.writeheader()
        for control in controls:
            writer.writerow({k: "; ".join(v) if isinstance(v, list) else v for k, v in control.items()})
    return controls


def reparse(directory, *, ocr):
    """Parse a crawl's saved files again, and rewrite its ``files.json``, ``controls.json`` and ``controls.csv``."""
    rows = [json.loads(line) for line in (directory / "files.json").open(encoding="utf-8")]
    parsed = {}
    for row in rows:
        if row["path"] not in parsed:
            pdf = directory / row["path"]
            text = pdf.with_suffix(".txt").read_text(encoding="utf-8")
            if row["text_status"] == "empty":
                parsed[row["path"]] = EMPTY_FIELDS
            else:
                header = header_text(pdf.stem, pdf.read_bytes(), text, ocr=ocr and row["file_kind"] == "result")
                parsed[row["path"]] = parse_text(flatten(text), header and flatten(header))
        row.update(parsed[row["path"]])
    with (directory / "files.json").open("w", encoding="utf-8") as f:
        f.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    return write_controls(directory, rows)


def rollup(rows):
    """Return one row per control. Header fields come from result files first, then the control's other files."""
    groups = {}
    for row in rows:
        if row["control_id"]:
            groups.setdefault(row["control_id"], []).append(row)

    priority = {"result": 0, "not_controlled": 1, "correction": 2, "objections_ruling": 3}
    controls = []
    for control_id, files in sorted(groups.items(), key=lambda item: sort_key(item[0])):
        # A control in parts has one result per part: the first issued comes first. A text layer reads better than OCR.
        ordered = sorted(
            files,
            key=lambda row: (
                priority.get(row["file_kind"], 9),
                row["text_status"] != "text",
                polish_date(row["result_date"]) or dt.date.max,
            ),
        )
        control = {
            "control_id": control_id,
            "kind": files[0]["kind"],
            "year": files[0]["year"],
        }
        for key in [*FIELDS, *VALUE_FIELDS, "law"]:
            control[key] = next((row[key] for row in ordered if row[key]), None)

        kinds = {row["file_kind"] for row in files}
        results = [row for row in files if row["file_kind"] == "result" and row["outcome"]]
        if "not_controlled" in kinds:
            control["outcome"] = "not_controlled"
        elif results:
            # A control split into parts has one result per part.
            outcomes = {row["outcome"] for row in results}
            control["outcome"] = "breach" if "breach" in outcomes else "no_breach"
        else:
            control["outcome"] = next((row["outcome"] for row in ordered if row["outcome"]), None)

        control["notice_ids"] = sorted({n for row in files for n in row["notice_ids"]})
        control["files"] = [row["title"] for row in files]
        control["urls"] = [row["url"] for row in files]
        control["file_kinds"] = [row["file_kind"] for row in files]
        control["breached_articles"] = list(
            dict.fromkeys(a for row in ordered if row["file_kind"] != "annex" for a in row["breached_articles"])
        )
        control["breach_statement"] = "\n\n".join(
            row["breach_statement"] for row in ordered if row["file_kind"] == "result" and row["breach_statement"]
        ) or next((row["breach_statement"] for row in ordered if row["breach_statement"]), None)
        controls.append({column: control.get(column) for column in CONTROL_COLUMNS})
    return controls


def sort_key(control_id):
    prefix, number, year = control_id.split("_")
    return prefix, int(year), int(number)
