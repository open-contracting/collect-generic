__review_status__ = "unreviewed"
__generated_by__ = "claude-code/claude-opus-5-5"
__generated_at__ = "2026-11-29"

import collections
import json
import shutil
from pathlib import Path

from generic_scrapy.poland.common import require_store, write_manifest
from generic_scrapy.spiders.poland import GROUP_ORDER, date_discrepancies

COPIED_FILES = ("manifest.json", "coverage.json")


def store_directories(files_store, manifests, name):
    """Return a store's directory and the directory of collect-generic's copy of its manifest."""
    return require_store(Path(files_store, name)), Path(manifests, name)


def read_rows(store, copy):
    """Return the store's rows, after checking that collect-generic's copy of its manifest is the same."""
    manifest, copied = store / "manifest.json", copy / "manifest.json"
    if not copied.is_file() or manifest.read_bytes() != copied.read_bytes():
        raise SystemExit(f"{copied} differs from {manifest}: copy the store's manifest, or find out why")
    with manifest.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def save_rows(store, copy, rows, adopted=()):
    """Write the rows and the coverage report, as the spider does, and copy both to collect-generic's copy."""
    rows = sorted(rows, key=lambda row: (GROUP_ORDER.get(row["group"], len(GROUP_ORDER)), row["control_id"]))
    write_manifest(store, rows)
    path = store / "coverage.json"
    coverage = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    counts = collections.defaultdict(collections.Counter)
    for row in rows:
        counts[row["group"]][row["status"]] += 1
    for control in coverage.get("skipped", []):
        counts[control["group"]]["skipped"] += 1
    coverage.update(
        {
            "by_group": {group: dict(counter) for group, counter in counts.items()},
            "by_source": dict(collections.Counter(row["source"] for row in rows).most_common()),
            "not_found": [
                {key: row[key] for key in ("control_id", "group", "notice_ids", "source", "procedure_url", "reason")}
                for row in rows
                if row["status"] != "complete"
            ],
            "manual_comparison": [c for c in coverage.get("manual_comparison", []) if c["control_id"] not in adopted],
            "date_discrepancies": {row["control_id"]: found for row in rows if (found := date_discrepancies(row))},
            "pending_downloads": {
                row["control_id"]: n
                for row in rows
                if (n := sum(bool(d.get("download_pending")) for d in row["documents"]))
            },
        }
    )
    path.write_text(json.dumps(coverage, ensure_ascii=False, indent=2), encoding="utf-8")
    for name in COPIED_FILES:
        shutil.copyfile(store / name, copy / name)
