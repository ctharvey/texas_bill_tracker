"""Held calls, account stops and the worker's stop signal: what ends a bill, a pass or the run."""
from __future__ import annotations

from pathlib import Path
import re
import threading
import time
import traceback

from atlas.llm.extraction_cache import (
    AlreadyBilled, ApiStopped, BudgetExceeded, CacheBusy, CacheCoolingDown, CapacityUnavailable, LongContext,
    NotSubmitted, OutcomeUnresolved, UnresolvedCall, atomic_json
)
from atlas.review.documents import MarkdownOnly


# Only these not-submitted reasons are specific to one bill. Every other one (budget, unresolved billing,
# missing key or dependencies) is environmental and stops the run, so bills are never marked seen in bulk.
PER_BILL_NOT_SUBMITTED = ("LongContext", "AlreadyBilled", "BatchLimit", "RedoHeld")
# OutcomeUnresolved covers both a leftover pending row and the held-call cap.
UNRESOLVED_STEP = ("an earlier call's outcome is unresolved; list calls with scripts/flex_boundary.py --cache-dir "
                   "CACHE, then --hold a leftover pending one or --release a reconciled held one")
NOT_SUBMITTED_STEPS = {
    "BudgetExceeded": "spending limit reached; queued work resumes in the next run",
    "OutcomeUnresolved": UNRESOLVED_STEP,
    "LedgerUnavailable": "the spend ledger could not be read; check the cache directory's disk and permissions",
}
# Review errors the worker loop records against one bill and continues past; any other error stops the run.
PER_BILL_ERRORS = (CacheCoolingDown, CacheBusy, CapacityUnavailable, OSError, ValueError)
MAX_DAILY_USD = 5  # authorized daily ceiling; --daily-budget cannot exceed it


def held_outcome(error: BaseException) -> bool:
    """One call of this bill waits for an operator and is never resent by itself: an earlier outcome the cache
    refuses to resend, or a new unknown outcome the flex boundary booked at its bound and held. Only that bill
    waits; the ledger (a pending row, or the held-call cap) still stops every new call when it must."""
    return isinstance(error, UnresolvedCall) or getattr(error, "held", False) is True


def held_note(error: BaseException) -> str:
    key = getattr(error, "request_key", None)
    return ("request %s; check the provider usage log, then release it with "
            "scripts/flex_boundary.py --cache-dir CACHE --release %s" % (key, key)) if key else ""


class WorkerStopped(RuntimeError):
    """A stop this module raises. Its message holds only type names and request keys, so it is safe to print."""


# A quota, billing or key stop writes this marker; runs starting within ACCOUNT_BACKOFF_S of it exit at once, so a
# timer that restarts the worker every few minutes does not hammer a stopped account.
ACCOUNT_STOP = "account_stop.json"
ACCOUNT_BACKOFF_S = 3600


# What an account stop means, by the provider's error code (cth_flex keeps a sanitized code token, never the message).
# Matched exactly; a key ending in "_" matches as a prefix. Anything else gets ACCOUNT_UNKNOWN.
ACCOUNT_PROBLEMS = (
    ("insufficient_quota", "out of credits", "add credits to the OpenAI account"),
    ("credit_balance_", "out of credits", "add credits to the OpenAI account"),
    ("billing_hard_limit_reached", "spending limit reached", "raise the limit in the OpenAI usage settings"),
    ("provider_quota_exhausted", "provider quota used up", "raise it or wait for it to reset"),
    ("quota", "quota or billing refused", "check the OpenAI account's credits and limits"),
    ("invalid_api_key", "API key refused", "check the key in /etc/texas-bill-review.env"),
    ("auth", "API key or permissions refused", "check the key in /etc/texas-bill-review.env"),
)
ACCOUNT_UNKNOWN = ("account refused", "check the OpenAI account's credits, limits and API key")
SAFE_CODE = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")


def account_code(value) -> str | None:
    """A provider error code fit to print (a short lowercase token), else None. Takes an error or a stored code."""
    code = value if isinstance(value, str) else getattr(value, "code", None)
    return code if isinstance(code, str) and SAFE_CODE.fullmatch(code) else None


def account_problem(code: str | None) -> tuple[str, str]:
    """(what is wrong, what to do) for a provider code."""
    for key, problem, action in ACCOUNT_PROBLEMS:
        if code is not None and (code == key or key.endswith("_") and code.startswith(key)):
            return problem, action
    return ACCOUNT_UNKNOWN


