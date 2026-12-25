"""One page and feed per statute section a bill changes."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from xml.sax.saxutils import escape

import pages
import page_head
from atlas.feeds.site import (
    BILL_ID, SHARE_TITLE_MAX, SITE, SITE_CARD, THEME_COLOR, _CRAWLER_JS, bill_number, clip, describe,
    fit_list, named, sentence_case, title_case
)
from atlas.feeds.write import _write_page, write_if_changed
from atlas.feeds.rss import all_items, render_rss
from atlas.feeds.statutes.parse import CN_NUMBER, LAW_NAME, STATUTE_KEY, chapter_name, law_path, official_law_url
from atlas.feeds.statutes.index import _DAY, chapter_groups
from atlas.feeds.members import MEMBER_FEED_ITEMS


# Law pages: live/share/law/<CODE>/<section>.html for every section a bill changes, served at /law/<CODE>/<section>
# by the gateway to search and link-preview crawlers (people get the app, which reads the path). Same rules as bill
# share pages: plain HTML, its own canonical address, the site card, and people sent on to the app.
LAW_KIND_WORDS = {"m": "amends", "n": "adds", "r": "repeals"}
LAW_TEXT_MAX = 3000  # Characters of the section's current text on its page; the rest is a link to our chapter copy.
_LAW_PAGE_NAME = re.compile(r"\d+[A-Z]?(?:\.\d+[A-Z]?)+\.html|" + CN_NUMBER + r"\.html")


def _current_law(law, code: str, number: str) -> tuple[str, str, str] | None:
    """(heading line, text, chapter copy URL path) of a section in our copy of current law, or None."""
    if law is None:
        return None
    found = law.section_chapter(code, number)
    if not found:
        return None
    chapter, entry = found
    stored = law.section_id(entry, law.local_section(code, number))  # Matched without case: the copy has CR "42.04a".
    text = law.section_texts(code, chapter).get(stored) or ""
    heading = next((s[1] for s in entry.get("sections", []) if s[0] == stored), "")
    return heading, text, f"live/law/{code}/{chapter}.md"


def current_law_versions(law, code: str, number: str) -> list[tuple[str, str, str, str]]:
    """Every version of a section in our copy of current law (#21): [(label, heading line, text, chapter copy URL
    path)], or [] when there is only one. Versions in different chapters ("491.v2") are labelled by their chapter's
    heading, several in one chapter "version 2"."""
    if law is None:
        return []
    found = law.section_versions(code, number)
    if len(found) < 2:
        return []
    from atlas.feeds.statutes.parse import chapter_title
    from atlas.feeds.law.chapters import title_case  # Imported here: chapters imports this module.
    chapters = [c for c, *_ in found]
    word, out, seen = ("Article" if code == "CN" else "Chapter"), [], {}
    for chapter, entry, _sid, heading, text in found:
        seen[chapter] = seen.get(chapter, 0) + 1
        parts = []
        if len(set(chapters)) > 1:
            name = title_case(chapter_title(entry.get("heading") or ""))
            parts.append(f"{word} {re.sub(r'[.]v[0-9]+$', '', chapter).upper()}{': ' + name if name else ''}")
        if chapters.count(chapter) > 1:
            parts.append(f"version {seen[chapter]}")
        label = ", ".join(parts)
        out.append((label[:1].upper() + label[1:], heading, text, f"live/law/{code}/{chapter}.md"))
    return out

def _law_rss(label: str, feed: str) -> str:
    return f'<link rel="alternate" type="application/rss+xml" title="{page_head.attr(label)}" href="{page_head.attr(feed)}">'


def _code_trail(code: str, site: str) -> list[tuple[str, str]]:
    """The breadcrumb steps above a section or chapter: the code index (/law) and the code page (/law/<CODE>)."""
    return [("Texas law", f"{site}law"), (LAW_NAME[code], f"{site}law/{code}")]


def _law_standalone_head(head_args: dict, label: str, feed: str) -> str:
    return page_head.head_html(**head_args, links=('<link rel="icon" href="/favicon.ico">',
                                                     *((_law_rss(label, feed),) if feed else ())),
                               icons=False).strip()


def _law_shell_page(shell: str, *, head_args: dict, label: str, feed: str, body: list[str], view: str,
                    aria: str) -> str:
    """A law section or chapter page inside the site shell (SEO chunk 4 phase 5): the app takes it over in place."""
    a = lambda value: escape(value, {'"': "&quot;"})
    head = page_head.head_html(**head_args, links=(_law_rss(label, feed),) if feed else ())
    content = f'\n<article class="law-page static-page" aria-label="{a(aria)}">\n{chr(10).join(body)}\n</article>\n'
    version = hashlib.sha256((head + content).encode()).hexdigest()[:12]
    return pages.render_page(shell, head=f'{head}<meta name="page-version" content="{version}">', content=content,
                             view=view)


def law_page(key: str, entry: dict, code_name: str, current: tuple[str, str, str] | None, site: str = SITE,
             shell: str | None = None, chapters: set[str] | frozenset[str] | None = None,
             robots: str | None = None, versions: list[tuple[str, str, str, str]] | None = None) -> str:
    """The page at /law/<CODE>/<section>. With the deployed shell it is the whole site page and the app takes it over;
    without one it is the standalone page, whose script sends people to the app. `chapters` (chapter_groups keys)
    are the chapter pages that exist; the section links its own chapter only when that page is there. robots marks a
    page rendered on request (scripts/law_on_demand.py) as not indexed. versions (current_law_versions) shows every
    section current law has with this number, each with its own text, in place of `current`'s text (#21)."""
    code, number = key.split(" ")
    url, target = f"{site}{law_path(code, number)}", f"{site}#statute?law={code}&sec={number}"
    own = number.split(".", 1)[1] if code == "CN" else number  # The Constitution's own number: "Sec. 1-b."
    heading = (current[0] if current else "") or (f"Sec. {own}. {entry['h']}." if entry.get("h") else "")
    name = re.sub(r"^(?:Sec|Art)\.\s+\S+\.\s*", "", heading).rstrip(".").strip()
    label = law_label(code, number, code_name)
    title = clip(f"{law_title_label(code, number, code_name)}: {sentence_case(name)}" if name
                 else law_title_label(code, number, code_name), SHARE_TITLE_MAX)
    bills = [b for b in entry.get("b") or [] if isinstance(b, list) and len(b) == 2 and BILL_ID.fullmatch(str(b[0]))]
    # Feeds are written only for law that bills change (write_law_feeds): no bills, no link.
    feed = f"{site}live/feeds/law/{code}-{number}.xml" if bills else ""
    count = (f"{len(bills)} bill{'s' if len(bills) != 1 else ''} in the 90th Legislature would change this section"
             if bills else "No bill in the 90th Legislature changes this section yet")
    # Only bills add it and current law has no such section: a proposed new section, nothing to compare against.
    proposed = bool(bills) and all(k == "n" for _, k in bills) and not current
    what = ("A proposed new section, not in current law yet: read each bill's version." if proposed
            else "See each bill's wording next to today's law.")
    # Named, so sections changed by the same bill don't share a description; the bills and whether the section is new
    # come before the name in what has to fit.
    shown_name = title_case(name) if name.isupper() else name
    note = "A proposed new section, not in current law yet." if proposed else ""
    changes = f"{len(bills)} bill{'s' if len(bills) != 1 else ''} in the 90th Legislature would change it"
    description = (fit_list(lambda listed: describe(named(label, shown_name, f"{changes}: {listed}. {note}"),
                                                    "" if proposed else "See each bill's wording next to today's law."),
                            [f"{bill_number(b)} ({LAW_KIND_WORDS.get(k, 'changes')})" for b, k in bills]) if bills else
                   describe(named(label, shown_name, f"Its current text. {count}."),
                            "Follow it in Texas Bill Atlas to see when one does."))
    a = lambda value: escape(value, {'"': "&quot;"})
    items = "\n".join(f'<li><a href="{a(f"{site}bill/{b}")}">{escape(bill_number(b))}</a> '
                      f'{LAW_KIND_WORDS.get(k, "changes")} this section</li>' for b, k in bills)
    chapter = number.split(".")[0]
    chapter_title_, chapter_url = chapter_name(code, chapter), f"{site}law/{code}/{chapter}"
    if code != "CN" and code_name:
        chapter_title_ = f"{code_name} Chapter {chapter}"
    body = [f"<h1>{escape(label)}{': ' + escape(name) if name else ''}</h1>",
            f'<p><a href="{a(target)}">Open {escape(label)} in Texas Bill Atlas</a> '
            + ("to read each proposal.</p>" if proposed else "to compare each bill's wording with current law.</p>"),
            f"<h2>{escape(count[0].upper() + count[1:])}</h2>"]
    body.append(f"<ul>\n{items}\n</ul>" if bills else
                "<p>Follow this section in Texas Bill Atlas: a bill filed later that changes it shows up as new.</p>")
    if chapters and f"{code} {chapter}" in chapters:
        body.append(f'<p>Part of <a href="{a(chapter_url)}">{escape(chapter_title_)}</a>, with every bill that changes it.</p>')
    body += ["<p>Bills are matched to sections automatically from their text and can be missed, for example when a bill "
            "changes a whole chapter at once or renumbers sections. No bill listed here does not mean no bill changes "
            "this section.</p>"]
    # As the app's officialStatuteUrl (checked for every code the index uses).
    official = official_law_url(code, number)
    links = []
    texts = versions or ([("", *current)] if current and current[1] else [])
    if len(texts) > 1:  # Separate laws gave this number to several sections (#21).
        body += [f"<h2>Current law: {len(texts)} versions</h2>",
                 "<p>Separate laws gave this number to more than one section, so current law has every version below. "
                 "Bills cite the number without saying which version they change, so the bills above are listed for "
                 "all of them.</p>"]
    elif texts:
        body.append("<h2>Current law</h2>")
    unit, paths = ("article" if code == "CN" else "chapter"), {}
    for version_label, _heading, text, path in texts:
        shown, cut = text[:LAW_TEXT_MAX], len(text) > LAW_TEXT_MAX
        if len(texts) > 1:
            body.append(f"<h3>{escape(version_label)}</h3>")
        body.append("\n".join(f"<p>{escape(p.strip())}</p>" for p in shown.split("\n") if p.strip()))
        if cut:
            body.append(f'<p>The section continues: <a href="{a(site + path)}">whole {unit}</a>.</p>')
        paths.setdefault(path, version_label.split(", version")[0] if len(set(p for *_, p in texts)) > 1 else "")
    for path, version_label in paths.items():
        links.append(f'<li><a href="{a(site + path)}">{escape(version_label) + ": t" if version_label else "T"}his '
                     f"{unit} as it stands now, Markdown copy of the Texas Legislative Council's statute files</a></li>")
    links.append(f'<li><a href="{a(official)}">Official text on statutes.capitol.texas.gov</a></li>')
    if feed:
        links.append(f'<li><a href="{a(feed)}">RSS feed of actions on these bills</a></li>')
    body += ["<h2>Links</h2>", "<ul>\n" + "\n".join(links) + "\n</ul>",
             "<p>Texas Bill Atlas is an independent research tool, not an official state website.</p>"]
    jsonld = (page_head.law_section(name=title, label=label, url=url, official=official, chapter_name=chapter_title_,
                                    chapter_url=chapter_url),
              page_head.breadcrumbs(site, [*_code_trail(code, site), (chapter_title_, chapter_url), (label, url)]))
    head_args = dict(title=title, description=description, url=url, image=f"{site}{SITE_CARD}", jsonld=jsonld,
                     robots=robots)
    if shell is not None:  # The page is the app: no "Open in" link.
        return _law_shell_page(shell, head_args=head_args, label=label, feed=feed,
                               body=body[:1] + body[2:], view=f"law:{code} {number}", aria="Law section")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="{THEME_COLOR}">
{_law_standalone_head(head_args, label, feed)}
<script>if(!{_CRAWLER_JS}.test(navigator.userAgent))location.replace({json.dumps(target)})</script>
</head>
<body>
{chr(10).join(body)}
</body>
</html>
"""


LAW_LIMITS = ("Bills are matched to sections automatically from their text and can be missed: changes to a whole "
              "chapter at once, renumbering and unusual wording. No item here does not mean no bill changes this "
              "section.")
_LAW_FEED_NAME = re.compile(r"([A-Z]{2})-(\d+[A-Z]?(?:\.\d+[A-Z]?)+|" + CN_NUMBER + r")\.xml")


def law_label(code: str, number: str, code_name: str | None = None) -> str:
    """"Penal Code § 46.06", "Code of Criminal Procedure Art. 42.12" or "Tex. Const. art. 8, § 1-b", as the app's
    statuteLabel."""
    if code == "CN" and "." in number:
        article, section = number.split(".", 1)
        return f"Tex. Const. art. {article}, {chr(0xa7)} {section}"
    return f"{code_name or LAW_NAME.get(code, code)} {'Art.' if code == 'CR' else chr(0xa7)} {number}"


def law_title_label(code: str, number: str, code_name: str | None = None) -> str:
    """law_label as a page title says it, with "Texas" first: "Texas Penal Code § 22.01", "Texas Constitution art. 8,
    § 1-b"."""
    if code == "CN" and "." in number:
        article, section = number.split(".", 1)
        return f"Texas Constitution art. {article}, {chr(0xa7)} {section}"
    label = law_label(code, number, code_name)
    return label if label.startswith("Texas ") else f"Texas {label}"


