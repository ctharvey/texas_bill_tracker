"""Share pages (live/share/<ID>.html), link-preview cards, bill art and IndexNow pings."""
from __future__ import annotations

from collections import Counter
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from zoneinfo import ZoneInfo
from xml.sax.saxutils import escape

import pages
import page_head
from atlas.paths import SCRIPTS_DIR
from atlas.feeds.site import (
    BILL_ID, SESSION_YEAR, SHARE_DESCRIPTION_MAX, SHARE_TITLE_MAX, SITE, SITE_CARD, THEME_COLOR, _CRAWLER_JS,
    bill_number, bill_subject, clip, describe, first_fit
)
from atlas.feeds.write import _write_page, write_if_changed
from atlas.feeds.badges import embed_html
from atlas.feeds.statutes.parse import _latest_text, plain_text
from atlas.feeds.members import bill_member_paths
from atlas.feeds.ranges import range_key, range_label, range_path


# ---------------------------------------------------------------------------------------------------------------
# Share pages: live/share/<ID>.html, served at /bill/<ID>. Link-preview crawlers (Discord, Facebook, X, Slack) drop
# the #fragment of a bill's app address, so each bill needs a real page carrying its own tags. People are sent on to
# the bill in the app; crawlers don't run scripts, so they keep the tags.
_SHARE_NAME = re.compile(r"(" + BILL_ID.pattern + r")\.html")


def load_headlines(path: Path | None) -> dict[str, str]:
    """Luna's "In brief" lines (texas-bill-luna-extras-v1) keyed by bill id; anything unreadable means none."""
    try:
        data = json.loads(path.read_text("utf-8")) if path else None
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("format") != "texas-bill-luna-extras-v1" or not isinstance(data.get("bills"), dict):
        return {}
    return {k: " ".join(v["headline"].split()) for k, v in data["bills"].items()
            if isinstance(v, dict) and isinstance(v.get("headline"), str) and v["headline"].strip()}


LEGISLATION_TYPES = (("HJR", "Joint resolution"), ("SJR", "Joint resolution"), ("HCR", "Concurrent resolution"),
                     ("SCR", "Concurrent resolution"), ("HB", "Bill"), ("SB", "Bill"), ("HR", "Resolution"), ("SR", "Resolution"))
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
BILL_LAWS_MAX = 100  # Law links listed on a bill page, and carried in its JSON-LD.


_EFFECTIVE = re.compile(r"^(?:\d{1,2}/\d{1,2}/\d{4}\s+[A-Z]\s+)?effective\s+(?:(immediately)|on\s+(\d{1,2})/(\d{1,2})/(\d{2}|\d{4}))\s*$", re.I)


def legal_force(bill: dict, today: dt.date | None = None) -> str | None:
    """schema.org's legal force of a bill that became law, by its recorded effective date (#41): InForce, or NotInForce
    until that day. None for every other bill, and where the record gives no day ("See remarks for effective date")."""
    if bill.get("status") != "Enacted":
        return None
    lines = [bill.get("last_action"), *reversed(bill.get("actions") if isinstance(bill.get("actions"), list) else [])]
    found = next(filter(None, (_EFFECTIVE.match(str(line or "").strip()) for line in lines)), None)
    if not found:
        return None
    if found[1]:
        return "InForce"
    try:
        day = dt.date(int(found[4]) + (2000 if len(found[4]) == 2 else 0), int(found[2]), int(found[3]))
    except ValueError:
        return None
    return "InForce" if day <= (today or dt.datetime.now(ZoneInfo("America/Chicago")).date()) else "NotInForce"


