"""Related-entities pass: a supplemental Luna read of a bill's text listing every government body it involves.

The code is in atlas/review/related_entities.py; this entry keeps the script path, `import related_entities` and every name.
Import atlas.review.related_entities itself to patch a name: a patch on this module does not reach its calls."""
from __future__ import annotations

from atlas.review.related_entities import (
    IMPACTS, RECORD_FORMAT, ROOT, SCHEMA, _squash, build_request, due, record_for, scan, validate, verified_entities
)  # noqa: F401
