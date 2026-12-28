"""The Senate's public video archive page, matched to meetings in the permanent hearing log.

The archive lists one row per recording of the current session. A recording is linked only when its
date and committee match a Senate meeting in the log; titles that are not committee recordings
(floor sessions, press conferences, joint hearings, commissions) are ignored. When the committee has
two notices that day the recording goes on both, marked shared: true, because the archive does not say
which notice it belongs to. A failed read keeps every stored link and records a failing-since stamp so
a long outage can be reported as stale.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
import html
from pathlib import Path
import re
import sys
import urllib.request

from atlas.sync.files import _write_if_changed
from atlas.sync.schedule import (
    CHICAGO,
    USER_AGENT,
    _field_text,
    _iso_day,
    _load_log,
    _parse_utc,
    _utc_moment,
    _utc_stamp,
)


ARCHIVE_URL = "https://senate.texas.gov/av-archive.php"
LOOK_BACK_DAYS = 14
TIMEOUT_SECONDS = 30
MAX_ARCHIVE_BYTES = 4 * 1024 * 1024
FAILING_KEY = "recordings_failing_since"
STALE_HOURS = 24

_TR = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.I | re.S)
_CELL = re.compile(r"<td\b([^>]*)>(.*?)</td>", re.I | re.S)
_TAG = re.compile(r"<[^>]*>")
_DIV = re.compile(r"<div\b[^>]*>(.*?)</div>", re.I | re.S)
_AV_PROG = re.compile(r"""class\s*=\s*["'][^"']*\bav-prog\b[^"']*["']""", re.I)
_HREF = re.compile(r"""href\s*=\s*(["'])(.*?)\1""", re.I | re.S)
_VID = re.compile(r"videoplayer\.php\?[^\"'<>\s]*?\bvid=(\d+)", re.I)
_ARCHIVE_HEADING = re.compile(r"<h1\b[^>]*>\s*Senate Audio/Video Archive\b", re.I)
_DATE_CELL = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_PART = re.compile(r"\s*\(Part\s+(I|II|III|IV|V|VI|VII|VIII|IX|X)\)\s*$", re.I)
_ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5,
          "VI": 6, "VII": 7, "VIII": 8, "IX": 9, "X": 10}
_ARCHIVE_TITLE = re.compile(r"^Senate (?:(Select|Special) )?(Committee|Subcommittee) on (.+)$")
_SUB_MARKER = re.compile(r"(?:s/c on|subcommittee on)\s+", re.I)
_MEETING_PREFIX = re.compile(r"^(?:Senate\s+)?(?:(?:Select|Special)\s+)?(?:Committee on\s+)?", re.I)


