"""Detect sessions in classified activity and apply the user's edits to them."""

import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from hashlib import sha256
from typing import NamedTuple

from ..config import FORGES
from ..model import TRUNKS, Event
from .matching import SECOND, Entry, Owners, is_routine, microseconds, prefer
from .patterns import EXCLUDED
from .tree import Tree

# Shorter runs of another task do not end a session.
MIN_SWITCH = 15 * 60 * SECOND
# Unmatched time below this belongs to the work both before and after it.
MAX_GAP = 30 * 60 * SECOND
_PRESENCE = {'desktop.idle', 'desktop.active'}
# Focus can be accidental, so it only extends work which something else proves.
# So can a single visit to a page.
_SOFT = {'window.focus', 'web.visit'}
# A chat often shows another channel first, so not even many visits prove anything.
_CHAT = re.compile(r'(?:www\.irccloud\.com|app\.slack\.com)(?:/|$)')
# Reading in this many separate minutes is work without other evidence.
MIN_VISITS = 3
# Stands in for a project where several match.
SEVERAL = 'several'
NONE = 'none'

# The tasks detected in a run: none within a project (empty), or activity
# outside any project (None).
Key = frozenset[str] | None
Window = tuple[int, int]
Work = tuple[str | None, frozenset[str]]  # A project and the tasks in it.
Paths = Mapping[str, tuple[str, ...]]  # A project or task after everything above it, by ID.


class Item(NamedTuple):
    """A part of an entry which is not idle or covered by an edited session."""
    start: int
    end: int
    index: int
    owners: Owners
    hard: bool = True
    elsewhere: bool = False  # Known to be about something other than any project.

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
    project: str | None  # Or SEVERAL or EXCLUDED.
    tasks: frozenset[str]  # Several tasks are alternatives.
    elapsed: int
    chosen: bool = False  # By hand, also if it is the project itself.


class Share(NamedTuple):
    """A time in which the same projects and tasks were worked on, all at once."""
    start: int
    end: int
    works: frozenset[Work]


@dataclass
class Run:
    start: int
    end: int
    key: Key
    projects: set[str]

    @property
    def length(self) -> int:
        return self.end - self.start


@dataclass
class Session:
    start: int
    end: int
    key: Key = None
    excluded: bool = False
    # Outside every project and task, so not part of any total.
    unclaimed: bool = False
    parts: list[Part] = field(default_factory=list)
    # When its parts matched, if anything did. The time between belongs to all of them in proportion.
    shares: list[Share] = field(default_factory=list)
    measured: int = 0
    items: list[Item] = field(default_factory=list)
    spans: list[Span] = field(default_factory=list)
    record: dict | None = None
    # The same as it was saved, even if its task was deleted.
    saved: dict | None = None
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


def _idle(entries: list[Entry]) -> dict[str, list[Window]]:
    idle: dict[str, list[Window]] = defaultdict(list)
    for entry in entries:
        if entry.event['type'] == 'desktop.idle':
            idle[entry.event['machine']].append((entry.start, entry.end))
    return {machine: _union(windows) for machine, windows in idle.items()}


