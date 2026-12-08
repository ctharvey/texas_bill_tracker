"""One bill-history XML file to a bill record: status, committees, events, documents, texts, companions."""
from __future__ import annotations

import datetime as dt
from pathlib import Path, PurePosixPath
import re
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

from atlas.sync.ftp import BILL_RE, HOST, XML_SIZE_LIMIT


def local_tag(tag: str) -> str:
    """Normalize namespaces, casing and punctuation in source XML tags."""
    return re.sub(r"[^a-z0-9]", "", tag.rsplit("}", 1)[-1].lower())


def first_text(root: ET.Element, *aliases: str) -> str:
    choices = {local_tag(a) for a in aliases}
    for element in root.iter():
        if local_tag(element.tag) in choices:
            text = " ".join(" ".join(element.itertext()).split())
            if text:
                return text[:1400]
    return ""


def all_text(root: ET.Element, *aliases: str) -> list[str]:
    choices = {local_tag(a) for a in aliases}
    result = []
    for element in root.iter():
        if local_tag(element.tag) in choices:
            text = " ".join(" ".join(element.itertext()).split())
            if text and text not in result:
                result.append(text)
    return result


def parse_bill_number(*candidates: str) -> str | None:
    for candidate in candidates:
        match = BILL_RE.search(candidate.replace('_', ' '))
        if match:
            return match.group(1).upper() + str(int(match.group(2)))
    return None


def member_names(root: ET.Element, *tags: str) -> list[str]:
    """TLC separates members with pipes; preserve source order and distinct roles."""
    return list(dict.fromkeys(
        name.strip() for text in all_text(root, *tags) for name in text.split('|') if name.strip()
    ))


# TLC wording, checked against 558 final 89R histories. "Signed by the Governor/line item veto" is a law.
ENACTED_PHRASES = ("signed by the governor", "became law", "filed without the governor's signature",
                   "see remarks for effective date")
PASSED_PHRASES = ("passed both", "sent to governor", "sent to the governor",
                  "filed with the secretary of state")
HEARD_PHRASES = ("public hearing held", "hearing held", "hearing conducted", "testimony taken", "heard in committee",
                 "in public hearing", "left pending", "considered in formal meeting")
SCHEDULED_PHRASES = ("scheduled for public hearing", "scheduled for hearing", "hearing scheduled")


def hearing_stage(actions: list[str]) -> str:
    """'heard', 'scheduled' or 'none' from the full action list."""
    text = " ".join(actions).lower()
    if any(p in text for p in HEARD_PHRASES):
        return "heard"
    if any(p in text for p in SCHEDULED_PHRASES):
        return "scheduled"
    return "none"


def infer_status(actions: list[str], committees: list[str]) -> str:
    lines = [a.lower().strip() for a in actions]
    text = " ".join(lines)
    if "vetoed by the governor" in text:
        return "Vetoed"
    if any(p in text for p in ENACTED_PHRASES) or any(line.startswith("effective") for line in lines):
        return "Enacted"
    if any(p in text for p in PASSED_PHRASES):
        return "Passed"
    # "Failed to pass to engrossment" is not progress.
    progress = text.replace("failed to pass", "")
    if "passed" in progress or "engrossed" in progress or "reported favorably" in progress:
        return "Advanced"
    stage = hearing_stage(actions)
    if stage == "heard":
        return "Heard"
    if stage == "scheduled":
        return "Scheduled"
    if committees or "referred to" in text or "referred directly to" in text:
        return "Referred"
    return "Filed"


def _vote_count(value: str) -> int | None:
    value = (value or "").strip()
    return int(value) if value.isdigit() else None


