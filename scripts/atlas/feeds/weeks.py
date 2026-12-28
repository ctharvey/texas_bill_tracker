"""Weekly pages (#65): /week/<Monday> (/week/2027-01-11) lists the bills filed and the bills that moved from that
Monday to Sunday, Texas time, grouped by topic, at an address that lasts. For each week with any activity it writes
- live/weeks/<Monday>.json and live/weeks/index.json, which the app draws the page and the Articles list from;
- live/share/week/<Monday>.html, the same page for search engines.
Past weeks are worked out again on every run from each bill's dated actions, so a correction in the official record
reaches them; the snapshot keeps a bill's last 12 actions, and a bill with that many is read from its full history.
src/core/weeks.js names the addresses the same way and src/features/week/view.js draws the page in the app."""
from __future__ import annotations

from datetime import date, datetime, timedelta
import hashlib
import json
from pathlib import Path
import re
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

import pages
import page_head
from atlas.feeds.site import BILL_ID, SHARE_DESCRIPTION_MAX, SHARE_TITLE_MAX, SITE, SITE_CARD, bill_number, clip
from atlas.feeds.write import _write_page, write_if_changed

WEEK_FORMAT, INDEX_FORMAT = "texas-bill-week-v1", "texas-bill-weeks-v1"
WEEK = re.compile(r"20\d{2}-\d{2}-\d{2}")
ACTIONS_KEPT = 12  # atlas.sync.parse keeps this many in the snapshot.
SHOWN = 25  # Bills listed with their caption under each topic; the rest are linked by number.
CAPTION_MAX = 200
OTHER = "Other"
_TYPES = ("HB", "SB", "HJR", "SJR", "HCR", "SCR", "HR", "SR")
# The filing itself, and entries that record names or votes rather than a step forward.
_NOT_A_MOVE = re.compile(r"filed|received by the (?:secretary of the senate|chief clerk).*"
                         r"|.*\b(?:co-?)?(?:author|sponsor)s?\b.*\bauthorized\b.*|.*\brecorded in (?:the )?journal\b.*", re.I)


