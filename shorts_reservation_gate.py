"""Gate scheduled Actions on native reservation evidence, not a clean process exit."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
import os
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo

VERIFIED = frozenset({"reserved", "reserved_existing", "reserved_external_existing"})
COMMON = {"reserved", "reserved_existing", "before_window", "prior_day_window_closed", "slot_unidentified"}
OUTCOMES = {
    "ojirap": COMMON | {"owner_viewpoint_pending", "draft_preview_only",
                        "partial_or_no_reservation"},
    "kitchen": COMMON | {"reserved_external_existing", "held", "narration_budget_deferred", "unverified"},
}
KITCHEN_WARNING = "::warning title=World Kitchen reservation not verified::"
STATUS = re.compile(
    r"shorts_result channel=(ojirap|kitchen) release_date=(unknown|[0-9]{4}-[0-9]{2}-[0-9]{2}) "
    r"outcome=([a-z_]+)"
)
MAX_BYTES = 65536
UNVERIFIED_EXIT = 78
SEOUL = ZoneInfo("Asia/Seoul")


def read_result(lines, channel):
    """Return one allowlisted status. Conflicting, malformed, or missing evidence fails closed."""
    found = []
    for line in lines:
        if channel == "kitchen" and line.startswith(KITCHEN_WARNING):
            line = line[len(KITCHEN_WARNING):]
        if not line.startswith("shorts_result "):
            continue
        match = STATUS.fullmatch(line)
        if not match:
            return None
        actual_channel, target, result = match.groups()
        if actual_channel != channel or result not in OUTCOMES[channel]:
            return None
        if target == "unknown":
            if result != "slot_unidentified":
                return None
        else:
            try:
                date.fromisoformat(target)
            except ValueError:
                return None
        found.append((target, result))
    return found[0] if len(found) == 1 else None


def check_result(channel, path, *, summary=None, now=None):
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        result = read_result(raw.decode("utf-8").splitlines(), channel) if len(raw) <= MAX_BYTES else None
    except (OSError, UnicodeError):
        result = None
    target, outcome = result or ("unknown", "missing_or_invalid_evidence")
    if outcome in VERIFIED:
        at = (now or datetime.now(SEOUL)).astimezone(SEOUL)
        # 2026-12-10: an overnight run may reserve the same morning's 08:00 slot.
        on_time = {(at.date() + timedelta(days=1)).isoformat()}
        if at.hour < 8:
            on_time.add(at.date().isoformat())
        if target not in on_time:
            # Do not undo the native booking: just reject it as on-time evidence.
            outcome = "reservation_outside_prior_day"
    verified = result is not None and target != "unknown" and outcome in VERIFIED
    status = "verified" if verified else "not_verified"
    # All displayed values are fixed strings or an exact validated ISO date.
    line = f"Reservation gate: {channel} | KST release: {target} | {status} | {outcome}"
    if summary:
        try:
            with open(summary, "a", encoding="utf-8") as stream:
                stream.write("### " + line + "\n")
        except OSError:
            print("::warning title=Shorts reservation status::Could not write job summary.")
    print(line if verified else "::error title=No verified Shorts reservation::" + line, flush=True)
    return 0 if verified else UNVERIFIED_EXIT


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=tuple(OUTCOMES), required=True)
    parser.add_argument("--results", type=Path, required=True)
    args = parser.parse_args(argv)
    return check_result(args.channel, args.results, summary=os.environ.get("GITHUB_STEP_SUMMARY"))


if __name__ == "__main__":
    sys.exit(main())
