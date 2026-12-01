__review_status__ = "unreviewed"
__generated_by__ = "claude-code/claude-opus-5-5"
__generated_at__ = "2026-11-30"

import asyncio
import collections
import csv
import datetime as dt
import json
import re
import signal
from http import HTTPStatus
from pathlib import Path

import scrapy

from generic_scrapy.base_spiders.base_spider import BaseSpider
from generic_scrapy.poland.common import (
    DOWNLOADS_FALSE_ERROR,
    EMPTY_FILE_ERROR,
    EMPTY_SHA256,
    HTML_PAGE_ERROR,
    HTML_RE,
    MAX_FILE_SIZE,
    SKIPPABLE_FILE_SIZE,
    TENDER_ID_RE,
    copy_deadline,
    describe_file,
    file_sha256,
    host,
    manifest_lock,
    parse_datetime,
    require_store,
    same_buyer,
    save_file,
    split_sets,
    versioned_path,
    write_bytes,
    write_manifest,
    zip_directory,
    zip_members,
)
from generic_scrapy.poland.eb2b import EB2B_HOSTS, EB2B_LIMIT_ERROR, EB2B_LIMIT_RE, EB2B_SLOT, EB2BMixin
from generic_scrapy.poland.ezamowienia import DELETED_AUTOMATICALLY, EZamowieniaMixin, bzp_html_open
from generic_scrapy.poland.josephine import JOSEPHINE_HOST, JosephineMixin
from generic_scrapy.poland.links import LinksMixin
from generic_scrapy.poland.logintrade import LogintradeMixin
from generic_scrapy.poland.marketplanet import MARKETPLANET_HOSTS, MarketplanetMixin
from generic_scrapy.poland.names import (
    NAME_PUBLICATION_DATE_RE,
    contract_notice,
    modified,
    opening,
    opening_report,
    post_deadline,
    skippable,
)
from generic_scrapy.poland.smartpzp import SMARTPZP_SLOT, SmartPZPMixin
from generic_scrapy.poland.ted import TEDMixin, ted_publication_number, ted_xml_open
from generic_scrapy.poland.zeto import ZETO_HOSTS, ZETO_OFFER_RE, ZetoMixin

JSON_ERROR_RE = re.compile(rb'\s*\{\s*"success"\s*:\s*false\b')
TED_NUMBER_RE = re.compile(r"^TED (\d+)-\d{4}")
OJS_COPY_RE = re.compile(r"OJS\d{3}-0*(\d+)")
RESTRICTED_REASON = "the notice restricts the procurement documents, which the platform's public page may not list"
# The start of an e-Zamówienia attachment's file name, its document's objectId.
EZAMOWIENIA_DOCUMENT_ID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?:_\d+)?__")
# PKP PLK's platform cuts downloads at random points and ignores Range requests, so larger files rarely complete.
HOST_MAX_FILE_SIZE = {"platformazakupowa.plk-sa.pl": 200 * 1000 * 1000}
# The end of a ZIP file, which holds its member list unless the archive has thousands of members.
ZIP_TAIL_SIZE = 64 * 1024
# Controls collected at a time, in priority order. They share the per-domain download slots.
CONCURRENT_CONTROLS = 8
# Runs older than this are deleted, unless they hold a control's latest row.
RUNS_KEPT_DAYS = 30
PRIORITY_GROUPS = [
    ("cn_test", lambda row: row.get("cn_split") == "test"),
    ("art124_test", lambda row: row.get("art124_split") == "test"),
    ("dev", lambda row: "dev" in {row.get("cn_split"), row.get("art124_split")}),
    ("art124_train", lambda row: row.get("art124_split") == "train"),
    ("cn_aux", lambda row: row.get("cn_split") == "aux"),
]
GROUP_ORDER = {name: i for i, (name, _) in enumerate(PRIORITY_GROUPS)}
# Check a platform's terms of use before adding an adapter for it.
PLATFORMS = {"marketplanet", "logintrade", "eb2b", "smartpzp", "zeto", "josephine"}


# "; ", or a space before another notice number ("107357-2024 234846-2024", "2022/BZP 00524843 2022/BZP 00484450"),
# not the space inside one ("2022/BZP 00524843", "2023/S 163-514701").
NOTICE_SEPARATOR_RE = re.compile(r";\s*|(?<!/S)\s+(?=\d+-\d{4}\b|\d{4}/(?:S|BZP)\b)")


def first_appeal_at(documents):
    """Return when the first appeal document was published, after which documents can reveal the appeal's grounds."""
    dates = [date for d in documents if d.get("role") == "appeal" and (date := parse_datetime(d.get("published_at")))]
    return min(dates).isoformat() if dates else None


def after_deadline(document, published, deadline):
    """
    Return whether the document was published after the deadline.

    Platforms date some files by day only (midnight). Such a file on the deadline's day is after it if it's the opening
    report or the amount for the contract, which follow the deadline.
    """
    if published > deadline:
        return True
    midnight = published.timetz().replace(tzinfo=None) == dt.time()
    same_day = published.date() == deadline.astimezone(published.tzinfo).date()
    return midnight and same_day and opening(document)


def open_procedure(store, documents):
    """Return whether the row's notices say its procedure has one offers deadline (open or basic), none otherwise."""
    kinds = {
        ted_xml_open((store / d["data_path"]).read_text(encoding="utf-8")) for d in documents if d.get("data_path")
    }
    kinds |= {
        bzp_html_open((store / d["path"]).read_text(encoding="utf-8"))
        for d in documents
        if notice(d) and (d.get("path") or "").endswith(".html") and "/notices/" in f"/{d['path']}"
    }
    return True in kinds and False not in kinds


def opened_on(documents, deadline):
    """Return whether an opening report is dated the deadline's day, showing that the deadline wasn't extended."""
    return any(
        not notice(d)
        and opening_report(d)
        and (published := parse_datetime(d.get("published_at")))
        and published.date() == deadline.astimezone(published.tzinfo).date()
        for d in documents
    )


