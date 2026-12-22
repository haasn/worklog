"""Summarize already consolidated sessions, without changing their accounting."""

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from fnmatch import fnmatchcase
from fractions import Fraction
from zoneinfo import ZoneInfo

_CALENDAR = {'year': 4, 'month': 7, 'day': 10}
_RAW = {'project', 'branch', 'repository', 'source', 'machine'}
_DAY = timedelta(days=1)
_TICK = timedelta(microseconds=1)


@dataclass(frozen=True)
class _Query:
    zone: ZoneInfo
    start: date | None
    end: date | None
    groups: tuple[str, ...]
    task_id: str | None
    filters: tuple[tuple[tuple[str, ...], str], ...]


def _next_date(day: date, dimension: str) -> date:
    if dimension == 'year':
        return date(day.year + 1, 1, 1)
    if dimension == 'month':
        return date(day.year + (day.month == 12), day.month % 12 + 1, 1)
    return day + _DAY


def _parse_date(value: str, prefix: bool = False) -> date:
    if not re.fullmatch(r'[0-9]{4}(?:-[0-9]{2}){0,2}', value) or (not prefix and len(value) != 10):
        raise ValueError(f'invalid report date: {value!r}')
    return date.fromisoformat(value + '-01' * (2 - value.count('-')))


def _parse_query(query: Mapping[str, str], policy: dict) -> _Query:
    start = _parse_date(query['after']) if 'after' in query else None
    end = _parse_date(query['before']) if 'before' in query else None
    if 'date' in query:
        day = _parse_date(query['date'], prefix=True)
        dimension = ('year', 'month', 'day')[query['date'].count('-')]
        following = _next_date(day, dimension)
        start = day if start is None else max(start, day)
        end = following if end is None else min(end, following)
    if start is not None and end is not None and start >= end:
        raise ValueError('report start must be earlier than end')
    groups = tuple(part.strip() for part in query.get('group_by', 'task').split(','))
    if len(set(groups)) != len(groups) or any(
            name not in _CALENDAR and name not in _RAW and name != 'task' for name in groups):
        raise ValueError('invalid report group_by')
    filters = []
    for key, pattern in query.items():
        if key in {'date', 'after', 'before', 'group_by', 'task'}:
            continue
        if key in _RAW or key == 'type' or (key.startswith('data.') and all(key.split('.'))):
            filters.append((_selector_path(key), pattern))
        else:
            raise ValueError(f'unknown report filter: {key!r}')
    return _Query(ZoneInfo(policy['timezone']), start, end, groups, query.get('task'), tuple(filters))


def _midnight(day: date, zone: ZoneInfo) -> datetime:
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


def _selector_path(key: str) -> tuple[str, ...]:
    return ('data', 'repository') if key == 'repository' else tuple(key.split('.'))


def _evidence_value(event: dict, path: tuple[str, ...]) -> object:
    value: object = event
    for key in path:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def _matches(value: object, pattern: str) -> bool:
    items = value if isinstance(value, list) else [value]
    return any(fnmatchcase(str(item), pattern) for item in items
               if item is not None and not isinstance(item, (list, dict)))


def _matching_sessions(result: dict, query: _Query) -> Iterator[tuple[dict, datetime, datetime, timedelta]]:
    after = _midnight(query.start, query.zone) if query.start is not None else None
    before = _midnight(query.end, query.zone) if query.end is not None else None
    for session in result['sessions']:
        if query.task_id is not None and session['task_id'] != query.task_id:
            continue
        start = datetime.fromisoformat(session['start'])
        end = datetime.fromisoformat(session['end'])
        left = start if after is None else max(after, start)
        right = end if before is None else min(before, end)
        if start == end:
            if left != start or (before is not None and start >= before):
                continue
        elif left >= right:
            continue
        if query.filters and not any(
                all(_matches(_evidence_value(event, path), pattern)
                    for path, pattern in query.filters) for event in session['evidence']):
            continue
        yield session, left, right, end - start


def filtered_sessions(result: dict, policy: dict, query: Mapping[str, str]) -> list[dict]:
    """Apply the summary's filters and bounds without clipping the returned sessions.

    Keep result order, all statuses and in-period zero-length points.
    """
    return [session for session, _, _, _ in _matching_sessions(result, _parse_query(query, policy))]


def _calendar_slices(start: datetime, end: datetime, zone: ZoneInfo,
                     dimension: str | None) -> Iterator[tuple[str, timedelta]]:
    if dimension is None:
        yield '', end - start
        return
    day = start.astimezone(zone).date()
    while start < end:
        following = _next_date(day, dimension)
        boundary = min(end, _midnight(following, zone))
        if boundary > start:
            yield day.isoformat(), boundary - start
            start = boundary
        day = following


