"""Build one RSS feed per bill, and one per legislator, from the live snapshot, so people can follow bills and
legislators without an account. Also builds the statute index (live/statutes) from the bill text.

Stateless: item identity comes from (bill, date, action text), so readers see only new actions. A feed file
is rewritten only when its content changes. Standard library only (the data unit extracts it via git show).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import pages
from atlas.feeds.site import SITE
from atlas.feeds.rss import load_reviews, write_feeds
from atlas.feeds.statutes.index import write_statutes
from atlas.feeds.members import load_roster, write_member_feeds, write_member_pages
from atlas.feeds.ranges import write_range_pages
from atlas.feeds.site_pages import (bill_groups, load_site_pages, write_about_pages, write_group_pages, write_hub_pages,
                                    write_view_pages)
from atlas.feeds.share import (
    LIVE_SNAPSHOT, load_headlines, load_rendered, submit_indexnow, write_bill_art, write_og_cards, write_share_pages
)
from atlas.feeds.law.pages import write_law_feeds, write_law_pages
from atlas.feeds.law.chapters import bill_law_links, write_law_chapter_feeds, write_law_chapter_pages
from atlas.feeds.law.codes import write_law_code_pages
from atlas.feeds.counties import default_tables, load_tables, write_county_pages
from atlas.feeds.districts import write_district_pages
from atlas.feeds.weeks import write_week_pages
from atlas.feeds.articles import write_article_pages
from atlas.feeds.guides import bill_guides, write_guide_pages
from atlas.feeds.sitemaps import write_api_docs, write_sitemaps
from atlas.feeds.badges import write_badges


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
    parser.add_argument("--districts", type=Path, default=None,
                        help="District tables for the county and district pages (default data/geo/districts.json)")
    parser.add_argument("--brackets", type=Path, default=None,
                        help="Population bracket output; defaults to brackets/ beside the snapshot")
    parser.add_argument("--badges", type=Path, default=None,
                        help="Status badge directory; defaults to badge/ beside the snapshot")
    parser.add_argument("--shell", type=Path, default=pages.SHELL_PATH,
                        help="The deployed page shell (shell.html in the current release); bill and law pages are "
                             "standalone without one")
    parser.add_argument("--caselaw-input", type=Path,
                        default=Path(os.environ.get("TBA_CASELAW_INPUT", "/var/lib/texas-bill-atlas/caselaw")),
                        help="Private caselaw bundles and activation pointer (docs/deployment.md); absent means disabled")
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
    # Caselaw release (atlas.caselaw.publish): silent unless it changed or failed, and never blocks the feeds.
    try:
        from atlas.caselaw.publish import run_for_feeds
        caselaw_line = run_for_feeds(args.caselaw_input, args.snapshot.parent)
    except Exception as error:  # an import error in the publisher must not stop the data run
        caselaw_line = f"Caselaw: failed: {type(error).__name__}: {error}"
    if caselaw_line:
        print(caselaw_line, flush=True)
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
                                                    bill_law_links(statute_index) if shell else None,
                                                    bill_guides(site_pages) if shell else None)
    print(f"Share pages: {written} written, {unchanged} unchanged, {removed} removed", flush=True)
    write_api_docs(args.snapshot.parent)
    # Status badges (live/badge/<ID>.svg), quiet so the golden stdout keeps its lines.
    write_badges(snapshot, args.badges or args.snapshot.parent / "badge")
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
    groups += write_hub_pages(site_pages, snapshot, args.share or args.snapshot.parent / "share", args.site, shell, changed)
    groups += code_paths
    groups += write_range_pages(snapshot, args.share or args.snapshot.parent / "share", args.site, shell, changed)
    # Brackets come before the county pages, which list the bills a county's population reaches; their status line
    # stays last (golden stdout).
    from atlas.feeds.brackets import default_census, write_brackets
    brackets_dir = args.brackets or args.snapshot.parent / "brackets"
    status = write_brackets(snapshot, text_dir, args.census or default_census(), brackets_dir)
    try:
        brackets = json.loads((brackets_dir / "index.json").read_text("utf-8"))
    except (OSError, ValueError):
        brackets = None
    tables = load_tables(args.districts or default_tables(args.shell.parent / "data" / "geo" / "districts.json"))
    if tables is None:
        print("District tables missing: no county pages, and district pages without their counties", file=sys.stderr, flush=True)
    groups += write_county_pages(snapshot, reviews, roster, tables, brackets,
                                 args.share or args.snapshot.parent / "share", args.site, shell, changed)
    groups += write_district_pages(snapshot, roster, tables, args.share or args.snapshot.parent / "share", args.site,
                                   shell, changed)
    groups += write_week_pages(snapshot, bill_groups(site_pages), headlines, args.snapshot.parent,
                               args.share or args.snapshot.parent / "share", args.site, shell, changed,
                               args.snapshot.parent / "history")
    # After the weeks, which the articles page lists.
    groups += write_article_pages(site_pages, args.snapshot.parent, args.share or args.snapshot.parent / "share",
                                  args.site, shell, changed)
    groups += write_guide_pages(site_pages, args.share or args.snapshot.parent / "share", args.site, shell, changed)
    write_sitemaps(args.sitemap or args.snapshot.parent / "sitemap.xml", snapshot, args.site, law_keys, members, groups,
                   reviews, statute_index, args.snapshot.parent / "law", roster, site_pages)
    if not args.no_indexnow and args.site == SITE and args.snapshot == LIVE_SNAPSHOT:
        print(f"IndexNow: {submit_indexnow(changed, args.site)}", flush=True)
    print(f"Population brackets: {status}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
