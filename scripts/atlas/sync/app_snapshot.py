"""The app's smaller copy of the bill snapshot, live/bills-app.json beside live/bills.json.

It carries the same top-level fields and every bill field the app shows. Per bill it leaves out the FTP
provenance (source_path, source_record, source_updated), `caption` when it repeats `title`, and `html`
links from text_versions that are not https. Empty coauthors, sponsors, cosponsors and subjects stay:
for those arrays a missing key means "not reported". The input snapshot is never changed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
from typing import Any

APP_NAME = "bills-app.json"
OMIT_BILL_FIELDS = ("source_path", "source_record", "source_updated")


def app_bill(bill: dict) -> dict:
    """One bill in the app's form; nested values are shared, never changed."""
    small = {key: value for key, value in bill.items() if key not in OMIT_BILL_FIELDS}
    if _caption_repeats_title(small):
        del small["caption"]
    versions = small.get("text_versions")
    if isinstance(versions, list):
        small["text_versions"] = [_app_text_version(version) for version in versions]
    return small


def _caption_repeats_title(bill: dict) -> bool:
    """True when normalizeBill reads the same caption with the key gone (title, not a different description)."""
    if "caption" not in bill or bill["caption"] != bill.get("title"):
        return False
    description = bill.get("description")
    return not description or description == bill["caption"]


def _app_text_version(version: Any) -> Any:
    if not isinstance(version, dict) or "html" not in version:
        return version
    if str(version["html"] or "").strip().lower().startswith("https://"):
        return version
    return {key: value for key, value in version.items() if key != "html"}


def app_snapshot(snapshot: dict) -> dict:
    """A new snapshot object for the app; the input is not mutated."""
    small = dict(snapshot)
    bills = small.get("bills")
    if isinstance(bills, list):
        small["bills"] = [app_bill(bill) if isinstance(bill, dict) else bill for bill in bills]
    return small


def dumps(snapshot: dict) -> str:
    """Compact JSON of the app snapshot."""
    return json.dumps(app_snapshot(snapshot), ensure_ascii=False, separators=(",", ":")) + "\n"


def write_app_snapshot(path: Path, snapshot: dict, reference: Path) -> None:
    """Write the app snapshot atomically, giving it the mode and owner of the published snapshot in reference."""
    data = dumps(snapshot)
    temp = path.with_name(path.name + ".tmp")
    try:
        temp.write_text(data, encoding="utf-8")
        _match_file(temp, reference)
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def _match_file(path: Path, reference: Path) -> None:
    """Give path the permission bits and, where allowed, the owner of reference, so the web server can read it."""
    try:
        info = reference.stat()
    except OSError:
        return
    try:
        os.chmod(path, stat.S_IMODE(info.st_mode))
    except OSError:
        pass
    chown = getattr(os, "chown", None)
    if chown is not None:
        try:
            chown(path, info.st_uid, info.st_gid)
        except (OSError, NotImplementedError):
            pass
