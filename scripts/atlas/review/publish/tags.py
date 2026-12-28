"""The public tags file and its shards: one entry per reviewed bill."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path
import re

from atlas.extraction import classify_bill as classification
from atlas.llm.extraction_cache import atomic_json
from atlas.review.files import RUN_TROUBLE, _read_json
from atlas.review.publish.agencies import agency_id_for, public_agencies
from atlas.review import related_entities
from atlas.review import topic_suggestions


TAG_FIELDS = {"policy_tags": ("tag", "explanation"), "locations": ("name", "kind", "explanation"),
              "affected_groups": ("group", "explanation"), "major_effects": ("effect", "label", "explanation")}


def review_time(cache_dir: Path, bundle, path: Path) -> str:
    """When Luna last answered for this review (UTC, ...Z): the newest provider reply among its first-pass request and
    its follow-up answers, from the response cache, which records `returned_at` only for a real reply. Every run
    rewrites a known bill's review file on a free cache-hit revisit, so the file's time says when it was last
    visited, not reviewed; it is only the fallback when no reply time is readable."""
    keys = []
    if isinstance(bundle, dict):
        keys.append(bundle.get("first_pass_request_key"))
        keys += [r.get("request_key") for r in bundle.get("resolutions") or [] if isinstance(r, dict)]
    times = []
    for key in keys:
        if not isinstance(key, str) or not re.fullmatch(r"[0-9A-Za-z_-]{8,128}", key):
            continue
        entry = _read_json(cache_dir / "responses" / (key + ".json"))
        if isinstance(entry, dict) and entry.get("state") == "returned" and isinstance(entry.get("returned_at"), (int, float)):
            times.append(entry["returned_at"])
    when = max(times) if times else path.stat().st_mtime
    return dt.datetime.fromtimestamp(when, dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def has_changes(bundle) -> bool:
    """Whether publish_changes writes luna/changes/<BILL>.json for this review: a version-update review with a changes
    list. The tags entry carries the same answer (`changes: true`), so the bill page asks for that file only then."""
    return (isinstance(bundle, dict) and isinstance(bundle.get("version_update"), dict)
            and isinstance(bundle.get("changes"), list))


def public_entry(bundle: dict, reviewed_at: str, scope: dict | None = None,
                 names: dict[str, str] | None = None, entities: list[dict] | None = None) -> dict | None:
    """Verified claims only; a field whose every claim failed verification is omitted (caption fallback).
    `scope`: the second pass's verified all-agencies marker for this review, or None (field omitted).
    `names`: registry id -> name, enabling the generic-name mapping (public_agencies).
    `entities`: verified bodies from the related-entities pass; those matching a listed agency not already
    published are added (names that match nothing stay private)."""
    result = bundle.get("result")
    if not isinstance(result, dict):
        return None
    verified = {c["claim"] for c in bundle.get("validation", {}).get("verified_citations", [])
                if c.get("status") == "resolved"}
    entry, omitted = {"reviewed_at": reviewed_at, "status": bundle.get("status"),
                      "text_version": bundle.get("document", {}).get("version")}, 0
    if "summary" in verified:
        entry["summary"] = result["summary"]["text"]
    for field, keys in {**TAG_FIELDS, "agencies": None}.items():
        items = result.get(field) or []
        kept = [item for i, item in enumerate(items) if f"{field}:{i}" in verified]
        omitted += len(items) - len(kept)
        if kept or not items:
            entry[field] = (public_agencies(kept, bundle.get("document") or {}, names) if field == "agencies"
                            else [{k: item.get(k) for k in keys} for item in kept])
    # The all-agencies marker comes only from the second pass (topic_suggestions.scope_entry); the first pass's own
    # marker is not published (audit 2026-11-11: about half were wrong).
    if entities and names:
        listed = entry.get("agencies") or []
        have, added = {a["id"] for a in listed}, []
        for found in entities:
            agency_id = agency_id_for({"name": found["name"], "registry_id": None}, bundle.get("document") or {}, names)
            if agency_id and agency_id != "all-state-agencies" and agency_id not in have:
                have.add(agency_id)
                added.append({"id": agency_id, "name": names[agency_id], "impact": found["impact"],
                              "explanation": found["explanation"]})
        if added:
            entry["agencies"] = listed + added
    if scope is not None:
        entry["all_state_agencies"] = {"applies": scope["applies"], "explanation": scope["explanation"]}
    entry["unverified_omitted"] = omitted
    if has_changes(bundle):
        entry["changes"] = True
    return entry


def served_text_dir(publish_tags: Path) -> Path:
    """The bill text the site serves (live/text, beside live/luna); what published reviews must match."""
    return publish_tags.parent.parent / "text"


def served_markdown(bill_id: str, bundle: dict, served: Path) -> str | None:
    """The served Markdown, only for a review read from Markdown whose exact text is a version the site serves
    now: the review's hash, the served index entry and the served file's bytes must all agree. Else None."""
    document = bundle.get("document") if isinstance(bundle, dict) else None
    if not isinstance(document, dict) or document.get("input_format") != "markdown":
        return None
    version = document.get("version")
    code = "I" if version == "introduced" else version
    if (not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9]{1,8}", code)
            or not re.fullmatch(r"[A-Z]{2,4}\d{1,5}", bill_id) or not document.get("text_sha256")):
        return None
    try:
        index = json.loads((served / bill_id / "index.json").read_text("utf-8"))
        entry = next(v for v in index["versions"] if isinstance(v, dict) and v.get("code") == code)
        data = (served / bill_id / (code + ".md")).read_bytes()
        if not entry.get("sha256") == document["text_sha256"] == hashlib.sha256(data).hexdigest():
            return None
        return data.decode("utf-8")
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return None


def live_reviews(cache_dir: Path, served: Path) -> tuple[dict[str, str], list[str]]:
    """({bill: the verified served Markdown} for reviews matching it, reviewed bills withheld because they do not).
    Publishers use these bytes, so a file swapped mid-publish cannot make outputs disagree."""
    live, withheld = {}, []
    for path in sorted((cache_dir / "reviews").glob("*.json")):
        try:
            bundle = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(bundle, dict) or not isinstance(bundle.get("result"), dict):
            continue
        markdown = served_markdown(path.stem, bundle, served) if bundle.get("bill_id") == path.stem else None
        if markdown is None:
            withheld.append(path.stem)
        else:
            live[path.stem] = markdown
    return live, withheld


def publish_tags(cache_dir: Path, out: Path, registry: list[dict], live: set[str] | None = None) -> int:
    """`live`: when given, only these bills are published (see live_reviews)."""
    bills = {}
    for path in sorted((cache_dir / "reviews").glob("*.json")):
        if live is not None and path.stem not in live:
            continue
        try:
            bundle = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        stamp = review_time(cache_dir, bundle, path)
        scope = (topic_suggestions.read_scope(cache_dir, path.stem, bundle)
                 if isinstance(bundle, dict) and bundle.get("bill_id") == path.stem else None)
        entities = (related_entities.verified_entities(cache_dir, path.stem, bundle)
                    if isinstance(bundle, dict) and bundle.get("bill_id") == path.stem else None)
        entry = public_entry(bundle, stamp.replace("+00:00", "Z"), scope, {a["id"]: a["name"] for a in registry},
                             entities)
        if entry and bundle.get("bill_id") == path.stem:
            bills[path.stem] = entry
    previous = _read_json(out)
    payload = {"format": "texas-bill-luna-tags-v1", "model": classification.MODEL,
               "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
               "agencies": {a["id"]: a["name"] for a in registry}, "bills": bills}
    if same_but_stamp(previous, payload):
        # Unchanged: keep the file, its time and its ETag, so every visitor's cached copy stays valid.
        publish_shards(out, "tags", previous, TAG_SHARDS)
        return len(bills)
    atomic_json(out, payload, mode=0o644)  # Served publicly; the worker's UMask=0077 would otherwise hide it.
    publish_shards(out, "tags", payload, TAG_SHARDS)
    try:
        import luna_updates
        luna_updates.record(out, previous, payload, payload["generated_at"])
    except Exception as error:  # noqa: BLE001 - the change log is a view; the tags are already published
        print("Change log not updated:", type(error).__name__, flush=True)
    return len(bills)


TAG_SHARDS = 32  # ~27 KB gzipped each at 1,500 bills; an hourly change of a few bills refetches a few shards


def publish_shards(out: Path, name: str, payload, shards: int) -> None:
    """The site's sharded copy of a published map (see luna_shards). A failure leaves the single file, which the
    site falls back to, so it is reported and never fails the publish."""
    import luna_shards
    try:
        luna_shards.publish(out.parent, name, payload, shards)
    except Exception as error:  # noqa: BLE001
        RUN_TROUBLE.set()
        print("Sharded %s not updated; the site reads the single file:" % name, type(error).__name__, flush=True)
        try:
            luna_shards.withdraw(out.parent, name)  # stale shards must not outrank the newer single file
        except OSError as gone:
            print("Sharded %s index not removed:" % name, type(gone).__name__, flush=True)


def same_but_stamp(previous, payload: dict, stamp: str = "generated_at") -> bool:
    """True when a published file already says exactly this, apart from its time stamp."""
    return (isinstance(previous, dict)
            and {k: v for k, v in previous.items() if k != stamp} == {k: v for k, v in payload.items() if k != stamp})
