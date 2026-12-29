"""Captions of a Senate recording: player page, playlists and caption files read into a transcript.

The caption track of a recording arrives as HLS subtitles: the player page names a master playlist,
the master names the English subtitle playlist, and that playlist lists the caption files with
their lengths. Each caption file carries its own clock, so a cue sits at its own time minus one
offset for the whole recording. A cue cut by a file boundary repeats in the next file, and the two
halves are joined here again. The parsers are pure: bytes in, plain data out, and a ValueError for
anything the parser does not understand. The collector fetches those documents and caption files,
resumes unfinished parts, and publishes a finished transcript atomically beside a deterministic
archive of the originals; a lock keeps runs apart and a blocked host pauses every request.
"""
from collections.abc import Callable, Iterable, Iterator
import contextlib
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
import gzip
import hashlib
import html
import http.client
import io
import json
import os
from pathlib import Path
import re
import shutil
import tarfile
import time
import traceback
import urllib.error
import urllib.request
from urllib.parse import urljoin, urlsplit

from atlas.sync.files import _atomic_write, _load_json, _write_if_changed
from atlas.sync.schedule import (
    LOG_FORMAT,
    USER_AGENT,
    _field_text,
    _iso_day,
    _load_log,
    _parse_utc,
    _utc_moment,
    _utc_stamp,
)

MAX_PLAYLIST_FILES = 12000
MAX_FILE_NAME = 100
JOIN_GAP_MS = 2
MAX_CLOCK_SPREAD_MS = 50
EXACT_SPREAD_MS = 1000

TRANSCRIPT_FORMAT = "texas-bill-captions-v1"
PLAYER_URL = "https://senate.texas.gov/videoplayer.php?vid={vid}&lang=en"
TIMEOUT_SECONDS = 30
MAX_PAGE_BYTES = 1024 * 1024
MAX_PLAYLIST_BYTES = 4 * 1024 * 1024
MAX_CAPTION_BYTES = 16 * 1024
MAX_ERROR_BYTES = 4 * 1024
REQUEST_GAP_SECONDS = 1.0
DEFAULT_BUDGET_SECONDS = 3000
BLOCK_DELAY = timedelta(hours=24)
BLOCK_SLACK = timedelta(minutes=5)
ALERT_DELAY = timedelta(hours=24)
ALERT_PENDING_LIMIT = 50
COMPLETE_DELAY = timedelta(hours=24)
UNFINISHED_DELAY = timedelta(hours=3)
MISSING_DELAY = timedelta(hours=24)
FAILED_DELAY = timedelta(hours=6)
FAILED_MAX_DELAY = timedelta(hours=48)
REFUSED_DELAY = timedelta(hours=48)
NO_CAPTIONS_DELAY = timedelta(hours=24)
NO_CAPTIONS_DAYS = 7
CAPTION_DAYS = 14
FAILURE_STOP = 3
STUCK_FAILURES = 4
GIVE_UP_DAYS = 14
GIVE_UP_FAILURES = 5

_EXM3U = "#EXTM3U"
_MEDIA_TAG = "#EXT-X-MEDIA:"
_EXTINF = "#EXTINF:"
_ENDLIST = "#EXT-X-ENDLIST"
_FORBIDDEN_TAGS = frozenset({
    "#EXT-X-DISCONTINUITY",
    "#EXT-X-BYTERANGE",
    "#EXT-X-GAP",
    "#EXT-X-KEY",
    "#EXT-X-MAP",
})

_VID = re.compile(r"[0-9]{1,9}")
_SOURCE = re.compile(r"[0-9a-fA-F]{16}")
_CLOUDFRONT_HOST = re.compile(r"[a-z0-9]+\.cloudfront\.net")
_MASTER_URL = re.compile(
    r"https://[a-z0-9]+\.cloudfront\.net/([0-9]{1,9})/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.m3u8")
_VIDEO_TAG = re.compile(r"<video\b", re.I)
_HTML_ATTR = re.compile(
    r"""([A-Za-z_:][-A-Za-z0-9_:.]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]*)))?""")
