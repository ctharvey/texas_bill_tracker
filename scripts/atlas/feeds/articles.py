"""Article pages (#53): /articles and /articles/<slug>, so a crawler gets each article's own title and text instead of
the app's general page. The agent build draws the bodies with the app's own renderer (scripts/build_agent.mjs
articlePages, from src/articles/) into its page lists; src/features/articles/view.js draws the same pages in the app.
/articles also lists the weekly pages (atlas.feeds.weeks), which must be written first."""
from __future__ import annotations

from datetime import date
import hashlib
import json
from pathlib import Path
import re
from xml.sax.saxutils import escape

import pages
import page_head
from atlas.feeds.site import BILL_ID, SHARE_DESCRIPTION_MAX, SHARE_TITLE_MAX, SITE, SITE_CARD, bill_number, clip
from atlas.feeds.weeks import week_label, week_path
from atlas.feeds.write import _write_page

SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,79}")
AI_NOTE = ("This article was written by an AI model. It is not official and can contain mistakes, so check the bill’s "
           "own text before relying on it.")
# The app's own (src/core/routes.js), so the static head and the app's say the same.
LIST_DESCRIPTION = "Short, plain-language articles on Texas bills in the 90th Legislature, each linked to the bills it covers."


def _a(value: object) -> str:
    return escape(str(value), {'"': "&quot;"})


def _date_text(day: str) -> str:
    d = date.fromisoformat(day)
    return f"{d:%b} {d.day}, {d.year}"


def article_entries(data: dict | None) -> list[dict]:
    """The agent's articles, newest first; anything malformed is skipped, never used in a path."""
    out = []
    for a in (data or {}).get("articles") or []:
        if not isinstance(a, dict) or not SLUG.fullmatch(str(a.get("slug", ""))):
            continue
        try:
            date.fromisoformat(a["date"])
        except (KeyError, TypeError, ValueError):
            continue
        bills = a.get("bills")
        if (all(isinstance(a.get(k), str) and a[k].strip() for k in ("title", "summary", "html")) and isinstance(bills, list)
                and bills and all(isinstance(b, str) and BILL_ID.fullmatch(b) for b in bills)):
            out.append(a)
    return out


def _by_ai(a: dict) -> str:
    return "" if a.get("ai") is False else " · Written by AI"


def _bill_links(a: dict, site: str) -> str:
    return ", ".join(f'<a href="{_a(f"{site}bill/{b}")}">{escape(bill_number(b))}</a>' for b in a["bills"])


def _render(shell: str, head: str, content: str, view: str) -> str:
    version = hashlib.sha256((head + content).encode()).hexdigest()[:12]
    return pages.render_page(shell, head=f'{head}<meta name="page-version" content="{version}">', content=content, view=view)


def article_page(a: dict, shell: str, site: str = SITE) -> str:
    url, title = f"{site}articles/{a['slug']}", clip(a["title"], SHARE_TITLE_MAX)
    description = clip(a["summary"], SHARE_DESCRIPTION_MAX)
    body = [f"<h1>{escape(a['title'])}</h1>", f"<p><small>{_date_text(a['date'])} · About {_bill_links(a, site)}</small></p>"]
    if a.get("ai") is not False:  # As the app: marked as AI unless the entry says a person wrote it.
        body.append(f'<p class="article-ai"><span class="ai-badge">AI</span> {escape(AI_NOTE)}</p>')
    body += [f'<p class="article-summary">{escape(a["summary"])}</p>', f'<div class="article-body">{a["html"]}</div>',
             f'<p><a href="{_a(site)}articles">Every article</a></p>']
    head = page_head.head_html(title=title, description=description, url=url, image=f"{site}{SITE_CARD}", og_type="article",
                               jsonld=(page_head.article(headline=a["title"], url=url, description=description, date=a["date"],
                                                         site=site, about=[f"{site}bill/{b}" for b in a["bills"]]),
                                       page_head.breadcrumbs(site, [("Articles", f"{site}articles"), (title, url)])))
    content = f'\n<article class="article-page static-page" aria-label="{_a(a["title"])}">\n' + "\n".join(body) + "\n</article>\n"
    return _render(shell, head, content, f"article:{a['slug']}")


def _weeks(live_dir: Path) -> list:
    try:
        return json.loads((live_dir / "weeks" / "index.json").read_text("utf-8"))["weeks"]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def list_page(entries: list[dict], weeks: list, shell: str, site: str = SITE) -> str:
    url = f"{site}articles"
    body = ["<h1>Articles</h1>", f"<p>{escape(LIST_DESCRIPTION)}</p>"]
    if entries:
        body.append("<ul>\n" + "\n".join(
            f'<li><a href="{_a(url)}/{a["slug"]}">{escape(a["title"])}</a> <small>{_date_text(a["date"])} · '
            f'{_bill_links(a, site)}{_by_ai(a)}</small><br>{escape(a["summary"])}</li>'
            for a in entries) + "\n</ul>")
    if weeks:
        body += ["<h2>Week by week</h2>", "<p>Every bill filed and every bill that moved, one page for each week.</p>", "<ul>\n" + "\n".join(
            f'<li><a href="{_a(site + week_path(w))}">{escape(week_label(w, end))}</a> <small>{filed:,} filed'
            + (f" · {moved:,} moved forward" if moved else "") + "</small></li>" for w, end, filed, moved in weeks) + "\n</ul>"]
    items = [f"{url}/{a['slug']}" for a in entries] + [site + week_path(w[0]) for w in weeks]
    head = page_head.head_html(title="Articles", description=LIST_DESCRIPTION, url=url, image=f"{site}{SITE_CARD}",
                               jsonld=(page_head.collection(name="Articles", url=url, description=LIST_DESCRIPTION, items=items),
                                       page_head.breadcrumbs(site, [("Articles", url)])))
    content = '\n<article class="articles-page static-page" aria-label="Articles">\n' + "\n".join(body) + "\n</article>\n"
    return _render(shell, head, content, "page:articles")


def write_article_pages(data: dict | None, live_dir: Path, share_dir: Path, site: str = SITE, shell: str | None = None,
                        changed: list[str] | None = None) -> list[str]:
    """share_dir/articles.html and share_dir/articles/<slug>.html; returns the sitemap paths. Without the shell or an
    agent build that lists articles nothing is written or removed; an article taken off the list loses its page."""
    if shell is None or not isinstance((data or {}).get("articles"), list):
        return []
    entries = article_entries(data)
    _write_page(share_dir / "articles.html", list_page(entries, _weeks(live_dir), shell, site), "articles", changed)
    folder = share_dir / "articles"
    folder.mkdir(parents=True, exist_ok=True)
    for a in entries:
        _write_page(folder / f"{a['slug']}.html", article_page(a, shell, site), f"articles/{a['slug']}", changed)
    keep = {a["slug"] for a in entries}
    for path in folder.glob("*.html"):
        if SLUG.fullmatch(path.stem) and path.stem not in keep:
            path.unlink(missing_ok=True)
    return ["articles", *(f"articles/{a['slug']}" for a in entries)]
