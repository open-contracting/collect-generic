import pytest

from generic_scrapy.poland.names import (
    contract_notice,
    file_role,
    fold,
    modified,
    opening,
    opening_report,
    post_deadline,
    role,
    skippable,
)


def test_fold():
    assert fold("Zmiana_(1)_SWZ", None, "Załącznik") == "zmiana 1 swz | zalacznik"


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (["SWZ"], "swz"),
        (["Specyfikacja Warunków Zamówienia"], "swz"),
        (["Tom I - IDW z załącznikami"], "swz"),
        (["SWZ - PUI Modele z załącznikami 3, 5-13"], "swz"),
        (["Dokumenty zamówienia P_4_0032_2024 (bez zał. 12).zip"], "swz"),
        (["SWZ_Z632025_Zał 1"], "annex"),
        (["Zmiana treści SWZ nr 2"], "swz_change"),
        (["Zmiana SWZ i ogłoszenia"], "swz_change"),
        (["modyfikacja SWZ"], "swz_change"),
        (["Ogłoszenie o zmianie ogłoszenia"], "notice_change"),
        (["2024-OJS001-001682-pl-Zmiana III.pdf"], "notice_change"),
        (["Sprostowanie ogłoszenia"], "notice_change"),
        (["Ogłoszenie zmiana OPZ"], "opz"),
        (["Wyjaśnienia treści SWZ"], "qa"),
        (["Pytania i odpowiedzi cz. 5"], "qa"),
        (["Odwołanie"], "appeal"),
        (["odwoanie wykonawcy"], "appeal"),
        (["Wyrok KIO"], "appeal"),
        (["Plan odwadniania"], "other"),
        (["Opis przedmiotu zamówienia"], "opz"),
        (["Program funkcjonalno-użytkowy"], "opz"),
        (["Wzór umowy"], "ppu"),
        (["Projektowane postanowienia umowy"], "ppu"),
        (["Ogłoszenie o zamówieniu"], "notice"),
        (["Załącznik nr 3"], "annex"),
        (["Instrukcja dla Wykonawców"], "swz"),
        (["Informacja z otwarcia ofert"], "other"),
        # Polish letters dropped from a file name.
        (["Zalacznik nr 1"], "annex"),
    ],
)
def test_role(names, expected):
    assert role(*names) == expected


def test_role_appeal_folder():
    assert role("Odwołanie / Załącznik nr 1") == "appeal"


@pytest.mark.parametrize(
    ("file_name", "title", "expected"),
    [
        ("SWZ.pdf", "Dokumenty", "swz"),
        # A file name without a role takes the title's.
        ("plik.pdf", "Wzór umowy", "ppu"),
        # Everything in an appeal's folder is about the appeal.
        ("SWZ.pdf", "Odwołanie / SWZ", "appeal"),
        # A TED notice's number names a notice, not whether it's a change.
        ("2024-OJS001-001682-pl.pdf", "Ogłoszenie o zmianie ogłoszenia", "notice_change"),
    ],
)
def test_file_role(file_name, title, expected):
    assert file_role(file_name, title) == expected


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (["plan.dwg"], "design_documentation"),
        (["Rysunki.pdf"], "design_documentation"),
        (["Projekt wykonawczy branża drogowa"], "design_documentation"),
        (["Przedmiar robót"], "bill_of_quantities"),
        (["Kosztorys inwestorski"], "bill_of_quantities"),
        # Key whatever else the name says.
        (["STWiORB - rysunki"], None),
        (["Formularz cenowy - przedmiar"], None),
        (["PFU - dokumentacja projektowa"], None),
        (["SWZ"], None),
    ],
)
def test_skippable(names, expected):
    assert skippable(*names) == expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Informacja o wyborze najkorzystniejszej oferty", True),
        ("Unieważnienie postępowania", True),
        ("Informacja o kwocie przeznaczonej na sfinansowanie zamówienia", False),
        ("SWZ", False),
    ],
)
def test_post_deadline(title, expected):
    assert post_deadline({"title": title}) is expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Informacja z otwarcia ofert", True),
        ("Kwota przeznaczona na sfinansowanie zamówienia", True),
        ("SWZ", False),
    ],
)
def test_opening(title, expected):
    assert opening({"title": title}) is expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Informacja z otwarcia ofert", True),
        ("Protokół z otwarcia ofert", True),
        ("Zmiana terminu składania i otwarcia ofert", False),
        ("Informacja z otwarcia ofert dodatkowych", False),
        ("Kwota przeznaczona na sfinansowanie zamówienia", False),
    ],
)
def test_opening_report(title, expected):
    assert opening_report({"title": title}) is expected


def test_modified():
    assert modified({"title": "Załącznik nr 4 po zmianach"})
    assert not modified({"title": "Załącznik nr 4"})
    assert not modified({})


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("TED 433638-2025 (cn-standard)", True),
        ("ContractNotice 2024/BZP 00553084/01", True),
        ("TED 92596-2025 (can-standard)", False),
        ("NoticeUpdateNotice 2024/BZP 00564533/01", False),
        (None, False),
    ],
)
def test_contract_notice(title, expected):
    assert contract_notice({"title": title}) is expected