_M3U_ATTR = re.compile(r'([A-Za-z0-9-]+)=("[^"]*"|[^,]*)')
_MEDIA_NAME = re.compile(r"[A-Za-z0-9_-]+\.m3u8")
_VTT_NAME = re.compile(r"[A-Za-z0-9_-]+\.vtt")
_WEBVTT = re.compile(r"WEBVTT(?:[ \t].*)?")
_IGNORED_BLOCK = re.compile(r"(?:NOTE(?:[ \t].*)?|STYLE[ \t]*)")
_STAMP = r"(?:[0-9]{2,4}:)?[0-9]{2}:[0-9]{2}\.[0-9]{3}"
_DURATION = re.compile(r"[0-9]{1,9}(?:\.[0-9]*)?")
_TIMING = re.compile(rf"(?P<start>{_STAMP})[ \t]*-->[ \t]*(?P<end>{_STAMP})(?:[ \t].*)?")
_STAMP_PARTS = re.compile(r"(?:([0-9]{2,4}):)?([0-9]{2}):([0-9]{2})\.([0-9]{3})")
_VTT_TAG = re.compile(
    r"<(?:/?(?:v|i|b|u|c|ruby|rt|lang)(?:\.[^\s.<>]+)*(?:[ \t][^<>]*)?"
    rf"|{_STAMP})>",
    re.I,
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Redirect handler that refuses every redirect instead of following it."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _FetchError(Exception):
    """A failed fetch, carrying the HTTP status when the server gave one.

    absent is True when the caption host said the file is not there, which it does with a 403.
    """

    def __init__(self, status: int | None, detail: str = "", absent: bool = False):
        super().__init__(detail or (f"HTTP {status}" if status is not None else "request failed"))
        self.status = status
        self.absent = absent


class _LockBusy(Exception):
    """The run lock under out is held by another run."""


class _Blocked(Exception):
    """A response signalled that this host must be left alone for a day."""


class _BudgetStop(Exception):
    """The run time budget is used up."""


def _absent_file(url: str, error: urllib.error.HTTPError) -> bool:
    """True when a 403 from the caption host is its storage reply for a file that does not exist."""
    if error.code != 403 or _CLOUDFRONT_HOST.fullmatch(urlsplit(url).hostname or "") is None:
        return False
    try:
        return b"<Code>AccessDenied</Code>" in error.read(MAX_ERROR_BYTES)
    except (AttributeError, OSError, http.client.HTTPException, ValueError):
        return False


def _opener() -> urllib.request.OpenerDirector:
    """Opener with the redirect handler that refuses redirects."""
    return urllib.request.build_opener(_NoRedirect())


def _allowed_url(url: str) -> bool:
    """True for an https URL on senate.texas.gov or a single-label cloudfront.net host."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme != "https" or parts.username or parts.password or port is not None:
        return False
    host = parts.hostname or ""
    return host == "senate.texas.gov" or _CLOUDFRONT_HOST.fullmatch(host) is not None


def fetch(url: str, limit: int) -> bytes:
    """Return one body from an allowed https host; raise ValueError over limit or for another URL."""
    if not _allowed_url(url):
        raise ValueError(f"refusing url: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with _opener().open(request, timeout=TIMEOUT_SECONDS) as response:
        body = response.read(limit + 1)
        if len(body) > limit:
            raise ValueError(f"body at {url} is larger than {limit} bytes")
        if getattr(response, "length", None):
            raise ValueError(f"body at {url} was cut short")
    return body


def parse_player(raw: bytes, vid: str) -> dict:
    """Master playlist URL and live flag from the player page of recording vid."""
    if not _VID.fullmatch(vid):
        raise ValueError(f"not a recording id: {vid!r}")
    attrs = _video_attrs(raw.decode("utf-8", errors="replace"))
    if attrs is None:
        raise ValueError("player page has no my-video tag")
    url = attrs.get("data-src", "")
    match = _MASTER_URL.fullmatch(url)
    if match is None or match.group(1) != vid:
        raise ValueError(f"unusable video source: {url!r}")
    return {"master": url, "live": attrs.get("data-live") == "1"}


def parse_master(raw: bytes) -> str | None:
    """Playlist name of the English subtitle track in a master playlist; None when it lists none."""
    for line in _playlist_lines(raw):
        if not line.startswith(_MEDIA_TAG):
            continue
        attrs = _m3u_attributes(line[len(_MEDIA_TAG):])
        if attrs.get("TYPE", "").upper() != "SUBTITLES":
            continue
        language = attrs.get("LANGUAGE", "").lower()
        if language != "en" and not language.startswith("en-"):
            continue
        name = attrs.get("URI", "")
        if not _MEDIA_NAME.fullmatch(name) or len(name) > MAX_FILE_NAME:
            raise ValueError(f"unusable subtitle playlist name: {name!r}")
        return name
    return None


def parse_playlist(raw: bytes) -> dict:
    """File names, durations in ms and the finished flag of a subtitle media playlist."""
    files: list[str] = []
    durations: list[int] = []
    seen: set[str] = set()
    ended = False
    pending: int | None = None
    for line in _playlist_lines(raw)[1:]:
        if not line:
            continue
        if line.startswith("#"):
            tag = line.split(":", 1)[0].upper()
            if tag in _FORBIDDEN_TAGS:
                raise ValueError(f"unsupported playlist tag: {tag}")
            if tag == _ENDLIST:
                ended = True
            elif line.startswith(_EXTINF):
                if pending is not None:
                    raise ValueError("EXTINF without a caption file after it")
                pending = _duration_ms(line[len(_EXTINF):])
            continue
        if pending is None:
            raise ValueError(f"caption file without EXTINF: {line!r}")
        if not _VTT_NAME.fullmatch(line) or len(line) > MAX_FILE_NAME:
            raise ValueError(f"unusable caption file name: {line!r}")
        if line in seen:
            raise ValueError(f"caption file listed twice: {line!r}")
        seen.add(line)
        files.append(line)
        durations.append(pending)
        pending = None
        if len(files) > MAX_PLAYLIST_FILES:
            raise ValueError(f"playlist lists more than {MAX_PLAYLIST_FILES} caption files")
    if pending is not None:
        raise ValueError("EXTINF without a caption file after it")
    if ended and not files:
        raise ValueError("finished playlist lists no caption files")
    return {"files": files, "durations": durations, "ended": ended}


def parse_vtt(raw: bytes) -> list[dict]:
    """Cues of one WebVTT caption file as start and end ms and plain text."""
    lines = _lines(_utf8(raw))
    if not _WEBVTT.fullmatch(lines[0]):
        raise ValueError("caption file does not start with WEBVTT")
    blocks = _blocks(lines)
    cues = _block_cues(blocks[0][1:])  # a cue may follow the header with no blank line
    for block in blocks[1:]:
        if _IGNORED_BLOCK.fullmatch(block[0]):
            _check_ignored(block)
            continue
        cues.extend(_block_cues(block))
    return cues


def join_cues(files: list[list[dict]], durations: list[int]) -> dict:
    """Join parsed caption files into one transcript in video time.

    Returns the timing mode, the clock offset in ms and the cues with video-time t and end. The
    mode is "exact" or "approximate" when one offset fits every file within
    EXACT_SPREAD_MS, and "file" when the files disagree enough that each is placed by its duration
    alone. A cue cut by a file boundary is joined with its repeat in the next file.
    """
    pos = _positions(durations)
    bounds = _bounds(files, pos)
    if bounds is None:
        return {"timing": "exact", "offset_ms": None, "cues": []}
    timing, offset = _mode(*bounds)
    cues: list[dict] = []
    run: dict | None = None
    for index, items in enumerate(files):
        for number, cue in enumerate(items):
            piece = _place(cue, index, pos, offset)
            if _continues(run, cue, index, number, pos, timing, offset):
                run["end"] = piece["end"]
                run["file"] = index
                run["last"] = number == len(items) - 1
                run["raw_end"] = cue["end"]
                continue
            run = {"t": piece["t"], "end": piece["end"], "text": cue["text"],
                   "file": index, "last": number == len(items) - 1, "raw_end": cue["end"]}
            cues.append(run)
    return {"timing": timing, "offset_ms": offset,
            "cues": [{"t": cue["t"], "end": cue["end"], "text": cue["text"]} for cue in cues]}


def _video_attrs(text: str) -> dict[str, str] | None:
    """Attributes of the page's <video id="my-video"> tag, or None when the page has none."""
    for match in _VIDEO_TAG.finditer(text):
        parsed = _tag_attributes(text, match.end())
        if parsed is not None and parsed.get("id") == "my-video":
            return parsed
    return None


def _tag_attributes(text: str, pos: int) -> dict[str, str] | None:
    """Attribute values of the tag at pos up to its closing ">"; None when the tag never closes."""
    attrs: dict[str, str] = {}
    while pos < len(text):
        char = text[pos]
        if char == ">":
            return attrs
        if char.isspace() or char == "/":
            pos += 1
            continue
        match = _HTML_ATTR.match(text, pos)
        if match is None:
            return None
        quoted = match.group(2) if match.group(2) is not None else match.group(3)
        value = quoted if quoted is not None else match.group(4)
        attrs.setdefault(match.group(1).lower(), html.unescape(value or ""))
        pos = match.end()
    return None


def _playlist_lines(raw: bytes) -> list[str]:
    """Stripped lines of an M3U8 document; refuses a body that is not one."""
    lines = [line.strip() for line in _lines(_utf8(raw))]
    if not lines or not lines[0].startswith(_EXM3U):
        raise ValueError("playlist does not start with #EXTM3U")
    return lines


def _m3u_attributes(body: str) -> dict[str, str]:
    """NAME=value pairs of a playlist tag line; commas inside quoted values are kept."""
    attrs: dict[str, str] = {}
    for match in _M3U_ATTR.finditer(body):
        quoted = match.group(2)
        value = quoted[1:-1] if quoted.startswith('"') else quoted.strip()
        attrs.setdefault(match.group(1).upper(), value)
    return attrs


def _duration_ms(body: str) -> int:
    """Milliseconds of an EXTINF duration field; rejects anything not a plain positive number."""
    value = body.split(",", 1)[0].strip()
    if _DURATION.fullmatch(value) is None:
        raise ValueError(f"unusable EXTINF duration: {value!r}")
    seconds = Decimal(value)
    if seconds <= 0:
        raise ValueError(f"unusable EXTINF duration: {value!r}")
    millis = int((seconds * 1000).to_integral_value(rounding=ROUND_HALF_UP))
    if millis <= 0:
        raise ValueError(f"EXTINF duration is under a millisecond: {value!r}")
    return millis


def _utf8(raw: bytes) -> str:
    """Text of a caption document: strict UTF-8, a leading BOM dropped."""
    text = raw.decode("utf-8")
    return text[1:] if text.startswith("\ufeff") else text


def _lines(text: str) -> list[str]:
    """Lines of a document, CRLF and bare CR folded to LF."""
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _blocks(lines: list[str]) -> list[list[str]]:
    """Blocks of a caption document, split on truly empty lines only."""
    blocks: list[list[str]] = []
    current: list[str] = []
    for line in lines:
        if line:
            current.append(line)
        elif current:
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    return blocks


def _check_ignored(block: list[str]) -> None:
    """Refuse an ignored block holding a timing line after a whitespace-only line."""
    spaced = False
    for line in block:
        if not line.strip():
            spaced = True
        elif spaced and "-->" in line:
            raise ValueError(f"cue timing inside an ignored block: {line!r}")


def _block_cues(block: list[str]) -> list[dict]:
    """Cues of one block; lines before a timing line are cue ids and are skipped."""
    cues: list[dict] = []
    cue: dict | None = None
    for line in block:
        if cue is None:
            if "-->" in line:
                cue = _timing(line)
        elif "-->" in line and re.match(_STAMP, line.strip()):
            _add_cue(cues, cue)
            cue = _timing(line)
        else:
            cue["text"].append(line)
    if cue is not None:
        _add_cue(cues, cue)
    return cues


def _timing(line: str) -> dict:
    """Start, end and empty text of a cue read from its timing line."""
    stripped = line.strip()
    match = _TIMING.fullmatch(stripped)
    if match is None:
        raise ValueError(f"unusable cue timing: {stripped!r}")
    start = _milliseconds(match.group("start"))
    end = _milliseconds(match.group("end"))
    if end < start:
        raise ValueError(f"cue ends before it starts: {stripped!r}")
    return {"start": start, "end": end, "text": []}


def _milliseconds(stamp: str) -> int:
    """Milliseconds of a WebVTT timestamp; hours are optional, two to four digits."""
    match = _STAMP_PARTS.fullmatch(stamp)
    if match is None:
        raise ValueError(f"unusable timestamp: {stamp!r}")
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2))
    seconds = int(match.group(3))
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + int(match.group(4))


