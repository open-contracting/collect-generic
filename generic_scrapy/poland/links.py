__review_status__ = "unreviewed"
__generated_by__ = "claude-code/claude-opus-5-5"
__generated_at__ = "2026-11-29"

import datetime as dt
import hashlib
import json
import re
from http import HTTPStatus
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse

import scrapy

from generic_scrapy.poland.common import (
    HTML_PAGE_ERROR,
    HTML_RE,
    MAX_FILE_SIZE,
    SKIPPABLE_FILE_SIZE,
    UNSAFE_FILENAME_RE,
    WARSAW,
    copy_deadline,
    host,
    save_file,
    text_layer,
)
from generic_scrapy.poland.names import role, skippable

GOOGLE_DRIVE_HOSTS = {"drive.google.com", "docs.google.com"}
GOOGLE_DRIVE_FILE_RE = re.compile(r"/file/d/([\w-]+)")
GOOGLE_DRIVE_FOLDER_RE = re.compile(r"/folders/([\w-]+)")
GOOGLE_DRIVE_DOWNLOAD_URL = "https://drive.usercontent.google.com/download?{query}"
GOOGLE_DRIVE_FOLDER_URL = "https://drive.google.com/embeddedfolderview?id={id}"
OWNCLOUD_SHARE_RE = re.compile(r"^(.*?)/s/([A-Za-z0-9]+)")
SHAREPOINT_API_URL = "{web}/_api/web/{method}(decodedurl='{path}')"
SHAREPOINT_FILE_RE = re.compile(r"GetFileByServerRelativePath\(decodedurl='(.*)'\)/\$value$")
DISPOSITION_RE = re.compile(r"filename\*\s*=\s*UTF-8''([^;]+)|filename\s*=\s*\"?([^\";]+)\"?", re.IGNORECASE)
# Our own bounds on a shared folder's walk, not a platform's: the largest seen had 1,134 files (2026-11).
MAX_LINK_DEPTH = 10
MAX_LINK_FILES = 2000


def disposition_name(header):
    """Return the file name in a Content-Disposition header, or None."""
    if match := DISPOSITION_RE.search(header or ""):
        return unquote(match.group(1) or match.group(2)).strip()
    return None


def drive_date(text):
    """Return the ISO date of Google Drive's "M/D/YY" listing date, or None for a time (today)."""
    try:
        return dt.datetime.strptime(text.strip(), "%m/%d/%y").replace(tzinfo=WARSAW).isoformat()
    except AttributeError, ValueError:
        return None


def link_file_id(url):
    """Return a stable ID for a file in a shared folder: Google Drive's, or a hash of SharePoint's server path."""
    query = parse_qs(urlparse(url).query)
    if host(url) == "drive.usercontent.google.com" and query.get("id"):
        return query["id"][0]
    if match := SHAREPOINT_FILE_RE.search(url):
        return hashlib.sha256(unquote(match.group(1)).replace("''", "'").encode()).hexdigest()[:12]
    return None


def sharepoint_path(path):
    """Quote a server-relative path for the REST API's ``decodedurl`` parameter."""
    return quote(path.replace("'", "''"))


