"""One-shot Phase 1 check: run during live games.

    uv run python scripts/verify_live_props.py                 # NBA + NFL, The Odds API
    uv run python scripts/verify_live_props.py -s nfl          # one sport
    uv run python scripts/verify_live_props.py --provider sportsgameodds

Same as `uv run earlyluck verify`; see `--help` for options.
"""

import sys

from earlyluck.cli import app

if __name__ == "__main__":
    sys.argv.insert(1, "verify")
    app()
