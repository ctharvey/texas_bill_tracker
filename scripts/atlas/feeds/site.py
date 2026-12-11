"""Site constants and small page helpers every feed and page module shares."""
from __future__ import annotations

import re


BILL_ID = re.compile(r"(HB|SB|HJR|SJR|HCR|SCR|HR|SR)[1-9]\d{0,4}")
SITE = "https://billatlas.org/"
# Browser-bar colour for the redirect pages: the default theme's sidebar colour, as index.html (tests/theme.test.mjs).
THEME_COLOR = "#e9e1d0"


SHARE_TITLE_MAX, SHARE_DESCRIPTION_MAX = 70, 200


SITE_CARD = "social-card.png"


def bill_number(bill_id: str) -> str:
    return re.sub(r"^(HJR|SJR|HCR|SCR|HB|SB|HR|SR)", r"\1 ", bill_id)


def clip(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    cut = text[:limit - 1].rsplit(" ", 1)[0] or text[:limit - 1]
    return cut.rstrip(" ,;:") + "…"


# Meta descriptions. Search results show about 155-160 characters, and Bing flags a page whose description is short
# or the same as another page's. Every page's description names the page itself (its bill, member, law or list) and
# fills the room with that page's own facts; nothing generic.
DESCRIPTION_MAX, DESCRIPTION_MIN = 160, 120


def _text(value: object) -> str:
    return " ".join(str(value or "").split())


def first_fit(*candidates: str, limit: int = DESCRIPTION_MAX) -> str:
    """The first candidate (most facts first) that fits in limit, else the last one clipped."""
    texts = [t for t in (_text(c) for c in candidates) if t]
    for text in texts:
        if len(text) <= limit:
            return text
    return clip(texts[-1], limit) if texts else ""


def describe(*parts: str, fill: str = "", limit: int = DESCRIPTION_MAX) -> str:
    """A description from sentences in order: the first always, each later one only while the whole fits, so an
    optional fact drops out instead of the text being cut mid-sentence. Under DESCRIPTION_MIN, `fill` (one more of the
    page's own facts) is added, clipped to the room left."""
    out = ""
    for part in (_text(p) for p in parts):
        if not part:
            continue
        if not out:
            out = part
        elif len(out) + 1 + len(part) <= limit:
            out += " " + part
    fill = _text(fill)
    if fill and out and len(out) < DESCRIPTION_MIN and limit - len(out) - 1 >= 40:
        out += " " + clip(fill, limit - len(out) - 1)
    return clip(out, limit)


def fit_list(build, names: list[str], shown: int = 6, limit: int = DESCRIPTION_MAX) -> str:
    """build(listed) for the longest list of names that keeps the result in limit: "HB 1, HB 2 and 3 more". A list
    build leaves out (describe drops a part that does not fit) does not count as fitting."""
    total, text = len(names), ""
    for n in range(min(shown, total), 0, -1):
        listed = ", ".join(names[:n]) + (f" and {total - n} more" if total > n else "")
        text = build(listed)
        if len(text) <= limit and listed in text:
            return text
    return clip(text or build(""), limit)


def named(label: str, name: str, rest: str, limit: int = DESCRIPTION_MAX) -> str:
    """"Penal Code § 46.06: Unlawful Sale of Firearms. <rest>": the label always, the name clipped to the room rest
    leaves (dropped when under 12 characters would be left), so the facts in rest are never the part cut."""
    label, name, rest = _text(label), _text(name), _text(rest)
    room = limit - len(label) - len(rest) - 4  # ": ", "." and " "
    if name and room >= 12:
        name = clip(name, room)
        return f"{label}: {name}{'' if name.endswith('…') else '.'} {rest}"
    return clip(f"{label}. {rest}", limit)


_SMALL_WORDS = {"of", "and", "the", "for", "to", "in", "by", "or", "a", "an", "on", "with", "under", "from", "as", "at"}


def title_case(heading: str) -> str:
    """"WEAPONS" -> "Weapons", "OFFENSES AGAINST THE PERSON" -> "Offenses Against the Person"."""
    words = re.sub(r"\s+", " ", heading or "").strip().split(" ")
    return " ".join(w.lower() if i and w.lower() in _SMALL_WORDS else re.sub(r"[A-Za-z]+", lambda m: m.group(0).capitalize(), w)
                    for i, w in enumerate(words) if w)


# Crawlers that read the share page as a page: its script must not send them to the app (whose canonical is the home
# page). Any user agent saying bot, crawler or spider, as search engines' renderers do.
_CRAWLER_JS = r"/bot|crawl|spider|slurp|Google-InspectionTool|BingPreview/i"
