"""The statute index (live/statutes): build it from bill text, track first-seen days, group by chapter."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
import re
import sys
from atlas.feeds.site import BILL_ID
from atlas.feeds.write import write_if_changed
from atlas.feeds.statutes.parse import (
    CHAPTER_KEY, CHAPTER_KIND, KIND_LETTER, LAW_NAME, STATUTE_FORMAT, STATUTE_KEY, STATUTE_SECTION_FORMAT,
    _bill_order, _latest_text, _law_chapter_title, _open_law, bill_chapters, bill_statutes, section_headings
)


def build_statutes(snapshot: dict, text_dir: Path, law_dir: Path | None = None) -> tuple[dict, dict[str, dict]]:
    """(index, {file name: section document}) from every bill's latest text version. `chapters` lists the whole
    chapters bills repeal, amend or add ("cited" ones are left out); `h` comes from the law copy at law_dir."""
    by_key: dict[str, list[dict]] = {}
    by_chapter: dict[str, dict[str, str]] = {}
    bills_meta: dict[str, dict] = {}
    for bill in snapshot.get("bills") or []:
        bill_id = str(bill.get("id", "")) if isinstance(bill, dict) else ""
        if not BILL_ID.fullmatch(bill_id):
            continue
        found = _latest_text(text_dir, bill_id)
        if not found:
            continue
        version, markdown = found
        sections, unparsed = bill_statutes(markdown)
        bills_meta[bill_id] = {"v": version["code"], "n": len(sections), "u": unparsed}
        for chapter_key, chapter_kind in bill_chapters(markdown).items():
            if chapter_kind in CHAPTER_KIND and CHAPTER_KEY.fullmatch(chapter_key) and chapter_key[:2] in LAW_NAME:
                by_chapter.setdefault(chapter_key, {})[bill_id] = CHAPTER_KIND[chapter_kind]
        for key, entry in sections.items():
            by_key.setdefault(key, []).append({"bill": bill_id, "version": version["code"],
                                               "version_name": str(version.get("name") or version["code"]), **entry})
    index = {"format": STATUTE_FORMAT, "codes": {abbr: LAW_NAME[abbr] for abbr in sorted({k[:2] for k in by_key})},
             "sections": {}, "bills": dict(sorted(bills_meta.items()))}
    constitution = [k for k in by_key if k.startswith("CN ")]
    law = _open_law(law_dir) if by_chapter or constitution else None
    # A Constitution key takes the copy's case ("Section 3A" in a bill is the copy's "3a"); a new section keeps the
    # bill's. Other codes' keys are upper case already.
    for key in constitution if law is not None else []:
        number = key[3:]
        found = law.section_chapter("CN", number)
        stored = law.section_id(found[1], law.local_section("CN", number)) if found else None
        if stored and f"CN {found[0]}.{stored}" != key:
            by_key.setdefault(f"CN {found[0]}.{stored}", []).extend(by_key.pop(key))
    index["chapters"] = {
        key: {"h": _law_chapter_title(law, key[:2], key[3:]),
              "b": [[bill, kind] for bill, kind in sorted(by_chapter[key].items(), key=lambda p: _bill_order(p[0]))]}
        for key in sorted(by_chapter)}
    files = {}
    for key in sorted(by_key):
        entries = sorted(by_key[key], key=lambda e: (e["bill"][:2] != "HB", int(re.sub(r"\D", "", e["bill"]) or 0), e["bill"]))
        heading, own = section_headings(entries, constitution=key.startswith("CN "))
        index["sections"][key] = {"h": heading, "b": [[e["bill"], KIND_LETTER[e["kind"]]] for e in entries]}
        if own:
            index["sections"][key]["hb"] = own
        code, number = key.split(" ")
        files[f"{code}-{number}.json"] = {"format": STATUTE_SECTION_FORMAT, "key": key, "code": code,
                                          "code_name": LAW_NAME[code], "section": number, "heading": heading,
                                          "entries": entries}
    return index, files


def chicago_today(now: dt.datetime | None = None) -> str:
    """This run's day in Chicago (the site's day)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        zone = ZoneInfo("America/Chicago")
    except Exception:  # No tz database (some Windows Pythons): the US rule, so CDT does not give yesterday.
        zone = dt.timezone(dt.timedelta(hours=-5 if _us_central_dst(now) else -6))
    return now.astimezone(zone).date().isoformat()


