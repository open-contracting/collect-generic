import datetime as dt

import pytest

from generic_scrapy.poland.common import DOWNLOADS_FALSE_ERROR, parse_datetime
from generic_scrapy.poland.rows import (
    RESTRICTED_REASON,
    after_deadline,
    date_discrepancies,
    document_id,
    extends,
    first_appeal_at,
    first_notice_deadline,
    first_round_deadline,
    merge,
    notice,
    set_status,
)

DEADLINE = parse_datetime("2025-02-10T10:00:00+01:00")


def row(documents, **kwargs):
    return {
        "control_id": "KU_1_25",
        "notice_ids": ["2025/BZP 00000001/01"],
        "bid_deadline_original": "2025-02-10T10:00:00+01:00",
        "bid_deadline_final": "2025-02-10T10:00:00+01:00",
        "documents": documents,
        **kwargs,
    }


def test_first_appeal_at():
    documents = [
        {"role": "appeal", "published_at": "2025-02-05T12:00:00+01:00"},
        {"role": "appeal", "published_at": "2025-02-03T12:00:00+01:00"},
        {"role": "swz", "published_at": "2025-01-01T12:00:00+01:00"},
    ]
    assert first_appeal_at(documents) == "2025-02-03T12:00:00+01:00"
    assert first_appeal_at([]) is None


@pytest.mark.parametrize(
    ("title", "published", "expected"),
    [
        ("SWZ", "2025-02-10T10:00:01+01:00", True),
        ("SWZ", "2025-02-10T09:59:59+01:00", False),
        # Dated by day only: on the deadline's day, only the opening report or the amount follows the deadline.
        ("Informacja z otwarcia ofert", "2025-02-10T00:00:00+01:00", True),
        ("Kwota na sfinansowanie zamówienia", "2025-02-10T00:00:00+01:00", True),
        ("Wyjaśnienia treści SWZ", "2025-02-10T00:00:00+01:00", False),
        ("Informacja z otwarcia ofert", "2025-02-09T00:00:00+01:00", False),
    ],
)
def test_after_deadline(title, published, expected):
    assert after_deadline({"title": title}, parse_datetime(published), DEADLINE) is expected


def notice_document(published, deadline, title="TED 1-2025 (cn-standard)"):
    return {"notice": True, "title": title, "published_at": published, "bid_deadline": deadline}


def opening_document(published):
    return {"title": "Informacja z otwarcia ofert", "published_at": published}


def test_first_round_deadline():
    documents = [
        notice_document("2025-01-01T00:00:00+01:00", "2025-02-01T10:00:00+01:00"),
        notice_document("2025-01-15T00:00:00+01:00", "2025-02-10T10:00:00+01:00", "Ogłoszenie o zmianie ogłoszenia"),
        opening_document("2025-02-10T12:00:00+01:00"),
    ]
    # The platform's later deadline is for additional offers.
    final = parse_datetime("2025-03-15T10:00:00+01:00")
    assert first_round_deadline(documents, final) == DEADLINE


def test_first_round_deadline_no_earlier_opening():
    documents = [
        notice_document("2025-01-01T00:00:00+01:00", "2025-02-10T10:00:00+01:00"),
        opening_document("2025-02-10T12:00:00+01:00"),
    ]
    assert first_round_deadline(documents, DEADLINE) is None


def test_first_round_deadline_later_lot():
    documents = [
        notice_document("2025-01-01T00:00:00+01:00", "2025-02-10T10:00:00+01:00"),
        opening_document("2025-02-10T12:00:00+01:00"),
        # A notice after the opening that sets a later deadline is for lots with their own deadlines.
        notice_document("2025-02-20T00:00:00+01:00", "2025-03-10T10:00:00+01:00", "Ogłoszenie o zmianie ogłoszenia"),
    ]
    assert first_round_deadline(documents, parse_datetime("2025-03-15T10:00:00+01:00")) is None


@pytest.mark.parametrize(
    ("document", "expected"),
    [
        ({"title": "Zmiana SWZ", "published_at": "2025-02-12T12:00:00+01:00"}, True),
        ({"title": "Zmiana SWZ", "published_at": "2025-02-09T12:00:00+01:00"}, False),
        ({"title": "Odwołanie", "role": "appeal", "published_at": "2025-02-12T12:00:00+01:00"}, False),
        ({"title": "Informacja o wyborze oferty", "published_at": "2025-02-12T12:00:00+01:00"}, False),
        ({"title": "Informacja z otwarcia ofert", "published_at": "2025-02-10T12:00:00+01:00"}, False),
        ({"title": "Zmiana SWZ"}, False),
    ],
)
def test_extends(document, expected):
    assert extends(document, DEADLINE) is expected


