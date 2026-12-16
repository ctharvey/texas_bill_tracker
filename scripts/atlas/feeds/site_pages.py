"""Topic and agency group pages, about pages and view pages for crawlers."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from xml.sax.saxutils import escape

import pages
import page_head
from atlas.feeds.site import (
    BILL_ID, DESCRIPTION_MAX, SHARE_TITLE_MAX, SITE, SITE_CARD, bill_number, clip, describe, fit_list
)
from atlas.feeds.write import _write_page
from atlas.feeds.members import MEMBER_CAPTION_MAX


# Topic and agency pages (SEO chunk 5 phase 2): live/share/topic/<slug>.html and live/share/agency/<id>.html, served at
# /topic/<slug> and /agency/<id> inside the site shell. Which bills belong where comes from the agent build
# (live/agent/data/pages.json, scripts/build_agent.mjs sitePages): the app's taxonomy and Luna tags run only in Node.
SITE_PAGES_FORMAT = "texas-bill-atlas-site-pages-v1"
TOPIC_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,79}")
AGENCY_ID = re.compile(r"(?!null$)[a-z0-9][a-z0-9-]{0,40}")  # "null" is a missing id, never an agency.
GROUP_PAGE_BILLS = 100
_GROUP_SOURCE = ("Topics and agencies come from Luna, the AI model that reads each bill's full text, where it has "
                 "reviewed the bill, and from rules matching the bill's caption otherwise. They can be wrong.")


def load_site_pages(path: Path | None) -> dict | None:
    """The agent build's topic and agency lists, or None when the file is missing, unreadable or not that format."""
    if path is None:
        return None
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("format") != SITE_PAGES_FORMAT:
        return None
    return data


def _group_entries(data: dict | None, kind: str) -> list[tuple[str, str, list[str]]]:
    """(key, name, bill ids) for each valid topic or agency entry; anything malformed is skipped, never used in a path."""
    pattern, field = (TOPIC_SLUG, "slug") if kind == "topic" else (AGENCY_ID, "id")
    out = []
    for entry in (data or {}).get("topics" if kind == "topic" else "agencies") or []:
        if not isinstance(entry, dict):
            continue
        key, name, bills = entry.get(field), entry.get("name"), entry.get("bills")
        if isinstance(key, str) and pattern.fullmatch(key) and isinstance(name, str) and name.strip() and isinstance(bills, list):
            out.append((key, name.strip(), [b for b in bills if isinstance(b, str) and BILL_ID.fullmatch(b)]))
    return out


def bill_groups(data: dict | None) -> dict[str, list[tuple[str, str, str]]]:
    """Bill id -> (kind, key, name) of each topic and agency page listing it, topics first, in the agent's order."""
    out: dict[str, list[tuple[str, str, str]]] = {}
    for kind in ("topic", "agency"):
        for key, name, bill_ids in _group_entries(data, kind):
            for bill_id in bill_ids:
                out.setdefault(bill_id, []).append((kind, key, name))
    return out


