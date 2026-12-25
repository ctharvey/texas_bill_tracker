"""Per-legislator RSS feeds and pages."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from xml.sax.saxutils import escape

import pages
import page_head
from atlas.common import MEMBER_CODE, roster_member
from atlas.feeds.site import (
    BILL_ID, SHARE_TITLE_MAX, SITE, SITE_CARD, bill_number, clip, describe, fit_list
)
from atlas.feeds.write import _write_page, write_if_changed
from atlas.feeds.rss import all_items, render_rss


# Same join as the site (taxonomy.attachMembers): authors and coauthors serve in the bill's chamber, sponsors and
# cosponsors in the other one, matched by the roster's "<chamber>|<display name>" key.
ROLES = (("authors", "Author", "origin"), ("coauthors", "Coauthor", "origin"),
         ("sponsors", "Sponsor", "other"), ("cosponsors", "Cosponsor", "other"))
MEMBER_FEED_ITEMS = 200


class Roster(dict):
    """Roster entries keyed by "<chamber>|<name>" (a plain dict to every caller), plus the file's `aliases`."""
    aliases: dict = {}


def load_roster(path: Path | None) -> Roster:
    """Roster entries keyed by "<chamber>|<name>"; a missing or malformed file means no member feeds, never an error.
    The roster's `aliases` ("house|Ochoa, Jr." -> "house|Ochoa") ride along as `.aliases`."""
    roster = Roster()
    if path is None:
        return roster
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return roster
    members = data.get("members") if isinstance(data, dict) else None
    if not isinstance(members, dict):
        return roster
    roster.update({k: v for k, v in members.items() if isinstance(v, dict)})
    aliases = data.get("aliases")
    roster.aliases = {k: v for k, v in aliases.items() if isinstance(v, str)} if isinstance(aliases, dict) else {}
    return roster


def names(value) -> list[str]:
    if isinstance(value, list):
        return [v for v in value if isinstance(v, str)]
    return [s.strip() for s in re.split(r"[;,]", value) if s.strip()] if isinstance(value, str) else []


def _bill_names(bill: dict, roster: dict):
    """(field, role, name, member or None) for each name on the bill; member only when the roster has it in the
    chamber that role serves in. The one join member feeds, member pages and bill-page links share."""
    origin = "house" if str(bill.get("id", "")).upper().startswith("H") else "senate"
    other = "senate" if origin == "house" else "house"
    for key, role, side in ROLES:
        chamber = origin if side == "origin" else other
        for name in names(bill.get(key)):
            member = roster_member(roster, getattr(roster, "aliases", None), chamber, name)
            code = member.get("code") if member else None
            yield key, role, name, (member if isinstance(code, str) and member.get("chamber") == chamber else None)


def member_roles(bill: dict, roster: dict) -> dict[str, str]:
    """Member code -> first role (author before coauthor before sponsor before cosponsor) on this bill."""
    found: dict[str, str] = {}
    for _key, role, _name, member in _bill_names(bill, roster):
        if member:
            found.setdefault(member["code"], role)
    return found


def bill_member_paths(bill: dict, roster: dict) -> dict[tuple[str, str], str]:
    """(field, name) -> member page path, for the names on the bill whose coded member has a page."""
    return {(key, name): member_path(member) for key, _role, name, member in _bill_names(bill, roster)
            if member and MEMBER_CODE.fullmatch(member["code"])}


def member_title(member: dict) -> str:
    return f"{'Rep.' if member.get('chamber') == 'house' else 'Sen.'} {member.get('full_name') or member.get('display_name')}"


def member_feed(member: dict, bills: list[tuple[dict, str]], site: str = SITE, reviews: dict | None = None) -> str:
    """Every action on the bills a legislator filed or signed onto, newest first, capped at MEMBER_FEED_ITEMS."""
    reviews = reviews or {}
    title = member_title(member)
    items = []
    for bill, role in bills:
        for item in all_items(bill, reviews.get(bill["id"])):
            items.append({**item, "caption": f"{title} · {role}. {item['caption']}"})
    items.sort(key=lambda i: i["date"] or "", reverse=True)
    return render_rss(f"{title} · Texas Bill Atlas", f"{site}{member_path(member)}",
                      f"Actions on bills {title} filed or signed onto in the 90th Legislature. "
                      "Unofficial; confirm on Texas Legislature Online.", items[:MEMBER_FEED_ITEMS], site)


def write_member_feeds(snapshot: dict, roster: dict, out_dir: Path, site: str = SITE,
                       reviews: dict | None = None) -> tuple[int, int]:
    """One feed per coded roster member (empty when they have no bills yet, so a feed link never breaks)."""
    by_code, bills = member_bills(snapshot, roster)
    if not by_code:
        return 0, 0
    out_dir.mkdir(parents=True, exist_ok=True)
    written = unchanged = 0
    for code, member in by_code.items():
        if write_if_changed(out_dir / f"{code}.xml", member_feed(member, bills[code], site, reviews)):
            written += 1
        else:
            unchanged += 1
    return written, unchanged


