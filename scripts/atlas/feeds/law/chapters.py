"""One page and feed per statute chapter, and each bill's links to the law pages it changes."""
from __future__ import annotations

import json
from pathlib import Path
import re
from xml.sax.saxutils import escape

import page_head
from atlas.feeds.site import (
    BILL_ID, SHARE_DESCRIPTION_MAX, SHARE_TITLE_MAX, SITE, SITE_CARD, THEME_COLOR, _CRAWLER_JS, bill_number, clip
)
from atlas.feeds.write import _write_page, write_if_changed
from atlas.feeds.rss import all_items, render_rss
from atlas.feeds.statutes.parse import (
    CN_SECTION, LAW_NAME, _bill_order, _law_chapter_title, _open_law, chapter_name, chapter_title, law_path,
    official_law_url
)
from atlas.feeds.statutes.index import _DAY, chapter_groups
from atlas.feeds.members import MEMBER_FEED_ITEMS
from atlas.feeds.law.pages import (
    LAW_KIND_WORDS, LAW_LIMITS, _code_trail, _law_shell_page, _law_standalone_head, law_label
)


# Chapter feeds and share pages. A chapter has bills when the index lists it (whole-chapter changes) or lists any
# section in it (the number before the first dot). Chapter pages are in the laws sitemap (law/<CODE>/<chapter>, the
# set chapter_groups gives); the app address is #chapter?law=PE&ch=46.
_LAW_CHAPTER_FEED_NAME = re.compile(r"([A-Z]{2})-(\d+[A-Z]?)\.xml")
_LAW_CHAPTER_PAGE_NAME = re.compile(r"\d+[A-Z]?\.html")
_SMALL_WORDS = {"of", "and", "the", "for", "to", "in", "by", "or", "a", "an", "on", "with", "under", "from", "as", "at"}


def title_case(heading: str) -> str:
    """"WEAPONS" -> "Weapons", "OFFENSES AGAINST THE PERSON" -> "Offenses Against the Person"."""
    words = re.sub(r"\s+", " ", heading or "").strip().split(" ")
    return " ".join(w.lower() if i and w.lower() in _SMALL_WORDS else re.sub(r"[A-Za-z]+", lambda m: m.group(0).capitalize(), w)
                    for i, w in enumerate(words) if w)


def _natural(number: str) -> list[tuple[int, str]]:
    return [(int(n), s) for n, s in re.findall(r"(\d+)([A-Z]*)", number.upper())]


def bill_law_links(index: dict) -> dict[str, list[tuple[str, str, str]]]:
    """Bill id -> sorted (url path, label, kind word) of the law pages it changes: each section and whole chapter the
    index assigns to it, only those chapter_groups gives (the pages write_law_pages and write_law_chapter_pages write)."""
    found: dict[str, list[tuple]] = {}
    for key, g in chapter_groups(index).items():
        code, chapter = key.split(" ")
        for bill, kind in g["whole"]:
            found.setdefault(bill, []).append(((code, _natural(chapter), 0), f"law/{code}/{chapter}",
                                               chapter_label(code, chapter), kind))
        for skey, (pairs, _since, _h) in g["sections"].items():
            number = skey.split(" ")[1]
            for bill, kind in pairs:
                found.setdefault(bill, []).append(((code, _natural(number), 1), law_path(code, number),
                                                   law_label(code, number, LAW_NAME[code]), kind))
    return {bill: [(path, label, LAW_KIND_WORDS.get(kind, "changes")) for _s, path, label, kind in sorted(rows, key=lambda r: r[0])]
            for bill, rows in found.items()}


def chapter_label(code: str, chapter: str, heading: str = "") -> str:
    """"Penal Code chapter 46 (Weapons)", "Texas Constitution, Article 8 (Taxation and Revenue)"."""
    name = f"Texas Constitution, Article {chapter}" if code == "CN" else f"{LAW_NAME.get(code, code)} chapter {chapter}"
    return name + (f" ({title_case(heading)})" if heading else "")


def _chapter_heading(g: dict, law, code: str, chapter: str) -> str:
    return g["h"] or _law_chapter_title(law, code, chapter)


def chapter_versions(law, code: str, chapter: str) -> list[tuple[str, list]]:
    """Every chapter current law has with this number (#21): [(title-cased heading, [[number, "Sec. ..." heading]])],
    the main chapter first, or [] when there is only one. Separate bills enacted them; the copy keeps "491.v2"."""
    if law is None:
        return []
    try:
        found = law.chapter_versions(code, chapter)
    except (OSError, ValueError, KeyError):
        return []
    return [(title_case(chapter_title(e.get("heading") or "")), e.get("sections") or []) for _c, e in found] \
        if len(found) > 1 else []

