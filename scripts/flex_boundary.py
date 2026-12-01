"""The one place the review pipeline meets cth.flex (--transport flex).

Entry point only (units and operators run this path); the code is in atlas/llm/flex_boundary.py."""
from atlas.llm.flex_boundary import main


if __name__ == "__main__":
    raise SystemExit(main())
