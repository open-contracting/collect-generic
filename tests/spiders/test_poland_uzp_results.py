import pytest

from generic_scrapy.spiders.poland_uzp_wyniki_kontroli import (
    breached_articles,
    control_ids,
    outcome,
    parse_text,
    value_fields,
)

SECTION_2 = "2. Informacja o stwierdzeniu naruszeń lub ich braku: Prezes Urzędu Zamówień Publicznych "


@pytest.mark.parametrize(
    ("title", "year", "expected"),
    [
        ("WKU_100_24_DKZP__dotyczy_cz_3_zamówienia", 2024, ["KU_100_24"]),
        ("KND_20_22_i_KND_21_22", 2022, ["KND_20_22", "KND_21_22"]),
        ("WKUD_1_2026", 2026, ["KUD_1_26"]),
        # The year from the page, if the title omits it.
        ("KU 12 - wynik", 2025, ["KU_12_25"]),
        # A KIO resolution about a control.
        ("uchwała KIO_KU_10_26_dot_KUD_1_26", 2026, ["KUD_1_26"]),
        ("Komunikat", 2025, []),
    ],
)
def test_control_ids(title, year, expected):
    assert control_ids(title, year) == expected


@pytest.mark.parametrize(
    ("flat", "expected"),
    [
        (f"{SECTION_2}nie stwierdził naruszeń przepisów ustawy.", "no_breach"),
        (f"{SECTION_2}stwierdza naruszenie art. 99 ust. 4 ustawy Pzp.", "breach"),
        (f"{SECTION_2}informuje o stwierdzonych naruszeniach: 1) art. 81 ust. 1.", "breach"),
        # "barak" is a typo in a result.
        (f"{SECTION_2}informuje o barak naruszeń.", "no_breach"),
        (f"{SECTION_2}przekazuje informację.", None),
        # Without the section, as in an objections ruling, the first finding counts.
        ("Prezes UZP stwierdził naruszenie art. 16. Zamawiający twierdzi, że brak naruszenia.", "breach"),
        ("Brak naruszeń. W zastrzeżeniach zamawiający odniósł się do naruszenia.", "no_breach"),
        ("Informacja o wyniku kontroli.", None),
    ],
)
def test_outcome(flat, expected):
    assert outcome(flat) == expected


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        (
            (
                "informuje o stwierdzonym naruszeniu przez Zamawiającego przepisów: \u2212 art. 99 ust. 2 "
                "oraz ust. 4-6 w związku z art. 16 pkt 1 ustawy Pzp poprzez opisanie przedmiotu zamówienia"
            ),
            ["art. 99 ust. 2", "art. 99 ust. 4", "art. 99 ust. 5", "art. 99 ust. 6", "art. 16 pkt 1"],
        ),
        # A provision that describes the breach isn't the breached article.
        (
            (
                "stwierdzono naruszenie przepisów: art. 282 ust. 2 pkt 5 w zw. z art. 242 ust. 2 pkt 5 ustawy Pzp, "
                "a w konsekwencji naruszenie zasady przejrzystości postępowania, "
                "o której mowa w art. 16 pkt 2 ustawy Pzp."
            ),
            ["art. 282 ust. 2 pkt 5", "art. 242 ust. 2 pkt 5"],
        ),
        # Nor another statute's article.
        (
            (
                "stwierdza naruszenie przez zamawiającego: 1. art. 18 ust. 1 i 3 ustawy Pzp w zw. z art. 11 ust. 2 "
                "ustawy z dnia 16 kwietnia 1993 r. o zwalczaniu nieuczciwej konkurencji 2. art. 74 ust. 2 ustawy Pzp"
            ),
            ["art. 18 ust. 1", "art. 18 ust. 3", "art. 74 ust. 2"],
        ),
        # Nor the control provisions themselves.
        ("stwierdza naruszenie art. 226 ust. 1 pkt 5, a zgodnie z art. 616 ust. 1 ustawy", ["art. 226 ust. 1 pkt 5"]),
        (
            "stwierdza naruszenie art. 610 ust. 1 ustawy oraz art. 109 ust. 1 pkt 4 ustawy Pzp",
            ["art. 109 ust. 1 pkt 4"],
        ),
        # A range with spaces around its dash.
        (
            "stwierdza naruszenie art. 16 ust. 1 w zw. z art. 99 ust. 4 \u2013 6 ustawy Pzp",
            ["art. 16 ust. 1", "art. 99 ust. 4", "art. 99 ust. 5", "art. 99 ust. 6"],
        ),
        # A paragraph with a letter, and a paragraph joined to "i".
        (
            "stwierdza naruszenie art. 38 ust. 4a pkt 2 ustawy Pzp2004 oraz art. 325 ust. 1i 2 ustawy Pzp",
            ["art. 38 ust. 4a pkt 2", "art. 325 ust. 1", "art. 325 ust. 2"],
        ),
        # An EU regulation's article.
        (
            "stwierdza naruszenie art. 109 ust. 1 pkt 1 ustawy Pzp oraz art. 5k rozporządzenia Rady (UE) nr 833/2014",
            ["art. 109 ust. 1 pkt 1"],
        ),
        # Another statute's article, after its paragraphs, like the Civil Code's art. 109¹ flattened to "1091".
        (
            (
                "stwierdza naruszenie art. 226 ust. 1 pkt 2 lit. c) Pzp w zw. z art. 1091 § 1 i 2 ustawy z dnia "
                "23 kwietnia 1964 r. Kodeks cywilny w zw. z art. 373 § 1 i 3 ustawy z dnia 15 września 2000 r. "
                "Kodeks spółek handlowych"
            ),
            ["art. 226 ust. 1 pkt 2"],
        ),
        (
            "stwierdza naruszenie art. 99 ust. 4 ustawy z dnia 11 września 2019 r. Prawo zamówień publicznych",
            ["art. 99 ust. 4"],
        ),
        # An article with a letter (2004 Act).
        (
            (
                "stwierdzono naruszenie przepisów art. 5b pkt 2 w związku z art. 32 ust. 2 ustawy z dnia 29 stycznia "
                "Prawo zamówień publicznych"
            ),
            ["art. 5b pkt 2", "art. 32 ust. 2"],
        ),
    ],
)
def test_breached_articles(statement, expected):
    assert breached_articles(statement) == expected


