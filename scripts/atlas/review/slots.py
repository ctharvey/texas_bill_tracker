"""Running later passes in parallel slots under the run's limits."""
from __future__ import annotations

from pathlib import Path
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from atlas.llm.extraction_cache import (
    BudgetExceeded, CacheBusy, CacheCoolingDown, CapacityUnavailable, ResponseCache, atomic_json
)
from atlas.review.files import RUN_TROUBLE, _read_json
from atlas.review.outcomes import (
    NOT_SUBMITTED_STEPS, PER_BILL_NOT_SUBMITTED, STOP_REQUESTED, held_outcome, next_step, stop_worker, stops_run
)
from atlas.review import queue as _queue
from atlas.llm import flex_boundary


class RefusedBills:
    """Bills a second pass was refused for capacity, kept across runs (cache_dir/second_pass_refused.json) so their
    jobs go after every other bill's and an earlier refusal never ends the pass for the rest."""
    FILE = "second_pass_refused.json"

    def __init__(self, cache_dir: Path, label: str):
        self.path, self.label = cache_dir / self.FILE, label
        data = _read_json(self.path)
        self.data = data if isinstance(data, dict) and isinstance(data.get("bills"), dict) else {"bills": {}}
        bills = self.data["bills"].get(label)
        self.bills = {b for b in bills if isinstance(b, str)} if isinstance(bills, list) else set()

    def __contains__(self, bill_id: str) -> bool:
        return bill_id in self.bills

    def _save(self) -> None:
        self.data["bills"][self.label] = sorted(self.bills)
        atomic_json(self.path, self.data)

    def add(self, bill_id: str) -> None:
        if bill_id not in self.bills:
            self.bills.add(bill_id); self._save()

    def discard(self, bill_id: str) -> None:
        if bill_id in self.bills:
            self.bills.discard(bill_id); self._save()


# Set by main while later passes run: called with ([(bill id, step name or None)], bills done so far this pass)
# whenever the bills in flight change.
LATER_PROGRESS = None


def set_later_progress(callback) -> None:
    global LATER_PROGRESS
    LATER_PROGRESS = callback


def _show_in_flight(items, done: int) -> None:
    if LATER_PROGRESS is not None:
        try:
            LATER_PROGRESS(list(items), done)
        except Exception as error:  # noqa: BLE001 - progress display only; never stops a run
            print("Status publish failed:", type(error).__name__, flush=True)


def _for_bill(budget, bill_id: str, call):
    """`call`, with its spending counted toward `bill_id` (a re-review batch's later calls belong to the batch)."""
    if not hasattr(budget, "for_bill"):
        return call

    def counted():
        with budget.for_bill(bill_id):
            return call()
    return counted


