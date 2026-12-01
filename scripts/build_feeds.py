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
from atlas.feeds.law.codes import (
    _CODE_CHAPTER, _bills_change, _chapter_bills, _chapters, _code_shell_page, law_code_chapters, law_code_page,
    law_codes_page, write_law_code_pages
)  # noqa: F401
from atlas.feeds.sitemaps import (
    API_DOCS, SITEMAP_MAX_URLS, SITEMAP_NAMES, SITEMAP_NS, _day, _newest, bill_lastmod, chapter_lastmod,
    law_copied_days, render_sitemap_index, render_urlset, section_lastmod, sitemap_entries, write_api_docs,
    write_sitemaps
)  # noqa: F401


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
