"""Seoul business hours for the Mac order worker."""
from datetime import datetime
from zoneinfo import ZoneInfo

import holidays

SEOUL = ZoneInfo('Asia/Seoul')


def slots(weekday):
    end = 12 if weekday == 5 else 16
    return [] if weekday == 6 else range(480, end * 60 + 1, 10)


def open_now(at=None):
    at = (at or datetime.now(SEOUL)).astimezone(SEOUL)
    times = slots(at.weekday())
    return bool(times and times[0] <= at.hour * 60 + at.minute <= times[-1]
                and at.date() not in holidays.KR(years=at.year, observed=True))


def calendar():
    return [dict(Weekday=d + 1, Hour=m // 60, Minute=m % 60)
            for d in range(6) for m in slots(d)]
