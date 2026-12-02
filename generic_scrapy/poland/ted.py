__review_status__ = "unreviewed"
__generated_by__ = "claude-code/claude-opus-5-5"
__generated_at__ = "2026-12-02"

import asyncio
import datetime as dt
import html
import io
import json
import re
import tarfile
from http import HTTPStatus
from pathlib import Path

from scrapy import Selector
from scrapy.http import JsonRequest

from generic_scrapy.poland.common import (
    HTML_PAGE_ERROR,
    TENDER_ID_RE,
    WARSAW,
    compact,
    host,
    normalize_url,
    parse_datetime,
    reference_numbers,
    write_bytes,
)

TED_OJS_RE = re.compile(r"(\d{4})/S \d{3}-(\d{6})$")
TED_EFORMS_RE = re.compile(r"\d+-\d{4}$")
URL_DOCUMENT_RE = re.compile(r"<URL_DOCUMENT>\s*([^<\s]+)")
REFERENCE_NUMBER_RE = re.compile(r"<REFERENCE_NUMBER>\s*([^<]+?)\s*<")
# Some buyers copy another procedure's REFERENCE_NUMBER, but give the right one in the title.
TITLE_REFERENCE_RE = re.compile(r"<TITLE>\s*<P>[^<]*?\bnumer postępowania:?\s*([^\s<,;]+)", re.IGNORECASE)
TITLE_RE = re.compile(r"<TITLE>\s*<P>([^<]+)")
# Some buyers append the lot to the procedure's reference in a lot's identifier, e.g. "ZP.371.48.2024.KCCzęść 1".
LOT_SUFFIX_RE = re.compile(r"\s*(?:część|cz\.)\s*\w+$", re.IGNORECASE)
# Seconds to wait before retrying a request that TED's firewall challenged.
TED_CHALLENGE_DELAYS = (30, 120)
POLISH_OFFSETS = {dt.timedelta(hours=1), dt.timedelta(hours=2)}
TED_URL_FIELDS = ("document-url-lot", "document-restricted-url-lot", "submission-url-lot")
TED_FIELDS = [
    "publication-number",
    "publication-date",
    "notice-type",
    "procedure-identifier",
    "internal-identifier-proc",
    "internal-identifier-lot",
    "deadline-receipt-tender-date-lot",
    "deadline-receipt-tender-time-lot",
    "deadline-receipt-request",
    "ojs-number",
    "buyer-name",
    "buyer-country",
    "contract-nature",
    "title-proc",
    *TED_URL_FIELDS,
]


# A corrigendum's section IV.2.2: "IV.2.2", "IV Termin składania ofert…", "IV 2.2) Termin…", "4 IV 2" (section, label).
DEADLINE_CHANGE_RE = re.compile(r"\s*(?:(?:IV\s+)?IV\.2\.2|(?:4 )?IV\s+(?:2\.2\b|2$|Termin składania))")
# A corrigendum's new value as text: "Data: 07/06/2023 Czas lokalny: 10:00".
CHANGED_DATE_RE = re.compile(r"(?:Data|Date):\s*(\d{2})/(\d{2})/(\d{4})")
CHANGED_TIME_RE = re.compile(r"(?:Czas lokalny|Local time):\s*(\d{1,2}):(\d{2})")

# "Termin składania ofert: 21/07/2026 r. godz. 10:00", "02/07/2024 10:00:00 (UTC+2)".
DESCRIBED_DEADLINE_RE = re.compile(
    r"Termin składania ofert:?\s*(\d{2})[./](\d{2})[./](\d{4})\D{0,12}?(\d{1,2})[:.](\d{2})", re.IGNORECASE
)


# Pre-eForms procedure types whose notices give the deadline for requests to participate.
TWO_STAGE_PROCEDURES = (
    "PT_RESTRICTED",
    "PT_ACCELERATED_RESTRICTED",
    "PT_NEGOTIATED_WITH_PRIOR_CALL",
    "PT_COMPETITIVE_NEGOTIATION",
    "PT_ACCELERATED_NEGOTIATED",
    "PT_COMPETITIVE_DIALOGUE",
    "PT_INNOVATION_PARTNERSHIP",
)


