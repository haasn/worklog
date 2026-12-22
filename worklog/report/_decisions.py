"""Translate evidence-anchored decisions into timeline edits and overrides."""

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
from itertools import chain

from ._evidence import Claim, Observation, Window, gaps, timestamp
from ._timeline import Session, consolidate


def _contains(window: Window, at: datetime) -> bool:
    start, end = window
    return start == at == end or start <= at < end


def _overlaps(window: Window, session: Session | Claim) -> bool:
    start, end = window
    if session.start == session.end:
        return _contains(window, session.start)
    if start == end:
        return session.start <= start <= session.end
    return session.start < end and start < session.end


def _clip(window: Window, coverage: Iterable[Window]) -> list[Window]:
    start, end = window
    return [(max(start, left), min(end, right)) for left, right in coverage
            if max(start, left) < min(end, right)]


def _common_tasks(related: list[Session]) -> frozenset[str]:
    # Unclassified points supply context, not a competing classification.
    labels = {item.label for item in related if item.start < item.end or item.label.tasks}
    return next(iter(labels)).tasks if len(labels) == 1 else frozenset()


def _fill(window: Window, related: list[Session], covered: list[Window],
          refs: tuple[int, ...], reason: str) -> Iterable[Claim]:
    tasks = _common_tasks(related)
    for start, end in gaps(*window, covered):
        yield Claim(start, end, refs, tasks, reason, kind='edit')


def apply(base_claims: list[Claim], base: list[Session], events: list[Observation],
          records: dict) -> tuple[list[Session], list[str]]:
    decisions = [row for row in records.get('decisions', ()) if not row.get('deleted')]
    if not decisions:
        return base, []
    refs = {event.ref: i for i, event in enumerate(events)}
    tasks = {item['id'] for item in records.get('tasks', ()) if not item.get('deleted')}
    sessions_by_ref = defaultdict(list)
    for index, session in enumerate(base):
        for ref in session.refs:
            sessions_by_ref[ref].append(index)
    work = [item for item in base if item.start < item.end]
    work_ends = [item.end for item in work]
    edits = []
    splits = defaultdict(set)
    stale = []
    removed_points = set()

    def retained_claims() -> Iterable[Claim]:
        return (item for item in base_claims if item.start != item.end
                or not any((item.start, ref) in removed_points for ref in item.refs))

    def support_index(items: Iterable[Claim]) -> tuple[dict[int, list[Claim]],
                                                       set[tuple[datetime, int]]]:
        by_ref = defaultdict(list)
        point_refs = set()
        for item in items:
            for ref in item.refs:
                by_ref[ref].append(item)
                if item.start == item.end:
                    point_refs.add((item.start, ref))
        return by_ref, point_refs

    support_by_ref, observed_points = support_index(base_claims)
    # Structural edits use the same baseline. Point/scope overrides and splits
    # can also target the evidence carried by a corrected boundary or gap.
    overriding = False
    for row in sorted(decisions, key=lambda row: row['action'] not in ('adjust', 'merge')):
        action = row['action']
        if not overriding and action not in ('adjust', 'merge'):
            overriding = True
            if edits or removed_points:
                support_by_ref, observed_points = support_index(chain(retained_claims(), edits))
        start, end = window = timestamp(row['start']), timestamp(row['end'])
        names = {tuple(ref) for ref in row['refs']}
        if start > end or not names or names - refs.keys():
            stale.append(row['id'])
            continue
        anchors = tuple(sorted(refs[name] for name in names))

        def in_scope(item: Session | Claim) -> bool:
            if action == 'merge':
                return item.start <= end and start <= item.end
            return _overlaps((start, start) if action == 'split' else window, item)

        linked = [anchor for anchor in anchors if any(in_scope(item) for item in support_by_ref[anchor])]
        if not linked:
            stale.append(row['id'])
            continue
        selected = set()
        if action in ('adjust', 'merge'):
            selected = {index for anchor in linked for index in sessions_by_ref[anchor]
                        if in_scope(base[index])}

        reason = f'decision {action}: {row["id"]}'
        if action in ('assign', 'exclude'):
            if action == 'assign' and row.get('task_id') not in tasks:
                stale.append(row['id'])
                continue
            chosen = frozenset((row['task_id'],)) if action == 'assign' else frozenset()
            if start == end and not any((start, anchor) in observed_points for anchor in anchors):
                edits.append(Claim(start, end, anchors, reason=reason, kind='edit'))
            edits.append(Claim(start, end, anchors, chosen, reason, kind=action))
        elif action == 'split':
            splits[start].add(reason)
        elif action == 'merge':
            first = bisect_right(work_ends, start)
            related = []
            for index in range(first, len(work)):
                item = work[index]
                if item.start >= end:
                    break
                related.append(item)
            covered = _clip(window, ((item.start, item.end) for item in related))
            for index in selected:
                item = base[index]
                if item.start == item.end or not _overlaps(window, item):
                    related.append(item)
            edits.extend(_fill(window, related, covered, anchors, reason))
        elif action == 'adjust':
            new_start = timestamp(row['new_start']) if row.get('new_start') else start
            new_end = timestamp(row['new_end']) if row.get('new_end') else end
            if new_start > new_end or not (row.get('new_start') or row.get('new_end')):
                stale.append(row['id'])
                continue
            new_window = new_start, new_end
            related = [base[index] for index in sorted(selected)]
            covered = _clip(window, ((item.start, item.end) for item in related))
            for old_start, old_end in covered:
                for left, right in gaps(old_start, old_end, (new_window,)):
                    edits.append(Claim(left, right, kind='mask'))
            edit_refs = tuple(sorted(set().union(anchors, *(item.refs for item in related))))
            for ref in edit_refs:
                at = events[ref].start
                if _contains(window, at) and (new_start == new_end or not _contains(new_window, at)):
                    removed_points.add((at, ref))
            retained = _clip(new_window, covered)
            edits.extend(_fill(new_window, related, retained, edit_refs, reason))
            for left, right in retained:
                edits.append(Claim(left, right, edit_refs, reason=reason, kind='edit'))
            if new_start == new_end:
                edits.append(Claim(new_start, new_end, edit_refs, _common_tasks(related), reason, kind='edit'))
        else:
            stale.append(row['id'])

    if edits or splits:
        base = consolidate(chain(retained_claims(), edits), splits)
    return base, sorted(stale)
