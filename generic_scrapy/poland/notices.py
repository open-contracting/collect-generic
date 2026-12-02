__review_status__ = "unreviewed"
__generated_by__ = "claude-code/claude-opus-5-5"
__generated_at__ = "2026-12-02"

import datetime as dt
import difflib
import json
import re

from generic_scrapy.poland.ezamowienia import bzp_notice_hit, bzp_notice_summary
from generic_scrapy.poland.ted import ted_publication_number, ted_xml_summary

BZP_NUMBER_RE = re.compile(r"\d{4}/BZP \d{8}(?:/\d{2})?")
CONTRACT_NOTICE_FORMS = {"ContractNotice", "F02_2014", "F05_2014", "F21_2014", "F22_2014"}
# A notice is another procedure's if neither its buyer nor its title is at least this similar to the control's.
MIN_NOTICE_SIMILARITY = 0.5
NOTICE_COLUMNS = [
    "notice_number",
    "notice_form",
    "notice_authority",
    "notice_contract_type",
    "notice_subject",
    "notice_procedure_type",
    "notice_date",
    "notice_value",
    "notice_mismatch",
]


def notice_path(directory, notice):
    """Return where save_notices() saves a notice: its TED XML, or its Board/Search hits (and HTML beside them)."""
    if number := ted_publication_number(notice):
        return directory / "ted" / f"{number}.xml"
    if BZP_NUMBER_RE.fullmatch(notice):
        return directory / "bzp" / f"{re.sub(r'[/ ]', '-', notice)}.json"
    return None


def notice_summary(directory, notice):
    """Return the saved notice's values, or None."""
    if not (path := notice_path(directory, notice)) or not path.exists():
        return None
    if path.suffix == ".xml":
        return ted_xml_summary(path.read_text(encoding="utf-8"))
    if not (hit := bzp_notice_hit(json.loads(path.read_text(encoding="utf-8")), notice)):
        return None
    page = path.with_suffix(".html")
    return bzp_notice_summary(hit, page.read_text(encoding="utf-8") if page.exists() else None)


def notice_fields(directory, control):
    """
    Return the ``notice_*`` columns: the values of the control's contract notice (else its first notice) as saved.

    ``notice_date`` is a TED notice's dispatch date, or a BZP notice's publication date, either of which starts an open
    procedure. ``notice_mismatch`` lists why the notice might be another procedure's: ``buyer`` if neither its buyer
    nor its title is similar to the control's, and ``date`` if its date is over a day from ``procedure_start``.
    """
    summaries = [(n, summary) for n in control["notice_ids"] if (summary := notice_summary(directory, n))]
    if not summaries:
        return {**dict.fromkeys(NOTICE_COLUMNS), "notice_mismatch": []}
    number, summary = next(((n, s) for n, s in summaries if s["form"] in CONTRACT_NOTICE_FORMS), summaries[0])
    mismatch = []
    ratios = [similarity(control[k], summary[k]) for k in ("authority", "subject") if control[k] and summary[k]]
    if ratios and max(ratios) < MIN_NOTICE_SIMILARITY:
        mismatch.append("buyer")
    start = re.fullmatch(r"(\d{1,2})[.\s](\d{1,2})[.\s](\d{4})", control["procedure_start"] or "")
    if start and summary["date"]:
        try:
            days = (dt.date(int(start[3]), int(start[2]), int(start[1])) - dt.date.fromisoformat(summary["date"])).days
        except ValueError:  # an invalid date in the PDF
            days = None
        if days is None or abs(days) > 1:
            mismatch.append("date")
    return {
        "notice_number": number,
        **{f"notice_{key}": value for key, value in summary.items()},
        "notice_mismatch": mismatch,
    }


def similarity(a, b):
    """Return how similar two names or titles are, from 0 to 1. A name within the other, like a short form, is 1."""
    a, b = (" ".join(re.findall(r"\w+", text.casefold())) for text in (a, b))
    return 1 if a in b or b in a else difflib.SequenceMatcher(None, a, b).ratio()