def parse_committees(root: ET.Element) -> list[dict]:
    """<committees><house|senate name status ayeVotes ...> attributes, in source order (house first)."""
    found = []
    for group in root.iter():
        if local_tag(group.tag) != "committees":
            continue
        for element in group:
            chamber = {"house": "House", "senate": "Senate"}.get(local_tag(element.tag))
            attrs = {local_tag(k): " ".join(v.split()) for k, v in element.attrib.items()}
            if not chamber or not attrs.get("name"):
                continue
            entry = {"chamber": chamber, "name": attrs["name"][:200], "status": attrs.get("status", "")[:60]}
            votes = {key: _vote_count(attrs.get(attr, "")) for key, attr in
                     (("aye", "ayevotes"), ("nay", "nayvotes"), ("present", "presentnotvotingvotes"),
                      ("absent", "absentvotes"))}
            if any(votes.values()):  # TLC writes all zeros until the committee votes.
                entry["votes"] = {k: v for k, v in votes.items() if v is not None}
            if attrs.get("subcommitteename"):
                entry["subcommittee"] = attrs["subcommitteename"][:200]
                if attrs.get("subcommitteestatus"):
                    entry["subcommittee_status"] = attrs["subcommitteestatus"][:60]
            found.append(entry)
    return found


def current_committee(committees: list[dict]) -> str:
    """The committee now holding the bill, else the last one it was referred to."""
    holding = [c for c in committees if c.get("status", "").lower() == "in committee"]
    return (holding or committees)[-1]["name"] if committees else ""


def parse_bill_xml(raw: bytes, path: str) -> dict | None:
    """Normalize documented bill-history concepts without assuming one XML layout.

    Fail closed when we cannot confidently identify both the bill and its caption.
    Unknown fields are not fabricated; agency impact is a separate analysis layer.
    """
    if len(raw) > XML_SIZE_LIMIT:
        return None
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return None
    bill_id = parse_bill_number(
        first_text(root, "billnumber", "bill", "legislationnumber", "billid"),
        PurePosixPath(path).stem,
    )
    if not bill_id:
        return None
    caption = first_text(root, "captiontext", "currentcaption", "caption", "longtitle", "description", "billtitle")
    if len(caption) < 12:
        return None
    authors = member_names(root, "authors") or member_names(root, "primaryauthor", "authorname", "author")
    author = " | ".join(authors)
    history = [
        (first_text(element, "actiondescription", "actiontext", "description"),
         normalize_date(first_text(element, "date")))
        for element in root.iter() if local_tag(element.tag) == "action"
    ]
    actions = [description for description, _ in history if description]
    if not actions:
        actions = all_text(root, "actiondescription", "actiontext", "action")
    dates = all_text(root, "fileddate", "introductiondate", "filedate", "datefiled")
    committee_list = parse_committees(root)
    committees = [c["name"] for c in committee_list] or all_text(
        root, "committeename", "currentcommittee", "referredcommittee")
    status = infer_status(actions, committees)
    date = normalize_date(dates[0]) if dates else ""
    if not date:
        filing_dates = [day for description, day in history
                        if day and description.strip().lower() == "filed"]
        date = min(filing_dates, default="")
    last_action = first_text(root, "lastaction") or (actions[-1] if actions else "Filed")
    last_action_date = normalize_date(last_action) or max((day for _, day in history if day), default=date)
    record = {
        "id": bill_id,
        "number": re.sub(r"(?<=\D)(?=\d)", " ", bill_id, count=1),
        "chamber": "House" if bill_id.startswith("H") else "Senate",
        "title": caption,
        "caption": caption,
        "author": author or "Author not available in parsed history",
        "authors": authors,
        "coauthors": member_names(root, "coauthors"),
        "sponsors": member_names(root, "sponsors"),
        "cosponsors": member_names(root, "cosponsors"),
        "filed_at": date,
        "status": status,
        "last_action": last_action[:400],
        "last_action_date": last_action_date,
        "actions": actions[-12:],
        # From the full history: `actions` keeps only the last 12, and a third of 89R bills had more.
        "hearing": hearing_stage(actions),
        "source_record": "Texas Legislative Council bulk FTP bill history",
        "source_path": path,
    }
    dated = [day for description, day in history if description]
    if len(dated) == len(actions):  # Only when every action came from a dated <action> element.
        record["action_dates"] = dated[-12:]
    if committee_list:
        record["committees"] = committee_list
        record["committee"] = current_committee(committee_list)
    elif committees:
        record["committee"] = committees[-1][:200]
    if any(local_tag(element.tag) == "companions" for element in root.iter()):
        record["companions"] = parse_companions(first_text(root, "companions"), bill_id)
    subject_lists = [e for e in root.iter() if local_tag(e.tag) == "subjects"]
    if subject_lists:
        record["subjects"] = parse_subjects(subject_lists[0])
    billtext = next((e for e in root.iter() if local_tag(e.tag) == "billtext"), None)
    if billtext is not None:
        record["text_versions"] = parse_text_versions(billtext)
    for key, value in root.attrib.items():
        if local_tag(key) == "lastupdate" and value.strip():
            record["source_updated"] = value.strip()
            break
    events = parse_events(root)
    if events:
        record["events"] = events
    documents = parse_documents(billtext) if billtext is not None else []
    if documents:
        record["documents"] = documents
    record["stage_files"] = possible_stage_files(events, documents)
    return record