def first_round_deadline(documents, final):
    """
    Return the deadline of an open or basic procedure whose opening report precedes the final deadline, or None.

    Such a procedure has one offers deadline, set by its notice and their changes. A platform's later deadline is for
    additional offers from tied bidders (art. 248), final offers after negotiations (art. 275 pkt 2 and 3) or a
    repeated step, so the deadline is the latest notice deadline on or before the first opening report.
    """
    reports = [
        published
        for d in documents
        if not notice(d)
        and opening_report(d)
        and (published := parse_datetime(d.get("published_at")))
        and published.date() < final.astimezone(published.tzinfo).date()
    ]
    if not reports:
        return None
    first = min(reports)
    deadlines = [
        (parse_datetime(d.get("published_at")), parse_datetime(d["bid_deadline"]))
        for d in documents
        if notice(d) and d.get("bid_deadline")
    ]
    # A notice after the opening that sets a later deadline is for lots with their own deadlines.
    if any(published and published > first and deadline > first for published, deadline in deadlines):
        return None
    return max((deadline for _, deadline in deadlines if deadline <= first), default=None)


def extends(document, deadline):
    """Return whether the document, published after the deadline, shows that the deadline was extended."""
    published = parse_datetime(document.get("published_at"))
    if not published or published <= deadline or document.get("role") == "appeal":
        return False
    if post_deadline(document):
        return False
    return not (opening(document) and published.date() == deadline.date())


def notice(document):
    """Return whether the document is a notice, marked by the crawl, or by its path or URL in older rows."""
    return bool(
        document.get("notice")
        or {"ted", "notices"} & set(Path(document.get("path") or "").parts)
        or (document.get("url") or "").startswith(("https://ted.europa.eu/", "http://ted.europa.eu/"))
    )


def document_id(document):
    """Return the platform's ID of an e-Zamówienia document, also in the path of an older row's stored document."""
    if document.get("document_id"):
        return document["document_id"]
    parts = Path(document.get("path") or "").parts
    if "links" in parts[:-1]:
        return parts[parts.index("links") + 1]
    if "attachments" in parts[:-1] and "__" in parts[-1] and EZAMOWIENIA_DOCUMENT_ID_RE.match(parts[-1]):
        return parts[-1].split("__", 1)[0]
    return None


def merge(row, previous):
    """
    Return the crawled row, with the stored documents of the manifest's row that the crawl didn't store.

    Return the manifest's row instead if it was collected manually (with the crawl's notices), or if the crawl stored
    nothing but it did.
    """
    if previous is None:
        return row
    if previous.get("collection") == "manual":
        # The notices' deadlines date each change to the bid deadline, which the files collected by hand may not show.
        found = [d for d in row["documents"] if notice(d)]
        if not found:
            return previous
        keys = {d.get("url") or d["title"] for d in found}
        kept = [d for d in previous["documents"] if not notice(d) or (d.get("url") or d["title"]) not in keys]
        # Notices don't change the status, and a manual row's status and reason can be set by hand.
        if final := parse_datetime(previous.get("bid_deadline_final")):
            for document in found:
                if published := parse_datetime(document.get("published_at")):
                    document["after_deadline"] = after_deadline(document, published, final)
        return {**previous, "documents": kept + found}
    if stored(previous) and not stored(row):
        # A crawl that resolved no notice (e.g. a failed TED search) changes nothing. One that found the notices but
        # stored no file keeps the earlier files, with the notices and deadlines found now.
        if not any(notice(d) for d in row["documents"]):
            return previous
        kept = {**previous, "documents": [d for d in previous["documents"] if not notice(d)]}
        for key in ("notice_ids", "bid_deadline_original", "bid_deadline_final", "documents_restricted"):
            if row.get(key):
                kept[key] = row[key]
        kept["documents"].extend(d for d in row["documents"] if notice(d))
        return finish(kept)

    def unique(documents, value):
        counts = collections.Counter(v for d in documents if (v := value(d)))
        return {v for v, n in counts.items() if n == 1}

    # An e-Zamówienia document's ID is unique, except a link's, whose files share it. A file's URL is stable on
    # e-Zamówienia links, eB2B, Zeto and JOSEPHINE; Marketplanet's change with each page view, so they never match, and
    # SmartPZP's are the procedure's, so they aren't unique.
    stable_ids = unique(row["documents"], document_id) & unique(previous["documents"], document_id)

    def url(document):
        return document.get("url")

    stable_urls = unique(row["documents"], url) & unique(previous["documents"], url)

    def identities(document):
        keys = []
        if (identifier := document_id(document)) in stable_ids:
            keys.append(("id", identifier))
        if document.get("url") in stable_urls:
            keys.append(("url", document["url"]))
        # A title can change, like when a platform's folder is added to it. Versions can share a title and a name.
        if name := document.get("file_name"):
            published = document.get("published_at")
            keys.extend([(document.get("title"), name, published), (document.get("title"), name), (name, published)])
        else:
            keys.append((document.get("title"), None))
        return keys

    # A procedure can list several files with the same name.
    old = collections.defaultdict(list)
    # The stored files of each e-Zamówienia link, which a failed link's single document replaces.
    links = collections.defaultdict(list)
    reasons = {}
    for document in previous["documents"]:
        if has_file(document):
            for key in identities(document):
                old[key].append(document)
            if "links" in Path(document["path"]).parts:
                links[document_id(document)].append(document)
        elif document.get("error") and document["error"] != DOWNLOADS_FALSE_ERROR:
            for key in identities(document):
                reasons.setdefault(key, document["error"])
    used = set()

    def match(document):
        for key in identities(document):
            while old[key] and id(old[key][0]) in used:
                old[key].pop(0)
            if old[key]:
                used.add(id(old[key][0]))
                return old[key].pop(0)
        return None

    documents = []
    for document in row["documents"]:
        group = links.get(document.get("document_id")) if document.get("error") and not document.get("path") else None
        if folder := document.get("folder_path"):
            # A platform folder whose page failed keeps the files stored from it.
            group = [d for d in previous["documents"] if d.get("path", "").startswith(f"{folder}/")] or None
        if group and not any(id(d) in used for d in group):
            used.update(id(d) for d in group)
            documents.extend(group)
            continue
        previous_document = match(document)
        if not document.get("path") and previous_document:
            documents.append(previous_document)
        else:
            if document.get("error") == DOWNLOADS_FALSE_ERROR:
                # The earlier reason, if any, is more informative. download_pending marks the file for a later crawl.
                reason = next((reasons[key] for key in identities(document) if key in reasons), None)
                document["error"] = reason or document["error"]
                document["download_pending"] = True
            documents.append(document)
    # Documents that the platform no longer lists, unless the crawl stored their file again. Notices are found again on
    # every crawl, so one that the crawl didn't find isn't the procedure's, unless the control has no notice number.
    paths = {d["path"] for d in documents if d.get("path")}
    documents.extend(
        d
        for d in {id(d): d for remaining in old.values() for d in remaining}.values()
        if id(d) not in used and d["path"] not in paths and (not notice(d) or not row["notice_ids"])
    )
    if not row["notice_ids"] and not row["bid_deadline_original"]:
        row["bid_deadline_original"] = previous.get("bid_deadline_original")
    return finish({**row, "documents": documents})


