"""The bills snapshot: listing the FTP tree, choosing what to read, the incremental state, the status file."""
from __future__ import annotations

import datetime as dt
import ftplib
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
import time

from atlas.common import bill_order
from atlas.paths import SCRIPTS_DIR
from atlas.sync.ftp import FOLDERS, HOST, ROOT, enumerate_xml
from atlas.sync.files import _load_json
from atlas.sync.parse import parse_bill_xml
from atlas.sync.texts import BILL_DIR_RE
from atlas.sync.history import HISTORY_FORMAT, pop_history
from atlas.sync import files as _files
from atlas.sync import ftp as _ftp


HEARTBEAT = dt.timedelta(hours=6)
# More failed transfers than this share: publish what was read, but keep the previous generated_at so a refresh
# that keeps failing shows as stale on the site, and report it as a failure (exit 1 via --failures-file).
INCOMPLETE_SHARE = 0.10


def choose_generated_at(previous: dict | None, new_payload: dict, now: dt.datetime) -> str:
    """Keep the previous timestamp when nothing else changed and it is under 6 hours old."""
    fresh = now.astimezone(dt.timezone.utc).isoformat().replace('+00:00', 'Z')
    if not previous or not previous.get('generated_at'):
        return fresh
    strip = lambda p: {k: v for k, v in p.items() if k != 'generated_at'}
    if strip(previous) != strip(new_payload):
        return fresh
    try:
        stamp = dt.datetime.fromisoformat(str(previous['generated_at']).replace('Z', '+00:00'))
    except ValueError:
        return fresh
    if stamp.tzinfo is None:
        return fresh
    if dt.timedelta(0) <= now - stamp < HEARTBEAT:
        return previous['generated_at']
    return fresh


STATE_FORMAT = "texas-bill-ftp-state-v1"
# A history read by a different version of the sync code is re-read: parser changes reach every bill without a manual
# bump. The version covers this script, the shared helpers it imports and the atlas/sync modules it is split into.
PARSER_VERSION = hashlib.sha256(b"".join(
    p.relative_to(SCRIPTS_DIR).as_posix().encode() + b"\0" + p.read_bytes()
    for p in [SCRIPTS_DIR / "sync_ftp.py", SCRIPTS_DIR / "atlas" / "common.py",
              *sorted((SCRIPTS_DIR / "atlas" / "sync").glob("*.py"))])).hexdigest()[:16]
# Unchanged files are still re-read about once a day (1/24 per hourly run): the safety net for LIST stamps, which
# have minute precision, and the check that they can be trusted (stats 'recheck_drift').
RECHECK_RUNS = 24
_LIST_DOS = re.compile(r"^(\d{2}-\d{2}-\d{2})\s+(\d{1,2}:\d{2}[AP]M)\s+(<DIR>|\d+)\s+(\S.*?)\s*$", re.I)
_LIST_UNIX = re.compile(r"^([-d])\S{9}\S?\s+\d+\s+\S+\s+\S+\s+(\d+)\s+(\w{3}\s+\d{1,2}\s+(?:\d{4}|\d{1,2}:\d{2}))\s+(\S.*?)\s*$")


class ListingFormatError(ValueError):
    """A LIST line this parser does not understand; the caller falls back to NLST without fingerprints."""


def _list_entries(conn, path: str) -> list[tuple[str, bool, int | None, str]]:
    """(name, is_dir, size, stamp) per LIST line; [] for a missing folder (550), like ftp_names."""
    lines: list[str] = []
    try:
        conn.retrlines(f"LIST {path}", lines.append)
    except ftplib.error_perm as exc:
        if str(exc).startswith("550"):
            return []
        raise
    entries = []
    for line in lines:
        if not line.strip() or line.lower().startswith("total "):
            continue
        match = _LIST_DOS.match(line)
        if match:
            date, clock, size, name = match.groups()
            directory = size.upper() == "<DIR>"
            entries.append((name, directory, None if directory else int(size), f"{date} {clock.upper()}"))
            continue
        match = _LIST_UNIX.match(line)
        if match:
            kind, size, stamp, name = match.groups()
            entries.append((name, kind == "d", None if kind == "d" else int(size), " ".join(stamp.split())))
            continue
        raise ListingFormatError(f"unrecognized LIST line under {path}: {line[:80]!r}")
    return entries