def _second_pass(label: str, jobs, args, deadline: float, refused: RefusedBills | None = None, budget=None) -> int:
    """Run one lowest-priority pass (main thread, after the review queue emptied). `jobs` yields due
    (bill_id, call, save) items. Capacity skips a bill (three in a row end the pass; with `refused`, a bill already
    refused in an earlier run does not count, and it is recorded until it is answered); a held call or an unexpected
    error skips its bill (OUTAGE_LIMIT in a row end the pass); a worker-wide error (`stops_run`) stops the worker; a
    budget stop, unresolved outcome or dry run ends the pass."""
    done, rejections, errors = set(), 0, 0  # bills, not calls: one bill may take several (scope votes)
    clean = False
    for bill_id, call, save in jobs:
        if time.monotonic() > deadline or STOP_REQUESTED.is_set():
            print(f"{label}: run time limit or stop requested; the rest wait for a later run", flush=True)
            break
        _show_in_flight([(bill_id, None)], len(done))
        try:
            report = _for_bill(budget, bill_id, call)()
        except BudgetExceeded as error:
            # Reaching the daily limit is a normal pause: end the pass, keep queued work, never exit 2.
            RUN_TROUBLE.set()
            print(f"{label} stopped:", type(error).__name__, "-", next_step(error), flush=True)
            break
        except CapacityUnavailable:
            # The cooldown is per request, so other bills may still go; three rejections in a row end the pass.
            known = refused is not None and bill_id in refused
            if refused is not None:
                refused.add(bill_id)
            RUN_TROUBLE.set(); print(f"{label}: capacity unavailable for", bill_id, flush=True)
            if known:
                continue  # refused before: its jobs come last, so it says nothing new about the other bills
            rejections += 1
            if rejections >= 3:
                print(f"{label}: capacity unavailable 3 times in a row; the rest wait for a later run", flush=True)
                break
            continue
        except (CacheCoolingDown, CacheBusy, OSError, ValueError) as error:
            RUN_TROUBLE.set(); print(bill_id, f"{label.lower()} skipped:", type(error).__name__, "-", next_step(error), flush=True)
            continue
        except Exception as error:
            if held_outcome(error):
                RUN_TROUBLE.set(); print(bill_id, f"{label.lower()} held:", type(error).__name__, "-", next_step(error), flush=True)
                continue
            if stops_run(error, budget):
                raise stop_worker(error, args.cache_dir, bill_id, f" ({label.lower()})")
            RUN_TROUBLE.set(); print(bill_id, f"{label.lower()} failed:", type(error).__name__, "-", next_step(error), flush=True)
            errors += 1
            if errors >= _queue.OUTAGE_LIMIT:
                print(f"{label}: {_queue.OUTAGE_LIMIT} failures in a row; the rest wait for a later run", flush=True)
                break
            continue
        if report.get("action") == "not_submitted":
            if report.get("reason_type") in PER_BILL_NOT_SUBMITTED:
                continue
            if args.execute:
                print(f"{label} stopped:", report.get("reason_type"), "-", NOT_SUBMITTED_STEPS.get(
                    report.get("reason_type"), "nothing more is sent this run; see the run's earlier lines"), flush=True)
            break  # budget, an unresolved outcome, or a dry run: nothing more is sent this run
        save(report)
        if refused is not None:
            refused.discard(bill_id)
        done.add(bill_id); rejections = errors = 0
    else:
        clean = True
    if not clean:
        RUN_TROUBLE.set()  # the pass ended early (time, stop, refusals, failures, a not-submitted stop)
    _show_in_flight([], len(done))
    print(label, "checked for", len(done), "bills", flush=True)
    return len(done)