def _section_short(code: str, number: str) -> str:
    if code == "CN":  # "8.1-b" or the copy's "1-b": the section within its article.
        return f"{chr(0xa7)} {number.split('.', 1)[-1]}"
    return f"{'Art.' if code == 'CR' else chr(0xa7)} {number}"


_SECTION_NUMBER = re.compile(r"\d+[A-Z]?(?:\.\d+[A-Z]?)+")
_CN_LOCAL = re.compile(CN_SECTION)  # A Constitution section as its article file numbers it: "1-b".


def _section_name(heading) -> str:
    """"Sec. 46.06. UNLAWFUL TRANSFER." -> "UNLAWFUL TRANSFER" (a law copy section heading without its number)."""
    return re.sub(r"^(?:Sec|Art)\.\s+\S+\.\s*", "", str(heading or "")).rstrip(".").strip()


def chapter_feed(key: str, g: dict, by_id: dict[str, dict], heading: str = "", site: str = SITE,
                 reviews: dict | None = None) -> str:
    """Every action on the bills that change a whole chapter or any section in it, newest first. Each bill's actions
    appear once; a "Now amends § 46.06" / "Now repeals the whole chapter" item is added for each pair first seen
    after the index began recording (its date from the pair's first-seen day)."""
    reviews = reviews or {}
    code, chapter = key.split(" ")
    label = chapter_label(code, chapter, heading)
    items, subjects = [], {}
    pairs = [(b, k, None, g["since"].get(b)) for b, k in g["whole"] if b in by_id]
    for skey, (spairs, since, _h) in sorted(g["sections"].items()):
        pairs += [(b, k, skey.split(" ")[1], since.get(b)) for b, k in spairs if b in by_id]
    for bill_id, kind, number, day in pairs:
        verb = LAW_KIND_WORDS.get(kind, "changes")
        what = "the whole chapter" if number is None else _section_short(code, number)
        subjects.setdefault(bill_id, []).append(f"{verb} {label if number is None else law_label(code, number)}")
        if isinstance(day, str) and _DAY.fullmatch(day):
            guid = f"{bill_id}-law-{code}-{chapter if number is None else number}-{day}"
            items.append({"bill": bill_id, "text": f"Now {verb} {what}", "date": day, "guid": guid,
                          "caption": f"{bill_number(bill_id)} {verb} {label if number is None else law_label(code, number)}. "
                                     f"{by_id[bill_id].get('caption') or by_id[bill_id].get('title') or ''}"})
    for bill_id, parts in subjects.items():
        shown = " and ".join(parts[:3]) + (f" and {len(parts) - 3} more" if len(parts) > 3 else "")
        for item in all_items(by_id[bill_id], reviews.get(bill_id)):
            items.append({**item, "caption": f"{bill_number(bill_id)} {shown}. {item['caption']}"})
    items.sort(key=lambda i: i["date"] or "", reverse=True)
    official = f"https://statutes.capitol.texas.gov/?tab=1&code={code}&chapter={code}.{chapter}"
    return render_rss(f"{label} · Texas Bill Atlas", f"{site}law/{code}/{chapter}",
                      f"Actions on bills in the 90th Legislature that would change {label}, as a whole or in any of its "
                      f"sections. {LAW_LIMITS.replace('this section', 'this chapter')} Official text: {official} "
                      f"Unofficial; confirm on Texas Legislature Online.", items[:MEMBER_FEED_ITEMS], site)


def write_law_chapter_feeds(snapshot: dict, index: dict, out_dir: Path, site: str = SITE, reviews: dict | None = None,
                            law_dir: Path | None = None) -> tuple[int, int]:
    """live/feeds/law/<CODE>-<chapter>.xml per chapter with a bill. A chapter that loses its bills is rewritten empty,
    never removed. An index with no chapters writes nothing."""
    groups = chapter_groups(index)
    if not groups:
        return 0, 0
    by_id = {b["id"]: b for b in snapshot.get("bills") or []
             if isinstance(b, dict) and BILL_ID.fullmatch(str(b.get("id", "")))}
    out_dir.mkdir(parents=True, exist_ok=True)
    for path in out_dir.iterdir():
        found = _LAW_CHAPTER_FEED_NAME.fullmatch(path.name)
        if found and found.group(1) in LAW_NAME:
            groups.setdefault(f"{found.group(1)} {found.group(2)}", {"h": "", "whole": [], "since": {}, "sections": {}})
    law = _open_law(law_dir)
    written = unchanged = 0
    for key, g in groups.items():
        code, chapter = key.split(" ")
        text = chapter_feed(key, g, by_id, _chapter_heading(g, law, code, chapter), site, reviews)
        if write_if_changed(out_dir / f"{code}-{chapter}.xml", text):
            written += 1
        else:
            unchanged += 1
    return written, unchanged


