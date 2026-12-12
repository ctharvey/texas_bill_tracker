"""Bills worth a small agency rerun: stored reviews that name, without an id, a body added to the agency list after
the edition the review was made with (#25). Read-only: no calls, nothing written.

Prints each bill with the added bodies its review names, then the --bill-id flags for
`review_pipeline.py ... --refresh-agencies`, which reviews just those bills against the latest list. Until then the
names already reach the site through publish-time name matching; the rerun lets Luna place the body properly."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

from atlas.extraction import extract_bill as detailed
from atlas.review.publish.agencies import named_agency_id, registry_id_of

BILL_RE = re.compile(r"[A-Z]{2,4}\d{1,5}")


def candidates(cache_dir: Path) -> dict[str, list[str]]:
    latest = detailed.load_registry()
    added_since: dict[int, dict[str, str]] = {}
    out = {}
    for path in sorted((cache_dir / "reviews").glob("*.json")):
        if not BILL_RE.fullmatch(path.stem):
            continue
        try:
            review = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        result = review.get("result") if isinstance(review, dict) else None
        if not isinstance(result, dict):
            continue
        edition = review.get("agency_edition")
        edition = edition if isinstance(edition, int) and not isinstance(edition, bool) and edition >= 1 else 1
        if edition not in added_since:
            had = {a["id"] for a in detailed.load_registry(edition=edition)}
            added_since[edition] = {a["id"]: a["name"] for a in latest if a["id"] not in had}
        added = added_since[edition]
        names = sorted({added[found] for agency in result.get("agencies") or [] if isinstance(agency, dict)
                        and registry_id_of(agency) is None
                        and (found := named_agency_id(agency, added)) is not None})
        if names:
            out[path.stem] = names
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cache-dir", type=Path, required=True, help="The review cache (reviews/ inside it)")
    args = parser.parse_args()
    found = candidates(args.cache_dir)
    for bill_id, names in found.items():
        print(bill_id + ":", "; ".join(names))
    print("%d bills" % len(found))
    if found:
        print(" ".join("--bill-id " + b for b in found))


if __name__ == "__main__":
    main()
