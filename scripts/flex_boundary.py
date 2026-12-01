"""The one place the review pipeline meets cth.flex (--transport flex).

The code is in atlas/llm/flex_boundary.py; this entry keeps the script path, `import flex_boundary` and every name.
Import atlas.llm.flex_boundary itself to patch a name: a patch on this module does not reach its calls."""
from __future__ import annotations

from atlas.llm.flex_boundary import (
    CRASH_HOLD_LIMIT, DAY_S, FlexBoundary, HELD_DAY_LIMIT, HELD_LIMIT, HELD_WINDOW_S, LEDGER_ZONE, LUNA_RATES,
    MAX_REQUEST_BYTES, STRANDED, TEXAS_POLICY, UnpricedResponse, _PrepareOnly, _SAME_NAME, _VENDOR, _default_openai,
    main, translate
)  # noqa: F401


# Last, so the CLI sees every module-level name (it once ran before _default_openai existed: NameError).
if __name__ == "__main__":
    raise SystemExit(main())
