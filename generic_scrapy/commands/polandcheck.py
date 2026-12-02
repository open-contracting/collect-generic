__review_status__ = "unreviewed"
__generated_by__ = "claude-code/claude-opus-5-5"
__generated_at__ = "2026-11-29"

import datetime as dt
import hashlib
import json
import re
import sys
from pathlib import Path

from lxml import etree
from nutcracker import Converter
from scrapy.commands import ScrapyCommand
from scrapy.exceptions import UsageError

from generic_scrapy.poland.common import alphanumeric, manifest_lock, reference_numbers
from generic_scrapy.poland.ezamowienia import html_text
from generic_scrapy.poland.manual import read_rows, store_directories
from generic_scrapy.poland.ted import LOT_SUFFIX_RE

# Archives over this size are mostly design documentation, and slow to convert.
MAX_FILE_SIZE = 100_000_000
MAX_FILES = 40
# Shorter references, like "27/2026", match too much text by chance.
MIN_REFERENCE_LENGTH = 4
NOTICE_REFERENCE_RE = re.compile(
    r"(?:Numer referencyjny\w*|Znak sprawy|Nr sprawy|Numer sprawy)(?: postępowania)?\s*:\s*([^\s,;]+(?: [^\s,;]+)?)",
    re.IGNORECASE,
)
BZP_REFERENCE_RE = re.compile(r"Numer referencyjny\w*:\s*(.+?)\s+\d+\.\d+\.\d*\.?\)")
BZP_TITLE_RE = re.compile(r"Nazwa zamówienia(?: albo umowy ramowej)?:\s*(.+?)\s+\d+\.\d+\.\d*\.?\)")
XML_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)


def ted_references(path):
    """Return a TED notice's references (BT-22, or its lots' if it has none) and titles, from its XML."""
    tree = etree.parse(str(path), XML_PARSER)
    references = tree.xpath("/*/*[local-name()='ProcurementProject']/*[local-name()='ID']/text()")
    references += tree.xpath("//*[local-name()='REFERENCE_NUMBER']/text()")
    if not references:
        # Lot IDs are often "Część 1", which would match any SWZ.
        references = tree.xpath(
            "//*[local-name()='ProcurementProjectLot']/*[local-name()='ProcurementProject']/*[local-name()='ID']/text()"
        )
    titles = tree.xpath("/*/*[local-name()='ProcurementProject']/*[local-name()='Name']/text()")
    titles += tree.xpath("//*[local-name()='OBJECT_CONTRACT']/*[local-name()='TITLE']//text()")
    return references, titles


def bzp_references(path):
    """Return a BZP notice's references and titles, from its HTML."""
    text = html_text(path.read_text(encoding="utf-8"))
    return BZP_REFERENCE_RE.findall(text), BZP_TITLE_RE.findall(text)


def checked_files(store, row):
    """Return the row's stored files published before the deadline, SWZ first."""
    files = [
        d
        for d in row["documents"]
        if d.get("path")
        and not d.get("notice")
        and not d.get("after_deadline")
        and (d.get("file_size") or 0) <= MAX_FILE_SIZE
        and (store / d["path"]).is_file()
    ]
    files.sort(key=lambda d: (d.get("role") != "swz", d.get("published_at") or ""))
    return files[:MAX_FILES]


