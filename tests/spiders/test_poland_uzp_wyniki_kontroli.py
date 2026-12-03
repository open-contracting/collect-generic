import pytest

from generic_scrapy.spiders.poland_uzp_wyniki_kontroli import EMPTY_FIELDS, header_fields, parse_text, rollup

# Header tables from UZP's control results, as flattened text.
INTRO = (
    "Informacja o wyniku kontroli uprzedniej 1. Określenie postępowania o udzielenie zamówienia publicznego, które "
)
LETTERHEAD = "telefon: 22 458 77 01 Urząd Zamówień Publicznych Adres e-mail: uzp@uzp.gov.pl ul. Postępu 17A, "

# Labels with their values.
ROWS = (
    f"{INTRO}było przedmiotem kontroli: Zamawiający PKP Polskie Linie Kolejowe S.A. ul. Targowa 74 03-734 Warszawa "
    "Rodzaj zamówienia: Roboty budowlane Rodzaj procedury Zamówienie sektorowe Przedmiot zamówienia: Zaprojektowanie "
    "i kompleksowe wykonanie robót budowlanych na linii kolejowej nr 104 Wszczęcie postępowania: 31.03.2023 r. Numer "
    "ogłoszenia o zamówieniu: 2023/S 068-204336 Tryb postępowania: Przetarg nieograniczony (procedura, o której mowa "
    f"w art. 139 ust.1 ustawy PZP) Wartość zamówienia: 2 339 667 150, 84 zł (tj. 525 342 902,56 euro) {LETTERHEAD}"
)
# Labels, then values, with a stray quote before the labels.
COLUMNS = (
    f'{INTRO}było przedmiotem kontroli: Zamawiający: "Rodzaj zamówienia: Rodzaj procedury: Przedmiot zamówienia: PKP '
    "Polskie Linie Kolejowe S.A. Centrum Realizacji Inwestycji ul. Targowa 74 03-734 Warszawa roboty budowlane "
    "zamówienie sektorowe Zaprojektowanie i wykonanie robót budowlanych dla budowy nowych podstacji na linii "
    f"kolejowej nr 38 {LETTERHEAD}Tryb postępowania: przetarg nieograniczony Data wszczęcia 24.05.2023 r. "
    "postępowania: Numer ogłoszenia 2023/S 101-316589 o zamówieniu: Wartość zamówienia: 287 500 000,00 zł "
    "(64 554 517,69 euro) Środki UE: KPO"
)
# A month as a word, and "brak" (none) for the notice.
WORDS = (
    f"{INTRO}było przedmiotem kontroli: Zamawiający: Polska Agencja Prasowa S.A. w likwidacji ul. Bracka 6/8 00-502 "
    "Warszawa Rodzaj zamówienia: usługi Rodzaj procedury: zamówienie klasyczne Przedmiot zamówienia: „Świadczenie "
    "usług telefonii komórkowej” Tryb postępowania: zamówienie z wolnej ręki - art. 305 pkt 2 ustawy Prawo zamówień "
    "publicznych Data wszczęcia 1 października 2024 r. postępowania: Numer ogłoszenia brak o zamiarze zawarcia "
    f"umowy: Wartość zamówienia: 461 250,00 zł (99 469,50 euro) {LETTERHEAD}Środki UE: Nie"
)
# A letter-spaced label, and words before the value's figure.
SPACED = (
    f"{INTRO}było przedmiotem kontroli: Zamawiający: Kujawsko-Pomorski Fundusz Rozwoju sp. z o.o. ul. Przedzamcze 8 "
    "87-100 Toruń Rodza j zamówienia: usługi Przedmiot zamówienia: Wybór Pośrednika Finansowego Data wszczęcia "
    "postępowania: 20.11.2024 r. Tryb postępowania: zamówienie z wolnej ręki Wartość zamówienia: zamówienie "
    "udzielane jako część zamówienia o wartości 57 427 406,96 zł (co stanowiło równowartość 12 384 336,54 euro). "
    f"Środki UE: Projekt {LETTERHEAD}"
)
# A notice number split by its wrapping label.
SPLIT = (
    f"{INTRO}było przedmiotem kontroli: Zamawiający Skarb Państwa - Generalny Dyrektor Dróg Krajowych i Autostrad ul. "
    "Wronia 53 00-874 Warszawa Rodzaj zamówienia: Roboty budowalne Rodzaj procedury: Zamówienie klasyczne Przedmiot "
    "zamówienia: Budowa obwodnicy Wałcza Data wszczęcia postępowania: 15.12.2023 r. Numer ogłoszenia o Dz. U. "
    "245/2023 nr publikacji ogłoszenia: 00773442- zamówieniu: 2023 Tryb postępowania: Przetarg nieograniczony "
    f"{LETTERHEAD}Wartość zamówienia: 219 074 663,34 zł (tj. 49 190 466,88 euro)"
)