def fetch_archive(url: str) -> bytes:
    """Return the archive page body in one GET; raise ValueError over 4 MB. No retry."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        body = response.read(MAX_ARCHIVE_BYTES + 1)
    if len(body) > MAX_ARCHIVE_BYTES:
        raise ValueError(f"archive at {url} is larger than {MAX_ARCHIVE_BYTES} bytes")
    return body


def parse_archive(raw: bytes) -> list[dict]:
    """Parse the Senate archive page into recording rows.

    Each row is {date, title, vid, part, audio_only}. Rows without a date, an av-prog cell and a
    video link are skipped. The archive page with no player link at all is an empty list; any other
    page with no usable row raises ValueError.
    """
    text = raw.decode("utf-8", errors="replace")
    rows = []
    for match in _TR.finditer(text):
        row = _archive_row(match.group(1))
        if row is not None:
            rows.append(row)
    if not rows and ("videoplayer.php" in text.casefold() or not _ARCHIVE_HEADING.search(text)):
        raise ValueError("archive page has no usable recordings")
    return rows


def _clean(fragment: str) -> str:
    """Plain text of an HTML fragment: tags dropped, entities decoded, whitespace collapsed."""
    return " ".join(html.unescape(_TAG.sub(" ", fragment)).split())


def _archive_row(body: str) -> dict | None:
    """One recording row, or None when the table row is not a usable archive row."""
    cells = _CELL.findall(body)
    if not cells:
        return None
    day = _archive_day(_clean(cells[0][1]))
    if not day:
        return None
    program = next((inner for attrs, inner in cells if _AV_PROG.search(attrs)), None)
    if program is None:
        return None
    vid = _archive_vid(body)
    if vid is None:
        return None
    division = _DIV.search(program)
    note = _clean(division.group(1)) if division else ""
    title = _clean(_DIV.sub(" ", program))
    part = 0
    suffix = _PART.search(title)
    if suffix:
        part = _ROMAN[suffix.group(1).upper()]
        title = title[:suffix.start()].strip()
    audio_only = note.casefold().startswith("audio only")
    return {"date": day, "title": title, "vid": vid, "part": part, "audio_only": audio_only}


def _archive_day(text: str) -> str:
    """ISO day of a MM/DD/YYYY cell, or "" when the cell is not a real date."""
    match = _DATE_CELL.match(text)
    if not match:
        return ""
    try:
        return date(int(match.group(3)), int(match.group(1)), int(match.group(2))).isoformat()
    except ValueError:
        return ""


def _archive_vid(body: str) -> str | None:
    """Digits of the first videoplayer link in the row, or None."""
    for match in _HREF.finditer(body):
        found = _VID.search(html.unescape(match.group(2)))
        if found:
            return found.group(1)
    return None


def _normalise(value: str) -> str:
    """Committee name key: casefolded, "&" as "and", commas and extra spaces removed."""
    return " ".join(value.casefold().replace("&", "and").replace(",", " ").split())


def _archive_key(title: str) -> tuple[bool, str] | None:
    """(is_subcommittee, name) of a committee archive title; None for any other title."""
    match = _ARCHIVE_TITLE.fullmatch(title)
    if not match:
        return None
    return match.group(2) == "Subcommittee", _normalise(match.group(3))


def _meeting_key(committee: str) -> tuple[bool, str]:
    """(is_subcommittee, name) of a meeting's committee field."""
    text = committee
    last = None
    for match in _SUB_MARKER.finditer(text):
        last = match
    if last is not None:
        text = text[last.end():]
        is_sub = True
    else:
        is_sub = False
    return is_sub, _normalise(_MEETING_PREFIX.sub("", text, count=1))


def _considered(meeting: object) -> dict | None:
    """Meeting id, ISO date and committee of a linkable log entry; None when not linkable."""
    if not isinstance(meeting, dict):
        return None
    if _field_text(meeting.get("chamber")) != "Senate":
        return None
    meeting_id = _field_text(meeting.get("id"))
    day = _iso_day(meeting.get("date"))
    if not meeting_id or not day or meeting.get("withdrawn") is True:
        return None
    return {"id": meeting_id, "date": day, "committee": _field_text(meeting.get("committee"))}


def _add_once(items: list[str], seen: set[str], label: str) -> None:
    if label not in seen:
        seen.add(label)
        items.append(label)


def _video(row: dict) -> dict:
    part = row.get("part")
    return {"vid": _field_text(row.get("vid")), "part": part if isinstance(part, int) else 0,
            "audio_only": row.get("audio_only") is True}


def _dedupe_sort(videos: list[dict]) -> list[dict]:
    seen = set()
    kept = []
    for video in videos:
        if video["vid"] not in seen:
            seen.add(video["vid"])
            kept.append(video)
    kept.sort(key=lambda video: (video["part"], video["audio_only"], int(video["vid"])))
    return kept


