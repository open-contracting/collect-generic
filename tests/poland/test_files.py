import io
import zipfile
from pathlib import Path

import pytest

from generic_scrapy.poland.common import (
    alphanumeric,
    archive_members,
    compact,
    normalize_url,
    parse_size,
    reference_numbers,
    save_file,
    size_tolerance,
    split_sets,
    versioned_path,
    words_in_order,
    zip_set_parts,
)

MEMBERS = [
    {"name": "Tom I/SWZ.pdf", "size": 3000, "crc": "98EE17E7", "dir": False},
    {"name": "Tom I/", "size": 0, "crc": "00000000", "dir": True},
    {"name": "OPZ.docx", "size": 2000, "crc": "7BB3EDB5", "dir": False},
]


@pytest.mark.parametrize(
    ("text", "base", "expected"),
    [
        ("731 KB", 1024, 748544),
        ("731 KB", 1000, 731000),
        ("0.64 MB", 1024, 671088),
        ("0,64 MB", 1024, 671088),
        ("12 B", 1024, 12),
        ("1.5 GB", 1000, 1500000000),
        ("1.5 kb", 1000, 1500),
        ("brak", 1024, None),
        (None, 1024, None),
    ],
)
def test_parse_size(text, base, expected):
    assert parse_size(text, base) == expected


@pytest.mark.parametrize(
    ("text", "base", "expected"),
    [
        # Half the step of the displayed size, plus a byte.
        ("0.17 MB", 1024, 1024**2 * 0.005 + 1),
        ("729.61 KB", 1000, 1000 * 0.005 + 1),
        ("731 KB", 1000, 501),
        ("1,5 GB", 1024, 1024**3 * 0.05 + 1),
        ("12 B", 1024, 1.5),
        ("brak", 1024, None),
    ],
)
def test_size_tolerance(text, base, expected):
    assert size_tolerance(text, base) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("SWZ.pdf", "SWZ__abcd1234.pdf"),
        ("Tom III.zip.001", "Tom III__abcd1234.zip.001"),
        ("Tom III.z01", "Tom III__abcd1234.z01"),
        ("Tom III.7z.002", "Tom III__abcd1234.7z.002"),
        ("README", "README__abcd1234"),
    ],
)
def test_versioned_path(name, expected):
    assert versioned_path(Path("KU_1_24", name), "abcd1234") == Path("KU_1_24", expected)


def test_save_file(tmp_path):
    path = Path("KU_1_24", "SWZ.pdf")
    assert save_file(tmp_path, path, b"one") == (path, None)
    # The same file isn't written again.
    assert save_file(tmp_path, path, b"one") == (path, None)
    # A changed file is saved beside the earlier one, which stays.
    versioned, changed = save_file(tmp_path, path, b"two")
    assert versioned.name.startswith("SWZ__")
    assert versioned.suffix == ".pdf"
    assert (tmp_path / versioned).read_bytes() == b"two"
    assert (tmp_path / path).read_bytes() == b"one"
    assert changed["previous_path"] == str(path)


def test_split_sets():
    directory = Path("KU_1_24", "attachments")
    files = [
        (None, directory / name, None) for name in ("001__Tom III.zip.001", "002__Tom III.zip.002", "003__SWZ.zip")
    ]
    files.append((None, directory / "004__OPZ.zip", None))
    files.append((None, Path("KU_1_24", "other", "005__Tom III.zip.003"), None))
    assert split_sets(files) == [files[:2]]


def write_split_set(directory, part_size=2000):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        archive.writestr("Tom I/SWZ.pdf", b"x" * 3000)
        archive.writestr("Tom I/", b"")
        archive.writestr("OPZ.docx", b"y" * 2000)
    data = buffer.getvalue()
    (directory / "plain.zip").write_bytes(data)
    # The spider prefixes the parts with their number on the page.
    for i, start in enumerate(range(0, len(data), part_size), 1):
        (directory / f"{i + 10:03d}__set.zip.{i:03d}").write_bytes(data[start : start + part_size])


def test_zip_set_parts(tmp_path):
    write_split_set(tmp_path)
    parts, spanned = zip_set_parts(tmp_path / "011__set.zip.001")
    assert [p.name for p in parts] == ["011__set.zip.001", "012__set.zip.002", "013__set.zip.003"]
    assert spanned is False
    # Only an entry point lists the set.
    assert zip_set_parts(tmp_path / "012__set.zip.002") is None
    assert zip_set_parts(tmp_path / "plain.zip") == ([tmp_path / "plain.zip"], False)


def test_archive_members(tmp_path):
    write_split_set(tmp_path)
    assert archive_members(tmp_path / "plain.zip") == MEMBERS
    assert archive_members(tmp_path / "011__set.zip.001") == MEMBERS


def test_archive_members_missing_part(tmp_path):
    write_split_set(tmp_path)
    (tmp_path / "012__set.zip.002").unlink()
    assert archive_members(tmp_path / "011__set.zip.001") is None


def test_archive_members_not_zip(tmp_path):
    (tmp_path / "SWZ.zip").write_bytes(b"not a zip")
    (tmp_path / "SWZ.7z").write_bytes(b"7z")
    assert archive_members(tmp_path / "SWZ.zip") is None
    assert archive_members(tmp_path / "SWZ.7z") is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "nr z Platformy: 9090/IREZA3/02597/01189/23/P; nr sprawy: PZ.292.436.2023",
            ["9090/IREZA3/02597/01189/23/P", "PZ.292.436.2023"],
        ),
        ("ZP.271.58.2025", ["ZP.271.58.2025"]),
        ("; ", []),
    ],
)
def test_reference_numbers(text, expected):
    assert reference_numbers(text) == expected


def test_words_in_order():
    assert words_in_order("EZP 74/22", "EZP nr 74/22")
    assert not words_in_order("EZP 74/22", "74/22 EZP")


def test_alphanumeric_and_compact():
    assert alphanumeric("ZP.271.58.2025 \u2013 Część 1") == "zp271582025część1"
    assert compact("DO-ZP.271 \u2013 58\t2025") == "do-zp.271-582025"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "https://platformazakupowa.pl/transakcja/1?a=1&amp;b=2).",
            "https://platformazakupowa.pl/transakcja/1?a=1&b=2",
        ),
        (
            "platformazakupowaz.plk-sa.pl/app/demand/notice/public/1",
            "https://platformazakupowa.plk-sa.pl/app/demand/notice/public/1",
        ),
        ("https://gminalaziska.ezamawiajacy.p", "https://gminalaziska.ezamawiajacy.pl"),
    ],
)
def test_normalize_url(url, expected):
    assert normalize_url(url) == expected
