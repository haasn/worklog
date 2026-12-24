"""Local calendar periods, including days with a transition at midnight."""

import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

CALENDAR = {'year': 4, 'month': 7, 'day': 10}
_DAY = timedelta(days=1)
_HOUR = timedelta(hours=1)
_TICK = timedelta(microseconds=1)


def next_date(day: date, dimension: str) -> date:
    if dimension == 'year':
        return date(day.year + 1, 1, 1)
    if dimension == 'month':
        return date(day.year + (day.month == 12), day.month % 12 + 1, 1)
    return day + _DAY


def parse_date(value: str, prefix: bool = False) -> date:
    if not re.fullmatch(r'[0-9]{4}(?:-[0-9]{2}){0,2}', value) or (not prefix and len(value) != 10):
        raise ValueError(f'invalid report date: {value!r}')
    return date.fromisoformat(value + '-01' * (2 - value.count('-')))


def midnight(day: date, zone: ZoneInfo) -> datetime:
    local = datetime.combine(day, time.min, zone)
    first = local.astimezone(UTC)
    other = local.replace(fold=1).astimezone(UTC)
    if first <= other:
        return first
    # A missing midnight brackets the forward transition, which can straddle midnight.
    while first - other > _TICK:
        middle = other + (first - other) // 2
        if middle.astimezone(zone).date() < day:
            other = middle
        else:
            first = middle
    return first


def calendar_slices(start: datetime, end: datetime, zone: ZoneInfo,
                     dimension: str | None) -> Iterator[tuple[str, timedelta]]:
    if dimension is None:
        yield '', end - start
        return
    if dimension == 'hour':
        # Counted from midnight, as an hour can be missing or repeated. The UTC offset tells those apart.
        first = midnight(start.astimezone(zone).date(), zone)
        hour = first + (start - first) // _HOUR * _HOUR
        while start < end:
            boundary = min(end, hour + _HOUR)
            yield hour.astimezone(zone).isoformat(timespec='minutes'), boundary - start
            start = hour = boundary
        return
    day = start.astimezone(zone).date()
    while start < end:
        following = next_date(day, dimension)
        boundary = min(end, midnight(following, zone))
        if boundary > start:
            yield day.isoformat(), boundary - start
            start = boundary
        day = following