def law_chapter_page(key: str, g: dict, heading: str = "", site: str = SITE, shell: str | None = None,
                     robots: str | None = None, all_sections: list | None = None,
                     versions: list[tuple[str, list]] | None = None) -> str:
    """The page at /law/<CODE>/<chapter>, built like law_page. The standalone page still sends people to the old
    #chapter address: pointed at its own path, it would reload itself once the gateway serves it to everyone.
    robots and all_sections ([[number, "Sec. ..." heading]] from the law copy) are for a page rendered on request
    (scripts/law_on_demand.py): every section of the chapter is listed so any one can be opened and followed.
    versions (chapter_versions) lists every chapter current law has with this number, each with its sections (#21)."""
    code, chapter = key.split(" ")
    code_name = LAW_NAME[code]
    url, target = f"{site}law/{code}/{chapter}", f"{site}#chapter?law={code}&ch={chapter}"
    name = title_case(heading)
    label = chapter_name(code, chapter) if code == "CN" else f"{code_name} Chapter {chapter}"
    unit = "article" if code == "CN" else "chapter"
    shown = label if label.startswith("Texas ") else f"Texas {label}"  # The title says "Texas" (issue #55).
    title = clip(f"{shown}: {name}" if name else shown, SHARE_TITLE_MAX)
    whole = g["whole"]
    sections = {k: v for k, v in sorted(g["sections"].items()) if v[0]}
    bill_ids = sorted({b for b, _ in whole} | {b for pairs, _s, _h in sections.values() for b, _ in pairs},
                      key=_bill_order)
    feed = f"{site}live/feeds/law/{code}-{chapter}.xml" if bill_ids else ""  # As law_page.
    count = (f"{len(bill_ids)} bill{'s' if len(bill_ids) != 1 else ''} in the 90th Legislature would change something "
             f"in this {unit}" if bill_ids else f"No bill in the 90th Legislature changes this {unit} yet")
    description = clip(f"{count}. Follow it in Texas Bill Atlas to see when another bill does." if bill_ids else
                       f"The sections of {label}. {count}: follow it in Texas Bill Atlas to see when one does.",
                       SHARE_DESCRIPTION_MAX)
    a = lambda value: escape(value, {'"': "&quot;"})
    body = [f"<h1>{escape(label)}{': ' + escape(name) if name else ''}</h1>",
            f'<p><a href="{a(target)}">Open {escape(label)} in Texas Bill Atlas</a> to follow it: anything a bill '
            f"changes in this {unit} shows up as new.</p>",
            f"<h2>{escape(count[0].upper() + count[1:])}</h2>"]
    if whole:
        body += ["<h3>Bills that change the whole chapter</h3>", "<ul>\n" + "\n".join(
            f'<li><a href="{a(f"{site}bill/{b}")}">{escape(bill_number(b))}</a> {LAW_KIND_WORDS.get(k, "changes")} '
            f"the whole chapter</li>" for b, k in whole) + "\n</ul>"]
    if sections:
        rows = []
        for skey, (pairs, _since, shead) in sections.items():
            number = skey.split(" ")[1]
            who = ", ".join(f'<a href="{a(f"{site}bill/{b}")}">{escape(bill_number(b))}</a> '
                            f'({LAW_KIND_WORDS.get(k, "changes")})' for b, k in pairs)
            rows.append(f'<li><a href="{a(f"{site}{law_path(code, number)}")}">{escape(_section_short(code, number))}</a>'
                        f"{': ' + escape(shead) if shead else ''}: {who}</li>")
        body += ["<h3>Sections bills change</h3>", "<ul>\n" + "\n".join(rows) + "\n</ul>"]
    # The Constitution's copy numbers sections within the article and keeps their case ("1-b", "3a").
    full = (lambda n: f"{chapter}.{n}") if code == "CN" else (lambda n: n.upper())
    number_ok = _CN_LOCAL.fullmatch if code == "CN" else (lambda n: _SECTION_NUMBER.fullmatch(n.upper()))
    listed = lambda found: "<ul>\n" + "\n".join(
        f'<li><a href="{a(site + law_path(code, full(str(s[0]))))}">{escape(_section_short(code, str(s[0])))}</a>'
        f"{': ' + escape(_section_name(s[1])) if _section_name(s[1]) else ''}</li>"
        for s in found if isinstance(s, (list, tuple)) and len(s) >= 2 and number_ok(str(s[0]))) + "\n</ul>"
    if versions:  # Separate bills enacted chapters with this number: each one and its sections (#21).
        body += [f"<h3>{unit[0].upper()}{unit[1:]} {escape(chapter)} · {len(versions)} versions in current law</h3>",
                 f"<p>Separate laws enacted more than one {unit} numbered {escape(chapter)}, and their sections often "
                 "share numbers. A section's page shows every version of it.</p>"]
        for n, (version_name, version_sections) in enumerate(versions, 1):
            body += [f"<h4>Version {n}{': ' + escape(version_name) if version_name else ''}</h4>", listed(version_sections)]
    elif all_sections:
        body += [f"<h3>Sections in this {unit}</h3>", listed(all_sections)]
    body += ["<p>Bills are matched to sections automatically from their text and can be missed, for example when a bill "
             "renumbers sections or uses unusual wording. No bill listed here does not mean no bill changes this "
             f"{unit}.</p>"]
    official = official_law_url(code, chapter)
    body += ["<h2>Links</h2>", "<ul>\n" + "\n".join([
        f'<li><a href="{a(official)}">Official text on statutes.capitol.texas.gov</a></li>',
        *([f'<li><a href="{a(feed)}">RSS feed of actions on these bills</a></li>'] if feed else [])]) + "\n</ul>",
        "<p>Texas Bill Atlas is an independent research tool, not an official state website.</p>"]
    parts = [(f"{_section_short(code, skey.split(' ')[1])}{': ' + shead if shead else ''}",
              site + law_path(code, skey.split(' ')[1])) for skey, (_p, _s, shead) in sections.items()]
    jsonld = (page_head.law_chapter(name=title, label=label, url=url, official=official, sections=parts),
              page_head.breadcrumbs(site, [*_code_trail(code, site), (label, url)]))
    head_args = dict(title=title, description=description, url=url, image=f"{site}{SITE_CARD}", jsonld=jsonld,
                     robots=robots)
    if shell is not None:  # The page is the app: no "Open in" link.
        return _law_shell_page(shell, head_args=head_args, label=label, feed=feed,
                               body=body[:1] + body[2:], view=f"chapter:{code} {chapter}", aria="Law chapter")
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


