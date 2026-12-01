"""Fiscal notes and bill analyses as Markdown."""
from __future__ import annotations

import datetime as dt
import hashlib
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
import re
import sys
from urllib.parse import urlsplit

from atlas.sync.ftp import HOST
from atlas.sync.files import _load_json, _write_if_changed
from atlas.sync.parse import DOCUMENT_PATHS, TEXT_FILE_RE
from atlas.sync.texts import BILL_DIR_RE, CODE_RE, _decode_html, _escape
from atlas.sync import files as _files
from atlas.sync import ftp as _ftp


class _ProseParser(HTMLParser):
    """Collect (kind, text) blocks from prose HTML; kind is 'p', 'h', 'li' or 'tr' (cells joined by ' | ')."""

    SKIP = ("script", "style", "head", "title")
    BREAKS = ("p", "div", "br", "ul", "ol", "table", "center", "blockquote", "pre", "hr")

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, str]] = []
        self.buf: list[str] = []
        self.kind = "p"
        self.row: list[str] | None = None
        self.cell: list[str] | None = None
        self.nest = 0
        self.skip = 0

    @staticmethod
    def _clean(parts: list[str]) -> str:
        return " ".join("".join(parts).replace("\xa0", " ").replace("�", " ").replace("​", "").split())

    def _flush(self) -> None:
        text = self._clean(self.buf)
        if text:
            self.blocks.append((self.kind, text))
        self.buf = []
        self.kind = "p"

    def _end_cell(self) -> None:
        if self.cell is not None and self.row is not None:
            self.row.append(self._clean(self.cell))
        self.cell = None

    def _end_row(self) -> None:
        self._end_cell()
        cells = [c for c in (self.row or []) if c]
        if len(cells) == 1:
            self.blocks.append(("p", cells[0]))
        elif cells:
            self.blocks.append(("tr", " | ".join(cells)))
        self.row = None

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
            return
        if self.skip:
            return
        if self.cell is not None:
            if tag == "table":
                self.nest += 1
            if tag in self.BREAKS or tag in ("tr", "td", "th", "li") or re.fullmatch(r"h[1-6]", tag):
                self.cell.append(" ")
            return
        if tag == "tr":
            self._flush()
            self._end_row()
            self.row = []
        elif tag in ("td", "th"):
            if self.row is None:
                self._flush()
                self.row = []
            self._end_cell()
            self.cell = []
        elif tag == "li" or re.fullmatch(r"h[1-6]", tag):
            self._flush()
            self.kind = "li" if tag == "li" else "h"
        elif tag in self.BREAKS:
            self._flush()

    def handle_startendtag(self, tag, attrs):
        if tag in ("br", "hr", "p", "div"):
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if self.cell is not None:
            if tag == "table" and self.nest:
                self.nest -= 1
            elif tag in ("td", "th") and not self.nest:
                self._end_cell()
            elif tag == "tr" and not self.nest:
                self._end_row()
            elif tag in self.BREAKS or tag == "li":
                self.cell.append(" ")
            return
        if tag == "tr":
            self._end_row()
        elif tag == "table":
            self._end_row()
        elif tag == "li" or re.fullmatch(r"h[1-6]", tag) or tag in self.BREAKS:
            self._flush()

    def handle_data(self, data):
        if self.skip:
            return
        (self.cell if self.cell is not None else self.buf).append(data)

    def finish(self) -> list[tuple[str, str]]:
        self._end_row()
        self._flush()
        return self.blocks


def _prose_blocks(html: str) -> list[tuple[str, str]]:
    parser = _ProseParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception as exc:  # HTMLParser is lenient; never let odd markup escape as a new error type.
        raise ValueError(f"unparseable HTML: {exc}") from exc
    return parser.finish()


DOCUMENT_LABELS = {"fiscal_note": "Fiscal Note", "analysis": "Bill Analysis"}
DOCUMENTS_FORMAT = "texas-bill-documents-v1"
WITNESSES_FORMAT = "texas-bill-witnesses-v1"


