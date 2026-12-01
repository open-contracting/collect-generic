__review_status__ = "unreviewed"
__generated_by__ = "claude-code/claude-opus-5-5"
__generated_at__ = "2026-11-29"

import json
import re
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlparse

import scrapy

from generic_scrapy.poland.common import (
    HTML_PAGE_ERROR,
    UNSAFE_FILENAME_RE,
    alphanumeric,
    compact,
    host,
    node_text,
    normalize_space,
    parse_datetime,
    parse_size,
    size_tolerance,
    write_bytes,
)
from generic_scrapy.poland.names import file_role, role

# The notice lists' path prefixes, like /pn/lasy/demand/notice/publicpzp/ or /app/demand/notice/public/.
MARKETPLANET_LIST_RE = re.compile(
    r"(/(?:pn/[^/\"'?#]+|app)/demand/notice/public(?:pzp)?/)(?:current|during|expired)/list"
)
MARKETPLANET_DETAILS_RE = re.compile(r"/demand/(?:notice/public/)?\d+/(?:notice/public/)?details")
MARKETPLANET_DATETIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?")
MARKETPLANET_STATUSES = ("current", "during", "expired")
MARKETPLANET_FOLDER_XPATH = "//a[contains(@href, 'details?folder=')]"
# PKP PLK's platform answers a failed page view with HTTP 200 and an error page ("Próba wykonania akcji zakończyła się
# niepowodzeniem", the action failed) that links error.css. During maintenance, every page is "eZam — prace serwisowe".
MARKETPLANET_ERROR_PAGE_RE = re.compile(rb"/css/error\.css|niepowodzeniem|<title>eZam \xe2\x80\x94 prace serwisowe")
MARKETPLANET_PAGE_ATTEMPTS = 3
# The details action in the context menu of a question in a procedure's "Pytania i odpowiedzi" table.
MARKETPLANET_QUESTION_RE = re.compile(r"window\.open\('([^']+outer_details_supplierQnA[^']+)'")
# The most days between a TED notice's publication and the start of the Marketplanet procedure found by its title.
MARKETPLANET_START_DAYS = 14
# The longest title search, and the fewest characters of a title to compare.
MARKETPLANET_QUERY_LENGTH = 60
MARKETPLANET_TITLE_MATCH = 30
# Marketplanet hosts its own platform (ezamawiajacy.pl) and buyers' white-label platforms.
MARKETPLANET_HOSTS = (
    "ezamawiajacy.pl",
    "platformazakupowa.plk-sa.pl",
    "lasy.gov.pl",
    "zamowienia.um.warszawa.pl",
    "zakupy.energa-operator.pl",
    "portal.gaz-system.pl",
)
# Hosts that show sizes in decimal units (1 MB = 1,000,000 bytes); the others use binary units. Measured against the
# saved files: with the wrong base, PKP PLK's sizes are 4.6% too high (2026-11-28) and Energa's 4.9% (2026-11-29); with
# the right one, they differ only by their rounding (two decimal places): a size outside it shows that the file
# changed, one inside it can't tell.
MARKETPLANET_DECIMAL_HOSTS = ("platformazakupowa.plk-sa.pl", "zakupy.energa-operator.pl")


