"""The Legislature's four public RSS feeds of upcoming committee meetings and floor calendars.

Feeds are fetched and parsed here; notices under /tlodocs/ are only linked, never fetched. Each run writes
today.json with the latest meetings and calendars feeds, the hearing groups joined from bills' scheduled hearings,
and bills placed on floor calendars, plus each source's last success and staleness. A permanent hearing log is
also kept, so recordings and transcripts can be attached to a meeting id later.
"""
from __future__ import annotations

from collections.abc import Callable, Collection
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sys
import time
import urllib.request
from urllib.parse import urlsplit, urlunsplit
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from atlas.common import bill_order
from atlas.sync.files import _atomic_write, _load_json, _write_if_changed


FEEDS = {
    "meetings_house": "https://capitol.texas.gov/MyTLO/RSS/RSS.aspx?Type=upcomingmeetingshouse",
    "meetings_senate": "https://capitol.texas.gov/MyTLO/RSS/RSS.aspx?Type=upcomingmeetingssenate",
    "calendars_house": "https://capitol.texas.gov/MyTLO/RSS/RSS.aspx?Type=upcomingcalendarshouse",
    "calendars_senate": "https://capitol.texas.gov/MyTLO/RSS/RSS.aspx?Type=upcomingcalendarssenate",
}
USER_AGENT = "TexasBillAtlas/1.0 (+https://billatlas.org)"
TIMEOUT_SECONDS = 20
MAX_FEED_BYTES = 2 * 1024 * 1024
HOST = "capitol.texas.gov"
_CHAMBERS = ("House", "Senate")
# The single item an otherwise empty feed carries instead of meeting or calendar entries.
_EMPTY_ITEMS = ("No committee meetings scheduled.", "No calendars are available.")

TODAY_FORMAT = "texas-bill-today-v1"
LOG_FORMAT = "texas-bill-hearing-log-v1"
CHICAGO = ZoneInfo("America/Chicago")
RECENT_DAYS = 7

# <title> of an item: "<Committee> - M/D/YYYY"; committees may themselves hold " - ".
_TITLE_DATE = re.compile(r"(?P<name>.+?) - (?P<date>\d{1,2}/\d{1,2}/\d{4})")
# <link> path of a committee notice: session, then C + 3-char committee code + date + time + sequence.
_NOTICE_PATH = re.compile(r"^/tlodocs/(?P<session>\d+[A-Z])/schedules/html/"
                          r"(?P<stem>C[A-Z0-9]{3}\d{8}\d{4}\d+)\.htm$")
_CLOCK = re.compile(r"(?P<hour>\d{1,2}):(?P<minute>\d{2})\s*(?P<meridiem>[AP]M)\b", re.I)
_DTD = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)\b", re.I)
_HTML = re.compile(rb"<\s*(?:!doctype\s+html|html)[\s>]", re.I)
_RECORDING_VID = re.compile(r"[0-9]{1,9}")


def fetch_feed(url: str) -> bytes:
    """Return one feed body; raise ValueError over 2 MB. A single attempt, no retry."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        body = response.read(MAX_FEED_BYTES + 1)
    if len(body) > MAX_FEED_BYTES:
        raise ValueError(f"feed at {url} is larger than {MAX_FEED_BYTES} bytes")
    return body


def parse_meetings(raw: bytes, chamber: str) -> list[dict]:
    """Parse a committee-meetings feed for chamber "House" or "Senate" into meeting rows.

    Each row is {id, chamber, committee, code, date, time, time_note, room, notice_url}. An empty feed
    gives []; an item without a date or without a usable /tlodocs/ notice link on the host is skipped;
    a document with no usable item raises ValueError.
    """
    return _rows(raw, chamber, _meeting_row)


def parse_calendars(raw: bytes, chamber: str) -> list[dict]:
    """Parse a floor-calendars feed for chamber "House" or "Senate" into calendar rows.

    Each row is {chamber, name, date, url}. An empty feed gives []; an item without a date or a link on
    the host is skipped; a document with no usable item raises ValueError.
    """
    return _rows(raw, chamber, _calendar_row)


def _rows(raw: bytes, chamber: str, build: Callable[[ElementTree.Element, str], dict | None]) -> list[dict]:
    """Build the rows of a feed's items, skipping bad items; raise when the document is unusable."""
    if chamber not in _CHAMBERS:
        raise ValueError(f"unknown chamber: {chamber!r}")
    items = _rss_items(raw)
    if not items:
        raise ValueError("RSS document has no items")
    items = [item for item in items if _text(item, "title") not in _EMPTY_ITEMS]
    if not items:
        return []
    rows = [row for row in (build(item, chamber) for item in items) if row is not None]
    if not rows:
        raise ValueError("RSS document has no usable items")
    return rows


