"""The first-pass queue: failures and parking, law context reuse, retries and the quiet rotation."""
from __future__ import annotations

import ftplib
import hashlib
from pathlib import Path
import time
import law_context

from atlas.extraction import classify_bill as classification
from atlas.extraction import extract_bill as detailed
from atlas.review.files import _read_json
from atlas.review.documents import load_markdown_document


DOWNLOAD_ERRORS = (ftplib.Error, OSError, EOFError, ValueError)
# A capacity-rejected bill is set aside until its retry-after (about 300 s in practice) while other bills
# continue. Only back-to-back rejections pause the run, briefly; the last value repeats.
CAPACITY_PAUSE = (0, 30, 60)
OUTAGE_LIMIT = 5  # Consecutive new failures treated as an outage (FTP down, disk full) rather than bad bills.


def record_failure(queue: dict, bill_id: str, stage: str, error: Exception) -> None:
    # Store only the type: messages can carry request or transport details.
    count = queue['failed'].get(bill_id, {}).get('count', 0) + 1
    queue['failed'][bill_id] = {'count': count, 'stage': stage, 'reason': type(error).__name__}
    if stage in PARKED_STAGES:
        queue['failed'][bill_id]['at'] = time.time()


PARKED_STAGES = ('held', 'processing')
PARK_RETRY_S = 6 * 3600


def review_text_hash(bundle) -> str | None:
    if not isinstance(bundle, dict):
        return None
    return (bundle.get("document") or {}).get("text_hash") or (bundle.get("first_pass") or {}).get("text_hash")


def reuse_law_context(document: dict, stored) -> bool:
    """True when `stored` reviewed this same text; its law items (if any) then go back on the document, so the
    rebuilt first-pass request is the one that was answered, whatever the weekly law refresh changed since."""
    if not isinstance(stored, dict) or review_text_hash(stored) != document.get("text_hash"):
        return False
    items = (stored.get("document") or {}).get("law_context")
    if items:
        document["law_context"] = items
    return True


def agency_edition(document: dict, stored, refresh: bool = False) -> int:
    """The agency list edition a visit's first pass sends Luna. A stored review of this same text keeps the edition
    it was made with (1 when it has none: made before editions), so a revisit rebuilds the request that was answered
    and costs nothing, however the list has grown. A new text, or a bill chosen with --refresh-agencies, gets the
    latest edition: the only ways a newly added agency reaches a bill's review (#25)."""
    if not refresh and isinstance(stored, dict) and review_text_hash(stored) == document.get("text_hash"):
        edition = stored.get("agency_edition")
        return edition if isinstance(edition, int) and not isinstance(edition, bool) and edition >= 1 else 1
    return detailed.latest_agency_edition()


def attach_law_context(document: dict, stored, markdown_path: Path, law_dir: Path | None) -> None:
    """--law-context (law_dir set): a first pass of a text not reviewed before gets the current law it changes
    (law_context.py). A text already reviewed keeps exactly what it was sent, law items or none."""
    if reuse_law_context(document, stored) or law_dir is None:
        return
    try:
        items = law_context.build(markdown_path.read_text("utf-8"), law_dir)
    except (OSError, ValueError, KeyError) as error:
        print(document.get("bill_id"), "law context unavailable:", type(error).__name__, error, flush=True)
        return
    if items:
        document["law_context"] = items


def verified_claims(bundle: dict) -> set[str]:
    return {c["claim"] for c in (bundle.get("validation") or {}).get("verified_citations", [])
            if c.get("status") == "resolved"}


def first_pass_retry_reason(bundle) -> str | None:
    """Why a fresh first pass is worth another, changed request: 'incomplete' (the answer was cut off or failed
    validation) or 'summary_unverified' (the page would show no summary). None when nothing is wrong, the call was
    never made, or the review came from a version update or a companion (their requests are built elsewhere)."""
    if not isinstance(bundle, dict) or bundle.get("version_update") or bundle.get("reused_from"):
        return None
    if not isinstance(bundle.get("result"), dict):
        return "incomplete" if (bundle.get("first_pass") or {}).get("errors") else None
    return None if "summary" in verified_claims(bundle) else "summary_unverified"


def review_rank(bundle) -> tuple:
    """Higher is better: a result, then a verified summary, then more verified claims, then fewer errors."""
    if not isinstance(bundle, dict) or not isinstance(bundle.get("result"), dict):
        return (0,)
    verified = verified_claims(bundle)
    return (1, "summary" in verified, len(verified), -len((bundle.get("validation") or {}).get("errors", [])))


def first_pass_attempt(queue: dict, bill_id: str, stored, text_hash: str | None) -> int:
    """The first-pass request a visit builds for this text: the next retry while one is owed
    (queue['first_pass_retry'], bound to the text it was recorded for), else the attempt behind the stored review,
    so a revisit rebuilds the identical request and reads its cached answer."""
    entry = (queue.get("first_pass_retry") or {}).get(bill_id)
    if (isinstance(entry, dict) and text_hash and entry.get("text_hash") == text_hash and entry.get("reason")
            and isinstance(entry.get("tried"), int) and entry["tried"] < classification.MAX_FIRST_PASS_RETRIES):
        return entry["tried"] + 1
    if text_hash and review_text_hash(stored) == text_hash and isinstance(stored.get("first_pass_attempt"), int):
        return stored["first_pass_attempt"]
    return 0


