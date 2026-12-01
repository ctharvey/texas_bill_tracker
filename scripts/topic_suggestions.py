"""Second pass: one cacheable Luna call per settled review for topic suggestions (private), reader extras (public

Entry point only (units and operators run this path); the code is in atlas/review/topic_suggestions.py."""
from atlas.review.topic_suggestions import main


if __name__ == "__main__":
    raise SystemExit(main())