def legislation_jsonld(bill: dict, site: str = SITE, laws: list[tuple[str, str, str]] | None = None,
                       today: dt.date | None = None) -> dict:
    """schema.org Legislation for search engines: the official record only (no AI text), with where to check it.
    laws: the (url path, label, kind) law links the page shows (bill_law_links), carried as legislationChanges, the
    same ones and no others; each is identified as its own law page identifies itself."""
    bill_id = bill["id"]
    caption = " ".join(str(bill.get("caption") or bill.get("title") or "").split())
    official = f"https://capitol.texas.gov/BillLookup/History.aspx?LegSess=90R&Bill={bill_id}"
    data = {"@context": "https://schema.org", "@type": "Legislation", "name": f"{bill_number(bill_id)}: {caption}" if caption else bill_number(bill_id),
            "legislationIdentifier": bill_number(bill_id),
            "legislationType": next((kind for prefix, kind in LEGISLATION_TYPES if bill_id.startswith(prefix)), "Bill"),
            "legislationJurisdiction": {"@type": "AdministrativeArea", "name": "Texas"},
            "legislationResponsible": {"@type": "GovernmentOrganization", "name": "Texas Legislature", "url": "https://capitol.texas.gov/"},
            "inLanguage": "en", "url": f"{site}bill/{bill_id}", "sameAs": official, "isBasedOn": official,
            "publisher": {"@type": "Organization", "name": "Texas Bill Atlas", "url": site}}
    if caption:
        data["description"] = caption
    if DAY_RE.match(str(bill.get("filed_at") or "")):
        data["dateCreated"] = bill["filed_at"]
    if DAY_RE.match(str(bill.get("last_action_date") or "")):
        data["dateModified"] = bill["last_action_date"]
    authors = [str(a) for a in bill.get("authors") or [] if str(a).strip()]
    if authors:
        data["author"] = [{"@type": "Person", "name": a} for a in authors]
    subjects = [str(s) for s in bill.get("subjects") or [] if str(s).strip()]
    if subjects:
        data["keywords"] = subjects
    versions = [v for v in bill.get("text_versions") or [] if re.fullmatch(r"[A-Za-z0-9]{1,8}", str(v.get("code") or ""))]
    if versions:
        latest = versions[-1]
        data["workExample"] = {"@type": "LegislationObject", "name": str(latest.get("name") or latest["code"]),
                               "encodingFormat": "text/markdown", "contentUrl": f"{site}live/text/{bill_id}/{latest['code']}.md",
                               "legislationLegalValue": "https://schema.org/UnofficialLegalValue"}
    if force := legal_force(bill, today):
        data["legislationLegalForce"] = f"https://schema.org/{force}"
    shown = (laws or [])[:BILL_LAWS_MAX]
    if shown:
        data["legislationChanges"] = [{"@type": "Legislation", "legislationIdentifier": label, "url": f"{site}{path}"}
                                      for path, label, _kind in shown]
    return data  # page_head.jsonld_script escapes "<" for the page.


SHARE_TEXT_MAX = 3000  # Characters of official text shown on a share page; the rest is a link to our full copy.
AGENT_SITE = "https://agent.billatlas.org/"


def _names(value: object) -> list[str]:
    return [str(v).strip() for v in value if str(v).strip()] if isinstance(value, list) else []


def bill_description(bill: dict, caption: str, headline: str | None = None) -> str:
    """"HB 5 by Rep. Smith · Filed Nov 12, 2026. AI summary: ..." The number, authors and stage are the official record;
    an AI-written line is labelled as one, and without one the official caption follows. Facts drop out, stage first,
    when the line would not fit."""
    number = bill_number(bill["id"])
    authors = _names(bill.get("authors"))
    if not authors and isinstance(bill.get("author"), str) and not bill["author"].startswith("Author not"):
        authors = [n.strip() for n in bill["author"].split("|") if n.strip()]  # As the app's memberNames.
    authors = list(dict.fromkeys(authors))
    house = bill["id"].startswith("H")
    if not authors:
        by = ""
    elif len(authors) == 1:
        by = f" by {'Rep.' if house else 'Sen.'} {authors[0]}"
    elif len(authors) == 2:
        by = f" by {'Reps.' if house else 'Sens.'} {authors[0]} and {authors[1]}"
    else:
        by = f" by {'Rep.' if house else 'Sen.'} {authors[0]} and {len(authors) - 1} others"
    status = " ".join(str(bill.get("status") or "").split())
    filed = _long_date(bill.get("filed_at"))
    stage = f"{status} {filed}" if status == "Filed" and filed else status
    core = f"AI summary: {headline}" if headline else caption
    text = first_fit(f"{number}{by} · {stage}. {core}" if stage else "", f"{number}{by}. {core}", f"{number}. {core}")
    # A short AI line leaves room for the official caption, which the title may have clipped.
    return describe(text, fill=f"Official caption: {caption}") if headline else text