def _rss_items(raw: bytes) -> list[ElementTree.Element]:
    """Return the <item> elements of an RSS document; refuse DTDs, HTML pages and other XML."""
    if _DTD.search(raw):
        raise ValueError("refusing RSS document containing a DTD")
    if _HTML.search(raw):
        raise ValueError("not an RSS document: HTML page")
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError as exc:
        raise ValueError(f"not an XML document: {exc}") from exc
    if _local(root.tag) != "rss":
        raise ValueError(f"not an RSS document: root element is {_local(root.tag)}")
    channel = next((child for child in root if _local(child.tag) == "channel"), None)
    if channel is None:
        return []
    return [child for child in channel if _local(child.tag) == "item"]


def _local(tag: object) -> str:
    """Local name of an ElementTree tag without any XML namespace."""
    return str(tag).rsplit("}", 1)[-1]


def _text(item: ElementTree.Element, tag: str) -> str:
    """Stripped text of the item's first <tag> child, "" when it is absent."""
    return (item.findtext(tag) or "").strip()


def _capitol_url(link: str) -> str:
    """Return the link as https on capitol.texas.gov; "" when another host, another scheme or unusable."""
    try:
        parts = urlsplit(link.strip())
    except ValueError:
        return ""
    if parts.scheme.lower() not in ("http", "https") or parts.netloc.lower() != HOST or not parts.path:
        return ""
    return urlunsplit(("https", HOST, parts.path, parts.query, ""))


def _title_parts(title: str) -> tuple[str, str] | None:
    """Committee and ISO date from a title like "Public Health - 3/10/2025"; None when malformed."""
    match = _TITLE_DATE.fullmatch(" ".join(title.split()))
    if not match:
        return None
    try:
        day = datetime.strptime(match["date"], "%m/%d/%Y").date()
    except ValueError:
        return None
    return match["name"], day.isoformat()


def _notice_link(link: str) -> tuple[str, str, str] | None:
    """Return (url, session, notice file stem) for a /tlodocs/ notice link on the host."""
    url = _capitol_url(link)
    if not url:
        return None
    try:
        path = urlsplit(url).path
    except ValueError:
        return None
    match = _NOTICE_PATH.match(path)
    if not match:
        return None
    return url, match["session"], match["stem"]


def _split_description(text: str) -> tuple[str, str]:
    """Split "Time: <time text>, Location: <room>" once; the room may hold commas of its own."""
    text = " ".join(text.split())
    time_text, separator, room = text.partition(", Location: ")
    if not separator:
        time_text, room = text, ""
    if time_text.lower().startswith("time:"):
        time_text = time_text[len("time:"):].strip()
    return time_text, room.strip()


def _split_clock(text: str) -> tuple[str, str]:
    """Return (clock as H:MM AM|PM, rest of the text); clock is "" when the text has no leading clock."""
    match = _CLOCK.match(text)
    if not match:
        return "", text
    clock = f"{int(match['hour'])}:{match['minute']} {match['meridiem'].upper()}"
    return clock, text[match.end():].strip()


