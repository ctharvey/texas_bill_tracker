"""The later passes: topic suggestions, scope votes, audits and entity scans."""
from __future__ import annotations

import time

from atlas.extraction import classify_bill as classification
from atlas.extraction import extract_bill as detailed
from atlas.llm.extraction_cache import atomic_json
from atlas.review.files import _read_json
from atlas.review.documents import load_markdown_document
from atlas.review.queue import saved_request
from atlas.review.slots import RefusedBills, _key_fn, _second_pass, _slot_pass, later_slots, single_job_units
from atlas.review import topic_suggestions
from atlas.review import audit as review_audit
from atlas.review import stages as review_stages
from atlas.review import related_entities


def suggest_topics(args, queue: dict, budget, deadline: float, label: str = "Topic suggestions",
                   only_candidates: bool = False) -> int:
    """Second pass: topic suggestions (private) plus headline and search terms (published via extras.json)."""
    refused = RefusedBills(args.cache_dir, "Topic suggestions")
    slots = later_slots(args)
    if slots > 1:
        return _slot_pass(label, topic_jobs(args, queue, budget, refused, per_bill=True,
                                            only_candidates=only_candidates), args, deadline, slots, refused, budget)
    return _second_pass(label, topic_jobs(args, queue, budget, refused, only_candidates=only_candidates), args,
                        deadline, refused, budget)


SCOPE_SHARE = 0.5  # of the run time left when the all-agencies pass starts


def scope_votes(args, queue: dict, budget, deadline: float) -> int:
    """The topics jobs (vote 1, then scope votes) for bills whose text could carry an all-agencies quote, before
    entities, so the marker fills first. At most SCOPE_SHARE of the time left, so the other passes still run; what
    is left is still due in the topics pass."""
    now = time.monotonic()
    return suggest_topics(args, queue, budget, min(deadline, now + max(0.0, deadline - now) * SCOPE_SHARE),
                          label="All-agencies votes", only_candidates=True)


def topic_jobs(args, queue: dict, budget, refused: "RefusedBills", per_bill: bool = False,
               only_candidates: bool = False):
    topics, registry = classification.load_policy_tags(), detailed.load_registry()
    cache, key_fn = _key_fn(budget)
    retry, out = set(queue.get("retry", [])), args.cache_dir / "suggestions"

    def paths():
        for path in sorted((args.cache_dir / "reviews").glob("*.json"), reverse=args.order == "reverse"):
            if topic_suggestions.BILL_RE.fullmatch(path.stem) and (
                    not only_candidates or topic_suggestions.agency_candidate(_read_json(path))):
                yield path.stem, path

    def groups():
        # Bills refused for capacity in an earlier run go after all others, votes included, so they hold up nobody.
        bills = list(paths())
        return [b for b in bills if b[0] not in refused], [b for b in bills if b[0] in refused]

    def jobs():
        for group in groups():
            yield from group_jobs(group)

    def units():
        # Slots: a bill's vote 1 and then its scope votes, back to back, so its marker is decided in one visit.
        for n, group in enumerate(groups()):
            if n:
                yield None  # barrier: earlier-refused bills start only once every other bill is done
            for bill_id, path in group:
                yield bill_id, (job for jobs_ in (first_job(bill_id, path), vote_jobs(bill_id, path)) for job in jobs_)

    def first_job(bill_id, path):
        bundle = _read_json(path)
        if not topic_suggestions.due(bundle, _read_json(out / (bill_id + ".json")), topics, retry, key_fn):
            return
        yield (lambda b=bundle: topic_suggestions.suggest(b, topics, registry, args.cache_dir,
                                                          execute=args.execute, sender=budget.send, cache=cache),
               lambda report, b=bundle, i=bill_id: atomic_json(
                   out / (i + ".json"), topic_suggestions.record_for(b, report, _read_json(out / (i + ".json")))),
               "headline and scope vote 1")

    def vote_jobs(bill_id, path):
        # The record is re-read after each saved vote, so vote 3 goes only when 1 and 2 split.
        asked = set()  # one try per vote per run, even if its answer did not validate
        while True:
            bundle, record = _read_json(path), _read_json(out / (bill_id + ".json"))
            vote = topic_suggestions.vote_due(bundle, record, retry)
            if vote is None or vote in asked:
                return
            asked.add(vote)
            first = saved_request(args.cache_dir, ((record.get("votes") or {}).get("1") or record).get("request_key"),
                                  key_fn)
            yield (lambda b=bundle, v=vote, f=first: topic_suggestions.suggest(b, topics, registry, args.cache_dir,
                                                                      execute=args.execute, sender=budget.send,
                                                                      cache=cache, vote=v, first=f),
                   lambda report, b=bundle, r=record, v=vote, i=bill_id: atomic_json(
                       out / (i + ".json"), topic_suggestions.with_vote(b, r, v, report)),
                   "scope vote %d" % vote)
            if _read_json(out / (bill_id + ".json")) == record:
                return  # not saved (capacity, a skip or a per-bill refusal): leave it for a later run

    def group_jobs(group):
        # Vote 1 (extras, suggestions, first scope vote) for every due bill first, so headlines are not held back.
        for bill_id, path in group:
            for call, save, _step in first_job(bill_id, path):
                yield bill_id, call, save
        for bill_id, path in group:
            for call, save, _step in vote_jobs(bill_id, path):
                yield bill_id, call, save
    return units() if per_bill else jobs()


