"""Reusing reviews across texts: companion bills with the same body, and equivalent new versions."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import re

from atlas.extraction import classify_bill as classification
from atlas.llm.extraction_cache import atomic_json, canonical_hash
from atlas.review.files import _read_json, utc_stamp
from atlas.review.documents import load_markdown_document
from atlas.review import related_entities
from atlas.review import audit as review_audit
from atlas.review import stages as review_stages


def own_number_pattern(bill_id: str) -> re.Pattern | None:
    """The bill's own number as printed in its text: 'H.B. No. 111', PDF 'H.B.ANo.A111', 'H.J.R. No. 5'."""
    match = re.fullmatch(r"([HS])(J|C)?(B|R)(\d{1,5})", bill_id)
    if not match:
        return None
    chamber, kind, last, number = match.groups()
    letters = [chamber] + ([kind] if kind else []) + [last]
    dotted = r"\s*".join(re.escape(letter) + r"\s*\." for letter in letters)
    return re.compile(dotted + r"\s*A?\s*No\s*\.\s*A?\s*0*" + number + r"(?!\d)")


def body_hash(document: dict, bill_id: str) -> str | None:
    """Hash of the text after the bill's first mention of its own number, with that number masked.

    Identical companions differ only in the author line before it and in their own numbers (checked on four
    cached House/Senate pairs). Other bill numbers in the text stay, so bills citing different acts differ.
    """
    pattern = own_number_pattern(bill_id)
    pages = document.get("pages")
    if pattern is None or not isinstance(pages, list):
        return None
    text = pattern.sub("#OWN#", " ".join(pages))
    first = text.find("#OWN#")
    body = " ".join(text[first:].split()) if first >= 0 else ""
    if len(body) < 200:
        return None
    return canonical_hash({"input_format": document.get("input_format", "pdf"), "body": body})


def reuse_companion_review(bill_id: str, document: dict, companions: list, cache_dir: Path,
                           registry: list[dict]) -> dict | None:
    """A first-hand review of an identical companion, re-validated against this bill's own text; else None.

    Never raises: any doubt (no match, unreadable donor, different verified claims) means a normal review.
    """
    mine = body_hash(document, bill_id)
    if mine is None:
        return None
    own = cache_dir / "reviews" / (bill_id + ".json")
    try:
        if own.exists() and not json.loads(own.read_text("utf-8")).get("reused_from"):
            return None  # Keep a review made from this bill's own text.
    except (OSError, ValueError):
        return None
    for companion in companions or []:
        donor_id = companion.get("id") if isinstance(companion, dict) else None
        if not donor_id or not str(companion.get("relation", "")).lower().startswith("identical"):
            continue
        try:
            donor = json.loads((cache_dir / "reviews" / (donor_id + ".json")).read_text("utf-8"))
            if (donor.get("bill_id") != donor_id or donor.get("reused_from") or not isinstance(donor.get("result"), dict)
                    or body_hash(donor.get("document") or {}, donor_id) != mine):
                continue
            sources = [s for r in donor.get("resolutions", []) if r["result"]["status"] == "resolved"
                       for s in r.get("sources", [])]
            law = (donor.get("document") or {}).get("law_context")
            # The same text changes the same law: the donor's law citations verify against what it was sent.
            reused_document = {**document, "law_context": law} if law else document
            # The contract the donor's review answered, so a later policy area change does not void it.
            sent = _read_json(cache_dir / "requests" / (donor["first_pass_request_key"] + ".json"))
            schema = (review_stages.first_pass_schema(sent) if isinstance(sent, dict)
                      else classification.build_request(document, registry)["text"]["format"]["schema"])
            result = copy.deepcopy(donor["result"])
            if result.get("bill_id") != donor_id:
                continue
            result["bill_id"] = bill_id  # The only bill-specific output field; the text is the same.
            validation = classification.validate_result(result, reused_document, registry, schema,
                                                        donor["first_pass_request_key"], sources=sources)
        except Exception:
            continue
        verified = lambda v: {c["claim"] for c in v.get("verified_citations", []) if c.get("status") == "resolved"}
        if verified(validation) != verified(donor.get("validation") or {}) \
                or len(validation["errors"]) > len((donor.get("validation") or {}).get("errors", [])):
            continue
        return {"format": "texas-bill-review-v1", "bill_id": bill_id, "document": reused_document, "result": result,
                "validation": validation, "questions": donor.get("questions", []),
                "resolutions": donor.get("resolutions", []), "pending_questions": donor.get("pending_questions", []),
                "first_pass_request_key": donor["first_pass_request_key"], "status": donor.get("status"),
                "agency_edition": donor.get("agency_edition", 1),
                "publishable": False, "stop_run": None, "retry_after": 0, "reused_from": donor_id}
    return None