class MarketplanetMixin:
    """
    Collect procedures' files from Marketplanet platforms, for the Poland spider.

    From the home page, the procedure is found by searching its notice lists (current, during and expired) for the
    reference number ("Numer referencyjny", or TED's ``internal-identifier-proc``), else for the notice's title,
    accepting only one procedure that started within 14 days of the notice. A question's text is only on its details
    page. A page view that fails, including PKP PLK's error page served with HTTP 200, is retried twice. A file's link
    expires a while after the page view, so files that come back as an HTML page are retried after re-reading the
    pages, and downloads aren't cached.
    """

    async def collect_marketplanet(self, url, references, directory, notice=None):
        """Find the procedure on Marketplanet and download its files. Return its URLs, deadline and files."""
        origin = "{0.scheme}://{0.netloc}".format(urlparse(url))
        if MARKETPLANET_DETAILS_RE.search(url):
            details_urls = [url]
            # A link can lead to another procedure's page (TED's link for KIO_2487_26 redirects to the buyer's previous
            # procedure), so a page without the notice's reference number is replaced by the search's results.
            if references:
                response = await self.marketplanet_page(url)
                text = compact(node_text(response.xpath("//body"))) if response.status == HTTPStatus.OK else ""
                if text and not any(compact(reference) in text for reference in references):
                    details_urls = await self.marketplanet_search(origin, references) or details_urls
        else:
            if not references:
                return {"error": "no reference number to find the procedure on the platform"}
            details_urls = await self.marketplanet_search(origin, references)
            if details_urls == [] and notice:
                details_urls = await self.marketplanet_title_search(origin, notice["title"], notice["published"])
            if details_urls is None:
                return {"error": "no notice lists on the platform's home page"}
            if not details_urls:
                return {"error": f"no procedure {' or '.join(references)} on the platform"}

        result = {"urls": [], "documents": [], "deadline": None}
        files = []
        procedures = []
        for details_url in details_urls:
            response = await self.marketplanet_page(details_url)
            if response.status != HTTPStatus.OK or not MARKETPLANET_DETAILS_RE.search(response.url):
                result["error"] = f"procedure page unavailable (HTTP {response.status})"
                continue
            match = re.search(r"/(\d+)/details", response.url)
            subdirectory = f"marketplanet-{match.group(1)}"
            result["urls"].append(response.url)
            # Energa labels the bid deadline "Data zakończenia". "Termin zakończenia postępowania" isn't a deadline.
            fieldset = response.xpath(
                "//fieldset[span[contains(., 'składania ofert') or contains(., 'składania wniosków')"
                " or contains(., 'zbierania ofert') or normalize-space() = 'Data zakończenia']]"
            )
            if (
                match := MARKETPLANET_DATETIME_RE.match(fieldset.xpath("normalize-space(section)").get(default=""))
            ) and (not result["deadline"] or parse_datetime(match.group(0)) > result["deadline"]):
                result["deadline"] = parse_datetime(match.group(0))
                # The deadline for requests to participate, in a procedure with two stages.
                requests = "wniosków" in fieldset.xpath("string(span)").get(default="")
                result["deadline_kind"] = "requests" if requests else "tenders"

            # The procedure's folders (like the results) are subpages, with the same files table.
            pages = [("procedure", response)]
            failed = []
            for a in {a.attrib["href"]: a for a in response.xpath(MARKETPLANET_FOLDER_XPATH)}.values():
                folder = re.search(r"folder=(\w+)", a.attrib["href"]).group(1)
                folder_response = await self.marketplanet_page(response.urljoin(a.attrib["href"]))
                if folder_response.status == HTTPStatus.OK:
                    pages.append((f"procedure-{folder}", folder_response))
                else:
                    # The folder's files are missing, so the row can't be complete. merge() keeps those stored before.
                    failed.append(
                        {
                            "path": None,
                            "url": folder_response.url,
                            "title": node_text(a),
                            "file_name": None,
                            "size": None,
                            "published_at": None,
                            "role": role(node_text(a)),
                            "superseded": False,
                            "state": None,
                            "error": f"folder page unavailable (HTTP {folder_response.status})",
                            "folder_path": str(Path(directory.name, subdirectory, "attachments", folder)),
                        }
                    )
            for name, page in pages:
                write_bytes(directory / subdirectory / f"{name}.html", page.body)
            result["documents"].extend(failed)
            procedure_files = self.marketplanet_files(pages, origin, subdirectory)
            procedures.append((subdirectory, [(name, page.url) for name, page in pages]))
            files.extend(procedure_files)
            result["documents"].extend(entry for entry, _, _ in procedure_files)
            result["documents"].extend(await self.marketplanet_questions(response, origin, directory, subdirectory))
        await self.download_files(directory, files)

        # A file's link expires a while after the page view, so re-read the pages for new links, and retry.
        for _ in range(2):
            expired = {path: entry for entry, path, _ in files if entry.get("error") == HTML_PAGE_ERROR}
            if not expired:
                break
            retry = []
            for subdirectory, page_urls in procedures:
                pages = [(name, await self.marketplanet_page(page_url)) for name, page_url in page_urls]
                pages = [(name, page) for name, page in pages if page.status == HTTPStatus.OK]
                if not pages or pages[0][0] != "procedure":
                    continue
                for _, path, request in self.marketplanet_files(pages, origin, subdirectory):
                    if entry := expired.get(path):
                        entry.pop("error")
                        entry["url"] = request.url
                        retry.append((entry, path, request))
            await self.download_files(directory, retry)
        return result

    async def marketplanet_page(self, url):
        """Return a page, retrying a failed view. A failed view's status is 0 if it's the platform's error page."""
        for _ in range(MARKETPLANET_PAGE_ATTEMPTS):
            response = await self.fetch(scrapy.Request(url, meta={"dont_cache": True}, dont_filter=True))
            if response.status == HTTPStatus.OK and MARKETPLANET_ERROR_PAGE_RE.search(response.body[:4096]):
                response = response.replace(status=0)
            if response.status == HTTPStatus.OK:
                break
        return response

    def marketplanet_files(self, pages, origin, subdirectory):
        """
        Return the ``(entry, path, request)`` of each file in the pages' files tables, titled with their folder.

        ``pages`` is the procedure page, then its folders' pages. A file's path is from its position on its page, as
        its link changes, so that a folder that fails to load doesn't change other folders' paths.
        """
        files = []
        tokens = set()
        links = pages[0][1].xpath(MARKETPLANET_FOLDER_XPATH)
        folders = {re.search(r"folder=(\w+)", a.attrib["href"]).group(1): node_text(a) for a in links}
        # A folder's page repeats the procedure page's tables, with new links if the session changed. Its own files
        # replace the folder list.
        box = "ancestor::div[contains(@class, 'mp_box')][1]//h2"
        folder_boxes = {normalize_space(a.xpath(box).xpath("string()").get()) for a in links}
        for name, page in pages:
            folder_id = name.removeprefix("procedure-") if name != "procedure" else None
            folder = folders.get(folder_id)
            position = 0
            for tr in page.xpath("//tr[.//input[contains(@name, 'selectedFile')]]"):
                state = normalize_space(tr.xpath(box).xpath("string()").get())
                if name != "procedure" and state not in folder_boxes:
                    continue
                token = tr.xpath(".//input[contains(@name, 'selectedFile')]/@value").get()
                if token in tokens:
                    continue
                tokens.add(token)
                position += 1
                # A folder's files are read from its subpage. Skip it after numbering it, to keep the files' paths.
                if tr.xpath(f".{MARKETPLANET_FOLDER_XPATH}"):
                    continue
                file_name = node_text(tr.xpath("td[contains(@class, 'text')][1]"))
                title = f"{folder} / {file_name}" if folder else file_name
                published = MARKETPLANET_DATETIME_RE.match(node_text(tr.xpath("td[@class='date-time']")))
                size = node_text(tr.xpath("td[contains(@class, 'medium')]"))
                base = 1000 if host(origin).endswith(MARKETPLANET_DECIMAL_HOSTS) else 1024
                entry = {
                    "path": None,
                    "url": f"{origin}/repository/download/{token}",
                    "title": title,
                    "file_name": file_name,
                    "size": parse_size(size, base),
                    "published_at": parse_datetime(published.group(0)).isoformat() if published else None,
                    # The folder only gives the role of a file whose name doesn't, as an SWZ change can hold an OPZ.
                    "role": file_role(file_name, title),
                    "superseded": False,
                    "state": state,
                }
                # Downloads can't be cached, as links change.
                stem = UNSAFE_FILENAME_RE.sub("_", f"{position:03d}__{file_name}")
                path = Path(subdirectory, "attachments", *([folder_id] if folder_id else []), stem)
                meta = {"dont_cache": True, "remote_size": entry["size"], "size_tolerance": size_tolerance(size, base)}
                request = scrapy.Request(entry["url"], method="POST", meta=meta, dont_filter=True)
                files.append((entry, path, request))
        return files

    async def marketplanet_questions(self, response, origin, directory, subdirectory):
        """Save each question and its answer as text, from its details page. Return their documents."""
        documents = []
        for tr in response.xpath("//tr[contains(@class, 'rfxQuestionRow')][@id]"):
            identity = tr.attrib["id"]
            answered = MARKETPLANET_DATETIME_RE.match(node_text(tr.xpath("td[2]")))
            entry = {
                "path": None,
                "url": None,
                "title": f"Pytania i odpowiedzi / {node_text(tr.xpath('td[1]'))}",
                "file_name": f"{identity}.txt",
                "size": None,
                "published_at": parse_datetime(answered.group(0)).isoformat() if answered else None,
                "role": "qa",
                "superseded": False,
                "state": "Pytania i odpowiedzi",
            }
            documents.append(entry)
            # The details page's URL is only in the row's context menu.
            menu = await self.fetch(
                scrapy.Request(
                    f"{origin}/app/rest/contextMenu",
                    method="POST",
                    body=json.dumps({"beanName": "noticeRfxQuestionListContextMenuBuilder", "identity": identity}),
                    headers={"Content-Type": "application/json; charset=utf-8", "Accept": "application/json"},
                    meta={"dont_cache": True},
                    dont_filter=True,
                )
            )
            match = MARKETPLANET_QUESTION_RE.search(menu.text) if menu.status == HTTPStatus.OK else None
            if not match:
                entry["error"] = f"question unavailable (HTTP {menu.status})"
                continue
            entry["url"] = response.urljoin(re.sub(r"\\+/", "/", match.group(1)))
            page = await self.fetch(entry["url"])
            if page.status != HTTPStatus.OK:
                entry["error"] = f"HTTP {page.status}"
                continue
            body = marketplanet_question_text(page).encode()
            path = Path(subdirectory, "questions", f"{identity}.txt")
            write_bytes(directory / subdirectory / "questions" / f"{identity}.html", page.body)
            write_bytes(directory / path, body)
            entry["path"], entry["size"] = str(Path(directory.name, path)), len(body)
        return documents

    async def marketplanet_search(self, origin, references):
        """Return the details URLs of the procedures matching a reference, or None if there are no notice lists."""
        response = await self.fetch(f"{origin}/servlet/HomeServlet")
        prefixes = list(dict.fromkeys(MARKETPLANET_LIST_RE.findall(response.text if response.status else "")))
        if not prefixes:
            return None
        urls = []
        for prefix in prefixes:
            # The PZP lists link to the details page outside the "publicpzp" path.
            details_prefix = prefix.replace("/publicpzp/", "/public/")
            for reference in references:
                for status in MARKETPLANET_STATUSES:
                    search = await self.fetch(
                        scrapy.FormRequest(
                            f"{origin}{prefix}{status}/list",
                            formdata={"demandNumber": reference},
                            meta={"dont_cache": True},
                            dont_filter=True,
                        )
                    )
                    if search.status != HTTPStatus.OK:
                        self.logger.warning("Marketplanet search failed (HTTP %s): %s", search.status, origin)
                        continue
                    urls.extend(
                        f"{origin}{details_prefix}{tr.attrib['id']}/details"
                        for tr in search.css("tr.dataRow")
                        if compact(reference) in compact(node_text(tr.xpath("td[1]")))
                    )
        return list(dict.fromkeys(urls))

    async def marketplanet_title_search(self, origin, title, published):
        """Return the details URL of the only procedure with the notice's title that started near its publication."""
        response = await self.fetch(f"{origin}/servlet/HomeServlet")
        prefixes = list(dict.fromkeys(MARKETPLANET_LIST_RE.findall(response.text if response.status else "")))
        # The search matches a substring, so search the title's longest run of words without punctuation.
        words = max(re.split(r"[^\w\s-]+", title), key=len).strip()
        query = words
        if len(words) > MARKETPLANET_QUERY_LENGTH:
            query = words[:MARKETPLANET_QUERY_LENGTH].rsplit(" ", 1)[0]
        expected = alphanumeric(title)
        urls = []
        for prefix in prefixes:
            details_prefix = prefix.replace("/publicpzp/", "/public/")
            for status in MARKETPLANET_STATUSES:
                search = await self.fetch(
                    scrapy.FormRequest(
                        f"{origin}{prefix}{status}/list",
                        formdata={"demandName": query},
                        meta={"dont_cache": True},
                        dont_filter=True,
                    )
                )
                if search.status != HTTPStatus.OK:
                    continue
                for tr in search.css("tr.dataRow"):
                    # Long titles are truncated with "(..)".
                    name = alphanumeric(node_text(tr.xpath("td[2]")).removesuffix("(..)"))
                    length = min(len(name), len(expected), 100)
                    # The dates columns, like the procedure's start and its publication.
                    dates = [parse_datetime(node_text(td) or None) for td in tr.xpath("td[@data-width = '110']")]
                    if (
                        length >= MARKETPLANET_TITLE_MATCH
                        and name[:length] == expected[:length]
                        and any(d and abs((d - published).days) <= MARKETPLANET_START_DAYS for d in dates)
                    ):
                        urls.append(f"{origin}{details_prefix}{tr.attrib['id']}/details")
        urls = list(dict.fromkeys(urls))
        return urls if len(urls) == 1 else []


def marketplanet_question_text(page):
    """Return a question's details page as "label" and "value" paragraphs, keeping the value's line breaks."""
    paragraphs = []
    for fieldset in page.xpath("//fieldset[contains(@class, 'mp_common_field')][span[@class = 'h4span']]"):
        lines = [normalize_space(text) for text in fieldset.xpath("section//text()[not(ancestor::script)]").getall()]
        if value := "\n".join(filter(None, lines)):
            paragraphs.append(f"{normalize_space(fieldset.xpath('string(span)').get())}\n{value}")
    return "\n\n".join(paragraphs) + "\n"