class LinksMixin:
    """
    Collect the files that e-Zamówienia documents link to, on file-sharing services or other sites.

    A Google Drive folder is listed by ``embeddedfolderview``; a SharePoint or OneDrive folder, by the REST API, with
    the guest cookie that opening the link sets; an ownCloud or Nextcloud share is downloaded from
    ``/s/<token>/download``. A direct link's response is kept unless it's a web page.
    """

    async def collect_link(self, entry, directory, prefix):
        """
        Download the files that the link document ``entry`` points to, under ``directory / prefix``.

        Return one entry per file, with paths relative to ``directory``, or ``[entry]`` with an error.
        """
        url = entry["url"].strip()
        netloc = host(url)
        # Subfolders whose listing failed, as (path, error).
        failed = []
        if netloc in GOOGLE_DRIVE_HOSTS:
            files, error = await self.google_drive_files(url, failed)
        elif netloc.endswith(".sharepoint.com"):
            files, error = await self.sharepoint_files(url, failed)
        elif match := OWNCLOUD_SHARE_RE.match(url):
            files, error = [(None, f"{match.group(1)}/s/{match.group(2)}/download", None, None)], None
        else:
            files, error = [(None, url, None, None)], None
        if error:
            return [{**entry, "error": error}]

        # A subfolder or files that aren't collected make the row incomplete, so each is a document with an error.
        entries = [
            {**entry, "title": f"{entry['title']} / {folder}", "file_name": None, "error": message}
            for folder, message in failed
        ]
        if len(files) > MAX_LINK_FILES:
            self.logger.warning("Kept %d of %d files of %s", MAX_LINK_FILES, len(files), url)
            entries.append(
                {
                    **entry,
                    "file_name": None,
                    "error": f"{len(files) - MAX_LINK_FILES} of {len(files)} files not collected (the limit)",
                }
            )
        for name, file_url, modified, size in files[:MAX_LINK_FILES]:
            file_entry = {
                **entry,
                "url": file_url,
                "title": f"{entry['title']} / {name}" if name else entry["title"],
                "file_name": PurePosixPath(name).name if name else None,
                "size": size,
                "role": role(entry["title"], name),
            }
            if modified:
                # Files in a shared folder can change after the link is published.
                file_entry["modified_at"] = modified
            entries.append(file_entry)
            if size and size > SKIPPABLE_FILE_SIZE and (category := skippable(file_entry["title"], name)):
                file_entry["skipped"] = category
                if self.skip_large:
                    continue
            if size and size > MAX_FILE_SIZE:
                file_entry["error"] = "not downloaded (over 2 GB)"
                continue
            request = scrapy.Request(
                file_url,
                meta={
                    "dont_cache": True,
                    "download_timeout": 1800,
                    "max_retry_times": 1,
                    "download_maxsize": MAX_FILE_SIZE,
                },
                dont_filter=True,
            )
            response = await self.fetch(request)
            if response.status != HTTPStatus.OK:
                file_entry["error"] = f"HTTP {response.status}" if response.status else "link unreachable"
                continue
            if HTML_RE.match(response.body[:512]):
                file_entry["error"] = HTML_PAGE_ERROR if name else "link to a web page, not a file"
                continue
            saved = name
            if not saved:
                header = response.headers.get("Content-Disposition", b"").decode("latin-1")
                saved = disposition_name(header) or unquote(PurePosixPath(urlparse(response.url).path).name) or "file"
                file_entry["file_name"] = PurePosixPath(saved).name
            parts = list(PurePosixPath(saved).parts)
            # A folder's files can share a name once unsafe characters are replaced, or differ only by case.
            if name and (file_id := link_file_id(file_url)):
                parts[-1] = f"{file_id}__{parts[-1]}"
            path = Path(prefix, *(UNSAFE_FILENAME_RE.sub("_", part) for part in parts))
            # The files are downloaded on every crawl, so keep an earlier version that differs.
            path, changed = save_file(directory, path, response.body)
            if changed:
                file_entry["remote_changed"] = changed
            file_entry.pop("skipped", None)
            file_entry["size"] = len(response.body)
            if path.suffix.lower() == ".pdf":
                file_entry["text_layer"] = text_layer(response.body)
                if deadline := copy_deadline(file_entry, response.body):
                    file_entry["bid_deadline"] = deadline.isoformat()
            file_entry["path"] = str(path)
        return entries

    async def google_drive_files(self, url, failed):
        """Return ``([(name, download URL, modified, size)], error)`` for a shared Google Drive file or folder."""
        if match := GOOGLE_DRIVE_FILE_RE.search(url):
            return [(None, self.google_drive_download_url(match.group(1)), None, None)], None
        if match := GOOGLE_DRIVE_FOLDER_RE.search(url):
            files = []
            await self.google_drive_folder(match.group(1), PurePosixPath(), files, set(), failed)
            return files, None if files else "empty or private Google Drive folder"
        if file_id := parse_qs(urlparse(url).query).get("id"):
            return [(None, self.google_drive_download_url(file_id[0]), None, None)], None
        return [], "link to Google Drive without a file or folder"

    @staticmethod
    def google_drive_download_url(file_id):
        return GOOGLE_DRIVE_DOWNLOAD_URL.format(query=urlencode({"id": file_id, "export": "download", "confirm": "t"}))

    async def google_drive_folder(self, folder_id, parent, files, seen, failed):
        if folder_id in seen or len(parent.parts) > MAX_LINK_DEPTH:
            return
        seen.add(folder_id)
        response = await self.fetch(GOOGLE_DRIVE_FOLDER_URL.format(id=folder_id))
        if response.status != HTTPStatus.OK:
            if parent.parts:
                failed.append((str(parent), f"folder listing unavailable (HTTP {response.status})"))
            return
        for item in response.xpath("//div[contains(@class, 'flip-entry')][@id]"):
            href = item.xpath(".//a/@href").get() or ""
            name = (item.xpath(".//div[@class='flip-entry-title']/text()").get() or "").strip()
            modified = drive_date(item.xpath(".//div[@class='flip-entry-last-modified']/div/text()").get())
            if match := GOOGLE_DRIVE_FOLDER_RE.search(href):
                await self.google_drive_folder(match.group(1), parent / name, files, seen, failed)
            elif match := GOOGLE_DRIVE_FILE_RE.search(href):
                files.append((str(parent / name), self.google_drive_download_url(match.group(1)), modified, None))

    async def sharepoint_files(self, url, failed):
        """Return ``([(name, download URL, modified, size)], error)`` for a SharePoint or OneDrive sharing link."""
        if "/:f:/" not in url:
            return [(None, f"{url}{'&' if '?' in url else '?'}download=1", None, None)], None
        # Opening the link sets the guest cookie that the REST API needs, and redirects to the folder's page.
        response = await self.fetch(url)
        folder = parse_qs(urlparse(response.url).query).get("id")
        if response.status != HTTPStatus.OK or not folder or "/_layouts/" not in response.url:
            return [], f"SharePoint link unavailable (HTTP {response.status})"
        web = response.url.split("/_layouts/", 1)[0]
        files = []
        await self.sharepoint_folder(web, folder[0], PurePosixPath(), files, failed)
        return files, None if files else "empty SharePoint folder"

    async def sharepoint_folder(self, web, folder, parent, files, failed):
        if len(parent.parts) > MAX_LINK_DEPTH:
            return
        url = SHAREPOINT_API_URL.format(web=web, method="GetFolderByServerRelativePath", path=sharepoint_path(folder))
        request = scrapy.Request(
            f"{url}?$expand=Files,Folders",
            headers={"Accept": "application/json;odata=nometadata"},
            meta={"dont_cache": True},
            dont_filter=True,
        )
        response = await self.fetch(request)
        if response.status != HTTPStatus.OK:
            if parent.parts:
                failed.append((str(parent), f"folder listing unavailable (HTTP {response.status})"))
            return
        data = json.loads(response.body)
        for item in data.get("Files", []):
            path = sharepoint_path(item["ServerRelativeUrl"])
            download = SHAREPOINT_API_URL.format(web=web, method="GetFileByServerRelativePath", path=path) + "/$value"
            size = int(item["Length"]) if item.get("Length") else None
            files.append((str(parent / item["Name"]), download, item.get("TimeLastModified"), size))
        for item in data.get("Folders", []):
            await self.sharepoint_folder(web, item["ServerRelativeUrl"], parent / item["Name"], files, failed)
