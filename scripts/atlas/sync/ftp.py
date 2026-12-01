"""The Legislature's FTP source: where the bill files are, and reading and listing them."""
from __future__ import annotations

import ftplib
import io
from pathlib import Path, PurePosixPath
import re


HOST = "ftp.legis.state.tx.us"
ROOT = "/bills/90r/billhistory"
FOLDERS = (
    "house_bills", "senate_bills", "house_joint_resolutions", "senate_joint_resolutions",
    "house_concurrent_resolutions", "senate_concurrent_resolutions",
    "house_resolutions", "senate_resolutions",
)
BILL_RE = re.compile(r"(?<![A-Z])((?:H|S)(?:B|JR|CR|R))\s*0*(\d{1,5})(?!\d)", re.I)
XML_SIZE_LIMIT = 2_000_000


def ftp_bytes(conn: ftplib.FTP, path: str) -> bytes:
    contents = io.BytesIO()
    conn.retrbinary(f"RETR {path}", contents.write, blocksize=65536)
    return contents.getvalue()


def ftp_names(conn: ftplib.FTP, path: str) -> list[str]:
    """Return canonical absolute FTP paths; server may list bare names."""
    try:
        entries = conn.nlst(path)
    except ftplib.error_perm as exc:
        if str(exc).startswith("550"):
            return []
        raise
    return sorted(set(str(PurePosixPath(path) / PurePosixPath(name).name) for name in entries if name not in ('.','..')))


def enumerate_xml(conn: ftplib.FTP) -> list[str]:
    """Traverse official type + 100-bill grouping hierarchy.

    The file-name schema is not considered a guarantee of document contents;
    parse_bill_xml validates each bill independently.
    """
    paths = []
    for category in FOLDERS:
        top = f"{ROOT}/{category}"
        for folder in ftp_names(conn, top):
            if folder.lower().endswith('.xml'):
                paths.append(folder)
            else:
                paths.extend(name for name in ftp_names(conn, folder) if name.lower().endswith('.xml'))
    return sorted(set(p for p in paths if not p.lower().endswith('/history.xml')))
