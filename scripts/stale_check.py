"""Alert when Texas Bill Atlas data or timers go stale.

texas-bill-stale.timer runs this every 30 minutes. It reads the live files under the web root
(/var/www/html/texas-bill-atlas/live) and asks systemd about the other timers. Problems are posted
to ALERT_WEBHOOK_URL from /etc/texas-bill-alert.env (the same optional file texas-bill-alert@.service
reads). A problem alerts once, reminds every 24 hours while it lasts, and recovers once. A paused
review budget posts one notice per Chicago day.

    python3 stale_check.py              # check and post
    python3 stale_check.py --dry-run    # print, do not post or save state
    python3 stale_check.py --test-message
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - stdlib has it on supported Pythons
    ZoneInfo = None

LIVE = Path(os.environ.get("TBA_LIVE_DIR", "/var/www/html/texas-bill-atlas/live"))
DEFAULT_STATE_DIR = Path("/var/lib/texas-bill-stale")
STATE_DIR = Path(os.environ.get("STATE_DIRECTORY") or DEFAULT_STATE_DIR)
STATE_FILE_NAME = "state.json"

# Limits shared with scripts/daily_check.py.
RUN_MAX_AGE_HOURS = 2.5   # live/sync-status.json checked_at
AGENT_MAX_LAG_HOURS = 2   # agent edition may trail a snapshot this young
MAX_AGE_HOURS = {"members": 30, "reviews": 3}
REVIEWS_MAX_AGE_HOURS = MAX_AGE_HOURS["reviews"]
MEMBERS_MAX_AGE_HOURS = MAX_AGE_HOURS["members"]

TIMERS = {
    "texas-bill-atlas.timer": 1.0,
    "texas-bill-data.timer": RUN_MAX_AGE_HOURS,
    "texas-bill-review.timer": None,  # active only: a review run can be long
    "texas-bill-members.timer": MAX_AGE_HOURS["members"],
    "texas-bill-law.timer": 8 * 24.0,
    "texas-bill-agent.timer": 2.5,
    "texas-bill-og.timer": 2.5,
    "texas-bill-captions.timer": 2.5,
    "texas-bill-atlas-sync-backup.timer": 30.0,  # installed from deploy/sync/backup
}

NAME_BILL_DATA = "bill data"
NAME_REVIEWS = "reviews"
NAME_MEMBERS = "members"
NAME_AGENT = "agent edition"
NAME_REVIEWS_PAUSED = "reviews paused"
PAUSED_NOTICE = "AI reviews hit today's $5 limit and resume tomorrow"

MAX_POST_CHARS = 1900
REMIND_HOURS = 24
FUTURE_TOLERANCE = timedelta(minutes=10)
SYSTEMCTL_TIMEOUT_SECONDS = 4
POST_TIMEOUT_SECONDS = 20
OVERALL_BUDGET_SECONDS = 55
USER_AGENT = "texas-bill-atlas-stale-check/1"
TEST_MESSAGE = "Texas Bill Atlas stale-data alert test message."


class Message:
    __slots__ = ("text", "key", "entry")

    def __init__(self, text, key, entry):
        self.text = text
        self.key = key
        self.entry = entry


def load_json(path):
    """(data, error) with error 'missing', 'unreadable' or 'malformed'."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, "missing"
    except OSError:
        return None, "unreadable"
    try:
        return json.loads(text), None
    except ValueError:
        return None, "malformed"


def file_problem(label, relative, error):
    if error == "missing":
        return f"{label} is missing (live/{relative})"
    if error == "unreadable":
        return f"{label} cannot be read (live/{relative})"
    return f"{label} is not valid JSON (live/{relative})"


def parse_stamp(value, now):
    """(aware UTC datetime, None) or (None, reason). Rejects missing, naive and future values."""
    if value is None:
        return None, "is missing"
    if not isinstance(value, str) or not value.strip():
        return None, "is not a timestamp"
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None, "is not a timestamp"
    if parsed.tzinfo is None:
        return None, "has no time zone"
    parsed = parsed.astimezone(timezone.utc)
    if parsed - now > FUTURE_TOLERANCE:
        return None, "is more than 10 minutes in the future"
    return parsed, None


def timestamp_file_check(label, relative, field, limit_hours, now, live):
    data, error = load_json(live / relative)
    if error:
        return False, file_problem(f"{label} file", relative, error)
    if not isinstance(data, dict):
        return False, f"{label} is malformed (live/{relative} is not a JSON object)"
    stamp, reason = parse_stamp(data.get(field), now)
    if reason:
        return False, f"{label} {field} {reason} (live/{relative})"
    age = max(0.0, (now - stamp).total_seconds() / 3600)
    if age > limit_hours:
        return False, f"{label} is {age:.1f} h old (limit {limit_hours:g} h)"
    return True, f"{label} is {age:.1f} h old"