def rebind_dependent_records(cache_dir: Path, bill_id: str, bundle: dict, from_sha: str | None, to_sha: str) -> None:
    """Move the audit record, fiscal check and related-entities record made for this exact review from its old text
    hash to the new one. Only records bound to this review (review hash / first-pass key) or, for entities (which read
    only the text), to from_sha move."""
    entities_path = cache_dir / "entities" / (bill_id + ".json")
    record = _read_json(entities_path)
    if (isinstance(record, dict) and record.get("format") == related_entities.RECORD_FORMAT
            and record.get("text_sha256") == from_sha and from_sha):
        record["text_sha256"] = to_sha
        atomic_json(entities_path, record)
    audit_path = cache_dir / "audit" / (bill_id + ".json")
    record = _read_json(audit_path)
    if (isinstance(record, dict) and record.get("text_sha256") == from_sha
            and record.get("review_hash") == review_audit.review_hash(bundle)):
        record["text_sha256"] = to_sha
        atomic_json(audit_path, record)
    fiscal_path = cache_dir / "fiscal" / (bill_id + ".json")
    record = _read_json(fiscal_path)
    binding = record.get("binding") if isinstance(record, dict) else None
    if (isinstance(binding, dict) and binding.get("text_sha256") == from_sha
            and binding.get("review_key") == bundle.get("first_pass_request_key")):
        binding["text_sha256"] = to_sha
        report_binding = (record.get("report") or {}).get("binding")
        if isinstance(report_binding, dict) and report_binding.get("text_sha256") == from_sha:
            report_binding["text_sha256"] = to_sha
        atomic_json(fiscal_path, record)


def rebind_equivalent_reviews(cache_dir: Path, text_dir: Path) -> tuple[list[str], list[str]]:
    """Re-attach reviews whose served text changed bytes but not content (e.g. a converter re-render).

    Equivalent means the rebuilt document's text_hash and spans equal the stored ones: exactly what Luna was sent,
    so re-reviewing would be an identical request (a free cache hit). The review keeps its content and file time;
    the new hash and the evidence are recorded. Returns (rebound bills, bills whose content really changed)."""
    rebound, changed = [], []
    for path in sorted((cache_dir / "reviews").glob("*.json")):
        bill_id = path.stem
        try:
            bundle = json.loads(path.read_text("utf-8"))
            document = bundle["document"]
            if (bundle.get("bill_id") != bill_id or not isinstance(bundle.get("result"), dict)
                    or document.get("input_format") != "markdown"):
                continue
            code = review_stages.version_code(document)
            index = json.loads((text_dir / bill_id / "index.json").read_text("utf-8"))
            entry = next((v for v in index["versions"] if isinstance(v, dict) and v.get("code") == code), None)
            if entry is None or entry.get("sha256") == document.get("text_sha256"):
                continue
            served = load_markdown_document(bill_id, text_dir, code)  # verifies the file against its index
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue  # unreadable now; the publish check withholds it
        if served["text_hash"] != document.get("text_hash") or served["spans"] != document.get("spans"):
            changed.append(bill_id)
            continue
        from_sha, to_sha = document.get("text_sha256"), served["text_sha256"]
        # Records bound to this review's text move with it. They are written before the review so that a crash
        # in between leaves the review unrebound and the next run finishes the job.
        rebind_dependent_records(cache_dir, bill_id, bundle, from_sha, to_sha)
        stat = path.stat()
        bundle.setdefault("text_rebindings", []).append({
            "at": utc_stamp(), "version": code, "from_sha256": from_sha,
            "to_sha256": to_sha, "text_hash": served["text_hash"]})
        document["text_sha256"] = to_sha
        atomic_json(path, bundle)
        os.utime(path, (stat.st_atime, stat.st_mtime))  # reviewed_at stays the review's own time
        rebound.append(bill_id)
    return rebound, changed
