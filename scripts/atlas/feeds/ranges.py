"""Bill-number index pages (#59): /bills lists every bill type's number ranges, /bills/<type>/<start> lists the bills
numbered in one range of 100 (HB 1000-1099). Every bill gets a stable crawl path through them, however far it falls
down the topic pages. src/core/ranges.js names the ranges the same way; tests/fixtures/bill_ranges.json holds cases
both sides must produce."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from xml.sax.saxutils import escape

import pages
import page_head
from atlas.feeds.members import MEMBER_CAPTION_MAX
from atlas.feeds.site import BILL_ID, SHARE_DESCRIPTION_MAX, SHARE_TITLE_MAX, SITE, SITE_CARD, bill_number, clip
from atlas.feeds.write import _write_page


# The eight types, in the order the index lists them; the name is "<type name>" in "Texas House bills".
BILL_TYPES = (("HB", "House bills"), ("SB", "Senate bills"), ("HJR", "House joint resolutions"),
              ("SJR", "Senate joint resolutions"), ("HCR", "House concurrent resolutions"),
              ("SCR", "Senate concurrent resolutions"), ("HR", "House resolutions"), ("SR", "Senate resolutions"))
TYPE_NAME = dict(BILL_TYPES)
RANGE_SIZE = 100
_SPLIT = re.compile(r"(HJR|SJR|HCR|SCR|HB|SB|HR|SR)([1-9]\d{0,4})")
RANGE_KEY = re.compile(r"(HJR|SJR|HCR|SCR|HB|SB|HR|SR)-(1|[1-9]\d{0,2}00)")


def range_start(number: int) -> int:
    """The first number of the range holding `number`: 1 for 1-99, else the hundred below it (1000 for 1042)."""
    return 1 if number < RANGE_SIZE else number // RANGE_SIZE * RANGE_SIZE


def range_end(start: int) -> int:
    return RANGE_SIZE - 1 if start == 1 else start + RANGE_SIZE - 1


def range_key(bill_id: str) -> str | None:
    """"HB1042" -> "HB-1000"; None for anything that is not a bill id."""
    match = _SPLIT.fullmatch(str(bill_id))
    if not match or not BILL_ID.fullmatch(str(bill_id)):
        return None
    return f"{match.group(1)}-{range_start(int(match.group(2)))}"


def range_path(key: str) -> str:
    """"HB-1000" -> "bills/hb/1000" (relative to the site)."""
    kind, start = key.split("-")
    return f"bills/{kind.lower()}/{start}"


def range_label(key: str) -> str:
    """"HB-1000" -> "HB 1000–1099"."""
    kind, start = key.split("-")
    return f"{kind} {start}–{range_end(int(start))}"


def _number(bill_id: str) -> int:
    return int(_SPLIT.fullmatch(bill_id).group(2))


def bill_ranges(snapshot: dict) -> dict[str, list[dict]]:
    """Range key -> its bills, lowest number first, for every valid bill in the snapshot; keys in index order."""
    out: dict[str, list[dict]] = {}
    for bill in snapshot.get("bills") or []:
        key = range_key(bill.get("id", "")) if isinstance(bill, dict) else None
        if key:
            out.setdefault(key, []).append(bill)
    order = {kind: i for i, (kind, _name) in enumerate(BILL_TYPES)}
    keys = sorted(out, key=lambda k: (order[k.split("-")[0]], int(k.split("-")[1])))
    return {k: sorted(out[k], key=lambda b: _number(b["id"])) for k in keys}


def _a(value: object) -> str:
    return escape(str(value), {'"': "&quot;"})


def _render(shell: str, head: str, content: str, view: str) -> str:
    version = hashlib.sha256((head + content).encode()).hexdigest()[:12]
    return pages.render_page(shell, head=f'{head}<meta name="page-version" content="{version}">', content=content,
                             view=view)


def index_page(ranges: dict[str, list[dict]], shell: str, site: str = SITE) -> str:
    """/bills: each bill type with its count and the ranges it has, linked."""
    url, title = f"{site}bills", "Texas bills by number"
    total = sum(len(rows) for rows in ranges.values())
    lead = f"All {total} bills and resolutions filed in the 90th Texas Legislature, by number, in pages of 100."
    description = clip(lead + " Find any House or Senate bill, joint resolution or resolution by its number.",
                       SHARE_DESCRIPTION_MAX)
    body = ["<h1>Texas bills by number</h1>", f"<p>{escape(lead)}</p>"]
    for kind, name in BILL_TYPES:
        keys = [k for k in ranges if k.split("-")[0] == kind]
        if not keys:
            continue
        count = sum(len(ranges[k]) for k in keys)
        items = "\n".join(f'<li><a href="{_a(site + range_path(k))}">{escape(range_label(k))}</a> '
                          f"({len(ranges[k])})</li>" for k in keys)
        body += [f'<h2 id="{kind.lower()}">{escape(name)} ({count})</h2>', f"<ul>\n{items}\n</ul>"]
    page = page_head.collection(name=title, url=url, description=description,
                                items=[site + range_path(k) for k in ranges])
    head = page_head.head_html(title=title, description=description, url=url, image=f"{site}{SITE_CARD}",
                               jsonld=(page, page_head.breadcrumbs(site, [("Bills by number", url)])))
    content = '\n<article class="bills-page static-page" aria-label="Bills by number">\n' + "\n".join(body) + "\n</article>\n"
    return _render(shell, head, content, "page:bills")


def range_page(key: str, bills: list[dict], shell: str, site: str = SITE, neighbors: tuple[str | None, str | None] = (None, None)) -> str:
    """/bills/<type>/<start>: the bills numbered in one range, lowest first, with the ranges either side."""
    kind, start = key.split("-")
    name, label, url = TYPE_NAME[kind], range_label(key), f"{site}{range_path(key)}"
    title = clip(f"{label}: Texas {name}", SHARE_TITLE_MAX)
    count = len(bills)
    noun = name if count != 1 else name[:-1]
    lead = f"{count} {noun} numbered {start} to {range_end(int(start))} in the 90th Texas Legislature."
    listed = ", ".join(bill_number(b["id"]) for b in bills[:6]) + (f" and {count - 6} more" if count > 6 else "")
    description = clip(f"{lead} {listed}.", SHARE_DESCRIPTION_MAX)
    items = "\n".join(
        f'<li><a href="{_a(f"{site}bill/{b["id"]}")}">{escape(bill_number(b["id"]))}</a>'
        + (f": {escape(clip(b.get('caption') or b.get('title') or '', MEMBER_CAPTION_MAX))}"
           if b.get("caption") or b.get("title") else "")
        + (f" Last action {escape(str(b['last_action_date'])[:10])}." if b.get("last_action_date") else "")
        + "</li>" for b in bills)
    body = [f"<h1>{escape(label)}</h1>", f"<p>{escape(lead)}</p>", f"<ul>\n{items}\n</ul>"]
    before, after = neighbors
    nav = [f'<a href="{_a(site + range_path(k))}">{escape(word)} {escape(range_label(k))}</a>'
           for word, k in (("Previous:", before), ("Next:", after)) if k]
    nav.append(f'<a href="{_a(f"{site}bills")}">All bills by number</a>')
    body.append(f"<p>{' · '.join(nav)}</p>")
    page = page_head.collection(name=title, url=url, description=description,
                                items=[f"{site}bill/{b['id']}" for b in bills])
    trail = page_head.breadcrumbs(site, [("Bills by number", f"{site}bills"), (label, url)])
    head = page_head.head_html(title=title, description=description, url=url, image=f"{site}{SITE_CARD}",
                               jsonld=(page, trail))
    content = (f'\n<article class="range-page static-page" aria-label="{_a(label)}">\n' + "\n".join(body)
               + "\n</article>\n")
    return _render(shell, head, content, f"range:{key}")


def write_range_pages(snapshot: dict, share_dir: Path, site: str = SITE, shell: str | None = None,
                      changed: list[str] | None = None) -> list[str]:
    """share_dir/bills.html and share_dir/bills/<type>/<start>.html; returns the sitemap paths written ("bills",
    "bills/hb/1000"). Without the shell, or with no bills (a broken snapshot), nothing is written or removed."""
    if shell is None:
        return []
    ranges = bill_ranges(snapshot)
    if not ranges:
        return []
    _write_page(share_dir / "bills.html", index_page(ranges, shell, site), "bills", changed)
    paths, keys, keep = ["bills"], list(ranges), set()
    for i, key in enumerate(keys):
        kind = key.split("-")[0]
        before = keys[i - 1] if i and keys[i - 1].split("-")[0] == kind else None
        after = keys[i + 1] if i + 1 < len(keys) and keys[i + 1].split("-")[0] == kind else None
        path = range_path(key)
        folder = share_dir / path.rsplit("/", 1)[0]
        folder.mkdir(parents=True, exist_ok=True)
        _write_page(share_dir / f"{path}.html", range_page(key, ranges[key], shell, site, (before, after)), path, changed)
        keep.add(path)
        paths.append(path)
    for kind, _name in BILL_TYPES:  # Ranges that emptied (a bill withdrawn from the snapshot) are removed.
        folder = share_dir / "bills" / kind.lower()
        if folder.is_dir():
            for page in folder.iterdir():
                rel = f"bills/{kind.lower()}/{page.stem}"
                if page.suffix == ".html" and RANGE_KEY.fullmatch(f"{kind}-{page.stem}") and rel not in keep:
                    page.unlink(missing_ok=True)
    return paths