# Hearing action codes after which TLO publishes a committee witness list, per chamber. sync_witnesses writes
# witnesses-<H|S>.json only for these, and possible_stage_files tells the bill page the same.
WITNESS_HEARING_CODES = {"H": {"H215", "H216", "H240"}, "S": {"S260", "S270", "S290"}}


def witness_chambers(events) -> list[str]:
    """Chambers ('H', 'S') whose hearing codes appear in a bill's events."""
    codes = {str(e.get("code", "")) for e in events or [] if isinstance(e, dict)}
    return [c for c in ("H", "S") if codes & WITNESS_HEARING_CODES[c]]


def possible_stage_files(events, documents) -> list[str]:
    """Which gated bill-page stage files can exist for this bill, so the page skips fetching the others.

    An entry is a precondition, not a promise: the file may still be on its way. "fiscal" (live/luna/fiscal) needs a
    fiscal note or analysis, "witnesses-<H|S>" (live/history/<BILL>/) that chamber's hearing codes. live/luna/changes is
    not gated: a revised text of the same version also gets one, which the history cannot foretell.
    """
    found = []
    if any(isinstance(d, dict) and d.get("type") in DOCUMENT_DOCTYPES.values() for d in documents or []):
        found.append("fiscal")
    found += [f"witnesses-{c}" for c in witness_chambers(events)]
    return found


def parse_events(root: ET.Element) -> list[dict]:
    """Every <action> in document order as {code, date, text}; last 400. [] when no action has a code."""
    events = []
    for element in root.iter():
        if local_tag(element.tag) != "action":
            continue
        events.append({
            "code": first_text(element, "actionnumber"),
            "date": normalize_date(first_text(element, "date")),
            "text": first_text(element, "actiondescription", "actiontext", "description")[:300],
        })
    if not any(event["code"] for event in events):
        return []
    return events[-400:]


DOCUMENT_PATHS = {
    "analysis": "/bills/90r/analysis/html/",
    "fiscal_note": "/bills/90r/fiscalnotes/html/",
}
DOCUMENT_DOCTYPES = {"analysis": "analysis", "fiscalnote": "fiscal_note"}


def parse_documents(billtext: ET.Element) -> list[dict]:
    """Bill analyses and fiscal notes (billtext/docTypes/<type>/versions/version), deduped by (type, code)."""
    def children(element: ET.Element, tag: str):
        return [c for c in element if local_tag(c.tag) == tag]
    found, seen = [], set()
    for doctypes in children(billtext, "doctypes"):
        for doctype in doctypes:
            kind = DOCUMENT_DOCTYPES.get(local_tag(doctype.tag))
            if not kind:
                continue
            for versions in children(doctype, "versions"):
                for version in children(versions, "version"):
                    url = first_text(version, "ftphtmlurl")
                    try:
                        parts = urlsplit(url)
                        host = (parts.hostname or "").lower()
                    except ValueError:
                        continue
                    if parts.scheme.lower() != "ftp" or host != HOST \
                            or not parts.path.lower().startswith(DOCUMENT_PATHS[kind]):
                        continue
                    match = TEXT_FILE_RE.match(PurePosixPath(parts.path).name)
                    if not match or (kind, match.group(1)) in seen:
                        continue
                    code = match.group(1)
                    seen.add((kind, code))
                    found.append({"type": kind, "code": code,
                                  "name": first_text(version, "versiondescription") or code, "html": url})
    return found