def _activity(entries: list[Entry], owners: list[Owners], soft: set[int]) -> list[Item]:
    idle = _idle(entries)
    ends = {machine: [end for _, end in windows] for machine, windows in idle.items()}
    result = []
    for index, (entry, owner) in enumerate(zip(entries, owners, strict=True)):
        if entry.event['type'] in _PRESENCE:
            continue
        hard = index not in soft
        elsewhere = hard and not owner.projects and not owner.tasks and any(
            field in ('project', 'data.cwd') for field, _ in entry.attributes)
        machine = entry.event['machine']
        # A point is a deliberate action, even if the desktop seemed idle. The
        # poller's machine says nothing about where a forge action happened.
        if entry.start == entry.end or machine not in idle or entry.event['source'] in FORGES:
            result.append(Item(entry.start, entry.end, index, owner, hard, elsewhere))
        else:
            result.extend(Item(*window, index, owner, hard, elsewhere)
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
    same task or project, or before the first or after the last match if there
    is more than a focused window, unless it is known to be about something else.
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
    elsewhere = [item.start for item in items if item.elsewhere]
    unknown = [item.start for item in items if item.hard and not item.claimed and not item.elsewhere]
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

    def adjacent(left: int, right: int) -> bool:
        return right - left < MIN_SWITCH or right - left < MAX_GAP and (
            bisect_left(elsewhere, left) == bisect_right(elsewhere, right)
            and bisect_left(unknown, left) < bisect_right(unknown, right))

    lead = stamps[0]
    add(start, lead, last if adjacent(start, lead) else None)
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
        elif idle < MIN_SWITCH or (adjacent(stamp, following) if number + 1 == len(stamps) else (
                idle <= grace or idle < MAX_GAP and bisect_left(elsewhere, stamp) == bisect_left(elsewhere, following) and any(
                    not last.owners.projects.isdisjoint(item.owners.projects) or not last.owners.tasks.isdisjoint(item.owners.tasks)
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
        else:
            result.append(run)
    return result


def _linked(tasks: Key, projects: set[str], paths: Paths) -> bool:
    return bool(tasks) and all(projects <= {paths[task][0]} for task in tasks if task in paths)


def _runs(spans: list[Span], paths: Paths) -> list[Run]:
    runs = _merge_equal([Run(span.start, span.end, span.key, set(span.projects)) for span in spans])
    # Work without a task belongs to an adjacent task in the same project.
    for neighbors in (runs, runs[::-1]):
        previous = None
        for run in neighbors:
            if run.key == frozenset() and previous is not None and _linked(previous.key, run.projects, paths):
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
        run.key, run.projects = target.key, set(target.projects)
        runs = _merge_equal(runs)
    return runs


def _measured(items: Iterable[Item], start: int, end: int) -> int:
    return sum(min(right, end) - max(left, start)
               for left, right in _union((item.start, item.end) for item in items if item.start < item.end)
               if left < end and right > start)


def _detect(items: list[Item], grace: int, paths: Paths) -> Iterator[Session]:
    for block in _blocks(items, grace):
        spans = _spans(block, grace)
        runs = _runs(spans, paths)
        starts = [run.start for run in runs]
        parts: list[list[Item]] = [[] for _ in runs]
        for item in block:
            for number in range(max(bisect_right(starts, item.start) - 1, 0), len(runs)):
                if number and runs[number].start >= item.end and item.start < runs[number].start:
                    break
                parts[number].append(item)
        for run, part in zip(runs, parts):
            within = [span for span in spans if run.start <= span.start and span.end <= run.end]
            yield Session(run.start, run.end, run.key, measured=_measured(part, run.start, run.end),
                          items=part, spans=within)


def _is_within(owners: Owners, node: str, project: str, paths: Paths) -> bool:
    """Whether all which is known about the work on a project is that it is part of one of its tasks."""
    tasks = [task for task in owners.tasks if task in paths and paths[task][0] == project]
    return bool(tasks) and all(node in paths[task] for task in tasks)


def _ignore(record: dict, items: list[Item], paths: Paths) -> list[Item]:
    """Drop matches of the projects ignored in a session, along with the tasks which depend on them.

    If it was said not to be work at all, that includes whatever matches it later. A project which has since become part
    of another one only takes its own work along.
    """
    ignored = set(record.get('ignored', ()))
    if not ignored:
        return items
    moved = {node: paths[node][0] for node in ignored if node in paths and not _is_project(node, paths)}
    result = []
    for item in items:
        projects = item.owners.projects & {EXCLUDED} if NONE in ignored else item.owners.projects - ignored
        projects -= {project for node, project in moved.items() if _is_within(item.owners, node, project, paths)}
        if SEVERAL in ignored and len(projects) > 1:
            projects = frozenset()
        if projects != item.owners.projects:
            tasks = frozenset(task for task in item.owners.tasks if task in paths and paths[task][0] in projects)
            item = item._replace(owners=Owners(projects, tasks))
        result.append(item)
    return result


def _edited(record: dict, cover: Window, items: list[Item], grace: int, paths: Paths) -> Session:
    start, end = max(microseconds(record['start']), cover[0]), min(microseconds(record['end']), cover[1])
    items = _ignore(record, items, paths)
    saved = record
    if record.get('task_id') is not None and record['task_id'] not in paths:
        # Without its task, a session keeps its times and whether it is excluded.
        record = {key: value for key, value in record.items() if key != 'task_id'}
    chosen = (record.get('task_id'), *record.get('tasks', {}).values())
    if any(task is not None for task in chosen) and all(
            item.owners.projects == {EXCLUDED} for item in items if item.claimed):
        # Choosing a task says that this was work after all.
        items = [item._replace(owners=Owners()) for item in items]
    spans = _spans(items, grace) if items else []
    session = Session(start, end, excluded=record['excluded'], record=record, saved=saved, items=items,
                      spans=spans, measured=_measured(items, start, end), id=record['id'])
    if any(item.claimed for item in items):
        session.key = frozenset().union(*(item.owners.tasks for item in items))
    return session


def _candidates(session: Session) -> set[str]:
    return set().union(*(span.projects for span in session.spans))


def _main_projects(session: Session) -> set[str]:
    """The project most of the session went to, or several if they are alternatives."""
    elapsed: dict[str, int] = defaultdict(int)
    for span in session.spans:
        for project in span.projects:
            elapsed[project] += span.end - span.start
    most = max(elapsed.values(), default=0)
    return {project for project, time in elapsed.items() if time == most}


def _main_tasks(session: Session, project: str) -> frozenset[str]:
    """The tasks which most of the work on a project with a task went to."""
    elapsed: dict[frozenset[str], int] = defaultdict(int)
    for span in session.spans:
        if span.key and project in span.projects:
            elapsed[span.key] += span.end - span.start
    return max(elapsed, key=lambda tasks: (elapsed[tasks], sorted(tasks)), default=frozenset())


def _is_project(node: str | None, paths: Paths) -> bool:
    return node is not None and paths.get(node) == (node,)


def _same_main_work(edited: Session, detected: Session, paths: Paths) -> bool:
    """Compare what most of the time went to, as sessions can contain a little of anything."""
    projects = _main_projects(edited)
    if edited.excluded or len(projects) != 1 or EXCLUDED in projects or projects != _main_projects(detected):
        return False
    project, = projects
    chosen = edited.record.get('tasks', {})
    tasks = (_main_tasks(edited, project) if project not in chosen else frozenset()
             if _is_project(chosen[project], paths) else frozenset((chosen[project],)) - {None})
    later = _main_tasks(detected, project)
    return tasks == later or bool(tasks) and not later


def _continues(edited: Session, detected: Session, paths: Paths) -> bool:
    task = edited.record.get('task_id')
    if task is None or _is_project(task, paths):
        # With a task per project, the session was meant to be about several.
        projects = _main_projects if edited.record.get('tasks') else _candidates
        return (_same_work(edited.key, projects(edited), detected.key, projects(detected))
                or _same_main_work(edited, detected, paths))
    if detected.key is None:
        return edited.key is None
    if not detected.key:
        return _linked(frozenset((task,)), _candidates(detected), paths)
    return detected.key == {task}


def _extend(edited: Session, detected: Session, grace: int, paths: Paths) -> None:
    edited.start, edited.end = min(edited.start, detected.start), max(edited.end, detected.end)
    items = _ignore(edited.record, detected.items, paths)
    spans = detected.spans if items == detected.items else _spans(items, grace)
    edited.items = sorted(edited.items + items)
    edited.spans = sorted(edited.spans + spans, key=lambda span: span[:2])
    edited.measured += detected.measured


def _covers(records: Iterable[dict]) -> list[tuple[Window, dict]]:
    """Divide the time between edits. The time of a session wins over what another only covers."""
    result: list[tuple[Window, dict]] = []
    for record in sorted(records, key=lambda record: (record['start'], record['id'])):
        own_start, own_end = microseconds(record['start']), microseconds(record['end'])
        start = min(microseconds(record.get('cover_start', record['start'])), own_start)
        end = max(microseconds(record.get('cover_end', record['end'])), own_end)
        if result:
            (left, right), previous = result[-1]
            # Concurrent edits can overlap.
            right = min(right, max(microseconds(previous['end']), own_start))
            if right >= own_end:
                continue
            result[-1] = (left, right), previous
            start = max(start, right)
        result.append(((start, end), record))
    return result


def _unclaimed(session: Session) -> bool:
    """Whether a session is outside every project and task. An edited one can contain a little of them."""
    if session.record is None:
        return session.key is None
    if (session.record.get('task_id') is not None or any(session.record.get('tasks', {}).values())
            or 'task_id' not in session.record and session.key):
        return False
    owned = sum(max(min(span.end, session.end) - max(span.start, session.start), 0)
                for span in session.spans if span.projects)
    return owned < MIN_SWITCH and owned * 2 < session.end - session.start


def _origin(owners: Owners, record: dict, paths: Paths) -> str | None:
    """Return the project which matched, as choices are stored by it.

    One with a choice which has since become part of another task still stands for its own work.
    """
    if len(owners.projects) > 1:
        return SEVERAL
    project = next(iter(owners.projects), None)
    if project is None or not record.get('tasks'):
        return project
    moved = [node for node in record['tasks'] if node in paths and not _is_project(node, paths)
             and _is_within(owners, node, project, paths)]
    return max(moved, key=lambda node: len(paths[node]), default=project)


def _work(task: str | None, project: str | None, paths: Paths) -> Work:
    """Return what choosing a task for a project makes of it. Another project, or a task of one, moves it there."""
    if task is None and project in paths:
        task = project
    if task is None:
        return project, frozenset()
    return paths[task][0], frozenset() if _is_project(task, paths) else frozenset((task,))


def _choice(record: dict, projects: set[str | None], paths: Paths) -> dict[str | None, Work]:
    """Return what was chosen by hand for some of the projects in a session."""
    tasks: dict[str | None, str | None] = {}
    if 'task_id' in record:
        task = record['task_id']
        # If the task does not belong to anything in the session, all of it was meant.
        tasks = dict.fromkeys(projects if task is None else projects & {paths[task][0]} or projects, task)
    # A project whose task was deleted falls back to detection.
    tasks |= {None if project == NONE else project: task
              for project, task in record.get('tasks', {}).items() if task is None or task in paths}
    return {project: _work(task, project, paths) for project, task in tasks.items()}


def origins(session: Session, projects: Iterable[str | None], paths: Paths) -> list[str]:
    """List the projects which matched what now counts for some projects, as choices are stored by the former."""
    matched = {_origin(item.owners, session.record or {}, paths) for item in session.items if item.claimed}
    choice = _choice(session.record or {}, matched, paths)
    found = {project for project in matched if choice.get(project, (project,))[0] in projects}
    return sorted(project or NONE for project in found or projects)


def _clear(works: set[Work], over: dict[str, set[str]]) -> set[Work]:
    """Drop work which loses to another project, or is ambiguous if something else explains the same time."""
    found = frozenset(project for project, _ in works if project in over)
    lost = found - prefer(found, over)
    works = {work for work in works if work[0] not in lost}
    for unclear in (EXCLUDED, SEVERAL):
        works = {work for work in works if work[0] != unclear} or works
    return {(project, tasks) for project, tasks in works if not (
        len(tasks) > 1 and any(other == project and len(others) == 1 for other, others in works)
        or project is None and any(other is not None and others == tasks for other, others in works))}


def _merge_time_sources(record: dict) -> Iterator[dict]:
    for source in record.get('merged_from', ()):
        if 'task_id' in source or 'merged_from' not in source:
            yield source
        else:
            yield from _merge_time_sources(source)


def _manual_merge_parts(session: Session, record: dict, paths: Paths) -> list[Part]:
    """Use manual time as evidence of the project when there are no matching entries."""
    elapsed: dict[str | None, int] = defaultdict(int)
    for source in _merge_time_sources(record):
        if (task := source.get('task_id')) not in paths:
            continue
        project = _origin(Owners(frozenset((paths[task][0],)), frozenset((task,))), record, paths)
        start = max(microseconds(source['start']), session.start)
        end = min(microseconds(source['end']), session.end)
        if start < end:
            elapsed[project] += end - start
    choice = _choice(record, set(elapsed), paths)
    if elapsed.keys().isdisjoint(choice):
        return []
    matched, length = sum(elapsed.values()), session.end - session.start
    # As with matched entries, divide the remaining time in proportion to the evidence.
    return [Part(*choice.get(project, (project, frozenset())), length * time // matched, project in choice)
            for project, time in sorted(elapsed.items(), key=lambda item: (-item[1], item[0] or ''))]


def _divide(session: Session, paths: Paths, block: int, over: dict[str, set[str]]) -> tuple[list[Part], list[Share]]:
    """Divide a session between everything worked on, which can add up to more than its length.

    Whatever matches during a block gets all of it, except projects which another one wins over. That takes more than soft
    evidence. Blocks without a match are divided in proportion to the others.
    """
    length = session.end - session.start
    record = session.record or {}
    if session.unclaimed:
        return [Part(None, frozenset(), length)], []
    items = sorted(item for item in session.items if item.claimed and item.start <= session.end and (
        item.end > session.start or item.start == session.start))
    if not items:
        # Only the time around it matched, or a session was added by hand.
        chosen = record.get('task_id')
        span = max((span for span in session.spans if span.key is not None),
                   key=lambda span: span.end - span.start, default=None)
        if span is None:
            if record.get('tasks') and (parts := _manual_merge_parts(session, record, paths)):
                return parts, []
            span = Span(0, 0, frozenset(), frozenset())
        projects = span.projects or (frozenset((paths[chosen][0],)) if chosen is not None else frozenset())
        project = next(iter(projects), None) if len(projects) < 2 else SEVERAL
        origin = _origin(Owners(projects, span.key or frozenset()), record, paths)
        work = _choice(record, {origin}, paths).get(origin)
        return [Part(*(work or (project, span.key)), length, work is not None)], []
    projects = [SEVERAL if len(item.owners.projects) > 1 else next(iter(item.owners.projects), None) for item in items]
    origin = [_origin(item.owners, record, paths) for item in items]
    choice = _choice(record, set(origin) - {EXCLUDED}, paths)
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
    winners: list[set[str | None]] = [set() for _ in blocks]
    for item, project, found, matched_by in zip(items, projects, tasks, origin):
        work = choice.get(matched_by, (project, found))
        first = min((max(item.start, session.start) - session.start) // block, len(blocks) - 1)
        last = (min(item.end, session.end) - session.start - 1) // block
        for number in range(first, max(first, last) + 1):
            blocks[number].add(work)
            if item.hard or matched_by in choice:
                winners[number].add(work[0])
    elapsed: dict[Work, int] = defaultdict(int)
    matched = 0
    shares: list[Share] = []
    for number, works in enumerate(blocks):
        if works:
            size = min(block, length - number * block)
            matched += size
            clear = frozenset(_clear(works, {
                project: others if project in winners[number] else set() for project, others in over.items()}))
            for work in clear:
                elapsed[work] += size
            start = session.start + number * block
            if shares and shares[-1].end == start and shares[-1].works == clear:
                start = shares.pop().start
            shares.append(Share(start, session.start + number * block + size, clear))
    chosen = set(choice.values())
    parts = [Part(*work, length * time // matched if matched else 0, work in chosen) for work, time in elapsed.items()]
    return sorted(parts, key=lambda part: (-part.elapsed, part.project or '', sorted(part.tasks))), shares


def _cut(session: Session, start: int, end: int) -> Session | None:
    """Return the part of a detected session which edited ones leave, if anything happened in it."""
    items = [item._replace(start=max(item.start, start), end=min(item.end, end)) for item in session.items
             if item.start < end and item.end > start or start <= item.start == item.end <= end
             and (item.start < end or end in (start, session.end))]
    if not items:
        return None
    if start > session.start:
        start = min(items).start
    spans = [span._replace(start=max(span.start, start), end=min(span.end, end)) for span in session.spans
             if span.start < end and span.end > start or start == end and span.start <= start <= span.end]
    key = session.key if any(item.claimed for item in items) else None
    return Session(start, end, key, measured=_measured(items, start, end), items=sorted(items), spans=spans)


def _join(previous: Session, session: Session) -> None:
    """Continue a session after a gap, which belongs to the work on both sides."""
    _, _, key, projects = previous.spans[-1]
    previous.spans += [Span(previous.end, session.start, key, projects), *session.spans]
    previous.end = session.end
    previous.items = sorted(previous.items + session.items)
    previous.measured += session.measured


def _is_idle(idle: dict[str, list[Window]], start: int, end: int) -> bool:
    return any(left < end and right > start for windows in idle.values() for left, right in windows)


def _sessions(entries: list[Entry], owners: list[Owners], soft: set[int], records: list[dict],
              paths: Paths, grace: int, lead: int, block: int, over: dict[str, set[str]]) -> list[Session]:
    covers = _covers(records)
    windows = [window for window, _ in covers]
    ends = [end for _, end in windows]
    activity = _activity(entries, owners, soft)
    # Detect from all activity, so that an edit does not change the sessions around it.
    idle = _idle(entries)
    detected: list[Session] = []
    for session in _detect(activity, grace, paths):
        previous = detected[-1] if detected else None
        # The lead-in would claim most of such a gap anyway.
        if (previous is not None and session.key is not None
                and grace < session.start - previous.end <= grace + lead
                and _same_work(previous.key, _candidates(previous), session.key, _candidates(session))
                and not _is_idle(idle, previous.end, session.start)):
            _join(previous, session)
        else:
            detected.append(session)
    # The lead-in of an edited session can start with the last entry of the one before, which keeps it.
    starts = {start for start, _ in windows}
    before = {id(session): session for session in detected
              if session.end in starts and (lead or session.start < session.end)
              and not any(start < session.end < end for start, end in windows)}
    last = {item for session in before.values() for item in session.items if item.start == session.end}
    covered: list[list[Item]] = [[] for _ in covers]
    for item in activity:
        if item in last:
            continue
        for number in range(bisect_right(ends, item.start), len(windows)):
            left, right = windows[number]
            if left > item.start and left >= item.end:
                break
            covered[number].append(item._replace(start=max(left, item.start), end=min(right, item.end)))
    edited = [_edited(record, window, items, grace, paths) for (window, record), items in zip(covers, covered)]
    closing = dict(zip(ends, edited))
    sessions = list(edited)
    for session in detected:
        rest = list(_subtract(session.start, session.end, windows, ends))
        if id(session) in before and session.start == session.end:
            rest = [(session.start, session.end)]
        # A point at the very end starts the next session, unless there is none.
        if session.end in closing and (id(session) in before or any(_subtract(session.end, session.end, windows, ends))):
            edit = closing[session.end]
            edit.items.extend(_ignore(edit.record, [item for item in session.items if item.start == session.end], paths))
            rest = [(start, end) for start, end in rest if start < end]
        if rest == [(session.start, session.end)]:
            sessions.append(session)
        else:
            sessions.extend(part for start, end in rest if (part := _cut(session, start, end)) is not None)
    sessions.sort(key=lambda session: (session.start, session.end))
    result: list[Session] = []
    for session in sessions:
        previous = result[-1] if result else None
        if previous is not None and session.start - previous.end <= grace:
            if (previous.record is not None and session.record is None
                    and previous.record['end'] == previous.record.get('cover_end')
                    and _continues(previous, session, paths)):
                _extend(previous, session, grace, paths)
                continue
            if (previous.record is None and session.record is not None
                    and session.record['start'] == session.record.get('cover_start')
                    and _continues(session, previous, paths)):
                _extend(session, previous, grace, paths)
                result.pop()
        result.append(session)
    known = {session.id for session in result if session.id}
    for session in result:
        session.unclaimed = _unclaimed(session)
        session.parts, session.shares = _divide(session, paths, block, over)
        if not session.id:
            first = min(session.items)
            session.id = sha256('\0'.join((*entries[first.index].ref, str(session.start))).encode()).hexdigest()[:32]
            while session.id in known:
                # An edited session has it, but was moved away from what this one starts with.
                session.id = sha256(session.id.encode()).hexdigest()[:32]
            known.add(session.id)
    return result


def _lead_in(sessions: list[Session], entries: list[Entry], paths: Paths, lead: int, block: int,
             over: dict[str, set[str]]) -> None:
    """Add the time before the first activity, unless something else is known about it."""
    idle = _idle(entries)
    previous = 0
    for session in sessions:
        if session.record is None and not session.unclaimed:
            start = max(session.start - lead, previous)
            event = entries[min(session.items).index].event
            if event['source'] not in FORGES:
                windows = idle.get(event['machine'], [])
                if number := bisect_left(windows, (session.start,)):
                    start = max(start, min(windows[number - 1][1], session.start))
            if start < session.start:
                session.start = start
                session.spans[0] = session.spans[0]._replace(start=start)
                session.parts, session.shares = _divide(session, paths, block, over)
        previous = max(previous, session.end)


def _stretches(sessions: list[Session], grace: int) -> Iterator[list[Session]]:
    """Group sessions without a break between them."""
    group: list[Session] = []
    for session in sessions:
        if group and session.start - group[-1].end > grace:
            yield group
            group = []
        group.append(session)
    if group:
        yield group


def is_visit(event: Event) -> bool:
    return event['type'] == 'web.visit' and not _CHAT.match(str(event.get('data', {}).get('page', '')))


def _is_soft(event: Event) -> bool:
    if event['type'] == 'shell.command':
        return True  # It only mentions a project. Where it ran is not recorded.
    # Mirrors push by themselves. What is pushed by hand has commits as well.
    return is_routine(event) or event['type'] in _SOFT or event['type'] == 'git.push' and event.get('branch') in TRUNKS


def _often(items: Iterable[Item], of: Callable[[Owners], frozenset[str]]) -> set[str]:
    """Return what was visited often enough to prove work on it."""
    minutes: dict[str, set[int]] = defaultdict(set)
    for item in items:
        for owner in of(item.owners):
            minutes[owner].add(item.start // (60 * SECOND))
    return {owner for owner, found in minutes.items() if len(found) >= MIN_VISITS}


def _confirm(sessions: list[Session], owners: list[Owners], soft: set[int], visits: set[int],
             paths: Paths, grace: int) -> list[Owners]:
    """Limit soft evidence to the projects and tasks which something proves in the same stretch."""
    kept: dict[int, Owners] = {}
    for stretch in _stretches(sessions, grace):
        items = [item for session in stretch for item in session.items]
        # Excluding a window needs no other evidence.
        projects = {EXCLUDED}.union(*(item.owners.projects for item in items if item.index not in soft))
        tasks = set().union(*(item.owners.tasks for item in items if item.index not in soft))
        read = [item for item in items if item.index in visits]
        projects |= _often(read, lambda owner: owner.projects)
        tasks |= _often(read, lambda owner: owner.tasks)
        for session in stretch:
            # What was chosen for an edited session only counts there.
            choices = (session.record or {}).get('tasks', {})
            chosen = {(session.record or {}).get('task_id'), *choices, *choices.values()} & paths.keys()
            allowed = projects.union(choices, (paths[task][0] for task in chosen)), tasks | chosen
            for item in session.items:
                if item.index in soft:
                    # Edits can divide an entry between several sessions.
                    other = kept.get(item.index, Owners())
                    kept[item.index] = Owners(other.projects | item.owners.projects & allowed[0],
                                              other.tasks | item.owners.tasks & allowed[1])
    return [kept.get(index, owner) for index, owner in enumerate(owners)]


class _Segment(NamedTuple):
    """Sessions which depend on nothing but these fields. Their items count entries from `first`."""
    first: int
    entries: list[Entry]
    owners: list[Owners]
    sessions: list[dict]
    paths: Paths
    overridden: list[int]


class Cache:
    """The latest sessions by the start of their segment, to only build them again if it changes."""

    def __init__(self) -> None:
        self.policy: tuple = ()
        self.segments: dict[int, tuple[_Segment, list[Session]]] = {}


def _segments(entries: list[Entry], records: Iterable[dict], gap: int) -> Iterator[tuple[int, range, list[dict]]]:
    """Divide time where neither entries nor edited sessions are within `gap` of each other."""
    covers = []
    for record in records:
        stamps = [microseconds(record[key]) for key in ('start', 'end', 'cover_start', 'cover_end') if key in record]
        covers.append((min(stamps), max(stamps), record))
    covers.sort(key=lambda cover: cover[:2])
    first = number = position = 0
    start = end = None
    found: list[dict] = []
    while number < len(entries) or position < len(covers):
        edited = number == len(entries) or position < len(covers) and covers[position][0] < entries[number].start
        left, right = covers[position][:2] if edited else entries[number][1:3]
        if end is None:
            start, end = left, right
        elif left - end > gap:
            yield start, range(first, number), found
            first, found, start, end = number, [], left, right
        if edited:
            found.append(covers[position][2])
            position += 1
        else:
            number += 1
        end = max(end, right)
    if end is not None:
        yield start, range(first, number), found


def _shift(sessions: list[Session], by: int) -> list[Session]:
    if not by:
        return sessions
    return [replace(session, items=[item._replace(index=item.index + by) for item in session.items]) for session in sessions]


def build(entries: list[Entry], owners: list[Owners], records: dict[str, list[dict]],
          grace: int, block: int = MIN_SWITCH // 3, lead: int = 0, cache: Cache | None = None) -> list[Session]:
    """Return disjoint sessions in order.

    A session ends when there is no activity for longer than the grace period,
    or when activity moves to another task for at least MIN_SWITCH, or to
    another project without a task. Several tasks which overlap or alternate
    for that long stay in one session.

    Focused windows, chats, other pages, shell commands, agent commands without
    arguments and pushes to a trunk only count for what has other evidence in the same stretch
    of work, or enough visits to pages other than chats.

    An edited session keeps growing with matching activity, unless that edge
    was moved or the session was added by hand.

    Detected sessions start up to `lead` before their first activity. The same
    work continues after a gap of up to that much more than the grace period,
    unless the desktop was idle.

    With a cache, only build what has changed since the last call with it.
    """
    tree = Tree(records['tasks'])
    paths = {node: tree.path(node) for node in tree}
    refs = {tuple(entry['ref']) for entry in records['entries']}
    overridden = [index for index, entry in enumerate(entries) if entry.ref in refs] if refs else []
    policy = grace, block, lead, {project['id']: set(project['over']) for project in tree.projects}
    previous = cache.segments if cache is not None and cache.policy == policy else {}
    latest = {}
    result: list[Session] = []
    for start, numbers, edits in _segments(entries, records['sessions'], max(grace + lead, MAX_GAP)):
        first, last = numbers.start, numbers.stop
        part = owners[first:last]
        tasks = set().union(*(owner.tasks for owner in set(part)),
                            *((record.get('task_id'), *record.get('tasks', {}), *record.get('tasks', {}).values(),
                               *record.get('ignored', ())) for record in edits))
        for record in edits:
            if record.get('tasks'):
                tasks.update(source.get('task_id') for source in _merge_time_sources(record))
        segment = _Segment(first, entries[first:last], part, edits, {task: paths[task] for task in tasks & paths.keys()},
                           [index - first for index in overridden[bisect_left(overridden, first):bisect_left(overridden, last)]])
        known, sessions = previous.get(start, (None, []))
        if known is None or known[1:] != segment[1:]:
            sessions = _shift(_build(segment, *policy), first)
        elif known.first != first:
            sessions = _shift(sessions, first - known.first)
        latest[start] = segment, sessions
        result += sessions
    if cache is not None:
        cache.policy, cache.segments = policy, latest
    return result


def _build(segment: _Segment, grace: int, block: int, lead: int, over: dict[str, set[str]]) -> list[Session]:
    _, entries, owners, edits, paths, overridden = segment
    soft = {index for index, entry in enumerate(entries) if _is_soft(entry.event)}.difference(overridden)
    visits = {index for index in soft if is_visit(entries[index].event)}
    # A command is still something done by hand, so it keeps a session going without a project.
    passive = {index for index in soft if entries[index].event['type'] != 'shell.command'}
    while True:
        sessions = _sessions(entries, owners, passive, edits, paths, grace, lead, block, over)
        confirmed = _confirm(sessions, owners, soft, visits, paths, grace)
        if confirmed == owners:
            # Only now, as it does not shorten the gaps between sessions.
            _lead_in(sessions, entries, paths, lead, block, over)
            return sessions
        # Without some of the matches, sessions can end elsewhere.
        owners = confirmed