def check_bill_data(now, live=None):
    return timestamp_file_check("Bill data", "sync-status.json", "checked_at", RUN_MAX_AGE_HOURS, now,
                                Path(live) if live is not None else LIVE)


def check_reviews(now, live=None):
    return timestamp_file_check("AI reviews", "luna/status.json", "updated_at", REVIEWS_MAX_AGE_HOURS, now,
                                Path(live) if live is not None else LIVE)


def check_members(now, live=None):
    return timestamp_file_check("Member roster", "members.json", "generated_at", MEMBERS_MAX_AGE_HOURS, now,
                                Path(live) if live is not None else LIVE)


def check_agent_edition(now, live=None):
    live = Path(live) if live is not None else LIVE
    snapshot, error = load_json(live / "bills.json")
    if error:
        return False, file_problem("Bill snapshot file", "bills.json", error)
    if not isinstance(snapshot, dict):
        return False, "Bill snapshot is malformed (live/bills.json is not a JSON object)"
    snapshot_stamp, reason = parse_stamp(snapshot.get("generated_at"), now)
    if reason:
        return False, f"Bill snapshot generated_at {reason} (live/bills.json)"
    agent, error = load_json(live / "agent" / "data" / "bills.json")
    if error:
        return False, file_problem("Agent edition file", "agent/data/bills.json", error)
    if not isinstance(agent, dict):
        return False, "Agent edition is malformed (live/agent/data/bills.json is not a JSON object)"
    field = "data_as_of" if "data_as_of" in agent and "bill_data_as_of" not in agent else "bill_data_as_of"
    built, reason = parse_stamp(agent.get(field), now)
    if reason:
        return False, f"Agent edition {field} {reason} (live/agent/data/bills.json)"
    if built >= snapshot_stamp:
        return True, "Agent edition matches the live bill snapshot"
    lag = max(0.0, (now - snapshot_stamp).total_seconds() / 3600)
    if lag > AGENT_MAX_LAG_HOURS:
        return False, (f"Agent edition was built from older bill data and the snapshot is "
                       f"{lag:.1f} h old (limit {AGENT_MAX_LAG_HOURS:g} h)")
    return True, f"Agent edition rebuild pending ({lag:.1f} h old snapshot)"


def _us_central_dst(now):
    utc = now.astimezone(timezone.utc)

    def sunday(month, nth):
        first = datetime(utc.year, month, 1, tzinfo=timezone.utc).date()
        return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1))

    start = datetime.combine(sunday(3, 2), datetime.min.time(), timezone.utc) + timedelta(hours=8)
    end = datetime.combine(sunday(11, 1), datetime.min.time(), timezone.utc) + timedelta(hours=7)
    return start <= utc < end


