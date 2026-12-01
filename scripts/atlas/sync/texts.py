"""Bill texts: official HTML versions to Markdown, the per-bill text index, and the texts stage."""
from __future__ import annotations

import datetime as dt
import ftplib
import hashlib
from html.parser import HTMLParser
import itertools
import json
from pathlib import Path, PurePosixPath
import re
import sys

from atlas.sync.files import _load_json, _write_if_changed
from atlas.sync.parse import text_url_path
from atlas.sync import files as _files
from atlas.sync import ftp as _ftp


class _LineParser(HTMLParser):
    """Collect one entry per <tr>: the characters of its cells after the first, as (char, kind) pairs.

    kind is 'ins' inside <u>, 'del' inside <s>, else None. Markup state resets at each row end.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: list[tuple[list, bool]] = []
        self.row: list | None = None
        self.cell: list | None = None
        self.kind: str | None = None
        self.center = False
        self.skip = 0

    def _end_cell(self) -> None:
        if self.cell is not None and self.row is not None:
            self.row.append(self.cell)
        self.cell = None
        self.kind = None

    def end_row(self) -> None:
        self._end_cell()
        if self.row:
            # The first cell holds the PGLN line marker; join the rest ("By: Cole" + "H.B. No. 1001").
            cells = self.row[1:] if len(self.row) > 1 else self.row
            joined: list = []
            for i, cell in enumerate(cells):
                if i:
                    joined.append((" ", None))
                joined.extend(cell)
            self.lines.append((joined, self.center))
        self.row = None
        self.center = False
        self.kind = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.end_row()
            self.row = []
        elif tag in ("td", "th"):
            self._end_cell()
            if self.row is None:
                self.row = []
            self.cell = []
        elif tag == "u":
            self.kind = "ins"
        elif tag == "s":
            self.kind = "del"
        elif tag == "center":
            self.center = True
        elif tag == "br" and self.cell is not None:
            self.cell.append((" ", self.kind))
        elif tag in ("style", "script"):
            self.skip += 1

    def handle_startendtag(self, tag, attrs):
        if tag not in ("u", "s", "td", "th", "tr", "center", "style", "script"):
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in ("td", "th"):
            self._end_cell()
        elif tag == "tr":
            self.end_row()
        elif (tag == "u" and self.kind == "ins") or (tag == "s" and self.kind == "del"):
            self.kind = None
        elif tag in ("style", "script"):
            self.skip = max(0, self.skip - 1)

    def handle_data(self, data):
        if not self.skip and self.cell is not None:
            self.cell.extend((ch, self.kind) for ch in data)


_BLANK = re.compile(r"[\s\xa0]")
_HEADING = re.compile(r"(?:SECTION|ARTICLE)\s+\d+[A-Za-z]*\.(?!\d)")
_LEAD_FORMAT = re.compile(r"[ \t]*[\r\n][ \t\r\n\f]*")
_LEAD_INDENT = re.compile(r"[ \xa0]*")


def _normalize(chars: list) -> list:
    """Collapse whitespace to single spaces, trim, and let whitespace join same-kind neighbours."""
    items: list[tuple[str, str | None]] = []
    for ch, kind in chars:
        if _BLANK.match(ch):
            if items and items[-1][0] == " ":
                continue
            items.append((" ", kind))
        else:
            items.append((ch, kind))
    while items and items[0][0] == " ":
        items.pop(0)
    while items and items[-1][0] == " ":
        items.pop()
    for i, (ch, _) in enumerate(items):
        if ch == " ":
            before, after = items[i - 1][1], items[i + 1][1]
            items[i] = (" ", before if before == after else None)
    return items


def _escape(text: str, start: bool = False) -> str:
    out = []
    digits_end = 0
    if start:
        while digits_end < len(text) and text[digits_end].isascii() and text[digits_end].isdigit():
            digits_end += 1
    for i, ch in enumerate(text):
        special = ch in "\\`*_[]<>"
        if start and not special:
            if i == 0 and ch in "#+-=":
                special = True
            elif digits_end and i == digits_end and ch in ".)":
                special = True
        out.append("\\" + ch if special else ch)
    return "".join(out)


def _render(chars: list) -> str:
    parts = []
    for n, (kind, group) in enumerate(itertools.groupby(chars, key=lambda item: item[1])):
        text = "".join(ch for ch, _ in group)
        if kind is None:
            parts.append(_escape(text, start=(n == 0)))
        else:
            tag = "ins" if kind == "ins" else "del"
            parts.append(f"<{tag}>{_escape(text)}</{tag}>")
    return "".join(parts)


class TextNotPosted(ValueError):
    """TLC posted its "not currently available ... see the PDF" placeholder instead of the bill text."""


# The placeholder's visible text: "This version is not currently available, but is coming soon. In the meantime,
# please see the PDF for the content of this bill." (a Word page; real bill text is a table of rows).
_PLACEHOLDER = re.compile(r"version\s+is\s+not\s+currently\s+available", re.I)


def bill_text_markdown(html: str, number: str, version_name: str) -> str:
    """Convert TLC bill-text HTML to the paragraph-per-line Markdown of the bill-text format."""
    parser = _LineParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception as exc:  # HTMLParser is lenient, but never let odd markup escape as a new error type.
        raise ValueError(f"unparseable bill text HTML: {exc}") from exc
    parser.end_row()
    paragraphs: list[list] = []
    current: list | None = None
    previous_center = False
    for chars, center in parser.lines:
        text = "".join(ch for ch, _ in chars)
        formatting = _LEAD_FORMAT.match(text)
        if formatting:
            chars, text = chars[formatting.end():], text[formatting.end():]
        if not any(not _BLANK.match(ch) for ch in text):
            if current is not None:
                paragraphs.append(current)
            current, previous_center = None, False
            continue
        indent = len(_LEAD_INDENT.match(text).group())
        if current is None or indent >= 2 or center or previous_center:
            if current is not None:
                paragraphs.append(current)
            current = list(chars)
        else:
            current = current + [(" ", None)] + list(chars)
        previous_center = center
    if current is not None:
        paragraphs.append(current)
    lines = []
    for paragraph in paragraphs:
        chars = _normalize(paragraph)
        if not chars:
            continue
        match = _HEADING.match("".join(ch for ch, _ in chars))
        if match:
            head, rest = _normalize(chars[:match.end()]), _normalize(chars[match.end():])
            lines.append("### " + _render(head))
            if rest:
                lines.append(_render(rest))
        else:
            lines.append(_render(chars))
    if not lines:
        if _PLACEHOLDER.search(re.sub(r"<[^>]*>", " ", html)):
            raise TextNotPosted("official text not posted yet (TLC placeholder page); retried next run")
        raise ValueError("no text lines found in bill text HTML")
    title = f"# {_escape(number)} - {_escape(version_name)}"
    return "\n\n".join([title, *lines]) + "\n"


_TAGS = re.compile(r"</?(?:ins|del)>")


def plain_paragraphs(markdown: str) -> list[str]:
    """Plain projection per paragraph (index 0 is the title line); the coordinate space for highlights."""
    result = []
    for line in markdown.split("\n"):
        if not line:
            continue
        if line.startswith("### "):
            line = line[4:]
        elif line.startswith("# "):
            line = line[2:]
        result.append(re.sub(r"\\(.)", r"\1", _TAGS.sub("", line), flags=re.S))
    return result


TEXT_INDEX_FORMAT = "texas-bill-text-index-v1"
BILL_DIR_RE = re.compile(r"^[A-Z]{2,4}\d{1,5}$")
CODE_RE = re.compile(r"^[A-Za-z0-9]{1,8}$")


def _decode_html(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252")


def _source_modified(conn, bill: dict, path: str) -> str | None:
    """The text file's own MDTM; the bill's lastUpdate only when the server cannot say (the original stamp)."""
    try:
        reply = str(conn.sendcmd(f"MDTM {path}")).split()
        if len(reply) == 2 and reply[0] == "213" and _MDTM_STAMP.match(reply[1]):
            return reply[1]
    except Exception:
        pass
    return str(bill["source_updated"]) if bill.get("source_updated") else None


TEXT_PENDING_FORMAT = "texas-bill-text-pending-v1"
TEXT_RECHECK_RUNS = 24  # an unchanged bill's texts are still MDTM-checked once a day (hourly runs)
PLACEHOLDER_RECHECK_S = 6 * 3600  # a remembered placeholder is downloaded again at least this often
# Texts stored before source_sha256 existed: per run, this many unchanged official files are downloaded again just
# to fingerprint them. Our Markdown and its sha256 are left as they are, so nothing is re-reviewed.
SOURCE_BACKFILL_PER_RUN = 200
_MDTM_STAMP = re.compile(r"^\d{14}(?:\.\d+)?$")


def _load_index(path: Path) -> dict[str, dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {v["code"]: v for v in data.get("versions", []) if isinstance(v, dict) and "code" in v}
    except (OSError, ValueError, AttributeError, TypeError, KeyError):
        return {}


def text_recheck_due(bill_id: str, turn: int) -> bool:
    """This run's daily share of unchanged bills: TLC may re-post a text without moving the bill's lastUpdate."""
    return int(hashlib.sha256(bill_id.encode("utf-8")).hexdigest()[:8], 16) % TEXT_RECHECK_RUNS == turn % TEXT_RECHECK_RUNS


def _age_s(stamp, now: dt.datetime) -> float | None:
    try:
        then = dt.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        return (now - then).total_seconds() if then.tzinfo else None
    except ValueError:
        return None


def sync_texts(conn, bills: list[dict], text_dir: Path, max_texts: int, pending_path: Path | None = None,
               turn: int | None = None) -> dict:
    """Write text_dir/<BILL>/<CODE>.md and index.json for each bill's TLC text versions.

    A bill whose lastUpdate matches the one its index was last fully checked against costs no FTP call. Otherwise each
    version costs one MDTM and is downloaded only when that file's own stamp moved, so a new action no longer re-reads
    every version. With pending_path, TLC placeholder pages are remembered by MDTM and read again only once they change.
    """
    counts = {"bills": 0, "versions": 0, "downloaded": 0, "unchanged": 0, "deferred": 0, "failed": 0, "not_posted": 0,
              "skipped_bills": 0, "placeholder_unchanged": 0, "rechecked_bills": 0, "fingerprinted": 0}
    moment = dt.datetime.now(dt.timezone.utc)
    now = moment.isoformat().replace("+00:00", "Z")
    turn = int(moment.timestamp() // 3600) if turn is None else turn
    stored = _load_json(pending_path) if pending_path else {}
    old_pending = stored.get("bills") if stored.get("format") == TEXT_PENDING_FORMAT and isinstance(stored.get("bills"), dict) else {}
    pending: dict[str, dict] = {}
    for bill in bills:
        versions = bill.get("text_versions") or []
        bill_id = str(bill.get("id", ""))
        if not versions or not BILL_DIR_RE.match(bill_id):
            continue
        counts["bills"] += 1
        bill_dir = text_dir / bill_id
        index_path = bill_dir / "index.json"
        previous = _load_index(index_path)
        updated = str(bill.get("source_updated") or "")
        waiting = old_pending.get(bill_id) if isinstance(old_pending.get(bill_id), dict) else {}
        codes = [str(v.get("code", "")) for v in versions]
        checked = _load_json(index_path).get("bill_updated") if previous else None
        # Same lastUpdate as the last complete check, every version on disk, nothing waiting: the bill is as it was.
        if (updated and checked == updated and not waiting and all(c in previous for c in codes)
                and all((bill_dir / f"{c}.md").is_file() for c in codes)):
            unfingerprinted = any("source_sha256" not in previous[c] for c in codes)
            if unfingerprinted and counts["fingerprinted"] < SOURCE_BACKFILL_PER_RUN:
                pass  # falls through: the versions without a source fingerprint get one below
            elif text_recheck_due(bill_id, turn):
                counts["rechecked_bills"] += 1  # falls through to one MDTM per version; downloads only on a change
            else:
                counts["skipped_bills"] += 1
                counts["versions"] += len(codes)
                counts["unchanged"] += len(codes)
                continue
        entries = []
        complete = True
        for version in versions:
            counts["versions"] += 1
            code, url = str(version.get("code", "")), str(version.get("html", ""))
            path = text_url_path(url)
            if not CODE_RE.match(code) or not path:
                counts["failed"] += 1
                complete = False
                continue
            md_path = bill_dir / f"{code}.md"
            old = previous.get(code)
            exists = md_path.is_file()
            current = _source_modified(conn, bill, path)
            mdtm = current if current and _MDTM_STAMP.match(current) else None
            if exists and old is not None:
                stamp = old.get("source_modified")
                # Entries written before MDTM stamps held the bill's lastUpdate; equal to today's, the file was read
                # after the bill last changed, so take the MDTM without reading it again.
                if mdtm and stamp == updated and updated and not _MDTM_STAMP.match(str(stamp)):
                    old = {**old, "source_modified": mdtm}
                    stamp = mdtm
                if not current or stamp == current:
                    counts["unchanged"] += 1
                    # Same official file as our copy came from (same MDTM): fingerprint it, keep everything else.
                    if (mdtm and stamp == mdtm and "source_sha256" not in old
                            and counts["fingerprinted"] < SOURCE_BACKFILL_PER_RUN):
                        counts["fingerprinted"] += 1
                        try:
                            old = {**old, "source_sha256": hashlib.sha256(_ftp.ftp_bytes(conn, path)).hexdigest()}
                        except ftplib.all_errors as exc:
                            print(f"text {bill_id}/{code} fingerprint: {exc}", file=sys.stderr)
                    entries.append(old)
                    continue
            remembered = waiting.get(code) if isinstance(waiting.get(code), dict) else None
            age = _age_s(remembered.get("checked"), moment) if remembered else None
            # Same MDTM as the placeholder last served, and downloaded recently: TLC may also post the real text
            # without moving the file's time, so a placeholder is still downloaded every PLACEHOLDER_RECHECK_S.
            if (mdtm and remembered and remembered.get("mdtm") == mdtm and age is not None
                    and 0 <= age < PLACEHOLDER_RECHECK_S):
                counts["placeholder_unchanged"] += 1  # Still the placeholder TLC last served: no download.
                pending.setdefault(bill_id, {})[code] = waiting[code]
                complete = False
                if exists and old is not None:
                    entries.append(old)
                continue
            if exists and old is None and not current:
                counts["unchanged"] += 1
                data = md_path.read_bytes()
                entries.append({"code": code, "name": version.get("name", code), "path": f"{code}.md", "source_url": url,
                                "source_modified": "", "sha256": hashlib.sha256(data).hexdigest(), "generated_at": now})
                continue
            if counts["downloaded"] >= max_texts:
                counts["deferred"] += 1
                complete = False
                if exists and old is not None:
                    entries.append(old)
                continue
            counts["downloaded"] += 1
            try:
                raw = _ftp.ftp_bytes(conn, path)
                html = _decode_html(raw)
                data = bill_text_markdown(html, str(bill.get("number") or bill_id), str(version.get("name", code))).encode("utf-8")
                bill_dir.mkdir(parents=True, exist_ok=True)
                _files._atomic_write(md_path, data)
            except (*ftplib.all_errors, ValueError) as exc:
                # A placeholder is not a failure: nothing is written, and the next run checks again (or, with an
                # MDTM to recognise it by, once TLC replaces it).
                placeholder = isinstance(exc, TextNotPosted)
                counts["not_posted" if placeholder else "failed"] += 1
                complete = False
                print(f"text {bill_id}/{code}: {exc}", file=sys.stderr)
                if placeholder and mdtm:
                    pending.setdefault(bill_id, {})[code] = {"mdtm": mdtm, "checked": now}
                if exists and old is not None:
                    entries.append(old)
                continue
            # sha256 is our Markdown copy (the review pipeline keys on it); source_sha256 is the official file as served.
            entries.append({"code": code, "name": version.get("name", code), "path": f"{code}.md", "source_url": url,
                            "source_modified": current or "", "sha256": hashlib.sha256(data).hexdigest(),
                            "source_sha256": hashlib.sha256(raw).hexdigest(), "generated_at": now})
        if entries:
            index = {"format": TEXT_INDEX_FORMAT, "bill_id": bill_id, "versions": entries}
            if complete and updated:
                index["bill_updated"] = updated  # Lets the next run skip this bill until its lastUpdate moves.
            data = (json.dumps(index, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            try:
                # Rewriting an identical index would still change its mtime, and with it the ETag readers revalidate.
                if not (index_path.is_file() and index_path.read_bytes() == data):
                    bill_dir.mkdir(parents=True, exist_ok=True)
                    _files._atomic_write(index_path, data)
            except OSError as exc:
                counts["failed"] += 1
                print(f"text {bill_id}/index.json: {exc}", file=sys.stderr)
    if pending_path is not None:
        try:
            _write_if_changed(pending_path, {"format": TEXT_PENDING_FORMAT, "bills": pending})
        except OSError as exc:  # Without it placeholders are simply read again next run.
            counts["failed"] += 1
            print(f"text pending file: {exc}", file=sys.stderr)
    return counts
