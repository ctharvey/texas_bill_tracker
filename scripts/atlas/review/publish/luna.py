"""Publishing every public Luna file after a run, including related bills."""
from __future__ import annotations

import importlib
import json

from atlas.extraction import extract_bill as detailed
from atlas.review.files import RUN_TROUBLE
from atlas.review.publish.tags import live_reviews, served_text_dir
from atlas.review.publish.highlights import publish_highlights
from atlas.review.publish.changes import _current_reviews, publish_changes, publish_fiscal
from atlas.review.publish import tags as _tags
from atlas.review import rebinding as _rebinding


def publish_related(args, live: set[str] | None = None) -> None:
    """Related bills from embeddings (not Flex: no Luna ledger). Any failure keeps the previous file."""
    from atlas.review import related_bills
    from atlas.review import topic_suggestions
    snapshot = json.loads(args.snapshot.read_text("utf-8"))
    summaries = {bill_id: topic_suggestions.review_input(bundle)["summary"]
                 for bill_id, bundle, _ in _current_reviews(args.cache_dir, live)}
    count, tokens = related_bills.publish(snapshot["bills"], {k: v for k, v in summaries.items() if v},
                                          args.cache_dir, args.publish_tags.parent / "related.json",
                                          embedder=RELATED_EMBEDDER or related_bills.openai_embedder)
    if tokens:
        RUN_TROUBLE.set()  # embeddings are paid outside run_spent: a run that sent any is not idle
    print("Published related bills for", count, "bills; embedded", tokens, "new tokens (~$%.6f)"
          % (tokens * related_bills.PRICE_PER_MILLION / 1e6), flush=True)


RELATED_EMBEDDER = None  # tests replace this; production uses the OpenAI embeddings API


def publish_luna(args, *, network_ok: bool) -> None:
    """Every public Luna output, limited to reviews of the exact Markdown the site serves. network_ok=False
    (a stopped run) skips the embedding step; the other publishers make no calls."""
    if not args.publish_tags:
        return
    if not served_text_dir(args.publish_tags).is_dir():
        RUN_TROUBLE.set(); print("Live bill text directory missing; no Luna files published (earlier files kept)", flush=True)
    else:
        # Only reviews of the exact Markdown the site serves are published, by every publisher below.
        served = served_text_dir(args.publish_tags)
        if args.input == "markdown" and args.execute:
            # The data sync can re-render text during a long run; re-attach again so an identical re-render
            # landing after the run-start pass is not withheld. All workers have finished here.
            late, _ = _rebinding.rebind_equivalent_reviews(args.cache_dir, served)
            if late:
                print("Re-attached %d reviews to text re-rendered during the run, e.g. %s"
                      % (len(late), ", ".join(late[:8])), flush=True)
        live, withheld = live_reviews(args.cache_dir, served)
        if withheld:
            print("Withheld %d reviews whose text is not the live Markdown, e.g. %s"
                  % (len(withheld), ", ".join(withheld[:8])), flush=True)
        try:
            print("Published Luna tags for", _tags.publish_tags(args.cache_dir, args.publish_tags,
                                                           detailed.load_registry(), live), "bills", flush=True)
        except OSError as error:
            print("Tag publish failed:", type(error).__name__, flush=True)
            raise SystemExit(3)
        try:
            print("Published Luna highlights for",
                  publish_highlights(args.cache_dir, served, args.publish_tags.parent / "highlights", live),
                  "bills", flush=True)
        except Exception as error:
            RUN_TROUBLE.set(); print("Highlight publish failed:", type(error).__name__, flush=True)
        if args.related_bills and args.execute and network_ok:
            try:
                publish_related(args, live)
            except Exception as error:
                RUN_TROUBLE.set(); print("Related bills not updated:", type(error).__name__, flush=True)
        if args.stages:
            for name, folder, publish in (("changes", "changes", publish_changes),
                                          ("fiscal checks", "fiscal", publish_fiscal)):
                try:
                    print("Published Luna", name, "for",
                          publish(args.cache_dir, args.publish_tags.parent / folder, live), "bills",
                          flush=True)
                except Exception as error:
                    RUN_TROUBLE.set(); print("Publishing", name, "failed:", type(error).__name__, flush=True)
        for flag, name, module, filename in ((args.suggest_topics, "extras", "topic_suggestions", "extras.json"),
                                             (args.audit_sample, "audit counts", "audit", "audit.json")):
            if not flag:
                continue
            try:
                publisher = importlib.import_module("atlas.review." + module)
                publish = publisher.publish_extras if name == "extras" else publisher.publish
                reviews = [(bill_id, bundle) for bill_id, bundle, _ in _current_reviews(args.cache_dir, live)]
                print("Published Luna", name, "for", publish(reviews, args.cache_dir,
                                                              args.publish_tags.parent / filename),
                      "bills", flush=True)
            except Exception as error:
                RUN_TROUBLE.set(); print("Publishing", name, "failed:", type(error).__name__, flush=True)
