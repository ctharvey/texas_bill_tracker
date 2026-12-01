"""Build one RSS feed per bill, and one per legislator, from the live snapshot, so people can follow bills and
legislators without an account. Also builds the statute index (live/statutes) from the bill text.

Stateless: item identity comes from (bill, date, action text), so readers see only new actions. A feed file
is rewritten only when its content changes. Standard library only (the data unit extracts it via git show).
"""
from __future__ import annotations

import argparse
from collections import Counter
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from xml.sax.saxutils import escape

import pages
import page_head
from atlas.common import MEMBER_CODE
from atlas.feeds.site import (
    BILL_ID, SHARE_DESCRIPTION_MAX, SHARE_TITLE_MAX, SITE, SITE_CARD, THEME_COLOR, _CRAWLER_JS, bill_number, clip
)  # noqa: F401
from atlas.feeds.write import _PAGE_VERSION, _page_version, _write_page, write_if_changed  # noqa: F401
from atlas.feeds.rss import (
    all_items, bill_feed, bill_items, load_reviews, render_rss, review_items, rfc822, write_feeds
)  # noqa: F401
from atlas.feeds.statutes.parse import (
    CHAPTER_KEY, CHAPTER_KIND, CHAPTER_RANK, CN_ARTICLE, CN_NUMBER, CN_SECTION, CODE_ABBR, CODE_NAME, KIND_LETTER,
    LAW_NAME, SECTION_NUM, STATUTE_FORMAT, STATUTE_KEY, STATUTE_SECTION_FORMAT, _CHAPTER_LIST, _CHAPTER_NUM,
    _CHAPTER_PREFIX, _CN_HEADER, _CN_PATH, _CN_TOKEN, _CN_UNIT, _CODE_RE, _HEADER, _HEADING_LINE, _LIST,
    _ONLY_HEADING, _OTHER_CODE_AFTER, _OTHER_LAW, _PART_AFTER, _PART_BEFORE, _REPEALER, _ROMAN, _SESSION_LAW_AFTER,
    _SUBSECTION, _TAGS, _VERB, _bill_order, _chapter_refs, _cn_clause, _latest_text, _law_chapter_title, _numbers,
    _open_law, _repealed_items, _roman, _split_body, _subsections, bill_chapters, bill_statutes, chapter_name,
    chapter_title, law_path, official_law_url, parse_clause, plain_text, section_heading, section_headings
)  # noqa: F401
from atlas.feeds.statutes.index import (
    FIRST_SEEN_FILE, FIRST_SEEN_FORMAT, _DAY, _index_has_sections, _us_central_dst, _valid_pairs, build_statutes,
    chapter_groups, chapter_of, chicago_today, load_first_seen, merge_first_seen, project_first_seen, write_statutes
)  # noqa: F401
from atlas.feeds.members import (
    MEMBER_CAPTION_MAX, MEMBER_FEED_ITEMS, ROLES, _MEMBER_PAGE_NAME, _bill_names, _newest_action_first,
    bill_member_paths, load_roster, member_bills, member_feed, member_page, member_path, member_roles, member_title,
    names, slugify, write_member_feeds, write_member_pages
)  # noqa: F401
from atlas.feeds.site_pages import (
    ABOUT_VIEWS, AGENCY_ID, GROUP_PAGE_BILLS, SITE_PAGES_FORMAT, TOPIC_SLUG, VIEW_PAGES, _GROUP_SOURCE,
    _about_entries, _group_entries, about_page, bill_groups, group_page, load_site_pages, view_page,
    write_about_pages, write_group_pages, write_view_pages
)  # noqa: F401
from atlas.feeds.share import (
    AGENT_SITE, ART_FORMAT, ART_MAX_BYTES, BILL_LAWS_MAX, DAY_RE, INDEXNOW_ENDPOINT, INDEXNOW_KEY, INDEXNOW_MAX_URLS,
    LEGISLATION_TYPES, LIVE_SNAPSHOT, OG_ART_ALT, OG_ART_DIR, OG_CARDS_FORMAT, OG_RENDERED_FORMAT, OG_REVISION,
    OG_SESSION, SHARE_TEXT_MAX, _SHARE_NAME, _indexnow_rank, _long_date, _names, art_version, card_model,
    card_version, indexnow_payload, legislation_jsonld, load_art_alt, load_headlines, load_rendered, share_body,
    share_page, share_text_html, subject_labels, submit_indexnow, write_bill_art, write_og_cards, write_share_pages
)  # noqa: F401
from atlas.feeds.law.pages import (
    LAW_KIND_WORDS, LAW_LIMITS, LAW_TEXT_MAX, _LAW_FEED_NAME, _LAW_PAGE_NAME, _code_trail, _current_law, _law_rss,
    _law_shell_page, _law_standalone_head, law_feed, law_label, law_page, write_law_feeds, write_law_pages
)  # noqa: F401
from atlas.feeds.law.chapters import (
    _CN_LOCAL, _LAW_CHAPTER_FEED_NAME, _LAW_CHAPTER_PAGE_NAME, _SECTION_NUMBER, _SMALL_WORDS, _chapter_heading,
    _natural, _section_name, _section_short, bill_law_links, chapter_feed, chapter_label, law_chapter_page,
    title_case, write_law_chapter_feeds, write_law_chapter_pages
)  # noqa: F401


