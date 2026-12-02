"""Classify a procedure's documents by their names: titles, file names and folders."""

__review_status__ = "unreviewed"
__generated_by__ = "claude-code/claude-opus-5-5"
__generated_at__ = "2026-11-30"

import re
import unicodedata
from pathlib import Path

# Some platforms drop or transliterate Polish letters in filenames, so roles are matched without them.
FOLD = str.maketrans("ąćęłńóśźż", "acelnoszz")
# Separators in names, read as spaces: "Zmiana_(1)_SWZ" is "zmiana 1 swz".
SEPARATORS = str.maketrans("_-()[]", "      ")
# Checked in order against the document's name and filename.
ROLES = [
    # Before notice_change: a file that changes both the SWZ and the notice is an SWZ change.
    (
        "swz_change",
        r"zmian\w* (?:nr )?(?:\d+ )?(?:tre[sś]ci )?(?:swz|idw|specyfikacji|instrukcji dla wykonawc)|modyfikacj",
    ),
    # A TED notice's file name, like "2024-OJS001-001682-pl-Zmiana III.pdf", or "Ogłoszenie zmian lub dodatkowych
    # informacji", but not "Ogłoszenie zmiana OPZ" (a change to the OPZ).
    (
        "notice_change",
        (
            r"zmian\w* (?:tre[sś]ci )?ogłosz|ogłoszeni\w* o zmianie|\bzm\.? ogłosz"
            # A correction, unless of an appeal document.
            r"|(?:^|\| )(?![^|]*(?:odwo[lł]?a|\bkio\b))[^|]*sprostowani"
            r"|\bojs\d{3}\b[^|/]*\bzmian|\bzmian[^|/]*\bojs\d{3}\b"
            r"|ogłoszeni\w* zmian\w*\b(?! (?:tre[sś]ci )?(?:swz|opz|idw|specyfik))"
        ),
    ),
    ("qa", r"wyjaśnie|odpowied\w* na pytani|pytania i odpowiedzi|\bpytani|\bpyt\w* i odp|zapyta\w* wraz z odpowiedzi"),
    # Appeals, calls to join them, buyers' answers and KIO's rulings. SWZ changes made due to an appeal match above.
    # "odwołanie" and its misspellings ("odwoanie", "odwłołania", "odowłaniu", "odwałanie"), not "odwadnianie".
    (
        "appeal",
        (
            r"odo?w(?!ad)[a-zł]{0,3}a[nń]|o złożeniu odw|\bkio\b|wyrok|postępowani\w* odwoławcz|izb\w* odwoławcz"
            r"|sprzeciw|\bsygn?(?:atura)?\.? ?akt\b|\bprzyst[aą]pieni\w*(?! do (?:podpisania|zawarcia) umowy)"
        ),
    ),
    ("opz", r"\bs?opz\b|opis\w* przedmiotu zamówienia|\bpfu\b|program\w* funkcjonalno"),
    ("ppu", r"\bppu\b|projektowan\w* postanowie|wz[oó]r umowy|istotne postanowienia|warunki (?:kontraktu|umowy)"),
    ("notice", r"^ogłoszeni|\bojs\d{3}\b"),
    # The SWZ packaged with its annexes, like "Tom I - IDW z załącznikami", or a name that starts with the SWZ and
    # isn't a numbered annex, like "SWZ - PUI Modele z załącznikami 3, 5-13" but not "SWZ_Z632025_Zał 1".
    ("swz", r"(?:\bswz\b|\bidw\b|\btom i\b|instrukcj\w* dla wykonawc\w*)\W*(?:wraz z|z|\+)\s*załącznik"),
    (
        "swz",
        r"^[\W\d]*(?:swz|idw|tom i|specyfikacj\w* warunk|instrukcj\w* dla wykonawc)\b(?!.*\bzał\.?\s*(?:nr\s*)?\d)",
    ),
    # The procurement documents in one archive, like "Dokumenty zamówienia P_4_0032_2024 (bez zał. 12).zip". This goes
    # by the name only: a ZIP file's `members` could tell whether it holds the SWZ.
    ("swz", r"^[\W\d]*dokument\w* (?:zamówienia|postępowania)\b.*\.(?:zip|7z|rar)$"),
    ("annex", r"załącznik|\bza[lł]\.?\s*(?:nr|\d)|\bzal\b"),
    # Some buyers (e.g. PKP PLK) call the SWZ the "Instrukcja dla Wykonawców" (IDW), or volume I ("Tom I").
    ("swz", r"\bswz\b|specyfikacj\w* warunk\w* zamówienia|\bidw\b|instrukcj\w* dla wykonawc|\btom i\b"),
]
ROLES = [(name, re.compile(pattern.translate(FOLD))) for name, pattern in ROLES]

