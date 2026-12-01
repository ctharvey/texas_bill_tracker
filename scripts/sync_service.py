"""Private sync links for Texas Bill Atlas: carry a watchlist and filters across devices with no accounts.

Entry point only (units and operators run this path); the code is in atlas/service.py."""
from atlas.service import main


if __name__ == "__main__":
    raise SystemExit(main())