def _meeting_row(item: ElementTree.Element, chamber: str) -> dict | None:
    """One meeting row, or None when the item has no date or no usable committee notice link."""
    parts = _title_parts(_text(item, "title"))
    notice = _notice_link(_text(item, "link"))
    if not parts or not notice:
        return None
    url, session, stem = notice
    time_text, room = _split_description(_text(item, "description"))
    clock, time_note = _split_clock(time_text)
    return {"id": f"{session}-{stem}", "chamber": chamber, "committee": parts[0], "code": stem[1:4],
            "date": parts[1], "time": clock, "time_note": time_note, "room": room, "notice_url": url}


def _calendar_row(item: ElementTree.Element, chamber: str) -> dict | None:
    """One calendar row, or None when the item has no date or no link on the host."""
    parts = _title_parts(_text(item, "title"))
    url = _capitol_url(_text(item, "link"))
    if not parts or not url:
        return None
    return {"chamber": chamber, "name": parts[0], "date": parts[1], "url": url}


def _field_text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _iso_day(value: object) -> str:
    """ISO YYYY-MM-DD of a day or datestamp, or "" when missing or not a day."""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        return ""
    try:
        return date.fromisoformat(value.strip()[:10]).isoformat()
    except ValueError:
        return ""


def _event_chamber(code: object) -> str:
    if not isinstance(code, str) or not code:
        return ""
    return {"H": "House", "S": "Senate"}.get(code[:1].upper(), "")


def event_chamber(code: object) -> str:
    """Chamber named by a history event code, or "" when it is not a chamber code."""
    return _event_chamber(code)


def _events(info: object) -> list:
    if not isinstance(info, dict):
        return []
    events = info.get("events")
    return events if isinstance(events, list) else []


def _history_events(histories: object, bill_id: str) -> list:
    return _events(histories.get(bill_id)) if isinstance(histories, dict) else []


def _bill_committee(bill: object, chamber: str) -> tuple[str, str]:
    committees = bill.get("committees") if isinstance(bill, dict) else None
    if not isinstance(committees, list):
        return "", ""
    last = None
    for entry in committees:
        if isinstance(entry, dict) and entry.get("chamber") == chamber:
            last = entry
    if last is None:
        return "", ""
    return _field_text(last.get("name")), _field_text(last.get("subcommittee"))


def scheduled_bills(bills: list[dict], histories: dict, since: str) -> list[dict]:
    """One row per scheduled bill hearing or formal meeting on or after since, with cancellations applied."""
    floor = _iso_day(since)
    bill_by_id = {}
    for bill in bills if isinstance(bills, list) else []:
        if isinstance(bill, dict):
            bill_id = bill.get("id")
            if isinstance(bill_id, str) and bill_id:
                bill_by_id[bill_id] = bill
    found: dict[tuple[str, str, str], dict] = {}
    for bill_id in bill_by_id:
        for event in _history_events(histories, bill_id):
            if not isinstance(event, dict):
                continue
            chamber = _event_chamber(event.get("code"))
            if not chamber:
                continue
            day = _iso_day(event.get("date"))
            if not day or (floor and day < floor):
                continue
            text = event.get("text")
            if not isinstance(text, str):
                continue
            lowered = text.strip().lower()
            state = found.setdefault((bill_id, chamber, day), {"scheduled": 0, "cancelled": 0, "hearing": False})
            if lowered.startswith("meeting cancelled"):
                state["cancelled"] += 1
            elif lowered.startswith("scheduled for public hearing") or lowered.startswith("public hearing continued on"):
                state["scheduled"] += 1
                state["hearing"] = True
            elif lowered.startswith("scheduled for formal meeting"):
                state["scheduled"] += 1
    rows = []
    for (bill_id, chamber, day), state in found.items():
        if not state["scheduled"] or state["cancelled"] >= state["scheduled"]:
            continue
        committee, subcommittee = _bill_committee(bill_by_id[bill_id], chamber)
        rows.append({"bill": bill_id, "chamber": chamber, "date": day,
                     "kind": "hearing" if state["hearing"] else "meeting",
                     "committee": committee, "subcommittee": subcommittee})
    rows.sort(key=lambda row: (row["date"], row["chamber"], bill_order(row["bill"])))
    return rows


