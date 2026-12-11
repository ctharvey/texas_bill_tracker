"""One page per code listing its changed chapters, and the codes index page."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from xml.sax.saxutils import escape

import pages
import page_head
from atlas.feeds.site import SHARE_TITLE_MAX, SITE, SITE_CARD, clip, describe
from atlas.feeds.write import _write_page
from atlas.feeds.statutes.parse import LAW_NAME, chapter_name, chapter_title
from atlas.feeds.statutes.index import chapter_groups
from atlas.feeds.law.chapters import _natural, title_case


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
    description = describe(f"Every {word} of the {full}. {lead}",
                           f"Each {word} lists the bills that would change it and links the official text.")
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
    description = describe(f"The {len(codes)} Texas codes this site follows, every chapter of each, and the chapters bills "
                           f"in the 90th Legislature would change.", "Each links to the official statutes.")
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