@pytest.mark.parametrize(
    ("document", "expected"),
    [
        ({"notice": True}, True),
        ({"path": "KU_1_25/ted/1-2025.pdf"}, True),
        ({"path": "KU_1_25/platform/notices/a.html"}, True),
        ({"url": "https://ted.europa.eu/en/notice/1-2025/pdf"}, True),
        ({"path": "KU_1_25/platform/SWZ.pdf", "url": "https://example.com/SWZ.pdf"}, False),
    ],
)
def test_notice(document, expected):
    assert notice(document) is expected


def test_document_id():
    uuid = "0123abcd-0123-4567-89ab-0123456789ab"
    assert document_id({"document_id": "x"}) == "x"
    assert document_id({"path": f"KU_1_25/ezamowienia/links/{uuid}/a.pdf"}) == uuid
    assert document_id({"path": f"KU_1_25/ezamowienia/attachments/{uuid}__SWZ.pdf"}) == uuid
    assert document_id({"path": "KU_1_25/ezamowienia/attachments/SWZ.pdf"}) is None


def test_first_notice_deadline():
    ted = "https://ted.europa.eu/en/notice/1-2025/pdf"
    documents = [
        {**notice_document("2025-01-02T00:00:00+01:00", "2025-02-20T10:00:00+01:00"), "url": ted},
        {**notice_document("2025-01-01T00:00:00+01:00", "2025-02-12T10:00:00+01:00"), "url": ted},
        # A second lot's contract notice, the same day: the earliest deadline counts.
        {**notice_document("2025-01-01T00:00:00+01:00", "2025-02-11T10:00:00+01:00"), "url": ted},
        # A BZP notice, when the control cites only TED notices.
        notice_document("2024-12-01T00:00:00+01:00", "2025-01-10T10:00:00+01:00", "ContractNotice 2024/BZP 1"),
    ]
    assert first_notice_deadline(documents, ["2025/S 001-000001"]) == parse_datetime("2025-02-11T10:00:00+01:00")
    assert first_notice_deadline(documents, []) == parse_datetime("2025-01-10T10:00:00+01:00")
    assert first_notice_deadline([], []) is None


def file(title, role="swz", **kwargs):
    return {"title": title, "file_name": f"{title}.pdf", "role": role, **kwargs}


def test_set_status_complete():
    r = {}
    set_status(r, [file("SWZ", path="a"), file("Rysunek", "other", skipped="design_documentation")])
    assert r["status"] == "complete"
    assert r["reason"] is None
    assert r["key_unavailable"] == []
    assert r["files_skipped"] == {"design_documentation": 1}


def test_set_status_partial():
    r = {}
    set_status(
        r,
        [
            file("SWZ", path="a"),
            file("OPZ", "opz"),
            # Neither counts as unavailable.
            file("Wynik", "other", after_deadline=True),
            file("SWZ stara", superseded=True),
        ],
    )
    assert r["status"] == "partial"
    assert r["reason"] == "1 of 3 key files unavailable"
    assert r["key_unavailable"] == [{"role": "opz", "title": "OPZ"}]


def test_set_status_note():
    r = {"unavailable_note": "the OPZ's drawings aren't listed"}
    set_status(r, [file("SWZ", path="a")])
    assert r["status"] == "partial"
    assert r["reason"] == "the OPZ's drawings aren't listed"


def test_set_status_restricted():
    r = {"documents_restricted": True}
    set_status(r, [file("Wynik", "other", path="a", after_deadline=True)])
    assert (r["status"], r["reason"]) == ("partial", RESTRICTED_REASON)


def test_set_status_nothing_stored():
    r = {}
    set_status(r, [file("SWZ")])
    assert "status" not in r


def test_merge_no_previous():
    crawled = row([])
    assert merge(crawled, None) is crawled