def floor_placements(histories: dict, since: str) -> list[dict]:
    """Bills placed on a floor calendar on or after since, deduplicated and sorted."""
    floor = _iso_day(since)
    rows = []
    seen = set()
    if not isinstance(histories, dict):
        return rows
    for bill_id, info in histories.items():
        if not isinstance(bill_id, str) or not bill_id:
            continue
        for event in _events(info):
            if not isinstance(event, dict):
                continue
            chamber = _event_chamber(event.get("code"))
            if not chamber:
                continue
            day = _iso_day(event.get("date"))
            if not day or (floor and day < floor):
                continue
            text = event.get("text")
            if not isinstance(text, str):
                continue
            stripped = text.strip()
            if not _PLACED_ON.match(stripped):
                continue
            rest = stripped[len("placed on "):]
            if rest.lower().startswith("the "):
                rest = rest[4:]
            calendar = rest.strip()
            key = (bill_id, chamber, day, calendar)
            if key in seen:
                continue
            seen.add(key)
            rows.append({"bill": bill_id, "chamber": chamber, "date": day, "calendar": calendar})
    rows.sort(key=lambda row: (row["date"], row["chamber"], bill_order(row["bill"])))
    return rows


_PLACED_ON = re.compile(r"^placed on (?:the )?.*calendar", re.I)
_SUB_MARKER = re.compile(r"(?:s/c on|subcommittee on)\s+", re.I)
_CLOCK_TIME = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*([AP]M)\s*$", re.I)
_NO_TIME = (1, 24 * 60 + 1)


def _normalise(name: object) -> str:
    return " ".join(_field_text(name).casefold().replace("&", "and").split())


def normalise(name: object) -> str:
    """Committee name normalised for matching: casefolded, "&" as "and", spaces collapsed."""
    return _normalise(name)


def _subcommittee_name(name: object) -> str:
    text = _field_text(name)
    last = None
    for match in _SUB_MARKER.finditer(text):
        last = match
    if last is not None:
        text = text[last.end():]
    return _normalise(text)


def _is_subcommittee(name: object) -> bool:
    return _SUB_MARKER.search(_field_text(name)) is not None


def _time_rank(value: object) -> tuple[int, int]:
    match = _CLOCK_TIME.match(_field_text(value))
    if not match:
        return _NO_TIME
    hour = int(match.group(1)) % 12 + (12 if match.group(3).upper() == "PM" else 0)
    return (0, hour * 60 + int(match.group(2)))


def _new_group(chamber: str, day: str, committee: str) -> dict:
    return {"chamber": chamber, "date": day, "committee": committee, "meetings": [], "bills": []}


def _matching_group(groups: list[dict], chamber: str, day: str, committee: str, subcommittee: str) -> dict | None:
    candidates = [group for group in groups if group["chamber"] == chamber and group["date"] == day]
    if subcommittee:
        wanted = _subcommittee_name(subcommittee)
        if wanted:
            for group in candidates:
                if _subcommittee_name(group["committee"]) == wanted:
                    return group
    if committee:
        wanted = _normalise(committee)
        for group in candidates:
            if not _is_subcommittee(group["committee"]) and _normalise(group["committee"]) == wanted:
                return group
    return None


def _posted_for(previous_posted: object, bill_id: str, chamber: str, day: str, today: str) -> str:
    previous = previous_posted if isinstance(previous_posted, dict) else {}
    posted = previous.get((bill_id, chamber, day))
    if isinstance(posted, (date, datetime)):
        posted = _iso_day(posted)
    if isinstance(posted, str) and posted:
        return posted
    return today


def _group_order(group: dict) -> tuple:
    first = group["meetings"][0]["time"] if group["meetings"] else ""
    return (group["date"], _time_rank(first), group["chamber"], group["committee"])