def set_deadline_kinds(row):
    """
    Set the kinds of the row's original and final deadlines from its documents', or keep a platform page's.

    A procedure's notices all give one kind, so a notice's copy that doesn't say (a pre-eForms corrigendum) takes it,
    and so does a deadline from a platform's page, unless the procedure has two stages (the page can give either).
    """
    documents = [d for d in row["documents"] if d.get("bid_deadline")]
    procedure = {d["bid_deadline_kind"] for d in documents if d.get("bid_deadline_kind")}
    if len(procedure) == 1:
        for document in documents:
            document.setdefault("bid_deadline_kind", next(iter(procedure)))
    kinds = collections.defaultdict(set)
    for document in documents:
        if (deadline := parse_datetime(document["bid_deadline"])) and document.get("bid_deadline_kind"):
            kinds[deadline].add(document["bid_deadline_kind"])
    for key in ("bid_deadline_original", "bid_deadline_final"):
        if not (deadline := parse_datetime(row.get(key))):
            row.pop(f"{key}_kind", None)
        elif len(found := kinds.get(deadline, set())) == 1:
            row[f"{key}_kind"] = next(iter(found))
        elif procedure == {"tenders"}:
            row.setdefault(f"{key}_kind", "tenders")


def finish(row):
    """Flag the row's documents against its deadline, and set its first appeal and status from all its documents."""
    documents = row["documents"]
    set_deadline_kinds(row)
    # Documents from the manifest's row were flagged against its deadline.
    if final := parse_datetime(row.get("bid_deadline_final")):
        for document in documents:
            if published := parse_datetime(document.get("published_at")):
                document["after_deadline"] = after_deadline(document, published, final)
    else:
        for document in documents:
            document.pop("after_deadline", None)
    row["first_appeal_at"] = first_appeal_at(documents)
    set_status(row, files(documents))
    return row


def first_notice_deadline(documents, notice_ids):
    """
    Return the bid deadline of the procedure's first contract notice that has one, or None.

    Only notices of the kind the control cites (TED or BZP) count, as a row can also hold another procedure's notices;
    all count if it cites none. Among notices published the same day (a notice's versions, or lots), the earliest
    deadline counts.
    """
    ted = any("BZP" not in n for n in notice_ids) or not notice_ids
    bzp = any("BZP" in n for n in notice_ids) or not notice_ids
    notices = [
        d
        for d in documents
        if d.get("bid_deadline")
        and notice(d)
        and (ted if (d.get("url") or "").startswith("https://ted.europa.eu/") else bzp)
    ]
    # Contract notices, not corrigenda, including a second lot's contract notice published the same day.
    contract = [d for d in notices if contract_notice(d)]
    days = [(d.get("published_at") or "")[:10] for d in contract]
    if not days:
        return None
    return min(parse_datetime(d["bid_deadline"]) for d in contract if (d.get("published_at") or "")[:10] == min(days))


# Days a file can be dated before its procedure's first notice (buyers upload documents the day before it's published).
EARLY_DAYS = 3


def date_discrepancies(row):
    """Return the row's dates that disagree, for a person to review: ``[{"check", "detail"}]``."""
    out = []

    def add(check, detail):
        out.append({"check": check, "detail": detail})

    original, final = parse_datetime(row.get("bid_deadline_original")), parse_datetime(row.get("bid_deadline_final"))
    if original and final and final < original:
        add("final deadline before the original", f"{final.isoformat()} < {original.isoformat()}")
    for d in row["documents"]:
        if not (deadline := parse_datetime(d.get("bid_deadline"))):
            continue
        if final and deadline.date() > final.date():
            add("a notice's deadline after the final deadline", f"{d['title']}: {deadline.isoformat()}")
        if (published := parse_datetime(d.get("published_at"))) and deadline.date() < published.date():
            add("a deadline before its notice's publication", f"{d['title']}: {deadline.isoformat()}")
    notices = [d for d in row["documents"] if d.get("notice") and contract_notice(d) and d.get("published_at")]
    # A buyer publishes the documents when it sends the notice, which TED publishes days later.
    sent = min(
        (dt.date.fromisoformat(d.get("dispatched_on") or d["published_at"][:10]) for d in notices), default=None
    )
    first = min((dt.date.fromisoformat(d["published_at"][:10]) for d in notices), default=None)
    for d in row["documents"]:
        if d.get("notice") or not (published := parse_datetime(d.get("published_at"))):
            continue
        day = published.date()
        if sent and (sent - day).days > EARLY_DAYS:
            add("a file dated before the first notice", f"{d['title']}: {day} < {sent}")
        if match := NAME_PUBLICATION_DATE_RE.search(d["title"]):
            try:
                named = dt.date(int(match.group(3)), int(match.group(2)), int(match.group(1)))
            except ValueError:
                named = None
            # A name can give an earlier date (a question's, or the document it answers), but not a later one.
            if named and (named - day).days > EARLY_DAYS:
                add("a file dated before the date in its name", f"{d['title']}: {day}")
        if first and day == first and modified(d):
            add("a modified version dated the first notice's day", d["title"])
        # The platform's deadline can be a later round's (additional offers, a repeated round).
        if opening_report(d) and final and day < final.astimezone(published.tzinfo).date():
            add("an opening report before the final deadline", f"{d['title']}: {day}")
    return out


def files(documents):
    """Return the documents that are files (saved, failed or skipped), leaving out notices."""
    return [d for d in documents if (d.get("file_name") or d.get("error") or "skipped" in d) and not notice(d)]


def different_buyers(control, resolutions):
    """Return why the control's notices aren't one buyer's (or the input's ``buyer``'s), or None."""
    named = [
        (notice, r["buyers"]) for notice, r in zip(control["notices"], resolutions, strict=True) if r.get("buyers")
    ]
    if control["buyer"]:
        named.insert(0, ("input", [control["buyer"]]))
    if all(same_buyer(named[0][1], buyers) for _, buyers in named[1:]):
        return None
    return "notices from different buyers: " + "; ".join(f"{'; '.join(b)} ({notice})" for notice, b in named)