def list_xml(conn) -> dict[str, dict]:
    """enumerate_xml with each file's LIST stamp and size: {path: {"stamp", "size"}}. Same paths, same filters."""
    found: dict[str, dict] = {}
    for category in FOLDERS:
        top = f"{ROOT}/{category}"
        for name, directory, size, stamp in _list_entries(conn, top):
            if name in (".", ".."):
                continue
            path = str(PurePosixPath(top) / PurePosixPath(name).name)
            if not directory:
                if name.lower().endswith(".xml"):
                    found[path] = {"stamp": stamp, "size": size}
                continue
            for leaf, leaf_directory, leaf_size, leaf_stamp in _list_entries(conn, path):
                if not leaf_directory and leaf.lower().endswith(".xml"):
                    found[str(PurePosixPath(path) / PurePosixPath(leaf).name)] = {"stamp": leaf_stamp, "size": leaf_size}
    return {path: info for path, info in sorted(found.items()) if not path.lower().endswith("/history.xml")}


def _fingerprint(listed: dict | None) -> str | None:
    return f"{listed['stamp']}|{listed['size']}" if listed and listed.get("stamp") and listed.get("size") is not None else None


def load_state(path: Path) -> dict:
    """{'paths': {ftp path: entry}}; a missing or unreadable file is an empty state (every file is read)."""
    data = _load_json(path)
    paths = data.get("paths") if data.get("format") == STATE_FORMAT else None
    return {"paths": {p: e for p, e in paths.items() if isinstance(e, dict)} if isinstance(paths, dict) else {}}