class TEDMixin:
    """
    Resolve notices with the TED Search API and notice XML, for the Poland spider.

    The documents URL is BT-15, else the restricted-documents or submission URL; a pre-eForms notice has it only in its
    XML (``URL_DOCUMENT``). An eForms notice's procedure's other notices share its ``procedure-identifier`` and its
    reference number or title, as some buyers reuse an identifier. A pre-eForms notice's corrigenda are found by a
    full-text search for its OJ S number, keeping those whose XML corrects it, and by BT-758 for eForms change notices.
    The reference number is the latest contract notice's: its title's "numer postępowania" (procedure number), else
    ``REFERENCE_NUMBER``. If ``ted.europa.eu`` answers the XML with an AWS WAF challenge (HTTP 202), it's read from
    TED's daily package.
    """

    TED_SEARCH_URL = "https://api.ted.europa.eu/v3/notices/search"
    TED_XML_URL = "https://ted.europa.eu/en/notice/{n}/xml"
    TED_PACKAGE_URL = "https://ted.europa.eu/packages/daily/{year}{issue:05d}"
    TED_NOTICE_URL = "https://ted.europa.eu/en/notice/-/detail/{n}"
    TED_PDF_URL = "https://ted.europa.eu/pl/notice/{n}/pdf"

    async def resolve_ted(self, publication_number):
        notices = await self.ted_search(f"publication-number={publication_number}")
        if isinstance(notices, int):
            return {"error": f"{publication_number}: TED search failed (HTTP {notices})"}
        if not notices:
            return {"error": f"{publication_number}: not found in TED"}
        notice = notices[0]
        buyers = ted_buyers(notice)
        if "POL" not in (notice.get("buyer-country") or ["POL"]):
            return {"error": f"{publication_number}: not a Polish buyer's notice ({'; '.join(buyers)})"}
        if procedure := notice.get("procedure-identifier"):
            procedure_notices = await self.ted_search(f'procedure-identifier="{procedure}"')
            if isinstance(procedure_notices, list) and procedure_notices:
                # Some buyers reuse a procedure identifier across procedures.
                notices = [n for n in procedure_notices if same_procedure(notice, n)] or notices
        elif reference := ojs_reference(notice):
            # Pre-eForms corrigenda have no procedure identifier, but cite the notice's OJ S number. The full-text
            # search also matches other notices, even other countries', so keep one only if its XML corrects this one.
            corrigenda = await self.ted_search(f'notice-type=corr AND FT~"{reference}"')
            if isinstance(corrigenda, list):
                notices = [notice]
                for corrigendum in corrigenda:
                    xml, _ = await self.ted_notice_xml(corrigendum["publication-number"], corrigendum)
                    if xml and ted_xml_corrects(xml) == reference:
                        notices.append(corrigendum)
            # From November 2023, a pre-eForms notice is changed by eForms notices, which cite its publication number
            # (BT-758) and have a procedure identifier, which later notices share.
            changes = await self.ted_search(f'FT~"{publication_number}"')
            for change in changes if isinstance(changes, list) else []:
                if change["publication-number"] == publication_number or not change.get("procedure-identifier"):
                    continue
                xml, _ = await self.ted_notice_xml(change["publication-number"], change)
                if not xml or ted_xml_changed_notice(xml) != publication_number:
                    continue
                later = await self.ted_search(f'procedure-identifier="{change["procedure-identifier"]}"')
                known = {n["publication-number"] for n in notices}
                notices.extend(
                    n
                    for n in (later if isinstance(later, list) else [change])
                    if n["publication-number"] not in known and same_procedure(change, n)
                )
                break
        # Later notices can correct the reference number.
        latest = max(
            (n for n in notices if n.get("internal-identifier-proc") and n.get("notice-type", "").startswith("cn")),
            key=lambda n: n.get("publication-date") or "",
            default=notice,
        )
        result = {
            "buyers": buyers,
            "contract_type": next(iter(notice.get("contract-nature") or []), None),
            "ted_notices": notices,
            "original_deadline": self.ted_deadline(notice),
            "deadline": (
                self.ted_procedure_deadline(notice, notices)
                if notice.get("procedure-identifier")
                else self.ted_corrigendum_deadline(notices)
            ),
            # Fall back to the lots' identifiers, which some buyers use as the procedure's.
            "references": (
                reference_numbers(latest["internal-identifier-proc"])
                if latest.get("internal-identifier-proc")
                else list(
                    dict.fromkeys(LOT_SUFFIX_RE.sub("", ref) for ref in notice.get("internal-identifier-lot") or [])
                )
            ),
            "title": next(iter((notice.get("title-proc") or {}).values()), None),
            "published": parse_datetime(notice.get("publication-date")),
        }

        # Only a restricted URL (BT-615, eForms) means the documents need access, like an account or a request.
        if notice.get("document-restricted-url-lot") and not notice.get("document-url-lot"):
            result["documents_restricted"] = True
        urls = next(([u for u in notice.get(field) or [] if u] for field in TED_URL_FIELDS if notice.get(field)), [])
        if not urls:
            xml, error = await self.ted_notice_xml(publication_number, notice)
            if error:
                return {**result, "error": f"{publication_number}: {error}"}
            if xml:
                urls = URL_DOCUMENT_RE.findall(xml)
                if match := TITLE_REFERENCE_RE.search(xml) or REFERENCE_NUMBER_RE.search(xml):
                    result["references"] = reference_numbers(match.group(1))
                if match := TITLE_RE.search(xml):
                    result["title"] = html.unescape(match.group(1))
        urls = [normalize_url(url) for url in urls]
        for url in urls:
            if match := TENDER_ID_RE.search(url):
                tender_id = match.group(0)
                # Buyers copy another procedure's link into a notice (KIO_1224_26, KU_17_26).
                if not await self.tender_has_reference(tender_id, result["references"]) and (
                    found := await self.ezamowienia_tender_id(publication_number, notice)
                ):
                    tender_id = found
                return {**result, "tender_id": tender_id}
        if any(host(url) == "ezamowienia.gov.pl" for url in urls) and (
            tender_id := await self.ezamowienia_tender_id(publication_number, notice)
        ):
            return {**result, "tender_id": tender_id}
        result["other_urls"] = [normalize_url(u) for field in TED_URL_FIELDS for u in notice.get(field) or [] if u]
        return (
            {**result, "urls": list(dict.fromkeys(urls))}
            if urls
            else {**result, "error": f"{publication_number}: no documents URL"}
        )

    async def ted_notice_xml(self, publication_number, notice):
        """
        Return the notice's XML and an error.

        TED's firewall answers too many requests with HTTP 202 (a challenge). Wait and retry, as an OJ S issue's daily
        package, which also has the notice, is tens of MB.
        """
        for delay in (*TED_CHALLENGE_DELAYS, None):
            response = await self.fetch(self.TED_XML_URL.format(n=publication_number))
            if response.status == HTTPStatus.OK:
                return response.text, None
            if response.status != HTTPStatus.ACCEPTED:
                return None, None
            if delay:
                await asyncio.sleep(delay)
        issue, _, year = (notice.get("ojs-number") or "").partition("/")
        if not issue.isdigit():
            return None, "TED notice XML blocked (HTTP 202), and no OJ S issue"
        package = await self.fetch(self.TED_PACKAGE_URL.format(year=year, issue=int(issue)), cache=True)
        if package.status != HTTPStatus.OK:
            return None, f"TED notice XML blocked (HTTP 202), and daily package unavailable (HTTP {package.status})"
        number, _, year = publication_number.partition("-")
        # Packages name files like 00605630_2023.xml, or 568344_2022.xml before 2023.
        name = f"{int(number)}_{year}.xml"
        # Read the member in memory: the package is untrusted, so nothing is extracted to disk.
        with tarfile.open(fileobj=io.BytesIO(package.body), mode="r:gz") as archive:
            for member in archive:
                if member.isfile() and Path(member.name).name.lstrip("0") == name:
                    return archive.extractfile(member).read().decode(), None
        return None, f"TED notice XML blocked (HTTP 202), and not in daily package {year}/{issue}"

    @staticmethod
    def ted_deadline(notice):
        times = notice.get("deadline-receipt-tender-time-lot") or []
        deadlines = [
            ted_datetime(f"{date[:10]}T{times[i]}" if i < len(times) and times[i] else date)
            for i, date in enumerate(notice.get("deadline-receipt-tender-date-lot") or [])
        ]
        # Pre-eForms notices have one deadline, for tenders or requests to participate, as "deadline-receipt-request".
        requests = map(ted_datetime, notice.get("deadline-receipt-request") or [])
        return max(filter(None, deadlines), default=None) or max(filter(None, requests), default=None)

    @classmethod
    def ted_procedure_deadline(cls, notice, notices):
        """Return the notice's bid deadline, as moved by the procedure's later notices published before it."""
        deadline = cls.ted_deadline(notice)
        start = notice.get("publication-date") or ""
        for other in sorted(notices, key=lambda n: n.get("publication-date") or ""):
            published = (other.get("publication-date") or "")[:10]
            if published <= start[:10] or not deadline:
                continue
            if published > deadline.date().isoformat():
                break
            deadline = cls.ted_deadline(other) or deadline
        return deadline

    @classmethod
    def ted_corrigendum_deadline(cls, notices):
        """Return the bid deadline of the latest of the notice and its corrigenda to set one."""
        latest = max(filter(cls.ted_deadline, notices), key=lambda n: n.get("publication-date") or "", default=None)
        return cls.ted_deadline(latest) if latest else None

    def ted_documents(self, notices):
        documents = []
        contract_notices = 0
        for notice in sorted(notices, key=lambda n: (n.get("publication-date") or "", n["publication-number"])):
            if (notice.get("notice-type") or "").startswith("cn"):
                notice_role = "notice_change" if contract_notices else "notice"
                contract_notices += 1
            elif notice.get("notice-type") == "corr":
                notice_role = "notice_change"
            else:
                notice_role = "other"
            deadline = self.ted_deadline(notice)
            documents.append(
                {
                    "path": None,
                    "url": self.TED_NOTICE_URL.format(n=notice["publication-number"]),
                    "title": f"TED {notice['publication-number']} ({notice.get('notice-type')})",
                    "published_at": notice.get("publication-date"),
                    "role": notice_role,
                    "superseded": False,
                    # The notice's own bid deadline, as a later notice can change it.
                    "bid_deadline": deadline.isoformat() if deadline else None,
                }
            )
        return documents

    async def save_ted_data(self, documents, directory, notices):
        """
        Save each TED notice's XML, its data in full (eForms, or TED's earlier schema), and take its bid deadline.

        ``documents`` are in publication order. ``notices`` are the notices' search results, by publication number.
        """
        previous = previous_kind = None
        for document in documents:
            number = document["url"].rsplit("/", 1)[1]
            path = Path("ted", f"{number}.xml")
            xml = (directory / path).read_text(encoding="utf-8") if (directory / path).exists() else None
            if xml is None and (notice := notices.get(number)):
                xml, _ = await self.ted_notice_xml(number, notice)
                if xml:
                    write_bytes(directory / path, xml.encode())
            if not xml:
                continue
            document["data_path"] = str(Path(directory.name, path))
            document["dispatched_on"] = ted_xml_dispatched(xml)
            # The search API gives a corrigendum the notice's deadline even if it doesn't change it.
            deadline, timed, kind = ted_xml_deadline(xml)
            if deadline and not timed:
                # A corrigendum can change the date and not the time.
                if previous:
                    deadline = deadline.replace(hour=previous.hour, minute=previous.minute)
                elif (api := parse_datetime(document.get("bid_deadline"))) and api.date() == deadline.date():
                    deadline = api
            # Some buyers change the deadline only in the change's description, leaving the superseded one in BT-131.
            published = parse_datetime(document.get("published_at"))
            if deadline and published and deadline.date() < published.date():
                deadline = ted_xml_described_deadline(xml)
            document["bid_deadline"] = deadline.isoformat() if deadline else None
            # A pre-eForms corrigendum's deadline is of the kind its procedure's notices set.
            document["bid_deadline_kind"] = (kind or previous_kind) if deadline else None
            previous = deadline or previous
            previous_kind = kind or previous_kind

    async def save_ted_notices(self, documents, directory):
        """Save the Polish PDF of each TED notice published before the bid deadline."""
        for document in documents:
            number = document["url"].rsplit("/", 1)[1]
            if document["path"] or document.get("after_deadline"):
                continue
            document["file_name"] = f"{number}.pdf"
            path = Path("ted", document["file_name"])
            # TED renders the PDF on each download (its creation time, its current template), so keep the first.
            if (directory / path).exists():
                document["path"] = str(Path(directory.name, path))
                continue
            response = await self.fetch(self.TED_PDF_URL.format(n=number), cache=True)
            if response.status != HTTPStatus.OK:
                document["error"] = f"HTTP {response.status}"
            elif not response.body.startswith(b"%PDF"):
                document["error"] = HTML_PAGE_ERROR
            else:
                write_bytes(directory / path, response.body)
                document["path"] = str(Path(directory.name, path))

    async def ted_search(self, query):
        """Return the matching notices, or the HTTP status if the search failed."""
        request = JsonRequest(
            self.TED_SEARCH_URL,
            data={"query": query, "fields": TED_FIELDS, "limit": 100},
            meta={"dont_cache": True},
            dont_filter=True,
        )
        response = await self.fetch(request)
        if response.status != HTTPStatus.OK:
            self.logger.warning("TED search failed (HTTP %s): %s", response.status, query)
            return response.status
        return json.loads(response.body).get("notices") or []


