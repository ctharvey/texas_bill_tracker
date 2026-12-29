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

from atlas.sync.captions import _load_transcript
from atlas.sync.files import _load_json, _write_if_changed
from atlas.sync.schedule import _field_text, _iso_day, _load_log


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


def publish_transcripts(log_path, captions_dir, out_dir, public=PUBLIC) -> dict:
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