# Sitemaps: live/sitemap.xml is an index of live/sitemaps/<name>.xml (SEO chunk 7). Every lastmod comes from data.
SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"
SITEMAP_NAMES = ("bills", "laws", "members", "groups", "pages")
SITEMAP_MAX_URLS = 50000


def _day(value) -> str | None:
    """The YYYY-MM-DD start of a date or timestamp, or None."""
    day = str(value or "")[:10]
    return day if _DAY.fullmatch(day) else None


def _newest(days) -> str | None:
    return max((d for d in map(_day, days) if d), default=None)


def bill_lastmod(bill: dict, review: dict | None = None) -> str | None:
    """Newest of the last action and the Luna review's reviewed_at."""
    return _newest([bill.get("last_action_date"), review.get("reviewed_at") if isinstance(review, dict) else None])


def law_copied_days(law_dir: Path | None) -> dict[str, str]:
    """Code -> day of the law copy's copied_at (law/index.json, codes[CODE].copied_at); {} when absent or malformed."""
    if law_dir is None:
        return {}
    try:
        codes = json.loads((law_dir / "index.json").read_text("utf-8")).get("codes")
    except (OSError, ValueError, AttributeError):
        return {}
    return {c: d for c, e in (codes.items() if isinstance(codes, dict) else [])
            if isinstance(e, dict) and (d := _day(e.get("copied_at")))}


def section_lastmod(entry: dict, code: str, copied: dict[str, str]) -> str | None:
    """Newest first-seen day on a statute index section, or the code's copy day."""
    since = entry.get("f") if isinstance(entry, dict) and isinstance(entry.get("f"), dict) else {}
    return _newest(list(since.values()) + [copied.get(code)])


def chapter_lastmod(g: dict, code: str, copied: dict[str, str]) -> str | None:
    """Newest of a chapter's own first-seen days, its sections' days and the code's copy day."""
    days = list(g["since"].values()) + [copied.get(code)]
    for _pairs, since, _h in g["sections"].values():
        days += list(since.values())
    return _newest(days)