def share_text_html(markdown: str, limit: int = SHARE_TEXT_MAX) -> tuple[str, bool]:
    """Our Markdown copy of the bill text as simple HTML, cut at a line once `limit` characters are shown.
    Returns (html, cut). Everything is escaped; only the bill's own <ins>/<del> marks are kept."""
    parts, shown = [], 0
    lines = [line.strip() for line in markdown.splitlines() if line.strip()]
    if lines and lines[0].startswith("# "):
        lines = lines[1:]  # "# HB 309 - Introduced": the page has its own heading.
    for index, line in enumerate(lines):
        if shown >= limit:
            return "\n".join(parts), True
        heading = line.startswith("#")
        text = re.sub(r"\\(.)", r"\1", line.lstrip("#").strip())
        body = escape(text)
        for tag in ("ins", "del"):
            body = body.replace(f"&lt;{tag}&gt;", f"<{tag}>").replace(f"&lt;/{tag}&gt;", f"</{tag}>")
        parts.append(f"<h3>{body}</h3>" if heading else f"<p>{body}</p>")
        shown += len(plain_text(text))
    return "\n".join(parts), False



def share_body(bill: dict, site: str, headline: str | None, text: tuple[dict, str] | None, in_app: bool = False,
               groups: list[tuple[str, str, str]] | None = None,
               member_paths: dict[tuple[str, str], str] | None = None,
               laws: list[tuple[str, str, str]] | None = None,
               guides: list[tuple[str, str]] | None = None) -> str:
    """The share page's visible content: the official record, a labelled AI line, the start of the bill text, links.
    in_app: the page is inside the site shell, where the app takes it over, so it has no "Open in" link.
    groups: (kind, key, name) of the topic and agency pages that list this bill (bill_groups), linked when given.
    member_paths: (field, name) -> member page path (bill_member_paths); laws: (url path, label, kind) of the law
    pages this bill changes (bill_law_links), listed up to BILL_LAWS_MAX. guides: (slug, title) of the guides listing
    this bill (bill_guides), linked when given."""
    bill_id = bill["id"]
    caption = " ".join(str(bill.get("caption") or bill.get("title") or "No caption available").split())
    official = f"https://capitol.texas.gov/BillLookup/History.aspx?LegSess=90R&Bill={bill_id}"
    a = lambda value: escape(value, {'"': "&quot;"})
    facts = [("Session", "90th Texas Legislature, Regular Session")]
    if bill.get("status"):
        facts.append(("Status", str(bill["status"])))
    if _long_date(bill.get("filed_at")):
        facts.append(("Filed", _long_date(bill["filed_at"])))
    if bill.get("last_action"):
        facts.append(("Most recent action", str(bill["last_action"])))
    facts = [(k, escape(v)) for k, v in facts]
    for key, label in (("authors", "Authors"), ("coauthors", "Coauthors"), ("sponsors", "Sponsors"), ("cosponsors", "Cosponsors")):
        if _names(bill.get(key)):
            facts.append((label, ", ".join(
                f'<a href="{a(f"{site}{member_paths[key, n]}")}">{escape(n)}</a>' if (key, n) in (member_paths or {})
                else escape(n) for n in _names(bill.get(key)))))
    if _names(bill.get("subjects")):
        facts.append(("Official subjects", escape("; ".join(_names(bill.get("subjects"))))))
    rows = "\n".join(f"<dt>{escape(k)}</dt><dd>{v}</dd>" for k, v in facts)
    out = [f"<h1>{escape(bill_number(bill_id))}: {escape(caption)}</h1>",
           *([] if in_app else
             [f'<p><a href="{a(f"{site}#bill?id={bill_id}")}">Open {escape(bill_number(bill_id))} in Texas Bill Atlas</a></p>']),
           f"<dl>\n{rows}\n</dl>"]
    if headline:
        out.append(f"<p><strong>AI summary (not official):</strong> {escape(headline)}</p>")
    for kind, label in (("topic", "Topics"), ("agency", "Agencies it could affect (possible, not confirmed)")):
        found = [f'<a href="{a(f"{site}{k}/{key}")}">{escape(name)}</a>' for k, key, name in groups or [] if k == kind]
        if found:
            out.append(f"<p><strong>{label}:</strong> {', '.join(found)}. From AI review or caption rules.</p>")
    for slug, title in guides or []:
        out.append(f'<p class="guide-link">Part of the guide <a href="{a(f"{site}guide/{slug}")}">{escape(title)}</a></p>')
    if laws:
        items = "\n".join(f'<li>{escape(kind)} <a href="{a(f"{site}{path}")}">{escape(label)}</a></li>'
                          for path, label, kind in laws[:BILL_LAWS_MAX])
        out += ["<h2>Laws this bill changes</h2>", f"<ul>\n{items}\n</ul>"]
        if len(laws) > BILL_LAWS_MAX:
            out.append(f"<p>and {len(laws) - BILL_LAWS_MAX} more.</p>")
    links = []
    if text:
        version, markdown = text
        name = str(version.get("name") or version["code"])
        full = f"{site}live/text/{bill_id}/{version['code']}.md"
        body, cut = share_text_html(markdown)
        out += [f"<h2>Bill text ({escape(name)})</h2>", body]
        if cut:
            out.append(f'<p>The text continues: <a href="{a(full)}">full text of {escape(bill_number(bill_id))}</a>.</p>')
        links.append(f'<li><a href="{a(full)}">Full bill text ({escape(name)}), Markdown copy of the official file</a></li>')
    links += [f'<li><a href="{a(f"{AGENT_SITE}bills/{bill_id}.md")}">Record, history and review for AI agents</a></li>',
              f'<li><a href="{a(official)}">Official bill history on Texas Legislature Online</a></li>']
    key = range_key(bill_id) if in_app else None  # The bill-number pages exist only inside the shell.
    if key:
        out.append(f'<p>More bills by number: <a href="{a(f"{site}{range_path(key)}")}">{escape(range_label(key))}</a>'
                   f' · <a href="{a(f"{site}bills")}">all bills by number</a>.</p>')
    out += ["<h2>Links</h2>", "<ul>\n" + "\n".join(links) + "\n</ul>",
            *embed_html(bill_id, caption if caption != "No caption available" else "", site),
            "<p>Texas Bill Atlas is an independent research tool, not an official state website.</p>"]
    return "\n".join(out)


