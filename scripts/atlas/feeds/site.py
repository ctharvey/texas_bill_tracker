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


# Page titles (issue #55) say "Texas" and the session's year, the words people search with: "Texas HB 1001 (2027)".
SESSION_YEAR = "2027"  # The 90th Legislature's regular session (src/core/head.js SESSION_YEAR).
_RELATING_TO = re.compile(r"^relating to\s+(?:(?:a|an|the)\s+)?", re.I)
# Words a section heading keeps in capitals: no vowels (an initialism such as "DPS") or a Roman numeral ("IV").
_KEEP_CAPS = re.compile(r"[^AEIOUY]+|(?=[IVX]{2})X{0,3}(?:IX|IV|V?I{0,3})")


def bill_subject(caption: str) -> str:
    """A caption as a title's subject: "Relating to a mental health leave policy." -> "Mental health leave policy"."""
    text = _RELATING_TO.sub("", " ".join(str(caption or "").split())).rstrip(".").strip()
    return text[:1].upper() + text[1:] if text else "No caption available"


def sentence_case(heading: str) -> str:
    """An all-capitals section heading in sentence case: "ASSAULT BY THE STATE OF TEXAS" -> "Assault by the state of
    Texas". Headings already in mixed case are left as they are."""
    text = " ".join(str(heading or "").split())
    if not text or any(c.islower() for c in text):
        return text
    text = re.sub(r"[A-Z]+(?:['’][A-Z]+)*",
                  lambda m: m.group() if _KEEP_CAPS.fullmatch(m.group()) else m.group().lower(), text)
    text = re.sub(r"\btexas\b", "Texas", re.sub(r"\bunited states\b", "United States", text))
    return re.sub(r"[a-z]", lambda m: m.group().upper(), text, count=1)


# Crawlers that read the share page as a page: its script must not send them to the app (whose canonical is the home
# page). Any user agent saying bot, crawler or spider, as search engines' renderers do.
_CRAWLER_JS = r"/bot|crawl|spider|slurp|Google-InspectionTool|BingPreview/i"