def sitemap_entries(snapshot: dict, site: str = SITE, law_keys=(), members=(), paths=(), reviews: dict | None = None,
                    index: dict | None = None, copied: dict[str, str] | None = None, roster: dict | None = None,
                    pages_data: dict | None = None) -> dict[str, list[tuple[str, str | None]]]:
    """Child name -> sorted (loc, lastmod) rows. Bills: valid ids; laws: sections in law_keys, the chapter pages
    write_law_chapter_pages writes and the law/ paths (code pages); members: the coded ones given; groups: topic/ and
    agency/ paths; pages: home and the other paths (today, about/*)."""
    reviews, copied, index = reviews or {}, copied or {}, index if isinstance(index, dict) else {}
    marks: dict[str, str | None] = {}
    for bill in snapshot.get("bills") or []:
        if isinstance(bill, dict) and BILL_ID.fullmatch(str(bill.get("id", ""))):
            marks[bill["id"]] = bill_lastmod(bill, reviews.get(bill["id"]))
    rows: dict[str, list] = {name: [] for name in SITEMAP_NAMES}
    rows["bills"] = [(f"{site}bill/{b}", d) for b, d in marks.items()]
    sections = index.get("sections") if isinstance(index.get("sections"), dict) else {}
    for key in (k for k in law_keys if STATUTE_KEY.fullmatch(k) and k[:2] in LAW_NAME):
        code, number = key.split(" ")
        rows["laws"].append((site + law_path(code, number), section_lastmod(sections.get(key), code, copied)))
    for key, g in chapter_groups(index).items():
        code, chapter = key.split(" ")
        rows["laws"].append((f"{site}law/{code}/{chapter}", chapter_lastmod(g, code, copied)))
    coded = [m for m in members if MEMBER_CODE.fullmatch(str(m.get("code", "")))]
    _by_code, joined = member_bills(snapshot, roster or {}) if roster else ({}, {})
    for member in coded:
        rows["members"].append((site + member_path(member), _newest(marks.get(b["id"]) for b, _r in joined.get(member["code"], []))))
    grouped = {}
    for kind in ("topic", "agency"):
        for key, _name, bill_ids in _group_entries(pages_data, kind):
            grouped[f"{kind}/{key}"] = _newest(marks.get(b) for b in bill_ids)
    newest = _newest(marks.values())
    by_code: dict[str, list] = {}
    for key, g in chapter_groups(index).items():
        by_code.setdefault(key[:2], []).append(chapter_lastmod(g, key[:2], copied))
    for path in paths:
        if path == "law" or path.startswith("law/"):
            code = path[4:]  # "" for /law itself, which takes every code's days.
            days = ([*by_code.get(code, []), copied.get(code)] if code
                    else [d for v in by_code.values() for d in v] + list(copied.values()))
            rows["laws"].append((site + path, _newest(days)))
        elif path in grouped or path.split("/")[0] in ("topic", "agency"):
            rows["groups"].append((site + path, grouped.get(path)))
        else:
            rows["pages"].append((site + path, newest if path == "today" else None))
    rows["pages"].append((site, newest))
    return {name: sorted(r) for name, r in rows.items()}


def render_urlset(rows: list[tuple[str, str | None]]) -> str:
    if len(rows) > SITEMAP_MAX_URLS:
        raise ValueError(f"sitemap has {len(rows)} URLs; the limit is {SITEMAP_MAX_URLS}")
    body = "\n".join(f"  <url><loc>{escape(loc)}</loc>{f'<lastmod>{d}</lastmod>' if d else ''}</url>" for loc, d in rows)
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="{SITEMAP_NS}">\n{body}\n</urlset>\n'


def render_sitemap_index(children: list[tuple[str, str | None]]) -> str:
    body = "\n".join(f"  <sitemap><loc>{escape(loc)}</loc>{f'<lastmod>{d}</lastmod>' if d else ''}</sitemap>"
                     for loc, d in children)
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<sitemapindex xmlns="{SITEMAP_NS}">\n{body}\n</sitemapindex>\n'


def write_sitemaps(path: Path, snapshot: dict, site: str = SITE, law_keys=(), members=(), paths=(),
                   reviews: dict | None = None, index: dict | None = None, law_dir: Path | None = None,
                   roster: dict | None = None, pages_data: dict | None = None) -> None:
    """The index at `path` and the non-empty children in path.parent/sitemaps; a known child now empty is removed
    (nothing else in that folder is touched). robots.txt points at the index."""
    entries = sitemap_entries(snapshot, site, law_keys, members, paths, reviews, index, law_copied_days(law_dir),
                              roster, pages_data)
    folder = path.parent / "sitemaps"
    listed = []
    for name in SITEMAP_NAMES:
        rows = entries[name]
        if rows:
            folder.mkdir(parents=True, exist_ok=True)
            write_if_changed(folder / f"{name}.xml", render_urlset(rows))
            listed.append((f"{site}live/sitemaps/{name}.xml", _newest(d for _l, d in rows)))
        else:
            (folder / f"{name}.xml").unlink(missing_ok=True)
    write_if_changed(path, render_sitemap_index(listed))