# Member pages (SEO chunk 5 phase 1): live/share/member/<code>.html, served at /member/<code>/<slug> inside the site
# shell, and taken over by the app's member view.
_MEMBER_PAGE_NAME = re.compile(r"A\d{3,5}\.html")
MEMBER_CAPTION_MAX = 160


def slugify(text: str) -> str:
    """As the app's slugify (src/core/routes.js): accents dropped, lower case, dashes, at most 60 characters."""
    import unicodedata
    folded = re.sub("[̀-ͯ]", "", unicodedata.normalize("NFKD", str(text or ""))).lower()
    return re.sub(r"[^a-z0-9]+", "-", folded).strip("-")[:60].rstrip("-")


def member_path(member: dict) -> str:
    """The member's address without the site: member/<code>/<slug>, or member/<code> when the name has no slug."""
    slug = slugify(member.get("full_name") or member.get("display_name") or "")
    return f"member/{member['code']}" + (f"/{slug}" if slug else "")


def _newest_action_first(bill: dict) -> tuple:
    """Newest last action first, then bill type and number (highest first), so the order never depends on input."""
    match = re.fullmatch(r"([A-Z]+)(\d+)", str(bill.get("id", "")))
    day = str(bill.get("last_action_date") or "")[:10]
    return (-int(day.replace("-", "")) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) else 0,
            match.group(1) if match else "", -int(match.group(2)) if match else 0)


def member_description(title: str, where: str, bills: list[dict]) -> str:
    """"Sen. Jane Doe, Texas Senate · District 5 · Republican. 3 bills in the 90th Legislature: SB 1, SB 2, SB 3." As
    many bill numbers as fit; with few bills, the first one's caption fills the room."""
    total = len(bills)
    if not total:
        return describe(f"{title}, {where}.", "No bills in the 90th Legislature yet.",
                        "Follow them to see each bill they file.")
    first = bills[0]
    caption = first.get("caption") or first.get("title") or ""
    if total == 1:  # The one bill, with as much of its caption as fits.
        return describe(f"{title}, {where}. 1 bill in the 90th Legislature, {bill_number(first['id'])}"
                        + (f": {caption}" if caption else "."))
    fill = f"{bill_number(first['id'])}: {caption}" if caption else ""
    return fit_list(lambda listed: describe(f"{title}, {where}.",
                                            f"{total} bill{'s' if total != 1 else ''} in the 90th Legislature: {listed}.",
                                            fill=fill),
                    [bill_number(b["id"]) for b in bills])