def _add_cue(cues: list[dict], cue: dict) -> None:
    """Append a finished cue, unless its text is empty."""
    text = _cue_text(cue["text"])
    if text:
        cues.append({"start": cue["start"], "end": cue["end"], "text": text})


def _cue_text(lines: list[str]) -> str:
    """Plain cue text: WebVTT tags dropped, entities decoded, each line stripped."""
    parts = [html.unescape(_VTT_TAG.sub("", line)).strip() for line in lines]
    return "\n".join(part for part in parts if part)


def _positions(durations: list[int]) -> list[int]:
    """Start of each file in video time; the final entry is the end of the last file."""
    pos = [0]
    for duration in durations:
        pos.append(pos[-1] + duration)
    return pos


def _bounds(files: list[list[dict]], pos: list[int]) -> tuple[int, int] | None:
    """(low, high) of the recording clock over files that have cues; None when none has."""
    low: int | None = None
    high: int | None = None
    for index, items in enumerate(files):
        if not items:
            continue
        tail = items[-1]["end"] - pos[index + 1]
        head = items[0]["start"] - pos[index]
        low = tail if low is None else max(low, tail)
        high = head if high is None else min(high, head)
    if low is None or high is None:
        return None
    return low, high


def _mode(low: int, high: int) -> tuple[str, int | None]:
    """Timing mode and clock offset in ms from the two bounds over files that have cues."""
    if low - high > MAX_CLOCK_SPREAD_MS:
        return "file", None
    offset = (low + high) // 2
    return ("exact" if high - low <= EXACT_SPREAD_MS else "approximate"), offset


def _place(cue: dict, index: int, pos: list[int], offset: int | None) -> dict:
    """Video-time start and end of one cue, never negative."""
    if offset is None:
        return {"t": max(0, pos[index]), "end": max(0, pos[index + 1])}
    return {"t": max(0, cue["start"] - offset), "end": max(0, cue["end"] - offset)}


def _continues(run: dict | None, cue: dict, index: int, number: int, pos: list[int],
               timing: str, offset: int | None) -> bool:
    """True when a cue is the repeat of a cue cut by the boundary before its file."""
    if run is None or number != 0 or not run["last"] or run["file"] != index - 1:
        return False
    if run["text"] != cue["text"] or abs(cue["start"] - run["raw_end"]) > JOIN_GAP_MS:
        return False
    if timing == "exact" and offset is not None:
        return abs(cue["start"] - (offset + pos[index])) <= MAX_CLOCK_SPREAD_MS
    return True


_RECHECK_DELAY = {
    "no_captions": NO_CAPTIONS_DELAY,
    "unfinished": UNFINISHED_DELAY,
    "missing_file": MISSING_DELAY,
    "failed": FAILED_DELAY,
    "refused": REFUSED_DELAY,
}
_FAILURE_STATUSES = frozenset({"missing_file", "failed", "refused"})
_REPORT_KEYS = {
    "partial": "partial",
    "unfinished": "unfinished",
    "no_captions": "no_captions",
    "missing_file": "missing",
    "failed": "failed",
    "refused": "refused",
}


def _empty_report() -> dict:
    return {"complete": [], "partial": [], "missing": [], "failed": [], "refused": [],
            "no_captions": [], "unfinished": [], "kept": [], "errors": [],
            "blocked": None, "stopped": None, "skipped_until": None, "stuck": [],
            "gave_up": [], "no_log": None, "requests": 0}


def _outcome(status: str, have: int = 0, files: int = 0, note: str = "",
             collected_at: datetime | None = None, new: bool = False,
             originals: str | None = None, rejected: str | None = None,
             kept: bool = False, repeat: bool = False) -> dict:
    """One recording's actual result together with the counts and note for state.json."""
    return {"status": status, "have": have, "files": files, "note": note,
            "collected_at": collected_at, "new": new, "originals": originals,
            "rejected": rejected, "kept": kept, "repeat": repeat}