def build_today(meetings: list[dict], bill_rows: list[dict], previous_posted: dict, today: str) -> list[dict]:
    """Join meeting feed rows and scheduled bill rows into hearing groups for today.json."""
    groups: dict[tuple[str, str, str], dict] = {}
    for meeting in meetings if isinstance(meetings, list) else []:
        if not isinstance(meeting, dict):
            continue
        chamber = _field_text(meeting.get("chamber"))
        day = _field_text(meeting.get("date"))
        committee = _field_text(meeting.get("committee"))
        key = (chamber, day, _normalise(committee))
        group = groups.get(key)
        if group is None:
            group = _new_group(chamber, day, committee)
            groups[key] = group
        group["meetings"].append({
            "id": _field_text(meeting.get("id")),
            "code": _field_text(meeting.get("code")),
            "time": _field_text(meeting.get("time")),
            "time_note": _field_text(meeting.get("time_note")),
            "room": _field_text(meeting.get("room")),
            "notice_url": _field_text(meeting.get("notice_url")),
        })
    today_text = _iso_day(today) or _field_text(today)
    for row in bill_rows if isinstance(bill_rows, list) else []:
        if not isinstance(row, dict):
            continue
        bill_id = _field_text(row.get("bill"))
        chamber = _field_text(row.get("chamber"))
        day = _field_text(row.get("date"))
        committee = _field_text(row.get("committee"))
        subcommittee = _field_text(row.get("subcommittee"))
        target = _matching_group(list(groups.values()), chamber, day, committee, subcommittee)
        if target is None:
            key = (chamber, day, _normalise(committee))
            target = groups.get(key)
            if target is None:
                target = _new_group(chamber, day, committee)
                groups[key] = target
        target["bills"].append({
            "id": bill_id,
            "kind": _field_text(row.get("kind")),
            "posted": _posted_for(previous_posted, bill_id, chamber, day, today_text),
        })
    result = list(groups.values())
    for group in result:
        group["meetings"].sort(key=lambda meeting: (_time_rank(meeting["time"]), meeting["id"]))
        group["bills"].sort(key=lambda bill: bill_order(bill["id"]))
    result.sort(key=_group_order)
    return result


def _recent_videos(meeting_ids: list[str], log_meetings: dict,
                   transcripts: Collection[str] = frozenset()) -> list[dict]:
    """Videos of the given meetings in order, unique by vid, dropping malformed entries.

    A video whose vid is among the published transcripts is a copy carrying "transcript": True, so
    the log's own dicts are never changed; the other videos carry no such key.
    """
    videos = []
    seen = set()
    for meeting_id in meeting_ids:
        entry = log_meetings.get(meeting_id)
        if not isinstance(entry, dict):
            continue
        items = entry.get("videos")
        for video in items if isinstance(items, list) else []:
            if not isinstance(video, dict):
                continue
            vid = video.get("vid")
            if not isinstance(vid, str) or not _RECORDING_VID.fullmatch(vid) or vid in seen:
                continue
            seen.add(vid)
            videos.append(dict(video, transcript=True) if vid in transcripts else dict(video))
    return videos


def recent_hearings(log_meetings: dict, bills: list[dict], histories: dict, today: str,
                    transcripts: Collection[str] = frozenset()) -> list[dict]:
    """Senate hearing groups of the last week that have at least one recording."""
    today_day = _iso_day(today)
    if not today_day:
        return []
    since = (date.fromisoformat(today_day) - timedelta(days=RECENT_DAYS)).isoformat()
    meetings = log_meetings if isinstance(log_meetings, dict) else {}
    entries = []
    for entry in meetings.values():
        if not isinstance(entry, dict) or entry.get("withdrawn") is True:
            continue
        if _field_text(entry.get("chamber")) != "Senate":
            continue
        day = _iso_day(entry.get("date"))
        if day and since <= day <= today_day:
            entries.append(entry)
    bill_rows = [row for row in scheduled_bills(bills, histories, since)
                 if row["chamber"] == "Senate" and row["date"] <= today_day]
    recent = []
    for group in build_today(entries, bill_rows, {}, today_day):
        videos = _recent_videos([meeting["id"] for meeting in group["meetings"]], meetings,
                                transcripts)
        if not videos:
            continue
        recent.append({
            "chamber": group["chamber"],
            "date": group["date"],
            "committee": group["committee"],
            "videos": videos,
            "bills": [{"id": bill["id"], "kind": bill["kind"]} for bill in group["bills"]],
        })
    recent.sort(key=lambda row: row["committee"])
    recent.sort(key=lambda row: row["date"], reverse=True)
    return recent


