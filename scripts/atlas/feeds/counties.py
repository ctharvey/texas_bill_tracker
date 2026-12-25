"""County pages (#63): /counties lists Texas's 254 counties, /county/<slug> shows one county's bills and legislators:
- bills that name the county, or a city in it (Luna's full-text review), or name it in the caption: the same matching
  as Near you (src/geo.js areaReasons);
- bills whose own population limits (new or changed in the bill, not quoted law) catch the county under the 2020
  census (live/brackets/index.json), when the limit names 40 or fewer counties;
- the House and Senate members whose districts cover it (data/geo/districts.json), linked to their member pages.
A county no bill names or reaches is written but marked noindex and left out of the sitemap, so there are no thin pages
in search. src/features/county/view.js draws the same page in the app; tests/fixtures/counties.json holds the slugs
both sides must produce."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from xml.sax.saxutils import escape

import pages
import page_head
from atlas.common import MEMBER_CODE
from atlas.paths import REPO_ROOT
from atlas.feeds.members import MEMBER_CAPTION_MAX, member_path
from atlas.feeds.site import BILL_ID, SHARE_DESCRIPTION_MAX, SHARE_TITLE_MAX, SITE, SITE_CARD, bill_number, clip
from atlas.feeds.write import _write_page

DISTRICTS_FORMAT = "texas-bill-districts-v1"
COUNTY_SLUG = re.compile(r"[a-z]+(?:-[a-z]+)*")
CAPTION_COUNTY = re.compile(r"\b([A-Z][A-Za-z]+(?:[ -][A-Z][A-Za-z]+)?) County\b")
BRACKET_STATUS = ("new", "changed")  # The bill's own limits; "existing" ones are quoted law, "removed" ones struck.
ROBOTS_THIN = "noindex, follow"


def default_tables(published: Path | None = None) -> Path:
    """data/geo/districts.json beside scripts/, else the copy the deployer publishes with every release. The server's
    data job unpacks only scripts/ and data/census, so without the second path no county page was ever written there."""
    own = REPO_ROOT / "data" / "geo" / "districts.json"
    return published if published and not own.is_file() and published.is_file() else own


def load_tables(path: Path | None) -> dict | None:
    """The district tables (scripts/district_tables.py output), or None when missing or not that format."""
    try:
        tables = json.loads(path.read_text("utf-8")) if path else None
    except (OSError, ValueError):
        return None
    if not isinstance(tables, dict) or tables.get("format") != DISTRICTS_FORMAT or not isinstance(tables.get("counties"), dict):
        return None
    return tables


def county_slug(name: str) -> str:
    """"Fort Bend" -> "fort-bend", "DeWitt" -> "dewitt"."""
    return re.sub(r"[^a-z]+", "-", str(name).lower()).strip("-")


def county_path(name: str) -> str:
    return f"county/{county_slug(name)}"


def _norm(text: object) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def named_counties(bill: dict, review: dict | None, tables: dict) -> dict[str, list[str]]:
    """County -> why the bill names it ("Names Harris County", "Names Pasadena"): review places and the caption."""
    counties = {_norm(c): c for c in tables.get("counties") or {}}
    places = {_norm(n): p.get("counties") or [] for n, p in (tables.get("places") or {}).items() if isinstance(p, dict)}
    names = {_norm(n): n for n in tables.get("places") or {}}
    found: dict[str, list[str]] = {}

    def add(county: str, text: str):
        if text not in found.setdefault(county, []):
            found[county].append(text)

    locations = review.get("locations") if isinstance(review, dict) else None
    for loc in locations if isinstance(locations, list) else []:
        if not isinstance(loc, dict) or loc.get("kind") != "named_place" or not isinstance(loc.get("name"), str):
            continue
        text = re.sub(r"^(?:the )?(?:city|town|village) of ", "", _norm(loc["name"]))
        county = re.fullmatch(r"(.*) county(?: texas)?", text)
        if county:
            if county[1] in counties:
                add(counties[county[1]], f"Names {counties[county[1]]} County")
            continue
        key = re.sub(r" texas$", "", text)
        for c in places.get(key, []):
            if c in tables["counties"]:
                add(c, f"Names {names[key]}")
    for match in CAPTION_COUNTY.finditer(str(bill.get("caption") or "")):
        if _norm(match[1]) in counties:
            add(counties[_norm(match[1])], f"Names {counties[_norm(match[1])]} County")
    return found


def bracket_counties(brackets: dict | None, census_names: dict[str, str]) -> dict[str, dict[str, str]]:
    """County name -> {bill id: the population test} for the bill's own county limits that list it (40 or fewer)."""
    out: dict[str, dict[str, str]] = {}
    bills = brackets.get("bills") if isinstance(brackets, dict) else None
    for bill_id, entry in (bills.items() if isinstance(bills, dict) else []):
        for c in entry.get("c") or [] if isinstance(entry, dict) else []:
            if (not isinstance(c, dict) or c.get("s") not in BRACKET_STATUS or c.get("k") != "county" or c.get("rel")
                    or c.get("census") or not isinstance(c.get("p"), list)):
                continue
            test = re.sub(r"^.*?\bpopulation (?:of |that is )?", "", str(c.get("t") or ""), flags=re.I).rstrip(",;:.")
            for geoid in c["p"]:
                name = census_names.get(geoid)
                if name:
                    out.setdefault(name, {}).setdefault(bill_id, test)
    return out


