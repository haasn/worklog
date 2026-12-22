"""Detect sessions in classified activity and apply the user's edits to them."""

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from hashlib import sha256
from typing import NamedTuple

from .matching import SECOND, Entry, Owners, microseconds

# Shorter runs of another task do not end a session.
MIN_SWITCH = 15 * 60 * SECOND
# Unmatched time below this belongs to the work both before and after it.
MAX_GAP = 30 * 60 * SECOND
_FORGES = {'github', 'gitlab', 'forgejo'}
_PRESENCE = {'desktop.idle', 'desktop.active'}
# Stands in for a project where several match.
SEVERAL = 'several'

# The tasks detected in a run: none within a project (empty), or activity
# outside any project (None).
Key = frozenset[str] | None
Window = tuple[int, int]


class Item(NamedTuple):
    """A part of an entry which is not idle or covered by an edited session."""
    start: int
    end: int
    index: int
    owners: Owners

    @property
    def claimed(self) -> bool:
        return bool(self.owners.projects or self.owners.tasks)


class Span(NamedTuple):
    start: int
    end: int
    key: Key
    projects: frozenset[str]


class Part(NamedTuple):
    """Time spent on a task within a project. Parts of a session can overlap."""
    project: str | None  # Or SEVERAL.
    tasks: frozenset[str]  # Several tasks are alternatives.
    elapsed: int
    chosen: bool = False  # The task was chosen or removed by hand.


@dataclass
class Run:
    start: int
    end: int
    key: Key
    projects: set[str]
    # Time of tasks which did not get a run of their own.
    absorbed: dict[str, int] = field(default_factory=lambda: defaultdict(int))

    @property
    def length(self) -> int:
        return self.end - self.start


@dataclass
class Session:
    start: int
    end: int
    key: Key = None
    task: str | None = None
    # Several candidates conflict. Without a conflict or task, they are suggestions.
    candidates: frozenset[str] = frozenset()
    conflict: bool = False
    excluded: bool = False
    # Outside every project and task, so not part of any total.
    unclaimed: bool = False
    # Time per project, or SEVERAL. None is a task's time without a project.
    projects: dict[str | None, int] = field(default_factory=dict)
    parts: list[Part] = field(default_factory=list)
    measured: int = 0
    items: list[Item] = field(default_factory=list)
    spans: list[Span] = field(default_factory=list)
    record: dict | None = None
    id: str = ''


def _subtract(start: int, end: int, windows: list[Window], ends: list[int]) -> Iterator[Window]:
    """Yield what sorted, disjoint windows leave of a range. Points inside a window are dropped."""
    for number in range(bisect_right(ends, start), len(windows)):
        left, right = windows[number]
        if start == end:
            if left <= start:
                return
            break
        if left >= end:
            break
        if start < left:
            yield start, left
        start = max(start, right)
        if start >= end:
            return
    yield start, end


def _union(windows: Iterable[Window]) -> list[Window]:
    result: list[Window] = []
    for start, end in sorted(windows):
        if result and start <= result[-1][1]:
            result[-1] = result[-1][0], max(result[-1][1], end)
        else:
            result.append((start, end))
    return result


def _activity(entries: list[Entry], owners: list[Owners]) -> list[Item]:
    idle: dict[str, list[Window]] = defaultdict(list)
    for entry in entries:
        if entry.event['type'] == 'desktop.idle':
            idle[entry.event['machine']].append((entry.start, entry.end))
    idle = {machine: _union(windows) for machine, windows in idle.items()}
    ends = {machine: [end for _, end in windows] for machine, windows in idle.items()}
    result = []
    for index, (entry, owner) in enumerate(zip(entries, owners, strict=True)):
        if entry.event['type'] in _PRESENCE:
            continue
        machine = entry.event['machine']
        # A point is a deliberate action, even if the desktop seemed idle. The
        # poller's machine says nothing about where a forge action happened.
        if entry.start == entry.end or machine not in idle or entry.event['source'] in _FORGES:
            result.append(Item(entry.start, entry.end, index, owner))
        else:
            result.extend(Item(*window, index, owner)
                          for window in _subtract(entry.start, entry.end, idle[machine], ends[machine]))
    return sorted(result)


