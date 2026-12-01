"""Small file helpers and the run-trouble flag the review stages share."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
import threading


def utc_stamp(seconds_from_now: float = 0) -> str:
    moment = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=seconds_from_now)
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def _read_json(path: Path):
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
# Set by anything that makes a $0 run not idle: a capacity refusal (work deferred), a publish error (output kept
# unchanged by failure, not by having nothing to say).
RUN_TROUBLE = threading.Event()
