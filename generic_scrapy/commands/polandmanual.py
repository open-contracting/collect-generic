__review_status__ = "unreviewed"
__generated_by__ = "claude-code/claude-opus-5-5"
__generated_at__ = "2026-12-03"

import collections
import contextlib
import copy
import csv
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import unicodedata
import zipfile
import zlib
from pathlib import Path
from typing import NamedTuple

from nutcracker.archive import safe_member, zip_info_name, zip_is_dir
from scrapy.commands import ScrapyCommand
from scrapy.exceptions import UsageError

from generic_scrapy.poland.common import (
    DOWNLOADS_FALSE_ERROR,
    copy_deadline,
    describe_file,
    file_sha256,
    host,
    manifest_lock,
    parse_datetime,
    parse_size,
    versioned_path,
)
from generic_scrapy.poland.manual import read_rows, save_rows, store_directories
from generic_scrapy.poland.names import file_role
from generic_scrapy.poland.rows import (
    NOTICE_SEPARATOR_RE,
    PRIORITY_GROUPS,
    files,
    finish,
    first_appeal_at,
    notice,
    set_status,
)

# PKP PLK's platform wraps each download in a zip like 202611271842_Specyfikacja.zip, or "... (1).zip" if repeated.
WRAPPER_RE = re.compile(r"^\d{12}_(?:Specyfikacja|Dokumenty)(?: \(\d+\))?\.zip$")
SIDECARS = {"notes.txt": "notes_path", "page.txt": "page_text_path"}
NOTES_RE = re.compile(r"^notes.*\.txt$", re.IGNORECASE)
JUNK_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}
SECTION_RE = re.compile(r"^DOWNLOADED\b.*$", re.MULTILINE)
SECTION_END_RE = re.compile(r"^(?:SKIPPED|NOT [A-Z]+|NOTES|MISSING|INCOMPLETE|FAILED)\b", re.MULTILINE)
DATE_RE = re.compile(
    r"(?<!\d)(?:(\d{4})-(\d{2})-(\d{2})|(\d{2})\.(\d{2})\.(\d{4}))(?:r\.?)?(?:[ T](\d{2}:\d{2}(?::\d{2})?))?(?!\d)"
)
# A browser saves a second download of "name.ext" as "name (1).ext".
COPY_RE = re.compile(r" \(\d+\)(?=(?:\.\w+)?$)")
SOURCE_RE = re.compile(r"^Source(?: URL)?: (\S+)", re.MULTILINE)
DEADLINE_RE = re.compile(r"^Bid deadline[^:]*: .*?(\d{4}-\d{2}-\d{2} \d{2}:\d{2})", re.MULTILINE)
# For example: /transakcja/1270056, /open-preview-auction.html/81052, ,123, przetargi.php?id=2724 or
# /62246-zakup-autobusow.html (a BIP's article).
PROCEDURE_ID_RE = re.compile(
    r"/(\d{4,})(?:/details)?(?:[/#?]|$)|,(\d+),|[?&]id=(\d+)(?:&|$)|/(\d{4,})-[^/?#]*\.html?$"
)
# platformazakupowa.pl answers a blocked download with a one-page PDF of this size, whatever the file's name.
BLOCK_PAGE_HOST = "platformazakupowa.pl"
BLOCK_PAGE_SIZE = 104_064


class Item(NamedTuple):
    """A received file: its path's parts, its size, and the file or zip it's in (with its member)."""

    parts: tuple
    size: int
    source: Path
    info: zipfile.ZipInfo | None


def nfc(text):
    return unicodedata.normalize("NFC", text)


def safe_parts(name):
    """Return a relative path's NFC parts, or exit if nutcracker's ``safe_member`` rejects it."""
    name = nfc(name).replace("\\", "/")
    parts = tuple(part for part in name.split("/") if part not in {"", "."})
    if not safe_member(name) or not parts:
        raise SystemExit(f"Unsafe path: {name!r}")
    return parts


def junk(parts):
    return parts[0] == "__MACOSX" or parts[-1] in JUNK_NAMES or parts[-1].startswith("._")


def zip_items(path):
    """Return a zip's files as items, refusing symlinks and paths that leave the zip's directory."""
    items = []
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            if zip_is_dir(info):
                continue
            if stat.S_ISLNK(info.external_attr >> 16):
                raise SystemExit(f"{path}: {info.filename!r} is a symlink")
            parts = safe_parts(zip_info_name(info))
            if not junk(parts):
                items.append(Item(parts, info.file_size, path, info))
    return items