def set_status(row, files):
    """
    Set the status from the files other than notices, if any is saved.

    Files are key unless ``skipped`` or ``superseded`` (a version the buyer deleted or replaced). If a notice restricts
    the procurement documents and no file published before the deadline is stored, the platform's public page may not
    list them, so the row isn't complete. (Many buyers give a public platform as the restricted URL.) A manual row's
    ``unavailable_note`` names unavailable key files that its documents don't list.
    """
    key = [d for d in files if not d.get("skipped") and not d.get("superseded")]
    unavailable = [d for d in key if not d.get("path") and not d.get("after_deadline")]
    row["files_skipped"] = dict(collections.Counter(d["skipped"] for d in files if d.get("skipped")))
    row["key_unavailable"] = [{"role": d["role"], "title": d["title"]} for d in unavailable]
    if any(d.get("path") for d in key):
        note = row.get("unavailable_note")
        row["status"] = "partial" if unavailable or note else "complete"
        reasons = [f"{len(unavailable)} of {len(key)} key files unavailable"] if unavailable else []
        row["reason"] = "; ".join([*reasons, note] if note else reasons) or None
        before_deadline = any(d.get("path") and not d.get("after_deadline") for d in key)
        if row.get("documents_restricted") and row["status"] == "complete" and not before_deadline:
            row["status"], row["reason"] = "partial", RESTRICTED_REASON


def has_file(document):
    """Return whether the document has a stored file that isn't empty."""
    return bool(document.get("path")) and document.get("sha256") != EMPTY_SHA256


def stored(row):
    """Return whether the row has a saved file other than a notice."""
    return any(has_file(document) and not notice(document) for document in row["documents"])


def compare(row, previous):
    """Compare a crawled row's files with a manually collected row's, by SHA-256, leaving out notices' copies."""

    # A manual row keeps the crawl's notices. TED caches each notice's PDF for a while and renders it again with a
    # new CreationDate and /ID, changing its SHA-256.
    def files(r):
        return {
            d["sha256"]: d
            for d in r["documents"]
            if d.get("sha256") and not {"ted", "notices"} & set(Path(d["path"]).parts)
        }

    def brief(d):
        return {key: d.get(key) for key in ("title", "published_at", "after_deadline")}

    crawled, manual = files(row), files(previous)
    return {
        "control_id": row["control_id"],
        "same": len(crawled.keys() & manual.keys()),
        "only_crawled": sorted(
            (brief(crawled[sha]) for sha in crawled.keys() - manual.keys()), key=lambda d: d["published_at"] or ""
        ),
        "only_manual": sorted(
            (brief(manual[sha]) for sha in manual.keys() - crawled.keys()), key=lambda d: d["published_at"] or ""
        ),
    }


