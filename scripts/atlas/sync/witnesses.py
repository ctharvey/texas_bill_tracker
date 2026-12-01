"""Committee hearing witness lists."""
from __future__ import annotations

import ftplib
from pathlib import Path, PurePosixPath
import re
import sys

from atlas.sync.ftp import HOST
from atlas.sync.files import _load_json, _write_if_changed
from atlas.sync.texts import BILL_DIR_RE, _decode_html
from atlas.sync.documents import WITNESSES_FORMAT, _prose_blocks
from atlas.sync import ftp as _ftp


WITNESS_ROOT = "/bills/90R/witlistbill/html/"
WITNESS_HEARING_CODES = {"H": {"H215", "H216", "H240"}, "S": {"S260", "S270", "S290"}}


def witness_list_path(bill_id: str, chamber: str) -> str:
    """FTP path of a bill's witness-list HTML for chamber 'H' or 'S'; mirrors review_pipeline.download_document."""
    match = re.fullmatch(r"(HB|SB|HJR|SJR|HCR|SCR|HR|SR)([1-9]\d{0,4})", bill_id)
    if not match or chamber not in ("H", "S"):
        raise ValueError("Invalid bill ID or chamber")
    family, number = match[1], int(match[2])
    stem = {"HJR": "HJ", "SJR": "SJ", "HCR": "HC", "SCR": "SC"}.get(family, family)
    directory = ("house" if family.startswith("H") else "senate") + "_" + {
        "HB": "bills", "SB": "bills", "HJR": "joint_resolutions", "SJR": "joint_resolutions",
        "HCR": "concurrent_resolutions", "SCR": "concurrent_resolutions", "HR": "resolutions", "SR": "resolutions"}[family]
    start = max(1, number // 100 * 100)
    end = number // 100 * 100 + 99
    return f"{WITNESS_ROOT}{directory}/{stem}{start:05d}_{stem}{end:05d}/{stem}{number:05d}{chamber}.htm"


_WIT_DATE = re.compile(r"^[A-Z][a-z]+\.? \d{1,2}, \d{4}\b")
_WIT_BILL = re.compile(r"^[HS](?:B|JR|CR|R) \d+$")
_WIT_POSITION = re.compile(r"^(For|Against|On)\s*:$", re.I)
_WIT_ENTRY = re.compile(r"^(.*?)\s*\((.*)\)\s*$", re.S)


def parse_witness_list(html: str) -> dict:
    """Parse a TLC witness-list page into {committee, hearing, hearings, witnesses[]}.

    Lists can hold several hearings (a date line starts each) and repeat their header on page breaks.
    """
    committee, current, hearings = "", "", []
    position, testified, committee_next, pending = None, True, False, ""
    witnesses = []
    for _, raw in _prose_blocks(html):
        line = raw
        if pending:
            line, pending = f"{pending} {line}", ""
        elif re.fullmatch(r"WITNESS LIST", line, re.I) or re.fullmatch(r"\d+", line) or _WIT_BILL.match(line):
            continue
        elif re.search(r"\b(?:HOUSE|SENATE) COMMITTEE REPORT\b", line, re.I):
            committee_next = True
            continue
        elif committee_next:
            committee, committee_next = committee or re.sub(r"\s+Committee$", "", line, flags=re.I), False
            continue
        elif _WIT_DATE.match(line):
            if line != current:
                current, position, testified = line, None, True
                if line not in hearings:
                    hearings.append(line)
            continue
        elif line.lower().startswith("registering, but not testifying"):
            testified, position = False, None
            continue
        else:
            heading = _WIT_POSITION.match(line)
            if heading:
                position = heading.group(1).lower()
                continue
        if position is None:
            continue
        if line.count("(") > line.count(")"):
            pending = line
            continue
        entry = _WIT_ENTRY.match(line)
        name, organization = (entry.group(1), entry.group(2)) if entry else (line, "")
        witnesses.append({"name": " ".join(name.split()), "organization": " ".join(organization.split()),
                          "position": position, "testified": testified, "hearing": current})
    if pending and position:
        witnesses.append({"name": " ".join(pending.split()), "organization": "", "position": position,
                          "testified": testified, "hearing": current})
    if not witnesses and not committee:
        raise ValueError("no witness list found in HTML")
    return {"committee": committee, "hearing": hearings[0] if hearings else "", "hearings": hearings,
            "witnesses": witnesses}


def sync_witnesses(conn, histories: dict, out_dir: Path, max_lists: int) -> dict:
    """Write out_dir/<BILL>/witnesses-<H|S>.json for bills whose events show committee hearings."""
    counts = {"bills": 0, "lists": 0, "downloaded": 0, "unchanged": 0, "missing": 0, "deferred": 0,
              "failed": 0, "written": 0}
    for bill_id, info in histories.items():
        if not BILL_DIR_RE.match(str(bill_id)):
            continue
        codes = {str(e.get("code", "")) for e in (info or {}).get("events") or [] if isinstance(e, dict)}
        chambers = [c for c in ("H", "S") if codes & WITNESS_HEARING_CODES[c]]
        if not chambers:
            continue
        counts["bills"] += 1
        for chamber in chambers:
            counts["lists"] += 1
            try:
                path = witness_list_path(bill_id, chamber)
                target = out_dir / bill_id / f"witnesses-{chamber}.json"
                old = _load_json(target)
                try:
                    current = str(conn.sendcmd(f"MDTM {path}")).split()[-1]
                except ftplib.error_perm as exc:
                    if str(exc).startswith("550"):
                        counts["missing"] += 1
                        continue
                    current = None
                except Exception:
                    current = None
                if old and (not current or old.get("ftp_modified") == current):
                    counts["unchanged"] += 1
                    continue
                if counts["downloaded"] >= max_lists:
                    counts["deferred"] += 1
                    continue
                counts["downloaded"] += 1
                try:
                    parsed = parse_witness_list(_decode_html(_ftp.ftp_bytes(conn, path)))
                except ftplib.error_perm as exc:
                    if str(exc).startswith("550"):
                        counts["missing"] += 1
                        continue
                    raise
                payload = {"format": WITNESSES_FORMAT, "bill": bill_id, "chamber": chamber,
                           "source": "ftp://" + HOST + path, "ftp_modified": current or "", **parsed}
                if _write_if_changed(target, payload):
                    counts["written"] += 1
            except Exception as exc:
                counts["failed"] += 1
                print(f"witnesses {bill_id}/{chamber}: {exc}", file=sys.stderr)
    return counts