def _blocks(items: Iterable[Item], grace: int) -> Iterator[list[Item]]:
    block: list[Item] = []
    end = 0
    for item in items:
        if block and item.start - end > grace:
            yield block
            block = []
        end = max(end, item.end) if block else item.end
        block.append(item)
    if block:
        yield block


def _spans(items: list[Item], grace: int) -> list[Span]:
    """Divide a block by what is being worked on.

    Unmatched activity belongs to the match before it, unless it lasts long
    enough to stand on its own. It has to last longer between matches of the
    same work.
    """
    start, end = items[0].start, max(item.end for item in items)
    boundaries: dict[int, tuple[list[Item], list[Item]]] = defaultdict(lambda: ([], []))
    for item in items:
        if item.claimed:
            boundaries[item.start][1].append(item)
            boundaries[item.end][0].append(item)
    if not boundaries:
        return [Span(start, end, None, frozenset())]
    stamps = sorted(boundaries)
    active: list[Item] = []
    last = boundaries[stamps[0]][1][0]
    spans = []

    def add(left: int, right: int, owner: Item | None) -> None:
        if left == right and start != end:
            return
        if owner is None:
            spans.append(Span(left, right, None, frozenset()))
        else:
            tasks = frozenset().union(owner.owners.tasks, *(item.owners.tasks for item in active))
            spans.append(Span(left, right, tasks, owner.owners.projects))

    lead = stamps[0]
    add(start, lead, last if lead - start < MIN_SWITCH else None)
    for number, stamp in enumerate(stamps):
        ended, started = boundaries[stamp]
        for item in started:
            last = item
            if item.end > stamp:
                active.append(item)
        for item in ended:
            if item.start < stamp:
                active.remove(item)
        following = stamps[number + 1] if number + 1 < len(stamps) else end
        idle = following - stamp
        if active:
            add(stamp, following, last if last in active else active[-1])
        elif idle < MIN_SWITCH or (number + 1 < len(stamps) and (
                idle <= grace or idle < MAX_GAP and any(
                    _same_work(last.owners.tasks, last.owners.projects, item.owners.tasks, item.owners.projects)
                    for item in boundaries[following][1]))):
            add(stamp, following, last)
        else:
            add(stamp, following, None)
    if not spans:
        spans.append(Span(start, end, last.owners.tasks, last.owners.projects))
    return spans


def _same_work(key: Key, projects: set[str], other_key: Key, other_projects: set[str]) -> bool:
    """Compare the tasks, or the projects of work without a task. Several projects are alternatives."""
    return key == other_key and (key != frozenset() or not projects or not other_projects
                                 or not projects.isdisjoint(other_projects))


def _merge_equal(runs: list[Run]) -> list[Run]:
    result: list[Run] = []
    for run in runs:
        if result and _same_work(result[-1].key, result[-1].projects, run.key, run.projects):
            previous = result[-1]
            previous.end = run.end
            if run.key == frozenset():
                # Only what both have in common can explain all of it.
                previous.projects = previous.projects & run.projects or previous.projects | run.projects
            else:
                previous.projects |= run.projects
            for task, elapsed in run.absorbed.items():
                previous.absorbed[task] += elapsed
        else:
            result.append(run)
    return result


def _linked(tasks: Key, projects: set[str], links: dict[str, set[str]]) -> bool:
    return bool(tasks) and all(not links[task] or projects <= links[task] for task in tasks if task in links)