def _utc_moment(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _utc_stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_utc(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _feed_parts(name: str) -> tuple[str, str]:
    kind, _, side = name.partition("_")
    chamber = {"house": "House", "senate": "Senate"}.get(side.lower(), "")
    return kind, chamber


def _previous_rows(previous: dict, kind: str, chamber: str) -> list:
    feeds = previous.get("feeds")
    rows = feeds.get(kind) if isinstance(feeds, dict) else None
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict) and row.get("chamber") == chamber]


def _previous_source(previous: dict, name: str) -> dict:
    sources = previous.get("sources")
    source = sources.get(name) if isinstance(sources, dict) else None
    return source if isinstance(source, dict) else {}


def _previous_posted(previous: dict) -> dict[tuple[str, str, str], str]:
    posted = {}
    hearings = previous.get("hearings")
    if not isinstance(hearings, list):
        return posted
    for group in hearings:
        if not isinstance(group, dict):
            continue
        chamber = _field_text(group.get("chamber"))
        day = _iso_day(group.get("date"))
        bills = group.get("bills")
        if not chamber or not day or not isinstance(bills, list):
            continue
        for bill in bills:
            if not isinstance(bill, dict):
                continue
            bill_id = _field_text(bill.get("id"))
            stamp = _iso_day(bill.get("posted"))
            if bill_id and stamp:
                posted[(bill_id, chamber, day)] = stamp
    return posted


def _load_today(path: Path) -> dict:
    data = _load_json(path)
    return data if data.get("format") == TODAY_FORMAT else {}


def _keep_rows(rows: object, since: str) -> list[dict]:
    kept = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        day = _iso_day(row.get("date"))
        if day and day >= since:
            kept.append(row)
    return kept


