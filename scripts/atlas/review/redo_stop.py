"""The safety stop behind "answered stays answered" (#17): the worker's daily spending cap bounds a normal run, but a
coding mistake in what counts as due could still pay to review finished bills again. This check stands at the point of
sending and shares nothing with the rules that decide what is due: just before a paid call it looks at what is stored
for the bill and at the text now served, and holds a call that would only repeat finished work. Held calls cost
nothing, the stored work stays, and the run's log, status.json (`held_redos`) and the daily check report them."""
from __future__ import annotations

import json
from pathlib import Path
import threading

from atlas.review.files import _read_json
from atlas.review.queue import usable_rank

FIRST_PASS = ("texas_bill_classification_v1", "texas_bill_version_update_v1")
QUESTION = "targeted_bill_review_v1"
HEADLINE = "texas_bill_second_pass_v1"
ENTITIES = "texas_bill_related_entities_v1"


class RedoStop:
    def __init__(self, cache_dir: Path, text_dir: Path, chosen: frozenset = frozenset(), batches=None):
        """`chosen`: bills picked with --refresh; bills an approved batch is reviewing now are allowed too."""
        self.cache_dir, self.text_dir, self.chosen, self.batches = cache_dir, text_dir, chosen, batches
        self.held: set[str] = set()
        self._lock = threading.Lock()

    def holds(self, bill_id: str | None, request: dict) -> bool:
        """True (and reported) when this call would repeat finished work nobody asked to have repeated."""
        if (bill_id is None or bill_id in self.chosen or (self.batches is not None and bill_id in self.batches.visiting)
                or not self._repeats(bill_id, request)):
            return False
        with self._lock:
            if bill_id not in self.held:
                self.held.add(bill_id)
                print("SAFETY STOP:", bill_id, "has a finished review of its current text; a paid call to redo it was "
                      "held (nothing was sent). This is a mistake in the code, not in the bill", flush=True)
        return True

    def _repeats(self, bill_id: str, request: dict) -> bool:
        review = _read_json(self.cache_dir / "reviews" / (bill_id + ".json"))
        if not isinstance(review, dict) or not isinstance(review.get("result"), dict) or not self._current(bill_id, review):
            return False
        name = request["text"]["format"]["name"]
        verified = usable_rank(review) == (True, True)
        if name in FIRST_PASS:
            # The one honest repeat: a retry owed because no quote for the summary could be verified.
            return verified or "\nRETRY " not in request["input"][1]["content"][0]["text"]
        if name == QUESTION:
            return verified and not any(not q.get("held") for q in review.get("pending_questions") or [])
        if name == HEADLINE:
            from atlas.review import topic_suggestions
            record = _read_json(self.cache_dir / "suggestions" / (bill_id + ".json"))
            return (isinstance(record, dict) and len(request["input"][1]["content"]) == 1  # vote 1, not a repeat vote
                    and record.get("review_key") == review.get("first_pass_request_key")
                    and record.get("input_sha256") == topic_suggestions.input_hash(review))
        if name == ENTITIES:
            record = _read_json(self.cache_dir / "entities" / (bill_id + ".json"))
            return isinstance(record, dict) and record.get("text_sha256") == review["document"].get("text_sha256")
        return False

    def _current(self, bill_id: str, review: dict) -> bool:
        """The review read the newest text served, by the text index itself. Unreadable counts as current: hold."""
        try:
            newest = json.loads((self.text_dir / bill_id / "index.json").read_text("utf-8"))["versions"][-1]["sha256"]
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            return True
        return (review.get("document") or {}).get("text_sha256") == newest