def share_page(bill: dict, site: str = SITE, headline: str | None = None, image_v: str | None = None,
               text: tuple[dict, str] | None = None, shell: str | None = None,
               groups: list[tuple[str, str, str]] | None = None,
               member_paths: dict[tuple[str, str], str] | None = None,
               laws: list[tuple[str, str, str]] | None = None,
               guides: list[tuple[str, str]] | None = None) -> str:
    """The page at /bill/<ID>, served to everyone. With the deployed shell (scripts/pages.py) it is the whole site page
    and the app takes it over in place. Without one (no release has published it yet) it is the standalone page, whose
    script sends people to the app at the site root and lets crawlers stay."""
    bill_id = bill["id"]
    caption = " ".join(str(bill.get("caption") or bill.get("title") or "No caption available").split())
    url, target = f"{site}bill/{bill_id}", f"{site}#bill?id={bill_id}"
    title = clip(f"Texas {bill_number(bill_id)} ({SESSION_YEAR}): {bill_subject(caption)}", SHARE_TITLE_MAX)
    description = bill_description(bill, caption, headline)
    # The bill's own card once the drawer has made it (the version in the URL is the one on disk), else the site card.
    image = f"{site}live/og/{bill_id}.png?v={image_v}" if image_v else f"{site}{SITE_CARD}"
    image_alt = clip(f"{bill_number(bill_id)}: {caption}", SHARE_DESCRIPTION_MAX) if image_v else "Texas Bill Atlas"
    # Previews are cached under og:url, so a redrawn card gets a new one; the app's Share button copies the same
    # /bill/<ID>?c=<version> address. The canonical link stays plain for search engines.
    og_url = f"{url}?c={image_v}" if image_v else url
    markdown = f'<link rel="alternate" type="text/markdown" href="{page_head.attr(f"{AGENT_SITE}bills/{bill_id}.md")}">'
    # Inside the shell the bill-number pages exist (ranges.py), so the trail runs through its range of 100.
    key = range_key(bill_id) if shell is not None else None
    trail = ([("Bills by number", f"{site}bills"), (range_label(key), f"{site}{range_path(key)}")] if key
             else [("Bill explorer", f"{site}explorer")])
    # Only the shell page lists the laws (share_body below), so only it states them.
    jsonld = (legislation_jsonld(bill, site, laws if shell is not None else None),
              page_head.breadcrumbs(site, [*trail, (bill_number(bill_id), url)]))
    head_args = dict(title=title, description=description, url=url, image=image, image_alt=image_alt, og_url=og_url,
                     jsonld=jsonld)
    if shell is not None:
        # The shell's head slot also holds the site icons, so the page brings its own.
        head = page_head.head_html(**head_args, links=(markdown,))
        content = f'\n<article class="bill-page static-page" aria-label="Bill details">\n{share_body(bill, site, headline, text, True, groups, member_paths, laws, guides)}\n</article>\n'
        # page-version covers only this bill's part, so a new shell alone is not a change to submit to IndexNow.
        version = hashlib.sha256((head + content).encode()).hexdigest()[:12]
        return pages.render_page(shell, head=f'{head}<meta name="page-version" content="{version}">',
                                 content=content, view=f"bill:{bill_id}")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="{THEME_COLOR}">
{page_head.head_html(**head_args, links=(markdown, '<link rel="icon" href="/favicon.ico">'), icons=False).strip()}
<script>if(!{_CRAWLER_JS}.test(navigator.userAgent))location.replace({json.dumps(target)})</script>
</head>
<body>
{share_body(bill, site, headline, text)}
</body>
</html>
"""


# Share card images: live/og/<ID>.png, drawn hourly by scripts/build_og.mjs (texas-bill-og.service) from
# live/og/cards.json. Each entry holds the display strings drawn on the card and `v`, a hash of them; the drawer
# redraws a card when `v` changes and lists what it drew in live/og/rendered.json. Official text only.

OG_CARDS_FORMAT, OG_RENDERED_FORMAT = "texas-bill-og-cards-v1", "texas-bill-og-rendered-v1"
OG_REVISION = "c2"  # Bump when the drawn wording changes for every bill (scripts/og_card.mjs layout changes too).
OG_SESSION = "90th Legislature \u00b7 Regular Session"
# Optional per-bill illustrations, scripts/og_art/<ID>.jpg; a card with one is drawn as a poster (og_card.mjs).
OG_ART_DIR = SCRIPTS_DIR / "og_art"


def _long_date(value: object) -> str:
    try:
        day = dt.date.fromisoformat(str(value)[:10])
    except ValueError:
        return ""
    return f"{day:%b} {day.day}, {day.year}"


def subject_labels(subjects: list) -> list[str]:
    """Short chip labels from official subjects ("Family--Juvenile Delinquency" -> "Juvenile Delinquency"): the
    specific part, or the category when the specific part is generic or repeats; all-caps subjects in title case."""
    pairs = []
    for subject in subjects:
        if not isinstance(subject, str) or not subject.strip():
            continue
        text = " ".join(subject.split())
        if text.isupper():
            text = text.title()
        parts = [part.strip() for part in text.split("--") if part.strip()]
        pairs.append((parts[0], parts[-1]))
    tails = Counter(tail for _head, tail in pairs)
    labels = []
    for head, tail in pairs:
        label = head if tail == "General" or tail.startswith("Other") or tails[tail] > 1 else tail
        if label not in labels:
            labels.append(label)
    return labels


def art_version(bill_id: str, art_dir: Path | None = None) -> str | None:
    """Hash of the bill's illustration file, so replacing the art redraws the card; None without one."""
    if not BILL_ID.fullmatch(str(bill_id)):
        return None
    try:
        data = ((art_dir or OG_ART_DIR) / f"{bill_id}.jpg").read_bytes()
    except OSError:
        return None
    return hashlib.sha256(data).hexdigest()[:12]