def _write_today(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    _atomic_write(path, data)


def _load_log(path: Path) -> dict:
    if not path.exists():
        return {"format": LOG_FORMAT, "meetings": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"cannot read hearing log {path}: {exc}") from exc
    if not isinstance(data, dict) or data.get("format") != LOG_FORMAT or not isinstance(data.get("meetings"), dict):
        raise RuntimeError(f"not a {LOG_FORMAT} hearing log: {path}")
    return data


def _update_log(log_path: Path, meetings: list[dict], feed_success: dict[str, bool], today: str) -> None:
    log = _load_log(log_path)
    existing = log["meetings"]
    updated = dict(existing)
    for meeting in meetings:
        if not isinstance(meeting, dict):
            continue
        meeting_id = _field_text(meeting.get("id"))
        if not meeting_id:
            continue
        old = existing.get(meeting_id)
        first_seen = _field_text(old.get("first_seen")) if isinstance(old, dict) else ""
        entry = dict(meeting)
        entry["first_seen"] = first_seen or today
        entry["withdrawn"] = False
        if isinstance(old, dict) and "videos" in old:
            entry["videos"] = old["videos"]
        updated[meeting_id] = entry
    listed: dict[str, set[str]] = {}
    for meeting in meetings:
        if not isinstance(meeting, dict):
            continue
        chamber = _field_text(meeting.get("chamber"))
        meeting_id = _field_text(meeting.get("id"))
        if chamber and meeting_id:
            listed.setdefault(chamber, set()).add(meeting_id)
    for meeting_id, entry in list(updated.items()):
        if not isinstance(entry, dict):
            continue
        chamber = _field_text(entry.get("chamber"))
        feed_name = f"meetings_{chamber.lower()}" if chamber in _CHAMBERS else ""
        if not feed_name or not feed_success.get(feed_name):
            continue
        day = _iso_day(entry.get("date"))
        if not day or day <= today:
            continue
        if meeting_id in listed.get(chamber, set()):
            continue
        if entry.get("withdrawn") is not True:
            withdrawn = dict(entry)
            withdrawn["withdrawn"] = True
            updated[meeting_id] = withdrawn
    _write_if_changed(log_path, {**log, "meetings": updated})


def sync_schedule(bills: list[dict], histories: dict, path: Path | str, log_path: Path | str,
                  now: datetime | None = None, fetch: Callable[[str], bytes] = fetch_feed,
                  pause: Callable[[float], None] = time.sleep,
                  transcripts: Collection[str] = frozenset()) -> dict:
    """Fetch the four feeds, rewrite today.json, update the permanent hearing log, and return the counts.

    Videos of the recent hearings whose vid is in transcripts are marked in today.json.
    """
    moment = _utc_moment(now)
    generated = _utc_stamp(moment)
    today = moment.astimezone(CHICAGO).date()
    today_text = today.isoformat()
    since = (today - timedelta(days=1)).isoformat()
    path, log_path = Path(path), Path(log_path)
    previous = _load_today(path)
    rows_by_feed: dict[str, list[dict]] = {}
    feed_success: dict[str, bool] = {}
    sources: dict[str, dict] = {}
    failed = 0
    for index, (name, url) in enumerate(FEEDS.items()):
        if index:
            pause(1)
        kind, chamber = _feed_parts(name)
        previous_source = _previous_source(previous, name)
        try:
            raw = fetch(url)
            parsed = parse_meetings(raw, chamber) if kind == "meetings" else parse_calendars(raw, chamber)
        except Exception as exc:
            failed += 1
            print(f"schedule {name}: {exc}", file=sys.stderr)
            feed_success[name] = False
            checked = previous_source.get("checked_at")
            stale = previous_source.get("stale_since")
            sources[name] = {
                "checked_at": checked if isinstance(checked, str) and checked else None,
                "stale_since": stale if isinstance(stale, str) and stale else generated,
            }
            rows = _keep_rows(_previous_rows(previous, kind, chamber), since)
        else:
            feed_success[name] = True
            sources[name] = {"checked_at": generated, "stale_since": None}
            rows = _keep_rows(parsed, since)
        rows_by_feed[name] = rows
    meetings: list[dict] = []
    calendars: list[dict] = []
    for name in FEEDS:
        kind, _chamber = _feed_parts(name)
        (meetings if kind == "meetings" else calendars).extend(rows_by_feed[name])
    bill_rows = scheduled_bills(bills, histories, since)
    placements = floor_placements(histories, since)
    hearings = build_today(meetings, bill_rows, _previous_posted(previous), today_text)
    try:
        log = _load_log(log_path)
        recent = recent_hearings(log["meetings"], bills, histories, today_text,
                                 transcripts=transcripts)
    except Exception as exc:
        print(f"schedule recent: {exc}", file=sys.stderr)
        recent = []
    payload = {
        "format": TODAY_FORMAT,
        "generated_at": generated,
        "sources": sources,
        "feeds": {"meetings": meetings, "calendars": calendars},
        "hearings": hearings,
        "recent": recent,
        "placements": placements,
    }
    _write_today(path, payload)
    _update_log(log_path, meetings, feed_success, today_text)
    stale_feeds = []
    for name in FEEDS:
        stamp = _parse_utc(sources[name].get("stale_since"))
        if stamp is not None and moment - stamp >= timedelta(hours=24):
            stale_feeds.append(name)
    return {"hearings": hearings, "recent": recent, "meetings": meetings, "calendars": calendars,
            "placements": placements, "failed": failed, "stale_feeds": sorted(stale_feeds)}