def law_feed(key: str, bills: list[tuple[dict, str]], site: str = SITE, reviews: dict | None = None,
             since: dict | None = None) -> str:
    """Every action on the bills that change one law section, newest first, capped like a member feed. A bill that
    started changing the section after the index began recording it (since = {bill: day}) also gets a dated
    "Now amends ..." item, so the change itself is news even when the bill's own actions are older."""
    reviews, since = reviews or {}, since or {}
    code, number = key.split(" ")
    label = law_label(code, number)
    official = (f"https://statutes.capitol.texas.gov/?tab=1&code={code}&chapter={code}.{number.split('.')[0]}"
                f"&artSec={number}")
    items = []
    for bill, kind in bills:
        verb = LAW_KIND_WORDS.get(kind, "changes")
        caption = bill.get("caption") or bill.get("title") or ""
        day = since.get(bill["id"])
        if isinstance(day, str) and _DAY.fullmatch(day):
            items.append({"bill": bill["id"], "text": f"Now {verb} {label}", "date": day,
                          "guid": f"{bill['id']}-law-{code}-{number}-{day}",
                          "caption": f"{bill_number(bill['id'])} {verb} {label}. {caption}"})
        for item in all_items(bill, reviews.get(bill["id"])):
            items.append({**item, "caption": f"{bill_number(bill['id'])} {verb} {label}. {item['caption']}"})
    items.sort(key=lambda i: i["date"] or "", reverse=True)
    return render_rss(f"{label} · Texas Bill Atlas", f"{site}{law_path(code, number)}",
                      f"Actions on bills in the 90th Legislature that would change {label}. {LAW_LIMITS} "
                      f"Official text: {official} Unofficial; confirm on Texas Legislature Online.",
                      items[:MEMBER_FEED_ITEMS], site)