def folder_items(directory):
    """Return a folder's files as items, refusing symlinks."""
    items = []
    for root, directories, names in os.walk(directory):
        for name in directories + names:
            if (Path(root) / name).is_symlink():
                raise SystemExit(f"{Path(root) / name} is a symlink")
        for name in names:
            path = Path(root) / name
            if not path.is_file():
                raise SystemExit(f"{path} isn't a regular file")
            parts = safe_parts(path.relative_to(directory).as_posix())
            if not junk(parts):
                items.append(Item(parts, path.stat().st_size, path, None))
    return items


def file_item(path):
    if path.is_symlink() or not path.is_file():
        raise SystemExit(f"{path} isn't a regular file")
    return Item(safe_parts(path.name), path.stat().st_size, path, None)


def is_zip(path):
    return path.suffix.lower() == ".zip" and not path.is_symlink() and path.is_file()


def control_items(sources, control_id=None):
    """
    Return the received files and the control's ID, from a control's folder or zip, or from its parts.

    The first source is the control's folder, or a zip of it (or of its files, with ``control_id``). Each other source
    is a part, if it's a zip of the control's folder, or else a loose file, at the top. A file received twice is kept
    once; received twice, differently, it stops the command.
    """
    first, *others = sources
    if is_zip(first):
        items = zip_items(first)
        tops = {item.parts[0] for item in items}
        # A zip of the control's folder: strip the folder.
        if len(tops) == 1 and all(len(item.parts) > 1 for item in items):
            top = tops.pop()
            items = [item._replace(parts=item.parts[1:]) for item in items]
        else:
            top = None
    elif first.is_dir() and not first.is_symlink():
        items, top = folder_items(first), nfc(first.name)
    else:
        raise UsageError(f"{first} is neither a folder nor a zip")
    control_id = control_id or top
    if not control_id:
        raise UsageError("Set --control: the zip has no single top folder")
    safe_parts(control_id)

    for source in others:
        part = zip_items(source) if is_zip(source) else []
        if part and all(len(item.parts) > 1 and item.parts[0] == control_id for item in part):
            items.extend(item._replace(parts=item.parts[1:]) for item in part)
        else:
            items.append(file_item(source))

    unique = {}
    for item in items:
        if (seen := unique.get(item.parts)) is None:
            unique[item.parts] = item
        elif seen.size != item.size or item_sha256(seen) != item_sha256(item):
            raise SystemExit(f"{'/'.join(item.parts)} is received twice, with different contents")
    return list(unique.values()), control_id


def procedure_id_in(url):
    """Return the platform's procedure ID in the URL, or None."""
    if match := PROCEDURE_ID_RE.search(url):
        return next(group for group in match.groups() if group)
    return None


def block_pages(items, url, allowed=()):
    """Return the errors for received files that are the size of the platform's block page, if it has one."""
    if host(url or "") != BLOCK_PAGE_HOST:
        return []
    return [
        f"{'/'.join(item.parts)} is {BLOCK_PAGE_SIZE:,} bytes, the size of {BLOCK_PAGE_HOST}'s block page: "
        "download it again, or set --not-blocked NAME if it's the file"
        for item in items
        if item.size == BLOCK_PAGE_SIZE and item.parts[-1] not in allowed
    ]


@contextlib.contextmanager
def open_item(item):
    if item.info is None:
        with item.source.open("rb") as f:
            yield f
    else:
        with zipfile.ZipFile(item.source) as archive, archive.open(item.info) as f:
            yield f


def item_sha256(item):
    digest = hashlib.sha256()
    with open_item(item) as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def copy_item(item, destination):
    """Copy the item as received, without overwriting anything."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with open_item(item) as f, destination.open("xb") as out:
        shutil.copyfileobj(f, out, 1 << 20)
    if destination.stat().st_size != item.size:
        raise SystemExit(f"{destination}: wrote {destination.stat().st_size} bytes, expected {item.size}")


def downloaded_lines(notes):
    """Return the lines of the notes' DOWNLOADED section, NFC-normalized, with whitespace collapsed."""
    if not (match := SECTION_RE.search(notes)):
        return []
    section = notes[match.end() :]
    if end := SECTION_END_RE.search(section):
        section = section[: end.start()]
    # A line listed twice is one file.
    return list(dict.fromkeys(" ".join(line.split()) for line in nfc(section).splitlines() if line.strip()))


