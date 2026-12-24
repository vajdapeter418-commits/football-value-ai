"""Illustrative warm execution, UTC slots, five minutes until autosuspend."""
from datetime import datetime, timedelta, timezone

from goal_radar.cadence import next_check
from goal_radar.core import BUD


def estimate(hours):
    start = datetime(2027, 2, 27, 5, tzinfo=timezone.utc)
    end = start + timedelta(days=1)
    fixtures = [start.replace(hour=h) for h in hours]
    due = discovery = start
    day = None
    awake = set()
    calls = 0
    for minute in range(1440):
        slot = start + timedelta(minutes=minute)
        if slot < due:
            continue
        calls += 1
        awake.update(range(minute, minute + 5))
        if slot >= discovery or day != slot.astimezone(BUD).date():
            day = slot.astimezone(BUD).date()
            discovery = slot + timedelta(hours=1)
        due = next_check(slot, end, discovery, fixtures, True)
    return calls, len(awake), len(awake) / 240


if __name__ == '__main__':
    for hours in ([], [16], list(range(10, 23))):
        print(len(hours), estimate(hours))