def group_page(kind: str, key: str, name: str, bill_ids: list[str], by_id: dict[str, dict], shell: str,
               site: str = SITE) -> str:
    """One topic's or agency's page inside the site shell: the bills in it, newest action first (the agent's order),
    the 100 most recent listed and the rest one link away in the explorer."""
    from urllib.parse import quote
    a = lambda value: escape(str(value), {'"': "&quot;"})
    bills = [by_id[b] for b in bill_ids if b in by_id]
    total = len(bills)
    url = f"{site}{kind}/{key}"
    explorer = f"{site}explorer?{kind}={quote(key if kind == 'agency' else name, safe='')}"
    if kind == "topic":
        title = f"{name}: Texas bills"
        lead = (f"{total} bill{'s' if total != 1 else ''} in the 90th Texas Legislature about {name.lower()}." if total
                else f"No bills about {name.lower()} in the 90th Texas Legislature yet.")
    else:
        title = clip(f"{name}: Texas bills that could affect it", SHARE_TITLE_MAX)
        lead = (f"{total} bill{'s' if total != 1 else ''} in the 90th Texas Legislature could affect the {name}." if total
                else f"No bills in the 90th Texas Legislature are linked to the {name} yet.")
    if total:
        # As many bill numbers as fit; with few bills, the newest one's caption fills the room.
        caption = bills[0].get("caption") or bills[0].get("title") or ""
        fill = f"{bill_number(bills[0]['id'])}: {caption}" if caption else ""
        description = (describe(f"{lead} {fill or bill_number(bills[0]['id']) + '.'}") if total == 1 else
                       fit_list(lambda listed: describe(lead, f"{listed}.", fill=fill),
                                [bill_number(b["id"]) for b in bills]))
    else:
        description = describe(lead)
    shown = bills[:GROUP_PAGE_BILLS]
    about = {"@type": "GovernmentOrganization", "name": name} if kind == "agency" else None
    page = page_head.collection(name=title, url=url, description=description, about=about,
                                items=[f"{site}bill/{b['id']}" for b in shown])
    trail = page_head.breadcrumbs(site, ([("Agencies", f"{site}agencies")] if kind == "agency" else []) + [(name, url)])
    head = page_head.head_html(title=title, description=description, url=url, image=f"{site}{SITE_CARD}",
                               jsonld=(page, trail))
    body = [f"<h1>{escape(name)}</h1>", f"<p>{escape(lead)}</p>"]
    if kind == "agency":
        body.append("<p>These are possible effects, not confirmed legal obligations.</p>")
    body.append(f"<p>{escape(_GROUP_SOURCE)}</p>")
    if bills:
        items = "\n".join(
            f'<li><a href="{a(f"{site}bill/{b["id"]}")}">{escape(bill_number(b["id"]))}</a>'
            + (f": {escape(clip(b.get('caption') or b.get('title') or '', MEMBER_CAPTION_MAX))}"
               if b.get("caption") or b.get("title") else "")
            + (f" Last action {escape(str(b['last_action_date'])[:10])}." if b.get("last_action_date") else "")
            + "</li>" for b in shown)
        heading = f"The {len(shown)} most recent of {total}" if total > len(shown) else "Bills, newest action first"
        body += [f"<h2>{escape(heading)}</h2>", f"<ul>\n{items}\n</ul>"]
    body.append(f'<p><a href="{a(explorer)}">{"All of them" if total else "Search"} in the Bill explorer</a></p>')
    content = (f'\n<article class="{kind}-page static-page" aria-label="{a(name)}">\n' + "\n".join(body)
               + "\n</article>\n")
    version = hashlib.sha256((head + content).encode()).hexdigest()[:12]
    return pages.render_page(shell, head=f'{head}<meta name="page-version" content="{version}">', content=content,
                             view=f"{kind}:{key}")


def write_group_pages(data: dict | None, snapshot: dict, share_dir: Path, site: str = SITE,
                      shell: str | None = None, changed: list[str] | None = None) -> list[str]:
    """Topic and agency pages under share_dir/topic and share_dir/agency; returns the paths written ("topic/<slug>",
    "agency/<id>") for the sitemap. Without the shell or the agent's lists nothing is written or removed, and a kind
    with no entries never empties its folder."""
    if shell is None or data is None:
        return []
    by_id = {b["id"]: b for b in snapshot.get("bills") or [] if isinstance(b, dict) and BILL_ID.fullmatch(str(b.get("id", "")))}
    paths = []
    for kind in ("topic", "agency"):
        entries = _group_entries(data, kind)
        if not entries:
            continue
        folder = share_dir / kind
        folder.mkdir(parents=True, exist_ok=True)
        keep = set()
        for key, name, bill_ids in entries:
            keep.add(f"{key}.html")
            _write_page(folder / f"{key}.html", group_page(kind, key, name, bill_ids, by_id, shell, site),
                        f"{kind}/{key}", changed)
            paths.append(f"{kind}/{key}")
        pattern = TOPIC_SLUG if kind == "topic" else AGENCY_ID
        for path in folder.iterdir():
            if path.suffix == ".html" and pattern.fullmatch(path.stem) and path.name not in keep:
                path.unlink(missing_ok=True)
    return paths


# About pages (SEO chunk 5 phase 3): live/share/about/<view>.html, served at /about/<view>. The HTML is the app's own
# view as the agent build drew it (scripts/build_agent.mjs aboutPages), so the static page and the app say the same.
ABOUT_VIEWS = ("method", "saving", "data")


