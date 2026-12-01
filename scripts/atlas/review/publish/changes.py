"""The version-change and fiscal publications."""
from __future__ import annotations

import json
import os
from pathlib import Path

from atlas.review.publish.tags import review_time


def _publish_dir(out_dir: Path, payloads: dict[str, dict]) -> int:
    """Write `<bill>.json` for each payload and remove files for bills no longer present (stale bindings).
    Public directory and files are made world-readable: the worker's UMask=0077 would otherwise hide them."""
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, 0o755)
    for bill_id, entry in payloads.items():
        payload = (json.dumps(entry, sort_keys=False, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        target = out_dir / (bill_id + ".json")
        if not (target.is_file() and target.read_bytes() == payload):
            temporary = target.with_name(target.name + ".tmp")
            temporary.write_bytes(payload)
            os.chmod(temporary, 0o644)
            os.replace(temporary, target)
    for stale in out_dir.glob("*.json"):
        if stale.stem not in payloads:
            stale.unlink(missing_ok=True)
    return len(payloads)


def _current_reviews(cache_dir: Path, live: set[str] | None = None):
    for path in sorted((cache_dir / "reviews").glob("*.json")):
        if live is not None and path.stem not in live:
            continue
        try:
            bundle = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(bundle, dict) and bundle.get("bill_id") == path.stem and isinstance(bundle.get("result"), dict):
            yield path.stem, bundle, review_time(cache_dir, bundle, path)


def publish_changes(cache_dir: Path, out_dir: Path, live: set[str] | None = None) -> int:
    """Stage 2: verified changes of each current version-update review, bound to its version and text."""
    payloads = {}
    for bill_id, bundle, stamp in _current_reviews(cache_dir, live):
        update, document = bundle.get("version_update"), bundle.get("document") or {}
        if not isinstance(update, dict) or not isinstance(bundle.get("changes"), list):
            continue
        payloads[bill_id] = {
            "format": "texas-bill-luna-changes-v1", "bill_id": bill_id, "from_version": update.get("from_code"),
            "to_version": "I" if document.get("version") == "introduced" else document.get("version"),
            "text_sha256": document.get("text_sha256"), "reviewed_at": stamp,
            "changes": [{"kind": c.get("kind"), "label": c.get("label"), "explanation": c.get("explanation"),
                         "quotes": [e.get("quote") for e in c.get("evidence", []) if e.get("quote")]}
                        for c in bundle["changes"] if isinstance(c, dict) and c.get("verified")]}
    return _publish_dir(out_dir, payloads)


def publish_fiscal(cache_dir: Path, out_dir: Path, live: set[str] | None = None) -> int:
    """Stage 4: verified fiscal-note comparisons whose binding still matches the bill's current review."""
    from atlas.review import stages as review_stages
    payloads = {}
    for bill_id, bundle, _ in _current_reviews(cache_dir, live):
        path = cache_dir / "fiscal" / (bill_id + ".json")
        try:
            record = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        binding = record.get("binding") or {}
        if (binding.get("review_key") != bundle.get("first_pass_request_key")
                or binding.get("text_sha256") != (bundle.get("document") or {}).get("text_sha256")):
            continue  # made for an earlier review or text: stale, so not published
        entry = review_stages.public_fiscal(record)
        if entry is not None:
            payloads[bill_id] = entry
    return _publish_dir(out_dir, payloads)
