from pathlib import Path

import pytest

from generic_scrapy.poland import notices
from generic_scrapy.poland.notices import NOTICE_COLUMNS, notice_fields, notice_path, similarity

DIRECTORY = Path("crawl")


def summary(**kwargs):
    return {
        "form": "ContractNotice",
        "authority": "Gmina Miasto Białystok",
        "contract_type": "works",
        "subject": "Budowa drogi",
        "procedure_type": "open",
        "date": "2024-03-01",
        "value": None,
        **kwargs,
    }


def control(**kwargs):
    return {
        "notice_ids": ["100-2024"],
        "authority": "Miasto Białystok",
        "subject": "Budowa drogi gminnej",
        "procedure_start": "01.03.2024",
        **kwargs,
    }


@pytest.fixture
def saved(monkeypatch):
    """Set the saved notices' summaries, by notice number."""

    def set_summaries(summaries):
        monkeypatch.setattr(notices, "notice_summary", lambda _directory, notice: summaries.get(notice))

    return set_summaries


@pytest.mark.parametrize(
    ("notice", "expected"),
    [
        ("2023/S 055-162109", DIRECTORY / "ted" / "162109-2023.xml"),
        ("747046-2023", DIRECTORY / "ted" / "747046-2023.xml"),
        ("2024/BZP 00553084/01", DIRECTORY / "bzp" / "2024-BZP-00553084-01.json"),
        ("2024/BZP 00553084", DIRECTORY / "bzp" / "2024-BZP-00553084.json"),
        ("589761-N-2020", None),
    ],
)
def test_notice_path(notice, expected):
    assert notice_path(DIRECTORY, notice) == expected


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        # A name within the other, like a short form.
        ("Miasto Białystok", "Gmina Miasto Białystok", 1),
        ("PKP POLSKIE LINIE KOLEJOWE S.A.", "PKP Polskie Linie Kolejowe S.A.", 1),
        ("abcd", "wxyz", 0),
    ],
)
def test_similarity(a, b, expected):
    assert similarity(a, b) == expected


def test_notice_fields_none(saved):
    saved({})
    assert notice_fields(DIRECTORY, control()) == {**dict.fromkeys(NOTICE_COLUMNS), "notice_mismatch": []}


def test_notice_fields(saved):
    saved({"100-2024": summary()})
    fields = notice_fields(DIRECTORY, control())
    assert fields["notice_number"] == "100-2024"
    assert fields["notice_authority"] == "Gmina Miasto Białystok"
    assert fields["notice_mismatch"] == []


def test_notice_fields_prefers_contract_notice(saved):
    saved({"100-2024": summary(form="ContractAwardNotice"), "99-2024": summary(form="F02_2014")})
    fields = notice_fields(DIRECTORY, control(notice_ids=["100-2024", "99-2024"]))
    assert (fields["notice_number"], fields["notice_form"]) == ("99-2024", "F02_2014")


def test_notice_fields_buyer(saved):
    saved({"100-2024": summary(authority="Szpital Wojewódzki w Łomży", subject="Zakup serwerów")})
    assert notice_fields(DIRECTORY, control())["notice_mismatch"] == ["buyer"]


@pytest.mark.parametrize(
    ("notice", "form", "start", "expected"),
    [
        ("100-2024", "ContractNotice", "01.03.2024", []),
        ("100-2024", "ContractNotice", "29.02.2024", []),
        ("100-2024", "ContractNotice", "28.02.2024", ["date"]),
        # TED publishes a notice up to 5 days after its dispatch, and the start is within a day of that.
        ("100-2024", "ContractNotice", "7 marca 2024", []),
        ("100-2024", "ContractNotice", "8.03.2024", ["date"]),
        ("2024/BZP 00000001/01", "ContractNotice", "2.03.2024", []),
        ("2024/BZP 00000001/01", "ContractNotice", "3.03.2024", ["date"]),
        # The wrong year.
        ("100-2024", "ContractNotice", "01.03.2025", ["date"]),
        # An invalid date in the PDF.
        ("100-2024", "ContractNotice", "31.02.2024", ["date"]),
        # Not a date.
        ("100-2024", "ContractNotice", "brak", []),
        # An award notice follows the start.
        ("100-2024", "ContractAwardNotice", "01.03.2023", []),
    ],
)
def test_notice_fields_date(saved, notice, form, start, expected):
    saved({notice: summary(form=form)})
    fields = notice_fields(DIRECTORY, control(notice_ids=[notice], procedure_start=start))
    assert fields["notice_mismatch"] == expected
