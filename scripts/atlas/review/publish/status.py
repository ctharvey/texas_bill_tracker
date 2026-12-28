"""The progress page's status.json."""
from __future__ import annotations

from pathlib import Path

from atlas.llm.extraction_cache import atomic_json
from atlas.review.files import utc_stamp


def publish_status(out: Path, queue: dict, *, current: str | None, upcoming: list[str], running: bool,
                   waiting_until: str | None = None, in_progress: list[str] | None = None,
                   run_started_at: str | None = None, pass_name: str | None = None,
                   passes: dict | None = None, pass_jobs: list | None = None, held_redos: int = 0,
                   limit_reached_on: str | None = None) -> None:
    # Public progress view: bill ids, states and counts only, never costs, reasons or review content.
    # `in_progress`: every bill a worker holds now (several with --workers); `current` stays for older readers.
    # `pass`: review, entities, topics or audit while one runs; `passes`: {name: {due, checked}} bill counts.
    # `pass_jobs`: the later pass's bills in flight, [{"bill", "job"}], one per slot; job is a fixed step name.
    # `held_redos`: bills whose finished review the safety stop kept from being redone (redo_stop.py): a code mistake.
    # `limit_reached_on`: the ledger day (YYYY-MM-DD) whose spending limit paused the run; never an amount.
    # These are written only while set; readers treat a missing field as none.
    active = list(dict.fromkeys(in_progress if in_progress is not None else ([current] if current else [])))
    status = {"format": "texas-bill-luna-status-v1", "updated_at": utc_stamp(),
                      "running": running, "current": current,
                      "in_progress": active, "upcoming": upcoming, "waiting_until": waiting_until,
                      "reviewed": list(queue.get("seen", [])), "retry": list(queue.get("retry", [])),
                      "failed": {k: v.get("stage") for k, v in queue.get("failed", {}).items()},
                      "run_started_at": run_started_at, "pass": pass_name, "passes": passes or {}}
    if pass_jobs:
        status["pass_jobs"] = list(pass_jobs)
    if held_redos:
        status["held_redos"] = held_redos
    if limit_reached_on:
        status["limit_reached_on"] = limit_reached_on
    atomic_json(out, status, mode=0o644)


def try_publish_status(out: Path | None, queue: dict, **kwargs) -> None:
    if out is None:
        return
    try:
        publish_status(out, queue, **kwargs)
    except OSError as error:
        # Progress display only; never stop a review run over it.
        print("Status publish failed:", type(error).__name__, flush=True)
