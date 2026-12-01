"""Private, budgeted Luna classification and targeted review; never publishes results.

Entry point only (units and operators run this path); the code is in atlas/review/worker.py."""
from atlas.review.worker import main


if __name__ == "__main__":
    main()
