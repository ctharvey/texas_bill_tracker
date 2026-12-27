"""Issue guides (/guide/<slug>): each published guide's bills grouped by what they would do, inside the site shell.
The agent build draws each body with the app's own renderer (scripts/build_agent.mjs guidePages, from src/guides/)
into its page lists; src/features/guides/view.js draws the same page in the app."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
from xml.sax.saxutils import escape

import pages
import page_head
from atlas.feeds.site import BILL_ID, SHARE_DESCRIPTION_MAX, SHARE_TITLE_MAX, SITE, SITE_CARD, clip
from atlas.feeds.write import _write_page

SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,79}")


def guide_entries(data: dict | None) -> list[dict]:
    """The agent's guides; anything malformed is skipped, never used in a path."""
    guides = data.get("guides") if isinstance(data, dict) else None
    if not isinstance(guides, list):
        return []
    out = []
    for g in guides:
        if not isinstance(g, dict) or not SLUG.fullmatch(str(g.get("slug", ""))):
            continue
        topic, bills = g.get("topic"), g.get("bills")
        if (all(isinstance(g.get(k), str) and g[k].strip() for k in ("title", "summary", "html"))
                and isinstance(topic, dict) and SLUG.fullmatch(str(topic.get("slug", "")))
                and isinstance(topic.get("name"), str) and topic["name"].strip()
                and isinstance(bills, list) and bills and all(isinstance(b, str) and BILL_ID.fullmatch(b) for b in bills)):
            out.append(g)
    return out


def bill_guides(data: dict | None) -> dict[str, list[tuple[str, str]]]:
    """Bill id -> (guide slug, title) of each guide listing it, in the agent's order."""
    out: dict[str, list[tuple[str, str]]] = {}
    for g in guide_entries(data):
        for bill_id in g["bills"]:
            out.setdefault(bill_id, []).append((g["slug"], g["title"]))
    return out


def guide_page(entry: dict, shell: str, site: str = SITE) -> str:
    """One guide inside the site shell, with the app's heading and its prebuilt body in the heading and content slots."""
    title, description = clip(entry["title"], SHARE_TITLE_MAX), clip(entry["summary"], SHARE_DESCRIPTION_MAX)
    url = f"{site}guide/{entry['slug']}"
    page = page_head.collection(name=title, url=url, description=description,
                                items=[f"{site}bill/{b}" for b in entry["bills"]])
    trail = page_head.breadcrumbs(site, [(entry["topic"]["name"], f"{site}topic/{entry['topic']['slug']}"),
                                         (title, url)])
    head = page_head.head_html(title=title, description=description, url=url, image=f"{site}{SITE_CARD}",
                               jsonld=(page, trail))
    heading = f'<h1 id="page-title">{escape(entry["title"])}</h1><p id="page-subtitle">{escape(entry["summary"])}</p>'
    content = f"\n{entry['html']}\n"
    version = hashlib.sha256((head + heading + content).encode()).hexdigest()[:12]
    return pages.render_page(shell, head=f'{head}<meta name="page-version" content="{version}">', content=content,
                             view=f"guide:{entry['slug']}", heading=heading)


def write_guide_pages(data: dict | None, share_dir: Path, site: str = SITE, shell: str | None = None,
                      changed: list[str] | None = None) -> list[str]:
    """share_dir/guide/<slug>.html; returns the sitemap paths ("guide/<slug>"). Without the shell or an agent build
    that lists guides nothing is written or removed; a guide taken off the list loses its page."""
    if shell is None or not isinstance((data or {}).get("guides"), list):
        return []
    entries = guide_entries(data)
    folder = share_dir / "guide"
    folder.mkdir(parents=True, exist_ok=True)
    for g in entries:
        _write_page(folder / f"{g['slug']}.html", guide_page(g, shell, site), f"guide/{g['slug']}", changed)
    keep = {g["slug"] for g in entries}
    for path in folder.glob("*.html"):
        if SLUG.fullmatch(path.stem) and path.stem not in keep:
            path.unlink(missing_ok=True)
    return [f"guide/{g['slug']}" for g in entries]