def member_page(member: dict, bills: list[tuple[dict, str]], shell: str, site: str = SITE) -> str:
    """One legislator's page inside the site shell: who they are, where the party comes from, and every bill they
    author, coauthor or sponsor in the snapshot, newest action first."""
    a = lambda value: escape(str(value), {'"': "&quot;"})
    code, title = member["code"], member_title(member)
    url = f"{site}{member_path(member)}"
    feed = f"{site}live/feeds/members/{code}.xml"
    house = member.get("chamber") == "house"
    chamber = "Texas House" if house else "Texas Senate"
    district = str(member.get("district") or "")
    party = str(member.get("party") or "")
    if party and member.get("party_basis") == "election":
        party += " (2026 ballot, unofficial)"
    where = " · ".join([chamber, f"District {district}" if district else "district not recorded yet"]
                       + ([party] if party else []))
    groups: dict[str, list[dict]] = {role: [] for _, role, _ in ROLES}
    for bill, role in bills:
        groups.setdefault(role, []).append(bill)
    for rows in groups.values():
        rows.sort(key=_newest_action_first)
    total = sum(len(rows) for rows in groups.values())
    ordered = [b for rows in groups.values() for b in rows]
    description = member_description(title, where, ordered)
    official = [u for u in ((member.get("links") or {}).get("tlo"), (member.get("links") or {}).get("lrl"))
                if isinstance(u, str) and u.startswith("https://")]
    profile = page_head.member_profile(
        name=str(member.get("full_name") or member.get("display_name")), url=url, house=house, district=district, same_as=official,
        party=str(member["party"]) if member.get("party") and member.get("party_basis") != "election" else None)
    trail = page_head.breadcrumbs(site, [(title, url)])
    head = page_head.head_html(
        title=clip(f"{title}, {chamber} District {district}" if district else f"{title}, {chamber}", SHARE_TITLE_MAX),
        description=description, url=url, image=f"{site}{SITE_CARD}",
        og_type="profile", jsonld=(profile, trail),
        links=(f'<link rel="alternate" type="application/rss+xml" title="{a(title)}" href="{a(feed)}">',))
    body = [f"<h1>{escape(title)}</h1>", f"<p>{escape(where)}</p>"]
    if member.get("party") and member.get("party_source"):
        body.append(f"<p>Party as recorded by {escape(str(member['party_source']))}.</p>")
    service = [s for s in member.get("service") or [] if isinstance(s, dict)]
    if service:
        stints = "\n".join(f"<li>{'House' if s.get('chamber') == 'house' else 'Senate'} District "
                           f"{escape(str(s.get('district') or '?'))}, {escape(str(s.get('years') or ''))}"
                           + (f" ({escape(re.sub(r'^(.+) - \1$', r'\1', str(s['legislatures'])))} Legislature)"
                              if s.get("legislatures") else "")
                           + "</li>" for s in service)
        body += ["<h2>Service</h2>", f"<ul>\n{stints}\n</ul>"]
    else:
        body.append("<p>Member-elect; no prior service on record.</p>")
    links = [f'<a href="{a(u)}" rel="noopener noreferrer">{label}</a>'
             for u, label in (((member.get("links") or {}).get("tlo"), "Texas Legislature Online"),
                              ((member.get("links") or {}).get("lrl"), "Legislative Reference Library"))
             if isinstance(u, str) and u.startswith("https://")]
    if re.fullmatch(r"[1-9][0-9]{0,2}", district) and int(district) <= (150 if house else 31):  # #39.
        links.insert(0, f'<a href="{a(f"{site}district/{member.get('chamber')}/{district}")}">{chamber} District {escape(district)}</a>')
    links.append(f'<a href="{a(feed)}">RSS feed of actions on their bills</a>')
    body.append(f"<p>{' · '.join(links)}</p>")
    body.append(f"<p>{'Representatives author and coauthor House bills and sponsor Senate bills that reach the House.' if house else 'Senators author and coauthor Senate bills and sponsor House bills that reach the Senate.'} "
                "Sponsors and cosponsors are listed once a bill crosses chambers, so early in the session most bills "
                "show authors only.</p>")
    for role, rows in groups.items():
        if not rows:
            continue
        items = "\n".join(
            f'<li><a href="{a(f"{site}bill/{b["id"]}")}">{escape(bill_number(b["id"]))}</a>'
            + (f": {escape(clip(b.get('caption') or b.get('title') or '', MEMBER_CAPTION_MAX))}"
               if b.get("caption") or b.get("title") else "")
            + (f" Last action {escape(str(b['last_action_date'])[:10])}." if b.get("last_action_date") else "")
            + "</li>" for b in rows)
        body += [f"<h2>{escape(role)} ({len(rows)})</h2>", f"<ul>\n{items}\n</ul>"]
    if not total:
        body.append("<p>No bills by this member in this snapshot yet.</p>")
    content = (f'\n<article class="member-page static-page" aria-label="{a(title)}">\n' + "\n".join(body)
               + "\n</article>\n")
    version = hashlib.sha256((head + content).encode()).hexdigest()[:12]
    return pages.render_page(shell, head=f'{head}<meta name="page-version" content="{version}">', content=content,
                             view=f"member:{code}")


def member_bills(snapshot: dict, roster: dict) -> tuple[dict[str, dict], dict[str, list]]:
    """Coded roster members by code, and each one's (bill, role) pairs: the join the member feeds use."""
    by_code = {m["code"]: m for m in roster.values() if MEMBER_CODE.fullmatch(str(m.get("code", "")))}
    bills: dict[str, list] = {code: [] for code in by_code}
    for bill in snapshot.get("bills") or []:
        if isinstance(bill, dict) and BILL_ID.fullmatch(str(bill.get("id", ""))):
            for code, role in member_roles(bill, roster).items():
                if code in bills:
                    bills[code].append((bill, role))
    return by_code, bills


def write_member_pages(snapshot: dict, roster: dict, out_dir: Path, site: str = SITE,
                       shell: str | None = None, changed: list[str] | None = None) -> tuple[int, int, int]:
    """One page per coded roster member, bills or not. Without the deployed shell nothing is written or removed: the
    gateway then serves the app, which draws the member itself. Pages for codes no longer in the roster are removed;
    an empty roster never empties the folder."""
    if shell is None:
        return 0, 0, 0
    by_code, bills = member_bills(snapshot, roster)
    if not by_code:
        return 0, 0, 0
    out_dir.mkdir(parents=True, exist_ok=True)
    written = unchanged = removed = 0
    for code, member in by_code.items():
        if _write_page(out_dir / f"{code}.html", member_page(member, bills[code], shell, site), member_path(member), changed):
            written += 1
        else:
            unchanged += 1
    for path in out_dir.iterdir():
        if _MEMBER_PAGE_NAME.fullmatch(path.name) and path.name[:-5] not in by_code:
            path.unlink(missing_ok=True)
            removed += 1
    return written, unchanged, removed