def name_pattern(name):
    """Match a file name in a line, not as the end of a longer name."""
    return re.compile(rf"(?<![^\s|\[\](\"'„]){re.escape(name)}(?![^\s|\[\](),;\"”])")


def line_date(text):
    """Return the first date in the text (``YYYY-MM-DD`` or ``DD.MM.YYYY``, with an optional time), or None."""
    if not (match := DATE_RE.search(text)):
        return None
    year, month, day = match.group(1, 2, 3) if match.group(1) else match.group(6, 5, 4)
    try:
        return parse_datetime(f"{year}-{month}-{day}" + (f" {match.group(7)}" if match.group(7) else ""))
    except ValueError:
        return None


def match_lines(items, lines):
    """Return each item's publication date from its line in the notes (or None), and the lines that no item matched."""
    used = set()
    dates = []
    for item in items:
        name = " ".join(item.parts[-1].split())
        candidates = []
        for variant in dict.fromkeys([name, COPY_RE.sub("", name)]):
            pattern = name_pattern(variant)
            if candidates := [(i, m) for i, line in enumerate(lines) if (m := pattern.search(line))]:
                break
        # A file in a subfolder prefers a line that names its folder, like "[Zmiana SWZ nr 11] name".
        if len(item.parts) > 1 and (
            inside := [(i, m) for i, m in candidates if item.parts[-2].casefold() in lines[i].casefold()]
        ):
            candidates = inside
        candidates = [(i, m) for i, m in candidates if i not in used] or candidates
        if not candidates:
            dates.append(None)
            continue
        rest = {i: f"{lines[i][: m.start()]} {lines[i][m.end() :]}" for i, m in candidates}
        sized = [(i, m) for i, m in candidates if parse_size(rest[i])]
        if len(candidates) > 1 and sized:
            index, _ = min(sized, key=lambda c: abs(parse_size(rest[c[0]]) - item.size))
        else:
            index, _ = candidates[0]
        used.add(index)
        dates.append(line_date(rest[index]))
    return dates, [line for i, line in enumerate(lines) if i not in used]


def name_dates(values):
    """Parse ``NAME=DATE`` options into {NFC name: datetime or None}."""
    out = {}
    for value in values:
        name, separator, date = value.partition("=")
        if not separator:
            raise UsageError(f"Expected NAME=DATE, not {value!r}")
        out[nfc(name)] = parse_datetime(date.strip()) if date.strip() else None
    return out


def new_document(path, name, title, size, published):
    return {
        "path": path and str(path),
        "url": None,
        "title": title,
        "file_name": name,
        "size": size,
        "published_at": published and published.isoformat(),
        "role": file_role(name, title),
        "superseded": False,
        "state": None,
        "after_deadline": False,
    }


def describe(store, documents):
    """Set the stored files' ``sha256``, ``file_size`` and ``members``, and a PDF copy of a notice's deadline."""
    for d in documents:
        path = store / d["path"]
        describe_file(d, path)
        if path.suffix.lower() == ".pdf":
            copy_deadline(d, path.read_bytes)


def stored_files(row):
    """Return the row's stored files by SHA-256, leaving out notices' copies."""
    return {
        d["sha256"]: d
        for d in row["documents"]
        if d.get("sha256") and not {"ted", "notices"} & set(Path(d["path"]).parts)
    }


def archived_files(documents):
    """Return the ``(size, crc)`` of each member of the documents' archives, at any depth."""
    found = set()
    stack = [m for d in documents for m in d.get("members") or []]
    while stack:
        member = stack.pop()
        if not member["dir"]:
            found.add((member["size"], member["crc"]))
        stack.extend(member.get("members") or [])
    return found


def crc32(path):
    """Return a file's CRC-32, as in ``members``."""
    crc = 0
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            crc = zlib.crc32(chunk, crc)
    return f"{crc:08X}"