def chicago_today(now=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if ZoneInfo is not None:
        try:
            return now.astimezone(ZoneInfo("America/Chicago")).date().isoformat()
        except Exception:
            pass
    offset = -5 if _us_central_dst(now) else -6
    return now.astimezone(timezone(timedelta(hours=offset))).date().isoformat()


def paused_day(now, live=None):
    live = Path(live) if live is not None else LIVE
    data, error = load_json(live / "luna" / "status.json")
    if error or not isinstance(data, dict):
        return None
    day = data.get("limit_reached_on")
    if not isinstance(day, str):
        return None
    today = chicago_today(now)
    return today if day == today else None


def _short(value, limit=48):
    text = str(value)
    return text if len(text) <= limit else text[:limit - 3] + "..."


def parse_systemctl(text):
    values = {}
    for line in (text or "").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def check_timer(unit, limit_hours, now, timeout=SYSTEMCTL_TIMEOUT_SECONDS, runner=None):
    command = ["systemctl", "show", "-p", "ActiveState,LastTriggerUSec", "--timestamp=unix", unit]
    run = runner or subprocess.run
    try:
        proc = run(command, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return False, f"Timer {unit} cannot be checked: systemctl is not installed"
    except (subprocess.TimeoutExpired, TimeoutError):
        return False, f"Timer {unit} cannot be checked: systemctl timed out"
    except Exception as exc:
        return False, f"Timer {unit} cannot be checked: {type(exc).__name__}"
    if proc.returncode != 0:
        return False, f"Timer {unit} cannot be checked: systemctl exited with status {proc.returncode}"
    output = proc.stdout or ""
    if isinstance(output, bytes):
        output = output.decode("utf-8", "replace")
    props = parse_systemctl(output)
    active = props.get("ActiveState", "").strip()
    if active != "active":
        return False, f"Timer {unit} is {active or 'unknown'}, not active"
    if limit_hours is None:
        return True, f"Timer {unit} is active"
    raw = props.get("LastTriggerUSec", "").strip()
    if not raw:
        return False, f"Timer {unit} has an empty LastTriggerUSec"
    if raw.lower() == "n/a":
        return False, f"Timer {unit} has LastTriggerUSec n/a (never triggered)"
    if not raw.startswith("@"):
        return False, f"Timer {unit} has unreadable LastTriggerUSec {_short(raw)!r}"
    try:
        epoch = float(raw[1:])
    except ValueError:
        return False, f"Timer {unit} has unreadable LastTriggerUSec {_short(raw)!r}"
    if not math.isfinite(epoch):
        return False, f"Timer {unit} has unreadable LastTriggerUSec {_short(raw)!r}"
    try:
        triggered = datetime.fromtimestamp(epoch, timezone.utc)
    except (OverflowError, OSError, ValueError):
        return False, f"Timer {unit} has unreadable LastTriggerUSec {_short(raw)!r}"
    if triggered - now > FUTURE_TOLERANCE:
        return False, f"Timer {unit} LastTriggerUSec is more than 10 minutes in the future"
    age = max(0.0, (now - triggered).total_seconds() / 3600)
    if age > limit_hours:
        return False, f"Timer {unit} last triggered {age:.1f} h ago (limit {limit_hours:g} h)"
    return True, f"Timer {unit} last triggered {age:.1f} h ago"


def evaluate_checks(now, live, deadline=None, systemctl_runner=None):
    """([(name, ok, message)], paused Chicago day or None). Never raises for bad input."""
    results = []

    def add(name, fn):
        try:
            ok, message = fn()
        except Exception as exc:
            ok, message = False, f"{name} check failed ({type(exc).__name__})"
        results.append((name, ok, message))

    add(NAME_BILL_DATA, lambda: check_bill_data(now, live))
    add(NAME_REVIEWS, lambda: check_reviews(now, live))
    add(NAME_MEMBERS, lambda: check_members(now, live))
    add(NAME_AGENT, lambda: check_agent_edition(now, live))
    for unit, limit in TIMERS.items():
        timeout = SYSTEMCTL_TIMEOUT_SECONDS
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0.05:
                results.append((unit, False, f"Timer {unit} cannot be checked: systemctl timed out"))
                continue
            timeout = min(timeout, max(0.05, remaining))
        add(unit, lambda unit=unit, limit=limit, timeout=timeout: check_timer(
            unit, limit, now, timeout, systemctl_runner))
    try:
        notice_day = paused_day(now, live)
    except Exception:
        notice_day = None
    return results, notice_day


def _epoch(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    return float(value)


def _problem_entry(entry):
    if not isinstance(entry, dict) or entry.get("status") != "problem":
        return None
    since = _epoch(entry.get("since"))
    notified = _epoch(entry.get("notified_at"))
    if since is None or notified is None:
        return None
    return since, notified


def _notice_sent(entry, day):
    return isinstance(entry, dict) and entry.get("status") == "noticed" and entry.get("day") == day


def plan_messages(results, notice_day, state, now):
    now_epoch = now.timestamp()
    messages = []
    for name, ok, message in results:
        entry = state.get(name)
        if ok:
            if _problem_entry(entry) is not None:
                messages.append(Message(f"Recovered: {name} is healthy again.", name, {"status": "ok"}))
            continue
        problem = _problem_entry(entry)
        if problem is None:
            messages.append(Message(message, name, {
                "status": "problem", "since": now_epoch, "notified_at": now_epoch}))
            continue
        since, notified = problem
        if now_epoch - notified >= REMIND_HOURS * 3600:
            messages.append(Message(f"Still a problem: {message}", name, {
                "status": "problem", "since": since, "notified_at": now_epoch}))
    if notice_day and not _notice_sent(state.get(NAME_REVIEWS_PAUSED), notice_day):
        messages.append(Message(PAUSED_NOTICE, NAME_REVIEWS_PAUSED, {
            "status": "noticed", "day": notice_day}))
    return messages


def split_chunks(text, limit):
    if not text:
        return [""]
    return [text[index:index + limit] for index in range(0, len(text), limit)]


def build_batches(messages, limit=None):
    """Group full messages into post bodies <= limit, splitting a message only when it alone is longer."""
    limit = MAX_POST_CHARS if limit is None else limit
    batches = []
    items = []
    content = ""
    for index, message in enumerate(messages):
        chunks = split_chunks(message.text, limit)
        total = len(chunks)
        for chunk_index, chunk in enumerate(chunks):
            separator = "\n" if content else ""
            if len(content) + len(separator) + len(chunk) > limit:
                batches.append({"content": content, "items": items})
                items = []
                content = ""
                separator = ""
            content += separator + chunk
            items.append((index, chunk_index, total))
    if items:
        batches.append({"content": content, "items": items})
    return batches


def load_state(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_state(path, state):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".state-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def post_content(webhook, content, timeout=POST_TIMEOUT_SECONDS, opener=None):
    """(ok, error detail). The detail contains only the exception type and HTTP status, never the URL."""
    body = json.dumps({"content": content, "allowed_mentions": {"parse": []}}).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
    open_fn = opener or urllib.request.urlopen
    try:
        request = urllib.request.Request(webhook, data=body, headers=headers, method="POST")
        with open_fn(request, timeout=timeout) as response:
            status = getattr(response, "status", None)
            if not isinstance(status, int):
                getcode = getattr(response, "getcode", None)
                if callable(getcode):
                    status = getcode()
            if isinstance(status, str):
                try:
                    status = int(status)
                except ValueError:
                    status = 200
            if not isinstance(status, int):
                status = 200
            read = getattr(response, "read", None)
            if callable(read):
                read()
        if not 200 <= status < 300:
            return False, f"HTTP {status}"
        return True, None
    except urllib.error.HTTPError as exc:
        return False, f"HTTPError HTTP {exc.code}"
    except Exception as exc:
        status = getattr(exc, "code", None)
        detail = type(exc).__name__
        if isinstance(status, int):
            detail += f" HTTP {status}"
        return False, detail


def resolve_live(environ):
    value = environ.get("TBA_LIVE_DIR")
    return Path(value) if value else Path(LIVE)


def state_directory(environ):
    value = environ.get("STATE_DIRECTORY")
    return Path(value) if value else Path(STATE_DIR)


def _print_results(results, notice_day):
    for name, ok, message in results:
        if not ok:
            print(f"PROBLEM {name}: {message}")
    if notice_day:
        print(f"NOTICE {NAME_REVIEWS_PAUSED}: {PAUSED_NOTICE}")
    if all(ok for _, ok, _ in results):
        print("No current problems.")


def _post_timeout(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0.05:
        return None
    return min(POST_TIMEOUT_SECONDS, remaining)


def send_messages(messages, state, state_path, webhook, deadline, opener):
    sent = [0] * len(messages)
    for batch in build_batches(messages):
        timeout = _post_timeout(deadline)
        if timeout is None:
            print("Post failed: TimeoutError")
            return 1
        ok, error = post_content(webhook, batch["content"], timeout, opener)
        if not ok:
            print(f"Post failed: {error}")
            return 1
        completed = []
        for index, _chunk, total in batch["items"]:
            sent[index] += 1
            if sent[index] == total:
                completed.append(messages[index])
        if not completed:
            continue
        for message in completed:
            state[message.key] = dict(message.entry)
        try:
            save_state(state_path, state)
        except Exception as exc:
            print(f"State save failed: {type(exc).__name__}")
            return 1
        print(f"Posted {len(batch['content'])} characters.")
    return 0


def main(argv=None, environ=None, now=None, live=None, state_dir=None, opener=None, systemctl_runner=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="print without posting or saving state")
    parser.add_argument("--test-message", action="store_true", help="post one fixed test line")
    args = parser.parse_args(argv)

    env = os.environ if environ is None else environ
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    else:
        current = current.astimezone(timezone.utc)
    deadline = time.monotonic() + OVERALL_BUDGET_SECONDS
    webhook = (env.get("ALERT_WEBHOOK_URL") or "").strip()

    if args.test_message:
        if args.dry_run:
            print(f"WOULD POST: {TEST_MESSAGE}")
            return 0
        if not webhook:
            print("ALERT_WEBHOOK_URL is not set; nothing was posted.")
            return 1
        timeout = _post_timeout(deadline)
        if timeout is None:
            print("Post failed: TimeoutError")
            return 1
        ok, error = post_content(webhook, TEST_MESSAGE, timeout, opener)
        if not ok:
            print(f"Post failed: {error}")
            return 1
        print("Posted test message.")
        return 0

    live_path = Path(live) if live is not None else resolve_live(env)
    directory = Path(state_dir) if state_dir is not None else state_directory(env)
    state_path = directory / STATE_FILE_NAME
    state = load_state(state_path)
    results, notice_day = evaluate_checks(current, live_path, deadline, systemctl_runner)
    _print_results(results, notice_day)
    messages = plan_messages(results, notice_day, state, current)

    if args.dry_run:
        if messages:
            for message in messages:
                print(f"WOULD POST: {message.text}")
        else:
            print("Nothing to send.")
        return 0
    if not messages:
        return 0
    if not webhook:
        print("ALERT_WEBHOOK_URL is not set; nothing was posted.")
        return 1
    return send_messages(messages, state, state_path, webhook, deadline, opener)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as exc:
        print(f"Error: {type(exc).__name__}")
        sys.exit(1)