API_DOCS = ("api-catalog.json", "openapi.json", "auth.md")


def write_api_docs(live_dir: Path, source: Path = Path(__file__).resolve().parent / "api") -> None:
    """Copy the RFC 9727 API catalog, the OpenAPI description and auth.md to live/. Cloudflare rules serve them at
    /.well-known/api-catalog (as application/linkset+json), /openapi.json and /auth.md. JSON files must parse."""
    for name in API_DOCS:
        text = (source / name).read_text("utf-8")
        if name.endswith(".json"):
            json.loads(text)
        write_if_changed(live_dir / name, text)


# Code pages (#24): live/share/law/index.html (/law) lists the tracked codes, live/share/law/<CODE>.html (/law/<CODE>)
# every chapter in the law copy, marking those bills change. Versioned chapters ("491.v2") are left out (#21).
_CODE_CHAPTER = re.compile(r"\d+[A-Z]?")


def law_code_chapters(law_dir: Path | None) -> dict[str, list[tuple[str, str]]]:
    """Code -> [(chapter, title)] in numeric order, for the tracked codes the law copy's index lists; {} without one."""
    if law_dir is None:
        return {}
    try:
        codes = json.loads((law_dir / "index.json").read_text("utf-8")).get("codes")
    except (OSError, ValueError, AttributeError):
        return {}
    found = {}
    for code in sorted(c for c in (codes if isinstance(codes, dict) else {}) if c in LAW_NAME):
        headings = codes[code].get("headings") if isinstance(codes[code], dict) else None
        rows = [(c, chapter_title(h)) for c, h in (headings.items() if isinstance(headings, dict) else [])
                if isinstance(c, str) and _CODE_CHAPTER.fullmatch(c) and isinstance(h, str)]
        if rows:
            found[code] = sorted(rows, key=lambda r: _natural(r[0]))
    return found


def _chapter_bills(groups: dict[str, dict]) -> dict[str, int]:
    """"PE 46" -> how many bills change the chapter, whole or in any section."""
    return {key: len({b for b, _ in g["whole"]} | {b for pairs, _s, _h in g["sections"].values() for b, _ in pairs})
            for key, g in groups.items()}


def _code_shell_page(shell: str, *, title: str, description: str, url: str, jsonld: tuple, body: list[str],
                     view: str, aria: str, site: str) -> str:
    a = lambda value: escape(value, {'"': "&quot;"})
    head = page_head.head_html(title=title, description=description, url=url, image=f"{site}{SITE_CARD}", jsonld=jsonld)
    content = f'\n<article class="law-code-page static-page" aria-label="{a(aria)}">\n{chr(10).join(body)}\n</article>\n'
    version = hashlib.sha256((head + content).encode()).hexdigest()[:12]
    return pages.render_page(shell, head=f'{head}<meta name="page-version" content="{version}">', content=content,
                             view=view)


def _chapters(n: int, word: str = "chapter") -> str:
    return f"{n} {word}{'s' if n != 1 else ''}"


def _bills_change(n: int) -> str:
    return f"{n} bill{'s' if n != 1 else ''} change{'s' if n == 1 else ''} it"