def ted_publication_number(notice):
    """Return the TED API publication number (``NNNNNN-YYYY``) for an OJ S or eForms notice number."""
    if match := TED_OJS_RE.match(notice):
        return f"{int(match.group(2))}-{match.group(1)}"
    if TED_EFORMS_RE.match(notice):
        return notice
    return None


def ted_buyers(notice):
    names = (notice.get("buyer-name") or {}).values()
    return list(dict.fromkeys(name for value in names for name in ([value] if isinstance(value, str) else value)))


def ojs_reference(notice):
    """Return a pre-eForms notice's OJ S number (``YYYY/S NNN-NNNNNN``), or None."""
    issue, _, year = (notice.get("ojs-number") or "").partition("/")
    number = notice["publication-number"].partition("-")[0]
    if issue.isdigit() and number.isdigit():
        return f"{year}/S {int(issue):03d}-{int(number):06d}"
    return None


def same_procedure(notice, other):
    """Return whether two TED notices with the same procedure identifier share a reference number or title."""
    reference = notice.get("internal-identifier-proc")
    titles = {compact(title) for title in (notice.get("title-proc") or {}).values()}
    if not reference and not titles:
        return True
    if reference and reference == other.get("internal-identifier-proc"):
        return True
    # A buyer can reuse the identifier and title for a procedure run again, under a new reference number (KIO_64_26).
    # A later notice can correct the reference, but a notice whose deadline passed before this one was published
    # belongs to an earlier procedure.
    # So does an award notice published before this one.
    deadline, published = TEDMixin.ted_deadline(other), parse_datetime(notice.get("publication-date"))
    if reference and other.get("internal-identifier-proc") and published:
        if deadline and deadline < published:
            return False
        other_published = parse_datetime(other.get("publication-date"))
        if (other.get("notice-type") or "").startswith("can") and other_published and other_published < published:
            return False
    return bool(titles & {compact(title) for title in (other.get("title-proc") or {}).values()})


