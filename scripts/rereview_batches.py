"""Re-review batches (#17): what one would do before it is approved, and what is stored and spent. Makes no calls to
Luna and writes nothing.

    python scripts/rereview_batches.py preview 2026-12-family-law [--live https://billatlas.org/live]
        From public data: the bills, how many, the usual cost and the most the batch could cost.
    python scripts/rereview_batches.py check --cache-dir <cache>
        On the server: whether every finished review still has the request and answer it came from, what the reviews
        were made with, and how far each batch is.
"""
from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path
import tempfile
from urllib.request import Request, urlopen

from atlas.extraction import classify_bill, extract_bill
from atlas.llm import flex_boundary
from atlas.review import batches
from atlas.review.documents import load_markdown_document
from atlas.review.files import _read_json
from atlas.review.queue import saved_request

USUAL_USD = .01  # a full review with its later passes (docs/review-pipeline.md); a real batch will show the true figure
LAW_BYTES = 30000  # the current law a request can carry beyond the text (law_context.py's own limits, rounded up)


def read(live: str, name: str) -> bytes:
    if live.startswith("https://"):
        with urlopen(Request(live.rstrip("/") + "/" + name, headers={"User-Agent": "TexasBillAtlas/1.0"}), timeout=30) as r:
            return r.read()
    return (Path(live) / name).read_bytes()


def most(request: dict, first_try: int) -> float:
    """The most one bill can cost: every try, three questions after each, and every later pass, all at their caps."""
    caps = [classify_bill.FIRST_PASS_TOKENS * (1 + n) for n in range(first_try, classify_bill.MAX_FIRST_PASS_RETRIES + 1)]
    padded = {**request, "law": "x" * LAW_BYTES}
    return batches.ceiling(padded, (*caps, *batches.QUESTION_CAPS * len(caps), *batches.LATER_CAPS))


def preview(name: str, live: str, folder: Path) -> int:
    try:
        data = json.loads((folder / (name + ".json")).read_text("utf-8"))
        batch = batches.parse(data, name)
    except (OSError, ValueError) as error:
        print("This batch would be refused:", error)
        return 1
    listed = {b["id"] for b in json.loads(read(live, "bills.json"))["bills"]}
    reviewed = set(json.loads(read(live, "luna/status.json"))["reviewed"])
    registry, total, unread, skipped = extract_bill.load_registry(), 0.0, [], []
    with tempfile.TemporaryDirectory() as tmp:
        for bill, first_try in batch["bills"].items():
            if bill not in listed or bill not in reviewed:
                skipped.append(bill)
                continue
            try:
                index = read(live, f"text/{bill}/index.json")
                code = json.loads(index)["versions"][-1]["code"]
                path = Path(tmp) / bill
                path.mkdir()
                (path / "index.json").write_bytes(index)
                (path / (code + ".md")).write_bytes(read(live, f"text/{bill}/{code}.md"))
                document = load_markdown_document(bill, Path(tmp), code)
                total += most(classify_bill.build_request(document, registry), first_try)
            except (OSError, ValueError, KeyError, IndexError):
                unread.append(bill)
    count = len(batch["bills"]) - len(skipped)
    print("%s: %s" % (name, data["reason"]))
    for group in data["groups"]:
        print("\n%d bills%s: %s\n  %s" % (len(group["bills"]), ", starting with the longest answer"
                                          if group.get("more_room") else "", group["rule"], " ".join(group["bills"])))
    print("\nTotal: %d of %d reviewed bills. Usual cost about $%.2f; if every call hit its cap, $%.2f. The batch stops "
          "at $%.2f.%s" % (count, len(reviewed), count * USUAL_USD, total, batch["limit"],
                           " Paused." if batch["paused"] else ""))
    if skipped:
        print("Not reviewed yet, so not redone (%d): %s" % (len(skipped), " ".join(skipped)))
    if unread:
        print("Text not readable, so left out of the capped figure (%d): %s" % (len(unread), " ".join(unread)))
    return 0


def made_with(request: dict) -> tuple:
    """What a saved first-pass request was made with: its policy areas and its answer limit."""
    areas = request["text"]["format"]["schema"]["properties"]["policy_tags"]["items"]["properties"]["tag"]["enum"]
    return tuple(areas), request["max_output_tokens"]


def check(cache_dir: Path, folder: Path) -> int:
    key_of, areas_now = flex_boundary.FlexBoundary.key, classify_bill.load_policy_tags()
    finished, missing, reused = 0, [], 0
    limits, without, editions = collections.Counter(), collections.Counter(), collections.Counter()
    for path in sorted((cache_dir / "reviews").glob("*.json")):
        review = _read_json(path)
        if not batches.BILL.fullmatch(path.stem) or not isinstance(review, dict) or not isinstance(review.get("result"), dict):
            continue
        finished += 1
        editions[review.get("agency_edition") or 1] += 1
        reused += bool(review.get("reused_from"))
        request = saved_request(cache_dir, review.get("first_pass_request_key"), key_of)
        if request is None:
            missing.append(path.stem)
            continue
        areas, limit = made_with(request)
        limits[limit] += 1
        without.update(set(areas_now) - set(areas))
    print("%d finished reviews (%d copied from an identical companion)" % (finished, reused))
    print("Saved request or answer missing: %d%s" % (len(missing), " - kept as they are, never sent again: "
                                                     + " ".join(missing) if missing else ""))
    print("Made without a current policy area:", ", ".join("%s %d" % x for x in without.most_common()) or "none")
    print("Answer limit:", ", ".join("%d tokens %d" % x for x in sorted(limits.items())))
    print("Agency list edition:", ", ".join("%d: %d" % x for x in sorted(editions.items())))
    ledger = _read_json(cache_dir / "budget.json") or {}
    for batch in batches.load(folder):
        state = _read_json(cache_dir / "batches" / (batch["name"] + ".json")) or {}
        states = collections.Counter((state.get("bills") or {}).get(b, {}).get("state", "open") for b in batch["bills"])
        print("Batch %s%s: %s; $%.4f of $%.2f spent" % (
            batch["name"], " (paused)" if batch["paused"] else "",
            ", ".join("%s %d" % x for x in sorted(states.items())),
            batches.cost_of(state.get("calls") or {}, ledger), batch["limit"]))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("preview", help="what a batch would do, from public data")
    one.add_argument("name")
    one.add_argument("--live", default="https://billatlas.org/live", help="the site's data: an address or a folder")
    two = commands.add_parser("check", help="stored reviews and batch progress, on the server")
    two.add_argument("--cache-dir", type=Path, required=True)
    for command in (one, two):
        command.add_argument("--batches", type=Path, default=batches.BATCH_DIR, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    return preview(args.name, args.live, args.batches) if args.command == "preview" else check(args.cache_dir, args.batches)


if __name__ == "__main__":
    raise SystemExit(main())