def document_markdown(html: str, kind: str = "fiscal_note", number: str = "", version_name: str = "") -> str:
    """Convert a fiscal note or bill analysis HTML page to Markdown, one paragraph per block."""
    lines, previous = [], None
    for block, text in _prose_blocks(html):
        if block == "h":
            line = "### " + _escape(text)
        elif block == "li":
            line = "- " + _escape(text)
        elif block == "tr":
            line = " | ".join(_escape(cell, start=True) for cell in text.split(" | "))
        else:
            line = _escape(text, start=True)
        if line == previous:
            continue
        lines.append(line)
        previous = line
    if not lines:
        raise ValueError("no text found in document HTML")
    title = "# " + DOCUMENT_LABELS.get(kind, "Document")
    if number:
        title += f" — {_escape(number)}"
        if version_name:
            title += f" ({_escape(version_name)})"
    return "\n\n".join([title, *lines]) + "\n"


def _document_url_path(kind: str, url: str) -> str | None:
    """Path part of a TLC 90R analysis / fiscal-note HTML FTP URL (as parse_documents validates), else None."""
    prefix = DOCUMENT_PATHS.get(kind)
    if not prefix:
        return None
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    if parts.scheme.lower() != "ftp" or host != HOST or not parts.path.lower().startswith(prefix):
        return None
    if not TEXT_FILE_RE.match(PurePosixPath(parts.path).name):
        return None
    return parts.path


def _mdtm(conn, path: str) -> str | None:
    try:
        return str(conn.sendcmd(f"MDTM {path}")).split()[-1]
    except Exception:
        return None


def sync_documents(conn, histories: dict, out_dir: Path, max_docs: int) -> dict:
    """Write out_dir/<BILL>/<type>-<code>.md and documents.json for fiscal notes and analyses."""
    counts = {"bills": 0, "documents": 0, "downloaded": 0, "unchanged": 0, "deferred": 0, "failed": 0, "written": 0}
    now = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    for bill_id, info in histories.items():
        documents = (info or {}).get("documents") or []
        if not documents or not BILL_DIR_RE.match(str(bill_id)):
            continue
        counts["bills"] += 1
        bill_dir = out_dir / bill_id
        index_path = bill_dir / "documents.json"
        previous = {(d.get("type"), d.get("code")): d for d in _load_json(index_path).get("documents", [])
                    if isinstance(d, dict)}
        number = re.sub(r"(?<=\D)(?=\d)", " ", bill_id, count=1)
        entries = []
        for document in documents:
            counts["documents"] += 1
            try:
                kind, code = str(document.get("type", "")), str(document.get("code", ""))
                name = str(document.get("name", code))
                path = _document_url_path(kind, str(document.get("html", "")))
                if kind not in DOCUMENT_PATHS or not CODE_RE.match(code) or not path:
                    counts["failed"] += 1
                    continue
                filename = f"{kind}-{code}.md"
                md_path = bill_dir / filename
                old = previous.get((kind, code))
                exists = md_path.is_file()
                current = _mdtm(conn, path)
                if exists and old is not None and (not current or old.get("ftp_modified") == current):
                    counts["unchanged"] += 1
                    entries.append(old)
                    continue
                if counts["downloaded"] >= max_docs:
                    counts["deferred"] += 1
                    if exists and old is not None:
                        entries.append(old)
                    continue
                counts["downloaded"] += 1
                try:
                    html = _decode_html(_ftp.ftp_bytes(conn, path))
                    data = document_markdown(html, kind, number, name).encode("utf-8")
                    bill_dir.mkdir(parents=True, exist_ok=True)
                    _files._atomic_write(md_path, data)
                except Exception as exc:
                    counts["failed"] += 1
                    print(f"document {bill_id}/{filename}: {exc}", file=sys.stderr)
                    if exists and old is not None:
                        entries.append(old)
                    continue
                entries.append({"type": kind, "code": code, "name": name, "path": filename,
                                "sha256": hashlib.sha256(data).hexdigest(), "ftp_modified": current or "",
                                "fetched_at": now})
            except Exception as exc:
                counts["failed"] += 1
                print(f"document {bill_id}: {exc}", file=sys.stderr)
        if entries:
            try:
                if _write_if_changed(index_path, {"format": DOCUMENTS_FORMAT, "bill": bill_id, "documents": entries}):
                    counts["written"] += 1
            except OSError as exc:
                counts["failed"] += 1
                print(f"document {bill_id}/documents.json: {exc}", file=sys.stderr)
    return counts
