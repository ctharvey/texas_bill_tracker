"""Privacy-first usage log for the public MCP endpoint: what was called and how it went, never who called.

Each row holds the method, tool, protocol, client name and version, the User-Agent product token, the outcome, an
error code, the duration, the result size and the sanitized arguments. There is deliberately no column for an
address, a raw User-Agent, an origin, a request id or a key, so the log cannot become a record of who asked what.
The log lives in its own SQLite file (never the lists database) and is written by one daemon thread from a bounded
queue, so a slow disk never delays a response. Standard library only.
"""
from __future__ import annotations

import json
from pathlib import Path
import queue
import re
import sqlite3
import threading
import time

OUTCOMES = ("ok", "tool_error", "protocol_error", "rate_limited", "server_error")
COLUMNS = ("ts", "method", "tool", "protocol", "client_name", "client_version", "ua_product", "outcome",
           "error_code", "duration_ms", "result_bytes", "args")
TEXT_LIMITS = {"method": 60, "tool": 60, "protocol": 60, "client_name": 80, "client_version": 80,
               "ua_product": 40, "error_code": 20}
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
UA_CUT = re.compile(r"[();,]")
BILL_ID = re.compile(r"[A-Z]{2,4}[0-9]{1,5}")
VERSION = re.compile(r"[A-Za-z0-9]{1,6}")
SECTION = re.compile(r"[A-Za-z0-9.\-]{1,20}")
CODE = re.compile(r"[A-Za-z]{2,4}")
MEMBER_CODE = re.compile(r"[A-Za-z0-9]{1,12}")
CHAPTER = re.compile(r"[A-Za-z0-9.\-]{1,12}")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
COUNTY = re.compile(r"[A-Za-z .'\-]+")
DIGITS = re.compile(r"[0-9]{1,3}")
KINDS = frozenset({"filed", "actions", "reviews"})
CHAMBERS = frozenset({"house", "senate"})
REVIEWED = frozenset({"yes", "no", "true", "false", "1", "0"})
COORDINATES = ("latitude", "longitude", "lat", "lon")
COORDINATES_TOOL = "find_my_legislators"
DROP = object()
STOP = object()
CREATE_CALLS = """CREATE TABLE IF NOT EXISTS calls (ts INTEGER NOT NULL, method TEXT NOT NULL, tool TEXT NOT NULL,
                  protocol TEXT NOT NULL, client_name TEXT NOT NULL, client_version TEXT NOT NULL,
                  ua_product TEXT NOT NULL, outcome TEXT NOT NULL, error_code TEXT NOT NULL,
                  duration_ms INTEGER NOT NULL, result_bytes INTEGER NOT NULL, args TEXT NOT NULL)"""
CREATE_INDEX = "CREATE INDEX IF NOT EXISTS calls_ts ON calls(ts)"
CREATE_COUNTERS = "CREATE TABLE IF NOT EXISTS counters (name TEXT PRIMARY KEY, value INTEGER NOT NULL)"
INSERT_CALL = f"INSERT INTO calls ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})"


def clean_text(value, limit: int) -> str:
    """A string with control characters removed and cut to `limit` characters; anything else is empty."""
    if not isinstance(value, str):
        return ""
    return CONTROL.sub("", value).strip()[:limit]


def ua_product(user_agent: str | None) -> str:
    """The product token of a User-Agent ("python-httpx/0.28.1"), never the whole string."""
    if not isinstance(user_agent, str):
        return ""
    parts = user_agent.split()
    return clean_text(UA_CUT.split(parts[0])[0], 40) if parts else ""


def _bill_id(value):
    if not isinstance(value, str):
        return DROP
    text = value.strip().upper()
    return text if BILL_ID.fullmatch(text) else DROP


def _version(value):
    return value if isinstance(value, str) and VERSION.fullmatch(value) else DROP


def _section(value):
    return value if isinstance(value, str) and SECTION.fullmatch(value) else DROP


def _code(value):
    return value if isinstance(value, str) and CODE.fullmatch(value) else DROP


def _member_code(value):
    return value if isinstance(value, str) and MEMBER_CODE.fullmatch(value) else DROP


def _chapter(value):
    return value if isinstance(value, str) and CHAPTER.fullmatch(value) else DROP


def _kind(value):
    text = value.strip().lower() if isinstance(value, str) else ""
    return text if text in KINDS else DROP


def _chamber(value):
    text = value.strip().lower() if isinstance(value, str) else ""
    return text if text in CHAMBERS else DROP


def _reviewed(value):
    text = value.strip().lower() if isinstance(value, str) else ""
    return text if text in REVIEWED else DROP