def law_code_page(code: str, chapters: list[tuple[str, str]], counts: dict[str, int], shell: str,
                  site: str = SITE) -> str:
    """The page at /law/<CODE>: every chapter with its title, linked to /law/<CODE>/<chapter>."""
    a = lambda value: escape(value, {'"': "&quot;"})
    name, url = LAW_NAME[code], f"{site}law/{code}"
    full = name if code == "CN" else f"Texas {name}"  # "Texas Constitution", "Texas Penal Code"
    word, words = ("article", "Articles") if code == "CN" else ("chapter", "Chapters")
    changed = [(c, t) for c, t in chapters if counts.get(f"{code} {c}")]
    title = clip(f"{full}: every {word}", SHARE_TITLE_MAX)
    lead = (f"{_chapters(len(chapters), word)}. Bills in the 90th Legislature would change {len(changed)} of them."
            if changed else f"{_chapters(len(chapters), word)}. No bill in the 90th Legislature changes one yet.")
    description = clip(f"Every {word} of the {full}, with the ones bills in the 90th Legislature would change. "
                       f"{lead}", SHARE_DESCRIPTION_MAX)
    rows = []
    for chapter, heading in chapters:
        n = counts.get(f"{code} {chapter}", 0)
        rows.append(f'<li><a href="{a(f"{site}law/{code}/{chapter}")}">{word.capitalize()} {escape(chapter)}</a>'
                    f"{': ' + escape(title_case(heading)) if heading else ''}"
                    f"{f' <strong>({_bills_change(n)})</strong>' if n else ''}</li>")
    body = [f"<h1>{escape(full)}</h1>", f"<p>{escape(lead)}</p>",
            f"<h2>{words}</h2>", "<ul>\n" + "\n".join(rows) + "\n</ul>",
            f"<p>Bills are matched to {word}s automatically from their text and can be missed. {word.capitalize()} "
            "titles come from this site's copy of the official statutes.</p>",
            f'<p><a href="{a(f"{site}law")}">All Texas codes</a></p>',
            '<p><a href="https://statutes.capitol.texas.gov/">Official statutes on statutes.capitol.texas.gov</a></p>',
            "<p>Texas Bill Atlas is an independent research tool, not an official state website.</p>"]
    legislation = {"@context": "https://schema.org", "@type": "Legislation", "name": full,
                   "legislationIdentifier": name, "legislationJurisdiction": page_head.TEXAS, "inLanguage": "en",
                   "url": url}
    if changed:
        legislation["hasPart"] = [{"@type": "Legislation", "name": f"{chapter_name(code, c)}{': ' + title_case(t) if t else ''}",
                                   "url": f"{site}law/{code}/{c}"} for c, t in changed]
    jsonld = (legislation, page_head.breadcrumbs(site, [("Texas law", f"{site}law"), (name, url)]))
    return _code_shell_page(shell, title=title, description=description, url=url, jsonld=jsonld, body=body,
                            view=f"code:{code}", aria=name, site=site)


def law_codes_page(codes: dict[str, list[tuple[str, str]]], counts: dict[str, int], shell: str,
                   site: str = SITE) -> str:
    """The page at /law: the tracked codes, each with its chapter count and how many chapters bills change."""
    a = lambda value: escape(value, {'"': "&quot;"})
    url = f"{site}law"
    title = "Texas law: the codes"
    description = clip(f"The {len(codes)} Texas codes this site follows, every chapter of each, and the chapters bills in "
                       f"the 90th Legislature would change.", SHARE_DESCRIPTION_MAX)
    rows = []
    for code in sorted(codes, key=lambda c: LAW_NAME[c]):
        n = sum(1 for c, _t in codes[code] if counts.get(f"{code} {c}"))
        rows.append(f'<li><a href="{a(f"{site}law/{code}")}">{escape(LAW_NAME[code])}</a>: '
                    f"{_chapters(len(codes[code]), 'article' if code == 'CN' else 'chapter')}"
                    f"{f', {n} changed by bills' if n else ''}</li>")
    body = ["<h1>Texas law</h1>",
            f"<p>The {len(codes)} codes of Texas law this site follows. Open a code to see every chapter and the ones "
            f"bills in the 90th Legislature would change.</p>",
            "<ul>\n" + "\n".join(rows) + "\n</ul>",
            "<p>Texas Bill Atlas is an independent research tool, not an official state website.</p>"]
    page = page_head.collection(name=title, url=url, description=description,
                                items=[f"{site}law/{c}" for c in sorted(codes, key=lambda c: LAW_NAME[c])])
    jsonld = (page, page_head.breadcrumbs(site, [("Texas law", url)]))
    return _code_shell_page(shell, title=title, description=description, url=url, jsonld=jsonld, body=body,
                            view="page:laws", aria="Texas law", site=site)


