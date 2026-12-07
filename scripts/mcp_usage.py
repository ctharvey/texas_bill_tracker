"""Read-only report on the MCP usage log: what agents called, how it went, and what was dropped.

Run inside the container against the log file the MCP endpoint writes (scripts/atlas/mcp_usage.py). The database is
opened read-only, so the report can never change or lock the log. Standard library only, no atlas import.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3
import sys
import time

DAY = 86400
TOP = 10
TOP_ERRORS = 5


def _percentile(values: list[int], percent: int) -> int:
    """Nearest-rank percentile: the smallest value at or above `percent` of the sorted sample."""
    ordered = sorted(values)
    rank = max(1, -(-len(ordered) * percent // 100))
    return ordered[min(rank, len(ordered)) - 1]


def _filter_label(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, dict):
        return json.dumps(value, sort_keys=True, separators=(",", ":"))
    return str(value)


def _client(client_name: str, ua: str) -> str:
    """A client label: the declared name, else the User-Agent product, else unknown."""
    return client_name or ua or "(unknown)"


def _section(title: str, lines: list[str]) -> list[str]:
    return [title, *(f"  {line}" for line in lines)] if lines else [title, "  (none)"]


def _counted(title: str, counts: Counter, limit: int | None = None) -> list[str]:
    items = counts.most_common(limit)
    return _section(title, [f"{name}  {count}" for name, count in items])


def summary(conn: sqlite3.Connection, days: int, now: float | None = None) -> str:
    """A plain-text report over the calls of the last `days` days."""
    now = time.time() if now is None else now
    since = int(now - days * DAY)
    rows = conn.execute("SELECT ts, tool, client_name, ua_product, protocol, outcome, error_code, duration_ms, args "
                        "FROM calls WHERE ts >= ? ORDER BY ts", (since,)).fetchall()
    days_seen, tools, clients = Counter(), Counter(), Counter()
    protocols, outcomes, errors = Counter(), Counter(), Counter()
    durations: dict[str, list[int]] = {}
    filters, bills = Counter(), Counter()
    for ts, tool, client_name, ua, protocol, outcome, error_code, duration_ms, args in rows:
        days_seen[time.strftime("%Y-%m-%d", time.gmtime(ts))] += 1
        tools[tool or "(no tool: discover, list, handshake)"] += 1
        clients[_client(client_name, ua)] += 1
        protocols[protocol] += 1
        outcomes[outcome] += 1
        if outcome != "ok" and error_code:
            errors[error_code] += 1
        durations.setdefault(tool or "(no tool)", []).append(duration_ms)
        try:
            parsed = json.loads(args)
        except ValueError:
            continue
        if not isinstance(parsed, dict):
            continue
        for name, value in parsed.items():
            if name not in ("limit", "offset"):
                filters[f"{name}={_filter_label(value)}"] += 1
        if isinstance(parsed.get("id"), str):
            bills[parsed["id"]] += 1
    counters = dict(conn.execute("SELECT name, value FROM counters").fetchall())
    lines = [f"MCP usage, last {days} day(s) from {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(since))}",
             f"calls: {len(rows)}"]
    lines += _counted("calls per UTC day", days_seen)
    lines += _counted("calls per tool", tools)
    lines += _counted("calls per client", clients)
    lines += _counted("calls per protocol", protocols)
    lines += _counted("outcomes", outcomes)
    lines += _counted("top error codes", errors, TOP_ERRORS)
    lines += _section("duration ms per tool (p50 / p95)", [
        f"{tool}  {_percentile(values, 50)} / {_percentile(values, 95)}  ({len(values)} calls)"
        for tool, values in sorted(durations.items())])
    lines += _counted("top filters", filters, TOP)
    lines += _counted("top bill ids", bills, TOP)
    lines += _section("queue drops and writer errors", [f"dropped  {counters.get('dropped', 0)}",
                                                        f"errors  {counters.get('errors', 0)}"])
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", type=Path, help="The MCP usage SQLite file")
    parser.add_argument("--days", type=int, default=1, help="How many days back to report (default 1)")
    args = parser.parse_args(argv)
    if not args.db.is_file():
        print(f"mcp_usage: no usage log at {args.db}", file=sys.stderr)
        return 1
    try:
        conn = sqlite3.connect(f"file:{args.db.as_posix()}?mode=ro", uri=True)
    except sqlite3.Error as error:
        print(f"mcp_usage: cannot open {args.db}: {error}", file=sys.stderr)
        return 1
    try:
        print(summary(conn, args.days), end="")
    except sqlite3.Error as error:
        print(f"mcp_usage: cannot read {args.db}: {error}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
