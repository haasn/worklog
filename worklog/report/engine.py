"""Turn journal evidence into a non-overlapping accounting timeline."""

import json
import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime, timedelta
from hashlib import sha256
from typing import TypedDict
from zoneinfo import ZoneInfo

from ..model import Event
from ._decisions import apply
from ._evidence import Observation, claims, observations, rules
from ._timeline import Status, Session, consolidate


class SessionResult(TypedDict):
    id: str
    start: str
    end: str
    actual_seconds: float
    rounded_seconds: float
    measured_seconds: float
    status: Status
    task_id: str | None
    candidates: list[str]
    evidence: list[Event]
    evidence_projects: list[str | None]
    reasons: list[str]


class Report(TypedDict):
    sessions: list[SessionResult]
    stale: list[str]


def _duration(value: str) -> timedelta:
    match = re.fullmatch(r'([0-9]+)([smhd])', value)
    if not match:
        raise ValueError(f'invalid report duration: {value!r}')
    try:
        return timedelta(seconds=int(match[1]) * {'s': 1, 'm': 60, 'h': 3600, 'd': 86400}[match[2]])
    except OverflowError:
        raise ValueError(f'report duration is too large: {value!r}') from None


def _stamp(value: datetime) -> str:
    return value.isoformat(timespec='microseconds').removesuffix('+00:00') + 'Z'


def _nearby(sessions: list[Session], events: list[Observation], grace: timedelta) -> Iterable[set[int]]:
    centers: dict[str, list[datetime]] = defaultdict(list)
    context: dict[str, list[int]] = defaultdict(list)
    for number, obs in enumerate(events):
        if obs.machine is not None and obs.event['type'].startswith(
                ('editor.', 'shell.', 'window.', 'desktop.', 'application.')):
            centers[obs.machine].append(obs.start)
            context[obs.machine].append(number)
    anchored = {i for i, obs in enumerate(events)
                if obs.machine is not None and next(obs.stream_keys(), None) is not None}
    for session in sessions:
        machines = {events[ref].machine for ref in session.refs & anchored}
        nearby = set()
        for machine in machines:
            starts = centers[machine]
            first = bisect_left(starts, session.start - grace)
            last = bisect_right(starts, session.end + grace)
            nearby.update(context[machine][first:last])
        yield nearby - session.refs


def _rounded_seconds(actual: timedelta, rounding: timedelta) -> float:
    if rounding:
        units, remainder = divmod(actual, rounding)
        actual = (units + (2 * remainder >= rounding)) * rounding
    return actual.total_seconds()


def reround(report: Report, increment: str) -> Report:
    """Apply a new increment to whole sessions without revisiting evidence."""
    rounding = _duration(increment)

    def rounded(session: SessionResult) -> float:
        if session['status'] == 'excluded':
            return 0.0
        if not rounding or not session['actual_seconds']:
            return session['actual_seconds']
        # Timestamps retain every microsecond even if a long duration's float does not.
        actual = datetime.fromisoformat(session['end']) - datetime.fromisoformat(session['start'])
        return _rounded_seconds(actual, rounding)

    return {'sessions': [session | {'rounded_seconds': rounded(session)}
                         for session in report['sessions']], 'stale': report['stale']}


def _result(session: Session, events: list[Observation], nearby: set[int],
            rounding: timedelta) -> SessionResult:
    actual = session.end - session.start
    status = session.label.status
    rounded = 0.0 if status == 'excluded' else _rounded_seconds(actual, rounding)
    candidates = sorted(session.label.tasks)
    start, end = _stamp(session.start), _stamp(session.end)
    anchors = sorted(events[number].ref for number in session.refs)
    identity = sha256(json.dumps([start, end, anchors], separators=(',', ':')).encode()).hexdigest()
    reasons = set(session.reasons)
    if nearby:
        reasons.add('nearby local activity (context only)')
    if candidates and not any(reason.startswith('decision assign:') for reason in reasons):
        reasons.add('matched task rules')
    if status == 'conflict':
        reasons.add('conflicting classifications')
    evidence = [(original, events[number].project) for number in sorted(session.refs | nearby)
                for original in events[number].originals]
    return {'id': identity, 'start': start, 'end': end, 'actual_seconds': actual.total_seconds(),
            'rounded_seconds': rounded, 'status': status,
            'task_id': candidates[0] if status == 'assigned' else None, 'candidates': candidates,
            'evidence': [original for original, _ in evidence],
            'evidence_projects': [project for _, project in evidence],
            'reasons': sorted(reasons), 'measured_seconds': session.measured.total_seconds()}


def build(events: Iterable[Event], policy: dict, records: dict) -> Report:
    """Account in UTC; timezone affects date-bounded rules, not rounding.

    Return whole sessions so consumers can allocate time to calendar periods
    without rerounding. Nearby evidence never assigns a task. Exclusions retain
    elapsed and measured time but no rounded work. Ranges are half-open; an
    exact assignment or exclusion labels a review point, not elapsed time.
    """
    grace = _duration(policy['inactivity_grace'])
    rounding = _duration(policy['rounding'])
    zone = ZoneInfo(policy['timezone'])
    evidence = observations(events)
    supported = list(claims(evidence, rules(records, zone), grace))
    sessions, stale = apply(supported, consolidate(supported), evidence, records)
    return {'sessions': [_result(session, evidence, nearby, rounding)
                         for session, nearby in zip(sessions, _nearby(sessions, evidence, grace))],
            'stale': stale}
