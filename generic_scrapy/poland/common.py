__review_status__ = "unreviewed"
__generated_by__ = "claude-code/claude-opus-5-5"
__generated_at__ = "2026-12-02"

import bz2
import collections
import contextlib
import datetime as dt
import fcntl
import hashlib
import html
import json
import lzma
import re
import struct
import unicodedata
import zlib
import zoneinfo
from urllib.parse import urlparse

import scrapy
from nutcracker import pdf_text
from nutcracker.archive import zip_name

from generic_scrapy.poland.names import FOLD

HTML_PAGE_ERROR = "HTML page instead of the file"
EMPTY_FILE_ERROR = "empty response instead of the file"
EMPTY_SHA256 = hashlib.sha256().hexdigest()
DOWNLOADS_FALSE_ERROR = "not downloaded (downloads=false)"
# Design documentation and bills of quantities over this size are recorded but not downloaded (see skippable()).
SKIPPABLE_FILE_SIZE = 100 * 1000 * 1000
# Some OPZ archives are several hundred MB.
MAX_FILE_SIZE = 2 * 1000 * 1000 * 1000
HTML_RE = re.compile(rb"\s*(?:<!--.*?-->\s*)*<(?:!doctype html|html|head)\b", re.IGNORECASE | re.DOTALL)
UNSAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
TENDER_ID_RE = re.compile(r"ocds-148610-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# Hosts misspelled in notices' documents URLs.
HOST_TYPOS = {
    "platformazakupowaz.plk-sa.pl": "platformazakupowa.plk-sa.pl",
    "www.platformazakupowa-plk-sa.pl": "platformazakupowa.plk-sa.pl",
    "gminalaziska.ezamawiajacy.p": "gminalaziska.ezamawiajacy.pl",
}
# Hosts whose firewalls reject the spider's user agent.
BROWSER_USER_AGENT_HOSTS = {"zakupy.energa-operator.pl"}
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
# A split ZIP set's parts: .z01, .z02, ..., .zip (spanned) or .zip.001, .zip.002, ... (numbered).
SPANNED_PART_RE = re.compile(r"\.z(\d{2})$", re.IGNORECASE)
NUMBERED_PART_RE = re.compile(r"\.zip\.(\d{3})$", re.IGNORECASE)
# Any split archive's part or entry point (7z sets too), and a numbered part.
ARCHIVE_PART_RE = re.compile(r"\.(?:z\d{2}|zip(?:\.\d{3})?|7z(?:\.\d{3})?)$", re.IGNORECASE)
PART_NUMBER_RE = re.compile(r"\.(?:z\d{2}|(?:zip|7z)\.\d{3})$", re.IGNORECASE)
# OCR can read the S of an OJ S number as "$" or "5". A space can follow the slash.
NOTICE_RE = re.compile(
    r"20\d\d/ ?(?:S\$|[S$5]) \d{1,3}\s*[-\u2013]\s*\d{8}-20\d\d"
    r"|20\d\d/ ?(?:S\$|[S$5]) \d{1,3}\s*[-\u2013]\s*\d{5,7}(?!\d)"
    r"|20\d\d/BZP \d{6,8}(?:/\d{2})?|\d{6}-N-20\d\d|\b\d{5,8}\s*[-\u2013]\s*20\d\d\b"
)
# Months in the genitive, as in "1 pa\u017adziernika 2024".
POLISH_MONTHS = (
    "stycznia",
    "lutego",
    "marca",
    "kwietnia",
    "maja",
    "czerwca",
    "lipca",
    "sierpnia",
    "wrze\u015bnia",
    "pa\u017adziernika",
    "listopada",
    "grudnia",
)
POLISH_DATE_RE = re.compile(rf"(\d{{1,2}})(?:[.\s](\d{{1,2}})[.\s]|\s+({'|'.join(POLISH_MONTHS)})\s+)(\d{{4}})")
# Each form of notice number, and its normalised form.
NOTICE_PATTERNS = (
    # BZP, e.g. "2024/BZP 00354990/01"
    (
        re.compile(r"(\d{4})/BZP\s*(\d+)(?:/(\d+))?"),
        lambda m: f"{m[1]}/BZP {int(m[2]):08d}" + (f"/{m[3]}" if m[3] else ""),
    ),
    # TED eForms after its OJ S issue, e.g. "2023/S 237-00747046-2023-PL"
    (
        re.compile(r"\d{4}\s*/\s*(?:S\$|[S$5])\s*\d+\s*[-\u2013]\s*(\d{8})\s*[-\u2013]\s*(20\d\d)"),
        lambda m: f"{int(m[1])}-{m[2]}",
    ),
    # TED OJ S, e.g. "2023/S 055-162109".
    (
        re.compile(r"(\d{4})\s*/\s*(?:S\$|[S$5])\s*(\d+)\s*[-\u2013]\s*(\d+)"),
        lambda m: f"{m[1]}/S {int(m[2]):03d}-{int(m[3]):06d}",
    ),
    # Pre-2021 BZP, e.g. "589761-N-2020"
    (re.compile(r"\b(\d+)-N-(\d{4})\b"), lambda m: f"{m[1]}-N-{m[2]}"),
    # TED eForms, e.g. "718430-2025" or "659230 - 2024"
    (re.compile(r"(?<![\d/-])(\d{1,8})\s*[-\u2013]\s*(20\d\d)\b"), lambda m: f"{int(m[1])}-{m[2]}"),
)
# The spider prefixes some platforms' files with their number on the page.
# Levels of ZIP files within ZIP files whose members are listed.
MAX_ZIP_DEPTH = 3
FILE_NUMBER_RE = re.compile(r"^(\d+)__")
WARSAW = zoneinfo.ZoneInfo("Europe/Warsaw")
BUYER_STOPWORDS = {"spolka", "ograniczona", "odpowiedzialnoscia", "akcyjna", "the"}

# A ZIP file's member-list offset when the real one is in a ZIP64 record.
ZIP64_OFFSET = 0xFFFFFFFF


# A BZP notice's bid deadline: a notice of change's new term for item 8.1, or a contract notice's 8.1.
BZP_DATE = r"(\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?)"
BZP_CHANGED_DEADLINE_RE = re.compile(
    rf"8\.1\.?\)?\s*Termin składania (ofert|wniosków)[^:]*?Przed zmianą:.*?Po zmianie:\s*{BZP_DATE}", re.DOTALL
)
BZP_DEADLINE_RE = re.compile(rf"8\.1\.?\)\s*Termin składania (ofert|wniosków)[^:]*:\s*{BZP_DATE}")
# A deadline is for tenders (offers) or, in a procedure with two stages, for requests to participate.
DEADLINE_KINDS = {"ofert": "tenders", "wniosków": "requests"}

# A pre-eForms TED corrigendum's new bid deadline, as printed in its PDF.
TED_CORRIGENDUM_DEADLINE_RE = re.compile(
    r"Termin składania ofert[^:]*?Zamiast:.*?Powinno być: Data: (\d{2})/(\d{2})/(\d{4})"
    r"(?: Czas lokalny: (\d{2}:\d{2}))?"
)


def normalize_space(text):
    return " ".join((text or "").split())


def node_text(selector):
    return normalize_space(" ".join(selector.xpath(".//text()").getall()))


def bzp_deadline(text):
    """
    Return the bid deadline that a BZP notice's text sets, and its kind (``tenders`` or ``requests``), or Nones.

    A notice of change sets one only if it changes item 8.1; then its last change of 8.1 is the new term.
    """
    if changes := BZP_CHANGED_DEADLINE_RE.findall(text):
        label, date = changes[-1]
        return parse_datetime(date), DEADLINE_KINDS[label]
    if "Przed zmianą" in text:
        return None, None
    if match := BZP_DEADLINE_RE.search(text):
        return parse_datetime(match.group(2)), DEADLINE_KINDS[match.group(1)]
    return None, None


def copy_deadline(document, body):
    """
    Set ``bid_deadline`` from a PDF copy of a BZP notice, or of a timed pre-eForms TED corrigendum.

    ``bid_deadline_kind`` is set for a BZP notice: a TED corrigendum doesn't say whether it's for tenders or requests.

    ``body`` is the PDF's bytes, or a function that returns them, called only for a copy of a notice.
    """
    if document.get("role") not in {"notice", "notice_change"}:
        return
    try:
        text = normalize_space(" ".join(pdf_text(body() if callable(body) else body)))
    except Exception:  # noqa: BLE001 # a damaged or encrypted PDF has no readable deadline
        return
    deadline, kind = bzp_deadline(text) if "BZP" in text else (None, None)
    if not deadline and (matches := TED_CORRIGENDUM_DEADLINE_RE.findall(text)):
        day, month, year, time = matches[-1]
        if time:
            deadline = parse_datetime(f"{year}-{month}-{day} {time}")
    if deadline:
        document["bid_deadline"] = deadline.isoformat()
        if kind:
            document["bid_deadline_kind"] = kind


def zip_directory(tail):
    """Return the offset and length of a ZIP file's member list, from its last bytes, or None (including ZIP64)."""
    end = tail.rfind(b"PK\x05\x06")
    if end < 0 or len(tail) - end < 22:  # noqa: PLR2004 # the end-of-central-directory record's length
        return None
    length, offset = struct.unpack("<II", tail[end + 12 : end + 20])
    return None if offset == ZIP64_OFFSET else (offset, length)


def zip_entries(directory):
    """Return ``{"name", "size", "crc", "dir"}`` for each member in a ZIP file's member list."""
    return [entry for entry, _ in zip_records(directory)]


def zip_records(directory):
    """Return ``zip_entries``, each paired with the member's ``(method, flags, compressed size, disk, offset)``."""
    records, position = [], 0
    while directory[position : position + 4] == b"PK\x01\x02":
        (flags, method, crc, compressed, size, name_length, extra_length, comment_length, disk, external, offset) = (
            struct.unpack("<8xHH4xIIIHHHH2xII", directory[position : position + 46])
        )
        start = position + 46
        raw = directory[start : start + name_length]
        extra = directory[start + name_length : start + name_length + extra_length]
        i = 0
        while i + 4 <= len(extra):
            kind, length = struct.unpack("<HH", extra[i : i + 4])
            if kind == 1:  # ZIP64 extended information: only the fields that overflow, in this order
                values = iter(struct.unpack(f"<{length // 8}Q", extra[i + 4 : i + 4 + length // 8 * 8]))
                size = next(values) if size == ZIP64_OFFSET else size
                compressed = next(values) if compressed == ZIP64_OFFSET else compressed
                offset = next(values) if offset == ZIP64_OFFSET else offset
                break
            i += 4 + length
        entry = {
            "name": zip_name(raw, flags, extra),
            "size": size,
            "crc": f"{crc:08X}",
            "dir": raw.endswith((b"/", b"\\")) or bool(external & 0x10) or bool(external >> 16 & 0o040000),
        }
        records.append((entry, (method, flags, compressed, disk, offset)))
        position = start + name_length + extra_length + comment_length
    return records


def zip_members(directory):
    """Return ``[name, size]`` for each member in a ZIP file's member list."""
    return [[entry["name"], entry["size"]] for entry in zip_entries(directory)]


def zip_set_entries(paths, *, spanned=False):
    """
    Return ``zip_entries`` for a ZIP file, or a split set's parts in order. A ZIP member has its own ``members``.

    A spanned set (.z01, .z02, ..., .zip) has a disk per part. A numbered set (.zip.001, .zip.002, ...) is one file cut
    into parts.
    """
    sizes = [path.stat().st_size for path in paths]

    def read(disk, offset, length):
        if not spanned:
            disk = 0
        while disk < len(sizes) - 1 and offset >= sizes[disk]:
            offset -= sizes[disk]
            disk += 1
        chunks = []
        while length > 0 and disk < len(paths):
            with paths[disk].open("rb") as f:
                f.seek(offset)
                chunks.append(f.read(length))
            length -= len(chunks[-1])
            disk, offset = disk + 1, 0
        return b"".join(chunks)

    return _zip_set_entries(read, *((len(paths) - 1, sizes[-1]) if spanned else (0, sum(sizes))))


def _zip_set_entries(read, last, end, depth=0):
    start = max(0, end - 65557)  # the end record, with a comment of up to 64 KiB
    tail = read(last, start, end - start)
    at = tail.rfind(b"PK\x05\x06")
    if at < 0:
        raise ValueError("no end of central directory record")
    disk, count, length, offset = struct.unpack("<2xH2xHII", tail[at + 4 : at + 20])
    if ZIP64_OFFSET in {length, offset} or 0xFFFF in {disk, count}:  # noqa: PLR2004
        if tail[at - 20 : at - 16] != b"PK\x06\x07":
            raise ValueError("no ZIP64 end of central directory locator")
        record_disk, record_offset = struct.unpack("<IQ", tail[at - 16 : at - 4])
        record = read(record_disk, record_offset, 56)
        if record[:4] != b"PK\x06\x06":
            raise ValueError("no ZIP64 end of central directory record")
        disk, count, length, offset = struct.unpack("<20xI8xQQQ", record)
    records = zip_records(read(disk, offset, length))
    if len(records) != count:
        raise ValueError(f"{len(records)} members in the member list, expected {count}")
    for entry, location in records:
        if depth < MAX_ZIP_DEPTH and not entry["dir"] and entry["name"].lower().endswith(".zip"):
            try:
                data = _zip_member_data(read, entry, *location)
                entry["members"] = _zip_set_entries(
                    lambda _, at, n, data=data: data[at : at + n], 0, len(data), depth + 1
                )
            except ValueError, struct.error, zlib.error, OSError, EOFError, lzma.LZMAError:
                pass
    return [entry for entry, _ in records]


def _zip_member_data(read, entry, method, flags, compressed, disk, offset):
    header = read(disk, offset, 30)
    if header[:4] != b"PK\x03\x04" or flags & 1:
        raise ValueError("unreadable member")
    name_length, extra_length = struct.unpack("<HH", header[26:30])
    data = read(disk, offset + 30 + name_length + extra_length, compressed)
    match method:
        case 0:
            pass
        case 8:
            data = zlib.decompressobj(-15).decompress(data)
        case 12:
            data = bz2.decompress(data)
        case 14:  # LZMA: a version, the size of the properties, the properties, then raw LZMA data
            properties = data[4 : 4 + struct.unpack("<H", data[2:4])[0]]
            lc_lp_pb, dict_size = struct.unpack("<BI", properties[:5])
            lzma_filter = {"id": lzma.FILTER_LZMA1, "dict_size": dict_size, "lc": lc_lp_pb % 9}
            lzma_filter |= {"lp": lc_lp_pb // 9 % 5, "pb": lc_lp_pb // 45}
            decompressor = lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=[lzma_filter])
            data = decompressor.decompress(data[4 + len(properties) :], entry["size"])
        case _:
            raise ValueError(f"unsupported compression method {method}")
    if len(data) != entry["size"] or f"{zlib.crc32(data):08X}" != entry["crc"]:
        raise ValueError("member doesn't match its size and CRC")
    return data


def zip_set_parts(path):
    """
    Return a ZIP file's parts in order and whether they're spanned, or None if it's not an entry point.

    An entry point is a .zip file or a numbered set's .zip.001 part. Parts share a name, apart from the spider's file
    number. If a part is repeated, the nearest file number wins.
    """

    def split(name):
        match = FILE_NUMBER_RE.match(name)
        return (int(match.group(1)), name[match.end() :]) if match else (0, name)

    number, name = split(path.name)
    if name.lower().endswith(".zip"):
        stem, pattern = name[:-4], SPANNED_PART_RE
    elif (match := NUMBERED_PART_RE.search(name)) and match.group(1) == "001":
        stem, pattern = name[: match.start()], NUMBERED_PART_RE
    else:
        return None
    candidates = collections.defaultdict(list)
    for sibling in path.parent.iterdir():
        other_number, other = split(sibling.name)
        if (match := pattern.search(other)) and other[: match.start()].lower() == stem.lower():
            candidates[int(match.group(1))].append((abs(other_number - number), sibling.name))
    if pattern is SPANNED_PART_RE:
        # The end record's disk number is the count of other parts, which can be fewer than share the name.
        with path.open("rb") as f:
            f.seek(max(0, path.stat().st_size - 65557))
            tail = f.read()
        if (at := tail.rfind(b"PK\x05\x06")) < 0:
            raise ValueError("no end of central directory record")
        count = struct.unpack("<H", tail[at + 4 : at + 6])[0]
        if count == 0xFFFF and tail[at - 20 : at - 16] == b"PK\x06\x07":  # noqa: PLR2004
            count = struct.unpack("<I", tail[at - 4 : at])[0] - 1  # the ZIP64 locator's total number of disks
    else:
        count = len(candidates)
    if any(i not in candidates for i in range(1, count + 1)):
        raise ValueError("missing parts")
    parts = [path.parent / min(candidates[i])[1] for i in range(1, count + 1)]
    if pattern is SPANNED_PART_RE:
        return [*parts, path], bool(parts)
    return parts, False


def archive_members(path):
    """
    Return ``zip_set_entries`` for a ZIP file or the entry point of a split set, or None.

    7z and RAR files aren't listed. Their names are Unicode (UTF-16 in 7z, UTF-8 in RAR 5, and a Unicode copy of any
    non-ASCII name in RAR 4), so every reader gets the same names. ZIP names can be in a code page (see zip_name).
    """
    try:
        if found := zip_set_parts(path):
            parts, spanned = found
            return zip_set_entries(parts, spanned=spanned)
    except OSError, ValueError, struct.error:
        pass
    return None


def file_sha256(path):
    """Return a file's SHA-256, as hexadecimal."""
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def versioned_path(path, suffix):
    """Return the path with the suffix added to its name, before an archive part's extension (``.zip.001``)."""
    extension = match.group(0) if (match := ARCHIVE_PART_RE.search(path.name)) else path.suffix
    return path.with_name(f"{path.name[: len(path.name) - len(extension)]}__{suffix}{extension}")


def split_sets(files):
    """Return the ``(entry, path, request)`` groups that are parts of one split archive."""
    groups = collections.defaultdict(list)
    for file in files:
        name = FILE_NUMBER_RE.sub("", file[1].name)
        if match := ARCHIVE_PART_RE.search(name):
            groups[file[1].parent, name[: match.start()].lower()].append(file)
    return [g for g in groups.values() if len(g) > 1 and any(PART_NUMBER_RE.search(f[1].name) for f in g)]


def save_file(directory, path, body, suffix=None):
    """
    Write a downloaded file, unless the same file is there. Return its path and ``remote_changed`` record, or None.

    If a different file is there, it stays, and the new one is saved beside it with its SHA-256 in its name. With a
    suffix (a split set's), the new one is saved with it, even if the same. Paths are relative to ``directory``.
    """
    target = directory / path
    if not target.exists():
        write_bytes(target, body)
        return path, None
    previous = file_sha256(target)
    current = hashlib.sha256(body).hexdigest()
    if previous == current and not suffix:
        return path, None
    versioned = versioned_path(path, suffix or current[:8])
    if not (directory / versioned).exists():
        write_bytes(directory / versioned, body)
    return versioned, {"previous_path": str(path), "previous_sha256": previous}


def size_tolerance(text, base):
    """Return half the step of a displayed size like ``0.17 MB``, in bytes: how far a file's size can be from it."""
    # A comma is a decimal point, as in parse_size().
    if match := re.search(r"\d+(?:[.,](\d+))?\s*(B|KB|MB|GB)\b", text or "", re.IGNORECASE):
        decimals = len(match.group(1) or "")
        return base ** ["B", "KB", "MB", "GB"].index(match.group(2).upper()) * 10**-decimals / 2 + 1
    return None


def describe_file(document, path):
    """Set a stored file's ``sha256`` and ``file_size`` on its document, and ``members`` for a ZIP entry point."""
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    document["sha256"] = digest.hexdigest()
    document["file_size"] = path.stat().st_size
    if (members := archive_members(path)) is not None:
        document["members"] = members
    else:
        document.pop("members", None)


@contextlib.contextmanager
def manifest_lock(directory):
    """Hold the store's lock while reading and writing its manifest, so that crawls and scripts don't lose rows."""
    with (directory / "manifest.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def write_manifest(directory, rows):
    """Replace the store's manifest with the rows, atomically."""
    temporary = directory / "manifest.json.tmp"
    temporary.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    temporary.replace(directory / "manifest.json")


def require_store(directory):
    """Return a store's directory, or raise if it links to a drive that isn't attached, rather than start another."""
    if directory.is_symlink() and not directory.exists():
        raise RuntimeError(f"The document store isn't attached: {directory} links to {directory.readlink()}")
    return directory


def host(url):
    return urlparse(url if "://" in url else f"https://{url}").netloc.lower().split(":")[0].removeprefix("www.")


class FetchMixin:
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


class BrowserUserAgentMiddleware:
    """Send a browser's user agent to the hosts in ``BROWSER_USER_AGENT_HOSTS``."""

    def process_request(self, request):
        if host(request.url) in BROWSER_USER_AGENT_HOSTS:
            request.headers["User-Agent"] = BROWSER_USER_AGENT


def parse_size(text, base=1024):
    """Parse a file size like ``731 KB`` or ``0.64 MB`` to bytes, with ``base`` bytes to the KB (1000 or 1024)."""
    if match := re.search(r"([\d.,]+)\s*(B|KB|MB|GB)\b", text or "", re.IGNORECASE):
        return int(
            float(match.group(1).replace(",", ".")) * base ** ["B", "KB", "MB", "GB"].index(match.group(2).upper())
        )
    return None


def compact(text):
    return re.sub(r"\s+", "", text or "").lower().replace("\u2013", "-").replace("\u2014", "-")


def words_in_order(reference, number):
    """Return whether the reference's words occur in order among the number's, like "EZP 74/22" in "EZP nr 74/22"."""
    words = iter(re.findall(r"\w+", number.lower()))
    return all(word in words for word in re.findall(r"\w+", reference.lower()))


def alphanumeric(text):
    return re.sub(r"\W+", "", text or "").lower()


def parse_datetime(value):
    """Parse an ISO 8601 datetime, or a TED date like ``2026-03-09+01:00``. Times without offsets are Polish."""
    if not value:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2}(?::\d{2})?)?", value):
        return dt.datetime.fromisoformat(value).replace(tzinfo=WARSAW)
    value = value.replace("Z", "+00:00")
    if re.match(r"\d{4}-\d{2}-\d{2}[+-]", value):
        value = f"{value[:10]}T23:59:59{value[10:]}"
    return dt.datetime.fromisoformat(value)


def same_buyer(names, others):
    """Return whether any buyer name shares two words, or all of the shorter name's words, with any other name."""
    for name in names:
        for other in others:
            a, b = buyer_words(name), buyer_words(other)
            if a and b and len(a & b) >= min(2, len(a), len(b)):
                return True
    return False


def buyer_words(name):
    # Five-letter prefixes match inflected forms, like "Ostrołęka" and "w Ostrołęce".
    text = unicodedata.normalize("NFC", html.unescape(name or "")).lower().translate(FOLD)
    return {word[:5] for word in re.findall(r"\w{3,}", text) if word not in BUYER_STOPWORDS}


def write_bytes(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)


def normalize_url(url):
    """Unescape HTML entities, strip trailing punctuation and correct misspelled hosts in a notice's documents URL."""
    url = html.unescape(url).rstrip(".,;)")
    for typo, correct in HOST_TYPOS.items():
        url = re.sub(rf"^(?:https?://)?{re.escape(typo)}(?=[/:?#]|$)", f"https://{correct}", url)
    return url


def reference_numbers(text):
    """Split a reference like "nr z Platformy: 9090/IREZA3/02597/01189/23/P; nr sprawy: PZ.292.436.2023"."""
    return [number for part in text.split(";") if (number := part.rsplit(":", 1)[-1].strip())]


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def polish_date(text):
    """Return the date of a text like "1.10.2024" or "1 października 2024", or None if it isn't one or is invalid."""
    if not text or not (match := POLISH_DATE_RE.fullmatch(text.strip())):
        return None
    month = int(match[2]) if match[2] else POLISH_MONTHS.index(match[3]) + 1
    try:
        return dt.date(int(match[4]), month, int(match[1]))
    except ValueError:
        return None


def parse_notices(text):
    """Return the normalised notice numbers in free text."""
    found = set()
    for pattern, fmt in NOTICE_PATTERNS:
        found |= {fmt(m) for m in pattern.finditer(text)}
        text = pattern.sub(" ", text)
    return found