TEXT_URL_PATH = "/bills/90R/billtext/HTML/"
TEXT_FILE_RE = re.compile(r"^[A-Za-z]+\d{5}([A-Za-z0-9]{1,8})\.htm$", re.I)


def text_url_path(url: str) -> str | None:
    """Path part of a TLC 90R bill-text HTML FTP URL, or None for anything else."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    if parts.scheme.lower() != "ftp" or host != HOST or not parts.path.startswith(TEXT_URL_PATH):
        return None
    return parts.path


def parse_text_versions(billtext: ET.Element) -> list[dict]:
    """Bill-text versions (billtext/docTypes/bill/versions/version) in document order."""
    def children(element: ET.Element, tag: str):
        return [c for c in element if local_tag(c.tag) == tag]
    found, codes = [], set()
    for doctypes in children(billtext, "doctypes"):
        for bill in children(doctypes, "bill"):
            for versions in children(bill, "versions"):
                for version in children(versions, "version"):
                    url = first_text(version, "ftphtmlurl")
                    path = text_url_path(url)
                    match = TEXT_FILE_RE.match(PurePosixPath(path).name) if path else None
                    if not match or match.group(1) in codes:
                        continue
                    code = match.group(1)
                    codes.add(code)
                    found.append({"code": code, "name": first_text(version, "versiondescription") or code, "html": url})
    return found


SUBJECT_CODE = re.compile(r"\s*\(([A-Z0-9]{3,8})\)\s*$")


def parse_subjects(element: ET.Element) -> list[str]:
    """The Legislative Council's subject index: 'Artificial Intelligence (IQ7C5)' -> 'Artificial Intelligence'."""
    found = []
    for item in element:
        if local_tag(item.tag) != "subject":
            continue
        name = SUBJECT_CODE.sub("", " ".join(" ".join(item.itertext()).split()))[:120]
        if name and name not in found:
            found.append(name)
    return found[:40]


COMPANION = re.compile(r"\b(HJR|SJR|HCR|SCR|HB|SB|HR|SR)\s*0*([1-9]\d{0,4})\b(?:\s+by\s+([^,;\n]+?))?\s*(?:,\s*([A-Za-z][A-Za-z ]{0,30}?))?\s*(?=[;\n]|$|\b(?:HJR|SJR|HCR|SCR|HB|SB|HR|SR)\s*\d)")


def parse_companions(text: str, bill_id: str) -> list[dict]:
    """'SB 132 by Menéndez, Identical' -> [{'id': 'SB132', 'author': 'Menéndez', 'relation': 'Identical'}]."""
    found, seen = [], set()
    for prefix, number, author, relation in COMPANION.findall(text or ""):
        companion = f"{prefix}{number}"
        if companion == bill_id or companion in seen:
            continue
        seen.add(companion)
        found.append({"id": companion, "author": (author or "").strip()[:80], "relation": (relation or "").strip()[:40]})
    return found[:10]


def normalize_date(text: str) -> str:
    match = re.search(r"\b(20\d{2})[-/](\d{1,2})[-/](\d{1,2})\b", text)
    if match:
        try:
            return dt.date(*map(int, match.groups())).isoformat()
        except ValueError:
            return ""
    match = re.search(r"\b(\d{1,2})/(\d{1,2})/(20\d{2})\b", text)
    if match:
        try:
            month, day, year = map(int, match.groups())
            return dt.date(year, month, day).isoformat()
        except ValueError:
            return ""
    return ""
