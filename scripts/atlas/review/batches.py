"""Approved re-review batches (#17): the only way finished reviews are asked again in number.

A batch is a file in scripts/review_batches/<name>.json: why, which bills, and the most it may spend. Merging it to
`main` is the approval; the review worker then reviews exactly those bills once with today's request.

    {"name": "2027-01-example", "reason": "...", "limit_usd": 3, "paused": false,
     "groups": [{"rule": "how these bills were picked", "bills": ["HB1", "SB2"], "more_room": false}]}

`more_room` starts a group at the largest answer limit (for bills whose shorter answers were cut off). State is in
<cache>/batches/<name>.json: each bill's progress and the ledger key of every call made for the batch, written before
the call goes out, so what a batch has spent is always read from the spend ledger itself.
"""
from __future__ import annotations

import contextlib
import json
from pathlib import Path
import re
import threading

from atlas.extraction import classify_bill as classification
from atlas.llm.extraction_cache import atomic_json
from atlas.review import topic_suggestions
from atlas.review.files import _read_json, utc_stamp

BATCH_DIR = classification.ROOT / "scripts/review_batches"
FORMAT = "texas-bill-review-batch-v1"
MAX_LIMIT_USD = 25  # a typing guard: a larger batch is a decision to change this line
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
BILL = re.compile(r"[A-Z]{2,4}\d{1,5}")
# Output caps of the calls that can follow a first pass in the same visit (three questions) and after it (three
# headline/scope votes, a fiscal check, a spot-check audit). Their input is counted as the first pass's own size.
QUESTION_CAPS = (5000,) * 3
LATER_CAPS = (3000,) * 3 + (8000, 8000)


class BatchError(ValueError):
    """A batch file that must not run."""


def parse(data, stem: str) -> dict:
    """A checked batch. Anything unclear is refused: a batch without a limit or with a repeated bill never runs."""
    def need(ok, message):
        if not ok:
            raise BatchError(f"{stem}: {message}")
    need(isinstance(data, dict), "not an object")
    unknown = set(data) - {"name", "reason", "limit_usd", "paused", "groups"}
    need(not unknown, "unknown fields: " + ", ".join(sorted(unknown)))
    need(data.get("name") == stem and NAME.fullmatch(stem), "`name` must be the file's name (a-z, 0-9, -)")
    need(isinstance(data.get("reason"), str) and data["reason"].strip(), "`reason` is missing")
    limit = data.get("limit_usd")
    need(isinstance(limit, (int, float)) and not isinstance(limit, bool) and 0 < limit <= MAX_LIMIT_USD,
         f"`limit_usd` must be above 0 and at most {MAX_LIMIT_USD}")
    need(isinstance(data.get("paused", False), bool), "`paused` must be true or false")
    groups, bills = data.get("groups"), {}
    need(isinstance(groups, list) and groups, "`groups` is missing")
    for group in groups:
        need(isinstance(group, dict) and set(group) <= {"rule", "bills", "more_room"}
             and isinstance(group.get("rule"), str) and group["rule"].strip()
             and isinstance(group.get("more_room", False), bool)
             and isinstance(group.get("bills"), list) and group["bills"], "each group needs a `rule` and `bills`")
        for bill in group["bills"]:
            need(isinstance(bill, str) and BILL.fullmatch(bill), f"not a bill id: {bill!r}")
            need(bill not in bills, f"{bill} is listed twice")
            bills[bill] = classification.MAX_FIRST_PASS_RETRIES if group.get("more_room") else 0
    return {"name": stem, "limit": float(limit), "paused": data.get("paused", False), "bills": bills}


def load(folder: Path | None = None) -> list[dict]:
    """Every valid batch, by name. A bad file is reported and skipped: it never stops ordinary reviews."""
    out = []
    for path in sorted((folder or BATCH_DIR).glob("*.json")):
        try:
            out.append(parse(json.loads(path.read_text("utf-8")), path.stem))
        except (OSError, ValueError) as error:
            print("Batch refused -", error if isinstance(error, BatchError) else f"{path.stem}: unreadable", flush=True)
    return out