def _slot_pass(label: str, units, args, deadline: float, slots: int, refused: RefusedBills | None = None,
               budget=None) -> int:
    """`_second_pass` with `slots` bills at once. `units` yields (bill_id, steps); `steps` yields that bill's
    (call, save) jobs in order (topics: vote 1, then its scope votes), advanced on this thread only after the previous
    job was saved, so one bill's calls never overlap and its next job sees the saved record. Pool threads run only
    `call()`; this thread saves, applies the stop rules and is the only writer. A job may carry a third item, its
    step name for the progress page. A job that is not saved ends its
    bill for this run. A None unit is a barrier: nothing after it starts until every bill before it has finished
    (topics: bills refused in an earlier run go after all others, votes included). A stop (time, SIGTERM, capacity
    or failures in a row, a pass-ending refusal, a worker-wide error) starts nothing new; calls in flight finish and
    their answers are saved, then a worker-wide error exits."""
    done, rejections, errors = set(), 0, 0
    units = iter(units)
    running: dict = {}  # future -> (bill_id, steps, save)
    ending, exit_error = None, None

    def end(reason: str) -> None:
        nonlocal ending
        RUN_TROUBLE.set()  # whatever ends a pass early leaves work for a later run: that run is not idle
        if ending is None:
            ending = reason
            print(f"{label}: {reason}", flush=True)

    def may_start() -> bool:
        if ending is None and (time.monotonic() > deadline or STOP_REQUESTED.is_set()):
            end("run time limit or stop requested; the rest wait for a later run")
        return ending is None

    with ThreadPoolExecutor(slots, thread_name_prefix="later") as pool:
        def submit(bill_id, steps) -> bool:
            job = next(steps, None)
            if job is None:
                return False
            call, save, step = (*job, None)[:3]
            running[pool.submit(_for_bill(budget, bill_id, call))] = (bill_id, steps, save, step)
            _show_in_flight(((b, st) for b, _s, _v, st in running.values()), len(done))
            return True

        exhausted = barrier = False
        while True:
            if barrier and not running:
                barrier = False
            while not exhausted and not barrier and len(running) < slots and may_start():
                for unit in units:
                    if unit is None:
                        barrier = bool(running)
                        if barrier:
                            break
                        continue
                    if submit(*unit):
                        break
                else:
                    exhausted = True
            if not running:
                break
            finished, _ = wait(running, return_when=FIRST_COMPLETED)
            for future in finished:
                bill_id, steps, save, _step = running.pop(future)
                try:
                    report = future.result()
                except BudgetExceeded as error:
                    # Normal pause: stop starting work, let calls in flight finish, no exit error.
                    end(f"{type(error).__name__} - {next_step(error)}; nothing more is sent this run")
                    continue
                except CapacityUnavailable:
                    known = refused is not None and bill_id in refused
                    if refused is not None:
                        refused.add(bill_id)
                    RUN_TROUBLE.set(); print(f"{label}: capacity unavailable for", bill_id, flush=True)
                    if not known:
                        rejections += 1
                        if rejections >= 3:
                            end("capacity unavailable 3 times in a row with no answer between; the rest wait for a later run")
                    continue
                except (CacheCoolingDown, CacheBusy, OSError, ValueError) as error:
                    RUN_TROUBLE.set(); print(bill_id, f"{label.lower()} skipped:", type(error).__name__, "-", next_step(error), flush=True)
                    continue
                except Exception as error:  # noqa: BLE001 - classified as in _second_pass
                    if held_outcome(error):
                        RUN_TROUBLE.set(); print(bill_id, f"{label.lower()} held:", type(error).__name__, "-", next_step(error), flush=True)
                        continue
                    if stops_run(error, budget):
                        if exit_error is None:
                            exit_error = stop_worker(error, args.cache_dir, bill_id, f" ({label.lower()})")
                        else:
                            print(bill_id, "stopped", type(error).__name__ + f" ({label.lower()})", "-",
                                  next_step(error), flush=True)
                        end("worker stopped; saving the answers already in flight")
                        continue
                    RUN_TROUBLE.set(); print(bill_id, f"{label.lower()} failed:", type(error).__name__, "-", next_step(error), flush=True)
                    errors += 1
                    if errors >= _queue.OUTAGE_LIMIT:
                        end(f"{_queue.OUTAGE_LIMIT} failures in a row; the rest wait for a later run")
                    continue
                if report.get("action") == "not_submitted":
                    if report.get("reason_type") not in PER_BILL_NOT_SUBMITTED:
                        if args.execute and ending is None:
                            print(f"{label} stopped:", report.get("reason_type"), "-", NOT_SUBMITTED_STEPS.get(
                                report.get("reason_type"), "nothing more is sent this run; see the run's earlier lines"),
                                flush=True)
                        end("nothing more is sent this run")
                    continue
                save(report)
                if refused is not None:
                    refused.discard(bill_id)
                done.add(bill_id); rejections = errors = 0
                if may_start():
                    submit(bill_id, steps)  # this bill's next job, in the same slot
            _show_in_flight(((b, st) for b, _s, _v, st in running.values()), len(done))
    _show_in_flight([], len(done))
    print(label, "checked for", len(done), "bills", flush=True)
    if exit_error is not None:
        raise exit_error
    return len(done)


def flex_crash_allowance() -> int:
    """Calls one stopped run may leave pending and still be auto-held at the next start (flex_boundary)."""
    return flex_boundary.CRASH_HOLD_LIMIT


def later_slots(args) -> int:
    """Bills a later pass works on at once: --later-workers, else --workers, both capped at the crash-hold allowance.
    Later passes run after the first pass's pool closes, so calls in flight are at most max(--workers, slots)."""
    return args.later_workers if args.later_workers is not None else min(args.workers, flex_crash_allowance())


def single_job_units(jobs):
    """Units for passes with one job per bill."""
    for bill_id, call, save in jobs:
        yield bill_id, iter([(call, save)])


def _key_fn(budget):
    cache = getattr(budget, "response_cache", None)
    return cache, (cache.key if cache is not None else ResponseCache.key)