def census_county_names(brackets: dict | None) -> dict[str, str]:
    """Census geoid -> county name as the district tables spell it ("48201" -> "Harris"), from the bracket index."""
    places = brackets.get("places") if isinstance(brackets, dict) else None
    return {g: v[0][:-7] for g, v in (places.items() if isinstance(places, dict) else [])
            if isinstance(v, list) and v and isinstance(v[0], str) and v[0].endswith(" County")}


def county_members(name: str, tables: dict, roster: dict) -> list[tuple[dict, float]]:
    """(member, share of the county in the district) for the House then Senate members whose districts cover it."""
    entry = tables["counties"].get(name) or {}
    out = []
    for chamber in ("house", "senate"):
        shares = entry.get(chamber) if isinstance(entry.get(chamber), dict) else {}
        for district, share in sorted(shares.items(), key=lambda d: (-d[1], int(d[0]) if d[0].isdigit() else 0)):
            for m in roster.values():
                if (isinstance(m, dict) and m.get("chamber") == chamber and str(m.get("district")) == str(district)
                        and MEMBER_CODE.fullmatch(str(m.get("code", "")))):
                    out.append((m, share))
    return out


def county_data(snapshot: dict, reviews: dict, tables: dict, brackets: dict | None) -> dict[str, dict]:
    """County -> {"named": [(bill, reasons)], "brackets": [(bill, test)]}, newest action first, for every county."""
    bills = {b["id"]: b for b in snapshot.get("bills") or [] if isinstance(b, dict) and BILL_ID.fullmatch(str(b.get("id", "")))}
    data = {c: {"named": [], "brackets": []} for c in sorted(tables["counties"])}
    for bill_id, bill in bills.items():
        for county, reasons in named_counties(bill, reviews.get(bill_id), tables).items():
            data[county]["named"].append((bill, reasons))
    for county, hits in bracket_counties(brackets, census_county_names(brackets)).items():
        if county in data:
            data[county]["brackets"] = [(bills[b], t) for b, t in hits.items() if b in bills]
    newest = lambda row: (str(row[0].get("last_action_date") or "")[:10], row[0]["id"])
    for d in data.values():
        d["named"].sort(key=newest, reverse=True)
        d["brackets"].sort(key=newest, reverse=True)
    return data


def _a(value: object) -> str:
    return escape(str(value), {'"': "&quot;"})


def _render(shell: str, head: str, content: str, view: str) -> str:
    version = hashlib.sha256((head + content).encode()).hexdigest()[:12]
    return pages.render_page(shell, head=f'{head}<meta name="page-version" content="{version}">', content=content,
                             view=view)


def _bill_item(bill: dict, note: str, site: str) -> str:
    caption = clip(bill.get("caption") or bill.get("title") or "", MEMBER_CAPTION_MAX)
    return (f'<li><a href="{_a(f"{site}bill/{bill["id"]}")}">{escape(bill_number(bill["id"]))}</a>'
            + (f": {escape(caption)}" if caption else "") + (f" <small>{escape(note)}</small>" if note else "") + "</li>")