def write_law_chapter_pages(index: dict, out_dir: Path, site: str = SITE,
                            law_dir: Path | None = None, shell: str | None = None,
                            changed: list[str] | None = None) -> tuple[int, int, int]:
    """live/share/law/<CODE>/<chapter>.html per chapter with a bill, rewritten only when it changes; pages of chapters
    with none now are removed (section pages in the same folders are never touched). An index with no chapters
    removes nothing."""
    groups = chapter_groups(index)
    law = _open_law(law_dir)
    written = unchanged = removed = 0
    keep: dict[str, set[str]] = {}
    for key, g in groups.items():
        code, chapter = key.split(" ")
        keep.setdefault(code, set()).add(f"{chapter}.html")
        folder = out_dir / code
        folder.mkdir(parents=True, exist_ok=True)
        if _write_page(folder / f"{chapter}.html", law_chapter_page(key, g, _chapter_heading(g, law, code, chapter), site, shell,
                                                                    versions=chapter_versions(law, code, chapter)),
                       f"law/{code}/{chapter}", changed):
            written += 1
        else:
            unchanged += 1
    if keep and out_dir.is_dir():
        for folder in out_dir.iterdir():
            if not (folder.is_dir() and re.fullmatch(r"[A-Z]{2}", folder.name)):
                continue
            for path in folder.iterdir():
                if _LAW_CHAPTER_PAGE_NAME.fullmatch(path.name) and path.name not in keep.get(folder.name, set()):
                    path.unlink(missing_ok=True)
                    removed += 1
    return written, unchanged, removed