def match_recordings(rows: list[dict], meetings: list[dict]) -> tuple[dict[str, list[dict]], dict]:
    """Match archive recording rows to log meetings; return (videos by meeting id, report).

    A recording that fits several notices goes on each, marked shared, and is listed as ambiguous.
    """
    targets: dict[tuple[str, bool, str], list[str]] = {}
    for meeting in meetings if isinstance(meetings, list) else []:
        entry = _considered(meeting)
        if entry is None:
            continue
        key = (entry["date"], *_meeting_key(entry["committee"]))
        ids = targets.setdefault(key, [])
        if entry["id"] not in ids:
            ids.append(entry["id"])
    linked: dict[str, list[dict]] = {}
    unmatched: list[str] = []
    ambiguous: list[str] = []
    seen_unmatched: set[str] = set()
    seen_ambiguous: set[str] = set()
    matched: set[str] = set()
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        title = _field_text(row.get("title"))
        identity = _archive_key(title)
        day = _iso_day(row.get("date"))
        if identity is None or not day:
            continue
        label = f"{day} {title}"
        ids = targets.get((day, *identity), [])
        if not ids:
            _add_once(unmatched, seen_unmatched, label)
            continue
        if not _field_text(row.get("vid")):
            continue
        if len(ids) > 1:
            _add_once(ambiguous, seen_ambiguous, label)
        for meeting_id in ids:
            video = _video(row)
            if len(ids) > 1:
                video["shared"] = True
            linked.setdefault(meeting_id, []).append(video)
            matched.add(video["vid"])
    videos = {meeting_id: _dedupe_sort(items) for meeting_id, items in linked.items()}
    return videos, {"matched": len(matched), "unmatched": unmatched, "ambiguous": ambiguous}


def _result(checked: bool, matched: int = 0, unmatched: list[str] | None = None,
            ambiguous: list[str] | None = None, failed: int = 0, stale: bool = False) -> dict:
    return {"checked": checked, "matched": matched, "unmatched": list(unmatched or []),
            "ambiguous": list(ambiguous or []), "failed": failed, "stale": stale}


def _stale(log: dict, moment: datetime) -> bool:
    stamp = _parse_utc(log.get(FAILING_KEY))
    return stamp is not None and moment - stamp >= timedelta(hours=STALE_HOURS)


def _drop_failure(log: dict) -> bool:
    if FAILING_KEY in log:
        del log[FAILING_KEY]
        return True
    return False


def _in_window(day: str, start: date, end: date) -> bool:
    return start.isoformat() <= day <= end.isoformat()


def sync_recordings(log_path: Path | str, now: datetime | None = None,
                    fetch: Callable[[str], bytes] = fetch_archive) -> dict:
    """Read the Senate archive once and attach matching video ids to Senate meetings in the log."""
    path = Path(log_path)
    if not path.exists():
        return _result(False)
    log = _load_log(path)
    moment = _utc_moment(now)
    today = moment.astimezone(CHICAGO).date()
    start = today - timedelta(days=LOOK_BACK_DAYS)
    meetings = log.get("meetings")
    meetings = meetings if isinstance(meetings, dict) else {}
    recent = []
    for entry in meetings.values():
        info = _considered(entry)
        if info is not None and _in_window(info["date"], start, today):
            recent.append(entry)
    if not recent:
        if _drop_failure(log):
            _write_if_changed(path, log)
        return _result(False)
    try:
        rows = parse_archive(fetch(ARCHIVE_URL))
        # Early in a session the list can be empty; once a recording has matched, an empty list is a fault.
        if not rows and any(isinstance(entry, dict) and entry.get("videos") for entry in meetings.values()):
            raise ValueError("archive page lists no recordings, but some were matched before")
    except Exception as exc:
        print(f"recordings: {exc}", file=sys.stderr)
        if FAILING_KEY not in log:
            log[FAILING_KEY] = _utc_stamp(moment)
        stale = _stale(log, moment)
        _write_if_changed(path, log)
        return _result(False, failed=1, stale=stale)
    rows = [row for row in rows if _in_window(row["date"], start, today)]
    videos, report = match_recordings(rows, recent)
    for meeting_id, items in videos.items():
        entry = meetings.get(meeting_id)
        if isinstance(entry, dict):
            entry["videos"] = items
    _drop_failure(log)
    _write_if_changed(path, log)
    return _result(True, matched=report["matched"], unmatched=report["unmatched"],
                   ambiguous=report["ambiguous"])