def _us_central_dst(now: dt.datetime) -> bool:
    """Central daylight time: 2 a.m. CST on the second Sunday of March to 2 a.m. CDT on the first Sunday of November
    (08:00 and 07:00 UTC)."""
    utc = now.astimezone(dt.timezone.utc)

    def sunday(month: int, nth: int) -> dt.date:
        first = dt.date(utc.year, month, 1)
        return first + dt.timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1))

    start = dt.datetime.combine(sunday(3, 2), dt.time(8), dt.timezone.utc)
    end = dt.datetime.combine(sunday(11, 1), dt.time(7), dt.timezone.utc)
    return start <= utc < end


_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
FIRST_SEEN_FORMAT = "texas-bill-statutes-first-seen-v1"
FIRST_SEEN_FILE = "first-seen.json"


# First-seen history: the day this job first indexed each bill as changing each section, kept in its own file that
# only grows. It is never rebuilt from the published index, so a bad run (no texts, a partial read, older code after a
# rollback) cannot erase it, and a pair that leaves and returns keeps its first day.
# {"format", "from": baseline day, "pairs": {key: {bill: day, or null when already indexed at the baseline}}}
def load_first_seen(path: Path) -> dict | None:
    """None when the file is absent; raises ValueError when it is present but not a valid history."""
    try:
        data = json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return None
    except OSError as error:
        raise ValueError(str(error)) from error
    if not (isinstance(data, dict) and data.get("format") == FIRST_SEEN_FORMAT
            and _DAY.fullmatch(str(data.get("from") or "")) and isinstance(data.get("pairs"), dict)):
        raise ValueError("not a first-seen history")
    for key, bills in data["pairs"].items():
        if not (isinstance(bills, dict) and all(isinstance(b, str) and (d is None or (isinstance(d, str) and _DAY.fullmatch(d)))
                                                 for b, d in bills.items())):
            raise ValueError(f"bad entry for {key!r}")
    return data


def merge_first_seen(history: dict | None, index: dict, day: str) -> dict:
    """The history plus every pair in the index it lacks, stamped `day`; nothing is ever removed or re-dated.
    Without a history the index's pairs are the baseline (null: present before first-seen days existed)."""
    pairs = {key: dict(bills) for key, bills in (history or {}).get("pairs", {}).items()}
    for key, entry in index["sections"].items():
        known = pairs.setdefault(key, {})
        for bill, _kind in entry["b"]:
            known.setdefault(bill, None if history is None else day)
    # Chapter pairs (keys have no dot, so they never meet a section key) join the same history. A history written
    # before chapters were indexed gets them as its baseline for them (null), so deploying this does not flood.
    chapters_from = (history or {}).get("chapters_from") or day
    stamp = day if (history or {}).get("chapters_from") else None
    for key, entry in (index.get("chapters") or {}).items():
        known = pairs.setdefault(key, {})
        for bill, _kind in entry["b"]:
            known.setdefault(bill, stamp)
    return {"format": FIRST_SEEN_FORMAT, "from": history["from"] if history else day, "chapters_from": chapters_from,
            "pairs": {key: dict(sorted(bills.items())) for key, bills in sorted(pairs.items())}}


def project_first_seen(index: dict, history: dict) -> None:
    """index.sections[key].f (and chapters[key].f) = {bill: day} for the index's pairs first seen after the baseline."""
    index["first_seen_from"] = history["from"]
    for group in ("sections", "chapters"):
        for key, entry in (index.get(group) or {}).items():
            known = history["pairs"].get(key, {})
            days = {bill: known[bill] for bill, _kind in entry["b"] if isinstance(known.get(bill), str)}
            if days:
                entry["f"] = days


def _index_has_sections(path: Path) -> bool:
    try:
        sections = json.loads(path.read_text("utf-8")).get("sections")
    except (OSError, ValueError, AttributeError):
        return False
    return isinstance(sections, dict) and bool(sections)