def _runs(spans: list[Span], links: dict[str, set[str]]) -> list[Run]:
    runs = _merge_equal([Run(span.start, span.end, span.key, set(span.projects)) for span in spans])
    # Work without a task belongs to an adjacent task in the same project.
    for neighbors in (runs, runs[::-1]):
        previous = None
        for run in neighbors:
            if run.key == frozenset() and previous is not None and _linked(previous.key, run.projects, links):
                run.key = previous.key
            previous = run
    runs = _merge_equal(runs)
    while len(runs) > 1:
        # Of equally short runs, keep the one with a task.
        index = min(range(len(runs)), key=lambda number: (runs[number].length, bool(runs[number].key)))
        run = runs[index]
        if run.length >= MIN_SWITCH:
            break
        adjacent = runs[max(index - 1, 0):index] + runs[index + 1:index + 2]
        target = max(adjacent, key=lambda other: (other.key is not None, other.length))
        for task in run.key or ():
            run.absorbed[task] += run.length
        run.key, run.projects = target.key, set(target.projects)
        runs = _merge_equal(runs)
    return runs


def _measured(items: Iterable[Item], start: int, end: int) -> int:
    return sum(min(right, end) - max(left, start)
               for left, right in _union((item.start, item.end) for item in items if item.start < item.end)
               if left < end and right > start)


def _shares(spans: Iterable[Span], start: int, end: int) -> dict[str | None, int]:
    shares: dict[str | None, int] = defaultdict(int)
    remaining = end - start
    for span in spans:
        elapsed = min(span.end, end) - max(span.start, start)
        if elapsed > 0:
            project = SEVERAL if len(span.projects) > 1 else next(iter(span.projects), None)
            shares[project] += elapsed
            remaining -= elapsed
    if remaining:
        shares[None] += remaining
    return dict(shares)


def _detect(items: list[Item], grace: int, links: dict[str, set[str]]) -> Iterator[Session]:
    for block in _blocks(items, grace):
        spans = _spans(block, grace)
        runs = _runs(spans, links)
        starts = [run.start for run in runs]
        parts: list[list[Item]] = [[] for _ in runs]
        for item in block:
            for number in range(max(bisect_right(starts, item.start) - 1, 0), len(runs)):
                if number and runs[number].start >= item.end and item.start < runs[number].start:
                    break
                parts[number].append(item)
        for run, part in zip(runs, parts):
            tasks = run.key or frozenset()
            tasks |= {task for task, elapsed in run.absorbed.items() if elapsed >= MIN_SWITCH}
            within = [span for span in spans if run.start <= span.start and span.end <= run.end]
            yield Session(run.start, run.end, run.key, next(iter(tasks)) if len(tasks) == 1 else None,
                          tasks or frozenset(run.absorbed), len(tasks) > 1,
                          projects=_shares(within, run.start, run.end),
                          measured=_measured(part, run.start, run.end), items=part, spans=within)


def _edited(record: dict, cover: Window, items: list[Item], grace: int) -> Session:
    start, end = max(microseconds(record['start']), cover[0]), min(microseconds(record['end']), cover[1])
    spans = _spans(items, grace) if items else []
    session = Session(start, end, excluded=record['excluded'], record=record, items=items, spans=spans,
                      projects=_shares(spans, start, end), measured=_measured(items, start, end),
                      id=record['id'])
    if any(item.claimed for item in items):
        session.key = frozenset().union(*(item.owners.tasks for item in items))
    if 'task_id' in record:
        session.task = record['task_id']
        return session
    elapsed: dict[str, int] = defaultdict(int)
    for span in spans:
        for task in span.key or ():
            elapsed[task] += max(min(span.end, end) - max(span.start, start), 0)
    if elapsed:
        longest = max(elapsed, key=lambda task: (elapsed[task], task))
        session.candidates = frozenset(
            task for task in elapsed if elapsed[task] >= MIN_SWITCH) or frozenset((longest,))
        session.conflict = len(session.candidates) > 1
        session.task = None if session.conflict else next(iter(session.candidates))
    return session


def _candidates(session: Session) -> set[str]:
    return set().union(*(span.projects for span in session.spans))


def _continues(edited: Session, detected: Session, links: dict[str, set[str]]) -> bool:
    if edited.record.get('task_id') is None:
        return _same_work(edited.key, _candidates(edited), detected.key, _candidates(detected))
    if detected.key is None:
        return edited.key is None
    if not detected.key:
        return _linked(frozenset((edited.task,)), detected.projects.keys() - {None}, links)
    return detected.key == {edited.task}