def note_first_pass(queue: dict, bill_id: str, bundle: dict, effective: dict) -> bool:
    """Record what this visit's first pass leaves owed; True while another retry is due. `effective` is the review
    now standing for this text (the new bundle, or an earlier better one kept in its place). The count of tries
    only grows for the same text, so a revisit of a cached answer never resets it."""
    retries = queue.setdefault("first_pass_retry", {})
    text_hash = review_text_hash(bundle)
    if bundle.get("version_update") or bundle.get("reused_from") or not text_hash:
        retries.pop(bill_id, None)
        return False
    entry = retries.get(bill_id)
    tried = bundle.get("first_pass_attempt", 0)
    if isinstance(entry, dict) and entry.get("text_hash") == text_hash and isinstance(entry.get("tried"), int):
        tried = max(tried, entry["tried"])
    reason = first_pass_retry_reason(effective)
    if reason is None:
        retries.pop(bill_id, None)
        return False
    retries[bill_id] = {"text_hash": text_hash, "tried": tried, "reason": reason}
    return tried < classification.MAX_FIRST_PASS_RETRIES


def queue_candidates(ids: list[str], queue: dict, limit: int | None = None, first_pass_first: bool = False,
                     now: float | None = None) -> list[str]:
    failed = queue.get('failed', {})
    # Bills failed on a held call or a bill-specific error (e.g. a provider rejection) are parked: left out for
    # PARK_RETRY_S after each failure, then visited after every other bill. A revisit never resends a held call (the
    # cache refuses it); it lets a released call or a fixed error bring the bill back, at most every six hours.
    now = time.time() if now is None else now
    parked_all = {x for x in ids if (failed.get(x) or {}).get('stage') in PARKED_STAGES}
    at = lambda x: failed[x].get('at') if isinstance(failed[x].get('at'), (int, float)) else 0
    parked = [x for x in ids if x in parked_all and now - at(x) >= PARK_RETRY_S]
    ids = [x for x in ids if x not in parked_all or x in parked]
    if first_pass_first:
        # Every unseen bill's first pass comes before any follow-up questions (the retry list).
        unseen = [x for x in ids if x not in queue['seen'] and x not in failed]
        known = [x for x in ids if x in queue['seen'] and x not in failed]
        offset = queue['cursor'] % max(1, len(known))
        retries = [x for x in queue.get('retry', []) if x in ids and x not in parked]
        failing = [x for x in ids if x in failed and x not in parked]
        return list(dict.fromkeys(unseen + retries + failing + known[offset:] + known[:offset] + parked))[:limit]
    unseen = [x for x in ids if x not in queue['seen'] and x not in failed]
    known = [x for x in ids if x in queue['seen'] and x not in failed]
    # Failed bills (e.g. PDF not posted yet) follow new work so they cannot block it.
    failing = [x for x in ids if x in failed and x not in parked]
    offset = queue['cursor'] % max(1, len(known))
    # Bound retry priority so unavailable work cannot starve newly filed bills.
    retries = [x for x in queue.get('retry', []) if x in ids and x not in parked][:3 if limit is None else min(3, limit)]
    return list(dict.fromkeys(retries + unseen + failing + known[offset:] + known[:offset] + parked))[:limit]


QUIET_ROTATION = 6  # runs to revisit every quiet bill once (hourly runs: about every 6 hours)


def quiet_group(bill_id: str) -> int:
    """The bill's fixed turn in the quiet rotation."""
    return hashlib.sha256(bill_id.encode("utf-8")).digest()[0] % QUIET_ROTATION


def quiet_bills(args, queue: dict, candidates: list[str], plans: dict, text_dir: Path, registry_for,
                key_of, refresh: frozenset = frozenset()) -> set[str]:
    """Seen bills whose visit would only re-read their own cached answers: the same version and text as reviewed,
    no fiscal check due, the first-pass request the current code builds already answered and stored, the current
    validator, and not waiting in the retry, failed or text-blocked lists. Anything unreadable is not quiet.
    `registry_for(edition)` gives the agency list of an edition; `refresh` holds bills chosen for the latest one."""
    retry, failed = set(queue.get("retry", [])), set(queue.get("failed", {}))
    blocked = set(queue.get("text_blocked") or [])
    out = set()
    for bill_id in candidates:
        plan = plans.get(bill_id)
        if (bill_id not in queue["seen"] or bill_id in retry or bill_id in failed or bill_id in blocked
                or bill_id in refresh or not plan or plan["review"] != "revisit" or plan["fiscal_due"]):
            continue
        stored = _read_json(args.cache_dir / "reviews" / (bill_id + ".json"))
        if not isinstance(stored, dict) or not isinstance(stored.get("result"), dict):
            continue
        try:
            document = load_markdown_document(bill_id, text_dir, plan["code"])
            if document.get("text_sha256") != (stored.get("document") or {}).get("text_sha256"):
                continue
            key = stored.get("first_pass_request_key")
            attempt = first_pass_attempt(queue, bill_id, stored, document.get("text_hash"))
            reuse_law_context(document, stored)
            registry = registry_for(agency_edition(document, stored))
            if (not stored.get("version_update")
                    and key != key_of(classification.build_request(document, registry, attempt))):
                continue
        except Exception:  # noqa: BLE001 - no readable text or request: visit it, as before
            continue
        if ((stored.get("validation") or {}).get("validator_revision") != classification.VALIDATOR_REVISION
                or not answered(args.cache_dir, key)):
            continue
        out.add(bill_id)
    return out


def answered(cache_dir: Path, key: str | None) -> bool:
    """The response cache holds a returned answer for this request: sending it again costs nothing."""
    entry = _read_json(cache_dir / "responses" / (key + ".json")) if isinstance(key, str) and key else None
    return isinstance(entry, dict) and entry.get("state") == "returned"
