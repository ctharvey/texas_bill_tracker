"""Build the 90R member roster: Texas Legislature Online identity joined to Legislative Reference Library history.

The code is in atlas/members.py; this entry keeps the script path, `import sync_members` and every name."""
from __future__ import annotations

from atlas.members import (
    Fetcher, LEGISLATURE, LINK, LRL, OUT, PARTY, ROOT, SESSION_START_YEAR, SUFFIXES, TLO, UA, build, cells,
    elect_entry, load_elect, lrl_rows, main, nickname, same_person, service_years, tlo_roster, tokens
)  # noqa: F401


if __name__ == '__main__':
    raise SystemExit(main())
