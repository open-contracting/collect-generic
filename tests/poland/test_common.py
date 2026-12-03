import datetime as dt

import pytest

from generic_scrapy.poland.common import NOTICE_RE, parse_notices, polish_date, same_buyer


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("01.10.2024", dt.date(2024, 10, 1)),
        ("1.10.2024", dt.date(2024, 10, 1)),
        ("1 10 2024", dt.date(2024, 10, 1)),
        ("1 października 2024", dt.date(2024, 10, 1)),
        (" 28 maja 2021 ", dt.date(2021, 5, 28)),
        ("31.02.2024", None),
        ("1 brumaire 2024", None),
        ("2024-10-01", None),
        ("", None),
        (None, None),
    ],
)
def test_polish_date(text, expected):
    assert polish_date(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2024/BZP 354990/1", {"2024/BZP 00354990/1"}),
        ("2024/BZP 00354990/01", {"2024/BZP 00354990/01"}),
        ("2023/S 055-162109", {"2023/S 055-162109"}),
        # OCR can read the S as "$" or "5".
        ("2023/$ 198-620251", {"2023/S 198-620251"}),
        ("2023/5 188-587623", {"2023/S 188-587623"}),
        ("Dz. Urz. UE: 2023/ S 199-625760", {"2023/S 199-625760"}),
        ("2023/S 237-00747046-2023-PL", {"747046-2023"}),
        ("589761-N-2020", {"589761-N-2020"}),
        ("00773442-2023 ; 659230 - 2024", {"773442-2023", "659230-2024"}),
    ],
)
def test_parse_notices(text, expected):
    assert parse_notices(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Numer ogłoszenia: 2024/BZP 00354990/01 Wartość", ["2024/BZP 00354990/01"]),
        ("Dz. Urz. UE: 2023/ S 199-625760 Tryb", ["2023/ S 199-625760"]),
        ("2023/$ 198-620251", ["2023/$ 198-620251"]),
        ("514545-2024, numer wydania Dz.U. S: 167/2024", ["514545-2024"]),
        ("589761-N-2020", ["589761-N-2020"]),
    ],
)
def test_notice_re(text, expected):
    assert NOTICE_RE.findall(text) == expected


@pytest.mark.parametrize(
    ("names", "others", "expected"),
    [
        (["Gmina Miasto Ostrołęka"], ["Miasto Ostrołęka"], True),
        (["PKP Polskie Linie Kolejowe S.A."], ["PKP Polskie Linie Kolejowe Spółka Akcyjna"], True),
        (["Gmina Książ Wielki"], ["Szpital Wojewódzki w Łomży"], False),
        ([], ["Gmina"], False),
    ],
)
def test_same_buyer(names, others, expected):
    assert same_buyer(names, others) is expected
