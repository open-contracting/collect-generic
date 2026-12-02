__review_status__ = "unreviewed"
__generated_by__ = "claude-code/claude-opus-5-5"
__generated_at__ = "2026-11-25"

import sys
from pathlib import Path

from scrapy.commands import ScrapyCommand
from scrapy.exceptions import UsageError

from generic_scrapy.spiders.poland_uzp_wyniki_kontroli import PolandUzpWynikiKontroli, reparse


class PolandUzpReparse(ScrapyCommand):
    requires_project = True

    def syntax(self):
        return "<crawl directory>"

    def short_desc(self):
        return "Parse a poland_uzp_wyniki_kontroli crawl's saved files again, and rewrite its JSON and CSV"

    def add_options(self, parser):
        super().add_options(parser)
        parser.add_argument("--ocr", action="store_true", help="OCR the first pages of results without a header")

    def run(self, args, opts):
        if len(args) != 1:
            raise UsageError
        directory = Path(self.settings["FILES_STORE"], PolandUzpWynikiKontroli.name, args[0])
        if not (directory / "files.json").exists():
            raise UsageError(f"{directory} has no files.json")
        controls = reparse(directory, ocr=opts.ocr)
        sys.stdout.write(f"Wrote {len(controls)} controls to {directory}\n")
