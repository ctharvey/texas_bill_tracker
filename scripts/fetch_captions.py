"""Fetch Senate hearing captions: entry point for atlas.sync.captions.collect.

The safety rules (complete transcripts only, block backoff, one run at a time)
live in atlas.sync.captions."""
import argparse
import math
import re
import sys
import traceback

from atlas.sync.captions import collect

DEFAULT_LOG = "/var/www/html/texas-bill-atlas/live/hearings/90R.json"
DEFAULT_MINUTES = 50
VID_RE = re.compile(r"[0-9]{1,9}")
OUTCOME_KEYS = ("complete", "partial", "missing", "failed", "refused", "no_captions",
                "unfinished", "gave_up", "kept")


def _vid(value: str) -> str:
    if not VID_RE.fullmatch(value):
        raise argparse.ArgumentTypeError(f"invalid vid: {value!r}")
    return value


def _minutes(value: str) -> float:
    try:
        minutes = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid minutes: {value!r}") from None
    if not math.isfinite(minutes) or minutes <= 0:
        raise argparse.ArgumentTypeError("minutes must be a finite number greater than 0")
    return minutes


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Collect Senate hearing captions.")
    parser.add_argument("--log", default=DEFAULT_LOG, help="hearing log JSON path")
    parser.add_argument("--out", required=True, help="output directory")
    parser.add_argument("--vid", action="append", type=_vid,
                        help="recording id to fetch (repeatable)")
    parser.add_argument("--minutes", type=_minutes, default=DEFAULT_MINUTES,
                        help="time budget in minutes")
    return parser


def _print_summary(report: dict) -> int:
    """Print the report lines and return the exit code."""
    if report.get("busy"):
        print("captions: busy")
        return 0
    printed = False
    for key in OUTCOME_KEYS:
        vids = report.get(key) or []
        if vids:
            print(f"captions: {key}: {', '.join(vids)}")
            printed = True
    errors = report.get("errors") or []
    if errors:
        print(f"captions: errors: {'; '.join(errors)}")
        printed = True
    no_log = report.get("no_log")
    if no_log:
        print(f"captions: no_log: {no_log}")
        printed = True
    skipped = report.get("skipped_until")
    if skipped:
        print(f"captions: skipped while blocked until {skipped}")
        printed = True
    blocked = report.get("blocked")
    if blocked:
        print(f"captions: blocked: {blocked}")
        printed = True
    if report.get("stopped"):
        print("captions: stopped by failures")
        printed = True
    stuck = report.get("stuck") or []
    if stuck:
        print(f"captions: stuck: {', '.join(stuck)}")
        printed = True
    for notice in report.get("notices") or []:
        print(f"captions: notice: {notice}")
        printed = True
    if not printed:
        print("captions: nothing to do")
    return 1 if report.get("alert") else 0


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    try:
        report = collect(args.log, args.out, budget_seconds=args.minutes * 60,
                         vids=args.vid or None)
    except (RuntimeError, OSError) as error:
        print(f"captions: {error}", file=sys.stderr)
        return 1
    except Exception:
        traceback.print_exc(file=sys.stderr)
        return 1
    return _print_summary(report)


if __name__ == '__main__':
    raise SystemExit(main())