def write_law_feeds(snapshot: dict, index: dict, out_dir: Path, site: str = SITE,
                    reviews: dict | None = None) -> tuple[int, int]:
    """live/feeds/law/<CODE>-<section>.xml per section in the statute index. A feed whose section no bill changes now
    is rewritten empty, never removed, so a followed feed link keeps working."""
    by_id = {b["id"]: b for b in snapshot.get("bills") or []
             if isinstance(b, dict) and BILL_ID.fullmatch(str(b.get("id", "")))}
    feeds: dict[str, tuple[list, dict]] = {}
    for key, entry in (index.get("sections") or {}).items():
        if not STATUTE_KEY.fullmatch(key) or key[:2] not in LAW_NAME or not isinstance(entry, dict):
            continue  # Never build a file name from an unexpected key.
        pairs = entry.get("b") if isinstance(entry.get("b"), list) else []
        since = entry.get("f") if isinstance(entry.get("f"), dict) else {}
        feeds[key] = ([(by_id[x[0]], x[1]) for x in pairs
                       if isinstance(x, list) and len(x) == 2 and isinstance(x[0], str) and x[0] in by_id], since)
    if not feeds:
        return 0, 0  # An empty or missing index never empties every feed.
    out_dir.mkdir(parents=True, exist_ok=True)
    for path in out_dir.iterdir():
        found = _LAW_FEED_NAME.fullmatch(path.name)
        if found and found.group(1) in LAW_NAME:
            feeds.setdefault(f"{found.group(1)} {found.group(2)}", ([], {}))
    written = unchanged = 0
    for key, (bills, since) in feeds.items():
        if write_if_changed(out_dir / f"{key.replace(' ', '-')}.xml", law_feed(key, bills, site, reviews, since)):
            written += 1
        else:
            unchanged += 1
    return written, unchanged


