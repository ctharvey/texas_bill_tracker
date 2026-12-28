"""Sitemaps and the API documents copied into live/."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from xml.sax.saxutils import escape

from atlas.common import MEMBER_CODE
from atlas.paths import SCRIPTS_DIR
from atlas.feeds.site import BILL_ID, SITE
from atlas.feeds.write import write_if_changed
from atlas.feeds.statutes.parse import LAW_NAME, SEARCH_CODES, STATUTE_KEY, law_path
from atlas.feeds.statutes.index import _DAY, chapter_groups
from atlas.feeds.members import member_bills, member_path
from atlas.feeds.site_pages import _group_entries
from atlas.feeds.ranges import bill_ranges, range_path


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


_CHAPTER = re.compile(r"\d+[A-Z]?")  # A plain chapter number; versioned chapters ("491.v2") are left out (#21).


def search_law_keys(law_dir: Path | None, codes=SEARCH_CODES) -> list[str]:
    """Every section key ("PE 49.04") the law copy holds for the search codes (#60), in the copy's order; [] when the
    copy is absent or a code's index cannot be read. Their on-demand pages are indexable, so the laws sitemap lists
    them alongside the sections bills change."""
    if law_dir is None:
        return []
    try:
        listed = json.loads((law_dir / "index.json").read_text("utf-8")).get("codes")
    except (OSError, ValueError, AttributeError):
        return []
    keys: dict[str, None] = {}
    for code in (c for c in codes if isinstance(listed, dict) and isinstance(listed.get(c), dict)):
        try:
            chapters = json.loads((law_dir / code / "index.json").read_text("utf-8")).get("chapters")
        except (OSError, ValueError, AttributeError):
            continue
        for number, entry in (chapters.items() if isinstance(chapters, dict) else []):
            if not (isinstance(entry, dict) and _CHAPTER.fullmatch(str(number).upper())
                    and entry.get("file") == f"{code}/{number}.md"):
                continue
            for row in entry.get("sections") or []:
                key = f"{code} {str(row[0]).upper()}" if isinstance(row, (list, tuple)) and row else ""
                if STATUTE_KEY.fullmatch(key):
                    keys[key] = None
    return list(keys)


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
    write_law_chapter_pages writes and the law/ paths (code pages); members: the coded ones given; groups: bills, bills/,
    topic/ and agency/ paths; pages: home and the other paths (today, about/*)."""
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
    for key, bills in bill_ranges(snapshot).items():
        grouped[range_path(key)] = _newest(marks.get(b["id"]) for b in bills)
    newest = _newest(marks.values())
    grouped["bills"] = newest
    by_code: dict[str, list] = {}
    for key, g in chapter_groups(index).items():
        by_code.setdefault(key[:2], []).append(chapter_lastmod(g, key[:2], copied))
    for path in paths:
        if path == "law" or path.startswith("law/"):
            code = path[4:]  # "" for /law itself, which takes every code's days.
            days = ([*by_code.get(code, []), copied.get(code)] if code
                    else [d for v in by_code.values() for d in v] + list(copied.values()))
            rows["laws"].append((site + path, _newest(days)))
        elif path in grouped or path in ("counties", "districts", "articles") or path.split("/")[0] in ("topic", "agency", "bills", "county", "district", "week", "articles", "guide"):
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
    law_keys = list(dict.fromkeys([*law_keys, *search_law_keys(law_dir)]))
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


API_DOCS = ("api-catalog.json", "openapi.json", "auth.md", "ai-catalog.json", "mcp-server-card.json")


def write_api_docs(live_dir: Path, source: Path = SCRIPTS_DIR / "api") -> None:
    """Copy the RFC 9727 API catalog, the OpenAPI description and auth.md to live/. Cloudflare rules serve them at
    /.well-known/api-catalog (as application/linkset+json), /openapi.json, /auth.md, /.well-known/ai-catalog.json (as
    application/ai-catalog+json) and /.well-known/mcp/server-card.json (a copy of the MCP Server Card for scanners). JSON files must parse.
    Each source/agent-skills/<name>/SKILL.md is copied to live/agent-skills/<name>/SKILL.md and listed in
    live/agent-skills/index.json (Agent Skills discovery 0.2.0), which Cloudflare serves at /.well-known/agent-skills/."""
    for name in API_DOCS:
        text = (source / name).read_text("utf-8")
        if name.endswith(".json"):
            json.loads(text)
        write_if_changed(live_dir / name, text)
    write_agent_skills(live_dir, source)


SKILLS_SCHEMA = "https://schemas.agentskills.io/discovery/0.2.0/schema.json"
SKILL_NAME = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


def skill_frontmatter(text: str, directory: str) -> tuple[str, str]:
    """(name, description) from a SKILL.md's frontmatter; ValueError when missing or invalid for this directory."""
    if not text.startswith("---\n"):
        raise ValueError(f"{directory}/SKILL.md must start with '---' frontmatter")
    fields: dict[str, str] = {}
    for line in text[4:].split("\n"):
        if line.rstrip() == "---":
            break
        key, sep, value = line.partition(":")
        if sep and key in ("name", "description"):
            fields[key] = value.strip()
    else:
        raise ValueError(f"{directory}/SKILL.md frontmatter has no closing '---'")
    name, description = fields.get("name", ""), fields.get("description", "")
    if not name or not description:
        raise ValueError(f"{directory}/SKILL.md frontmatter needs name and description")
    if name != directory:
        raise ValueError(f"{directory}/SKILL.md name {name!r} differs from its directory")
    if len(name) > 64 or not SKILL_NAME.fullmatch(name):
        raise ValueError(f"{directory}/SKILL.md name {name!r} is not a valid skill name")
    if len(description) > 1024:
        raise ValueError(f"{directory}/SKILL.md description is over 1024 characters")
    return name, description


def write_agent_skills(live_dir: Path, source: Path) -> None:
    """Copy each source/agent-skills/<name>/SKILL.md to live/agent-skills/ and write index.json listing them; the
    digest is the sha256 of the bytes written to live/."""
    skills = []
    root = source / "agent-skills"
    for folder in sorted(p for p in root.iterdir() if p.is_dir()) if root.is_dir() else []:
        skill = folder / "SKILL.md"
        if not skill.is_file():
            continue
        text = skill.read_text("utf-8")
        name, description = skill_frontmatter(text, folder.name)
        target = live_dir / "agent-skills" / name / "SKILL.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        write_if_changed(target, text)
        skills.append({"name": name, "type": "skill-md", "description": description,
                       "url": f"/.well-known/agent-skills/{name}/SKILL.md",
                       "digest": "sha256:" + hashlib.sha256(target.read_bytes()).hexdigest()})
    if skills:
        index = {"$schema": SKILLS_SCHEMA, "skills": skills}
        write_if_changed(live_dir / "agent-skills" / "index.json", json.dumps(index, indent=2) + "\n")
