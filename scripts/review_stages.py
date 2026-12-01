"""Pure stage logic for the staged Luna review: detector, version update, and fiscal check.

The code is in atlas/review/stages.py; this entry keeps the script path, `import review_stages` and every name.
Import atlas.review.stages itself to patch a name: a patch on this module does not reach its calls."""
from __future__ import annotations

from atlas.review.stages import (
    DOCUMENTS_FORMAT, FISCAL_FORMAT, FISCAL_TYPES, ROOT, _diff, _squash, _with_ids, build_fiscal_request,
    build_version_update_request, fiscal_binding, fiscal_check, fiscal_documents_for, latest_version,
    load_fiscal_documents, page_diff, paragraph_diff, previous_for_update, public_fiscal, stage_plan,
    validate_fiscal, validate_version_update, version_code, version_update
)  # noqa: F401