class PolandCheck(ScrapyCommand):
    """
    Check that each row's documents are the procedure that its notices describe.

    procedures <store> [control_id...]: search the text of each row's files published before the deadline (the SWZ
    first, with OCR if the text layer doesn't match) for a reference number in its notices: a TED notice's internal
    identifier (BT-22, or REFERENCE_NUMBER), a BZP notice's "Numer referencyjny", or else one in a notice copy's text.
    The results are in the store's procedure_check.json, by control: `found` (with the file that matched), `missing`
    (with the references and the notices' titles, for a person to compare), `no_reference` or `no_files`. A row is
    checked again only if its references or files changed, or with --force.

    A platform's copy of the notice counts as a match: the procedure published that notice, even with a mistyped
    reference. A `missing` row isn't necessarily the wrong procedure: buyers leave references out of their files.
    """

    requires_project = True

    def syntax(self):
        return "procedures <store> [control_id...] [options]"

    def short_desc(self):
        return "Check that each row's documents are the procedure that its notices describe"

    def long_desc(self):
        return self.__doc__

    def add_options(self, parser):
        super().add_options(parser)
        parser.add_argument("--manifests", default="manifests", help="The directory of the manifests' copies")
        parser.add_argument("--cache", help="nutcracker's cache directory (default: _nutcracker beside the store)")
        parser.add_argument("--no-ocr", action="store_true", help="Don't OCR files whose text layer doesn't match")
        parser.add_argument("--force", action="store_true", help="Check rows whose references and files are unchanged")

    def run(self, args, opts):
        if len(args) < 2 or args[0] != "procedures":  # noqa: PLR2004
            raise UsageError
        store, copy = store_directories(self.settings["FILES_STORE"], opts.manifests, args[1])
        controls = set(args[2:])
        with manifest_lock(store):
            rows = [row for row in read_rows(store, copy) if not controls or row["control_id"] in controls]
        if unknown := controls - {row["control_id"] for row in rows}:
            raise SystemExit(f"Not in the store's manifest: {', '.join(sorted(unknown))}")

        # Beside the store, on the same drive: the caches hold the text of every file converted.
        cache = Path(opts.cache) if opts.cache else store.resolve().parent / "_nutcracker"
        self.plain = Converter(cache_dir=cache, ocr=False)
        self.ocr = None if opts.no_ocr else Converter(cache_dir=cache, ocr_dir=cache / "ocr", ocr=True)
        path = store / "procedure_check.json"
        results = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        try:
            for row in rows:
                references, titles = self.references(store, row)
                files = checked_files(store, row)
                fingerprint = hashlib.sha256(
                    json.dumps([references, [d.get("sha256") for d in files]]).encode()
                ).hexdigest()
                previous = results.get(row["control_id"])
                if previous and previous["fingerprint"] == fingerprint and not opts.force:
                    continue
                results[row["control_id"]] = {
                    **self.check(store, references, files),
                    "references": references,
                    "titles": titles,
                    "checked_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
                    "fingerprint": fingerprint,
                }
                sys.stdout.write(f"{row['control_id']}: {results[row['control_id']]['result']}\n")
        finally:
            temporary = path.with_suffix(".json.tmp")
            temporary.write_text(json.dumps(results, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
            temporary.replace(path)
            copy.mkdir(parents=True, exist_ok=True)
            (copy / path.name).write_bytes(path.read_bytes())

        counts = {}
        for result in results.values():
            counts[result["result"]] = counts.get(result["result"], 0) + 1
        sys.stdout.write(f"{counts}; written to {path} and copied to {copy}\n")
        for control_id, result in sorted(results.items()):
            if result["result"] == "missing":
                sys.stdout.write(f"  missing: {control_id} {result['references']} {result['titles'][:1]}\n")

    def references(self, store, row):
        """Return the row's references and titles, from its notices' data, else from its notice copies' text."""
        references, titles = [], []
        notices = [d for d in row["documents"] if d.get("notice")]
        for d in notices:
            try:
                if d.get("data_path"):
                    found, named = ted_references(store / d["data_path"])
                elif (d.get("path") or "").endswith(".html") and "/notices/" in d["path"]:
                    found, named = bzp_references(store / d["path"])
                else:
                    continue
            except OSError, etree.XMLSyntaxError:
                continue
            references += found
            titles += named
        if not references:
            for d in notices:
                if d.get("path") and (store / d["path"]).is_file():
                    data = self.plain.convert(store / d["path"])
                    text = " ".join(page for item in data["items"] for page in item["pages"][:5])
                    references += NOTICE_REFERENCE_RE.findall(re.sub(r"\s+", " ", text))[:3]
        split = (LOT_SUFFIX_RE.sub("", number) for reference in references for number in reference_numbers(reference))
        references = [
            r for r in dict.fromkeys(r.strip() for r in split) if len(alphanumeric(r)) >= MIN_REFERENCE_LENGTH
        ]
        return references, list(dict.fromkeys(t.strip() for t in titles if t.strip()))

    def check(self, store, references, files):
        """Return whether a file's text contains a reference: with the text layer, then with OCR."""
        if not references:
            return {"result": "no_reference"}
        if not files:
            return {"result": "no_files"}
        wanted = [alphanumeric(reference) for reference in references]
        for converter, ocr in ((self.plain, False), (self.ocr, True)):
            if converter is None:
                continue
            for d in files:
                path = store / d["path"]
                data = converter.convert(path, digests={path: d["sha256"]} if d.get("sha256") else None)
                text = alphanumeric(" ".join(page for item in data["items"] for page in item["pages"]))
                if any(reference in text for reference in wanted):
                    return {"result": "found", "file": d["path"], "role": d.get("role"), "ocr": ocr}
        return {"result": "missing"}
