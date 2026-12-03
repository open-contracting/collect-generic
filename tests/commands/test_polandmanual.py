import datetime as dt
import unicodedata
from pathlib import Path

import pytest
from scrapy.exceptions import UsageError

from generic_scrapy.commands.polandmanual import (
    Item,
    archived_files,
    downloaded_lines,
    junk,
    line_date,
    match_lines,
    name_dates,
    name_pattern,
    safe_parts,
)
from generic_scrapy.poland.common import WARSAW

# The form of a hand collection's notes.txt.
NOTES = """KU_81_26 - hand collection
Source URL: https://platformazakupowa.pl/transakcja/1253294

DOWNLOADED in this zip (3): date | file | size | source
2026-02-06 10:30 | PN_05_26 SWZ Moduły 6 i 7_BES.pdf | 729.61 KB | Proceeding
2026-02-12   14:47 | roboty_budowlane.pdf | 472.79 KB | Public message

DOWNLOADED separately as native browser downloads, platform names kept:
2026-03-13 11:33 | 39 Moduly 6-7.bimx | 121.29 MB | Public message
SKIPPED:
2026-04-01 | Informacja z otwarcia ofert.pdf | after the deadline
"""


def item(*parts, size=0):
    return Item(parts, size, Path("received.zip"), None)


def test_downloaded_lines():
    assert downloaded_lines(NOTES) == [
        "2026-02-06 10:30 | PN_05_26 SWZ Moduły 6 i 7_BES.pdf | 729.61 KB | Proceeding",
        "2026-02-12 14:47 | roboty_budowlane.pdf | 472.79 KB | Public message",
        "DOWNLOADED separately as native browser downloads, platform names kept:",
        "2026-03-13 11:33 | 39 Moduly 6-7.bimx | 121.29 MB | Public message",
    ]


def test_downloaded_lines_nfc():
    decomposed = unicodedata.normalize("NFD", "DOWNLOADED:\n2026-02-06 | Załącznik.pdf\n")
    assert downloaded_lines(decomposed) == [unicodedata.normalize("NFC", "2026-02-06 | Załącznik.pdf")]


def test_downloaded_lines_none():
    assert downloaded_lines("NOTES: nothing downloaded") == []


@pytest.mark.parametrize(
    ("name", "line", "expected"),
    [
        ("SWZ.pdf", "2026-02-06 | SWZ.pdf | 1 MB", True),
        ("SWZ.pdf", "[Zmiana SWZ nr 11] SWZ.pdf", True),
        ("SWZ.pdf", '„SWZ.pdf"', True),
        # Not as the end of a longer name.
        ("SWZ.pdf", "2026-02-06 | Załącznik_SWZ.pdf | 1 MB", False),
        ("SWZ.pdf", "2026-02-06 | SWZ.pdf.zip", False),
    ],
)
def test_name_pattern(name, line, expected):
    assert bool(name_pattern(name).search(line)) is expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-02-06 10:30 | SWZ.pdf", dt.datetime(2026, 2, 6, 10, 30, tzinfo=WARSAW)),
        ("06.02.2026r. | SWZ.pdf", dt.datetime(2026, 2, 6, tzinfo=WARSAW)),
        ("SWZ.pdf | 2026-02-06T10:30:15", dt.datetime(2026, 2, 6, 10, 30, 15, tzinfo=WARSAW)),
        ("2026-02-31 | SWZ.pdf", None),
        ("SWZ.pdf | 729.61 KB", None),
    ],
)
def test_line_date(text, expected):
    assert line_date(text) == expected


def test_match_lines():
    lines = [
        "2026-02-06 10:30 | SWZ.pdf | 729.61 KB",
        "2026-02-12 14:47 | Odpowiedzi.pdf | 100 KB",
        "2026-02-20 09:00 | Nieznany.pdf | 1 KB",
    ]
    dates, unmatched = match_lines([item("Odpowiedzi.pdf"), item("SWZ.pdf"), item("Inny.pdf")], lines)
    assert dates == [
        dt.datetime(2026, 2, 12, 14, 47, tzinfo=WARSAW),
        dt.datetime(2026, 2, 6, 10, 30, tzinfo=WARSAW),
        None,
    ]
    assert unmatched == ["2026-02-20 09:00 | Nieznany.pdf | 1 KB"]


def test_match_lines_repeated_name():
    lines = ["2026-02-06 10:30 | Załącznik.pdf | 1.00 MB", "2026-03-01 12:00 | Załącznik.pdf | 2.00 KB"]
    # Each file takes the line whose size is nearest, and a line is used once.
    dates, unmatched = match_lines([item("Załącznik.pdf", size=2048), item("Załącznik.pdf", size=1048576)], lines)
    assert dates == [dt.datetime(2026, 3, 1, 12, tzinfo=WARSAW), dt.datetime(2026, 2, 6, 10, 30, tzinfo=WARSAW)]
    assert unmatched == []


def test_match_lines_browser_copy():
    # A browser saves a second download of "name.ext" as "name (1).ext".
    dates, _ = match_lines([item("Odpowiedzi (1).pdf")], ["2026-02-12 14:47 | Odpowiedzi.pdf"])
    assert dates == [dt.datetime(2026, 2, 12, 14, 47, tzinfo=WARSAW)]


def test_match_lines_folder():
    lines = ["2026-02-06 10:30 | [Zmiana SWZ nr 1] Zał. 1.pdf", "2026-03-01 12:00 | [Zmiana SWZ nr 2] Zał. 1.pdf"]
    dates, _ = match_lines([item("Zmiana SWZ nr 2", "Zał. 1.pdf")], lines)
    assert dates == [dt.datetime(2026, 3, 1, 12, tzinfo=WARSAW)]


def test_name_dates():
    assert name_dates(["SWZ.pdf=2026-02-06 10:30", "Odpowiedzi.pdf= "]) == {
        "SWZ.pdf": dt.datetime(2026, 2, 6, 10, 30, tzinfo=WARSAW),
        "Odpowiedzi.pdf": None,
    }
    with pytest.raises(UsageError):
        name_dates(["SWZ.pdf"])


def test_safe_parts():
    assert safe_parts("Tom I\\SWZ.pdf") == ("Tom I", "SWZ.pdf")
    assert safe_parts("./Tom I//SWZ.pdf") == ("Tom I", "SWZ.pdf")
    assert safe_parts(unicodedata.normalize("NFD", "Zał.pdf")) == (unicodedata.normalize("NFC", "Zał.pdf"),)
    for name in ("../SWZ.pdf", "/etc/passwd", ""):
        with pytest.raises(SystemExit):
            safe_parts(name)


@pytest.mark.parametrize(
    ("parts", "expected"),
    [
        (("__MACOSX", "SWZ.pdf"), True),
        (("Tom I", ".DS_Store"), True),
        (("._SWZ.pdf",), True),
        (("Thumbs.db",), True),
        (("Tom I", "SWZ.pdf"), False),
    ],
)
def test_junk(parts, expected):
    assert junk(parts) is expected


def test_archived_files():
    documents = [
        {
            "members": [
                {"name": "Tom I/", "size": 0, "crc": "00000000", "dir": True},
                {
                    "name": "Tom I/Rysunki.zip",
                    "size": 10,
                    "crc": "AAAAAAAA",
                    "dir": False,
                    "members": [{"name": "R1.pdf", "size": 5, "crc": "BBBBBBBB", "dir": False}],
                },
            ]
        },
        {"title": "SWZ.pdf"},
    ]
    assert archived_files(documents) == {(10, "AAAAAAAA"), (5, "BBBBBBBB")}