class Poland(
    TEDMixin,
    EZamowieniaMixin,
    MarketplanetMixin,
    LogintradeMixin,
    EB2BMixin,
    SmartPZPMixin,
    ZetoMixin,
    JosephineMixin,
    LinksMixin,
    BaseSpider,
):
    """
    Per-procedure file collector for the Polish public-procurement portal (ezamowienia.gov.pl).

    The e-Zamówienia and TED code and the platform adapters are mixins in generic_scrapy/poland/.

    Entry modes:

    - Default: walks the SearchTenders catalogue (``Initiated`` tenders only).
    - ``-a from_date=YYYY-MM-DD -a until_date=YYYY-MM-DD``: walks contract notices in Board/Search by publication
      date, both days included, which reaches closed tenders too.
    - ``-a notice_numbers=<csv>``: resolves each control's BZP or TED notices (or tender IDs or documents URLs) to its
      procedure. ``-a priority=cn_test,art124_test`` selects priority groups, and ``-a controls=KU_1_24,KU_2_24``
      selects controls.

    For each tender, writes:
      - tender.json         — Search/GetTender response
      - documents.json      — Search/GetTenderDocuments response (every document version, including deleted ones)
      - notices.json        — the tender's contract notices and notice changes from Board/Search
      - notices/<number>.{html,json} — each notice's Board/GetNoticeHtmlBody, raw and parsed
      - attachments/<documentId>__<filename> — each document that still has a file

    The first two modes write to ``<FILES_STORE>/poland/<crawl_directory>/<tenderId>/``. Re-running with the same
    ``crawl_time`` skips tenders whose ``tender.json`` is already on disk. The ``notice_numbers`` mode writes to
    ``<FILES_STORE>/<output>/<control_id>/<tenderId>/`` (``output`` defaults to ``poland_tender_documents``), logs
    the crawl's rows to ``runs/<crawl_directory>.jsonl``, and merges them into a ``manifest.json`` (one JSON line per
    control) and a ``coverage.json`` report.
    """

    name = "poland"

    # BaseSpider
    default_from_date = "2021-01-01"

    custom_settings = {
        "DOWNLOADER_MIDDLEWARES": {
            # After UserAgentMiddleware (400).
            "generic_scrapy.poland.common.BrowserUserAgentMiddleware": 450,
        },
        "CONCURRENT_REQUESTS_PER_DOMAIN": 2,
        "DOWNLOAD_DELAY": 0.5,
        # The TED Search API answers bursts with HTTP 429, and ted.europa.eu with a WAF challenge. TED's fair usage
        # policy allows 700 requests a minute, and 600 notice views or downloads in 6 minutes.
        # https://ted.europa.eu/en/fair-usage-policy-on-ted
        "DOWNLOAD_SLOTS": {
            "api.ted.europa.eu": {"concurrency": 1, "delay": 1},
            "ted.europa.eu": {"concurrency": 1, "delay": 2},
            # eB2B limits downloads in a short time across its subdomains (see eb2b_request).
            EB2B_SLOT: {"concurrency": 1, "delay": 5},
            SMARTPZP_SLOT: {"concurrency": 1, "delay": 2},
        },
        "RETRY_TIMES": 5,
        # Board/Search can take a minute to answer.
        "DOWNLOAD_TIMEOUT": 180,
        # Only attachments and notice bodies are cached (API calls set dont_cache), so re-runs see new documents.
        "HTTPCACHE_ENABLED": True,
        "HTTPCACHE_DIR": "data/poland/_httpcache",
        "HTTPCACHE_EXPIRATION_SECS": 0,
        "HTTPCACHE_IGNORE_HTTP_CODES": [202, 400, 403, 404, 429, 500, 502, 503, 504],
        "DOWNLOAD_MAXSIZE": 512 * 1024 * 1024,
        "DOWNLOAD_WARNSIZE": 128 * 1024 * 1024,
    }

    def __init__(
        self,
        *args,
        notice_numbers=None,
        priority=None,
        controls=None,
        platforms=None,
        output=None,
        skip_large=None,
        downloads=None,
        host_max_size=None,
        concurrent_controls=None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.notice_numbers = notice_numbers
        self.controls = set(controls.split(",")) if controls else None
        # The group of every control in the CSV, if it has split columns.
        self.groups = None
        self.output = output or "poland_tender_documents"
        self.priority = priority.split(",") if priority else None
        self.skip_large = skip_large != "false"
        self.downloads = downloads != "false"
        # In MB, for every host with a limit, like PKP PLK's.
        self.host_max_file_size = HOST_MAX_FILE_SIZE
        if host_max_size:
            self.host_max_file_size = dict.fromkeys(HOST_MAX_FILE_SIZE, int(host_max_size) * 1000 * 1000)
        self.platforms = PLATFORMS if platforms is None else {name for name in platforms.split(",") if name}
        if unknown := self.platforms - PLATFORMS:
            raise ValueError(f"unknown platforms: {', '.join(sorted(unknown))}")
        self.manifest = []
        self.manifest_file = None
        self.draining = False
        self.control_slots = asyncio.Semaphore(int(concurrent_controls or CONCURRENT_CONTROLS))
        self.skipped = []
        self._yielded = 0
        self._seen = set()

    async def start(self):
        self.output_directory()
        if self.notice_numbers:
            for request in self.control_requests():
                yield request
        elif self.from_date:
            day = self.from_date
            while day <= self.until_date:
                yield self.board_search_request(
                    {
                        "NoticeType": "ContractNotice",
                        "PublicationDateFrom": day.strftime("%Y-%m-%dT00:00:00"),
                        "PublicationDateTo": day.strftime("%Y-%m-%dT23:59:59"),
                    },
                    callback=self.parse_board_search,
                )
                day += dt.timedelta(days=1)
        else:
            yield scrapy.Request(self.SEARCH_URL.format(page=1), meta={"dont_cache": True}, callback=self.parse_search)

    # Default and date modes.

    # notice_numbers mode.

    def prune_runs(self, directory):
        """Delete runs older than ``RUNS_KEPT_DAYS``, keeping any that holds a control's latest row."""
        cutoff = (self.crawl_time - dt.timedelta(days=RUNS_KEPT_DAYS)).strftime("%Y%m%d_%H%M%S")
        seen = set()
        # The file names are the crawls' start times, so they sort from newest to oldest in reverse.
        for path in sorted(directory.glob("*.jsonl"), reverse=True):
            with path.open(encoding="utf-8") as f:
                controls = {json.loads(line)["control_id"] for line in f if line.strip()}
            if path.stem < cutoff and controls <= seen:
                self.logger.info("Deleting %s: old, and each of its controls has a later row", path)
                path.unlink()
            seen |= controls

    def output_directory(self):
        return require_store(Path(self.settings["FILES_STORE"], self.output))

    def control_requests(self):
        directory = self.output_directory() / "runs"
        directory.mkdir(parents=True, exist_ok=True)
        # Log each control's row when it finishes, so that a crash or forced stop keeps finished controls.
        self.manifest_file = (directory / f"{self.crawl_directory}.jsonl").open("a", encoding="utf-8")
        signal.signal(signal.SIGUSR1, self.drain)

        with Path(self.notice_numbers).open(encoding="utf-8") as f:
            reader = csv.DictReader(f)
            rows = list(reader)
        if self.controls and (unknown := self.controls - {row["control_id"] for row in rows}):
            raise ValueError(f"controls not in {self.notice_numbers}: {', '.join(sorted(unknown))}")
        if {"cn_split", "art124_split"} & set(reader.fieldnames):
            self.groups = {
                row["control_id"]: next((name for name, test in PRIORITY_GROUPS if test(row)), None) for row in rows
            }
        controls = []
        for row in rows:
            group = next((name for name, test in PRIORITY_GROUPS if test(row)), None)
            if self.priority and group not in self.priority:
                continue
            if self.controls and row["control_id"] not in self.controls:
                continue
            notices = [notice for notice in NOTICE_SEPARATOR_RE.split(row["notice_ids"].strip()) if notice]
            control = {
                "control_id": row["control_id"],
                "group": group,
                "notices": notices,
                "buyer": row.get("buyer"),
                "procedure_url": row.get("procedure_url"),
            }
            if not row.get("procedure_url") and (not notices or row.get("missing_identifier") == "yes"):
                self.skipped.append(control)
            else:
                controls.append(control)
        controls.sort(key=lambda control: GROUP_ORDER.get(control["group"], len(GROUP_ORDER)))
        if self.sample:
            controls = controls[: self.sample]
        for i, control in enumerate(controls):
            # A placeholder request starts each control; its callback makes the other requests itself.
            yield scrapy.Request(
                f"data:,{control['control_id']}",
                callback=self.parse_control,
                cb_kwargs={"control": control},
                priority=-i,
                dont_filter=True,
                meta={"dont_cache": True},
            )

    def drain(self, _signum, _frame):
        """Skip the controls not yet started, so the crawl closes once the controls in progress finish."""
        self.logger.info("Received SIGUSR1, finishing the controls in progress")
        self.draining = True

    async def parse_control(self, _response, control):
        # The semaphore's waiters are first-in, first-out, so controls start in priority order.
        async with self.control_slots:
            if not self.draining:
                await self.collect_control(control)

    async def collect_control(self, control):
        directory = self.output_directory() / control["control_id"]
        row = {
            "control_id": control["control_id"],
            "group": control["group"],
            "notice_ids": control["notices"],
            "source": "unresolved",
            "procedure_url": None,
            "tender_ids": [],
            "bid_deadline_original": None,
            "bid_deadline_final": None,
            "documents": [],
            "status": "not_found",
            "reason": None,
            "collection": "crawl",
            "crawl": self.crawl_directory,
        }
        resolutions = [await self.resolve(notice) for notice in control["notices"]]
        row["contract_type"] = next((r["contract_type"] for r in resolutions if r.get("contract_type")), None)
        if any(r.get("documents_restricted") for r in resolutions):
            row["documents_restricted"] = True
        if reason := different_buyers(control, resolutions):
            row["reason"] = reason
            self.log_row(row)
            return
        tender_ids = list(dict.fromkeys(r["tender_id"] for r in resolutions if r.get("tender_id")))
        if control["procedure_url"]:
            tender_ids = TENDER_ID_RE.findall(control["procedure_url"])[:1]
        ted_notices = {n["publication-number"]: n for r in resolutions for n in r.get("ted_notices", [])}
        deadlines = sorted(filter(None, (r.get("deadline") for r in resolutions)))
        originals = sorted(filter(None, (r.get("original_deadline", r.get("deadline")) for r in resolutions)))
        row["bid_deadline_original"] = originals[0].isoformat() if originals else None

        for tender_id in tender_ids:
            tender, documents = await self.collect_tender(tender_id, directory / tender_id)
            prefix = Path(control["control_id"], tender_id)
            for document in documents:
                if document.get("path"):
                    document["path"] = str(prefix / document["path"])
                    if changed := document.get("remote_changed"):
                        changed["previous_path"] = str(prefix / changed["previous_path"])
            row["documents"].extend(documents)
            row["tender_ids"].append(tender_id)
            if deadline := self.tender_final_deadline(tender):
                row["bid_deadline_final"] = max(filter(None, [row["bid_deadline_final"], deadline.isoformat()]))
            if not row["bid_deadline_original"] and (first := self.tender_first_deadline(tender)):
                row["bid_deadline_original"] = first.isoformat()
        urls = list(dict.fromkeys(u for r in resolutions for u in r.get("urls", [])))
        if control["procedure_url"]:
            urls = [control["procedure_url"]]
        platform = {}
        references = list(dict.fromkeys(ref for r in resolutions for ref in r.get("references", [])))
        if not tender_ids and urls and "marketplanet" in self.platforms and host(urls[0]).endswith(MARKETPLANET_HOSTS):
            resolution = next((r for r in resolutions if r.get("title") and r.get("published")), None)
            platform = await self.collect_marketplanet(urls[0], references, directory, resolution)
        elif not tender_ids and urls and "logintrade" in self.platforms and host(urls[0]).endswith("logintrade.net"):
            other_urls = [u for r in resolutions for u in r.get("other_urls", [])]
            platform = await self.collect_logintrade(urls[0], references, directory, other_urls, deadlines)
        elif not tender_ids and urls and "eb2b" in self.platforms and host(urls[0]).endswith(EB2B_HOSTS):
            platform = await self.collect_eb2b(urls[0], references, directory)
        elif not tender_ids and urls and "smartpzp" in self.platforms and host(urls[0]) == SMARTPZP_SLOT:
            platform = await self.collect_smartpzp(urls[0], references, directory)
        elif not tender_ids and urls and "zeto" in self.platforms and host(urls[0]) in ZETO_HOSTS:
            resolution = next((r for r in resolutions if r.get("title")), None)
            url = next((u for u in urls if ZETO_OFFER_RE.search(u)), urls[0])
            platform = await self.collect_zeto(url, references, directory, resolution)
        elif not tender_ids and urls and "josephine" in self.platforms and host(urls[0]) == JOSEPHINE_HOST:
            other_urls = [u for r in resolutions for u in r.get("other_urls", [])]
            platform = await self.collect_josephine(urls[0], references, directory, other_urls)
        if platform:
            row["documents"].extend(platform.get("documents", []))
            if platform.get("deadline"):
                row["bid_deadline_final"] = platform["deadline"].isoformat()
                if kind := platform.get("deadline_kind"):
                    row["bid_deadline_final_kind"] = kind
        notices = self.ted_documents(ted_notices.values())
        if not tender_ids:
            notices.extend(self.bzp_documents(resolutions, directory))
        for document in notices:
            document["notice"] = True
        ted = [d for d in notices if (d.get("url") or "").startswith("https://ted.europa.eu/")]
        await self.save_ted_data(ted, directory, ted_notices)
        row["documents"].extend(notices)
        # The deadline first announced, as a control can cite a later notice of its procedure.
        if first := first_notice_deadline(row["documents"], row["notice_ids"]):
            row["bid_deadline_original"] = first.isoformat()
        if not row["bid_deadline_final"]:
            # A buyer can extend the deadline without a TED notice, so a later document can show a later deadline.
            # The stored notices' deadlines include corrigenda's, read from their XML or text.
            stored = [
                parse_datetime(d["bid_deadline"]) for d in row["documents"] if notice(d) and d.get("bid_deadline")
            ]
            notice_deadline = max(deadlines + stored, default=None) or parse_datetime(row["bid_deadline_original"])
            # A platform's copy of a stored TED notice ("2024-OJS236-00739509-pl") shows no more than the notice.
            numbers = {
                match.group(1) for d in row["documents"] if notice(d) and (match := TED_NUMBER_RE.search(d["title"]))
            }
            others = [
                d
                for d in row["documents"]
                if not (match := OJS_COPY_RE.search(d["title"])) or str(int(match.group(1))) not in numbers
            ]
            if notice_deadline and (
                opened_on(others, notice_deadline) or not any(extends(d, notice_deadline) for d in others)
            ):
                row["bid_deadline_final"] = notice_deadline.isoformat()

        final = parse_datetime(row["bid_deadline_final"])
        if (
            final
            and open_procedure(directory.parent, row["documents"])
            and (earlier := first_round_deadline(row["documents"], final))
        ):
            row["bid_deadline_final"] = earlier.isoformat()
            final = earlier
        if final:
            for document in row["documents"]:
                if published := parse_datetime(document.get("published_at")):
                    document["after_deadline"] = after_deadline(document, published, final)
        set_deadline_kinds(row)
        row["first_appeal_at"] = first_appeal_at(row["documents"])
        await self.save_ted_notices(ted, directory)

        # A link to another site has no file name, but counts as a file that wasn't downloaded. Notices alone don't
        # make a procedure's documents found.
        files = [
            d
            for d in row["documents"]
            if (d.get("file_name") or d.get("error") or "skipped" in d) and d not in notices and not notice(d)
        ]
        if tender_ids:
            row["source"] = "ezamowienia"
            row["procedure_url"] = self.PROCEDURE_URL.format(id=tender_ids[0])
            deleted = sum(d.get("state") == DELETED_AUTOMATICALLY for d in files)
            row["reason"] = f"e-Zamówienia deleted the files ({deleted} of {len(files)} deleted automatically)"
        elif urls:
            row["source"] = f"platform:{host(urls[0])}"
            row["procedure_url"] = next(iter(platform.get("urls", [])), urls[0])
            errors = collections.Counter(d["error"] for d in files if d.get("error"))
            if files and errors:
                row["reason"] = "no file downloaded: " + "; ".join(f"{e} ({n})" for e, n in errors.most_common())
            else:
                row["reason"] = platform.get("error") or (
                    "no files on the procedure page"
                    if platform
                    else "no tender in progress on e-Zamówienia with the notice's number or title"
                    if host(urls[0]) == "ezamowienia.gov.pl"
                    else "no adapter for the platform"
                )
        else:
            row["reason"] = "; ".join(r["error"] for r in resolutions if r.get("error")) or "no documents URL"
        for document in row["documents"]:
            if document.get("path"):
                describe_file(document, self.output_directory() / document["path"])
        set_status(row, files)

        self.log_row(row)

    def log_row(self, row):
        self.manifest.append(row)
        self.manifest_file.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.manifest_file.flush()

    async def resolve(self, notice):
        """Resolve a notice number to a tender ID or documents URL, with its notices and bid deadline."""
        if publication_number := ted_publication_number(notice):
            return await self.resolve_ted(publication_number)
        if "/BZP " in notice:
            return await self.resolve_bzp(notice)
        # A tender ID or documents URL, for a procedure that its notices don't lead to.
        if TENDER_ID_RE.fullmatch(notice):
            return {"tender_id": notice}
        if notice.startswith("https://"):
            return {"urls": [notice]}
        return {"error": f"{notice}: unsupported notice number"}

    def closed(self, _reason):
        if not self.manifest_file:
            return
        self.manifest_file.close()
        directory = self.output_directory()
        # Crawls of other controls can close at the same time.
        with manifest_lock(directory):
            self.merge_manifest(directory)

    def merge_manifest(self, directory):
        """Merge the crawl's rows into the store's manifest, and write its coverage."""
        rows = {}
        if (directory / "manifest.json").exists():
            with (directory / "manifest.json").open(encoding="utf-8") as f:
                rows = {row["control_id"]: row for row in map(json.loads, f)}
        comparisons = []
        for row in self.manifest:
            previous = rows.get(row["control_id"])
            if self.groups is None and previous:
                row["group"] = previous["group"]
            # A manual row keeps its files. The comparison lets a person decide whether it cedes to the crawled row.
            if previous and previous.get("collection") == "manual" and stored(row):
                comparisons.append(compare(row, previous))
            rows[row["control_id"]] = merge(row, previous)
        # Splits change, so every row takes its group from the CSV, not only the rows crawled.
        for control_id, group in (self.groups or {}).items():
            if control_id in rows:
                rows[control_id]["group"] = group
        manifest = sorted(
            rows.values(), key=lambda row: (GROUP_ORDER.get(row["group"], len(GROUP_ORDER)), row["control_id"])
        )
        write_manifest(directory, manifest)

        counts = collections.defaultdict(collections.Counter)
        for row in manifest:
            counts[row["group"]][row["status"]] += 1
        for control in self.skipped:
            counts[control["group"]]["skipped"] += 1
        coverage = {
            "by_group": {group: dict(counter) for group, counter in counts.items()},
            "by_source": dict(collections.Counter(row["source"] for row in manifest).most_common()),
            "not_found": [
                {key: row[key] for key in ("control_id", "group", "notice_ids", "source", "procedure_url", "reason")}
                for row in manifest
                if row["status"] != "complete"
            ],
            "skipped": [{key: c[key] for key in ("control_id", "group")} for c in self.skipped],
            "manual_comparison": comparisons,
            "date_discrepancies": {row["control_id"]: found for row in manifest if (found := date_discrepancies(row))},
            # Files that a crawl with downloads=false didn't download, for a later crawl.
            "pending_downloads": {
                row["control_id"]: n
                for row in manifest
                if (n := sum(bool(d.get("download_pending")) for d in row["documents"]))
            },
        }
        (directory / "coverage.json").write_text(json.dumps(coverage, ensure_ascii=False, indent=2), encoding="utf-8")
        self.prune_runs(directory / "runs")
        for group, counter in coverage["by_group"].items():
            self.logger.info("Coverage %s: %s", group, dict(counter))
        for c in comparisons:
            self.logger.info(
                "Manual row %s: %d files the same, %d only crawled (%d after the deadline), %d only manual",
                c["control_id"],
                c["same"],
                len(c["only_crawled"]),
                sum(bool(d["after_deadline"]) for d in c["only_crawled"]),
                len(c["only_manual"]),
            )

    # Per-tender collection, shared by all modes.

    # Platform adapters, for the notice_numbers mode.

    async def download_files(self, directory, files):
        """Download each ``(entry, path, request)``, smallest first, and set the entry's path or error."""
        for entry, path, request in sorted(files, key=lambda f: f[0]["size"] or 0):
            saved = path
            # Re-runs with the same crawl_time resume, as Marketplanet downloads aren't cached.
            if not (directory / path).exists() or (not (directory / path).stat().st_size and entry["size"] != 0):
                size = entry["size"] or 0
                if size > SKIPPABLE_FILE_SIZE and (category := skippable(entry["title"], entry.get("file_name"))):
                    # Kept if the download fails, so that the status doesn't depend on skip_large.
                    entry["skipped"] = category
                    if self.skip_large:
                        if path.suffix.lower() == ".zip":
                            entry["contents"] = await self.zip_contents(request, size)
                        continue
                if size > MAX_FILE_SIZE:
                    entry["error"] = "not downloaded (over 2 GB)"
                    continue
                if size > (limit := self.host_max_file_size.get(host(request.url), MAX_FILE_SIZE)):
                    entry["error"] = f"not downloaded (over {limit // 1000 // 1000} MB on this platform)"
                    continue
                if not self.downloads:
                    entry["error"] = DOWNLOADS_FALSE_ERROR
                    continue
                # Some files are hundreds of MB, and platforms can send them slowly.
                request.meta.update(
                    {"download_timeout": 1800, "max_retry_times": 1, "download_maxsize": MAX_FILE_SIZE}
                )
                response = await self.fetch_file(request)
                # The HTTP cache keeps an empty response.
                if response.status == HTTPStatus.OK and not response.body:
                    response = await self.fetch_file(request.replace(meta={**request.meta, "dont_cache": True}))
                if response.status != HTTPStatus.OK:
                    entry["error"] = f"HTTP {response.status}"
                    continue
                if not response.body and entry["size"] != 0:
                    entry["error"] = EMPTY_FILE_ERROR
                    continue
                # Platforms answer missing files, expired links and blocks with an HTML page. Check the body, not
                # the Content-Type, which some servers set to text/html for real documents.
                if HTML_RE.match(response.body[:512]) and not path.suffix.lower().startswith(".htm"):
                    entry["error"] = HTML_PAGE_ERROR
                    continue
                if JSON_ERROR_RE.match(response.body[:512]) and path.suffix.lower() != ".json":
                    message = json.loads(response.body).get("msg") or ""
                    entry["error"] = (
                        EB2B_LIMIT_ERROR if EB2B_LIMIT_RE.search(message) else f"platform error: {message}"
                    )
                    continue
                write_bytes(directory / path, response.body)
            elif self.downloads and (version := await self.changed_version(directory, path, request)):
                saved, entry["remote_changed"] = version
                entry.pop("bid_deadline", None)
                entry.pop("bid_deadline_kind", None)
            entry.pop("skipped", None)
            if saved.suffix.lower() == ".pdf" and "bid_deadline" not in entry:
                copy_deadline(entry, (directory / saved).read_bytes)
            entry["path"] = str(Path(directory.name, saved))
        await self.version_split_sets(directory, files)

    async def version_split_sets(self, directory, files):
        """Download again every part of a split set with a changed part, saving the new parts with one suffix."""
        for parts in split_sets(files):
            changed = sorted(
                (Path(e["path"]).relative_to(directory.name) for e, _, _ in parts if e.get("remote_changed"))
            )
            if not changed:
                continue
            # A re-split archive changes every part, and the new parts form a set only if their names match.
            suffix = file_sha256(directory / changed[0])[:8]
            for entry, path, request in parts:
                if not entry.get("path"):
                    continue
                if entry.get("remote_changed"):
                    saved, target = Path(entry["path"]).relative_to(directory.name), versioned_path(path, suffix)
                    if saved != target and not (directory / target).exists():
                        (directory / saved).rename(directory / target)
                        entry["path"] = str(Path(directory.name, target))
                elif version := await self.changed_version(directory, path, request, suffix):
                    entry["path"] = str(Path(directory.name, version[0]))
                    entry["remote_changed"] = version[1]
                    entry.pop("bid_deadline", None)

    async def changed_version(self, directory, path, request, suffix=None):
        """
        Return the new version's path and ``remote_changed`` record, if the platform's file differs from the stored.

        The request's meta can have the platform's ``remote_sha256``, or the listed ``remote_size`` and its
        ``size_tolerance``, the rounding of the displayed size. Without either, a stored file isn't checked. With a
        split set's suffix, the file is downloaded again and saved with it, without checking.
        """
        stored = directory / path
        if suffix:
            pass
        elif expected := request.meta.get("remote_sha256"):
            if expected == file_sha256(stored):
                return None
        elif (size := request.meta.get("remote_size")) and (tolerance := request.meta.get("size_tolerance")):
            # A size within the rounding can't tell whether the file changed; one outside it can.
            if abs(stored.stat().st_size - size) <= tolerance:
                return None
        else:
            return None
        meta = {"dont_cache": True, "download_timeout": 1800, "max_retry_times": 1, "download_maxsize": MAX_FILE_SIZE}
        response = await self.fetch_file(request.replace(meta={**request.meta, **meta}))
        if response.status != HTTPStatus.OK or HTML_RE.match(response.body[:512]):
            self.logger.warning("Changed on the platform, but the download failed: %s", stored)
            return None
        new_path, changed = save_file(directory, path, response.body, suffix)
        if changed:
            changed["previous_path"] = str(Path(directory.name, changed["previous_path"]))
            self.logger.warning("Changed on the platform: %s, saved as %s", stored, new_path)
            return new_path, changed
        return None

    async def zip_contents(self, request, size):
        """Return ``[name, size]`` for each member of a ZIP file, from two small range requests, or None."""
        meta = {"dont_cache": True, "download_maxsize": 2 * ZIP_TAIL_SIZE, "max_retry_times": 1}
        response = await self.fetch_file(
            request.replace(
                headers={**request.headers.to_unicode_dict(), "Range": f"bytes=-{ZIP_TAIL_SIZE}"},
                meta={**request.meta, **meta},
            )
        )
        if response.status != HTTPStatus.PARTIAL_CONTENT or not (location := zip_directory(response.body)):
            return None
        offset, length = location
        start = offset - (size - len(response.body))
        if start >= 0:
            return zip_members(response.body[start : start + length]) or None
        meta["download_maxsize"] = length + 1024
        response = await self.fetch_file(
            request.replace(
                headers={**request.headers.to_unicode_dict(), "Range": f"bytes={offset}-{offset + length - 1}"},
                meta={**request.meta, **meta},
            )
        )
        if response.status != HTTPStatus.PARTIAL_CONTENT:
            return None
        return zip_members(response.body) or None

    # HTTP helpers.

    async def fetch_file(self, request):
        """Download a file, waiting out eB2B's download limit (about 50 files an hour), unless draining."""
        while True:
            response = await self.fetch(request.copy())
            if response.status != HTTPStatus.OK or not JSON_ERROR_RE.match(response.body[:512]):
                return response
            match = EB2B_LIMIT_RE.search(json.loads(response.body).get("msg") or "")
            if not match or self.draining:
                return response
            minutes, seconds = int(match.group(1) or 0), int(match.group(2) or 0)
            self.logger.info("eB2B download limit: waiting %d min for %s", minutes + 1, request.url)
            # Free the control's slot while waiting, so that other controls can start.
            self.control_slots.release()
            try:
                await asyncio.sleep(minutes * 60 + seconds + 5)
            finally:
                await self.control_slots.acquire()

    async def fetch(self, url_or_request, *, cache=False):
        """Download a URL or request through the downloader middlewares. Return a status-0 response on failure."""
        request = url_or_request
        if isinstance(request, str):
            request = scrapy.Request(request, meta={"dont_cache": not cache}, dont_filter=True)
        try:
            return await self.crawler.engine.download_async(request)
        except Exception as e:  # noqa: BLE001 # download errors are reported per document
            self.logger.warning("Failed %s: %r", request.url, e)
            return scrapy.http.Response(request.url, status=0, request=request)

    async def get_json(self, url, retries=3):
        """Return the JSON body, retrying the server's ``{"error": …}`` responses (usually Elasticsearch timeouts)."""
        for _ in range(retries):
            response = await self.fetch(url)
            if response.status == HTTPStatus.OK:
                data = json.loads(response.body)
                if not (isinstance(data, dict) and "error" in data):
                    return data
            self.logger.debug("Retrying %s (HTTP %s)", url, response.status)
        return None