def test_merge_manual():
    previous = row(
        [
            file("SWZ", path="KU_1_25/hand/SWZ.pdf", published_at="2025-01-01T12:00:00+01:00"),
            {**notice_document("2025-01-01T00:00:00+01:00", "2025-02-01T10:00:00+01:00"), "url": "a"},
            {**notice_document("2024-12-01T00:00:00+01:00", "2025-01-01T10:00:00+01:00"), "url": "b"},
        ],
        collection="manual",
        status="partial",
        reason="set by hand",
    )
    found = {**notice_document("2025-01-01T00:00:00+01:00", "2025-02-10T10:00:00+01:00"), "url": "a"}
    merged = merge(row([found, file("SWZ", path="KU_1_25/crawl/SWZ.pdf")]), previous)
    # The manual row is kept, with the crawl's notices in place of its own by URL, and its status and reason as set by
    # hand.
    assert [d.get("url") for d in merged["documents"]] == [None, "b", "a"]
    assert merged["documents"][0]["path"] == "KU_1_25/hand/SWZ.pdf"
    assert merged["documents"][2]["bid_deadline"] == "2025-02-10T10:00:00+01:00"
    assert merged["documents"][2]["after_deadline"] is False
    assert (merged["status"], merged["reason"]) == ("partial", "set by hand")


def test_merge_manual_no_notices():
    previous = row([file("SWZ", path="a")], collection="manual")
    assert merge(row([file("SWZ", path="b")]), previous) is previous


def test_merge_crawl_stored_nothing():
    previous = row([file("SWZ", path="a", published_at="2025-01-01T12:00:00+01:00")])
    # A crawl that resolved no notice changes nothing.
    assert merge(row([file("SWZ", error="HTTP 500")]), previous) is previous


def test_merge_crawl_stored_only_notices():
    previous = row([file("SWZ", path="a", published_at="2025-01-01T12:00:00+01:00")])
    found = notice_document("2025-01-01T00:00:00+01:00", "2025-02-12T10:00:00+01:00")
    crawled = row([found], bid_deadline_final="2025-02-12T10:00:00+01:00")
    merged = merge(crawled, previous)
    # The earlier files are kept, with the notices and deadlines found now.
    assert [d["title"] for d in merged["documents"]] == ["SWZ", found["title"]]
    assert merged["bid_deadline_final"] == "2025-02-12T10:00:00+01:00"
    assert merged["status"] == "complete"


def test_merge_keeps_stored_files():
    published = "2025-01-01T12:00:00+01:00"
    previous = row(
        [
            file("SWZ", path="a", published_at=published),
            file("OPZ", "opz", path="b", published_at=published),
            file("Gone", "annex", path="c", published_at=published),
        ]
    )
    crawled = row(
        [
            # Not stored now: the stored file is kept.
            file("SWZ", published_at=published, error="HTTP 500"),
            # Not downloaded now: the stored file is kept.
            file("OPZ", "opz", published_at=published, error=DOWNLOADS_FALSE_ERROR),
            file("New", "annex", path="d", published_at=published),
        ]
    )
    merged = merge(crawled, previous)
    # A file the platform no longer lists is kept too.
    assert sorted(d["path"] for d in merged["documents"]) == ["a", "b", "c", "d"]
    assert merged["status"] == "complete"


def test_merge_download_pending():
    published = "2025-01-01T12:00:00+01:00"
    previous = row([file("SWZ", path="a", published_at=published), file("OPZ", "opz", error="too large")])
    crawled = row([file("SWZ", path="a2", published_at=published), file("OPZ", "opz", error=DOWNLOADS_FALSE_ERROR)])
    opz = next(d for d in merge(crawled, previous)["documents"] if d["title"] == "OPZ")
    # The earlier reason is more informative.
    assert opz["error"] == "too large"
    assert opz["download_pending"] is True


def test_date_discrepancies():
    r = row(
        [
            notice_document("2025-01-05T00:00:00+01:00", "2025-02-20T10:00:00+01:00"),
            {
                "title": "Załącznik po zmianach",
                "published_at": "2025-01-05T12:00:00+01:00",
            },
            {"title": "SWZ (01.01.2025 r.)", "published_at": "2024-12-20T12:00:00+01:00"},
            {"title": "Informacja z otwarcia ofert", "published_at": "2025-02-01T12:00:00+01:00"},
        ],
        bid_deadline_original="2025-02-12T10:00:00+01:00",
    )
    checks = [d["check"] for d in date_discrepancies(r)]
    assert checks == [
        "final deadline before the original",
        "a notice's deadline after the final deadline",
        "a modified version dated the first notice's day",
        "a file dated before the first notice",
        "a file dated before the date in its name",
        "an opening report before the final deadline",
    ]


def test_date_discrepancies_none():
    r = row([notice_document("2025-01-05T00:00:00+01:00", "2025-02-10T10:00:00+01:00")])
    assert date_discrepancies(r) == []


def test_parse_datetime_polish():
    assert parse_datetime("2025-02-10 10:00").utcoffset() == dt.timedelta(hours=1)
