"""Publish finished Senate hearing transcripts as public JSON pages and an index.

The caption worker stores one private transcript per video under CAPTIONS_DIR. This stage links
those recordings to Senate meetings in the permanent hearing log and publishes one page per
recording plus index.json. PUBLIC is the launch switch; while it is off every published file is
removed.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import stat
import sys

from atlas.common import bill_order
from atlas.sync.captions import _load_transcript
from atlas.sync.files import _load_json, _write_if_changed
from atlas.sync.schedule import (
    _field_text,
    _iso_day,
    _load_log,
    build_today,
    event_chamber,
    normalise,
    scheduled_bills,
)


PUBLIC = False  # launch switch; off removes published files
CAPTIONS_DIR = Path("/var/lib/texas-bill-captions")
PAGE_FORMAT = "texas-bill-transcript-v1"
INDEX_FORMAT = "texas-bill-transcripts-v1"

ROLL_UP_MS = 100
GAP_BREAK_MS = 4000
SOFT_BREAK_CHARS = 600
HARD_BREAK_CHARS = 1200

_MARKER = re.compile(r">{2,}")
_SENTENCE_END = re.compile("[.?!][\"'\u2018\u2019\u201c\u201d]?$")
_VID = re.compile(r"[0-9]{1,9}")
_PAGE_NAME = re.compile(r"([0-9]+)\.json")

BILLS_FORMAT = "texas-bill-transcript-bills-v1"

_BILL_ID = re.compile(r"[A-Z]+[0-9]+")
_REFERRAL = re.compile(
    r"(?:re-?)?referred\s+(?:directly\s+)?to\s+(?:the\s+)?(.+)", re.I | re.S)
_IGNORED_REFERRAL = re.compile(r"(?:subcommittee|committee)\b", re.I)

_ONES = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
_TEENS = ("ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen",
          "sixteen", "seventeen", "eighteen", "nineteen")
_TENS = ("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_CARDINAL_TENS = {word: (index + 2) * 10 for index, word in enumerate(_TENS)}
_CARDINAL_VALUES = {word: index + 1 for index, word in enumerate(_ONES)}
_CARDINAL_VALUES.update({word: index + 10 for index, word in enumerate(_TEENS)})
_CARDINAL_VALUES.update(_CARDINAL_TENS)
_WORD_NUMBER_PATTERN = (
    "(?:"
    + "|".join(word + r"(?:[-\s]+(?:" + "|".join(_ONES) + r"))?" for word in _TENS)
    + "|" + "|".join(_TEENS)
    + "|" + "|".join(_ONES)
    + ")"
)

_ORDINAL_ONES = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5,
    "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9,
}
_ORDINAL_TEENS = {
    "tenth": 10, "eleventh": 11, "twelfth": 12, "thirteenth": 13, "fourteenth": 14,
    "fifteenth": 15, "sixteenth": 16, "seventeenth": 17, "eighteenth": 18, "nineteenth": 19,
}
_ORDINAL_TENS = {
    "twentieth": 20, "thirtieth": 30, "fortieth": 40, "fiftieth": 50,
    "sixtieth": 60, "seventieth": 70, "eightieth": 80, "ninetieth": 90,
}
_ORDINAL_SINGLE_VALUES = {**_ORDINAL_ONES, **_ORDINAL_TEENS, **_ORDINAL_TENS}
_ORDINAL_COMPOUND = re.compile(
    r"(" + "|".join(_CARDINAL_TENS) + r")[-\s]+(" + "|".join(_ORDINAL_ONES) + r")\b",
    re.I)
_ORDINAL_SINGLE = re.compile(
    r"(" + "|".join(sorted(_ORDINAL_SINGLE_VALUES, key=len, reverse=True)) + r")\b", re.I)

_PREFIX_PATTERNS = (
    r"Senate\s+Concurrent\s+Resolution",
    r"House\s+Concurrent\s+Resolution",
    r"Senate\s+Joint\s+Resolution",
    r"House\s+Joint\s+Resolution",
    r"Senate\s+Resolution",
    r"House\s+Resolution",
    r"Senate\s+Bill",
    r"House\s+Bill",
    r"S\.\s*J\.\s*R\.",
    r"H\.\s*J\.\s*R\.",
    r"S\.\s*C\.\s*R\.",
    r"H\.\s*C\.\s*R\.",
    r"S\.\s*B\.",
    r"H\.\s*B\.",
    r"S\.\s*R\.",
    r"H\.\s*R\.",
    r"SJR", r"HJR", r"SCR", r"HCR", r"SB", r"HB", r"SR", r"HR",
)
_PREFIX_CODES = {
    "sb": "SB", "hb": "HB", "sjr": "SJR", "hjr": "HJR",
    "scr": "SCR", "hcr": "HCR", "sr": "SR", "hr": "HR",
    "senatebill": "SB", "housebill": "HB",
    "senatejointresolution": "SJR", "housejointresolution": "HJR",
    "senateconcurrentresolution": "SCR", "houseconcurrentresolution": "HCR",
    "senateresolution": "SR", "houseresolution": "HR",
}
_MENTION = re.compile(
    r"(?<![\w.])"
    r"(?P<prefix>" + "|".join(_PREFIX_PATTERNS) + r")"
    r"(?:\s+(?:No\.?|Number))?"
    r"\s+"
    r"(?P<number>(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)|" + _WORD_NUMBER_PATTERN + r")"
    r"(?![\w])",
    re.I)
_NUMBER_CONTINUES = re.compile(
    r"^\s*(?:-\s*)?(?:hundred|thousand|zero|oh|o|" + "|".join(_TENS + _TEENS + _ONES) + r")\b",
    re.I)


def _number_value(token: str) -> int | None:
    if token[:1] in "0123456789":
        value = int(token.replace(",", ""))
        return value if value > 0 else None
    value = 0
    for part in re.split(r"[-\s]+", token):
        part_value = _CARDINAL_VALUES.get(part.lower())
        if part_value is None:
            return None
        value += part_value
    return value if value > 0 else None


def _prefix_code(prefix: str) -> str:
    return _PREFIX_CODES.get(re.sub(r"[.\s]+", "", prefix.lower()), "")


def _mention_continues(rest: str) -> bool:
    if rest[:1] and rest[:1] in "0123456789":
        return True
    if re.match(r"^\.[0-9]", rest) or re.match(r"^-[0-9]", rest) or re.match(r"^,[0-9]", rest):
        return True
    return _NUMBER_CONTINUES.match(rest) is not None


def _ordinal_at(text: str) -> tuple[int, int] | None:
    numeric = re.match(r"([0-9]{1,3})(?:st|nd|rd|th)\b", text, re.I)
    if numeric:
        return int(numeric.group(1)), numeric.end()
    compound = _ORDINAL_COMPOUND.match(text)
    if compound:
        value = _CARDINAL_TENS[compound.group(1).lower()] + _ORDINAL_ONES[compound.group(2).lower()]
        return value, compound.end()
    single = _ORDINAL_SINGLE.match(text)
    if single:
        return _ORDINAL_SINGLE_VALUES[single.group(1).lower()], single.end()
    return None


def _names_another_legislature(rest: str) -> bool:
    rest = rest.lstrip()
    if rest.startswith(","):
        rest = rest[1:].lstrip()
    connector = re.match(r"(?:from\s+the|of\s+the|in\s+the|from)\b\s*", rest, re.I)
    if connector:
        rest = rest[connector.end():]
    article = re.match(r"the\b\s*", rest, re.I)
    if article:
        rest = rest[article.end():]
    if re.match(r"last\s+(?:(?:regular|called|legislative)\s+)?session\b", rest, re.I):
        return True
    ordinal = _ordinal_at(rest)
    if ordinal is None:
        return False
    value, consumed = ordinal
    tail = rest[consumed:]
    if not re.match(
            r"\s+(?:texas\s+)?(?:legislature|(?:(?:regular|called|legislative)\s+)?session)\b",
            tail, re.I):
        return False
    return value != 90


def _mentions_in_text(text: str) -> list[tuple[int, int, str]]:
    found = []
    for match in _MENTION.finditer(text):
        end = match.end()
        rest = text[end:]
        if _mention_continues(rest) or _names_another_legislature(rest):
            continue
        code = _prefix_code(match.group("prefix"))
        value = _number_value(match.group("number"))
        if not code or value is None:
            continue
        found.append((match.start(), end, code + str(value)))
    return found


def _utf16_offset(text: str, index: int) -> int:
    return sum(2 if ord(char) > 0xFFFF else 1 for char in text[:index])


def _page_mentions(paragraphs: list[dict], bill_ids: set[str]) -> list[list]:
    found = []
    if not bill_ids:
        return found
    for index, paragraph in enumerate(paragraphs):
        text = paragraph.get("text") if isinstance(paragraph, dict) else None
        if not isinstance(text, str):
            continue
        following = None
        if index + 1 < len(paragraphs):
            nxt = paragraphs[index + 1]
            following = nxt.get("text") if isinstance(nxt, dict) else None
        for start, end, bill_id in _mentions_in_text(text):
            if bill_id not in bill_ids:
                continue
            if (isinstance(following, str) and not text[end:].strip()
                    and _mention_continues(following.lstrip())):
                continue
            found.append([index, _utf16_offset(text, start),
                          _utf16_offset(text, end), bill_id])
    return found


def _page_bills(plan: list[dict], mentions: list[list], paragraphs: list[dict]) -> list[dict]:
    first: dict[str, int | None] = {}
    for index, _start, _end, bill_id in mentions:
        if bill_id not in first:
            paragraph = paragraphs[index] if isinstance(paragraphs[index], dict) else {}
            stamp = paragraph.get("t")
            first[bill_id] = stamp if isinstance(stamp, int) and not isinstance(stamp, bool) else None
    return [
        {"id": item["id"], "kind": item["kind"], "date": item["date"],
         "committee": item["committee"], "first": first.get(item["id"])}
        for item in sorted(plan, key=lambda bill: bill_order(bill["id"]))
    ]


def _referral_name(bill_id: str, histories: dict, day: str) -> str:
    info = histories.get(bill_id)
    events = info.get("events") if isinstance(info, dict) else None
    if not isinstance(events, list):
        return ""
    best_key = None
    best_name = ""
    for index, event in enumerate(events):
        if not isinstance(event, dict) or event_chamber(event.get("code")) != "Senate":
            continue
        event_day = _iso_day(event.get("date"))
        if not event_day or event_day > day:
            continue
        text = event.get("text")
        if not isinstance(text, str):
            continue
        match = _REFERRAL.fullmatch(text.strip())
        if not match:
            continue
        name = match.group(1).strip()
        if not name or _IGNORED_REFERRAL.match(name):
            continue
        key = (event_day, index)
        if best_key is None or key > best_key:
            best_key = key
            best_name = name
    return best_name


def _resolved_row(row: dict, histories: dict) -> dict:
    name = _referral_name(row["bill"], histories, row["date"])
    if not name or normalise(name) == normalise(row["committee"]):
        return row
    return dict(row, committee=name, subcommittee="")


def _meeting_inputs(log: dict) -> tuple[list[dict], dict[str, dict]]:
    meetings = log.get("meetings")
    if not isinstance(meetings, dict):
        return [], {}
    inputs = []
    entries = {}
    for key, entry in meetings.items():
        if not isinstance(entry, dict):
            continue
        if _field_text(entry.get("chamber")) != "Senate" or entry.get("withdrawn") is True:
            continue
        day = _iso_day(entry.get("date"))
        if not day:
            continue
        meeting_id = _field_text(entry.get("id")) or (key if isinstance(key, str) else "")
        inputs.append({"id": meeting_id, "chamber": "Senate", "date": day,
                       "committee": _field_text(entry.get("committee"))})
        entries[meeting_id] = entry
    return inputs, entries


def _candidate_key(entry: dict) -> tuple:
    return (entry["date"], 0 if entry["kind"] == "hearing" else 1, entry["committee"])


def _bill_plan(log: dict, bills: list, histories: dict) -> dict[str, list[dict]]:
    rows = [row for row in scheduled_bills(bills, histories, "") if row.get("chamber") == "Senate"]
    rows = [_resolved_row(row, histories) for row in rows]
    inputs, meetings = _meeting_inputs(log)
    groups = build_today(inputs, rows, {}, "")
    candidates: dict[str, dict[str, dict]] = {}
    for group in groups:
        if not group.get("meetings") or not group.get("bills"):
            continue
        for meeting in group["meetings"]:
            entry = meetings.get(meeting.get("id"))
            videos = entry.get("videos") if isinstance(entry, dict) else None
            if not isinstance(videos, list):
                continue
            day = _iso_day(entry.get("date")) or group.get("date")
            committee = _field_text(entry.get("committee"))
            for video in videos:
                if not isinstance(video, dict):
                    continue
                vid = video.get("vid")
                if not isinstance(vid, str) or _VID.fullmatch(vid) is None:
                    continue
                by_bill = candidates.setdefault(vid, {})
                for bill in group["bills"]:
                    bill_id = bill.get("id")
                    kind = bill.get("kind")
                    if not isinstance(bill_id, str) or not bill_id:
                        continue
                    if kind not in ("hearing", "meeting"):
                        continue
                    item = {"id": bill_id, "kind": kind, "date": day, "committee": committee}
                    existing = by_bill.get(bill_id)
                    if existing is not None:  # earliest meeting; a hearing wins over a meeting
                        kind = "hearing" if "hearing" in (kind, existing["kind"]) else "meeting"
                        item = dict(min(existing, item, key=_candidate_key), kind=kind)
                    by_bill[bill_id] = item
    return {vid: list(by_bill.values()) for vid, by_bill in candidates.items()}


def _page_bill_entry(raw: object) -> dict | None:
    if not isinstance(raw, dict):
        return None
    bill_id = raw.get("id")
    if not isinstance(bill_id, str) or _BILL_ID.fullmatch(bill_id) is None:
        return None
    kind = raw.get("kind")
    if kind not in ("hearing", "meeting"):
        return None
    date = raw.get("date")
    day = _iso_day(date)
    if not day:
        return None
    committee = raw.get("committee")
    if not isinstance(committee, str) or "first" not in raw:
        return None
    first = raw.get("first")
    if first is not None and (isinstance(first, bool) or not isinstance(first, int) or first < 0):
        return None
    return {"id": bill_id, "kind": kind, "date": day, "committee": committee, "first": first}


def _page_context(data: object, vid: str) -> dict | None:
    entry = _index_entry(data, vid)
    if entry is None:
        return None
    timing = data.get("timing")
    if not isinstance(timing, str):
        return None
    return {"part": entry["part"], "audio_only": entry["audio_only"], "timing": timing}


def _bills_payload(out_dir: Path) -> dict:
    rows_by_bill: dict[str, list[dict]] = {}
    for path in _direct_files(out_dir):
        match = _PAGE_NAME.fullmatch(path.name)
        if not match:
            continue
        vid = match.group(1)
        data = _load_json(path)
        context = _page_context(data, vid)
        if context is None:
            continue
        bills = data.get("bills")
        if not isinstance(bills, list):
            continue
        seen = set()
        for raw in bills:
            entry = _page_bill_entry(raw)
            if entry is None or entry["id"] in seen:
                continue
            seen.add(entry["id"])
            rows_by_bill.setdefault(entry["id"], []).append({
                "vid": vid,
                "date": entry["date"],
                "committee": entry["committee"],
                "part": context["part"],
                "audio_only": context["audio_only"],
                "timing": context["timing"],
                "first": entry["first"],
            })
    for rows in rows_by_bill.values():
        rows.sort(key=lambda row: (row["committee"],
                                   row["part"] if row["part"] is not None else 0, row["vid"]))
        rows.sort(key=lambda row: row["date"], reverse=True)
    return {"format": BILLS_FORMAT, "bills": rows_by_bill}


def _keep_old_links(out_dir: Path, vid: str, payload: dict) -> None:
    old = _load_json(out_dir / f"{vid}.json")
    if old.get("format") != PAGE_FORMAT or old.get("vid") != vid:
        return
    if old.get("paragraphs") != payload.get("paragraphs"):
        return
    for key in ("bills", "mentions"):
        if key in old:
            payload[key] = old[key]


def _warn_bills(reason: object) -> None:
    message = str(reason).replace("\n", " ")
    print(f"transcripts: bills: {message}", file=sys.stderr)


def _bill_input_state(log: dict, bills: object, histories: object) -> tuple[bool, dict[str, list[dict]]]:
    if bills is not None and not isinstance(bills, list):
        _warn_bills("bills is not a list")
        return False, {}
    if histories is not None and not isinstance(histories, dict):
        _warn_bills("histories is not a dict")
        return False, {}
    if bills is None or histories is None:
        return False, {}
    try:
        return True, _bill_plan(log, bills, histories)
    except Exception as exc:
        _warn_bills(exc)
        return False, {}


def _cue_items(cues: object) -> list:
    if isinstance(cues, (str, bytes, dict)):
        raise ValueError("cues must be a list")
    try:
        return list(cues)
    except TypeError as exc:
        raise ValueError("cues must be a list") from exc


def _checked_cue(cue: object) -> tuple[int, int, list[str]]:
    if not isinstance(cue, dict):
        raise ValueError("cue is not an object")
    start = cue.get("t")
    if isinstance(start, bool) or not isinstance(start, int) or start < 0:
        raise ValueError("cue t is not a non-negative integer")
    end = cue.get("end")
    if isinstance(end, bool) or not isinstance(end, int) or end < 0:
        raise ValueError("cue end is not a non-negative integer")
    text = cue.get("text")
    if not isinstance(text, str):
        raise ValueError("cue text is not a string")
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    return start, end, lines


def _overlap(previous: list[str], current: list[str]) -> int:
    for count in range(min(len(previous), len(current)), 0, -1):
        if previous[-count:] == current[:count]:
            return count
    return 0


def _breaks(text: str, gap: int | None, piece: str) -> bool:
    if _SENTENCE_END.search(text):
        if (gap is not None and gap >= GAP_BREAK_MS) or len(text) >= SOFT_BREAK_CHARS:
            return True
    return len(text) + 1 + len(piece) > HARD_BREAK_CHARS


class _ParagraphBuilder:
    def __init__(self) -> None:
        self.items: list[dict] = []
        self.current: dict | None = None
        self.pending = False

    def _close(self) -> None:
        if self.current is not None:
            self.items.append(self.current)
            self.current = None

    def _start(self, t: int, new: bool, text: str) -> None:
        self.current = {"t": t, "new": new, "text": text}

    def _add_text(self, t: int, gap: int | None, piece: str) -> None:
        if self.pending:
            self._close()
            self.pending = False
            self._start(t, True, piece)
        elif self.current is None:
            self._start(t, False, piece)
        elif _breaks(self.current["text"], gap, piece):
            self._close()
            self._start(t, False, piece)
        else:
            self.current["text"] += " " + piece

    def _marker(self) -> None:
        self._close()
        self.pending = True

    def add_cue(self, t: int, gap: int | None, text: str) -> None:
        pieces = _MARKER.split(text)
        for index, raw in enumerate(pieces):
            piece = raw.strip()
            if index == 0:
                if piece:
                    self._add_text(t, gap, piece)
            elif piece:
                self._marker()
                self.pending = False
                self._start(t, True, piece)
            else:
                self._marker()

    def finish(self) -> list[dict]:
        self._close()
        return self.items


def paragraphs(cues: object) -> list[dict]:
    checked = [_checked_cue(cue) for cue in _cue_items(cues)]
    builder = _ParagraphBuilder()
    previous_end: int | None = None
    previous_lines: list[str] | None = None
    for start, end, lines in checked:
        gap = None if previous_end is None else start - previous_end
        original = lines
        if previous_end is not None and start - previous_end <= ROLL_UP_MS:
            dropped = _overlap(previous_lines or [], lines)
            if dropped:
                lines = lines[dropped:]
        previous_end = end
        previous_lines = original
        text = " ".join(lines)
        if text:
            builder.add_cue(start, gap, text)
    return builder.finish()


def _direct_files(out_dir: Path) -> list[Path]:
    try:
        with os.scandir(out_dir) as scanner:
            return [Path(entry.path) for entry in scanner
                    if entry.is_file(follow_symlinks=False)]
    except (FileNotFoundError, NotADirectoryError):
        return []


def _ensure_out_dir(out_dir: Path) -> None:
    if out_dir.is_dir():
        return
    out_dir.mkdir(mode=0o755, parents=True, exist_ok=True)
    if os.name != "nt":
        os.chmod(out_dir, 0o755)


def _set_mode(path: Path, mode: int = 0o644) -> None:
    if os.name == "nt":
        return
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        return
    if stat.S_IMODE(info.st_mode) != mode:
        os.chmod(path, mode)


def _write_page(path: Path, payload: dict) -> bool:
    changed = _write_if_changed(path, payload)
    _set_mode(path, 0o644)
    return changed


def _counts(public: bool) -> dict:
    return {"public": public, "listed": 0, "published": 0, "unchanged": 0,
            "removed": 0, "invalid": 0, "vids": []}


def _unpublish(out_dir: Path) -> dict:
    counts = _counts(False)
    files = _direct_files(out_dir)
    by_name = {path.name: path for path in files}
    index = by_name.pop("index.json", None)
    if index is not None:
        index.unlink()
    bills = by_name.pop("bills.json", None)
    if bills is not None:
        bills.unlink()
    removed = 0
    for name, path in by_name.items():
        if _PAGE_NAME.fullmatch(name):
            path.unlink()
            removed += 1
    counts["removed"] = removed
    return counts


def _meeting_link(entry: object) -> dict | None:
    if not isinstance(entry, dict):
        return None
    if _field_text(entry.get("chamber")) != "Senate":
        return None
    if entry.get("withdrawn") is True:
        return None
    day = _iso_day(entry.get("date"))
    if not day:
        return None
    return {"date": day, "committee": _field_text(entry.get("committee"))}


def _part_of(value: object) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return 0


def _recordings(log: dict) -> dict[str, dict]:
    meetings = log.get("meetings")
    meetings = meetings if isinstance(meetings, dict) else {}
    found: dict[str, dict] = {}
    for entry in meetings.values():
        meeting = _meeting_link(entry)
        if meeting is None:
            continue
        videos = entry.get("videos")
        if not isinstance(videos, list):
            continue
        for video in videos:
            if not isinstance(video, dict):
                continue
            vid = video.get("vid")
            if not isinstance(vid, str) or _VID.fullmatch(vid) is None:
                continue
            record = found.setdefault(vid, {"meetings": set(), "parts": set(),
                                            "audio_only": False})
            record["meetings"].add((meeting["date"], meeting["committee"]))
            record["parts"].add(_part_of(video.get("part")))
            if video.get("audio_only") is True:
                record["audio_only"] = True
    for record in found.values():
        record["meetings"] = [
            {"date": day, "committee": committee}
            for day, committee in sorted(record["meetings"])
        ]
        parts = record["parts"]
        only = next(iter(parts)) if len(parts) == 1 else 0
        record["part"] = only if only > 0 else None
    return found


def _transcript_present(rec_dir: Path) -> bool:
    try:
        return "transcript.json" in os.listdir(rec_dir)
    except (FileNotFoundError, NotADirectoryError):
        return False


def _page_from_transcript(vid: str, record: dict, rec_dir: Path) -> dict:
    transcript = _load_transcript(rec_dir, vid)
    if transcript is None:
        raise ValueError("transcript is incomplete or unreadable")
    timing = transcript.get("timing")
    if timing not in ("exact", "file"):
        raise ValueError("timing is not exact or file")
    duration = transcript.get("duration_ms")
    if isinstance(duration, bool) or not isinstance(duration, int) or duration < 0:
        raise ValueError("duration_ms is not a non-negative integer")
    items = paragraphs(transcript.get("cues"))
    if not items:
        raise ValueError("transcript has no paragraphs")
    "".join(item["text"] for item in items).encode("utf-8")  # a lone surrogate must not stop the run at write time
    return {
        "format": PAGE_FORMAT,
        "vid": vid,
        "meetings": record["meetings"],
        "part": record["part"],
        "audio_only": record["audio_only"],
        "timing": timing,
        "duration_ms": duration,
        "collected_at": transcript.get("collected_at"),
        "paragraphs": items,
    }


def _warn_invalid(vid: str, reason: object) -> None:
    message = str(reason).replace("\n", " ")
    print(f"transcripts: {vid}: {message}", file=sys.stderr)


def _index_entry(data: object, vid: str) -> dict | None:
    if not isinstance(data, dict) or data.get("format") != PAGE_FORMAT:
        return None
    if data.get("vid") != vid:
        return None
    meetings = data.get("meetings")
    if not isinstance(meetings, list) or not meetings:
        return None
    clean_meetings = []
    for meeting in meetings:
        if not isinstance(meeting, dict):
            return None
        day = meeting.get("date")
        committee = meeting.get("committee")
        if not isinstance(day, str) or not _iso_day(day) or not isinstance(committee, str):
            return None
        clean_meetings.append({"date": day, "committee": committee})
    part = data.get("part")
    if part is not None:
        if isinstance(part, bool) or not isinstance(part, int) or part <= 0:
            return None
    audio_only = data.get("audio_only")
    if not isinstance(audio_only, bool):
        return None
    duration = data.get("duration_ms")
    if isinstance(duration, bool) or not isinstance(duration, int) or duration < 0:
        return None
    return {"vid": vid, "meetings": clean_meetings, "part": part,
            "audio_only": audio_only, "duration_ms": duration}


def _newest_date(entry: dict) -> str:
    return max(meeting["date"] for meeting in entry["meetings"])


def _index_tail(entry: dict) -> tuple:
    newest = _newest_date(entry)
    committee = min(meeting["committee"] for meeting in entry["meetings"]
                    if meeting["date"] == newest)
    part = entry["part"] if entry["part"] is not None else 0
    return committee, part, entry["vid"]


def _collect_index(out_dir: Path, wanted: set[str]) -> tuple[list[dict], dict[str, Path]]:
    pages: dict[str, Path] = {}
    for path in _direct_files(out_dir):
        match = _PAGE_NAME.fullmatch(path.name)
        if match:
            pages[match.group(1)] = path
    entries = []
    for vid in sorted(wanted):
        path = pages.get(vid)
        if path is None:
            continue
        entry = _index_entry(_load_json(path), vid)
        if entry is not None:
            entries.append(entry)
    entries.sort(key=_index_tail)
    entries.sort(key=_newest_date, reverse=True)
    return entries, pages


def publish_transcripts(log_path, captions_dir, out_dir, public=PUBLIC,
                        bills=None, histories=None) -> dict:
    public = bool(public)
    out = Path(out_dir)
    if not public:
        return _unpublish(out)
    path = Path(log_path)
    try:
        os.stat(path)
    except FileNotFoundError:
        raise RuntimeError(f"hearing log not found: {path}") from None
    log = _load_log(path)
    captions = Path(captions_dir)
    os.listdir(captions)
    recordings = _recordings(log)
    has_bills, plans = _bill_input_state(log, bills, histories)
    _ensure_out_dir(out)
    counts = _counts(True)
    for vid in sorted(recordings):
        record = recordings[vid]
        rec_dir = captions / vid
        try:
            present = _transcript_present(rec_dir)
        except OSError as exc:
            counts["invalid"] += 1
            _warn_invalid(vid, exc)
            continue
        if not present:
            continue
        try:
            payload = _page_from_transcript(vid, record, rec_dir)
        except Exception as exc:
            counts["invalid"] += 1
            _warn_invalid(vid, exc)
            continue
        if has_bills:
            plan = plans.get(vid, [])
            mentions = _page_mentions(payload["paragraphs"], {bill["id"] for bill in plan})
            entries = _page_bills(plan, mentions, payload["paragraphs"])
            if entries:
                payload["bills"] = entries
            if mentions:
                payload["mentions"] = mentions
        else:
            _keep_old_links(out, vid, payload)
        if _write_page(out / f"{vid}.json", payload):
            counts["published"] += 1
        else:
            counts["unchanged"] += 1
    wanted = set(recordings)
    entries, pages = _collect_index(out, wanted)
    index_payload = {"format": INDEX_FORMAT, "transcripts": entries}
    _write_page(out / "index.json", index_payload)
    removed = 0
    for vid, page_path in pages.items():
        if vid not in wanted:
            page_path.unlink()
            removed += 1
    counts["removed"] = removed
    counts["listed"] = len(entries)
    counts["vids"] = sorted(entry["vid"] for entry in entries)
    if has_bills or (out / "bills.json").is_file():
        _write_page(out / "bills.json", _bills_payload(out))
    return counts


def published_vids(out_dir) -> set[str]:
    data = _load_json(Path(out_dir) / "index.json")
    if data.get("format") != INDEX_FORMAT:
        return set()
    transcripts = data.get("transcripts")
    if not isinstance(transcripts, list):
        return set()
    vids = set()
    for entry in transcripts:
        if isinstance(entry, dict):
            vid = entry.get("vid")
            if isinstance(vid, str) and _VID.fullmatch(vid):
                vids.add(vid)
    return vids