PARTIES = frozenset({"democratic", "republican", "bipartisan"})  # What the search party filter documents.


def _party(value):
    text = value.strip().lower() if isinstance(value, str) else ""
    return text if text in PARTIES else (True if text else DROP)


def _date(value):
    return value if isinstance(value, str) and DATE.fullmatch(value) else DROP


def _int(value):
    if isinstance(value, bool) or not isinstance(value, int):
        return DROP
    return min(max(value, 0), 100_000)


def _district(value):
    if isinstance(value, str) and DIGITS.fullmatch(value.strip()):
        value = int(value.strip())
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 200:
        return DROP
    return value


def _free(value):
    # Free text (a query, a place, a name) is recorded as "something was asked", never as what was asked.
    return True if isinstance(value, str) and value.strip() else DROP


def _view_key(value):
    return {"input": "view_key"}


def _coordinates(value):
    return DROP  # The marker is added once per row by sanitize_args; the numbers are never stored.


VALIDATORS = {"bill_id": _bill_id, "version": _version, "section": _section, "code": _code,
              "member_code": _member_code, "chapter": _chapter, "kind": _kind, "chamber": _chamber,
              "party": _party, "reviewed": _reviewed, "date": _date, "int": _int, "district": _district, "free": _free, "view_key": _view_key,
              "coordinates": _coordinates}
TOOL_ARGS = {
    "search_bills": {"q": "free", "chamber": "chamber", "topic": "known", "agency": "known",
                     "location": "free", "party": "party", "reviewed": "reviewed", "filed_from": "date",
                     "filed_to": "date", "limit": "int", "offset": "int"},
    "get_bill": {"id": "bill_id"},
    "get_bill_history": {"id": "bill_id"},
    "get_bill_text": {"id": "bill_id", "version": "version", "section": "section", "max_chars": "int"},
    "get_related_bills": {"id": "bill_id", "limit": "int"},
    "list_recent_activity": {"kind": "kind", "since": "date", "limit": "int"},
    "get_data_status": {},
    "list_topics": {},
    "list_agencies": {"name": "free"},
    "get_watchlist": {"view_key": "view_key"},
    "find_bills_by_statute": {"code": "code", "section": "section"},
    "get_law": {"code": "code", "section": "section", "max_chars": "int"},
    "get_chapter": {"code": "code", "chapter": "chapter"},
    "find_bills_by_place": {"place": "free"},
    "find_my_legislators": {"latitude": "coordinates", "longitude": "coordinates", "lat": "coordinates",
                            "lon": "coordinates", "county": "free", "house_district": "district",
                            "senate_district": "district"},
    "list_legislators": {"chamber": "chamber", "party": "party", "name": "free"},
    "get_legislator": {"code": "member_code", "name": "free"},
}


def sanitize_args(tool: str | None, arguments, known: dict | None = None) -> dict:
    """The arguments worth keeping for `tool`: allow-listed, validated, and with free text reduced to a flag.

    `known` maps "topic" and "agency" to the set of lowercase public values in the loaded index; a topic or agency
    is kept only when it is in that set, otherwise (or with no `known`) it is stored as true."""
    if not isinstance(tool, str) or not isinstance(arguments, dict):
        return {}
    allowed = TOOL_ARGS.get(tool)
    if not allowed:
        return {}
    kept = {}
    for name in sorted(arguments):
        validator = allowed.get(name)
        if validator is None:
            continue
        if validator == "known":
            given = arguments[name]
            text = given.strip().lower() if isinstance(given, str) else ""
            value = text if text and text in (known or {}).get(name, ()) else (True if text else DROP)
        else:
            value = VALIDATORS[validator](arguments[name])
        if value is not DROP:
            kept[name] = value
    if tool == COORDINATES_TOOL and any(name in arguments for name in COORDINATES):
        kept["location"] = {"input": "coordinates"}
    return dict(sorted(kept.items()))


def _as_int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


