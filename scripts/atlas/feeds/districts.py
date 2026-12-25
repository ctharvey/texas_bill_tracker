"""District pages (#39): /districts lists the 150 Texas House and 31 Texas Senate districts, and
/district/<chamber>/<n> (/district/house/6) shows one district for "who represents me" searches:
- its current member: party, service and a link to their member page;
- the counties the district covers (data/geo/districts.json), linked to their county pages, with the part of each
  county that lies in the district;
- the bills that member authors, coauthors or sponsors, newest action first (the same join as member pages).
A district with no coded member in the roster is written but marked noindex and left out of the sitemap.
src/features/district/view.js draws the same page in the app; src/core/districts.js names the addresses the same way."""
from __future__ import annotations

import hashlib
from pathlib import Path
from xml.sax.saxutils import escape

import pages
import page_head
from atlas.common import MEMBER_CODE
from atlas.feeds.counties import ROBOTS_THIN, county_path
from atlas.feeds.members import MEMBER_CAPTION_MAX, member_bills, member_path, member_title, _newest_action_first
from atlas.feeds.site import SHARE_DESCRIPTION_MAX, SHARE_TITLE_MAX, SITE, SITE_CARD, bill_number, clip
from atlas.feeds.write import _write_page

CHAMBERS = {"house": ("Texas House", 150), "senate": ("Texas Senate", 31)}
BILLS_SHOWN = 50  # The rest are on the member page.


def district_path(chamber: str, number: int | str) -> str:
    return f"district/{chamber}/{int(number)}"


def district_label(chamber: str, number: int | str) -> str:
    return f"{CHAMBERS[chamber][0]} District {int(number)}"


def _a(value: object) -> str:
    return escape(str(value), {'"': "&quot;"})


