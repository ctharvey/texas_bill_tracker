"""Highlights: each verified quote located in the bill's text."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re

from atlas.extraction import extract_bill as detailed
from atlas.common import plain_paragraphs
from atlas.review.publish.agencies import agency_id_for
from atlas.review.publish.tags import review_time
from atlas.review import topic_suggestions


def _alnum_stream(text: str) -> list[tuple[str, int]]:
    return [(x, i) for i, ch in enumerate(text) for x in ch.lower() if x.isalnum()]


_PDF_ARTIFACT = re.compile(r'(?<=[A-Za-z0-9.):])A{1,2}(?=[A-Z0-9(\["])')


def locate_quote(quote: str, paragraphs: list[str]) -> list[dict] | None:
    """Exact-once match of the quote's alnum stream in the paragraphs' stream, as per-paragraph ranges."""
    stream = [(x, p, i) for p, text in enumerate(paragraphs) for x, i in _alnum_stream(text)]
    haystack = "".join(x for x, _, _ in stream)
    for candidate in (quote, _PDF_ARTIFACT.sub("", quote)):
        needle = "".join(x for x, _ in _alnum_stream(candidate))
        if not needle:
            return None
        first = haystack.find(needle)
        if first < 0:
            continue  # Strategy 2 runs only when strategy 1 finds nothing.
        if haystack.find(needle, first + 1) >= 0:
            return None
        spans: dict[int, list[int]] = {}
        for _, p, i in stream[first:first + len(needle)]:
            low_high = spans.setdefault(p, [i, i])
            low_high[1] = i
        return [{"p": p, "start": lo, "end": hi + 1} for p, (lo, hi) in sorted(spans.items())]
    return None


KEY_EFFECTS = {"penalties", "funding", "tax_change", "program_creation", "authority_change", "rulemaking",
               "eligibility_change"}
HIGHLIGHT_KINDS = {"agencies": "agency", "major_effects": "effect", "policy_tags": "topic",
                   "affected_groups": "group", "locations": "location"}


def highlight_entry(bundle: dict, reviewed_at: str, markdown: str, version_code: str,
                    scope: dict | None = None, names: dict[str, str] | None = None) -> dict:
    result = bundle.get("result") or {}
    document = bundle.get("document") or {}
    paragraphs = plain_paragraphs(markdown)
    citations: dict[str, list[dict]] = {}
    for c in bundle.get("validation", {}).get("verified_citations", []):
        if c.get("status") == "resolved":
            citations.setdefault(c["claim"], []).append(c)
    candidates = []  # (id, claim fields)
    if result.get("summary"):
        candidates.append(("summary", {"kind": "summary", "label": "Summary", "explanation": result["summary"].get("text"),
                                       "agency_id": None, "impact": None, "effect": None, "key_point": False}))
    scope_claim = None  # the second pass's marker, located by its verified quotes (first-pass marker not used)
    if scope and scope.get("applies"):
        scope_claim = {"kind": "scope", "label": "All state agencies", "explanation": scope.get("explanation"),
                       "agency_id": None, "impact": None, "effect": None, "key_point": True}
    for field in ("policy_tags", "locations", "affected_groups", "major_effects", "agencies"):
        for i, item in enumerate(result.get(field) or []):
            claim = {"kind": HIGHLIGHT_KINDS[field], "explanation": item.get("explanation"), "agency_id": None,
                     "impact": None, "effect": None, "key_point": False}
            if field == "agencies":
                mapped = agency_id_for(item, document, names)
                claim.update(label=names[mapped] if mapped else item.get("name"),
                             agency_id=mapped or item.get("registry_id"), impact=item.get("impact"),
                             key_point=item.get("impact") == "direct")
            elif field == "major_effects":
                claim.update(label=item.get("label"), effect=item.get("effect"),
                             key_point=item.get("effect") in KEY_EFFECTS)
            else:
                claim["label"] = item.get({"policy_tags": "tag", "locations": "name", "affected_groups": "group"}[field])
            candidates.append((f"{field}:{i}", claim))
    claims, unlocated = [], []
    for claim_id, fields in candidates:
        if claim_id not in citations:
            continue
        ranges = []
        for c in citations[claim_id]:
            if c.get("source_type") != "bill":
                continue
            document = bundle.get("document") or {}
            if (document.get("input_format") == "markdown" and c.get("parts")
                    and document.get("text_sha256") == hashlib.sha256(markdown.encode("utf-8")).hexdigest()):
                # Markdown reviews cite plain coordinates directly: page = paragraph index + 1.
                found = [{"p": part["page"] - 1, "start": part["start"], "end": part["end"]} for part in c["parts"]]
            else:
                found = locate_quote(c.get("quote") or "", paragraphs)
            for r in found or []:
                if r not in ranges:
                    ranges.append(r)
        if ranges:
            claims.append({"id": claim_id, **fields, "ranges": sorted(ranges, key=lambda r: (r["p"], r["start"]))})
        else:
            unlocated.append(claim_id)
    if scope_claim is not None:
        ranges = []
        for quote in scope.get("quotes") or []:
            for r in locate_quote(quote, paragraphs) or []:
                if r not in ranges:
                    ranges.append(r)
        if ranges:  # listed after the summary, where the first pass's marker used to sit
            at = 1 if claims and claims[0]["id"] == "summary" else 0
            claims.insert(at, {"id": "all_state_agencies_scope", **scope_claim,
                               "ranges": sorted(ranges, key=lambda r: (r["p"], r["start"]))})
        else:
            unlocated.append("all_state_agencies_scope")
    return {"format": "texas-bill-luna-highlights-v1", "bill_id": bundle.get("bill_id"), "text_version": version_code,
            "text_sha256": hashlib.sha256(markdown.encode("utf-8")).hexdigest(), "reviewed_at": reviewed_at,
            "claims": claims, "unlocated": unlocated}


def publish_highlights(cache_dir: Path, text_dir: Path, out_dir: Path, live: dict[str, str] | None = None) -> int:
    """`live` (from live_reviews): when given, only these bills are published, from the Markdown verified there,
    and any other bill's highlight file is removed."""
    done, names = 0, {a["id"]: a["name"] for a in detailed.load_publish_registry()}
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, 0o755)  # Served publicly; the worker's UMask=0077 would otherwise create it 0700.
    if live is not None:
        for stale in out_dir.glob("*.json"):
            if stale.stem not in live:
                stale.unlink(missing_ok=True)
    for path in sorted((cache_dir / "reviews").glob("*.json")):
        if live is not None and path.stem not in live:
            continue
        try:
            bundle = json.loads(path.read_text("utf-8"))
            if (not isinstance(bundle, dict) or not isinstance(bundle.get("result"), dict)
                    or bundle.get("bill_id") != path.stem):
                continue
            version = (bundle.get("document") or {}).get("version")
            code = "I" if version == "introduced" else version
            if bundle.get("document", {}).get("input_format") != "markdown" and code != "I":
                continue  # PDF reviews exist only for the introduced text
            if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9]{1,8}", code):
                continue
            if live is not None:
                markdown = live[path.stem]
            else:
                source = text_dir / path.stem / (code + ".md")
                if not source.is_file():
                    continue
                markdown = source.read_text("utf-8")
            stamp = review_time(cache_dir, bundle, path)
            entry = highlight_entry(bundle, stamp, markdown, code,
                                    topic_suggestions.read_scope(cache_dir, path.stem, bundle), names)
            payload = (json.dumps(entry, sort_keys=False, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
            target = out_dir / (path.stem + ".json")
            if not (target.is_file() and target.read_bytes() == payload):
                out_dir.mkdir(parents=True, exist_ok=True)
                temporary = target.with_name(target.name + ".tmp")
                temporary.write_bytes(payload)
                os.chmod(temporary, 0o644)
                os.replace(temporary, target)
            done += 1
        except Exception:
            continue  # One bad bundle or text file never stops the rest.
    return done
