"""Consolidate interval claims without double counting overlapping observations."""

from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal

from ._evidence import Claim, Kind

Status = Literal['assigned', 'unassigned', 'conflict', 'excluded']
ZERO = timedelta()


@dataclass(frozen=True)
class Label:
    status: Status
    tasks: frozenset[str]


def label(tasks: frozenset[str], excluded: bool = False) -> Label:
    if len(tasks) > 1 or (excluded and tasks):
        return Label('conflict', tasks)
    if excluded:
        return Label('excluded', tasks)
    return Label('assigned' if tasks else 'unassigned', tasks)


@dataclass
class Session:
    start: datetime
    end: datetime
    label: Label
    refs: set[int] = field(default_factory=set)
    reasons: set[str] = field(default_factory=set)
    measured: timedelta = ZERO

    def include(self, claim: Claim) -> None:
        self.refs.update(claim.refs)
        if claim.reason:
            self.reasons.add(claim.reason)


@dataclass
class _Active:
    count: int = 0
    measured: int = 0
    refs: Counter[int] = field(default_factory=Counter)
    reasons: Counter[str] = field(default_factory=Counter)
    tasks: Counter[str] = field(default_factory=Counter)

    def change(self, claim: Claim, delta: int) -> None:
        self.count += delta
        self.measured += delta * claim.measured
        for items, counts in ((claim.refs, self.refs), (claim.tasks, self.tasks),
                              ((claim.reason,) if claim.reason else (), self.reasons)):
            for item in items:
                counts[item] += delta
                if not counts[item]:
                    del counts[item]


@dataclass
class _Boundary:
    starts: list[Claim] = field(default_factory=list)
    ends: list[Claim] = field(default_factory=list)
    points: list[Claim] = field(default_factory=list)


def _point_sessions(boundary: _Boundary, active: dict[Kind, _Active]) -> Iterable[tuple[Session, bool]]:
    exact = [claim for claim in boundary.points if claim.kind in ('assign', 'exclude')]
    points = defaultdict(list)
    for point in boundary.points:
        if point.kind in ('work', 'edit'):
            points[point.refs].append(point)
    for refs, support in points.items():
        targeted = [claim for claim in exact if any(ref in claim.refs for ref in refs)]
        tasks = frozenset(active['assign'].tasks) | frozenset(
            task for claim in targeted for task in claim.tasks)
        excluded = bool(active['exclude'].count or any(claim.kind == 'exclude' for claim in targeted))
        manual = bool(tasks or excluded)
        start = support[0].start
        implicit = frozenset(task for claim in support for task in claim.tasks)
        result = Session(start, start, label(tasks if manual else implicit, excluded))
        for claim in support:
            result.include(claim)
        if manual:
            for kind in ('assign', 'exclude'):
                result.reasons.update(active[kind].reasons)
            result.reasons.update(claim.reason for claim in targeted)
        yield result, bool(targeted)


def consolidate(claims: Iterable[Claim],
                splits: Mapping[datetime, set[str]] | None = None) -> list[Session]:
    splits = splits or {}
    boundaries = defaultdict(_Boundary, {stamp: _Boundary() for stamp in splits})
    for claim in claims:
        if claim.start == claim.end:
            boundaries[claim.start].points.append(claim)
        else:
            boundaries[claim.start].starts.append(claim)
            boundaries[claim.end].ends.append(claim)
    stamps = sorted(boundaries)
    active = {kind: _Active() for kind in ('work', 'edit', 'mask', 'assign', 'exclude')}
    sessions: list[Session] = []
    points: list[tuple[Session, bool]] = []
    current = None
    effective: tuple[Kind, ...] = ()
    for index, start in enumerate(stamps):
        boundary = boundaries[start]
        if current is not None and start in splits:
            current.reasons.update(splits[start])
        for claim in boundary.ends:
            active[claim.kind].change(claim, -1)
        for claim in boundary.starts:
            active[claim.kind].change(claim, 1)
        if boundary.points:
            for point, manual in _point_sessions(boundary, active):
                point.reasons.update(splits.get(start, ()))
                points.append((point, manual))
        if index + 1 == len(stamps):
            break
        coverage: tuple[Kind, ...] = ('edit',) if active['mask'].count else ('work', 'edit')
        if not any(active[kind].count for kind in coverage):
            current = None
            continue
        end = stamps[index + 1]
        assigns = active['assign'].tasks
        excluded = bool(active['exclude'].count)
        tasks = frozenset(assigns) if assigns or excluded else frozenset(
            task for kind in coverage for task in active[kind].tasks)
        classification = label(tasks, excluded)
        kinds = (*coverage, 'assign', 'exclude')
        if current is None or start in splits or current.label != classification:
            current = Session(start, end, classification)
            current.reasons.update(splits.get(start, ()))
            sessions.append(current)
            effective = ()
        current.end = end
        if any(active[kind].measured for kind in coverage):
            current.measured += end - start
        # When a session extends, include only new evidence. Copying active
        # evidence at every boundary is quadratic for nested observations.
        for kind in kinds:
            if kind not in effective:
                current.refs.update(active[kind].refs)
                current.reasons.update(active[kind].reasons)
        for claim in boundary.starts:
            if claim.kind in kinds:
                current.include(claim)
        effective = kinds

    ends = [session.end for session in sessions]
    isolated = []
    for point, manual in points:
        index = bisect_left(ends, point.start)
        for session in sessions[index:index + 2]:
            if (not manual and session.start <= point.start <= session.end
                    and point.refs <= session.refs and point.label == session.label):
                break
        else:
            isolated.append(point)
    return sorted(sessions + isolated, key=lambda item: (item.start, item.end, min(item.refs)))