def account_summary(code: str | None) -> str:
    """E.g. 'OUT OF CREDITS (provider code insufficient_quota); add credits to the OpenAI account'."""
    problem, action = account_problem(code)
    return "%s%s; %s" % (problem.upper(), " (provider code %s)" % code if code else "", action)


def account_error(error: BaseException) -> bool:
    return isinstance(error, ApiStopped) or getattr(error, "code", None) in (
        "insufficient_quota", "invalid_api_key", "billing_hard_limit_reached")


def unresolved_keys(budget) -> list[str] | None:
    """Pending ledger rows no call of this run has in flight (an unknown outcome); None when unreadable."""
    try:
        return sorted(key for day in budget.ledger.values() for key, row in day.items()
                      if isinstance(row, dict) and row.get("state") == "pending")
    except Exception:  # noqa: BLE001 - unreadable counts as unresolved (fails closed)
        return None


# Set by SIGTERM (systemctl stop, shutdown). No new bill or pass starts and a pause ends; bills in flight finish
# and are recorded, so their calls settle instead of being left pending for the next run to hold
# (CRASH_HOLD_LIMIT a day). test_review_stop.py covers it.
STOP_REQUESTED = threading.Event()


def request_stop(signum, frame) -> None:
    STOP_REQUESTED.set()  # only sets a flag: never raises or prints in the middle of a send or settle


def stops_run(error: BaseException, budget) -> bool:
    """Whether an error one bill raised is about the whole worker (account, environment, an unknown outcome still
    pending in the ledger) rather than that bill. Only these stop the run; any other error fails just its bill."""
    if held_outcome(error) or isinstance(error, (AlreadyBilled, LongContext)):
        return False
    if isinstance(error, (WorkerStopped, NotSubmitted, MarkdownOnly)) or account_error(error):
        return True
    keys = unresolved_keys(budget)
    return keys is None or bool(keys)


def stop_worker(error: BaseException, cache_dir: Path, bill_id: str, where: str = "") -> SystemExit:
    print(bill_id, "stopped", type(error).__name__ + where, "-", next_step(error), flush=True)
    if account_error(error):
        try:
            atomic_json(cache_dir / ACCOUNT_STOP, {"stopped_at": time.time(), "reason": type(error).__name__,
                                                   "code": account_code(error)})
        except OSError:
            pass
    return SystemExit(2)


def next_step(error: BaseException) -> str:
    """What the operator does about one error line. Never includes the error's own text (SDK messages may carry
    request or credential details); `WorkerStopped` messages are built here and are the one exception."""
    if isinstance(error, WorkerStopped):
        return str(error)
    if held_outcome(error):
        return held_note(error) or UNRESOLVED_STEP
    if isinstance(error, (CacheCoolingDown, CacheBusy)):
        return "retried automatically in a later run"
    if isinstance(error, CapacityUnavailable):
        return "provider capacity; retried automatically"
    if isinstance(error, BudgetExceeded):
        return "spending limit reached; queued work resumes in the next run"
    if isinstance(error, OutcomeUnresolved):
        return UNRESOLVED_STEP
    if isinstance(error, ApiStopped) or getattr(error, "code", None) in (
            "insufficient_quota", "invalid_api_key", "billing_hard_limit_reached"):
        return ("provider account stop, %s. Nothing was billed; runs retry once an hour until it is fixed (delete "
                "CACHE/%s to retry sooner)" % (account_summary(account_code(error)), ACCOUNT_STOP))
    if isinstance(error, MarkdownOnly):
        return "run with --input markdown"
    if isinstance(error, (OSError, ValueError)):
        return "retried in a later run; repeated new failures stop the run as a likely outage"
    frames = traceback.extract_tb(error.__traceback__)[-2:]
    where = " <- ".join("%s:%d in %s" % (Path(f.filename).name, f.lineno, f.name) for f in reversed(frames))
    return "unexpected error%s; the bill waits at the end of the queue and other bills go on" % (
        " at " + where if where else "")


def check_limits(daily_limit: float | None, run_limit: float | None) -> None:
    # None/None disables the spending ceilings only; reservation and double-billing checks still apply.
    if (daily_limit is None) != (run_limit is None):
        raise ValueError("Disable both limits or neither")
    if daily_limit is not None and (not 0 < daily_limit <= MAX_DAILY_USD or not 0 < run_limit <= daily_limit):
        raise ValueError("Limits must satisfy 0 < run limit <= daily limit <= $%d" % MAX_DAILY_USD)