def about_page(entry: dict, shell: str, site: str = SITE) -> str:
    """One about page inside the site shell, with the app's heading in the heading slot."""
    view, (title, subtitle) = entry["view"], entry["heading"]
    url, description = f"{site}about/{view}", clip(entry.get("description") or subtitle, DESCRIPTION_MAX)
    name = title.rstrip(".")
    head = page_head.head_html(title=name, description=description, url=url, image=f"{site}{SITE_CARD}",
                               jsonld=(page_head.breadcrumbs(site, [(name, url)]),))
    heading = f'<h1 id="page-title">{escape(title)}</h1><p id="page-subtitle">{escape(subtitle)}</p>'
    content = f"\n{entry['html']}\n"
    version = hashlib.sha256((head + heading + content).encode()).hexdigest()[:12]
    return pages.render_page(shell, head=f'{head}<meta name="page-version" content="{version}">', content=content,
                             view=f"about:{view}", heading=heading)


def _about_entries(data: dict | None) -> list[dict]:
    out = []
    for entry in (data or {}).get("about") or []:
        if not isinstance(entry, dict) or entry.get("view") not in ABOUT_VIEWS or entry.get("path") != f"/about/{entry['view']}":
            continue
        heading = entry.get("heading")
        if (isinstance(entry.get("html"), str) and entry["html"].strip() and isinstance(heading, list) and len(heading) == 2
                and all(isinstance(h, str) and h for h in heading)):
            out.append(entry)
    return out


def write_about_pages(data: dict | None, share_dir: Path, site: str = SITE, shell: str | None = None,
                      changed: list[str] | None = None) -> list[str]:
    """The about pages the agent drew; returns their paths ("about/method") for the sitemap. Without the shell or the
    agent's file nothing is written or removed; a view the agent no longer draws is removed."""
    entries = _about_entries(data)
    if shell is None or not entries:
        return []
    folder = share_dir / "about"
    folder.mkdir(parents=True, exist_ok=True)
    for entry in entries:
        _write_page(folder / f"{entry['view']}.html", about_page(entry, shell, site), f"about/{entry['view']}", changed)
    keep = {f"{e['view']}.html" for e in entries}
    for path in folder.iterdir():
        if path.suffix == ".html" and path.stem in ABOUT_VIEWS and path.name not in keep:
            path.unlink(missing_ok=True)
    return [f"about/{e['view']}" for e in entries]


# Home and Today (SEO chunk 5 phase 4): live/share/home.html (served at /) and live/share/today.html (/today), the app's
# own views as the agent build drew them at the snapshot's time (scripts/build_agent.mjs viewPages).
VIEW_PAGES = {"home": "/", "today": "/today"}


def view_page(entry: dict, shell: str, site: str = SITE) -> str:
    """Home keeps the shell's own head (index.html's title, canonical and cards); Today gets its own."""
    view, (title, subtitle) = entry["view"], entry["heading"]
    if view == "home":  # index.html's own head, plus the site's WebSite and its search.
        head = pages.slot_text(shell, "head").rstrip("\n") + "\n" + page_head.jsonld_script(page_head.website(site)) + "\n"
    else:
        url, name = f"{site}today", title.rstrip(".")
        description = clip(entry.get("description") or subtitle, DESCRIPTION_MAX)
        head = page_head.head_html(title=name, description=description, url=url, image=f"{site}{SITE_CARD}",
                                   jsonld=(page_head.breadcrumbs(site, [(name, url)]),))
    heading = f'<h1 id="page-title">{escape(title)}</h1><p id="page-subtitle">{escape(subtitle)}</p>'
    content = f"\n{entry['html']}\n"
    version = hashlib.sha256((head + heading + content).encode()).hexdigest()[:12]
    return pages.render_page(shell, head=f'{head}<meta name="page-version" content="{version}">', content=content,
                             view=f"page:{view}", heading=heading)


def write_view_pages(data: dict | None, share_dir: Path, site: str = SITE, shell: str | None = None,
                     changed: list[str] | None = None) -> list[str]:
    """share_dir/home.html and share_dir/today.html; returns the sitemap paths of those written ("today"; home is
    always listed). Without the shell or the agent's file nothing is written; an old page is never removed, since the
    gateway serves the app in its place only when the file is missing."""
    if shell is None:
        return []
    written = []
    for entry in (data or {}).get("views") or []:
        if not isinstance(entry, dict) or VIEW_PAGES.get(entry.get("view")) != entry.get("path"):
            continue
        heading = entry.get("heading")
        if not (isinstance(entry.get("html"), str) and entry["html"].strip() and isinstance(heading, list)
                and len(heading) == 2 and all(isinstance(h, str) and h for h in heading)):
            continue
        _write_page(share_dir / f"{entry['view']}.html", view_page(entry, shell, site),
                    "" if entry["view"] == "home" else entry["view"], changed)
        if entry["view"] != "home":
            written.append(entry["view"])
    return written
