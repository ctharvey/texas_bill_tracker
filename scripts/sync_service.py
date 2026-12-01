"""Private sync links for Texas Bill Atlas: carry a watchlist and filters across devices with no accounts.

The code is in atlas/service.py; this entry keeps the script path, `import sync_service` and every name."""
from __future__ import annotations

from atlas.service import (
    ALLOWED_ORIGINS, App, BOOL_FILTERS, DAILY_CREATES, DAY, DISCARD_LIMIT, DISCARD_SECONDS, FEED_ITEMS, FEED_RE,
    KEY_RE, LIMITS, MAX_BILLS, MAX_BODY, MAX_FOLLOWS, MAX_LISTS, MAX_SEARCHES, OPTIONAL_SECTIONS, RETENTION_SECONDS,
    RateLimiter, Rejected, Reviews, SEARCH_FILTER_BYTES, SEARCH_ID, SEARCH_PATHS, SORT_NAME, Server, Snapshot, Store,
    TEXT_FILTERS, THEME_ID, clean_data, clean_filters, key_hash, main, make_handler, merge_data, rate_key, view_data,
    view_key_for, watchlist_feed
)  # noqa: F401


if __name__ == "__main__":
    raise SystemExit(main())