def _count(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _render(shell: str, head: str, content: str, view: str) -> str:
    version = hashlib.sha256((head + content).encode()).hexdigest()[:12]
    return pages.render_page(shell, head=f'{head}<meta name="page-version" content="{version}">', content=content,
                             view=view)


def district_members(roster: dict, chamber: str, number: int) -> list[dict]:
    """The coded roster members serving the district (normally one)."""
    return sorted((m for m in roster.values() if isinstance(m, dict) and m.get("chamber") == chamber
                   and str(m.get("district")) == str(number) and MEMBER_CODE.fullmatch(str(m.get("code", "")))),
                  key=lambda m: m["code"])


def district_counties(tables: dict | None, chamber: str, number: int) -> list[tuple[str, float]]:
    """(county, share of the county that lies in the district), whole counties first, then by name."""
    districts = (tables or {}).get("districts") or {}
    entry = (districts.get(chamber) or {}).get(str(number)) if isinstance(districts, dict) else None
    counties = entry.get("counties") if isinstance(entry, dict) else None
    if not isinstance(counties, dict):
        return []
    rows = [(name, float(share)) for name, share in counties.items() if isinstance(share, (int, float))]
    return sorted(rows, key=lambda r: (-r[1], r[0]))


def first_year(member: dict) -> int | None:
    """The earliest year of any service stint ("2019 - 2027" -> 2019), or None for a member-elect."""
    years = []
    for stint in member.get("service") or []:
        head = str(stint.get("years") or "").split("-")[0].strip() if isinstance(stint, dict) else ""
        if head.isdigit():
            years.append(int(head))
    return min(years) if years else None


def indexed(members: list[dict]) -> bool:
    return bool(members)


def _party(m: dict) -> str:
    party = str(m.get("party") or "")
    if party and m.get("party_basis") == "election":
        party += " (2026 ballot, unofficial)"
    return party


def district_page(chamber: str, number: int, members: list[dict], bills: dict[str, list], counties: list,
                  shell: str, site: str = SITE) -> str:
    """/district/<chamber>/<n>: who represents it, the counties it covers, and their bills."""
    label, url = district_label(chamber, number), f"{site}{district_path(chamber, number)}"
    title = clip(f"{label}: who represents it and their bills", SHARE_TITLE_MAX)
    who = ", ".join(member_title(m) + (f" ({_party(m)})" if _party(m) else "") for m in members)
    places = ", ".join(f"{n} County" for n, _s in counties[:4]) + (" and others" if len(counties) > 4 else "")
    lead = (f"{label} is represented by {who} in the 90th Legislature." if who
            else f"No member is listed for {label} yet.")
    description = clip(" ".join(x for x in (lead, f"It covers {places}." if places else "") if x), SHARE_DESCRIPTION_MAX)
    body = [f"<h1>{escape(label)}</h1>", f"<p>{escape(lead)}</p>"]
    for m in members:
        body.append(f'<h2>{escape(member_title(m))}</h2>')
        facts = [p for p in (_party(m),) if p]
        start = first_year(m)
        facts.append(f"In the Legislature since {start}" if start else "Member-elect")
        body.append(f"<p>{escape(' · '.join(facts))}. "
                    f'<a href="{_a(site + member_path(m))}">Their member page</a></p>')
    if counties:
        rows = [f'<li><a href="{_a(site + county_path(n))}">{escape(n)} County</a>'
                + ("" if share >= 0.999 else f" <small>(part: {round(share * 100)}% of the county)</small>") + "</li>"
                for n, share in counties]
        body += [f"<h2>Counties ({len(counties)})</h2>", "<ul>\n" + "\n".join(rows) + "\n</ul>"]
    items = []
    for m in members:
        rows = sorted(bills.get(m["code"], []), key=lambda r: _newest_action_first(r[0]))
        body.append(f"<h2>Bills by {escape(member_title(m))} ({len(rows)})</h2>")
        if not rows:
            body.append("<p>No bills by this member in this snapshot yet.</p>")
            continue
        body.append("<ul>\n" + "\n".join(
            f'<li><a href="{_a(f"{site}bill/{b["id"]}")}">{escape(bill_number(b["id"]))}</a>'
            + (f": {escape(clip(b.get('caption') or b.get('title') or '', MEMBER_CAPTION_MAX))}"
               if b.get("caption") or b.get("title") else "")
            + f" <small>{escape(role)}</small></li>" for b, role in rows[:BILLS_SHOWN]) + "\n</ul>")
        if len(rows) > BILLS_SHOWN:
            body.append(f'<p><a href="{_a(site + member_path(m))}">All {len(rows)} of their bills</a></p>')
        items += [f"{site}bill/{b['id']}" for b, _r in rows[:BILLS_SHOWN]]
    body.append(f'<p><a href="{_a(site + "districts")}">All Texas House and Senate districts</a> · '
                f'<a href="{_a(site + "near-you")}">Find your own district</a></p>')
    page = page_head.collection(name=title, url=url, description=description, items=list(dict.fromkeys(items)))
    trail = page_head.breadcrumbs(site, [("Districts", f"{site}districts"), (label, url)])
    head = page_head.head_html(title=title, description=description, url=url, image=f"{site}{SITE_CARD}",
                               jsonld=(page, trail), robots=None if indexed(members) else ROBOTS_THIN)
    content = (f'\n<article class="district-page static-page" aria-label="{_a(label)}">\n' + "\n".join(body)
               + "\n</article>\n")
    return _render(shell, head, content, f"district:{chamber}-{int(number)}")


def index_page(roster: dict, shell: str, site: str = SITE) -> str:
    """/districts: every House and Senate district with its member."""
    url, title = f"{site}districts", "Texas House and Senate districts: who represents each"
    lead = "Every Texas House and Senate district, who represents it in the 90th Legislature, and the bills they filed."
    body = ["<h1>Texas legislative districts</h1>", f"<p>{escape(lead)}</p>"]
    listed = []
    for chamber, (name, count) in CHAMBERS.items():
        rows = []
        for n in range(1, count + 1):
            members = district_members(roster, chamber, n)
            who = ", ".join(m.get("full_name") or m.get("display_name") or "" for m in members)
            rows.append(f'<li><a href="{_a(site + district_path(chamber, n))}">District {n}</a>'
                        + (f": {escape(who)}" if who else "") + "</li>")
            if indexed(members):
                listed.append(site + district_path(chamber, n))
        body += [f"<h2>{escape(name)} ({count})</h2>", '<ul class="district-list">\n' + "\n".join(rows) + "\n</ul>"]
    page = page_head.collection(name=title, url=url, description=lead, items=listed)
    head = page_head.head_html(title=title, description=clip(lead, SHARE_DESCRIPTION_MAX), url=url,
                               image=f"{site}{SITE_CARD}",
                               jsonld=(page, page_head.breadcrumbs(site, [("Districts", url)])))
    content = ('\n<article class="districts-page static-page" aria-label="Texas legislative districts">\n'
               + "\n".join(body) + "\n</article>\n")
    return _render(shell, head, content, "page:districts")


def write_district_pages(snapshot: dict, roster: dict, tables: dict | None, share_dir: Path, site: str = SITE,
                         shell: str | None = None, changed: list[str] | None = None) -> list[str]:
    """share_dir/districts.html and share_dir/district/<chamber>/<n>.html for all 181 districts; returns the sitemap
    paths: the index and the districts with a member. Without the shell or a roster, nothing is written."""
    by_code, bills = member_bills(snapshot, roster)
    if shell is None or not by_code:
        return []
    _write_page(share_dir / "districts.html", index_page(roster, shell, site), "districts", changed)
    paths = ["districts"]
    for chamber, (_name, count) in CHAMBERS.items():
        (share_dir / "district" / chamber).mkdir(parents=True, exist_ok=True)
        for n in range(1, count + 1):
            members, path = district_members(roster, chamber, n), district_path(chamber, n)
            html = district_page(chamber, n, members, bills, district_counties(tables, chamber, n), shell, site)
            # A district with no member is not submitted to IndexNow either.
            _write_page(share_dir / f"{path}.html", html, path, changed if indexed(members) else None)
            if indexed(members):
                paths.append(path)
    return paths
