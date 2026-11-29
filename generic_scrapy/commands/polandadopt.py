__review_status__ = "unreviewed"
__generated_by__ = "claude-code/claude-opus-5-5"
__generated_at__ = "2026-11-29"

import json
import sys
import zlib
from pathlib import Path

from scrapy.commands import ScrapyCommand
from scrapy.exceptions import UsageError

from generic_scrapy.poland.common import DOWNLOADS_FALSE_ERROR, manifest_lock
from generic_scrapy.poland.manual import read_rows, save_rows, store_directories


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


class PolandAdopt(ScrapyCommand):
    """
    Replace manually collected rows with a crawl's rows, where the crawl has every manually collected file.

    A crawl keeps a manual row, but records in coverage.json's manual_comparison which files both have (by SHA-256)
    and which only one has; the crawled row is in the store's runs/. Keep the crawled row where it loses nothing: it
    has every manually collected file, with the same role, and no information the manual row records is lost (like
    the reason a key file is missing, when the platform doesn't list it).

    The crawled row is the control's latest in the store's runs/<runs glob>, from a crawl that downloaded files. It's
    adopted only if the row in the store is manual, the crawled row has the same group, and it has every file of the
    manual row, by SHA-256, with the same role (or any, if the manual role is other). A manual file also counts if
    it's a member of a crawled archive (by size and CRC-32), like a platform's zip unpacked by hand, or if its title is
    given with --except, like a hand-made transcript of a page. The manual row's unavailable key files are printed, to
    check that the crawled row records them too.

    Then note the change on the control's tasks in the hand collection CSV, and delete the manually collected copies
    (each identical to a stored file) and the notes and page text, which nothing reads.
    """

    requires_project = True

    def syntax(self):
        return "<store> <runs glob> <control_id>... [--apply]"

    def short_desc(self):
        return "Replace manually collected rows with a crawl's rows, where the crawl has every manually collected file"

    def long_desc(self):
        return self.__doc__

    def add_options(self, parser):
        super().add_options(parser)
        parser.add_argument("--manifests", default="manifests", help="The directory of the manifests' copies")
        parser.add_argument(
            "--except",
            dest="excepted",
            action="append",
            default=[],
            metavar="TITLE",
            help="A manual file's title that the crawled row can lack (repeatable)",
        )
        parser.add_argument("--apply", action="store_true", help="Write the changes (otherwise, a dry run)")

    def run(self, args, opts):
        if len(args) < 3:  # noqa: PLR2004
            raise UsageError
        store_name, runs_glob, controls = args[0], args[1], args[2:]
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
                # A crawl without the CSV's split and kind columns leaves them to the merge, which keeps the row's.
                crawl = {**crawl, "group": crawl["group"] or manual["group"], "kind": crawl["kind"] or manual["kind"]}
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
                # A manual "other" records nothing that the crawl's role could lose.
                if changed := [d["title"] for k, d in hand.items() if d["role"] not in {"other", found[k]["role"]}]:
                    raise SystemExit(f"{control_id}: roles differ for {changed}")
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
            save_rows(store, copy, [by_id[row["control_id"]] for row in rows], adopted=set(controls))
        sys.stdout.write(f"Applied, and copied the manifest and coverage to {copy}\n")