def audit_reviews(args, queue: dict, budget, deadline: float) -> int:
    """Lowest priority of all: the ~2% spot-check sample, each against the exact text version it reviewed."""
    slots = later_slots(args)
    if slots > 1:
        return _slot_pass("Review audit", single_job_units(audit_jobs(args, queue, budget)), args, deadline, slots,
                          budget=budget)
    return _second_pass("Review audit", audit_jobs(args, queue, budget), args, deadline, budget=budget)


def audit_jobs(args, queue: dict, budget):
    registry = detailed.load_registry()
    cache, key_fn = _key_fn(budget)
    retry, out = set(queue.get("retry", [])), args.cache_dir / "audit"
    text_dir = args.text_dir or args.snapshot.parent / "text"

    def jobs():
        for path in sorted((args.cache_dir / "reviews").glob("*.json"), reverse=args.order == "reverse"):
            bill_id = path.stem
            bundle = _read_json(path)
            if (not isinstance(bundle, dict) or not isinstance(bundle.get("result"), dict) or bill_id in retry
                    or bundle.get("bill_id") != bill_id
                    or not review_audit.sampled(bill_id, bundle.get("first_pass_request_key"))):
                continue
            try:
                document = load_markdown_document(bill_id, text_dir, review_stages.version_code(bundle["document"]))
                if document["text_sha256"] != bundle["document"].get("text_sha256"):
                    continue  # the reviewed text is not the one on disk; check once the review catches up
                key = key_fn(review_audit.build_request(bundle, document))
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if not review_audit.due(bundle, _read_json(out / (bill_id + ".json")), key, document["text_sha256"]):
                continue
            yield (bill_id,
                   lambda b=bundle, d=document: review_audit.audit(b, d, registry, args.cache_dir,
                                                                   execute=args.execute, sender=budget.send,
                                                                   cache=cache),
                   lambda report, b=bundle, i=bill_id: atomic_json(out / (i + ".json"),
                                                                   review_audit.record_for(b, report)))
    return jobs()


def scan_entities(args, queue: dict, budget, deadline: float) -> int:
    """Related-entities pass: one list-free Luna read per reviewed text, for bodies the review did not list."""
    slots = later_slots(args)
    if slots > 1:
        return _slot_pass("Related entities", single_job_units(entity_jobs(args, queue, budget)), args, deadline,
                          slots, budget=budget)
    return _second_pass("Related entities", entity_jobs(args, queue, budget), args, deadline, budget=budget)


def entity_jobs(args, queue: dict, budget):
    registry = detailed.load_registry()
    cache, key_fn = _key_fn(budget)
    retry, out = set(queue.get("retry", [])), args.cache_dir / "entities"
    text_dir = args.text_dir or args.snapshot.parent / "text"
    wanted = set(args.bill_id)

    def jobs():
        for path in sorted((args.cache_dir / "reviews").glob("*.json"), reverse=args.order == "reverse"):
            bill_id = path.stem
            bundle = _read_json(path)
            if (not isinstance(bundle, dict) or not isinstance(bundle.get("result"), dict) or bill_id in retry
                    or bundle.get("bill_id") != bill_id or (wanted and bill_id not in wanted)):
                continue
            try:
                document = load_markdown_document(bill_id, text_dir, review_stages.version_code(bundle["document"]))
                if document["text_sha256"] != bundle["document"].get("text_sha256"):
                    continue  # the reviewed text is not the one on disk; scan once the review catches up
                key = key_fn(related_entities.build_request(bill_id, document))
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if not related_entities.due(bundle, _read_json(out / (bill_id + ".json")), key, document["text_sha256"]):
                continue
            yield (bill_id,
                   lambda i=bill_id, d=document: related_entities.scan(i, d, registry, args.cache_dir,
                                                                       execute=args.execute, sender=budget.send,
                                                                       cache=cache),
                   lambda report, i=bill_id, d=document: atomic_json(out / (i + ".json"),
                                                                     related_entities.record_for(i, d, report)))
    return jobs()


def due_bills(jobs) -> int:
    """Bills a second pass would still work on: walks its own job selection without calling a job (a topics vote
    that is not saved ends that bill's votes, so each bill is counted once)."""
    return len({bill_id for bill_id, _call, _save in jobs})
