"""Daily schedule gate. Standard library only, so the workflow can run it before installing anything.

    python -m pipeline.schedule        # prints why; writes run=true|false to $GITHUB_OUTPUT

GitHub cron is UTC and ignores daylight saving time, so the workflow fires at 09:00 UTC (05:00 EDT)
and 10:00 UTC (05:00 EST) plus a late catch-up. This gate turns every run that comes before 05:00
New York time, or after today's edition is already published, into a no-op.
"""
from __future__ import annotations

import os
import sys

from . import config
from .store import edition_exists
from .util import ET, now_utc


def due() -> tuple[bool, str]:
    now_et = now_utc().astimezone(ET)
    if now_et.hour < config.RUN_HOUR_ET:
        return False, f"it is {now_et:%H:%M} in New York, before {config.RUN_HOUR_ET:02d}:00"
    date = now_et.date().isoformat()
    if edition_exists(date):
        return False, f"the {date} edition is already published"
    return True, f"the {date} edition is due"


def main() -> int:
    ok, why = due()
    print(("run: " if ok else "skip: ") + why)
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"run={'true' if ok else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