# Large files that needn't be downloaded: drawings and other design documentation, and bills of quantities. Everything
# else is key, including technical specifications (STWiORB, opis techniczny) and pricing forms, which can set
# technical parameters.
DRAWING_EXTENSIONS = {".dwg", ".dxf", ".dwf", ".dgn", ".tif", ".tiff", ".ifc", ".rvt", ".skp"}
SKIPPABLE = [
    ("bill_of_quantities", r"przedmiar|kosztorys\w* inwestorsk|ślep\w* kosztorys|\.ath\b"),
    (
        "design_documentation",
        (
            r"rysun|\brys\.|projekt\w* (?:wykonawcz|budowlan|techniczn|architektoniczn)|dokumentacj\w* projektow"
            r"|dok\.? ?proj|\bp[bw]\b|część rysunkow|plan\w* sytuacyjn|inwentaryzacj|geolog|geotechn|drawing|design"
        ),
    ),
]
SKIPPABLE = [(name, re.compile(pattern.translate(FOLD))) for name, pattern in SKIPPABLE]
# Key whatever else the name says: pricing forms (formularz cenowy, RCO), technical specifications and the PFU.
KEY_RE = re.compile(
    r"\brco\b|formularz\w* (?:cenow|asortyment|parametr)|kosztorys\w* ofertow|stwi?orb?|\bs?st\b"
    r"|specyfikacj\w* techniczn|opis\w* techniczn|\bpfu\b|program\w* funkcjonalno".translate(FOLD)
)
# Published after the bid deadline, or on its day for the opening.
POST_DEADLINE_RE = re.compile(
    r"wyb[oó]r|wynik|udzieleni|uniewa|rozstrzygni|punktacj|cofni|\bcan (?:standard|modif|social|desg|tran)\b"
    r"|\bveat\b|wgl[aą]d|udost[eę]pnieni\w* ofert".translate(FOLD)
)
OPENING_RE = re.compile(r"otwarci|kwo[tc]|zestawieni\w* ofert|złożonych ofert|art\.? ?222".translate(FOLD))
OPENING_REPORT_RE = re.compile(
    r"informacj\w* z otwarcia|z otwarcia ofert|protok\w* z otwarcia|otwarcie ofert\b".translate(FOLD)
)
# A deadline change ("zmiana terminu składania i otwarcia ofert"), a later round's opening, or an invitation to it.
NOT_OPENING_REPORT_RE = re.compile(r"zmian|termin|przesuni|dodatkow|ponown|spotkani|zaprosz")
MODIFIED_RE = re.compile(r"po zmian|po modyfikac")
# A date in a title that gives its publication ("z dnia 03.03.2026", "(12.12.2025 r.)"), not a new deadline. On the
# title as is, as fold() removes brackets.
NAME_PUBLICATION_DATE_RE = re.compile(r"(?:z dnia|\()\s*(\d{2})\.(\d{2})\.(20\d{2})(?:\s*r\.)?")
# A contract notice's copy, by the notice type in its title ("TED 433638-2025 (cn-standard)", "ContractNotice ...").
CONTRACT_NOTICE_RE = re.compile(r"\(cn[-)]|^ContractNotice\b")


def fold(*names):
    """Return the names lowercased, without Polish letters or separators, joined by " | " (no pattern spans names)."""
    return " | ".join(
        _normalize_space(unicodedata.normalize("NFC", name).lower().translate(SEPARATORS).translate(FOLD))
        for name in names
        if name
    )


def role(*names):
    """Return the document's role (swz, opz, ppu, annex, swz_change, qa, appeal, notice, notice_change or other)."""
    # Everything in an appeal's folder is about the appeal.
    folders = [name.rsplit(" / ", 1)[0] for name in names if name and " / " in name]
    if folders and _role(*folders) == "appeal":
        return "appeal"
    return _role(*names)


def _role(*names):
    text = fold(*names)
    return next((name for name, pattern in ROLES if pattern.search(text)), "other")


def file_role(file_name, title):
    """Return a file's role from its name, else from its title (with its folder): a folder can hold any type."""
    found = role(file_name)
    # Everything in an appeal's folder is about the appeal.
    if found == "other" or (titled := role(title)) == "appeal":
        return role(title)
    # A TED notice's number names a notice, not whether it's a change.
    if found == "notice" and titled == "notice_change":
        return titled
    return found


def skippable(*names):
    """Return whether a file is ``design_documentation`` or a ``bill_of_quantities`` by its names, or None."""
    if any(Path(name).suffix.lower() in DRAWING_EXTENSIONS for name in names if name):
        return "design_documentation"
    text = fold(*names)
    if KEY_RE.search(text):
        return None
    return next((name for name, pattern in SKIPPABLE if pattern.search(text)), None)


def _normalize_space(text):
    return " ".join(text.split())


def _names(document):
    return fold(document.get("title"), document.get("file_name"))


def post_deadline(document):
    """Return whether the document's names say it follows the bid deadline (a result, a cancellation, an award)."""
    return bool(POST_DEADLINE_RE.search(_names(document)))


def opening(document):
    """Return whether the document's names say it's about the opening of offers or the amount for the contract."""
    return bool(OPENING_RE.search(_names(document)))


def opening_report(document):
    """Return whether the document's names say it's the opening report."""
    text = _names(document)
    return bool(OPENING_REPORT_RE.search(text)) and not NOT_OPENING_REPORT_RE.search(text)


def modified(document):
    """Return whether the document's title says it's a modified version."""
    return bool(MODIFIED_RE.search(fold(document.get("title"))))


def contract_notice(document):
    """Return whether a notice's copy is a contract notice, rather than a change, correction or award."""
    return bool(CONTRACT_NOTICE_RE.search(document.get("title") or ""))
