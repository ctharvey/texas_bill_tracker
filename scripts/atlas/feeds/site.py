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


# Crawlers that read the share page as a page: its script must not send them to the app (whose canonical is the home
# page). Any user agent saying bot, crawler or spider, as search engines' renderers do.
_CRAWLER_JS = r"/bot|crawl|spider|slurp|Google-InspectionTool|BingPreview/i"
