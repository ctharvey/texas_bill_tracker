"""Helpers that several entry scripts had copied word for word. Standard library only, so any script can import it."""
from __future__ import annotations

import json
import re

# A legislator's member code, as the roster and the sync service write it.
MEMBER_CODE = re.compile(r"A\d{3,5}")


def roster_member(members, aliases, chamber: str, name):
    """The roster entry for a bill-listed name: exact "<chamber>|<name>" key first, then the roster's `aliases`
    (e.g. "house|Ochoa, Jr." -> "house|Ochoa"). Missing or malformed aliases behave as no aliases."""
    if not isinstance(members, dict):
        return None
    key = f"{chamber}|{name}"
    found = members.get(key)
    if found is None and isinstance(aliases, dict):
        target = aliases.get(key)
        found = members.get(target) if isinstance(target, str) else None
    return found


def bill_order(bill_id: str) -> tuple[str, int]:
    """Sort key that compares bill numbers as numbers: 'HB99' < 'HB100'."""
    match = re.fullmatch(r"([A-Z]+)(\d+)", bill_id or "")
    return (match.group(1), int(match.group(2))) if match else (bill_id or "", 0)


def canonical_json(value) -> str:
    """Sorted, compact JSON; model requests embed it, so its bytes are part of the paid cache key."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def plain_paragraphs(markdown: str) -> list[str]:
    """Plain projection of a bill-text Markdown file (format spec 9.1); paragraph 0 is the title line."""
    paragraphs = []
    for raw in markdown.split("\n\n"):
        text = raw.rstrip("\n")
        if not text.strip():
            continue
        for prefix in ("### ", "# "):
            if text.startswith(prefix):
                text = text[len(prefix):]
                break
        for tag in ("<ins>", "</ins>", "<del>", "</del>"):
            text = text.replace(tag, "")
        paragraphs.append(re.sub(r"\\(.)", r"\1", text))
    return paragraphs