@pytest.mark.parametrize(
    ("head", "expected"),
    [
        (
            ROWS,
            {
                "authority": "PKP Polskie Linie Kolejowe S.A.",
                "contract_type": "Roboty budowlane",
                "subject": "Zaprojektowanie i kompleksowe wykonanie robót budowlanych na linii kolejowej nr 104",
                "procedure_start": "31.03.2023",
                "notice": "2023/S 068-204336",
                "value": "2 339 667 150, 84 zł",
            },
        ),
        (
            COLUMNS,
            {
                "authority": "PKP Polskie Linie Kolejowe S.A. Centrum Realizacji Inwestycji",
                "contract_type": "roboty budowlane",
                "subject": "Zaprojektowanie i wykonanie robót budowlanych dla budowy nowych podstacji na linii "
                "kolejowej nr 38",
                "procedure_type": "przetarg nieograniczony",
                "procedure_start": "24.05.2023",
                "value": "287 500 000,00 zł",
            },
        ),
        (
            WORDS,
            {
                "authority": "Polska Agencja Prasowa S.A. w likwidacji",
                "contract_type": "usługi",
                "subject": "„Świadczenie usług telefonii komórkowej”",
                "procedure_start": "1 października 2024",
                "notice": "brak",
                "value": "461 250,00 zł",
            },
        ),
        (
            SPACED,
            {
                "contract_type": "usługi",
                "subject": "Wybór Pośrednika Finansowego",
                "procedure_start": "20.11.2024",
                "notice": None,
                "value": "57 427 406,96 zł",
            },
        ),
    ],
)
def test_header_fields(head, expected):
    fields = header_fields(head)
    assert {key: fields[key] for key in expected} == expected


def test_parse_text_split_notice():
    fields = parse_text(SPLIT)
    assert fields["notice_ids"] == ["773442-2023"]
    assert fields["procedure_start"] == "15.12.2023"


def result(path, result_date, text_status="text", **kwargs):
    return {
        **EMPTY_FIELDS,
        "control_id": "KU_1_25",
        "kind": "ex-ante",
        "year": 2025,
        "file_kind": "result",
        "text_status": text_status,
        "title": path,
        "url": path,
        "path": path,
        "result_date": result_date,
        "outcome": "no_breach",
        **kwargs,
    }


def test_rollup_first_result():
    rows = [
        result("part 2", "9 marca 2026", authority="B"),
        result("part 1", "28.11.2025", authority="A", outcome="breach"),
        result("letter", "01.10.2025", "ocr", authority="C"),
        result("undated", None, authority="D"),
    ]
    (control,) = rollup(rows)
    # Text-layer results first, then the earliest.
    assert (control["result_date"], control["authority"]) == ("28.11.2025", "A")
    # A control split into parts has one result per part.
    assert control["outcome"] == "breach"
    assert control["files"] == ["part 2", "part 1", "letter", "undated"]