class PolandManual(ScrapyCommand):
    """
    Manage a poland store's manual rows, of files collected by hand.

    add <store> <control folder or zip> [<part or file>...]: a control's folder, or a zip of it, with notes.txt (and
    maybe page.txt) becomes the control's manual row. Other zips of the control's folder are its parts, and other files
    are added at its top. An existing manual row is replaced only with --replace.

    fill <store> <control_id> [<file>...]: loose files, or PKP PLK's wrapper zips, fill the row's documents that have
    no file, matched by file name.

    cede <store> <runs glob> <control_id>...: each manual row gives way to the control's crawled row, if the crawl has
    every file collected by hand.

    Dry run unless --apply. See the README's `polandmanual` section.
    """

    requires_project = True

    def syntax(self):
        return (
            "add <store> <control folder or zip> [<part or file>...] | fill <store> <control_id> [<file>...] "
            "| cede <store> <runs glob> <control_id>... [options]"
        )

    def short_desc(self):
        return "Add, fill or cede a poland store's manual rows, of files collected by hand"

    def long_desc(self):
        return self.__doc__

    def add_options(self, parser):
        super().add_options(parser)
        parser.add_argument("--manifests", default="manifests", help="The directory of the manifests' copies")
        parser.add_argument("--apply", action="store_true", help="Write the changes (otherwise, a dry run)")
        parser.add_argument(
            "--unavailable-note",
            help="add, fill: unavailable key files that the row doesn't list, like 'no SWZ' ('' clears)",
        )
        parser.add_argument(
            "--not-blocked",
            action="append",
            default=[],
            metavar="NAME",
            help=f"add, fill: a received file that is the size of {BLOCK_PAGE_HOST}'s block page, but isn't it",
        )
        group = parser.add_argument_group("add")
        group.add_argument("--control", help="The control ID, if not the folder's name or the zip's top folder")
        group.add_argument("--url", help="The procedure's URL, if not the notes' Source line")
        group.add_argument(
            "--source",
            help="Where the files come from, if not a platform, like 'ppo': the row's source and folder name",
        )
        group.add_argument("--procedure-id", help="The platform's procedure ID, if not in the URL ('' for none)")
        group.add_argument("--deadline", help="The bid deadline, 'YYYY-MM-DD HH:MM' in Polish time, if not the notes'")
        group.add_argument("--replace", action="store_true", help="Replace an existing manual row")
        group.add_argument(
            "--date", action="append", default=[], help="NAME=DATE: a file's publication date, if not in the notes"
        )
        group.add_argument("--undated", action="store_true", help="Allow files without a publication date")
        group.add_argument(
            "--missing",
            action="append",
            default=[],
            help="add, fill: NAME=DATE, a file not received (no path), or '[DESCRIPTION]=' if its name isn't known",
        )
        group.add_argument(
            "--requests", help="A CSV like the spider's notice_numbers, for a control without a row in the store"
        )
        group.add_argument("--appeals", help="A CSV with control_id and appeal_filed_at, for KIO cases")
        group = parser.add_argument_group("fill")
        group.add_argument("--folder", help="The folder under the control's, if the row has no notes_path")
        group.add_argument(
            "--alias", action="append", default=[], help="RECEIVED=LISTED: a received file's name in the row"
        )
        group.add_argument("--unwrap", action="store_true", help="Treat every zip as a wrapper, not only PKP PLK's")
        group.add_argument(
            "--notes", action="append", default=[], help="A notes file, or a zip of <control_id>/notes*.txt"
        )
        group = parser.add_argument_group("cede")
        group.add_argument(
            "--except",
            dest="excepted",
            action="append",
            default=[],
            metavar="TITLE",
            help="A manual file's title that the crawled row can lack (repeatable)",
        )

    def run(self, args, opts):
        changes = bool(opts.missing or opts.notes) or opts.unavailable_note is not None
        if len(args) >= 3 and args[0] == "add":  # noqa: PLR2004
            self.add(args[1], [Path(arg) for arg in args[2:]], opts)
        elif len(args) >= 3 and args[0] == "fill" and (args[3:] or changes):  # noqa: PLR2004
            self.fill(args[1], args[2], [Path(arg) for arg in args[3:]], opts)
        elif len(args) >= 4 and args[0] == "cede":  # noqa: PLR2004
            self.cede(args[1], args[2], args[3:], opts)
        else:
            raise UsageError

    def add(self, store_name, sources, opts):
        items, control_id = control_items(sources, opts.control)
        sidecars = {item.parts[0]: item for item in items if len(item.parts) == 1 and item.parts[0] in SIDECARS}
        received = sorted((item for item in items if item not in sidecars.values()), key=lambda item: item.parts)
        if "notes.txt" not in sidecars:
            raise SystemExit(f"{sources[0]}: no notes.txt")
        with open_item(sidecars["notes.txt"]) as f:
            notes = f.read().decode("utf-8", "replace")

        url = opts.url or ((match := SOURCE_RE.search(notes)) and match.group(1).rstrip(";,)"))
        if not url and not opts.source:
            raise SystemExit("Set --url or --source: the notes have no Source line")
        deadline_text = opts.deadline or ((match := DEADLINE_RE.search(notes)) and match.group(1))
        if not deadline_text:
            raise SystemExit("Set --deadline: the notes have no Bid deadline line")
        deadline = parse_datetime(deadline_text)
        if opts.source:
            folder = Path(control_id, *safe_parts(opts.source))
        else:
            procedure_id = opts.procedure_id
            if procedure_id is None and not (procedure_id := procedure_id_in(url)):
                raise SystemExit(f"Set --procedure-id: none in {url}")
            folder = Path(control_id, *safe_parts(f"{host(url)}-{procedure_id}" if procedure_id else host(url)))

        overrides, missing = name_dates(opts.date), name_dates(opts.missing)
        dates, unmatched = match_lines(received, downloaded_lines(notes))
        errors = block_pages(received, url, opts.not_blocked)
        for i, item in enumerate(received):
            for key in (item.parts[-1], "/".join(item.parts)):
                if key in overrides:
                    dates[i] = overrides[key]
            if dates[i] is None and not opts.undated:
                errors.append(f"No date in the notes for {'/'.join(item.parts)}: set --date NAME=DATE or --undated")

        store, manifests = store_directories(self.settings["FILES_STORE"], opts.manifests, store_name)
        with manifest_lock(store):
            rows = read_rows(store, manifests)
            by_id = {row["control_id"]: row for row in rows}
            previous = by_id.get(control_id)
            if previous is None:
                row = self.requested_row(control_id, opts.requests)
                rows.append(row)
            elif previous.get("collection") == "manual" and not opts.replace:
                raise SystemExit(f"{control_id} is already a manual row: add --replace to replace it")
            else:
                row = copy.deepcopy(previous)
            before = (row.get("status"), row.get("reason"))

            # The crawl's notices stay. An e-Zamówienia row keeps its documents, including the list of deleted files.
            # A replaced manual row keeps its stored files, as a crawl does.
            ezamowienia = row.get("source") == "ezamowienia"
            replaced = bool(previous) and previous.get("collection") == "manual"
            kept = [d for d in row["documents"] if notice(d) or ezamowienia or (replaced and d.get("path"))]
            kept_by_size = collections.defaultdict(list)
            for d in kept:
                if d.get("sha256") and not notice(d):
                    kept_by_size[d.get("file_size")].append(d)

            writes = []
            documents = []
            touched = []
            for item, published in zip(received, dates, strict=True):
                name = item.parts[-1]
                title = f"{'/'.join(item.parts[:-1])} / {name}" if len(item.parts) > 1 else name
                destination = folder.joinpath(*item.parts)
                sha256 = None
                if kept_by_size.get(item.size):
                    sha256 = item_sha256(item)
                    if same := next((d for d in kept_by_size[item.size] if d["sha256"] == sha256), None):
                        sys.stdout.write(f"{control_id}: {title} is stored already, as {same['path']}\n")
                        continue
                if (store / destination).exists():
                    if not opts.replace:
                        errors.append(f"{store / destination} exists")
                        continue
                    sha256 = sha256 or item_sha256(item)
                    if file_sha256(store / destination) != sha256:
                        destination = versioned_path(destination, sha256[:8])
                        if (store / destination).exists():
                            errors.append(f"{store / destination} exists")
                            continue
                        writes.append((item, destination))
                else:
                    writes.append((item, destination))
                document = new_document(destination, name, title, item.size, published)
                documents.append(document)
                touched.append(document)
            for name, published in missing.items():
                documents.append(new_document(None, name, name, None, published))

            for name, key in SIDECARS.items():
                if item := sidecars.get(name):
                    destination = self.sidecar_destination(store, folder / name, item, replace=opts.replace)
                    if destination is None:
                        errors.append(f"{store / folder / name} exists")
                        continue
                    if not (store / destination).exists():
                        writes.append((item, destination))
                    row[key] = str(destination)

            destinations = [destination for _, destination in writes]
            if duplicates := [d for d, n in collections.Counter(destinations).items() if n > 1]:
                errors.extend(f"Two files would be written to {d}" for d in duplicates)
            if errors:
                raise SystemExit("\n".join(errors))

            if opts.source:
                row["source"] = opts.source
            elif not ezamowienia:
                row["source"], row["procedure_url"] = f"platform:{host(url)}", url
            row["bid_deadline_final"] = deadline.isoformat()
            row["bid_deadline_original"] = row.get("bid_deadline_original") or row["bid_deadline_final"]
            row.pop("bid_deadline_final_kind", None)
            row["collection"] = "manual"
            row.pop("crawl", None)
            row["documents"] = kept + sorted(documents, key=lambda d: d["published_at"] or "")
            row["status"], row["reason"] = "not_found", "no file collected by hand"
            if opts.unavailable_note:
                row["unavailable_note"] = opts.unavailable_note
            else:
                row.pop("unavailable_note", None)
            finish(row)
            by_id[control_id] = row

            roles = collections.Counter(d["role"] for d in documents)
            sys.stdout.write(
                f"{control_id} [{row['group']}] {folder}: {len(documents)} files ({len(missing)} not received), "
                f"{sum(d['after_deadline'] for d in documents)} after the deadline {row['bid_deadline_final']}; "
                f"roles {dict(roles)}\n"
                f"{control_id}: {before[0]}, {before[1]} -> {row['status']}, {row['reason']}; "
                f"first appeal {row['first_appeal_at']}\n"
            )
            for line in unmatched:
                sys.stdout.write(f"    listed, not received: {line[:150]}\n")
            if opts.appeals:
                self.report_appeals(control_id, documents, rows, opts.appeals)
            self.write(store, manifests, [by_id[row["control_id"]] for row in rows], writes, touched, opts)

    def fill(self, store_name, control_id, paths, opts):
        received, notes = [], []
        for path in paths:
            if path.suffix.lower() == ".zip" and (opts.unwrap or WRAPPER_RE.match(nfc(path.name))):
                if path.is_symlink() or not path.is_file():
                    raise SystemExit(f"{path} isn't a regular file")
                for item in zip_items(path):
                    item = item._replace(parts=item.parts[-1:])  # noqa: PLW2901
                    (notes if NOTES_RE.match(item.parts[0]) else received).append(item)
            else:
                received.append(file_item(path))
        for path in map(Path, opts.notes):
            if path.suffix.lower() == ".zip":
                notes.extend(
                    item._replace(parts=item.parts[-1:])
                    for item in zip_items(path)
                    if NOTES_RE.match(item.parts[-1]) and (len(item.parts) == 1 or item.parts[0] == control_id)
                )
            else:
                notes.append(file_item(path))
        aliases = {}
        for value in opts.alias:
            name, separator, listed = value.partition("=")
            if not separator:
                raise UsageError(f"Expected RECEIVED=LISTED, not {value!r}")
            aliases[nfc(name)] = nfc(listed)

        store, manifests = store_directories(self.settings["FILES_STORE"], opts.manifests, store_name)
        with manifest_lock(store):
            rows = read_rows(store, manifests)
            by_id = {row["control_id"]: row for row in rows}
            if control_id not in by_id:
                raise SystemExit(f"{control_id} has no row in {store / 'manifest.json'}")
            row = copy.deepcopy(by_id[control_id])
            before = (row["status"], row["reason"])
            if opts.folder:
                folder = Path(control_id, *safe_parts(opts.folder))
            elif row.get("notes_path"):
                folder = Path(row["notes_path"]).parent
            else:
                raise SystemExit(f"Set --folder: {control_id} has no notes_path")

            for name, published in name_dates(opts.missing).items():
                if any(nfc(d.get("file_name") or "") == name for d in row["documents"]):
                    raise SystemExit(f"{control_id}: a document is named {name}")
                row["documents"].append(new_document(None, name, name, None, published))

            missing = collections.defaultdict(list)
            for d in row["documents"]:
                # A link to a web page has no file name: match it by its title, with --alias.
                if not d.get("path") and not notice(d) and (name := d.get("file_name") or d.get("title")):
                    missing[nfc(name)].append(d)
            errors = block_pages(received, row.get("procedure_url"), opts.not_blocked)
            writes, touched, taken = [], [], set()
            for item in received:
                name = item.parts[0]
                candidates = [d for d in missing.get(aliases.get(name, name), []) if id(d) not in taken]
                if len(candidates) > 1 and len(sized := [d for d in candidates if d.get("size") == item.size]) == 1:
                    candidates = sized
                if len(candidates) != 1:
                    errors.append(f"{name}: {len(candidates)} documents without a file have this name")
                    continue
                d = candidates[0]
                taken.add(id(d))
                suffix = f" / {d['file_name']}"
                subfolder = safe_parts(d["title"].removesuffix(suffix)) if d["title"].endswith(suffix) else ()
                destination = folder.joinpath(*subfolder, name)
                if (store / destination).exists():
                    if file_sha256(store / destination) != item_sha256(item):
                        errors.append(f"{store / destination} exists, and differs")
                        continue
                    sys.stdout.write(f"{control_id}: {destination} is stored already\n")
                else:
                    writes.append((item, destination))
                sys.stdout.write(f"{control_id}: {destination} {item.size:,} (listed {d.get('size') or 0:,})\n")
                d.update({"path": str(destination), "size": item.size, "file_name": name})
                # A file whose name wasn't known is listed by a description in brackets, like "[SWZ]".
                if d["title"].startswith("["):
                    d["title"] = name
                for key in ("error", "skipped", "download_pending"):
                    d.pop(key, None)
                touched.append(d)
            for item in notes:
                destination = self.sidecar_destination(store, folder / item.parts[0], item, replace=True)
                if not (store / destination).exists():
                    writes.append((item, destination))
                row.setdefault("notes_path", str(destination))
            if duplicates := [d for d, n in collections.Counter(d for _, d in writes).items() if n > 1]:
                errors.extend(f"Two files would be written to {d}" for d in duplicates)
            if errors:
                raise SystemExit("\n".join(errors))

            if row.get("collection") != "manual":
                sys.stdout.write(f"{control_id}: becomes a manual row, so that a crawl doesn't replace it\n")
                row["collection"] = "manual"
                row.pop("crawl", None)
            if opts.unavailable_note is not None:
                if opts.unavailable_note:
                    row["unavailable_note"] = opts.unavailable_note
                else:
                    row.pop("unavailable_note", None)
            set_status(row, files(row["documents"]))
            row["first_appeal_at"] = first_appeal_at(row["documents"])
            by_id[control_id] = row
            left = [name for name, ds in missing.items() for d in ds if id(d) not in taken]
            sys.stdout.write(
                f"{control_id}: {before[0]}, {before[1]} -> {row['status']}, {row['reason']}; "
                f"{len(left)} documents still without a file\n"
            )
            self.write(store, manifests, [by_id[row["control_id"]] for row in rows], writes, touched, opts)

    def requested_row(self, control_id, path):
        """Return a row for a control that the spider skipped (like one without a notice number)."""
        if not path:
            raise SystemExit(f"{control_id} has no row in the store: set --requests to create one")
        with Path(path).open(encoding="utf-8", newline="") as f:
            requests = {r["control_id"]: r for r in csv.DictReader(f)}
        if control_id not in requests:
            raise SystemExit(f"{control_id} isn't in {path}")
        request = requests[control_id]
        return {
            "control_id": control_id,
            "group": next((name for name, test in PRIORITY_GROUPS if test(request)), None),
            "notice_ids": [n for n in NOTICE_SEPARATOR_RE.split((request.get("notice_ids") or "").strip()) if n],
            "source": "unresolved",
            "procedure_url": None,
            "tender_ids": [],
            "bid_deadline_original": None,
            "bid_deadline_final": None,
            "contract_type": request.get("contract_type") or None,
            "documents": [],
        }

    def sidecar_destination(self, store, destination, item, *, replace):
        """Return where to copy a notes or page file: its name, else the first free or identical ``<stem>_<n>``."""
        candidate, n = destination, 1
        while (store / candidate).exists():
            if not replace:
                return None
            if file_sha256(store / candidate) == item_sha256(item):
                return candidate
            n += 1
            candidate = destination.with_stem(f"{destination.stem}_{n}")
        return candidate

    def report_appeals(self, control_id, documents, rows, path):
        """Print the files published on or after the appeal, and how the store's manual rows treat such files."""
        with Path(path).open(encoding="utf-8", newline="") as f:
            appeals = {r["control_id"]: r["appeal_filed_at"] for r in csv.DictReader(f) if r.get("appeal_filed_at")}
        if not (filed := appeals.get(control_id)):
            sys.stdout.write(f"{control_id}: no appeal_filed_at in {path}\n")
            return
        after = [d for d in documents if (d["published_at"] or "")[:10] >= filed]
        sys.stdout.write(f"{control_id}: {len(after)} files published on or after the appeal ({filed})\n")
        manual = [
            r
            for r in rows
            if r.get("collection") == "manual" and r["control_id"] in appeals and r["control_id"] != control_id
        ]
        keeping = [
            r
            for r in manual
            if any(
                not notice(d) and (d.get("published_at") or "")[:10] >= appeals[r["control_id"]]
                for d in r["documents"]
            )
        ]
        sys.stdout.write(f"    {len(keeping)} of {len(manual)} other manual rows have files from on or after theirs\n")

    def write(self, store, manifests, rows, writes, touched, opts):
        sys.stdout.write(f"{len(writes)} files to write\n")
        if not opts.apply:
            sys.stdout.write("Dry run: nothing written (add --apply to write)\n")
            return
        for item, destination in writes:
            copy_item(item, store / destination)
        describe(store, touched)
        save_rows(store, manifests, rows)
        sys.stdout.write(f"Applied, and copied the manifest and coverage to {manifests}\n")

    def cede(self, store_name, runs_glob, controls, opts):
        """
        Replace manual rows with a crawl's rows, where the crawl has every file collected by hand.

        A crawl keeps a manual row, but records in coverage.json's manual_comparison which files both have (by
        SHA-256) and which only one has; the crawled row is in the store's runs/. Keep the crawled row where it loses
        nothing: it has every file collected by hand, and no information the manual row records is
        lost (like the reason a key file is missing, when the platform doesn't list it).

        The crawled row is the control's latest in the store's runs/<runs glob>, from a crawl that downloaded files.
        The manual row cedes only if it's manual, the crawled row has the same group, and it has every file of the
        manual row, by SHA-256. A manual file also counts if
        it's a member of a crawled archive (by size and CRC-32), like a platform's zip unpacked by hand, or if its
        title is given with --except, like a hand-made transcript of a page. The manual row's unavailable key files are
        printed, to check that the crawled row records them too.

        Then note the change on the control's tasks in the hand collection CSV, and delete the manually collected
        copies (each identical to a stored file) and the notes and page text, which nothing reads.
        """
        store, copy = store_directories(self.settings["FILES_STORE"], opts.manifests, store_name)
        with manifest_lock(store):
            rows = read_rows(store, copy)
            by_id = {row["control_id"]: row for row in rows}
            crawled = {}
            runs = sorted((store / "runs").glob(runs_glob))
            if not runs:
                raise SystemExit(f"No runs match {store / 'runs' / runs_glob}")
            for run in runs:
                with run.open(encoding="utf-8") as f:
                    for row in map(json.loads, f):
                        # A crawl with -a downloads=false would seem to lack the files.
                        if not any(d.get("error") == DOWNLOADS_FALSE_ERROR for d in row["documents"]):
                            crawled[row["control_id"]] = row

            for control_id in controls:
                manual, crawl = by_id.get(control_id), crawled.get(control_id)
                if manual is None or crawl is None:
                    raise SystemExit(f"{control_id}: not in the store's manifest, or not in the runs")
                # A crawl without the CSV's split columns leaves the group to the merge, which keeps the row's.
                crawl = {**crawl, "group": crawl["group"] or manual["group"]}
                if manual.get("collection") != "manual" or crawl["group"] != manual["group"]:
                    raise SystemExit(f"{control_id}: not a manual row, or the crawl's group differs")
                hand, found = stored_files(manual), stored_files(crawl)
                archived = archived_files(crawl["documents"])
                missing = []
                for k in hand.keys() - found.keys():
                    d = hand.pop(k)
                    if d["title"] in opts.excepted:
                        sys.stdout.write(f"{control_id}: excepted: {d['title']}\n")
                    elif (d["file_size"], crc32(store / d["path"])) in archived:
                        sys.stdout.write(f"{control_id}: in a crawled archive: {d['title']}\n")
                    else:
                        missing.append(d["title"])
                if missing:
                    raise SystemExit(f"{control_id}: the crawl lacks {missing}")
                extra = [d for k, d in found.items() if k not in hand]
                sys.stdout.write(
                    f"{control_id}: {len(hand)} files the same, {len(extra)} more "
                    f"({sum(bool(d.get('after_deadline')) for d in extra)} after the deadline); "
                    f"{manual['status']} -> {crawl['status']}, {crawl['reason']}\n"
                )
                for unavailable in manual.get("key_unavailable", []):
                    sys.stdout.write(
                        f"    manual row's unavailable key file: {unavailable['role']} {unavailable['title']}\n"
                    )
                by_id[control_id] = crawl

            if not opts.apply:
                sys.stdout.write("Dry run: nothing written (add --apply to write)\n")
                return
            save_rows(store, copy, [by_id[row["control_id"]] for row in rows], ceded=set(controls))
        sys.stdout.write(f"Applied, and copied the manifest and coverage to {copy}\n")