def card_model(bill: dict, art_dir: Path | None = None) -> dict:
    bill_id = bill["id"]
    authors = [a for a in bill.get("authors") or [] if isinstance(a, str) and a.strip()]
    # `author` joins every author with " | "; the first is the lead author.
    author = (authors[0] if authors else str(bill.get("author") or "").split("|")[0]).strip()
    others = max(0, len(authors) - 1)
    byline = " \u00b7 ".join(part for part in (
        f"Filed {_long_date(bill.get('filed_at'))}" if _long_date(bill.get("filed_at")) else "",
        f"By {author}" + (f" and {others} other{'s' if others > 1 else ''}" if others else "") if author else "",
    ) if part)
    subjects = subject_labels(bill.get("subjects") or [])[:3]
    model = {
        "number": bill_number(bill_id), "chamber": str(bill.get("chamber") or ""),
        "caption": " ".join(str(bill.get("caption") or bill.get("title") or "No caption available").split()),
        "status": str(bill.get("status") or ""), "byline": byline, "subjects": subjects, "session": OG_SESSION,
    }
    art = art_version(bill_id, art_dir)
    if art:  # Only cards with art get the key, so adding art to one bill leaves every other card's `v` alone.
        model["art"] = art
    return model


def card_version(model: dict) -> str:
    text = json.dumps([OG_REVISION, model], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def write_og_cards(snapshot: dict, out_dir: Path) -> tuple[int, bool]:
    """live/og/cards.json for the card drawer; `active` (last action date) orders a capped run and is not drawn."""
    cards = {}
    for bill in snapshot.get("bills") or []:
        if not isinstance(bill, dict) or not BILL_ID.fullmatch(str(bill.get("id", ""))):
            continue
        model = card_model(bill)
        cards[bill["id"]] = {"v": card_version(model), "active": str(bill.get("last_action_date") or ""), **model}
    if not cards:  # A broken snapshot leaves the last good file, so the drawer removes nothing.
        return 0, False
    out_dir.mkdir(parents=True, exist_ok=True)
    text = json.dumps({"format": OG_CARDS_FORMAT, "bills": cards}, ensure_ascii=False, sort_keys=True) + "\n"
    return len(cards), write_if_changed(out_dir / "cards.json", text)


# Bill page banners: live/og/art/<ID>.jpg copies of the illustrations and live/og/art.json (bill -> version, alt
# text). The page shows a banner only while the operator flag in live/site-flags.json has "bill_art_banner": true.
ART_FORMAT = "texas-bill-art-v1"
ART_MAX_BYTES = 2_000_000  # build_og.mjs refuses larger files too
OG_ART_ALT = SCRIPTS_DIR / "og_art_alt.json"


def load_art_alt(path: Path | None) -> dict[str, str]:
    """Bill id -> alt text for its illustration (scripts/og_art_alt.json); anything unreadable means none."""
    try:
        data = json.loads(path.read_text("utf-8")) if path else None
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: " ".join(v.split()) for k, v in data.items()
            if BILL_ID.fullmatch(str(k)) and isinstance(v, str) and v.strip()}