def _day(text: object) -> date | None:
    try:
        return date.fromisoformat(str(text or "")[:10])
    except ValueError:
        return None


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def snapshot_day(snapshot: dict) -> date | None:
    """The day in Texas when the snapshot was made; nothing dated later is counted."""
    try:
        made = datetime.fromisoformat(str(snapshot.get("generated_at") or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return made.astimezone(ZoneInfo("America/Chicago")).date() if made.tzinfo else made.date()


def dated_actions(bill: dict, history_dir: Path | None = None) -> list[tuple[date, str]]:
    """(day, text) of each dated action, oldest first; from history.json when the snapshot's list may be cut short."""
    actions, days = bill.get("actions") or [], bill.get("action_dates") or []
    pairs = list(zip(days, actions)) if len(days) == len(actions) else []
    if not pairs and bill.get("last_action_date") and actions:
        pairs = [(bill["last_action_date"], actions[-1])]
    if len(actions) >= ACTIONS_KEPT and history_dir is not None:
        try:
            events = json.loads((history_dir / bill["id"] / "history.json").read_text("utf-8")).get("events")
        except (OSError, ValueError, AttributeError):
            events = None
        if isinstance(events, list) and len(events) >= len(actions):
            pairs = [(e.get("date"), e.get("text")) for e in events if isinstance(e, dict)]
    return [(d, " ".join(str(text).split())) for d, text in ((_day(d), t) for d, t in pairs) if d and text]


def _bill_order(bill_id: str) -> tuple[int, int]:
    kind = re.match(r"[A-Z]+", bill_id).group()
    return _TYPES.index(kind), int(bill_id[len(kind):])


def _grouped(rows: dict[str, object], topics: dict[str, str]) -> list[list]:
    """[[topic, [row, ...]], ...]: the topics with most bills first, "Other" last, bills in number order."""
    groups: dict[str, list] = {}
    for bill_id in sorted(rows, key=_bill_order):
        groups.setdefault(topics.get(bill_id) or OTHER, []).append(rows[bill_id])
    return [[name, groups[name]] for name in sorted(groups, key=lambda n: (n == OTHER, -len(groups[n]), n))]


def week_data(snapshot: dict, topics: dict[str, str], history_dir: Path | None = None) -> list[dict]:
    """One record per week with a filed or moved bill, oldest first. topics: bill id -> its first topic."""
    last = snapshot_day(snapshot)
    filed: dict[date, dict] = {}
    moved: dict[date, dict] = {}
    for bill in snapshot.get("bills") or []:
        if not isinstance(bill, dict) or not BILL_ID.fullmatch(str(bill.get("id", ""))):
            continue
        day = _day(bill.get("filed_at"))
        if day and (last is None or day <= last):
            filed.setdefault(monday(day), {})[bill["id"]] = bill["id"]
        for day, text in dated_actions(bill, history_dir):
            if (last is None or day <= last) and not _NOT_A_MOVE.fullmatch(text):
                moved.setdefault(monday(day), {})[bill["id"]] = [bill["id"], text[:200], day.isoformat()]  # The last one stays.
    weeks = sorted(filed.keys() | moved.keys())
    return [{"format": WEEK_FORMAT, "week": w.isoformat(), "end": (w + timedelta(days=6)).isoformat(),
             "open": last is not None and w <= last <= w + timedelta(days=6),
             "previous": weeks[i - 1].isoformat() if i else None,
             "next": weeks[i + 1].isoformat() if i + 1 < len(weeks) else None,
             "filed_count": len(filed.get(w, {})), "moved_count": len(moved.get(w, {})),
             "moved": _grouped(moved.get(w, {}), topics), "filed": _grouped(filed.get(w, {}), topics)}
            for i, w in enumerate(weeks)]


def week_path(week: str) -> str:
    return f"week/{week}"


def _date_text(day: str, year: bool = True) -> str:
    d = date.fromisoformat(day)
    return f"{d:%b} {d.day}" + (f", {d.year}" if year else "")


def week_label(week: str, end: str) -> str:
    """"Jan 11 to 17, 2027", "Nov 30 to Dec 6, 2026", "Dec 28, 2026 to Jan 3, 2027"."""
    a, b = date.fromisoformat(week), date.fromisoformat(end)
    if a.year != b.year:
        return f"{_date_text(week)} to {_date_text(end)}"
    return f"{_date_text(week, False)} to {f'{b.day}, {b.year}' if a.month == b.month else _date_text(end)}"


def _count(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def week_lead(data: dict) -> str:
    counts = f"{_count(data['filed_count'], 'bill was', 'bills were')} filed"
    if data["moved_count"]:
        counts += f" and {data['moved_count']:,} moved forward"
    return f"{counts} in the Texas Legislature {'so far this week' if data['open'] else 'this week'}, {week_label(data['week'], data['end'])}."


def _a(value: object) -> str:
    return escape(str(value), {'"': "&quot;"})


def week_page(data: dict, by_id: dict[str, dict], headlines: dict[str, str], shell: str, site: str = SITE) -> str:
    label, url = week_label(data["week"], data["end"]), site + week_path(data["week"])
    title = clip(f"Texas bills filed and moved: {label}", SHARE_TITLE_MAX)
    lead = week_lead(data)
    names = [name for name, _rows in (data["moved"] or data["filed"]) if name != OTHER][:3]
    description = clip(lead + (f" Most were about {', '.join(names).lower()}." if len(names) > 1 else ""), SHARE_DESCRIPTION_MAX)

    def link(bill_id: str) -> str:
        return f'<a href="{_a(f"{site}bill/{bill_id}")}">{escape(bill_number(bill_id))}</a>'

    def about(bill_id: str) -> str:
        bill = by_id.get(bill_id) or {}
        text = headlines.get(bill_id) or bill.get("caption") or bill.get("title") or ""
        return f": {escape(clip(text, CAPTION_MAX))}" if text else ""

    def section(heading: str, groups: list, moved: bool) -> list[str]:
        out = [f"<h2>{escape(heading)}</h2>"]
        for name, rows in groups:
            items = [f"<li>{link(r[0])}{about(r[0])} <small>{escape(r[1])}, {escape(_date_text(r[2], False))}</small></li>" if moved
                     else f"<li>{link(r)}{about(r)}</li>" for r in rows[:SHOWN]]
            out += [f"<h3>{escape(name)} ({len(rows):,})</h3>", "<ul>\n" + "\n".join(items) + "\n</ul>"]
            if len(rows) > SHOWN:
                rest = ", ".join(link(r[0] if moved else r) for r in rows[SHOWN:])
                out.append(f"<p>Also: {rest}</p>")
        return out

    body = [f"<h1>Texas bills, {escape(label)}</h1>", f"<p>{escape(lead)}</p>",
            "<p><small>From the official record. One-line summaries of reviewed bills are written by Luna, an AI model, "
            "and can be wrong; the rest are the bills’ own captions.</small></p>"]
    if data["moved"]:
        body += section(f"Moved forward ({data['moved_count']:,})", data["moved"], True)
    if data["filed"]:
        body += section(f"Filed ({data['filed_count']:,})", data["filed"], False)
    near = [f'<a href="{_a(site + week_path(data[k]))}">{text}</a>'
            for k, text in (("previous", "The week before"), ("next", "The week after")) if data[k]]
    near.append(f'<a href="{_a(site + "articles")}">Articles and every week</a>')
    body.append(f"<p>{' · '.join(near)}</p>")
    listed = list(dict.fromkeys(f"{site}bill/{r[0] if isinstance(r, list) else r}"
                                for groups in (data["moved"], data["filed"]) for _n, rows in groups for r in rows[:SHOWN]))
    head = page_head.head_html(title=title, description=description, url=url, image=f"{site}{SITE_CARD}",
                               jsonld=(page_head.collection(name=title, url=url, description=description, items=listed),
                                       page_head.breadcrumbs(site, [("Articles", f"{site}articles"), (label, url)])))
    content = f'\n<article class="week-page static-page" aria-label="Texas bills, {_a(label)}">\n' + "\n".join(body) + "\n</article>\n"
    version = hashlib.sha256((head + content).encode()).hexdigest()[:12]
    return pages.render_page(shell, head=f'{head}<meta name="page-version" content="{version}">', content=content,
                             view=f"week:{data['week']}")


def _json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n"


def write_week_pages(snapshot: dict, groups: dict, headlines: dict[str, str] | None, live_dir: Path, share_dir: Path,
                     site: str = SITE, shell: str | None = None, changed: list[str] | None = None,
                     history_dir: Path | None = None) -> list[str]:
    """live_dir/weeks/*.json and, with the shell, share_dir/week/<Monday>.html; returns the sitemap paths. groups is
    site_pages.bill_groups: bill id -> [(kind, key, name)]. A snapshot with no bills writes and removes nothing."""
    topics = {b: next((name for kind, _k, name in rows if kind == "topic"), "") for b, rows in groups.items()}
    weeks = week_data(snapshot, topics, history_dir)
    if not weeks:
        return []
    out = live_dir / "weeks"
    out.mkdir(parents=True, exist_ok=True)
    for data in weeks:
        write_if_changed(out / f"{data['week']}.json", _json(data))
    write_if_changed(out / "index.json", _json({"format": INDEX_FORMAT, "weeks": [
        [d["week"], d["end"], d["filed_count"], d["moved_count"]] for d in reversed(weeks)]}))
    keep = {d["week"] for d in weeks}
    folder = share_dir / "week"
    if shell is not None:
        folder.mkdir(parents=True, exist_ok=True)
        by_id = {b["id"]: b for b in snapshot["bills"] if isinstance(b, dict) and b.get("id")}
        for data in weeks:
            _write_page(folder / f"{data['week']}.html", week_page(data, by_id, headlines or {}, shell, site),
                        week_path(data["week"]), changed)
    for path in [*out.glob("*.json"), *(folder.glob("*.html") if folder.is_dir() else ())]:
        if WEEK.fullmatch(path.stem) and path.stem not in keep:  # A date the official record corrected.
            path.unlink(missing_ok=True)
    return [week_path(d["week"]) for d in weeks] if shell is not None else []
