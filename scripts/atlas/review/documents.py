"""Bill text documents: the FTP download and the Markdown text each review reads."""
from __future__ import annotations

import ftplib
import hashlib
import json
from pathlib import Path
import re

from atlas.extraction import extract_bill as detailed


class MarkdownOnly(RuntimeError):
    """Reviews read only the official Markdown text the site serves; the introduced-PDF path is retired."""


def download_document(bill_id: str, root: Path, ftp_factory=ftplib.FTP) -> dict:
    """Retired PDF input. Raises before any connection or call; the worker treats it as a stop, not a bill failure."""
    raise MarkdownOnly("PDF input is retired: reviews read only the live Markdown text (use --input markdown)")


def load_markdown_document(bill_id: str, text_dir: Path, version: str = "I") -> dict:
    """Build a review document from the data run's Markdown text; any problem is a download-type failure."""
    if not re.fullmatch(r"[A-Z]{2,4}\d{1,5}", bill_id) or not re.fullmatch(r"[A-Za-z0-9]{1,8}", version):
        raise ValueError("Invalid bill ID or version")
    folder = text_dir / bill_id
    index = json.loads((folder / "index.json").read_text("utf-8"))
    if not isinstance(index, dict) or not isinstance(index.get("versions"), list):
        raise ValueError("Malformed text index")
    entry = next((v for v in index["versions"] if isinstance(v, dict) and v.get("code") == version), None)
    if entry is None:
        raise ValueError("Text version not in index")
    data = (folder / (version + ".md")).read_bytes()
    if hashlib.sha256(data).hexdigest() != entry.get("sha256"):
        raise ValueError("Markdown text does not match its index checksum")
    # Highlight publishing recognises the introduced version by this label.
    label = "introduced" if version == "I" else version
    document = detailed.document_from_markdown(bill_id, "90R", label, data.decode("utf-8"))
    document["text_sha256"] = entry["sha256"]
    return document


def version_listed(bill_id: str, text_dir: Path, code: str | None) -> bool:
    """Whether the bill's text index lists this version. An unreadable index counts as listed, so the load
    that follows reports it as a download failure as before."""
    try:
        index = json.loads((text_dir / bill_id / "index.json").read_text("utf-8"))
        return any(isinstance(v, dict) and v.get("code") == code for v in index["versions"])
    except (OSError, ValueError, KeyError, TypeError):
        return True
