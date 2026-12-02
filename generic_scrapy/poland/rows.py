"""A control's row in a manifest: merging crawls, deadlines, flags and status. Shared by the spider and commands."""

__review_status__ = "unreviewed"
__generated_by__ = "claude-code/claude-opus-5-5"
__generated_at__ = "2026-11-30"

import collections
import datetime as dt
import re
from pathlib import Path

from generic_scrapy.poland.common import DOWNLOADS_FALSE_ERROR, EMPTY_SHA256, parse_datetime, same_buyer
from generic_scrapy.poland.ezamowienia import bzp_html_open
from generic_scrapy.poland.names import (
    NAME_PUBLICATION_DATE_RE,
    contract_notice,
    modified,
    opening,
    opening_report,
    post_deadline,
)
from generic_scrapy.poland.ted import ted_xml_open

RESTRICTED_REASON = "the notice restricts the procurement documents, which the platform's public page may not list"


# The start of an e-Zamówienia attachment's file name, its document's objectId.
EZAMOWIENIA_DOCUMENT_ID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?:_\d+)?__")


PRIORITY_GROUPS = [
    ("cn_test", lambda row: row.get("cn_split") == "test"),
    ("art124_test", lambda row: row.get("art124_split") == "test"),
    ("dev", lambda row: "dev" in {row.get("cn_split"), row.get("art124_split")}),
    ("art124_train", lambda row: row.get("art124_split") == "train"),
    ("cn_aux", lambda row: row.get("cn_split") == "aux"),
]


GROUP_ORDER = {name: i for i, (name, _) in enumerate(PRIORITY_GROUPS)}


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