def write_law_pages(index: dict, out_dir: Path, site: str = SITE, law_dir: Path | None = None,
                    shell: str | None = None, changed: list[str] | None = None) -> tuple[int, int, int]:
    """One page per section in the statute index (live/share/law/<CODE>/<section>.html), rewritten only when it
    changes; pages for sections no bill changes now are removed. Current text comes from live/law when present."""
    law = None
    if law_dir is not None and (law_dir / "index.json").is_file():
        from law_context import LawCopy  # Imported here: law_context reads this module's statute parser.
        law = LawCopy(law_dir)
    chapters = frozenset(chapter_groups(index))  # The chapter pages write_law_chapter_pages writes.
    sections = index.get("sections") or {}
    written = unchanged = removed = 0
    keep: dict[str, set[str]] = {}
    for key, entry in sections.items():
        if not STATUTE_KEY.fullmatch(key) or key[:2] not in LAW_NAME or not isinstance(entry, dict):
            continue  # Never build a file name from an unexpected key.
        code, number = key.split(" ")
        keep.setdefault(code, set()).add(f"{number}.html")
        folder = out_dir / code
        folder.mkdir(parents=True, exist_ok=True)
        try:
            current, versions = _current_law(law, code, number), current_law_versions(law, code, number)
        except (OSError, ValueError, KeyError):
            current, versions = None, []
        if _write_page(folder / f"{number}.html", law_page(key, entry, LAW_NAME[code], current, site, shell, chapters,
                                                          versions=versions),
                       law_path(code, number), changed):
            written += 1
        else:
            unchanged += 1
    if keep and out_dir.is_dir():  # An empty index never empties the folder.
        for folder in out_dir.iterdir():
            if not (folder.is_dir() and re.fullmatch(r"[A-Z]{2}", folder.name)):
                continue
            for path in folder.iterdir():
                if _LAW_PAGE_NAME.fullmatch(path.name) and path.name not in keep.get(folder.name, set()):
                    path.unlink(missing_ok=True)
                    removed += 1
    return written, unchanged, removed