def _count(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def indexed(d: dict) -> bool:
    return bool(d["named"] or d["brackets"])


def county_page(name: str, d: dict, members: list[tuple[dict, float]], shell: str, site: str = SITE) -> str:
    """/county/<slug>: bills naming the county, bills its population catches, and its legislators."""
    label, url = f"{name} County", f"{site}{county_path(name)}"
    named, caught = d["named"], d["brackets"]
    title = clip(f"{label}, Texas: bills and legislators", SHARE_TITLE_MAX)
    lead = (f"{_count(len(named), 'bill')} in the 90th Texas Legislature {'names' if len(named) == 1 else 'name'} "
            f"{label} or a place in it, and {_count(len(caught), 'bill')} {'reaches' if len(caught) == 1 else 'reach'} it "
            "by population.")
    who = ", ".join(m.get("full_name") or m.get("display_name") or "" for m, _s in members[:4])
    description = clip(f"{lead} Its Texas House and Senate members: {who}." if who else lead, SHARE_DESCRIPTION_MAX)
    body = [f"<h1>{escape(label)}</h1>", f"<p>{escape(lead)}</p>"]
    if members:
        rows = []
        for m, share in members:
            role = "Rep." if m.get("chamber") == "house" else "Sen."
            part = "" if share >= 0.999 else f" (part: {round(share * 100)}% of the county)"
            rows.append(f'<li>{role} <a href="{_a(site + member_path(m))}">{escape(m.get("full_name") or m.get("display_name") or "")}</a>'
                        f", {'House' if m.get('chamber') == 'house' else 'Senate'} District {escape(str(m.get('district')))}"
                        f"{escape(part)}</li>")
        body += ["<h2>Legislators</h2>", "<ul>\n" + "\n".join(rows) + "\n</ul>"]
    body.append(f"<h2>Bills that name {escape(label)} ({len(named)})</h2>")
    body.append("<ul>\n" + "\n".join(_bill_item(b, "; ".join(r for r in reasons if r != f"Names {label}"), site)
                                     for b, reasons in named) + "\n</ul>" if named
                else f"<p>No bill names {escape(label)} or a city in it yet.</p>")
    body.append(f"<h2>Bills aimed at counties of its size ({len(caught)})</h2>")
    body.append("<p>Texas often aims a law at certain counties by population. These bills add or change a population "
                f"limit that {escape(label)} meets under the 2020 Census.</p>")
    body.append("<ul>\n" + "\n".join(_bill_item(b, f"Counties with a population {'' if test.lower().startswith('between') else 'of '}{test}", site)
                                     for b, test in caught) + "\n</ul>" if caught
                else "<p>None yet.</p>")
    body.append(f'<p><a href="{_a(site + "counties")}">All Texas counties</a> · '
                f'<a href="{_a(site + "near-you")}">Find your own legislators</a></p>')
    items = [f"{site}bill/{b['id']}" for b, _r in named] + [f"{site}bill/{b['id']}" for b, _t in caught]
    page = page_head.collection(name=title, url=url, description=description, items=list(dict.fromkeys(items)))
    trail = page_head.breadcrumbs(site, [("Counties", f"{site}counties"), (label, url)])
    head = page_head.head_html(title=title, description=description, url=url, image=f"{site}{SITE_CARD}",
                               jsonld=(page, trail), robots=None if indexed(d) else ROBOTS_THIN)
    content = (f'\n<article class="county-page static-page" aria-label="{_a(label)}">\n' + "\n".join(body)
               + "\n</article>\n")
    return _render(shell, head, content, f"county:{county_slug(name)}")


def index_page(data: dict[str, dict], shell: str, site: str = SITE) -> str:
    """/counties: every county, with how many bills name it or reach it by population."""
    url, title = f"{site}counties", "Texas counties: bills and legislators"
    lead = "Every Texas county, with the bills in the 90th Legislature that name it or reach it by population, and its legislators."
    rows = []
    for name, d in data.items():
        n = len({b["id"] for b, _r in d["named"]} | {b["id"] for b, _t in d["brackets"]})
        rows.append(f'<li><a href="{_a(site + county_path(name))}">{escape(name)} County</a>'
                    + (f" ({_count(n, 'bill')})" if n else "") + "</li>")
    body = ["<h1>Texas counties</h1>", f"<p>{escape(lead)}</p>", '<ul class="county-list">\n' + "\n".join(rows) + "\n</ul>"]
    page = page_head.collection(name=title, url=url, description=lead,
                                items=[site + county_path(n) for n, d in data.items() if indexed(d)])
    head = page_head.head_html(title=title, description=clip(lead, SHARE_DESCRIPTION_MAX), url=url,
                               image=f"{site}{SITE_CARD}",
                               jsonld=(page, page_head.breadcrumbs(site, [("Counties", url)])))
    content = '\n<article class="counties-page static-page" aria-label="Texas counties">\n' + "\n".join(body) + "\n</article>\n"
    return _render(shell, head, content, "page:counties")


def write_county_pages(snapshot: dict, reviews: dict, roster: dict, tables: dict | None, brackets: dict | None,
                       share_dir: Path, site: str = SITE, shell: str | None = None,
                       changed: list[str] | None = None) -> list[str]:
    """share_dir/counties.html and share_dir/county/<slug>.html for all 254 counties; returns the sitemap paths: the
    index and the counties a bill names or reaches. Without the shell, the district tables or any bills, nothing is
    written."""
    if shell is None or tables is None or not snapshot.get("bills"):
        return []
    data = county_data(snapshot, reviews, tables, brackets)
    _write_page(share_dir / "counties.html", index_page(data, shell, site), "counties", changed)
    (share_dir / "county").mkdir(parents=True, exist_ok=True)
    paths = ["counties"]
    for name, d in data.items():
        path = county_path(name)
        # A thin page is not submitted to IndexNow either.
        _write_page(share_dir / f"{path}.html", county_page(name, d, county_members(name, tables, roster), shell, site),
                    path, changed if indexed(d) else None)
        if indexed(d):
            paths.append(path)
    return paths