def write_statutes(snapshot: dict, text_dir: Path, out_dir: Path, today: str | None = None,
                   law_dir: Path | None = None) -> tuple[int, int, int]:
    """Writes out_dir/index.json and out_dir/sections/<CODE>-<section>.json; removes sections no bill touches now.
    Returns (written, unchanged, removed). Does nothing without a text directory, and keeps the previous index when
    this run found no section at all (an unreadable text folder). `today` is this run's day (tests pin it)."""
    if not text_dir.is_dir():
        return 0, 0, 0
    index, files = build_statutes(snapshot, text_dir, law_dir)
    if not index["sections"] and _index_has_sections(out_dir / "index.json"):
        print("Statute index: this run found no sections; keeping the previous index", file=sys.stderr, flush=True)
        return 0, 0, 0
    out_dir.mkdir(parents=True, exist_ok=True)
    day = today or chicago_today()
    try:
        history = load_first_seen(out_dir / FIRST_SEEN_FILE)
    except ValueError as error:
        # Never start over on top of a history we cannot read: that would mark every later pair old, or re-date them.
        print(f"Statute first-seen history unreadable ({error}); first-seen days not updated", file=sys.stderr, flush=True)
    else:
        if index["sections"] and _DAY.fullmatch(day):  # An empty index never becomes the baseline.
            history = merge_first_seen(history, index, day)
            # Before the index, so the index never names a day the history lacks.
            write_if_changed(out_dir / FIRST_SEEN_FILE, json.dumps(history, ensure_ascii=False, separators=(",", ":")) + "\n")
        if history is not None:  # Without a usable day the days already recorded still show.
            project_first_seen(index, history)
    sections_dir = out_dir / "sections"
    sections_dir.mkdir(parents=True, exist_ok=True)
    written = unchanged = removed = 0
    for name, document in files.items():
        if write_if_changed(sections_dir / name, json.dumps(document, ensure_ascii=False, separators=(",", ":")) + "\n"):
            written += 1
        else:
            unchanged += 1
    for stale in sections_dir.glob("*.json"):
        if stale.name not in files and re.fullmatch(r"[A-Z]{2}-[0-9A-Za-z.-]+\.json", stale.name):
            stale.unlink()
            removed += 1
    # The index goes last, so it never names a section file that is not there yet.
    write_if_changed(out_dir / "index.json", json.dumps(index, ensure_ascii=False, separators=(",", ":")) + "\n")
    return written, unchanged, removed


def chapter_of(key: str) -> str:
    code, number = key.split(" ")
    return f"{code} {number.split('.')[0].upper()}"


def _valid_pairs(entry: dict) -> list[tuple[str, str]]:
    pairs = entry.get("b") if isinstance(entry.get("b"), list) else []
    return [(x[0], x[1]) for x in pairs if isinstance(x, list) and len(x) == 2 and isinstance(x[0], str)
            and BILL_ID.fullmatch(x[0]) and isinstance(x[1], str)]


def chapter_groups(index: dict) -> dict[str, dict]:
    """{"PE 46": {"h", "whole": [(bill, kind)], "since": {bill: day}, "sections": {"PE 46.06": ([(bill, kind)], {bill: day}, heading)}}}
    for every chapter with a whole-chapter entry or a section in the index. Unexpected keys are skipped."""
    groups: dict[str, dict] = {}

    def group(key: str) -> dict:
        return groups.setdefault(key, {"h": "", "whole": [], "since": {}, "sections": {}})

    for key, entry in (index.get("chapters") or {}).items():
        if not (isinstance(key, str) and CHAPTER_KEY.fullmatch(key) and key[:2] in LAW_NAME and isinstance(entry, dict)):
            continue
        g = group(key)
        g["h"] = entry["h"] if isinstance(entry.get("h"), str) else ""
        g["whole"] = _valid_pairs(entry)
        g["since"] = {b: d for b, d in (entry.get("f") if isinstance(entry.get("f"), dict) else {}).items()
                      if isinstance(d, str)}
    for key, entry in (index.get("sections") or {}).items():
        if not (isinstance(key, str) and STATUTE_KEY.fullmatch(key) and key[:2] in LAW_NAME and isinstance(entry, dict)):
            continue
        since = {b: d for b, d in (entry.get("f") if isinstance(entry.get("f"), dict) else {}).items() if isinstance(d, str)}
        group(chapter_of(key))["sections"][key] = (_valid_pairs(entry), since,
                                                   entry["h"] if isinstance(entry.get("h"), str) else "")
    return groups