class UsageLog:
    """A bounded, best-effort log of MCP calls in its own SQLite file; a failure here never reaches a caller."""

    def __init__(self, path, *, clock=time.time, queue_size: int = 1000, retention_days: int = 90,
                 prune_every: int = 86400):
        self.path = Path(path)
        self.clock, self.retention_days, self.prune_every = clock, retention_days, prune_every
        self.enabled, self.dropped, self.errors = False, 0, 0
        self.lock = threading.Lock()
        self.counts_lock = threading.Lock()
        self.queue: queue.Queue = queue.Queue(maxsize=queue_size)
        self.db = None
        self.thread = None
        self._stopping = threading.Event()
        self._last_prune = 0.0
        self._persisted = (0, 0)
        try:
            self.db = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
            with self.lock:
                self.db.execute("PRAGMA journal_mode=WAL")
                self.db.execute(CREATE_CALLS)
                self.db.execute(CREATE_INDEX)
                self.db.execute(CREATE_COUNTERS)
        except (OSError, sqlite3.Error):
            self._discard()
            return
        self.enabled = True
        self.thread = threading.Thread(target=self._run, name="mcp-usage", daemon=True)
        self.thread.start()

    def record(self, row: dict) -> bool:
        """Queues one call row; never blocks and never raises (a full queue is counted and dropped)."""
        try:
            if not self.enabled:
                return False
            item = self._row(row)
            try:
                self.queue.put_nowait(item)
            except queue.Full:
                self._count("dropped")
                return False
            return True
        except Exception:
            self._count("errors")
            return False

    def flush(self, timeout: float = 5.0) -> bool:
        """Waits up to `timeout` seconds for queued rows to be written; False if any are still pending."""
        if not self.enabled:
            return False
        deadline = time.monotonic() + timeout
        with self.queue.all_tasks_done:
            while self.queue.unfinished_tasks:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self.queue.all_tasks_done.wait(remaining)
        return True

    def prune_now(self) -> int:
        """Deletes rows past retention now and returns how many went; 0 on any failure."""
        return self._prune() if self.enabled else 0

    def close(self) -> None:
        """Stops the writer thread and closes the file; safe to call more than once."""
        if not self.enabled:
            return
        self.enabled = False
        self._stopping.set()
        try:
            self.queue.put_nowait(STOP)
        except queue.Full:
            pass
        thread, self.thread = self.thread, None
        if thread is not None:
            thread.join(2.0)
        with self.lock:
            try:
                self.db.close()
            except sqlite3.Error:
                pass

    def _discard(self) -> None:
        if self.db is not None:
            try:
                self.db.close()
            except sqlite3.Error:
                pass
        self.db = None

    def _count(self, name: str) -> None:
        with self.counts_lock:
            setattr(self, name, getattr(self, name) + 1)

    def _row(self, row: dict) -> tuple:
        if not isinstance(row, dict):
            row = {}
        outcome = row.get("outcome")
        args = row.get("args")
        return (int(self.clock()), clean_text(row.get("method"), TEXT_LIMITS["method"]),
                clean_text(row.get("tool"), TEXT_LIMITS["tool"]),
                clean_text(row.get("protocol"), TEXT_LIMITS["protocol"]),
                clean_text(row.get("client_name"), TEXT_LIMITS["client_name"]),
                clean_text(row.get("client_version"), TEXT_LIMITS["client_version"]),
                clean_text(row.get("ua_product"), TEXT_LIMITS["ua_product"]),
                outcome if outcome in OUTCOMES else "server_error",
                clean_text(row.get("error_code"), TEXT_LIMITS["error_code"]),
                _as_int(row.get("duration_ms")), _as_int(row.get("result_bytes")),
                json.dumps(args, sort_keys=True, separators=(",", ":")) if isinstance(args, dict) else "{}")

    def _run(self) -> None:
        self._prune()
        while True:
            try:
                item = self.queue.get(timeout=1.0)
            except queue.Empty:
                if self._stopping.is_set():
                    return
                self._maybe_prune()
                self._persist_counters()
                continue
            try:
                if item is STOP:
                    return
                self._write(item)
                self._maybe_prune()
                self._persist_counters()
            finally:
                self.queue.task_done()

    def _write(self, item: tuple) -> None:
        try:
            with self.lock:
                self.db.execute(INSERT_CALL, item)
        except Exception:
            self._count("errors")  # The thread must survive a locked or damaged file.

    def _cutoff(self) -> int:
        return int(self.clock() - self.retention_days * 86400)

    def _prune(self) -> int:
        try:
            with self.lock:
                deleted = self.db.execute("DELETE FROM calls WHERE ts < ?", (self._cutoff(),)).rowcount
            self._last_prune = self.clock()
            return max(deleted, 0)
        except Exception:
            self._count("errors")
            return 0

    def _maybe_prune(self) -> None:
        if self.clock() - self._last_prune >= self.prune_every:
            self._prune()

    def _persist_counters(self) -> None:
        counts = (self.dropped, self.errors)
        if counts == self._persisted:
            return
        try:
            with self.lock:
                self.db.executemany("INSERT OR REPLACE INTO counters (name, value) VALUES (?, ?)",
                                    (("dropped", counts[0]), ("errors", counts[1])))
            self._persisted = counts
        except Exception:
            self._count("errors")