def _originals_name(source: str) -> str:
    return f"captions-{source}.tar.gz"


def _load_alerts(path: Path) -> dict:
    """Saved alerts; an unreadable file, a wrong type or a bad stamp reads as empty."""
    empty = {"last_alert": None, "pending": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty
    if not isinstance(data, dict):
        return empty
    pending = data.get("pending", [])
    if not isinstance(pending, list) or not all(isinstance(text, str) for text in pending):
        return empty
    last = _parse_utc(data.get("last_alert"))
    if data.get("last_alert") is not None and last is None:
        return empty
    return {"last_alert": last, "pending": list(pending)}


def _notice_body(text: str) -> str:
    """Notice text without its leading UTC stamp, so the same news is spotted."""
    stamp, sep, rest = text.partition(" ")
    if sep and _parse_utc(stamp) is not None:
        return rest
    return text


def _add_pending(pending: list[str], stamp: str, body: str) -> None:
    """Add one lasting notice to pending unless the same text is already pending."""
    if any(_notice_body(entry) == body for entry in pending):
        return
    pending.append(f"{stamp} {body}")


def _text_size(cues: list[dict]) -> int:
    """Total characters of cue text."""
    return sum(len(cue.get("text", "")) for cue in cues)


def _source_id(master: str, playlist_url: str, raw: bytes) -> str:
    """First 16 hex of sha256 over master URL, subtitle playlist URL and playlist bytes."""
    text = f"{master}\n{playlist_url}\n".encode("utf-8")
    return hashlib.sha256(text + raw).hexdigest()[:16]


def _tar_bytes(playlist_name: str, playlist_raw: bytes, names: list[str],
               originals: list[bytes]) -> bytes:
    """Deterministic gzip of the caption originals in playlist order plus the playlist."""
    buffer = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", mtime=0, fileobj=buffer) as gz:
        with tarfile.open(fileobj=gz, mode="w", format=tarfile.USTAR_FORMAT) as tar:
            for name, data in list(zip(names, originals)) + [(playlist_name, playlist_raw)]:
                info = tarfile.TarInfo(name)
                info.size = len(data)
                info.mtime = 0
                info.mode = 0o644
                info.uid = 0
                info.gid = 0
                info.uname = ""
                info.gname = ""
                tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _write_durable(path: Path, data: bytes) -> None:
    """Write bytes to <name>.tmp, flush and sync them, then replace the target."""
    temp = path.with_name(path.name + ".tmp")
    with temp.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)


def _write_tar(path: Path, data: bytes) -> None:
    """Write the originals archive atomically; different originals already there are kept under another name."""
    old = path.read_bytes() if path.is_file() else b""
    if old == data:
        return
    if old:
        digest = hashlib.sha256(old).hexdigest()[:12]
        _write_durable(path.with_name(path.name.replace(".tar.gz", f"-{digest}.tar.gz")), old)
    _write_durable(path, data)


def _write_transcript(path: Path, payload: dict) -> None:
    """Write transcript.json atomically in canonical JSON, unless it is unchanged."""
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    data = (text + "\n").encode("utf-8")
    if path.is_file() and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_durable(path, data)


def _write_state(path: Path, payload: dict) -> None:
    """Write state.json atomically."""
    _write_if_changed(path, payload)


def _remove_tmp(directory: Path) -> None:
    for path in directory.rglob("*.tmp"):
        if path.is_file():
            path.unlink()


def _write_probe(directory: Path) -> None:
    """Write and remove a small .tmp file in directory; an OSError means writes are refused."""
    path = directory / "writable.tmp"
    path.write_bytes(b"ok")
    path.unlink()


def _drop_parts(rec_dir: Path, source: str) -> None:
    """Remove the parts folder of one source when it is there."""
    parts = rec_dir / f"parts-{source}"
    if parts.is_dir():
        shutil.rmtree(parts)


def _cleanup_finished(rec_dir: Path, originals: str) -> None:
    """Drop every parts folder; original archives are never deleted."""
    for path in rec_dir.iterdir():
        if path.is_dir() and path.name.startswith("parts-"):
            shutil.rmtree(path)
    _remove_tmp(rec_dir)


def _cleanup_existing(rec_dir: Path, source: str, originals: str) -> None:
    """Clean leftovers beside a valid transcript without touching another source's parts."""
    _remove_tmp(rec_dir)
    _drop_parts(rec_dir, source)


def _drop_other_parts(rec_dir: Path, source: str) -> None:
    """Remove parts folders of every other source once the current playlist has ended."""
    keep = f"parts-{source}"
    for path in rec_dir.glob("parts-*"):
        if path.is_dir() and path.name != keep:
            shutil.rmtree(path)


def _load_transcript(rec_dir: Path, vid: str) -> dict | None:
    """The finished transcript when every completeness condition holds, else None."""
    data = _load_json(rec_dir / "transcript.json")
    source = data.get("source")
    if data.get("format") != TRANSCRIPT_FORMAT or data.get("vid") != vid:
        return None
    if not isinstance(source, str) or _SOURCE.fullmatch(source) is None:
        return None
    originals = _originals_name(source)
    if data.get("originals") != originals:
        return None
    archive = rec_dir / originals
    if not archive.is_file() or archive.stat().st_size == 0:
        return None
    if _parse_utc(data.get("collected_at")) is None:
        return None
    return data


def _saved_text_size(rec_dir: Path, vid: str) -> int | None:
    """Text size of the transcript.json on disk, even when its archive is lost; None without one."""
    data = _load_json(rec_dir / "transcript.json")
    cues = data.get("cues")
    if data.get("format") != TRANSCRIPT_FORMAT or data.get("vid") != vid or not isinstance(cues, list):
        return None
    return _text_size([cue for cue in cues if isinstance(cue, dict)])


def _read_state(path: Path) -> dict | None:
    """State when it is structurally usable, else None so the recording is checked now."""
    data = _load_json(path)
    if not isinstance(data.get("status"), str):
        return None
    if "next_check" not in data:
        return None
    next_check = data["next_check"]
    if next_check is not None and _parse_utc(next_check) is None:
        return None
    return data


def _due(state: dict | None, transcript: dict | None, now: datetime) -> bool:
    """True when this recording should be checked at now."""
    if state is None:
        return True
    if state["status"] == "complete" and transcript is None:
        return True
    next_check = state["next_check"]
    if next_check is None:
        return False
    stamp = _parse_utc(next_check)
    return stamp is not None and now >= stamp


def _first_checked(state: dict | None, now: datetime) -> tuple[str, datetime]:
    if state is not None:
        stamp = _parse_utc(state.get("first_checked"))
        if stamp is not None:
            return _utc_stamp(stamp), stamp
    return _utc_stamp(now), now