def ted_datetime(value):
    """Parse a TED datetime. Some buyers give Poland's offset for the other season: correct it, keeping the time."""
    value = parse_datetime(value)
    if value and value.utcoffset() in POLISH_OFFSETS and value.utcoffset() != value.replace(tzinfo=WARSAW).utcoffset():
        return value.replace(tzinfo=WARSAW)
    return value


def ted_xml_deadline(xml):
    """
    Return the bid deadline that a TED notice's XML sets, whether it has a time, and its kind, or Nones.

    eForms gives each lot's (BT-131), and the latest counts, or for a procedure in two stages without one, the deadline
    for requests to participate (BT-1311). TED's earlier schema gives a contract notice's in DATE_RECEIPT_TENDERS, for
    tenders or requests by its procedure type, and a corrigendum's as the new value of section IV.2.2, whose time can
    be left out. The kind is ``tenders`` or ``requests`` (to participate), or None if the notice doesn't say (a
    pre-eForms corrigendum).
    """
    selector = Selector(text=xml, type="xml")
    selector.remove_namespaces()
    deadlines = []  # (deadline, whether it has a time)
    tenders = selector.xpath("//TenderSubmissionDeadlinePeriod")
    if tenders:
        kind = "tenders"
    elif selector.xpath("//ParticipationRequestReceptionPeriod"):
        kind = "requests"
    elif selector.xpath("//*[starts-with(local-name(), 'PT_')]"):
        kind = "requests" if selector.xpath("|".join(f"//{t}" for t in TWO_STAGE_PROCEDURES)) else "tenders"
    else:  # a pre-eForms corrigendum doesn't give the procedure's type
        kind = None
    for period in tenders or selector.xpath("//ParticipationRequestReceptionPeriod"):
        date, time = period.xpath("string(EndDate)").get(), period.xpath("string(EndTime)").get()
        if date:
            deadlines.append((ted_datetime(f"{date[:10]}T{time}" if time else date), bool(time)))
    for form in selector.xpath("//*[DATE_RECEIPT_TENDERS]"):
        date, time = form.xpath("string(DATE_RECEIPT_TENDERS)").get(), form.xpath("string(TIME_RECEIPT_TENDERS)").get()
        if date:
            deadlines.append((parse_datetime(f"{date} {time}" if time else f"{date} 00:00"), bool(time)))
    for change in selector.xpath("//CHANGE"):
        if not DEADLINE_CHANGE_RE.match(" ".join(change.xpath("WHERE/SECTION/text() | WHERE/LABEL/text()").getall())):
            continue
        date, time = change.xpath("string(NEW_VALUE/DATE)").get(), change.xpath("string(NEW_VALUE/TIME)").get()
        text = " ".join(change.xpath("NEW_VALUE//text()").getall())
        if not date and (match := CHANGED_DATE_RE.search(text)):
            day, month, year = match.groups()
            date = f"{year}-{month}-{day}"
            if match := CHANGED_TIME_RE.search(text):
                time = f"{int(match.group(1)):02d}:{match.group(2)}"
        if date:
            deadlines.append((parse_datetime(f"{date} {time}" if time else f"{date} 00:00"), bool(time)))
    deadlines = [(deadline, timed) for deadline, timed in deadlines if deadline]
    deadline, timed = max(deadlines, key=lambda item: item[0], default=(None, False))
    return deadline, timed, kind if deadline else None


