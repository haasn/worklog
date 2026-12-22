"""Journal identity, rule selectors, and evidence-backed interval claims."""

import json
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from fnmatch import fnmatchcase
from typing import Literal
from zoneinfo import ZoneInfo

from ..journal import merge
from ..model import Event
from .projects import Project, git_projects, resolve_project, scalar_values, selector_path, selector_value

Ref = tuple[str, str]
Kind = Literal['work', 'edit', 'mask', 'assign', 'exclude']
Window = tuple[datetime, datetime]
FORGES = {'github', 'gitlab', 'forgejo'}


def timestamp(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError('report timestamp requires a timezone')
    return stamp.astimezone(UTC)


@dataclass(frozen=True)
class Claim:
    start: datetime
    end: datetime
    refs: tuple[int, ...] = ()
    tasks: frozenset[str] = frozenset()
    reason: str = ''
    measured: bool = False
    kind: Kind = 'work'


@dataclass(frozen=True)
class Observation:
    event: Event
    originals: tuple[Event, ...]
    start: datetime
    end: datetime
    project_identity: Project | None

    @property
    def project(self) -> str | None:
        return self.project_identity.name if self.project_identity is not None else None

    @property
    def ref(self) -> Ref:
        return self.event['source'], self.event['id']

    @property
    def machine(self) -> str | None:
        # A poller's machine says nothing about where a remote action happened.
        return None if self.event['source'] in FORGES else self.event['machine']

    def stream_keys(self) -> Iterator[tuple]:
        event = self.event
        source, identity = self.ref
        data = event.get('data', {})
        repo = data.get('repository_id') if source in FORGES else None
        repo = repo or data.get('repository')
        scope = (source, identity.rpartition(':event:')[0]) if source in FORGES else ()
        item = data.get('item_kind'), data.get('item_number')
        session = data.get('session') or data.get('session_id')
        if session is None and source in ('pi', 'claude'):
            parts = identity.removeprefix(event['machine'] + ':').split(':')
            if len(parts) == (2 if source == 'pi' else 3) and parts[0] != 'history':
                session = parts[0]
        if isinstance(session, str) and session:
            yield 'session', self.machine, source, session
        directory = data.get('cwd') or data.get('directory')
        if self.machine is not None and isinstance(directory, str) and directory:
            yield 'directory', self.machine, directory
        if isinstance(repo, (str, int)) and repo:
            if all(item) and isinstance(item[0], str) and isinstance(item[1], int):
                yield 'forge item', scope, repo, *item
            else:
                yield 'repository', self.machine, scope, repo
        if self.project_identity is not None and self.project_identity.shared_stream:
            yield 'project', self.machine, scope, self.project_identity.name

    def compatible(self, other: 'Observation') -> bool:
        # A broad project/session/directory key must not hide a known mismatch.
        if self.event.get('branch') != other.event.get('branch'):
            return False
        if self.project is not None and other.project is not None and self.project != other.project:
            return False
        left, right = self.event.get('data', {}), other.event.get('data', {})
        repo_field = ('repository_id' if 'repository_id' in left and 'repository_id' in right
                      else 'repository')
        return all(field not in left or field not in right or left[field] == right[field]
                   for field in (repo_field, 'item_kind', 'item_number'))


def observations(events: Iterable[Event]) -> list[Observation]:
    by_ref: dict[Ref, list[Event]] = defaultdict(list)
    for event in events:
        by_ref[event['source'], event['id']].append(event)
    known = git_projects(copies[0] for copies in by_ref.values())
    result = []
    for ref, copies in by_ref.items():
        event = copies[0]
        originals = (event,)
        if len(copies) > 1:
            # Journal inputs are usually already deduplicated. In caller-supplied
            # duplicates, choose a reproducible copy without discarding enrichment.
            ordered = sorted(copies, key=lambda e: (e['machine'], json.dumps(e, sort_keys=True)))
            index = {}
            for copy in ordered:
                merge(index, dict(copy, ts=timestamp(copy['ts']).isoformat()))
            merged = index[ref]
            matches = [copy for copy in ordered
                       if dict(copy, ts=timestamp(copy['ts']).isoformat()) == merged]
            event = matches[0] if matches else merged
            originals = (event,) if matches else tuple(ordered)
        start = timestamp(event['ts'])
        result.append(Observation(event, originals, start,
                                  start + timedelta(seconds=event.get('duration', 0)),
                                  resolve_project(event, known)))
    return sorted(result, key=lambda obs: (obs.start, obs.ref))


@dataclass(frozen=True)
class Rule:
    task: str
    selectors: dict[str, str]
    start: datetime
    end: datetime
    task_project: str | None

    def matches(self, obs: Observation) -> bool:
        project = obs.project
        if self.task_project is not None and self.task_project != project:
            return False
        return all(any(fnmatchcase(value, pattern) for value in scalar_values(
            selector_value(obs.event, selector_path(selector), project)))
                   for selector, pattern in self.selectors.items())


def rules(records: dict, zone: ZoneInfo) -> list[Rule]:
    tasks = {task['id']: task.get('project') for task in records.get('tasks', ()) if not task.get('deleted')}

    def day(value: str) -> datetime:
        target = date.fromisoformat(value)
        local = datetime.combine(target, time.min, zone)
        first = local.astimezone(UTC)
        earlier = local.replace(fold=1).astimezone(UTC)
        # A forward transition can skip midnight. Locate the first instant
        # at or after the requested local date, not the offset-shifted midnight.
        while first - earlier > timedelta.resolution:
            middle = earlier + (first - earlier) // 2
            if middle.astimezone(zone).date() < target:
                earlier = middle
            else:
                first = middle
        return first

    return [Rule(rule['task_id'], rule['match'],
                 day(rule['after']) if rule.get('after') else datetime.min.replace(tzinfo=UTC),
                 day(rule['before']) if rule.get('before') else datetime.max.replace(tzinfo=UTC),
                 tasks[rule['task_id']])
            for rule in records.get('rules', ())
            if not rule.get('deleted') and rule['task_id'] in tasks]


def _classify(start: datetime, end: datetime, refs: tuple[int, ...],
              matching: Iterable[Rule], reason: str, *, measured: bool = False) -> Iterator[Claim]:
    matching = [rule for rule in matching if rule.start <= end and start < rule.end]
    bounds = sorted({start, end} | {bound for rule in matching for bound in (rule.start, rule.end)
                                   if start < bound < end})
    intervals = zip(bounds, bounds[1:]) if start < end else ((start, end),)
    for left, right in intervals:
        tasks = frozenset(rule.task for rule in matching if rule.start <= left < rule.end)
        yield Claim(left, right, refs, tasks, reason, measured)


def gaps(start: datetime, end: datetime, covered: Iterable[Window]) -> Iterator[Window]:
    """Yield the uncovered parts of a window given start-ordered coverage."""
    for left, right in covered:
        if right <= left or right <= start:
            continue
        if left >= end:
            break
        if start < left:
            yield start, left
        start = max(start, right)
        if start >= end:
            return
    if start < end:
        yield start, end


def _idle_windows(events: list[Observation]) -> tuple[dict[str, list[Window]],
                                                       dict[str, list[datetime]]]:
    windows: dict[str, list[Window]] = defaultdict(list)
    for obs in events:
        if obs.event['type'] != 'desktop.idle' or obs.start == obs.end:
            continue
        items = windows[obs.event['machine']]
        if items and items[-1][1] >= obs.start:
            items[-1] = items[-1][0], max(items[-1][1], obs.end)
        else:
            items.append((obs.start, obs.end))
    return windows, {key: [end for _, end in items] for key, items in windows.items()}


def claims(events: list[Observation], rule_list: list[Rule], grace: timedelta) -> Iterator[Claim]:
    idle, idle_ends = _idle_windows(events)

    def without_idle(machine: str | None, start: datetime, end: datetime) -> Iterator[Window]:
        windows = idle.get(machine, ())
        first = bisect_right(idle_ends.get(machine, ()), start)
        return gaps(start, end, (windows[i] for i in range(first, len(windows))))

    matching = [[rule for rule in rule_list if rule.matches(obs)] for obs in events]
    frontiers: dict[tuple, int] = {}
    bridges: dict[tuple[int, int], set[str]] = defaultdict(set)
    for number, obs in enumerate(events):
        kind = obs.event['type']
        pieces = []
        emitted = False
        if kind != 'desktop.idle' and (kind != 'desktop.active' or matching[number]):
            if obs.start < obs.end:
                pieces = list(without_idle(obs.machine, obs.start, obs.end))
            for start, end in pieces:
                # Non-idle desktop activity is context outside an explicit rule.
                for claim in _classify(start, end, (number,), matching[number],
                                       'measured observation' if (start, end) == (obs.start, obs.end)
                                       else 'measured observation clipped by idle', measured=True):
                    if kind != 'desktop.active' or claim.tasks:
                        emitted = True
                        yield claim
        if not emitted:
            if kind == 'desktop.idle' or kind == 'desktop.active':
                yield Claim(obs.start, obs.start, (number,), reason='desktop activity context')
            else:
                yield from _classify(obs.start, obs.start, (number,), matching[number],
                                     'point observation' if obs.start == obs.end else 'masked by idle')
        if kind in ('desktop.idle', 'desktop.active') or (obs.start < obs.end and not pieces):
            continue
        for key in obs.stream_keys():
            previous = frontiers.get(key)
            if previous is not None:
                left = events[previous]
                if (timedelta() < obs.start - left.end <= grace and left.compatible(obs)
                        and list(without_idle(obs.machine, left.end, obs.start))
                        == [(left.end, obs.start)]):
                    bridges[previous, number].add(key[0])
                if left.end > obs.end:
                    continue
            frontiers[key] = number
    for (left, right), keys in bridges.items():
        yield from _classify(events[left].end, events[right].start, (left, right),
                             matching[left] + matching[right],
                             'inferred gap: shared ' + ', '.join(sorted(keys)))