def _state_failures(state: dict | None) -> int:
    if state is None:
        return 0
    value = state.get("failures")
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return 0


def _window(now: datetime, delay: timedelta, anchor: datetime, days: int) -> str | None:
    """A next check after delay while now is under days past anchor, else never."""
    if now - anchor < timedelta(days=days):
        return _utc_stamp(now + delay)
    return None


def _part_ok(path: Path) -> bool:
    """True when the part exists and parses as a caption file."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return False
    try:
        parse_vtt(raw)
    except ValueError:
        return False
    return True


def _error_note(error: _FetchError, label: str) -> str:
    if error.absent:
        return f"{label}: not there yet (HTTP {error.status})"
    if error.status is not None:
        return f"{label}: HTTP {error.status}"
    return f"{label}: {error}"


def _unexpected_note(error: Exception) -> str:
    """Note of an unexpected exception, capped so a long message cannot flood state.json."""
    return f"unexpected error: {type(error).__name__}: {error}"[:200]


def _candidates(log_path: Path, vids: Iterable[str] | None) -> list[str]:
    """Recording ids in collection order; an explicit vids list replaces the hearing log."""
    if vids is not None:
        selected = []
        seen = set()
        for value in vids:
            vid = value if isinstance(value, str) else str(value) if isinstance(value, int) else ""
            if _VID.fullmatch(vid) and vid not in seen:
                seen.add(vid)
                selected.append(vid)
        return selected
    if not log_path.exists():
        return []
    log = _load_log(log_path)
    if log.get("format") != LOG_FORMAT:
        raise RuntimeError(f"not a {LOG_FORMAT} hearing log: {log_path}")
    by_vid: dict[str, str] = {}
    for entry in log["meetings"].values():
        if not isinstance(entry, dict) or entry.get("withdrawn") is True:
            continue
        if _field_text(entry.get("chamber")) != "Senate":
            continue
        day = _iso_day(entry.get("date"))
        videos = entry.get("videos")
        if not isinstance(videos, list):
            continue
        for video in videos:
            if not isinstance(video, dict):
                continue
            vid = video.get("vid")
            if not isinstance(vid, str) or not _VID.fullmatch(vid):
                continue
            if vid not in by_vid or day > by_vid[vid]:
                by_vid[vid] = day
    return sorted(by_vid, key=lambda vid: (by_vid[vid], int(vid)), reverse=True)


class _Collector:
    """One locked run: checks the block, walks the candidates and builds the report."""

    def __init__(self, log_path: Path, out: Path, now: datetime | None,
                 fetch: Callable[[str, int], bytes], sleep: Callable[[float], None],
                 clock: Callable[[], float], budget_seconds: float):
        self.log_path = log_path
        self.out = out
        self.fetch = fetch
        self.sleep = sleep
        self.clock = clock
        self.budget = float(budget_seconds)
        self.clock_start = clock()
        self.base_now = _utc_moment(now)
        self.requests = 0
        self.last_start: float | None = None
        self.ignore_wait = False
        self.report = _empty_report()
        self.saved = 0
        self.reached = False
        self.found_replacing: bool | None = None
        self.absent_cause = False
        self.previous_rejected: str | None = None
        self.previous_replacing = False
        self.context: dict | None = None

    def alerts(self, vids: Iterable[str] | None) -> dict:
        """Fill in alert and notices of the finished report and save alerts.json."""
        self.report["notices"] = []
        if vids is not None:
            self.report["alert"] = self._explicit_alert()
            return self.report
        if self.report.get("skipped_until"):  # a skipped run keeps the pending notices
            self.report["alert"] = False
            return self.report
        path = self.out / "alerts.json"
        saved = _load_alerts(path)
        now = self.moment()
        stamp = _utc_stamp(now)
        pending = saved["pending"]
        self._lasting_notices(pending, stamp)
        pending[:] = pending[-ALERT_PENDING_LIMIT:]
        passing = self._passing_notices(stamp)
        last = saved["last_alert"]
        due = last is None or last > now or now - last >= ALERT_DELAY
        worth = bool(pending) or bool(passing)
        self.report["alert"] = worth and (due or bool(self.report.get("blocked")))
        if self.report["alert"]:
            self.report["notices"] = pending + passing
            last, pending = now, []
        self._save_alerts(path, last, pending)
        return self.report

    def _explicit_alert(self) -> bool:
        """True when an explicit vids run has something to report."""
        return bool(self.report["failed"] or self.report["missing"] or self.report["refused"]
                    or self.report["errors"] or self.report["blocked"]
                    or self.report["stopped"] or self.report["kept"])

    def _passing_notices(self, stamp: str) -> list[str]:
        """Notices worth saying in this run only; a new block says so at once."""
        if self.report.get("blocked"):
            return [f"{stamp} blocked: {self.report['blocked']}"]
        if self.report.get("stopped"):
            return ["stopped by failures"]
        return []

    def _lasting_notices(self, pending: list[str], stamp: str) -> None:
        """Add the news of this run that outlives it to pending, once each."""
        for vid in self.report["stuck"]:
            _add_pending(pending, stamp, f"{vid}: stuck")
        for vid in self.report["gave_up"]:
            _add_pending(pending, stamp, f"{vid}: gave up")
        for vid in self.report["kept"]:
            _add_pending(pending, stamp, f"{vid}: kept older transcript")
        for entry in self.report["errors"]:
            _add_pending(pending, stamp, entry)

    def _save_alerts(self, path: Path, last: datetime | None, pending: list[str]) -> None:
        """Save alerts.json; a refused write must not hide a notice worth saying."""
        payload = {"last_alert": None if last is None else _utc_stamp(last),
                   "pending": list(pending)}
        try:
            _write_if_changed(path, payload)
        except OSError:
            pass

    def run(self, vids: Iterable[str] | None) -> dict:
        self._clean_out_tmp()
        done = self._preblocked()
        if done is not None:
            return done
        _write_probe(self.out)
        self.ignore_wait = vids is not None
        if vids is None and not self.log_path.exists():
            self.report["no_log"] = str(self.log_path)
        candidates = _candidates(self.log_path, vids)
        if vids is None:
            candidates = self._scheduled(candidates)
        streak = 0
        for vid in candidates:
            if self._elapsed() >= self.budget:
                break
            try:
                outcome = self._record(vid)
            except _Blocked as exc:
                self.report["blocked"] = str(exc)
                break
            except _BudgetStop:
                raise
            except Exception as exc:
                outcome = self._unexpected(vid, exc)
            if outcome is None:
                continue
            status = outcome["status"]
            if status == "partial":
                break
            if self.absent_cause:
                continue
            if status == "failed":
                streak += 1
                if streak >= FAILURE_STOP:
                    self.report["stopped"] = "failures"
                    break
            else:
                streak = 0
        self.report["requests"] = self.requests
        return self.report

    def _scheduled(self, vids: list[str]) -> list[str]:
        """Due recordings first: fresh ones in log order, then failing ones oldest check first."""
        now = self.moment()
        fresh: list[str] = []
        failing: list[tuple[float, str]] = []
        waiting: list[str] = []
        for vid in vids:
            try:
                rec_dir = self.out / vid
                state = _read_state(rec_dir / "state.json")
                transcript = _load_transcript(rec_dir, vid)
                due = _due(state, transcript, now)
                failures = _state_failures(state)
                checked = _parse_utc(state.get("checked_at")) if state else None
            except Exception:
                fresh.append(vid)
                continue
            if not due:
                waiting.append(vid)
            elif failures == 0:
                fresh.append(vid)
            else:
                failing.append((checked.timestamp() if checked else float("-inf"), vid))
        failing.sort(key=lambda item: item[0])
        return fresh + [vid for _, vid in failing] + waiting

    def moment(self) -> datetime:
        return self.base_now + timedelta(seconds=self.clock() - self.clock_start)

    def _elapsed(self) -> float:
        return self.clock() - self.clock_start

    def _clean_out_tmp(self) -> None:
        for path in self.out.glob("*.tmp"):
            if path.is_file():
                path.unlink()

    def _preblocked(self) -> dict | None:
        path = self.out / "run.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            return self._malformed_block()
        if not isinstance(data, dict):
            return self._malformed_block()
        until = _parse_utc(data.get("blocked_until"))
        if until is None:
            return self._malformed_block()
        moment = self.moment()
        if until > moment + BLOCK_DELAY + BLOCK_SLACK:
            return self._malformed_block()
        if moment < until:
            self.report["skipped_until"] = _utc_stamp(until)
            self.report["requests"] = self.requests
            return self.report
        return None

    def _malformed_block(self) -> dict:
        moment = self.moment()
        reason = "unreadable run.json"
        _write_if_changed(self.out / "run.json", {
            "blocked_reason": reason,
            "blocked_until": _utc_stamp(moment + BLOCK_DELAY),
        })
        self.report["blocked"] = reason
        self.report["requests"] = self.requests
        return self.report

    def _block(self, status: int, url: str) -> None:
        moment = self.moment()
        reason = f"HTTP {status} from {url}"
        try:
            _write_if_changed(self.out / "run.json", {
                "blocked_reason": reason,
                "blocked_until": _utc_stamp(moment + BLOCK_DELAY),
            })
        except OSError:
            pass  # the refusal still stands when run.json cannot be written
        raise _Blocked(reason)

    def _maybe_block(self, error: _FetchError, url: str) -> None:
        if error.status in (403, 429) and not error.absent:
            self._block(error.status, url)

    def _space(self) -> None:
        if self.last_start is None:
            self.sleep(REQUEST_GAP_SECONDS)
            return
        wait = REQUEST_GAP_SECONDS - (self.clock() - self.last_start)
        if wait > 0:
            self.sleep(wait)

    def _request(self, url: str, limit: int) -> bytes:
        if self._elapsed() >= self.budget:
            raise _BudgetStop()
        self._space()
        if self._elapsed() >= self.budget:
            raise _BudgetStop()
        self.last_start = self.clock()
        self.requests += 1
        try:
            return self.fetch(url, limit)
        except urllib.error.HTTPError as exc:
            raise _FetchError(exc.code, absent=_absent_file(url, exc)) from exc
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as exc:
            raise _FetchError(None, str(exc)) from exc

    def _record(self, vid: str) -> dict | None:
        context = self._begin(vid)
        rec_dir = context["rec_dir"]
        transcript = _load_transcript(rec_dir, vid)
        context["transcript"] = transcript
        state = _read_state(rec_dir / "state.json")
        context["state"] = state
        now = self.moment()
        if not self.ignore_wait and not _due(state, transcript, now):
            if transcript is not None:  # best effort; nothing is being attempted
                with contextlib.suppress(OSError):
                    _cleanup_existing(rec_dir, transcript["source"], transcript["originals"])
            return None
        self._start_attempt(state)
        first_stamp = _first_checked(state, now)[0]
        context.update(first=first_stamp, started=True)
        if transcript is not None:  # only when due: a failing cleanup then backs off
            _cleanup_existing(rec_dir, transcript["source"], transcript["originals"])
        try:
            outcome = self._attempt(vid, rec_dir, transcript)
        except _BudgetStop:
            outcome = _outcome("partial", note="budget")
        except _Blocked as exc:
            self._save_refused(context, str(exc))
            raise
        self._finish(vid, rec_dir, transcript, outcome, state, first_stamp)
        return outcome

    def _begin(self, vid: str) -> dict:
        """Fresh per-recording context, so a refusal or a crash can still save its result."""
        self.context = {"vid": vid, "rec_dir": self.out / vid, "transcript": None,
                        "state": None, "first": _utc_stamp(self.moment()), "started": False}
        return self.context

    def _save_refused(self, context: dict, reason: str) -> None:
        """Save a refused result; a failed save must not hide the block."""
        try:
            self._finish(context["vid"], context["rec_dir"], context["transcript"],
                         _outcome("refused", note=reason), context["state"], context["first"])
        except Exception:
            pass  # the block itself still ends the run

    def _unexpected(self, vid: str, error: Exception) -> dict:
        """A failed result for an unexpected exception, saved when the disk allows it."""
        note = _unexpected_note(error)
        traceback.print_exception(type(error), error, error.__traceback__)
        self.report["errors"].append(f"{vid}: {note}")
        outcome = _outcome("failed", note=note)
        context = self.context
        if context is None or context["vid"] != vid:
            context = self._begin(vid)
        if not context["started"]:
            self._start_attempt(context["state"])
        try:
            self._finish(vid, context["rec_dir"], context["transcript"], outcome,
                         context["state"], context["first"])
        except Exception:
            self.report["failed"].append(vid)
        return outcome

    def _start_attempt(self, state: dict | None) -> None:
        """Reset the facts one attempt gathers about the recording before it runs."""
        self.saved = 0
        self.reached = False
        self.found_replacing = None
        self.absent_cause = False
        self.previous_rejected = self._state_rejected(state)
        self.previous_replacing = state is not None and state.get("replacing") is True

    def _state_stamp(self, state: dict | None, key: str) -> datetime | None:
        """A UTC stamp field of the saved state; absent or malformed reads as none."""
        if state is None:
            return None
        return _parse_utc(state.get(key))

    def _state_rejected(self, state: dict | None) -> str | None:
        """The rejected source id of the saved state; absent or malformed reads as none."""
        if state is None:
            return None
        value = state.get("rejected")
        if isinstance(value, str) and _SOURCE.fullmatch(value) is not None:
            return value
        return None

    def _attempt(self, vid: str, rec_dir: Path, transcript: dict | None) -> dict:
        outcome, info = self._probe(vid, rec_dir)
        if outcome is not None:
            return outcome
        if transcript is not None:
            self.found_replacing = info["source"] != transcript.get("source")
            if not self.found_replacing:
                count = len(info["playlist"]["files"])
                return _outcome("complete", have=count, files=count, note="unchanged",
                                new=False)
        if self.previous_rejected is not None and info["source"] == self.previous_rejected:
            self.found_replacing = False
            count = len(info["playlist"]["files"])
            return self._rejected_outcome(info, transcript, _saved_text_size(rec_dir, vid), count,
                                          repeat=True)
        return self._parts(vid, rec_dir, info, transcript)

    def _probe(self, vid: str, rec_dir: Path) -> tuple[dict | None, dict | None]:
        page_url = PLAYER_URL.format(vid=vid)
        try:
            raw = self._request(page_url, MAX_PAGE_BYTES)
        except _BudgetStop:
            return _outcome("partial", note="budget"), None
        except _FetchError as error:
            self._maybe_block(error, page_url)
            return _outcome("failed", note=_error_note(error, "player page")), None
        try:
            player = parse_player(raw, vid)
        except ValueError as exc:
            return _outcome("failed", note=f"bad player page: {exc}"), None
        if player["live"]:
            return _outcome("unfinished", note="live"), None
        master = player["master"]
        try:
            raw = self._request(master, MAX_PLAYLIST_BYTES)
        except _BudgetStop:
            return _outcome("partial", note="budget"), None
        except _FetchError as error:
            self._maybe_block(error, master)
            self.absent_cause = error.absent
            return _outcome("failed", note=_error_note(error, "master")), None
        try:
            name = parse_master(raw)
        except ValueError as exc:
            return _outcome("failed", note=f"bad master: {exc}"), None
        if name is None:
            return _outcome("no_captions", note="no English subtitles"), None
        playlist_url = urljoin(master, name)
        try:
            raw = self._request(playlist_url, MAX_PLAYLIST_BYTES)
        except _BudgetStop:
            return _outcome("partial", note="budget"), None
        except _FetchError as error:
            self._maybe_block(error, playlist_url)
            self.absent_cause = error.absent
            return _outcome("failed", note=_error_note(error, "subtitle playlist")), None
        try:
            playlist = parse_playlist(raw)
        except ValueError as exc:
            return _outcome("failed", note=f"bad playlist: {exc}"), None
        source = _source_id(master, playlist_url, raw)
        if not playlist["ended"]:
            return _outcome("unfinished", files=len(playlist["files"]),
                            note="playlist not finished"), None
        _drop_other_parts(rec_dir, source)
        info = {"master": master, "playlist_url": playlist_url, "playlist_name": name,
                "playlist_raw": raw, "playlist": playlist, "source": source}
        return None, info

    def _parts(self, vid: str, rec_dir: Path, info: dict, old: dict | None) -> dict:
        self.reached = True
        files = info["playlist"]["files"]
        durations = info["playlist"]["durations"]
        count = len(files)
        parts_dir = rec_dir / f"parts-{info['source']}"
        have = 0
        for name in files:
            if _part_ok(parts_dir / name):
                have += 1
                continue
            url = urljoin(info["playlist_url"], name)
            try:
                raw = self._request(url, MAX_CAPTION_BYTES)
            except _BudgetStop:
                return _outcome("partial", have=have, files=count, note="budget")
            except _FetchError as error:
                self._maybe_block(error, url)
                if error.absent or error.status == 404:
                    return self._missing_file(info, have, count, name)
                return _outcome("failed", have=have, files=count,
                                note=_error_note(error, name))
            try:
                parse_vtt(raw)
            except ValueError as exc:
                return _outcome("failed", have=have, files=count,
                                note=f"bad caption file {name}: {exc}")
            parts_dir.mkdir(parents=True, exist_ok=True)
            _atomic_write(parts_dir / name, raw)
            self.saved += 1
            have += 1
        try:
            originals: list[bytes] = []
            parsed: list[list[dict]] = []
            for name in files:
                raw = (parts_dir / name).read_bytes()
                parsed.append(parse_vtt(raw))
                originals.append(raw)
            joined = join_cues(parsed, durations)
        except ValueError as exc:
            return _outcome("failed", have=have, files=count, note=f"bad captions: {exc}")
        originals_name = _originals_name(info["source"])
        archive = _tar_bytes(info["playlist_name"], info["playlist_raw"], files, originals)
        rec_dir.mkdir(parents=True, exist_ok=True)
        _write_tar(rec_dir / originals_name, archive)
        size = _text_size(joined["cues"])
        old_size = _saved_text_size(rec_dir, vid)
        if not joined["cues"] or (old_size is not None and size * 5 < old_size * 4):
            return self._rejected_outcome(info, old, old_size, count, repeat=False)
        collected_at = self.moment()
        transcript = {
            "format": TRANSCRIPT_FORMAT,
            "vid": vid,
            "source": info["source"],
            "master": info["master"],
            "originals": originals_name,
            "collected_at": _utc_stamp(collected_at),
            "files": count,
            "duration_ms": sum(durations),
            "timing": joined["timing"],
            "offset_ms": joined["offset_ms"],
            "cues": joined["cues"],
        }
        _write_transcript(rec_dir / "transcript.json", transcript)
        return _outcome("complete", have=count, files=count, note="finished",
                        collected_at=collected_at, new=True, originals=originals_name)

    def _rejected_outcome(self, info: dict, old: dict | None, old_size: int | None, count: int,
                          repeat: bool) -> dict:
        """Result for a caption list that is empty or much shorter than the old transcript."""
        if old_size is not None:
            note = "kept older transcript: new captions are empty or much shorter"
            # Without its archive the kept transcript is not "complete": that would be due every run.
            return _outcome("no_captions" if old is None else "complete", have=count, files=count,
                            note=note, rejected=info["source"], kept=not repeat, repeat=repeat)
        return _outcome("no_captions", have=count, files=count,
                        note="caption files are empty", rejected=info["source"],
                        repeat=repeat)

    def _missing_file(self, info: dict, have: int, count: int, name: str) -> dict:
        url = info["playlist_url"]
        try:
            raw = self._request(url, MAX_PLAYLIST_BYTES)
        except _BudgetStop:
            return _outcome("partial", have=have, files=count, note="budget")
        except _FetchError as error:
            self._maybe_block(error, url)
            self.absent_cause = error.absent
            return _outcome("failed", have=have, files=count,
                            note=_error_note(error, "subtitle playlist"))
        try:
            parse_playlist(raw)
        except ValueError as exc:
            return _outcome("failed", have=have, files=count, note=f"bad playlist: {exc}")
        if raw != info["playlist_raw"]:
            return _outcome("unfinished", have=have, files=count, note="caption list changed")
        return _outcome("missing_file", have=have, files=count,
                        note=f"missing caption file: {name}")

    def _finish(self, vid: str, rec_dir: Path, transcript: dict | None, outcome: dict,
                state: dict | None, first_stamp: str) -> None:
        now = self.moment()
        status = outcome["status"]
        recheck = transcript is not None
        note = outcome["note"]
        if outcome["new"]:
            rejected = None
        elif outcome["rejected"] is not None:
            rejected = outcome["rejected"]
        else:
            rejected = self.previous_rejected
        replacing = self._replacing_after(outcome, recheck)
        uncaptioned = self._uncaptioned_after(status, state, now)
        failures = _state_failures(state)
        failing_since = self._state_stamp(state, "failing_since")
        gave_up = False
        if status in _FAILURE_STATUSES:
            rule = self._failure(status, state, now)
            failures, failing_since = rule["failures"], rule["failing_since"]
            gave_up = rule["gave_up"]
            next_check = self._failure_next(rule, transcript, replacing, now)
        else:
            if status != "partial" or self.saved:
                failures, failing_since = 0, None
            next_check = self._next_check(status, outcome, transcript, recheck,
                                          replacing, uncaptioned, now)
        state_status = "complete" if recheck else status
        if recheck and status != "complete":
            note = f"recheck: {status} ({note})" if note else f"recheck: {status}"
        _write_state(rec_dir / "state.json", {
            "status": state_status,
            "first_checked": first_stamp,
            "checked_at": _utc_stamp(now),
            "next_check": next_check,
            "failures": failures,
            "have": outcome["have"],
            "files": outcome["files"],
            "note": note,
            "failing_since": None if failing_since is None else _utc_stamp(failing_since),
            "uncaptioned_since": None if uncaptioned is None else _utc_stamp(uncaptioned),
            "replacing": replacing,
            "rejected": rejected,
        })
        if status == "complete" and outcome["new"]:
            _cleanup_finished(rec_dir, outcome["originals"])
        elif outcome["rejected"] is not None:
            _drop_parts(rec_dir, outcome["rejected"])
        self._report(vid, status, outcome, failures, gave_up)

    def _failure(self, status: str, state: dict | None, now: datetime) -> dict:
        """The failure rule: the streak count, its start, the delay and whether to give up."""
        previous = _state_failures(state)
        since = self._state_stamp(state, "failing_since")
        if self.saved:
            previous, since = 0, None
        failures = previous + 1
        since = since or now
        gave_up = failures >= GIVE_UP_FAILURES and now - since >= timedelta(days=GIVE_UP_DAYS)
        return {"failures": failures, "failing_since": since, "gave_up": gave_up,
                "delay": self._failure_delay(status, failures)}

    def _failure_delay(self, status: str, failures: int) -> timedelta:
        """Wait after the failures-th failure: failed doubles up to 48h, the rest hold."""
        delay = _RECHECK_DELAY[status]
        if status != "failed":
            return delay
        return min(delay * 2 ** max(failures - 1, 0), FAILED_MAX_DELAY)

    def _failure_next(self, rule: dict, transcript: dict | None, replacing: bool,
                      now: datetime) -> str | None:
        """Next check after a failure: the rule's delay, inside the recheck window if any."""
        if rule["gave_up"]:
            return None
        if transcript is not None and not replacing:
            anchor = _parse_utc(transcript.get("collected_at")) or now
            return _window(now, rule["delay"], anchor, CAPTION_DAYS)
        return _utc_stamp(now + rule["delay"])

    def _next_check(self, status: str, outcome: dict, transcript: dict | None, recheck: bool,
                    replacing: bool, uncaptioned: datetime | None,
                    now: datetime) -> str | None:
        """Next check for an outcome that is not a failure."""
        anchor = now
        if outcome["collected_at"] is not None:
            anchor = outcome["collected_at"]
        elif recheck:
            anchor = _parse_utc(transcript.get("collected_at")) or now
        if status == "complete":
            return _window(now, COMPLETE_DELAY, anchor, CAPTION_DAYS)
        if status == "partial":
            if recheck and not replacing:
                return _window(now, timedelta(0), anchor, CAPTION_DAYS)
            return _utc_stamp(now)
        if status == "unfinished":
            delay = _RECHECK_DELAY["unfinished"]
            if recheck and not replacing:
                return _window(now, delay, anchor, CAPTION_DAYS)
            return _utc_stamp(now + delay)
        delay = _RECHECK_DELAY["no_captions"]
        if recheck:
            if replacing:
                return _utc_stamp(now + delay)
            return _window(now, delay, anchor, CAPTION_DAYS)
        if uncaptioned is not None and now - uncaptioned >= timedelta(days=NO_CAPTIONS_DAYS):
            return None
        return _utc_stamp(now + delay)

    def _uncaptioned_after(self, status: str, state: dict | None,
                           now: datetime) -> datetime | None:
        """The unbroken no-captions streak: set, kept or cleared by this outcome."""
        previous = self._state_stamp(state, "uncaptioned_since")
        if status == "no_captions":
            return previous or now
        if status in ("complete", "unfinished"):
            return None
        if self.reached:  # a partial or failed attempt that got to the caption files
            return None
        return previous

    def _replacing_after(self, outcome: dict, recheck: bool) -> bool:
        """Whether a replacement is still pending after this outcome."""
        if outcome["rejected"] is not None:
            return False
        if not recheck or outcome["new"] or outcome["status"] == "complete":
            return False
        if self.found_replacing is not None:
            return self.found_replacing
        return self.previous_replacing

    def _report(self, vid: str, status: str, outcome: dict, failures: int,
                gave_up: bool) -> None:
        if not outcome["repeat"]:
            if outcome["kept"]:
                self.report["kept"].append(vid)
            elif status == "complete":
                if outcome["new"]:
                    self.report["complete"].append(vid)
            else:
                self.report[_REPORT_KEYS[status]].append(vid)
        if status in _FAILURE_STATUSES and failures == STUCK_FAILURES:
            self.report["stuck"].append(vid)
        if gave_up:
            self.report["gave_up"].append(vid)


@contextlib.contextmanager
def _lock(out: Path | str) -> Iterator[None]:
    """Hold the non-blocking run lock under out; raise _LockBusy when another run holds it."""
    directory = Path(out)
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "lock").open("a+b") as handle:
        if os.fstat(handle.fileno()).st_size == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise _LockBusy() from exc
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise _LockBusy() from exc
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def collect(log_path: Path | str, out: Path | str, now: datetime | None = None,
            fetch: Callable[[str, int], bytes] = fetch,
            sleep: Callable[[float], None] = time.sleep,
            clock: Callable[[], float] = time.monotonic,
            budget_seconds: float = DEFAULT_BUDGET_SECONDS,
            vids: Iterable[str] | None = None) -> dict:
    """Collect due Senate recordings under out, resuming parts, and return the run report."""
    out_path = Path(out)
    try:
        with _lock(out_path):
            collector = _Collector(Path(log_path), out_path, now, fetch, sleep, clock, budget_seconds)
            collector.run(vids)
            return collector.alerts(vids)
    except _LockBusy:
        return {"busy": True}
