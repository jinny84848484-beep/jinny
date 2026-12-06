"""Date fencing for deliberately triggered next-day production.

This module makes no requests. A manual recovery is never a replay of an old
cron event: it is bound to one explicit, still-eligible release date.
"""

import datetime as dt
import re
from zoneinfo import ZoneInfo

SEOUL = ZoneInfo("Asia/Seoul")


class ReleaseSlotUnavailable(RuntimeError):
    """The intended release window is unknown or closed; don't open production."""


def manual_release_date(value, now, environment, *, earliest, latest):
    if (environment.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
            or environment.get("GITHUB_REF") != "refs/heads/main"):
        raise ReleaseSlotUnavailable("Dated recovery requires a manual dispatch on main")
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ReleaseSlotUnavailable("Set target_release_date to an explicit YYYY-MM-DD KST date")
    try:
        target = dt.date.fromisoformat(value)
    except ValueError:
        raise ReleaseSlotUnavailable("target_release_date is not a valid calendar date") from None
    if now.tzinfo is None or now.utcoffset() is None:
        raise ReleaseSlotUnavailable("Recovery clock is missing its time zone")
    now = now.astimezone(SEOUL)
    if target != now.date() + dt.timedelta(days=1):
        raise ReleaseSlotUnavailable("Target is not tomorrow in KST; no date rollover")
    if not earliest <= now.time() <= latest:
        raise ReleaseSlotUnavailable("Prior-day production window is closed; no automatic rollover")
    return target