def ceiling(request: dict, caps=None) -> float:
    """The most one call can cost, as the ledger reserves it; `caps`: calls of about this input with these output caps."""
    from atlas.llm import flex_boundary
    size = len(json.dumps(request, ensure_ascii=False).encode("utf-8"))
    rates = flex_boundary.LUNA_RATES
    return sum((size * rates.cache_write_12h + cap * rates.output) / 1e6
               for cap in (caps or (request["max_output_tokens"],)))


def cost_of(calls: dict, ledger: dict) -> float:
    """What these calls cost by the spend ledger: settled calls at cost, unsettled and held ones at their upper bound.
    A released call keeps its booking under a renamed key and still counts."""
    return sum(max(row.get("cost") or 0, row.get("reserved") or 0) for rows in ledger.values()
               for key, row in rows.items() if isinstance(row, dict) and key.split(":")[0] in calls)


class Batches:
    """The batches one run works on. Workers call `begin`, `charge` and `end`; the main thread the rest."""

    def __init__(self, batches: list[dict], cache_dir: Path, budget, later_passes: bool = True):
        self.cache_dir, self.budget, self.later_passes = cache_dir, budget, later_passes
        self.lock = threading.RLock()
        self.batches, self.states = {}, {}
        for batch in batches:
            if batch["paused"]:
                continue
            try:
                self.states[batch["name"]] = self._read(batch["name"])
                self.batches[batch["name"]] = batch
            except (OSError, ValueError) as error:  # never start over: that would forget what it spent
                print("Batch refused -", batch["name"], "- its progress file is unreadable:", type(error).__name__,
                      flush=True)
        self.visiting: dict[str, tuple[str, float]] = {}  # bill -> (batch, the most this visit can cost)
        self.full: set[str] = set()  # batches with no room left in this run
        for name in self.batches:
            self._settle_later(name)

    def _path(self, name: str) -> Path:
        return self.cache_dir / "batches" / (name + ".json")

    def _read(self, name: str) -> dict:
        path = self._path(name)
        if not path.exists():
            return {"format": FORMAT, "name": name, "bills": {}, "calls": {}}
        state = json.loads(path.read_text("utf-8"))
        if (not isinstance(state, dict) or state.get("format") != FORMAT or not isinstance(state.get("bills"), dict)
                or not isinstance(state.get("calls"), dict)):
            raise BatchError(name)
        return state

    def _save(self, name: str) -> None:
        atomic_json(self._path(name), self.states[name])

    def entry(self, name: str, bill_id: str) -> dict:
        return self.states[name]["bills"].get(bill_id) or {"state": "open", "attempt": self.batches[name]["bills"][bill_id]}

    def open_batch(self, bill_id: str) -> str | None:
        """The batch still owing this bill a re-review, unless that batch is out of room."""
        for name, batch in self.batches.items():
            if bill_id in batch["bills"] and self.entry(name, bill_id)["state"] == "open":
                return None if name in self.full else name
        return None

    def open_bills(self, ids) -> list[str]:
        known = set(ids)
        return [b for batch in self.batches.values() for b in batch["bills"] if b in known and self.open_batch(b)]

    # ---- spending ----
    def spent(self, name: str) -> float:
        with self.budget.spend._locked() as ledger:
            return cost_of(self.states[name]["calls"], ledger)

    def held_back(self, name: str) -> float:
        """Room kept for calls already promised: visits under way, and the later passes of re-reviewed bills."""
        return (sum(bound for batch, bound in self.visiting.values() if batch == name)
                + sum(e.get("later", 0) for e in self.states[name]["bills"].values() if e["state"] == "reviewed"))

    def resume(self, name: str, bill_id: str) -> tuple[dict | None, list | None]:
        """The request this try already began with (a run that stopped, or questions still owed) and the law items in
        it: sent once, then read from the cache, whatever has changed since."""
        entry = self.entry(name, bill_id)
        if not entry.get("key"):
            return None, None
        return _read_json(self.cache_dir / "requests" / (entry["key"] + ".json")), entry.get("law_context")

    def begin(self, name: str, bill_id: str, request: dict, key: str, law_context: list | None = None) -> bool:
        """Start this bill's re-review if everything it can lead to fits under the limit."""
        visit, later = ceiling(request) + ceiling(request, QUESTION_CAPS), ceiling(request, LATER_CAPS)
        with self.lock:
            batch = self.batches[name]
            spent, held = self.spent(name), self.held_back(name)
            if name in self.full or spent + held + visit + later > batch["limit"]:
                if name not in self.full:
                    self.full.add(name)
                    print("Batch %s: no room for another bill this run: $%.4f spent and up to $%.4f owed of its $%.2f "
                          "limit" % (name, spent, held, batch["limit"]), flush=True)
                return False
            self.states[name]["bills"][bill_id] = {**self.entry(name, bill_id), "key": key, "later": later,
                                                   "law_context": law_context}
            self._save(name)
            self.visiting[bill_id] = (name, visit + later)
            return True

    def charge(self, bill_id: str | None, key: str, bound: float) -> bool:
        """Before every call: book it to the batch it is for. False refuses it (it would pass the limit)."""
        with self.lock:
            if bill_id in self.visiting:
                name = self.visiting[bill_id][0]
                if self.spent(name) + bound > self.batches[name]["limit"]:
                    return False
            else:  # a later pass of a bill the batch re-reviewed: its room was kept when the visit began
                name = next((n for n, s in self.states.items()
                             if (s["bills"].get(bill_id) or {}).get("state") == "reviewed"), None)
                if name is None:
                    return True
            self.states[name]["calls"][key] = bill_id
            self._save(name)
            return True

    def uncharge(self, key: str) -> None:
        """Drop a call booked by `charge` that the ledger refused before sending (nothing was billed)."""
        with self.lock:
            for name, state in self.states.items():
                if state["calls"].pop(key, None) is not None:
                    self._save(name)

    def end(self, bill_id: str) -> None:
        with self.lock:
            self.visiting.pop(bill_id, None)

    # ---- progress (main thread) ----
    def next_attempt(self, name: str, bill_id: str) -> bool:
        """After an unusable answer: True while another try, with more room, is owed."""
        with self.lock:
            entry = self.entry(name, bill_id)
            if entry["attempt"] >= classification.MAX_FIRST_PASS_RETRIES:
                return False
            self.states[name]["bills"][bill_id] = {"state": "open", "attempt": entry["attempt"] + 1}
            self._save(name)
            return True

    def settle(self, name: str, bill_id: str, state: str) -> None:
        with self.lock:
            if state == "reviewed" and not self.later_passes:
                state = "done"
            entry = {k: v for k, v in self.entry(name, bill_id).items() if k != "law_context"}
            self.states[name]["bills"][bill_id] = {**entry, "state": state, "at": utc_stamp()}
            self._save(name)

    def note_new_text(self, bill_id: str) -> None:
        """A new version or text was just reviewed with today's request: that is the bill's turn."""
        for name, batch in self.batches.items():
            if bill_id in batch["bills"] and self.entry(name, bill_id)["state"] == "open":
                self.settle(name, bill_id, "new_text")

    def _settle_later(self, name: str) -> None:
        """Re-reviewed bills whose headline and scope votes are in give back the room kept for them."""
        for bill_id, entry in list(self.states[name]["bills"].items()):
            if entry["state"] != "reviewed":
                continue
            bundle = _read_json(self.cache_dir / "reviews" / (bill_id + ".json"))
            record = _read_json(self.cache_dir / "suggestions" / (bill_id + ".json"))
            if not isinstance(bundle, dict) or bundle.get("first_pass_request_key") != entry.get("key"):
                self.settle(name, bill_id, "done")  # reviewed again since, for another reason
                continue
            with contextlib.suppress(KeyError, TypeError, AttributeError):
                if (isinstance(record, dict) and record.get("input_sha256") == topic_suggestions.input_hash(bundle)
                        and topic_suggestions.vote_due(bundle, record, set()) is None):
                    self.settle(name, bill_id, "done")

    def summary(self) -> list[str]:
        out = []
        for name, batch in self.batches.items():
            states = [self.entry(name, b)["state"] for b in batch["bills"]]
            out.append("Batch %s: %d of %d bills settled, $%.4f of $%.2f spent" % (
                name, sum(s != "open" for s in states), len(states), self.spent(name), batch["limit"]))
        return out