def ted_xml_dispatched(xml):
    """Return the day a TED notice was sent to TED (``YYYY-MM-DD``), or None. TED publishes it days later."""
    selector = Selector(text=xml, type="xml")
    selector.remove_namespaces()
    value = selector.xpath("string(/*/IssueDate)").get() or selector.xpath("string(//DATE_DISPATCH_NOTICE)").get()
    return value[:10] if re.match(r"\d{4}-\d{2}-\d{2}", value) else None


def ted_xml_summary(xml):
    """
    Return a TED notice's form, buyer, contract type, title, procedure type, dispatch date and estimated value.

    The contract type is ``works``, ``supplies`` or ``services``, and the procedure type is eForms' code (like
    ``open``) or, before eForms, the procedure's element without its ``PT_`` prefix, in lowercase.
    """
    selector = Selector(text=xml, type="xml")
    selector.remove_namespaces()
    if forms := selector.xpath("//FORM_SECTION/*[@LG]"):
        form = next((f for f in forms if f.attrib["LG"] == "PL"), forms[0])
        procedure = form.xpath(".//PROCEDURE/*[starts-with(name(), 'PT_')]")
        value = form.xpath(".//OBJECT_CONTRACT/VAL_ESTIMATED_TOTAL")
        return {
            "form": form.root.tag,
            "authority": form.xpath("normalize-space((.//OFFICIALNAME)[1])").get() or None,
            "contract_type": (form.xpath("string(.//TYPE_CONTRACT/@CTYPE)").get() or "").lower() or None,
            "subject": form.xpath("normalize-space(.//OBJECT_CONTRACT/TITLE)").get() or None,
            "procedure_type": procedure[0].root.tag.removeprefix("PT_").lower() if procedure else None,
            "date": ted_xml_dispatched(xml),
            "value": f"{value[0].xpath('normalize-space()').get()} {value[0].attrib.get('CURRENCY')}"
            if value
            else None,
        }
    root = selector.xpath("/*")[0]
    # Joint procurement lists many buyers: take the group leader or central purchasing body, else the first.
    lead = "//Organization[GroupLeadIndicator='true' or AwardingCPBIndicator='true']/Company"
    buyer = root.xpath("normalize-space(//ContractingParty/Party/PartyIdentification/ID)").get()
    first = f"//Organization/Company[PartyIdentification/ID='{buyer}']"
    value = root.xpath("ProcurementProject/RequestedTenderTotal/EstimatedOverallContractAmount")
    return {
        "form": root.root.tag,
        "authority": root.xpath(f"normalize-space({lead}/PartyName/Name)").get()
        or root.xpath(f"normalize-space({first}/PartyName/Name)").get()
        or None,
        "contract_type": root.xpath("normalize-space(ProcurementProject/ProcurementTypeCode)").get() or None,
        "subject": root.xpath("normalize-space(ProcurementProject/Name)").get() or None,
        "procedure_type": root.xpath("normalize-space(TenderingProcess/ProcedureCode)").get() or None,
        "date": ted_xml_dispatched(xml),
        "value": f"{value[0].xpath('normalize-space()').get()} {value[0].attrib.get('currencyID')}" if value else None,
    }