def test_value_fields():
    fields = value_fields(
        "Wartość zamówienia: 461 250,00 zł (99 469,50 euro) telefon: 22 458 77 03 Urząd Zamówień Publicznych Adres "
        "e-mail: uzp@uzp.gov.pl ul. Postępu 17A, Strona www: gov.pl/uzp 02-676 Warszawa Środki UE: Nie"
    )
    assert fields == {
        "value_pln": "461250.00",
        "value_eur": "99469.50",
        "whole_value_pln": None,
        "whole_value_eur": None,
        "whole_value_label": None,
        "value_figures": ["Wartość zamówienia: 461250.00 pln / 99469.50 eur"],
    }


def test_value_fields_controlled_part():
    fields = value_fields(
        "Wartość zamówienia: 79 414 632,26 zł (tj. 17 125 926,17 euro) w tym wartość przedmiotowego zamówienia "
        "wynosi 23 419 846,40 zł (tj. 5 050 537,27 euro) z podziałem na części: 1) 5 903 871,95 zł (tj. "
        "1 273 181,94 euro), w tym wartość prawa opcji 1 180 774,39 zł (tj. 254 636,39 euro), Środki UE: Program"
    )
    assert (fields["value_pln"], fields["value_eur"]) == ("23419846.40", "5050537.27")
    assert fields["value_figures"] == [
        "Wartość zamówienia: 79414632.26 pln / 17125926.17 eur",
        "wartość przedmiotowego zamówienia wynosi: 23419846.40 pln / 5050537.27 eur",
        "1: 5903871.95 pln / 1273181.94 eur",
        "wartość prawa opcji: 1180774.39 pln / 254636.39 eur",
    ]


def test_value_fields_whole():
    fields = value_fields(
        "Wartość zamówienia: zamówienie udzielane jako część zamówienia o wartości 57 427 406,96 zł (co stanowiło "
        "równowartość 12 384 336,54 euro). Wartość aktualnie udzielanej części zamówienia (którego dotyczy obecne "
        "postępowanie) 26 613 130,03 zł (co stanowi równowartość 5 739 175,35 euro). Środki UE: Projekt"
    )
    assert (fields["value_pln"], fields["value_eur"]) == ("26613130.03", "5739175.35")
    assert (fields["whole_value_pln"], fields["whole_value_eur"]) == ("57427406.96", "12384336.54")
    assert fields["whole_value_label"] == "zamówienie udzielane jako część zamówienia o wartości"


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("Wartość zamówienia: 2.553.183,04 zł Środki UE: Nie", ("2553183.04", None)),
        ("Wartość zamówienia: 47 644 844, 47 euro", (None, "47644844.47")),
        # A thousands separator lost by OCR.
        ("Wartość zamówienia: 432 751246,40 zł (tj. 97 168 862,58 euro)", (None, "97168862.58")),
        # A number without decimals or a currency isn't an amount.
        ("Wartość zamówienia: brak, rok 2024, 15 sztuk", (None, None)),
    ],
)
def test_value_fields_amounts(header, expected):
    fields = value_fields(header)
    assert (fields["value_pln"], fields["value_eur"]) == expected


def test_value_fields_unseparated_amount():
    # An amount without thousands separators.
    fields = value_fields(
        "Wartość zamówienia: 219 074 663,34 zł (tj. 49 190 466,88 euro), w tym wartość zamówień, o których mowa w "
        "art. 214 ust. 1 pkt 7 ustawy PZP - 50555691,54 zł (tj. 11 351 646,20 euro); Środki UE: Tak"
    )
    assert fields["value_figures"][1].endswith(": 50555691.54 pln / 11351646.20 eur")


@pytest.mark.parametrize(
    ("flat", "expected"),
    [
        (f"kontrola na podstawie ustawy z dnia 29 stycznia 2004 r. {SECTION_2}nie stwierdził naruszeń", "2004"),
        (f"{SECTION_2}stwierdza naruszenie art. 7 ust. 1 ustawy Pzp2004. UZASADNIENIE", "2004"),
        (f"{SECTION_2}nie stwierdził naruszeń", "2019"),
        # The reasoning can cite the 2004 Act in passing.
        (
            (
                f"{SECTION_2}stwierdza naruszenie art. 214 ust. 1 pkt 5 ustawy Pzp. UZASADNIENIE {'tekst ' * 1400}"
                "udzielał zamówień w ramach procedury określonej w art. 138o ustawy z dnia 29 stycznia 2004 r."
            ),
            "2019",
        ),
    ],
)
def test_parse_text_law(flat, expected):
    assert parse_text(flat)["law"] == expected