def _raw_label(events: list[dict], path: tuple[str, ...]) -> str | None:
    labels = {value for event in events if isinstance(value := _evidence_value(event, path), str)}
    if len(labels) > 1:
        return '(multiple)'
    return next(iter(labels), None)


def _fraction(part: timedelta, whole: timedelta) -> Fraction:
    return Fraction(part // _TICK, whole // _TICK)


def _number(value: Fraction) -> int | float:
    return value.numerator if value.denominator == 1 else float(value)


@dataclass
class _Row:
    actual: Fraction = Fraction(0)
    rounded: Fraction = Fraction(0)
    session_ids: set[str] = field(default_factory=set)


def summarize(result: dict, policy: dict, records: dict, query: Mapping[str, str]) -> dict:
    """Export version 1 for the requested half-open local period.

    ``date`` selects a year, month or day, intersected with optional ``after``
    and ``before`` dates. Missing bounds are null. Calendar boundaries use the
    first midnight, or the transition if midnight is skipped. Clip in elapsed
    time and apportion the original actual and rounded seconds without rerounding.

    ``task`` matches a task ID exactly. Case-sensitive raw globs must all match
    one evidence event (``repository`` aliases ``data.repository``). Filters
    select whole accounted sessions, not individual observations. Each slice
    contributes to one row, using all session evidence for raw labels: null for
    missing, '(multiple)' for differing known labels. Grouping defaults to task;
    task labels use task names, falling back to IDs, with a null ID for unassigned
    work. Session counts are unique per row, not additive across calendar rows.

    Actual and rounded work include assigned and unassigned sessions. Conflict
    and excluded time appear only in their respective totals; unresolved time
    is unassigned plus conflict. Points contribute no time or row session IDs.
    """
    parsed = _parse_query(query, policy)
    groups = parsed.groups
    calendar = max((name for name in groups if name in _CALENDAR), key=_CALENDAR.__getitem__, default=None)
    raw_paths = {name: _selector_path(name) for name in groups if name in _RAW}
    tasks = {task['id']: task['name'] for task in records['tasks']} if 'task' in groups else {}
    rows: dict[tuple[tuple[str | None, ...], str | None], _Row] = {}
    totals = dict.fromkeys(('actual_seconds', 'rounded_seconds', 'unassigned_seconds',
                           'conflict_seconds', 'excluded_seconds'), Fraction(0))
    for session, start, end, duration in _matching_sessions(result, parsed):
        if not duration:
            continue
        portion = _fraction(end - start, duration)
        actual = Fraction(str(session['actual_seconds']))
        status = session['status']
        if status in ('conflict', 'excluded', 'unassigned'):
            totals[status + '_seconds'] += actual * portion
        if status in ('conflict', 'excluded'):
            continue
        rounded = Fraction(str(session['rounded_seconds']))
        totals['actual_seconds'] += actual * portion
        totals['rounded_seconds'] += rounded * portion
        if not (actual or rounded):
            continue
        labels = {name: _raw_label(session['evidence'], path) for name, path in raw_paths.items()}
        task_id = session['task_id'] if 'task' in groups and status == 'assigned' else None
        labels['task'] = tasks.get(task_id, task_id) if task_id is not None else 'Unassigned'
        for local_date, elapsed in _calendar_slices(start, end, parsed.zone, calendar):
            key = tuple(local_date[:_CALENDAR[name]] if name in _CALENDAR else labels[name] for name in groups)
            row = rows.setdefault((key, task_id), _Row())
            share = _fraction(elapsed, duration)
            row.actual += actual * share
            row.rounded += rounded * share
            row.session_ids.add(session['id'])
    serialized_rows = []
    for (key, task_id), row in sorted(rows.items(), key=lambda item: (
            tuple((label is None, label or '') for label in item[0][0]), item[0][1] or '')):
        entry: dict[str, object] = {'group': dict(zip(groups, key))}
        if 'task' in groups:
            entry['task_id'] = task_id
        entry.update(actual_seconds=_number(row.actual), rounded_seconds=_number(row.rounded),
                     session_count=len(row.session_ids), session_ids=sorted(row.session_ids))
        serialized_rows.append(entry)
    return {
        'version': 1,
        'period': {'start': parsed.start.isoformat() if parsed.start is not None else None,
                   'end_exclusive': parsed.end.isoformat() if parsed.end is not None else None,
                   'timezone': parsed.zone.key},
        'policy': dict(policy),
        'group_by': list(groups),
        'rows': serialized_rows,
        'totals': {key: _number(value) for key, value in totals.items()},
        'unresolved_seconds': _number(totals['unassigned_seconds'] + totals['conflict_seconds']),
    }