def _extend(edited: Session, detected: Session) -> None:
    edited.start, edited.end = min(edited.start, detected.start), max(edited.end, detected.end)
    edited.items = sorted(edited.items + detected.items)
    edited.spans = sorted(edited.spans + detected.spans, key=lambda span: span[:2])
    edited.measured += detected.measured
    edited.projects = _shares(edited.spans, edited.start, edited.end)


def _covers(records: Iterable[dict]) -> list[tuple[Window, dict]]:
    result: list[tuple[Window, dict]] = []
    def bounds(record: dict) -> tuple[str, str]:
        return (min(record.get('cover_start', record['start']), record['start']),
                max(record.get('cover_end', record['end']), record['end']))

    for record in sorted(records, key=lambda record: (bounds(record)[0], record['id'])):
        start, end = map(microseconds, bounds(record))
        if result:
            start = max(start, result[-1][0][1])  # Concurrent edits can overlap.
        if start < min(end, microseconds(record['end'])):
            result.append(((start, end), record))
    return result


def _settle(session: Session, links: dict[str, set[str]]) -> None:
    """Leave no time without a project in a session which has one."""
    owned = {project: elapsed for project, elapsed in session.projects.items() if project is not None}
    total = sum(owned.values())
    length = session.end - session.start
    if session.task is None and not session.conflict:
        if session.record is None:
            session.unclaimed = session.key is None
        else:
            session.unclaimed = total < MIN_SWITCH and total * 2 < length
    if session.unclaimed:
        session.projects = {None: length}
    elif None in session.projects:
        if session.task is not None and len(links[session.task]) == 1:
            # Work on a task belongs to its project even without evidence for it.
            project, = links[session.task]
            owned[project] = owned.get(project, 0) + length - total
        elif total:
            owned = {project: elapsed * length // total for project, elapsed in owned.items()}
            owned[max(owned, key=owned.__getitem__)] += length - sum(owned.values())
        else:
            return
        session.projects = owned


def _choice(record: dict, projects: set[str | None], links: dict[str, set[str]]) -> dict[str | None, frozenset[str]]:
    """Return the tasks chosen by hand for some of the projects in a session."""
    if 'task_id' not in record:
        return {}
    task = record['task_id']
    if task is None:
        return dict.fromkeys(projects, frozenset())
    # If the task does not belong to anything in the session, all of it was meant.
    return dict.fromkeys(projects & links[task] or projects, frozenset((task,)))


def _clear(works: set[tuple[str | None, frozenset[str]]]) -> set[tuple[str | None, frozenset[str]]]:
    """Drop ambiguous work if something else explains the same time."""
    works = {work for work in works if work[0] != SEVERAL} or works
    return {(project, tasks) for project, tasks in works if not (
        len(tasks) > 1 and any(other == project and len(others) == 1 for other, others in works)
        or project is None and any(other is not None and others == tasks for other, others in works))}


def _parts(session: Session, links: dict[str, set[str]], block: int) -> list[Part]:
    """Divide a session between everything worked on, which can add up to more than its length.

    Whatever matches during a block gets all of it. Blocks without a match are
    divided in proportion to the others.
    """
    length = session.end - session.start
    record = session.record or {}
    if session.unclaimed:
        return [Part(None, frozenset(), length)]
    items = sorted(item for item in session.items if item.claimed and item.start <= session.end and (
        item.end > session.start or item.start == session.start))
    if not items:
        # Only the time around it matched, or a session was added by hand.
        chosen = record.get('task_id')
        span = max((span for span in session.spans if span.key is not None),
                   key=lambda span: span.end - span.start, default=Span(0, 0, frozenset(), frozenset()))
        projects = span.projects or (links[chosen] if chosen is not None else frozenset())
        project = next(iter(projects), None) if len(projects) < 2 else SEVERAL if span.projects else None
        tasks = _choice(record, {project}, links).get(project)
        return [Part(project, tasks if tasks is not None else span.key, length, tasks is not None)]
    projects = [SEVERAL if len(item.owners.projects) > 1 else next(iter(item.owners.projects), None) for item in items]
    choice = _choice(record, set(projects), links)
    # Work without a task belongs to the last task of its project, or else to the next.
    tasks = [item.owners.tasks for item in items]
    for order in (range(len(items)), range(len(items) - 1, -1, -1)):
        latest: dict[str | None, frozenset[str]] = {}
        for number in order:
            if tasks[number]:
                latest[projects[number]] = tasks[number]
            else:
                tasks[number] = latest.get(projects[number], frozenset())
    blocks = [set() for _ in range(max(-(-length // block), 1))]
    for item, project, found in zip(items, projects, tasks):
        first = min((max(item.start, session.start) - session.start) // block, len(blocks) - 1)
        last = (min(item.end, session.end) - session.start - 1) // block
        for number in range(first, max(first, last) + 1):
            blocks[number].add((project, choice.get(project, found)))
    elapsed: dict[tuple[str | None, frozenset[str]], int] = defaultdict(int)
    matched = 0
    for number, works in enumerate(blocks):
        if works:
            size = min(block, length - number * block)
            matched += size
            for work in _clear(works):
                elapsed[work] += size
    parts = [Part(project, found, length * time // matched if matched else 0, project in choice)
             for (project, found), time in elapsed.items()]
    return sorted(parts, key=lambda part: (-part.elapsed, part.project or '', sorted(part.tasks)))


def build(entries: list[Entry], owners: list[Owners], records: dict[str, list[dict]],
          grace: int, block: int = MIN_SWITCH // 3) -> list[Session]:
    """Return disjoint sessions in order.

    A session ends when there is no activity for longer than the grace period,
    or when activity moves to another task for at least MIN_SWITCH, or to
    another project without a task. Several tasks which overlap or alternate
    for that long conflict.

    An edited session keeps growing with matching activity, unless that edge
    was moved or the session was added by hand.
    """
    links = {task['id']: set(task['projects']) for task in records['tasks']}
    covers = _covers(record for record in records['sessions']
                     if record.get('task_id') is None or record['task_id'] in links)
    windows = [window for window, _ in covers]
    ends = [end for _, end in windows]
    covered: list[list[Item]] = [[] for _ in covers]
    free = []
    for item in _activity(entries, owners):
        if not windows:
            free.append(item)
            continue
        free.extend(item._replace(start=start, end=end)
                    for start, end in _subtract(item.start, item.end, windows, ends))
        for number in range(bisect_right(ends, item.start), len(windows)):
            left, right = windows[number]
            if left > item.start and left >= item.end:
                break
            covered[number].append(item._replace(start=max(left, item.start), end=min(right, item.end)))
    free.sort()
    detected: list[Session] = []
    position = 0
    for left, _ in [*windows, (None, None)]:
        first = position
        while position < len(free) and (left is None or free[position].start < left):
            position += 1
        detected.extend(_detect(free[first:position], grace, links))
    edited = [_edited(record, window, items, grace) for (window, record), items in zip(covers, covered)]
    # A point at the very end starts the next session, unless there is none.
    closing = dict(zip(ends, edited))
    for session in detected:
        if session.start == session.end and session.start in closing:
            closing[session.start].items.extend(session.items)
    detected = [session for session in detected if session.start < session.end or session.start not in closing]
    sessions = sorted(edited + detected, key=lambda session: (session.start, session.end))
    result: list[Session] = []
    for session in sessions:
        previous = result[-1] if result else None
        if previous is not None and session.start - previous.end <= grace:
            if (previous.record is not None and session.record is None
                    and previous.record['end'] == previous.record.get('cover_end')
                    and _continues(previous, session, links)):
                _extend(previous, session)
                continue
            if (previous.record is None and session.record is not None
                    and session.record['start'] == session.record.get('cover_start')
                    and _continues(session, previous, links)):
                _extend(session, previous)
                result.pop()
        result.append(session)
    for session in result:
        _settle(session, links)
        session.parts = _parts(session, links, block)
        if not session.id:
            first = min(session.items)
            session.id = sha256('\0'.join((*entries[first.index].ref, str(session.start))).encode()).hexdigest()[:32]
    return result