def ted_xml_described_deadline(xml):
    """Return the last bid deadline in a TED change notice's descriptions (after "po zmianie", if given), or None."""
    selector = Selector(text=xml, type="xml")
    selector.remove_namespaces()
    text = " ".join(selector.xpath("//ChangeDescription/text()").getall())
    text = re.split(r"po\s+zmianie", text, flags=re.IGNORECASE)[-1]
    matches = DESCRIBED_DEADLINE_RE.findall(text)
    if not matches:
        return None
    day, month, year, hour, minute = matches[-1]
    return parse_datetime(f"{year}-{month}-{day} {int(hour):02d}:{minute}")


def ted_xml_open(xml):
    """Return whether a TED notice's procedure is open (przetarg nieograniczony), or None if it doesn't say."""
    selector = Selector(text=xml, type="xml")
    selector.remove_namespaces()
    if code := selector.xpath("normalize-space(//ProcedureCode[@listName='procurement-procedure-type'])").get():
        return code == "open"
    if selector.xpath("//*[starts-with(local-name(), 'PT_')]"):
        return bool(selector.xpath("//PT_OPEN"))
    return None


def ted_xml_changed_notice(xml):
    """Return the publication number of the notice that an eForms change notice changes (BT-758), or None."""
    selector = Selector(text=xml, type="xml")
    selector.remove_namespaces()
    return selector.xpath("normalize-space(//ChangedNoticeIdentifier)").get() or None


def ted_xml_corrects(xml):
    """Return the OJ S number of the notice that a pre-eForms corrigendum's XML corrects, like "2023/S 002-003421"."""
    selector = Selector(text=xml, type="xml")
    selector.remove_namespaces()
    return selector.xpath("normalize-space(//COMPLEMENTARY_INFO/NOTICE_NUMBER_OJ)").get() or None
