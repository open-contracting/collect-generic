import datetime as dt
import json
from pathlib import Path

import pytest

from generic_scrapy.poland.common import WARSAW, bzp_deadline
from generic_scrapy.poland.ezamowienia import bzp_html_open, bzp_notice_hit, bzp_notice_summary, html_text
from generic_scrapy.poland.ted import (
    ted_publication_number,
    ted_xml_deadline,
    ted_xml_dispatched,
    ted_xml_open,
    ted_xml_summary,
)

# Public notices, as the poland_uzp_wyniki_kontroli spider saves them.
FIXTURES = Path(__file__).parent.parent / "fixtures"
EFORMS = (FIXTURES / "ted" / "337679-2024.xml").read_text(encoding="utf-8")
F02 = (FIXTURES / "ted" / "336244-2021.xml").read_text(encoding="utf-8")
BZP_HITS = json.loads((FIXTURES / "bzp" / "2024-BZP-00245648-01.json").read_text(encoding="utf-8"))
BZP_HTML = (FIXTURES / "bzp" / "2024-BZP-00245648-01.html").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("notice", "expected"),
    [
        ("2021/S 125-336244", "336244-2021"),
        ("2023/S 055-001234", "1234-2023"),
        ("337679-2024", "337679-2024"),
        ("2024/BZP 00245648/01", None),
    ],
)
def test_ted_publication_number(notice, expected):
    assert ted_publication_number(notice) == expected


def test_ted_xml_summary_eforms():
    assert ted_xml_summary(EFORMS) == {
        "form": "ContractNotice",
        "authority": "Miejskie Przedsiębiorstwo Komunikacyjne - Lublin - Spółka z ograniczoną odpowiedzialnością",
        "contract_type": "supplies",
        "subject": "Dostawa 20 miejskich autobusów wodorowych klasy maxi",
        "procedure_type": "open",
        "date": "2024-06-06",
        "value": None,
    }


def test_ted_xml_summary_pre_eforms():
    summary = ted_xml_summary(F02)
    assert summary["form"] == "F02_2014"
    assert summary["authority"] == "Przedsiębiorstwo Zagospodarowania Odpadów Sp. z o.o."
    assert (summary["contract_type"], summary["procedure_type"], summary["date"]) == ("supplies", "open", "2021-06-30")


def test_ted_xml_deadline_eforms():
    deadline = dt.datetime(2024, 7, 8, 10, tzinfo=dt.timezone(dt.timedelta(hours=2)))
    assert ted_xml_deadline(EFORMS) == (deadline, True, "tenders")


def test_ted_xml_deadline_pre_eforms():
    # A time without an offset is Polish.
    assert ted_xml_deadline(F02) == (dt.datetime(2021, 7, 21, 10, tzinfo=WARSAW), True, "tenders")


def test_ted_xml_open():
    assert ted_xml_open(EFORMS) is True
    assert ted_xml_open(F02) is True


def test_ted_xml_dispatched():
    assert ted_xml_dispatched(EFORMS) == "2024-06-06"
    assert ted_xml_dispatched(F02) == "2021-06-30"


def test_bzp_notice_hit():
    change = {**BZP_HITS[0], "noticeType": "NoticeUpdateNotice", "noticeNumber": "2024/BZP 00260000/01"}
    hits = [change, *BZP_HITS]
    # A number without its version is the procedure's contract notice.
    assert bzp_notice_hit(hits, "2024/BZP 00245648")["noticeNumber"] == "2024/BZP 00245648/01"
    assert bzp_notice_hit(hits, "2024/BZP 00260000/01") is change
    assert bzp_notice_hit(hits, "2024/BZP 00000001/01") is None
    assert bzp_notice_hit(None, "2024/BZP 00245648") is None


def test_bzp_notice_summary():
    assert bzp_notice_summary(BZP_HITS[0], BZP_HTML) == {
        "form": "ContractNotice",
        "authority": "Politechnika Warszawska",
        "contract_type": "works",
        "subject": "Wykonanie Instalacji fotowoltaicznej na dachu budynku przy ul. Wołoskiej 141",
        "procedure_type": "podstawowym",
        "date": "2024-03-14",
        "value": None,
    }


def test_bzp_notice_summary_without_html():
    summary = bzp_notice_summary(BZP_HITS[0], None)
    assert (summary["procedure_type"], summary["value"]) == (None, None)


def test_bzp_html_open():
    assert bzp_html_open(BZP_HTML) is True
    assert bzp_html_open("<body>Zamówienie udzielane jest w trybie negocjacji bez ogłoszenia</body>") is False
    assert bzp_html_open("<body></body>") is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (html_text(BZP_HTML), (dt.datetime(2024, 3, 29, 10, tzinfo=WARSAW), "tenders")),
        (
            "8.1.) Termin składania wniosków: 2024-03-29 10:00",
            (dt.datetime(2024, 3, 29, 10, tzinfo=WARSAW), "requests"),
        ),
        # A notice of change sets the deadline only if it changes item 8.1, and then its last change.
        (
            (
                "8.1.) Termin składania ofert Przed zmianą: 2024-03-29 10:00 Po zmianie: 2024-04-05 10:00 "
                "8.1.) Termin składania ofert Przed zmianą: 2024-04-05 10:00 Po zmianie: 2024-04-08 10:00"
            ),
            (dt.datetime(2024, 4, 8, 10, tzinfo=WARSAW), "tenders"),
        ),
        ("4.2.2.) Wartość Przed zmianą: 100 Po zmianie: 200", (None, None)),
        ("", (None, None)),
    ],
)
def test_bzp_deadline(text, expected):
    assert bzp_deadline(text) == expected
