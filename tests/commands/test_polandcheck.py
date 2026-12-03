import shutil
from pathlib import Path

import pytest

from generic_scrapy.commands.polandcheck import PolandCheck, bzp_references, checked_files, ted_references

FIXTURES = Path(__file__).parent.parent / "fixtures"


def test_ted_references_eforms():
    assert ted_references(FIXTURES / "ted" / "337679-2024.xml") == (
        ["NBZ.4400.3.2024"],
        ["Dostawa 20 miejskich autobusów wodorowych klasy maxi"],
    )


def test_ted_references_pre_eforms():
    references, titles = ted_references(FIXTURES / "ted" / "336244-2021.xml")
    assert references == ["PZO.261.10.2021"]
    assert titles[0].startswith("Budowa obiektu kontenerowego z instalacją oczyszczania odcieków")


def test_bzp_references():
    assert bzp_references(FIXTURES / "bzp" / "2024-BZP-00245648-01.html") == (
        ["WIM.ZP.3.2024"],
        ["Wykonanie Instalacji fotowoltaicznej na dachu budynku przy ul. Wołoskiej 141"],
    )


@pytest.fixture
def store(tmp_path):
    shutil.copy(FIXTURES / "ted" / "337679-2024.xml", tmp_path / "ted.xml")
    (tmp_path / "KU_1_24" / "ezamowienia" / "notices").mkdir(parents=True)
    shutil.copy(FIXTURES / "bzp" / "2024-BZP-00245648-01.html", tmp_path / "KU_1_24/ezamowienia/notices/bzp.html")
    return tmp_path


def test_references(store):
    row = {
        "documents": [
            {"notice": True, "data_path": "ted.xml"},
            {"notice": True, "path": "KU_1_24/ezamowienia/notices/bzp.html"},
            # Not a notice.
            {"path": "KU_1_24/ezamowienia/SWZ.pdf", "data_path": "missing.xml"},
            # A notice whose data can't be read.
            {"notice": True, "data_path": "missing.xml"},
        ]
    }
    references, titles = PolandCheck().references(store, row)
    assert references == ["NBZ.4400.3.2024", "WIM.ZP.3.2024"]
    assert titles == [
        "Dostawa 20 miejskich autobusów wodorowych klasy maxi",
        "Wykonanie Instalacji fotowoltaicznej na dachu budynku przy ul. Wołoskiej 141",
    ]


def test_references_split(store, monkeypatch):
    monkeypatch.setattr(
        "generic_scrapy.commands.polandcheck.ted_references",
        lambda _path: (
            [
                # Several numbers, a lot suffix, a duplicate, and one too short to match safely.
                "nr z Platformy: 9090/IREZA3/02597/01189/23/P; nr sprawy: PZ.292.436.2023",
                "ZP.371.48.2024.KCCzęść 1",
                "ZP.371.48.2024.KC",
                "27/2",
            ],
            ["Tytuł", " Tytuł "],
        ),
    )
    references, titles = PolandCheck().references(store, {"documents": [{"notice": True, "data_path": "ted.xml"}]})
    assert references == ["9090/IREZA3/02597/01189/23/P", "PZ.292.436.2023", "ZP.371.48.2024.KC"]
    assert titles == ["Tytuł"]


def test_check_no_reference_or_files():
    assert PolandCheck().check(Path(), [], [{"path": "a"}]) == {"result": "no_reference"}
    assert PolandCheck().check(Path(), ["ZP.1.2024"], []) == {"result": "no_files"}


def test_checked_files(tmp_path):
    for name in ("SWZ.pdf", "OPZ.pdf", "Wynik.pdf", "Big.zip", "Notice.pdf"):
        (tmp_path / name).write_bytes(b"x")
    row = {
        "documents": [
            {"path": "OPZ.pdf", "role": "opz", "published_at": "2024-01-01"},
            {"path": "SWZ.pdf", "role": "swz", "published_at": "2024-01-02"},
            {"path": "Wynik.pdf", "after_deadline": True},
            {"path": "Big.zip", "file_size": 200_000_000},
            {"path": "Notice.pdf", "notice": True},
            {"path": "Missing.pdf"},
            {"title": "Not stored"},
        ]
    }
    # The SWZ first.
    assert [d["path"] for d in checked_files(tmp_path, row)] == ["SWZ.pdf", "OPZ.pdf"]