def write_bill_art(out_dir: Path, art_dir: Path | None = None, alt_path: Path | None = None) -> tuple[int, bool]:
    """Copy each scripts/og_art/<ID>.jpg to out_dir/art/ and list them in out_dir/art.json.

    Images are written before the list and stale ones removed after it, so the page never lists a missing image."""
    alts = load_art_alt(alt_path or OG_ART_ALT)
    images = out_dir / "art"
    bills, changed = {}, False
    for source in sorted((art_dir or OG_ART_DIR).glob("*.jpg")):
        if not BILL_ID.fullmatch(source.stem):
            continue
        try:
            data = source.read_bytes()
        except OSError:
            continue
        if len(data) > ART_MAX_BYTES:
            continue
        images.mkdir(parents=True, exist_ok=True)
        target = images / source.name
        try:
            same = target.read_bytes() == data
        except OSError:
            same = False
        if not same:
            handle, temporary = tempfile.mkstemp(dir=images, prefix=".art-")
            try:
                with os.fdopen(handle, "wb") as stream:
                    stream.write(data)
                os.chmod(temporary, 0o644)
                os.replace(temporary, target)
            except BaseException:
                Path(temporary).unlink(missing_ok=True)
                raise
            changed = True
        entry = {"v": hashlib.sha256(data).hexdigest()[:12]}
        if source.stem in alts:
            entry["alt"] = alts[source.stem]
        bills[source.stem] = entry
    out_dir.mkdir(parents=True, exist_ok=True)
    text = json.dumps({"format": ART_FORMAT, "bills": bills}, ensure_ascii=False, sort_keys=True) + "\n"
    changed = write_if_changed(out_dir / "art.json", text) or changed
    for old in images.glob("*.jpg") if images.is_dir() else ():
        if old.stem not in bills:
            old.unlink(missing_ok=True)
            changed = True
    return len(bills), changed


def load_rendered(path: Path | None) -> dict[str, str]:
    """Bill id -> `v` of the card image on disk (live/og/rendered.json); anything unreadable means none."""
    try:
        data = json.loads(path.read_text("utf-8")) if path else None
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("format") != OG_RENDERED_FORMAT or not isinstance(data.get("bills"), dict):
        return {}
    return {k: v for k, v in data["bills"].items()
            if BILL_ID.fullmatch(str(k)) and isinstance(v, str) and re.fullmatch(r"[0-9a-f]{1,64}", v)}