def write_law_code_pages(index: dict, out_dir: Path, site: str = SITE, law_dir: Path | None = None,
                         shell: str | None = None, changed: list[str] | None = None) -> list[str]:
    """out_dir/index.html and out_dir/<CODE>.html; returns the sitemap paths ("law", "law/PE"). Without the shell or
    the law copy nothing is written, and a page is never removed (the gateway serves the app when it is missing)."""
    codes = law_code_chapters(law_dir)
    if shell is None or not codes:
        return []
    counts = _chapter_bills(chapter_groups(index))
    out_dir.mkdir(parents=True, exist_ok=True)
    _write_page(out_dir / "index.html", law_codes_page(codes, counts, shell, site), "law", changed)
    paths = ["law"]
    for code, chapters in codes.items():
        _write_page(out_dir / f"{code}.html", law_code_page(code, chapters, counts, shell, site), f"law/{code}", changed)
        paths.append(f"law/{code}")
    return paths


# Population brackets live in atlas/feeds/brackets/. They are imported on first use, because that package reads the
# statute helpers above; every bracket name stays reachable here (build_feeds.bill_brackets and so on).
def __getattr__(name: str):
    if not name.startswith("__"):
        from atlas.feeds.brackets import index, parse
        for module in (index, parse):
            if name in vars(module):
                return vars(module)[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="Public feeds directory, e.g. live/feeds")
    parser.add_argument("--site", default=SITE)
    parser.add_argument("--tags", type=Path, default=None,
                        help="Published Luna tags; defaults to luna/tags.json beside the snapshot when present")
    parser.add_argument("--site-pages", type=Path, default=None,
                        help="The agent build's topic and agency lists; defaults to agent/data/pages.json beside the snapshot")
    parser.add_argument("--members", type=Path, default=None,
                        help="Legislator roster for per-member feeds; defaults to members.json beside the snapshot")
    parser.add_argument("--extras", type=Path, default=None,
                        help="Luna extras (In brief lines); defaults to extras.json beside the tags")
    parser.add_argument("--share", type=Path, default=None,
                        help="Share page output (served at /bill/<ID>); defaults to share/ beside the snapshot")
    parser.add_argument("--sitemap", type=Path, default=None,
                        help="Sitemap output (served at /live/sitemap.xml); defaults to sitemap.xml beside the snapshot")
    parser.add_argument("--og", type=Path, default=None,
                        help="Share card folder (cards.json out, rendered.json in); defaults to og/ beside the snapshot")
    parser.add_argument("--text", type=Path, default=None, help="Bill text directory; defaults to text/ beside the snapshot")
    parser.add_argument("--statutes", type=Path, default=None,
                        help="Statute index output; defaults to statutes/ beside the snapshot")
    parser.add_argument("--today", default=None,
                        help="This run's day (YYYY-MM-DD) for statute first-seen days; defaults to today in Chicago")
    parser.add_argument("--census", type=Path, default=None,
                        help="2020 population table (scripts/census_places.py); defaults to one beside this script")
    parser.add_argument("--brackets", type=Path, default=None,
                        help="Population bracket output; defaults to brackets/ beside the snapshot")
    parser.add_argument("--shell", type=Path, default=pages.SHELL_PATH,
                        help="The deployed page shell (shell.html in the current release); bill and law pages are "
                             "standalone without one")
    parser.add_argument("--no-indexnow", action="store_true",
                        help="Don't submit changed pages (bills, laws, members, topics, agencies, about, today, home) to IndexNow "
                             "(only the server's live run submits anyway)")
    args = parser.parse_args()
    tags = args.tags or args.snapshot.parent / "luna" / "tags.json"
    snapshot, reviews = json.loads(args.snapshot.read_text("utf-8")), load_reviews(tags)
    written, unchanged = write_feeds(snapshot, args.out, args.site, reviews)
    print(f"Feeds: {written} written, {unchanged} unchanged", flush=True)
    headlines = load_headlines(args.extras or tags.parent / "extras.json")
    og_dir = args.og or args.snapshot.parent / "og"
    count, changed = write_og_cards(snapshot, og_dir)
    print(f"Share cards: {count} listed{', changed' if changed else ''}", flush=True)
    write_bill_art(og_dir)  # No output line: the golden run pins this script's stdout.
    text_dir = args.text or args.snapshot.parent / "text"
    changed: list[str] = []  # Page paths relative to the site ("bill/HB1", "law/PE/46.06", "" for home).
    shell = pages.load_shell(args.shell)
    site_pages = load_site_pages(args.site_pages or args.snapshot.parent / "agent" / "data" / "pages.json")
    roster = load_roster(args.members or args.snapshot.parent / "members.json")
    # The statute index comes first: bill pages list the law pages they change.
    statutes_dir = args.statutes or args.snapshot.parent / "statutes"
    written, unchanged, removed = write_statutes(snapshot, text_dir, statutes_dir, args.today, args.snapshot.parent / "law")
    print(f"Statute sections: {written} written, {unchanged} unchanged, {removed} removed", flush=True)
    try:
        statute_index = json.loads((statutes_dir / "index.json").read_text("utf-8"))
    except (OSError, ValueError):
        statute_index = {}
    if not isinstance(statute_index, dict):
        statute_index = {}
    # Bill pages link to topic, agency, member and law pages only when those pages are written (they need the shell too).
    written, unchanged, removed = write_share_pages(snapshot, args.share or args.snapshot.parent / "share", args.site,
                                                    headlines, load_rendered(og_dir / "rendered.json"), text_dir, changed,
                                                    shell, bill_groups(site_pages) if shell else None,
                                                    roster if shell else None,
                                                    bill_law_links(statute_index) if shell else None)
    print(f"Share pages: {written} written, {unchanged} unchanged, {removed} removed", flush=True)
    write_api_docs(args.snapshot.parent)
    written, unchanged = write_member_feeds(snapshot, roster, args.out / "members", args.site, reviews)
    print(f"Member feeds: {written} written, {unchanged} unchanged", flush=True)
    # Quiet from here to the brackets (golden stdout): law and member pages, then the sitemap that lists them.
    law_keys = list(statute_index.get("sections") or {})
    if law_keys:
        write_law_pages(statute_index, (args.share or args.snapshot.parent / "share") / "law", args.site,
                        args.snapshot.parent / "law", shell, changed)
        write_law_feeds(snapshot, statute_index, args.out / "law", args.site, reviews)
    if law_keys or statute_index.get("chapters"):
        write_law_chapter_pages(statute_index, (args.share or args.snapshot.parent / "share") / "law", args.site,
                                args.snapshot.parent / "law", shell, changed)
        write_law_chapter_feeds(snapshot, statute_index, args.out / "law", args.site, reviews, args.snapshot.parent / "law")
    code_paths = write_law_code_pages(statute_index, (args.share or args.snapshot.parent / "share") / "law", args.site,
                                      args.snapshot.parent / "law", shell, changed)
    write_member_pages(snapshot, roster, (args.share or args.snapshot.parent / "share") / "member", args.site, shell, changed)
    # Members are listed only with their pages: without the shell the address would serve the bare app.
    members = [m for m in roster.values() if isinstance(m, dict)] if shell else []
    groups = write_group_pages(site_pages, snapshot, args.share or args.snapshot.parent / "share", args.site, shell, changed)
    groups += write_about_pages(site_pages, args.share or args.snapshot.parent / "share", args.site, shell, changed)
    groups += write_view_pages(site_pages, args.share or args.snapshot.parent / "share", args.site, shell, changed)
    groups += code_paths
    write_sitemaps(args.sitemap or args.snapshot.parent / "sitemap.xml", snapshot, args.site, law_keys, members, groups,
                   reviews, statute_index, args.snapshot.parent / "law", roster, site_pages)
    if not args.no_indexnow and args.site == SITE and args.snapshot == LIVE_SNAPSHOT:
        print(f"IndexNow: {submit_indexnow(changed, args.site)}", flush=True)
    from atlas.feeds.brackets import default_census, write_brackets
    status = write_brackets(snapshot, text_dir, args.census or default_census(), args.brackets or args.snapshot.parent / "brackets")
    print(f"Population brackets: {status}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