def commit_state(state: dict, path: Path) -> None:
    """Apply the entries this run fetched and write the state. Call only after the snapshot and history are written."""
    paths = {**state.get("paths", {}), **state.pop("pending", {})}
    state["paths"] = paths
    payload = {"format": STATE_FORMAT, "parser": PARSER_VERSION, "paths": paths}
    path.parent.mkdir(parents=True, exist_ok=True)
    _files._atomic_write(path, (json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8"))


def load_stored_histories(bills: list[dict], histories: dict, history_dir: Path) -> int:
    """Fill histories for bills not read this run from their history.json, so later stages still see every bill."""
    loaded = 0
    for bill in bills:
        bill_id = str(bill.get("id", ""))
        if bill_id in histories or not BILL_DIR_RE.match(bill_id):
            continue
        stored = _load_json(history_dir / bill_id / "history.json")
        if stored.get("format") == HISTORY_FORMAT and stored.get("bill") == bill_id:
            histories[bill_id] = {"events": stored.get("events") or [], "documents": stored.get("documents") or [],
                                  "source_updated": stored.get("source_updated")}
            loaded += 1
    return loaded


def plan_fetches(listing: dict[str, dict | None], prior_bills: dict[str, dict], known: dict[str, dict]) -> tuple[list[tuple[int, str]], int]:
    """Order the files to read: (0) new, changed or not provably in the prior snapshot, (1) read by another
    parser version, (2) this run's share of the daily re-check, oldest read first. Returns ([(class, path)], skipped).

    A file is skipped only when its LIST fingerprint is unchanged AND the prior snapshot still holds the record that
    read produced (same bill, source_path and source_updated): state alone never proves the snapshot has the data.
    """
    order, current = [], []
    for path, listed in listing.items():
        entry = known.get(path)
        fingerprint = _fingerprint(listed)
        bill = prior_bills.get(entry.get("bill")) if entry else None
        if (entry is None or fingerprint is None or entry.get("fp") != fingerprint or bill is None
                or bill.get("source_path") != path or bill.get("source_updated") != entry.get("source_updated")):
            order.append((0, str(entry.get("fetched", "")) if entry else "", path))
        elif entry.get("parser") != PARSER_VERSION:
            order.append((1, str(entry.get("fetched", "")), path))
        else:
            current.append((2, str(entry.get("fetched", "")), path))
    current.sort()
    share = -(-len(listing) // RECHECK_RUNS)
    order.extend(current[:share])
    order.sort()
    return [(klass, path) for klass, _, path in order], len(current) - min(share, len(current))


# The Legislature's FTP server sometimes answers out of step: ftplib then raises error_reply on a stray earlier reply
# ("200 Type set to I."), and every later command on that control connection is suspect. A dropped connection
# (EOFError, OSError) fails every later transfer the same way. Both are recovered by a new connection; error_perm
# (550, no such file) is about the file, not the connection, and is not retried.
CONNECTION_ERRORS = (ftplib.error_reply, ftplib.error_temp, ftplib.error_proto, EOFError, OSError)
MAX_RECONNECTS = 3


def synchronize(conn: ftplib.FTP, prior: dict, max_files: int = 25000, histories: dict | None = None,
                state: dict | None = None, max_histories: int | None = None,
                deadline: float | None = None, reconnect=None) -> tuple[dict, dict]:
    """Read bill-history XML into a snapshot merged over prior.

    state=None reads every file (the original full read). With a state dict ({'paths': ...}, see load_state) only
    new, changed and re-check files are read, at most max_histories of them and none after the time.monotonic()
    deadline; the rest wait for the next run. Fetched entries go to state['pending'] for commit_state.

    reconnect, when given, returns a new logged-in connection. After a connection error the listing, or the one file,
    is tried again on a new connection, at most MAX_RECONNECTS times per run. Connections it opens are closed here.
    """
    incremental = state is not None
    opened: list = []
    reconnects = 0

    def fresh_connection() -> bool:
        nonlocal conn, reconnects
        if reconnect is None or reconnects >= MAX_RECONNECTS:
            return False
        reconnects += 1
        try:
            new = reconnect()
        except CONNECTION_ERRORS as exc:  # Keep the old one: a closed ftplib connection fails with AttributeError.
            print(f"FTP reconnect failed: {exc}", file=sys.stderr)
            return False
        try:
            conn.close()
        except Exception:  # The old connection is being abandoned; nothing on it matters now.
            pass
        conn = new
        opened.append(conn)
        return True

    def read_listing() -> dict[str, dict | None]:
        if incremental:
            try:
                return dict(list_xml(conn))
            except ListingFormatError as exc:
                print(f"LIST not understood, reading without fingerprints: {exc}", file=sys.stderr)
        return {path: None for path in enumerate_xml(conn)}

    try:
        return _synchronize(lambda: conn, fresh_connection, read_listing, prior, max_files, histories, state,
                            max_histories, deadline, lambda: reconnects)
    finally:
        for extra in opened:
            try:
                extra.close()
            except Exception:
                pass


def _synchronize(current, fresh_connection, read_listing, prior, max_files, histories, state, max_histories,
                 deadline, reconnect_count) -> tuple[dict, dict]:
    incremental = state is not None
    try:
        listing = read_listing()
    except CONNECTION_ERRORS as exc:
        if not fresh_connection():
            raise
        print(f"FTP listing failed ({exc}); reconnected and listing again", file=sys.stderr)
        listing = read_listing()
    paths = list(listing)
    if not paths:
        raise RuntimeError("The 90R bulk FTP bill-history listing is empty or unavailable")
    if len(paths) > max_files:
        raise RuntimeError(f"Found {len(paths)} XML paths; refusing unexpected volume above {max_files}")
    previous = {b['id']: b for b in prior.get('bills',[]) if 'id' in b}
    known = state.setdefault("paths", {}) if incremental else {}
    if incremental:
        plan, skipped = plan_fetches(listing, previous, known)
    else:
        plan, skipped = [(0, path) for path in paths], 0
    now = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    parsed = {}
    errors = []
    pending: dict[str, dict] = {}
    attempted = deferred = drift = 0
    for i, (klass, path) in enumerate(plan):
        if ((max_histories is not None and attempted >= max_histories)
                or (deadline is not None and time.monotonic() >= deadline)):
            deferred = len(plan) - i
            break
        attempted += 1
        try:
            try:
                raw = _ftp.ftp_bytes(current(), path)
            except CONNECTION_ERRORS as exc:
                if not fresh_connection():
                    raise
                print(f"FTP error on {path} ({exc}); reconnected and reading it again", file=sys.stderr)
                raw = _ftp.ftp_bytes(current(), path)
        except (ftplib.error_perm, *CONNECTION_ERRORS) as exc:
            errors.append(f"{path}: {exc}")  # No pending entry: the file is read again next run.
            continue
        bill = parse_bill_xml(raw, path)
        if bill:
            parsed[bill['id']] = bill
        if incremental:
            listed = listing[path]
            # A size that differs from the listing means the file was being rewritten: read it again next run.
            whole = not listed or listed.get("size") is None or listed["size"] == len(raw)
            old = known.get(path) or {}
            if klass == 2 and bill and bill.get("source_updated") != old.get("source_updated"):
                drift += 1
            pending[path] = {"fp": _fingerprint(listed) if whole else None, "bill": bill['id'] if bill else None,
                             "source_updated": bill.get("source_updated") if bill else None,
                             "parser": PARSER_VERSION, "fetched": now}
        if attempted % 250 == 0:
            print(f"Inspected {attempted}/{len(plan)} XML files; {len(parsed)} parseable", flush=True)
    min_parsed = max(1, attempted // 3)
    # An incremental run that read only one or two files does not prove the source is broken.
    if attempted and len(parsed) < min_parsed and (not incremental or attempted >= 3):
        raise RuntimeError(f"Could parse only {len(parsed)}/{attempted} files; snapshot left untouched. First errors: {errors[:3]}")
    if incremental:
        state["paths"] = {path: entry for path, entry in known.items() if path in listing}
        state["pending"] = pending
    merged = dict(previous)
    for key,bill in parsed.items():
        old = previous.get(key,{})
        # Manually reviewed impact tags survive later metadata refreshes.
        preserved = {k: old[k] for k in ('agencies','topics','impacts','constituencies','author_profile','notes') if k in old}
        merged[key] = {**old,**bill,**preserved}
    snapshot = {
        'session': '90R',
        'generated_at': '',
        'data_mode': 'official-ftp',
        # Counts that stay put between runs: an incremental run's read count would change the snapshot (and its
        # generated_at) every hour even when no bill changed.
        'coverage_note': f"{len(paths)} bill histories listed on the official bulk FTP; {len(merged)} combined records. Agency inferences are based on available captions and curated overrides.",
        'sources': ['ftp://ftp.legis.state.tx.us/bills/90r/billhistory/', 'https://capitol.texas.gov/billlookup/filedownloads.aspx'],
        'author_profiles': prior.get('author_profiles',{}),
        # Newest filing first, then by bill number as a number (HB 99 before HB 100), not as text.
        'bills': sorted(sorted(merged.values(), key=lambda b: bill_order(b['id'])), key=lambda b: b.get('filed_at') or '', reverse=True),
    }
    popped = pop_history(list(parsed.values()))
    if histories is not None:
        histories.update(popped)
    for bill in merged.values():
        bill.pop('events', None)
        bill.pop('documents', None)
    snapshot['generated_at'] = choose_generated_at(prior, snapshot, dt.datetime.now(dt.timezone.utc))
    # Share of the files this run tried to read. A full read tries all of them, so that case is unchanged.
    incomplete = len(errors) > INCOMPLETE_SHARE * attempted and (not incremental or len(errors) >= 3)
    if incomplete and prior.get('generated_at'):
        snapshot['generated_at'] = prior['generated_at']
    stats = {'listed':len(paths),'parsed':len(parsed),'combined':len(merged),'transfer_errors':len(errors),
             'incomplete':incomplete,'reconnects':reconnect_count()}
    if incremental:
        stats.update({'mode': 'incremental', 'fetched': attempted, 'unchanged': skipped, 'deferred': deferred,
                      'recheck_drift': drift, 'fingerprinted': any(listing.values())})
    return snapshot, stats


def connect() -> ftplib.FTP:
    conn = ftplib.FTP(HOST, timeout=55)
    try:
        conn.login('anonymous', 'legislative-research@example.invalid')
    except BaseException:
        conn.close()
        raise
    return conn


# Written after every run that published a snapshot, beside bills.json. bills.json's generated_at moves only when the
# data changes (or every HEARTBEAT), so it cannot tell a quiet Legislature from a stopped job; checked_at can.
# Kept outside purge_cache.PREFIXES: rewriting it every hour must not purge the edge.
STATUS_NAME = 'sync-status.json'
STATUS_FORMAT = 'texas-bill-sync-status-v1'


def write_status(path: Path, snapshot: dict, stats: dict, failures: list[str], now: dt.datetime | None = None) -> None:
    now = now or dt.datetime.now(dt.timezone.utc)
    status = {'format': STATUS_FORMAT, 'checked_at': now.astimezone(dt.timezone.utc).isoformat().replace('+00:00', 'Z'),
              'generated_at': snapshot.get('generated_at'), 'heartbeat_hours': HEARTBEAT.total_seconds() / 3600,
              'listed': stats.get('listed'), 'transfer_errors': stats.get('transfer_errors'),
              'reconnects': stats.get('reconnects', 0), 'incomplete': bool(stats.get('incomplete')),
              'failures': list(failures)}
    temp = path.with_suffix('.json.tmp')
    temp.write_text(json.dumps(status, indent=2) + '\n', encoding='utf-8')
    os.replace(temp, path)