def write_share_pages(snapshot: dict, out_dir: Path, site: str = SITE, headlines: dict[str, str] | None = None,
                      rendered: dict[str, str] | None = None, text_dir: Path | None = None,
                      changed: list[str] | None = None, shell: str | None = None,
                      groups: dict[str, list[tuple[str, str, str]]] | None = None,
                      roster: dict | None = None,
                      laws: dict[str, list[tuple[str, str, str]]] | None = None,
                      guides: dict[str, list[tuple[str, str]]] | None = None) -> tuple[int, int, int]:
    """One share page per bill, rewritten only when it changes; pages for bills no longer in the snapshot removed.
    With text_dir the page shows the start of the bill's latest text; with shell it is built inside the site shell.
    Rewritten pages ("bill/<ID>") are added to `changed`, except pages whose own part (page-version) is unchanged: a
    new shell rewrites every page, but no bill changed. roster links the names it resolves to member pages; laws
    (bill_law_links) lists the law pages each bill changes; guides (bill_guides) links the guides listing each bill."""
    out_dir.mkdir(parents=True, exist_ok=True)
    headlines, rendered, keep = headlines or {}, rendered or {}, set()
    written = unchanged = removed = 0
    for bill in snapshot.get("bills") or []:
        if not isinstance(bill, dict) or not BILL_ID.fullmatch(str(bill.get("id", ""))):
            continue  # Never build a file name from an unexpected id.
        keep.add(f"{bill['id']}.html")
        text = _latest_text(text_dir, bill["id"]) if text_dir else None
        path = out_dir / f"{bill['id']}.html"
        page = share_page(bill, site, headlines.get(bill["id"]), rendered.get(bill["id"]), text, shell,
                          (groups or {}).get(bill["id"]), bill_member_paths(bill, roster) if roster else None,
                          (laws or {}).get(bill["id"]), (guides or {}).get(bill["id"]))
        if _write_page(path, page, f"bill/{bill['id']}", changed):
            written += 1
        else:
            unchanged += 1
    if keep:  # An empty or broken snapshot never empties the folder.
        for path in out_dir.iterdir():
            if _SHARE_NAME.fullmatch(path.name) and path.name not in keep:
                path.unlink(missing_ok=True)
                removed += 1
    return written, unchanged, removed


# IndexNow: tell Bing and the engines sharing its submissions (Yandex, Seznam, Naver, Yep) which pages changed (bills,
# laws, members, topics, agencies, about, today, home), once per run after every page is written.
# The key is public by design; public/<key>.txt at the site root proves the site is ours.
INDEXNOW_KEY = "7b91498ed44f1a3d41b650238bfe5f85"
INDEXNOW_ENDPOINT = "https://api.indexnow.org/indexnow"
INDEXNOW_MAX_URLS = 10000
# Only the server's data run submits: tests, golden runs and local builds never write here.
LIVE_SNAPSHOT = Path("/var/www/html/texas-bill-atlas/live/bills.json")


def _indexnow_rank(path: str) -> int:
    """Bills first, then laws, members, topics and agencies, then the other pages (about, today, home)."""
    return {"bill": 0, "law": 1, "member": 2, "topic": 3, "agency": 3}.get(path.split("/")[0], 4)


def indexnow_payload(paths: list[str], site: str = SITE) -> dict:
    """paths are relative to the site ("bill/HB1", "" for home); ordered by page type, stable, duplicates dropped."""
    from urllib.parse import urlsplit
    ordered = sorted(dict.fromkeys(paths), key=_indexnow_rank)
    return {"host": urlsplit(site).hostname, "key": INDEXNOW_KEY, "keyLocation": f"{site}{INDEXNOW_KEY}.txt",
            "urlList": [f"{site}{path}" for path in ordered[:INDEXNOW_MAX_URLS]]}


def submit_indexnow(paths: list[str], site: str = SITE, opener=None) -> str:
    """POST the changed pages; returns a status line. Never raises: search pings must not fail the data run."""
    if not paths:
        return "nothing changed"
    import urllib.error
    import urllib.request
    payload = indexnow_payload(paths, site)
    request = urllib.request.Request(INDEXNOW_ENDPOINT, data=json.dumps(payload).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json; charset=utf-8"})
    try:
        with (opener or urllib.request.urlopen)(request, timeout=30) as response:
            return f"HTTP {response.status} for {len(payload['urlList'])} pages"
    except urllib.error.HTTPError as error:
        return f"HTTP {error.code} for {len(payload['urlList'])} pages (not accepted)"
    except (urllib.error.URLError, OSError, ValueError) as error:
        return f"failed: {type(error).__name__}"
