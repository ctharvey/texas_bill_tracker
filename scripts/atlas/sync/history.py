"""Per-bill action histories kept beside the snapshot."""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
import sys

from atlas.sync.texts import BILL_DIR_RE
from atlas.sync import files as _files


HISTORY_FORMAT = "texas-bill-history-v1"


def pop_history(bills: list[dict]) -> dict[str, dict]:
    """Remove events/documents from each record in place; return {bill id: {events, documents, source_updated}}."""
    histories = {}
    for bill in bills:
        events, documents = bill.pop("events", None), bill.pop("documents", None)
        if events or documents:
            histories[str(bill.get("id", ""))] = {
                "events": events or [], "documents": documents or [], "source_updated": bill.get("source_updated")}
    return histories


def sync_history(histories: dict[str, dict], history_dir: Path) -> dict:
    """Write history_dir/<BILL>/history.json atomically, only when its canonical JSON changed."""
    counts = {"bills": 0, "written": 0, "unchanged": 0, "failed": 0}
    for bill_id, info in histories.items():
        if not BILL_DIR_RE.match(bill_id):
            continue
        counts["bills"] += 1
        payload = {"format": HISTORY_FORMAT, "bill": bill_id, "source_updated": info.get("source_updated"),
                   "events": info.get("events", []), "documents": info.get("documents", [])}
        data = (json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
        path = history_dir / bill_id / "history.json"
        try:
            if path.is_file() and path.read_bytes() == data:
                counts["unchanged"] += 1
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            _files._atomic_write(path, data)
            counts["written"] += 1
        except OSError as exc:
            counts["failed"] += 1
            print(f"history {bill_id}: {exc}", file=sys.stderr)
    return counts
