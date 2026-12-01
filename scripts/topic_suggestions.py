"""Second pass: one cacheable Luna call per settled review for topic suggestions (private), reader extras (public

The code is in atlas/review/topic_suggestions.py; this entry keeps the script path, `import topic_suggestions` and every name.
Import atlas.review.topic_suggestions itself to patch a name: a patch on this module does not reach its calls."""
from __future__ import annotations

from atlas.review.topic_suggestions import (
    AGENCY_TEXT, BILL_RE, EXTRAS_FORMAT, EXTRAS_SHARDS, FORMAT, MIN_QUOTE_ALNUM, ROOT, SCOPE_SCHEMA, TERM, VOTES,
    _alnum, _norm, _publish_shards, _schema, _terms, _valid, _vote_entry, agency_candidate, bill_text, build_request,
    check_scope, current_text, decision, due, extras_entry, input_hash, main, publish_extras, read_scope, record_for,
    review_input, scope_entry, scope_hash, suggest, tally, validate, vote_due, votes, with_vote
)  # noqa: F401


if __name__ == "__main__":
    raise SystemExit(main())
