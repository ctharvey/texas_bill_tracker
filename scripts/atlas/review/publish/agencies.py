"""Agency ids for publishing: registry names, aliases and verified generic code terms."""
from __future__ import annotations

import json
import re
import unicodedata

from atlas.paths import SCRIPTS_DIR


# Publish-time only (not sent to Luna): verified code definitions of generic agency terms, by (code, chapter, term).
AGENCY_NAME_DEFINITIONS = SCRIPTS_DIR / "agency_name_definitions.json"
_GENERIC_AGENCY = re.compile(r"(?:the\s+)?(department|commission|agency|board)", re.I)
# An amendment header naming the code chapter the following text belongs to, e.g. "Section 201.1, Transportation
# Code", "Sections 29.001 and 29.002, Education Code", "Subchapter B, Chapter 29, Education Code".
_CODE_HEADER = re.compile(
    r"\b(?:Sections?|Chapter|Subchapter [A-Z0-9-]+, Chapter)\s+(\d+[A-Z]?)(?:\.\d+[A-Za-z-]*)?"
    r"(?:(?:,\s*|\s+)(?:and\s+)?\d+[A-Z]?(?:\.\d+[A-Za-z-]*)?)*"
    r"[^.\n]{0,120}?,\s*((?:[A-Z][a-z]+ )+(?:and )?(?:[A-Z][a-z]+ )*Code)\b")
_definitions_cache: dict | None = None


def agency_name_definitions() -> dict:
    global _definitions_cache
    if _definitions_cache is None:
        table = {}
        for entry in json.loads(AGENCY_NAME_DEFINITIONS.read_text("utf-8")):
            for chapter in entry["chapters"]:
                table[(entry["code"], str(chapter), entry["term"])] = entry["registry_id"]
        _definitions_cache = table
    return _definitions_cache


def generic_agency_id(agency: dict, document: dict, names: dict[str, str]) -> str | None:
    """Registry ID for an unmapped generic name ("the department") from the code chapter its evidence amends, by
    the verified definition table; None when unknown, ambiguous, or the bill defines the term itself."""
    match = _GENERIC_AGENCY.fullmatch((agency.get("name") or "").strip())
    spans = document.get("spans") or {}
    if agency.get("registry_id") is not None or not match or not spans:
        return None
    term = match.group(1).lower()
    ordered = sorted(spans.items(), key=lambda kv: (kv[1].get("page", 0), kv[1].get("start", 0)))
    text = "\n".join(s.get("text") or "" for _, s in ordered)
    if re.search(r'["“]' + term + r'["”]\s+means', text, re.I):
        return None
    position = {sid: i for i, (sid, _) in enumerate(ordered)}
    cited = [e for e in agency.get("evidence") or [] if e.get("span_id") in position]
    if not cited:
        return None
    first = min(cited, key=lambda e: position[e["span_id"]])
    index = position[first["span_id"]]
    own = ordered[index][1].get("text") or ""
    at = own.find(first.get("quote") or "")
    before = "\n".join([s.get("text") or "" for _, s in ordered[:index]] + [own[:at] if at >= 0 else own])
    headers = list(_CODE_HEADER.finditer(before))
    if not headers:
        return None
    registry_id = agency_name_definitions().get((headers[-1].group(2), headers[-1].group(1), term))
    return registry_id if registry_id in names else None


# Publish-time only: other names for registry agencies (the office's own title, its governing body, a common
# acronym), each with its source. Registry names themselves are matched without an entry.
AGENCY_NAME_ALIASES = SCRIPTS_DIR / "agency_name_aliases.json"
_name_tables: dict = {}


def agency_name_key(name: str) -> str:
    """Comparison form of an agency name: no accents, case or punctuation, "&" as "and", and a leading "the" or
    "Texas" and a trailing "of Texas" ignored ("Railroad Commission of Texas" = "railroad commission")."""
    s = re.sub("['‘’ʼ]", "", name or "")  # "Auditor's" = "Auditors", whichever apostrophe
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    s = re.sub(r"^the ", "", s)
    s = re.sub(r"^(?:state of texas|texas) ", "", s)
    return re.sub(r" of (?:the state of )?texas$", "", s)


def _name_table(names: dict[str, str]) -> dict[str, str]:
    key = tuple(sorted(names.items()))
    if key not in _name_tables:
        seen: dict[str, set] = {}
        for registry_id, name in names.items():
            seen.setdefault(agency_name_key(name), set()).add(registry_id)
        for entry in json.loads(AGENCY_NAME_ALIASES.read_text("utf-8")):
            if entry["registry_id"] in names:
                seen.setdefault(agency_name_key(entry["alias"]), set()).add(entry["registry_id"])
        # A name that fits two agencies is ambiguous and maps to neither.
        _name_tables[key] = {k: next(iter(ids)) for k, ids in seen.items() if k and len(ids) == 1}
    return _name_tables[key]


def named_agency_id(agency: dict, names: dict[str, str]) -> str | None:
    """Registry ID whose name (or a listed alias) is the agency's name; None when no single agency has it.
    Luna leaves registry_id empty for agencies it did not see in the request's registry (as with every bill
    reviewed before the registry grew), so this catches them without a new paid review."""
    return _name_table(names).get(agency_name_key(agency.get("name") or ""))


def agency_id_for(agency: dict, document: dict, names: dict[str, str] | None) -> str | None:
    """Registry ID a published label gets in place of Luna's: for an unmapped agency, by generic term and then
    by name; for a mapped one, only when its name is a different listed agency's (Luna once filed "Texas
    Department of Family and Protective Services" under DPS when DFPS was not yet in its registry)."""
    if not names:
        return None
    named = named_agency_id(agency, names)
    if agency.get("registry_id") is not None:
        return named if named and named != agency["registry_id"] else None
    return generic_agency_id(agency, document, names) or named


def registry_id_of(agency: dict) -> str | None:
    """Luna's registry_id, or None when it names no agency: Luna has answered with the string "null" (HB1004,
    2026-12), which was published as an agency id and got its own /agency/null page."""
    registry_id = agency.get("registry_id")
    if not isinstance(registry_id, str) or registry_id.strip().lower() in ("", "null", "none"):
        return None
    return registry_id


def public_agencies(kept: list[dict], document: dict, names: dict[str, str] | None) -> list[dict]:
    """Published agency labels; with `names` (registry id -> name), unmapped agencies are mapped by
    agency_id_for, a mapped label whose agency is already listed is dropped, and a listed agency gets its registry name."""
    out = []
    kept = [{**a, "registry_id": registry_id_of(a)} for a in kept]
    for a in kept:
        mapped = agency_id_for(a, document, names)
        if mapped and any(x["id"] == mapped for x in out + [{"id": k.get("registry_id")} for k in kept]):
            continue
        final = mapped or a["registry_id"]
        # A listed agency is published under its registry name, not the bill's wording for it (#26).
        out.append({"id": final, "name": (names or {}).get(final) or a["name"],
                    "impact": a["impact"], "explanation": a["explanation"]})
    return out
