"""Summarize sessions over a local period."""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from typing import NamedTuple
from zoneinfo import ZoneInfo

from ..config import seconds
from ..model import Event
from .matching import SECOND, Entry, Matcher, Owners
from .patterns import EXCLUDED, TITLE, UNCLAIMED, Patterns, Reason
from .periods import CALENDAR, calendar_slices, midnight, next_date, parse_date
from .projects import SELECTORS, selector_path, selector_value
from .sessions import NONE, SEVERAL, Part, Session
from .strength import strength
from .tree import Tree

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_RAW = ('source', 'machine', 'repository', 'branch')
GROUPS = (*CALENDAR, 'project', 'task', 'subtask', *_RAW)
_HINTS = ('project', 'data.repository', 'data.title_matches', 'data.app')


def moment(value: int) -> datetime:
    return _EPOCH + timedelta(microseconds=value)


def stamp(value: int) -> str:
    return moment(value).isoformat(timespec='microseconds').removesuffix('+00:00') + 'Z'


class Ledger(NamedTuple):
    """Everything needed to report on the journal."""
    entries: list[Entry]
    owners: list[Owners]
    sessions: list[Session]
    records: dict[str, list[dict]]
    policy: dict
    tree: Tree


@dataclass(frozen=True)
class Query:
    zone: ZoneInfo
    start: date | None
    end: date | None
    groups: tuple[str, ...]
    # An empty string selects what does not count as work, or has no task. The
    # project can also be only the UNCLAIMED or EXCLUDED part of that, and the task a project.
    project: str | None
    task: str | None
    own: bool  # Only work on none of the tasks below.
    filters: tuple[Matcher, ...]


def _find(tree: Tree, records: dict[str, list[dict]], kind: str, value: str) -> str:
    """Find a project or task by ID, path or name. A task can also be a project."""
    if value == NONE:
        return ''
    if kind == 'project' and value in (UNCLAIMED, EXCLUDED):
        return value
    rows = tree.projects if kind == 'project' else records['tasks']
    for matches in (lambda row: value == row['id'], lambda row: row['id'] in tree and value == tree.name(row['id']),
                    lambda row: value == row['name']):
        if found := [row['id'] for row in rows if matches(row)]:
            if len(found) == 1:
                return found[0]
            raise ValueError(f'several {kind}s named {value!r}; use their ID or path, such as Project/Task')
    raise ValueError(f'no {kind} named {value!r}')


def parse(params: Mapping[str, str], records: dict[str, list[dict]], policy: dict) -> Query:
    params = dict(params)
    zone = ZoneInfo(policy['timezone'])
    start = parse_date(params.pop('after')) if 'after' in params else None
    end = parse_date(params.pop('before')) if 'before' in params else None
    period = params.pop('date', None)
    if period is None and start is None and end is None:
        period = datetime.now(zone).date().isoformat()[:7]
    if period is not None and period != 'all':
        day = parse_date(period, prefix=True)
        following = next_date(day, ('year', 'month', 'day')[period.count('-')])
        start = day if start is None else max(start, day)
        end = following if end is None else min(end, following)
    if start is not None and end is not None and start >= end:
        raise ValueError('report start must be earlier than end')
    groups = tuple(part.strip() for part in params.pop('group_by', 'project,task').split(','))
    if len(set(groups)) != len(groups) or not set(groups) <= set(GROUPS):
        raise ValueError(f'group by one or more of {", ".join(GROUPS)}')
    project, task = params.pop('project', None), params.pop('task', None)
    subtask = params.pop('subtask', None)
    if subtask not in (None, NONE):
        raise ValueError(f'select a subtask with the task filter; the subtask filter can only be {NONE}')
    filters = []
    for key, value in params.items():
        if key not in SELECTORS and not (key.startswith('data.') and all(key.split('.'))):
            raise ValueError(f'unknown report filter: {key!r}')
        filters.append(Matcher([{'id': key, 'match': [{'field': key, 'value': value}]}]))
    tree = Tree(records['tasks'])
    project, task = (_find(tree, records, kind, value) if value is not None else None for kind, value in (('project', project), ('task', task)))
    return Query(zone, start, end, groups, project, task, subtask is not None, tuple(filters))


Rounded = list[tuple[Part, int]]  # The parts of a session with their rounded time.


def part_status(part: Part) -> str:
    if part.project == EXCLUDED:
        return 'excluded'
    return 'conflict' if len(part.tasks) > 1 else 'assigned' if part.tasks else 'unassigned'


def is_excluded(session: Session) -> bool:
    """Whether nothing in a session counts, either by choice or because of the rules."""
    return session.excluded or all(part.project == EXCLUDED for part in session.parts)


def status(session: Session, parts: Rounded) -> str:
    """Summarize the parts of a session, except those which round to zero next to others."""
    if is_excluded(session):
        return 'excluded'
    if session.unclaimed:
        return 'unclaimed'
    found = {part_status(part) for part, time in parts if time}
    found = found or set(map(part_status, session.parts))
    return next(name for name in ('conflict', 'unassigned', 'assigned') if name in found)


def _task(part: Part) -> str | None:
    return next(iter(part.tasks)) if len(part.tasks) == 1 else None


def is_settled(session: Session, part: Part) -> bool:
    """Whether a part was decided by hand, which outside any project means that it is not work."""
    return part.chosen or session.unclaimed and session.record is not None and (
        'task_id' in session.record or 'ignored' in session.record)


def _path(ledger: Ledger, part: Part) -> tuple[str, ...]:
    """List the project which a part surely counts for and its tasks, the most specific last."""
    if part.project not in ledger.tree:
        return ()
    return ledger.tree.shared(part.tasks) or (part.project,)


def _needs_task(ledger: Ledger, session: Session, part: Part, time: int) -> bool:
    """Whether a part needs a decision, unless made by hand. It does until no task divides its work any further."""
    if not time or not ledger.records['tasks'] or is_settled(session, part):
        return False
    path = _path(ledger, part)
    return not path or len(part.tasks) > 1 or bool(ledger.tree.children(path[-1]))


def needs_review(ledger: Ledger, session: Session, parts: Rounded) -> bool:
    """Whether a session needs a decision, either on a task or between projects."""
    if not any(time for _, time in parts):
        return False
    return (any(_needs_task(ledger, session, part, time) for part, time in parts)
            or not session.unclaimed and any(len(item.owners.projects) > 1 for item in session.items))


def undecided(ledger: Ledger, session: Session) -> list[str]:
    """List the projects whose part of the session needs a task."""
    return [part.project or NONE for part, time in rounded(session, _increment(ledger.policy))
            if _needs_task(ledger, session, part, time)]


def _to_review(ledger: Ledger, session: Session, parts: Rounded) -> set[str]:
    """List the projects with a part of the session which needs a decision, and the tasks which it is on already."""
    if not needs_review(ledger, session, parts):
        return set()
    shared = set().union(*(item.owners.projects for item in session.items if len(item.owners.projects) > 1))
    return {node for part, time in parts if part.project in shared or _needs_task(ledger, session, part, time)
            for node in (part.project or NONE, *_path(ledger, part))}


def pending_dates(ledger: Ledger) -> list[str]:
    """List the days, at any time, on which a session starts that needs a decision."""
    zone, increment = ZoneInfo(ledger.policy['timezone']), _increment(ledger.policy)
    return sorted({moment(session.start).astimezone(zone).date().isoformat() for session in ledger.sessions
                   if needs_review(ledger, session, rounded(session, increment))})


def _round(value: int, increment: int) -> int:
    return (value + increment // 2) // increment * increment if increment else value


def rounded(session: Session, increment: int) -> Rounded:
    """Round each part of a session. The longest gets everything if none of them would count."""
    if is_excluded(session):
        return [(part, 0) for part in session.parts]
    result = [(part, 0 if part.project == EXCLUDED else _round(part.elapsed, increment)) for part in session.parts]
    if not any(time for _, time in result):
        number, longest = next((number, part) for number, (part, _) in enumerate(result) if part.project != EXCLUDED)
        excluded = sum(part.elapsed for part in session.parts if part.project == EXCLUDED)
        result[number] = longest, _round(session.end - session.start - excluded, increment)
    return result


def _uncounted(session: Session, increment: int) -> Rounded:
    """Return what does not count as work in a session, which is all of it unless something else does.

    Its project is EXCLUDED if that was decided by hand or by the rules, or else UNCLAIMED.
    """
    whole = session.unclaimed or is_excluded(session)
    decided = not session.unclaimed or is_excluded(session) or any(is_settled(session, part) for part in session.parts)
    time = session.end - session.start if whole else sum(part.elapsed for part in session.parts if part.project == EXCLUDED)
    return [(Part(EXCLUDED if decided else UNCLAIMED, frozenset(), time), _round(time, increment))] if time or whole else []


def _increment(policy: dict) -> int:
    value = policy['rounding']
    return seconds('report.rounding', value) * SECOND if value != '0m' else 0


def _raw_label(ledger: Ledger, session: Session, name: str) -> str | None:
    path = selector_path(name)
    labels = {value for item in session.items
              if isinstance(value := selector_value(ledger.entries[item.index].event, path, None), str)}
    return '(multiple)' if len(labels) > 1 else next(iter(labels), None)


def _together(session: Session, chosen: Mapping[tuple, str]) -> dict[frozenset[str], float]:
    """Divide the elapsed time of some parts, by project and tasks, by which of their names were worked on at once."""
    result: dict[frozenset[str], float] = defaultdict(float)
    if not session.shares:
        for part in session.parts:
            if name := chosen.get((part.project, part.tasks)):
                result[frozenset((name,))] += part.elapsed
        return result
    length, matched = session.end - session.start, sum(share.end - share.start for share in session.shares)
    for share in session.shares:
        if names := frozenset(chosen[work] for work in share.works if work in chosen):
            result[names] += length * (share.end - share.start) / matched
    return result


def _lanes(session: Session) -> list[dict]:
    """List which projects to show when, if there are several. Time without a match continues what was before."""
    order = list(dict.fromkeys(part.project for part in session.parts))
    result: list[dict] = []
    if len(order) < 2:
        return result
    for share in session.shares:
        projects = [project or NONE for project in order if any(project == other for other, _ in share.works)]
        if result and result[-1]['projects'] == projects:
            continue
        start = share.start - session.start if result else 0
        if result:
            result[-1]['end'] = _seconds(start)
        result.append({'start': _seconds(start), 'end': _seconds(session.end - session.start), 'projects': projects})
    return result


@dataclass
class _Row:
    actual: float = 0
    rounded: float = 0
    sessions: list[str] = field(default_factory=list)


def _seconds(value: float) -> float:
    return round(value / SECOND, 6)


def _tags(events: Iterable[Event]) -> list[dict[str, str | bool]]:
    """List the branches, issues and pull requests of a session, each as the filters which find it.

    Issues and pull requests also have their `title`, if known, and are `visited` if there is only a visit to their page.
    """
    tags: dict[tuple, dict[str, str | bool]] = {}
    for event in events:
        data = event.get('data', {})
        if 'branch' in event:
            tags.setdefault(('branch', event['branch']), {})
        if 'item_number' in data:
            tag = tags.setdefault(('item', data.get('repository'), data.get('item_kind'), data['item_number']), {})
            if 'item_title' in data:
                tag['title'] = data['item_title']
            tag['visited'] = tag.get('visited', True) and event['source'] == 'firefox'
    fields = {'branch': ('branch',), 'item': ('repository', 'data.item_kind', 'data.item_number')}
    return [{field: str(value) for field, value in zip(fields[kind], values) if value is not None} | tag
            for (kind, *values), tag in tags.items()]


def _joins(record: dict) -> Iterable[tuple[str, str]]:
    previous = None
    for source in record.get('merged_from', []):
        if previous is not None:
            yield previous['end'], source['start']
        yield from _joins(source)
        previous = source


def _session_joins(session: Session) -> list[dict[str, str]]:
    if not session.record or 'merged_from' not in session.record:
        return []
    start, end = stamp(session.start), stamp(session.end)
    return [{'left': left, 'right': right} for left, right in _joins(session.record) if start <= left <= right <= end]


def _is_message(entry: Entry) -> bool:
    """Whether an entry has text to read, unlike a command without arguments."""
    text = next((value.strip() for key, value in entry.attributes if key == 'data.text'), '')
    return bool(text) and (entry.event['type'] != 'agent.command' or len(text.split()) > 1)


def _light(ledger: Ledger, session: Session, parts: Rounded) -> dict:
    owners = {item.index: item.owners for item in session.items}
    entries = [ledger.entries[index] for index in owners]
    tasks = {_task(part) for part in session.parts if part.project != EXCLUDED}
    unmatched = Counter(attribute for index, owner in owners.items() if not owner.projects
                        for attribute in ledger.entries[index].attributes if attribute[0] in _HINTS)
    return {
        'id': session.id, 'start': stamp(session.start), 'end': stamp(session.end), 'joins': _session_joins(session),
        'actual_seconds': _seconds(session.end - session.start),
        'rounded_seconds': _seconds(sum(time for _, time in parts)),
        'measured_seconds': _seconds(session.measured),
        'status': status(session, parts), 'task_id': tasks.pop() if len(tasks) == 1 else None,
        'parts': [{'project_id': part.project, 'task_id': _task(part),
                   'candidates': sorted(part.tasks) if len(part.tasks) > 1 else [], 'labelled': is_settled(session, part),
                   'actual_seconds': _seconds(part.elapsed), 'rounded_seconds': _seconds(time),
                   'needs_review': _needs_task(ledger, session, part, time)}
                  for part, time in parts],
        'lanes': _lanes(session),
        'ambiguous': sorted({tuple(sorted(owner.projects)) for owner in owners.values()
                             if len(owner.projects) > 1}),
        'sources': Counter(entry.event['source'] for entry in entries),
        'tags': _tags(entry.event for entry in entries),
        'message_count': sum(map(_is_message, entries)) if _in_project(session) else 0,
        'hints': [value for (_, value), _ in unmatched.most_common(3)],
        'needs_review': needs_review(ledger, session, parts),
        'edited': session.record is not None,
    }


def _columns(ledger: Ledger, query: Query) -> tuple[str, list[str]]:
    """Divide the period into days, or into months or years if there would be too many. A single day has hours."""
    if not ledger.sessions:
        return 'day', []
    first = query.start or moment(ledger.sessions[0].start).astimezone(query.zone).date()
    end = query.end or moment(max(session.end for session in ledger.sessions)).astimezone(query.zone).date() + timedelta(1)
    days = (end - first).days
    if days == 1:
        return 'hour', [hour for hour, _ in calendar_slices(midnight(first, query.zone), midnight(end, query.zone), query.zone, 'hour')]
    unit = 'day' if days <= 62 else 'month' if days <= 3 * 366 else 'year'
    result = []
    day = date.fromisoformat(first.isoformat()[:CALENDAR[unit]] + '-01' * (2 - ('year', 'month', 'day').index(unit)))
    while day < end:
        result.append(day.isoformat()[:CALENDAR[unit]])
        day = next_date(day, unit)
    return unit, result


def report(ledger: Ledger, query: Query) -> dict:
    """Export version 4, along with the sessions it covers.

    Sessions are clipped to the period, and their parts apportioned to calendar
    groups by elapsed time, after rounding. Filters other than the project and
    task select whole sessions with a matching entry; those two select only
    matching parts. Without a project, that is all which does not count otherwise:
    unclaimed sessions, and what is excluded. That is divided by whether it was decided.
    Subtasks also count for their parent. Work is grouped by the `task` below
    the selected one, and by the most specific `subtask` below that. The chart
    is divided by the level below what is selected, or else by project.
    """
    after = midnight(query.start, query.zone) if query.start is not None else None
    before = midnight(query.end, query.zone) if query.end is not None else None
    calendar = max((name for name in query.groups if name in CALENDAR), key=CALENDAR.__getitem__, default=None)
    names = {row['id']: row['name'] for row in ledger.records['tasks']}
    names |= {SEVERAL: 'Several projects', UNCLAIMED: 'Unassigned', EXCLUDED: 'Not work'}
    uncounted = query.project in ('', UNCLAIMED, EXCLUDED)
    paths: dict[str, str] = {}
    selected = len(ledger.tree.path(query.task or query.project))
    depth = max(selected, 1)
    increment = _increment(ledger.policy)
    totals = dict.fromkeys(('actual', 'rounded', 'elapsed', 'unassigned', 'conflict', 'excluded', 'unclaimed'), 0.0)
    rows: dict[tuple, _Row] = {}
    # Rounded time whichever project or task is selected, except for what does not count.
    by_project: dict[str, float] = defaultdict(float)
    by_task: dict[str, float] = defaultdict(float)
    review_count = 0
    review_counts: Counter[str] = Counter()
    unit, dates = _columns(ledger, query)
    columns: dict[str, dict[str, float]] = {name: defaultdict(float) for name in dates}
    together: dict[str, dict[frozenset[str], float]] = {name: defaultdict(float) for name in dates}
    sessions = []
    for order, session in enumerate(ledger.sessions):
        start, end = moment(session.start), moment(session.end)
        left = start if after is None else max(start, after)
        right = end if before is None else min(end, before)
        if left > right or (left == right and start != end) or (start == end and start == before):
            continue
        if query.filters and not any(all(matcher(ledger.entries[item.index].attributes) for matcher in query.filters)
                                     for item in session.items):
            continue
        length = session.end - session.start
        overlap = (right - left) / (end - start) if length else 0
        everything = rounded(session, increment)
        review_count += needs_review(ledger, session, everything)
        review_counts.update(_to_review(ledger, session, everything))
        for part, _ in _uncounted(session, 0):
            for name in (NONE, part.project):
                by_project[name] += part.elapsed * overlap
        if not session.unclaimed:
            for part, time in everything:
                if part.project != EXCLUDED:
                    for task in _path(ledger, part)[1:] or (NONE,):
                        by_task[task] += time * overlap
                if part.project not in (None, EXCLUDED):
                    by_project[part.project] += time * overlap
        if uncounted:
            parts = [(part, time) for part, time in _uncounted(session, increment) if query.project in ('', part.project)]
        else:
            parts = [(part, time) for part, time in everything for path in (_path(ledger, part),)
                     if query.project in (None, part.project)
                     and (query.task is None or (query.task in path if query.task else len(path) < 2))
                     and not (query.own and path[-1:] != ((query.task,) if query.task else path[:1]))
                     and (part.project != EXCLUDED or query.task is None)]
        if not parts:
            continue
        sessions.append(_light(ledger, session, everything) | {
            'order': order, 'selected_actual_seconds': _seconds(sum(part.elapsed for part, _ in parts)),
            'selected_rounded_seconds': _seconds(sum(time for _, time in parts))})
        if not length:
            continue
        if uncounted:
            totals['unclaimed' if session.unclaimed and not is_excluded(session) else 'excluded'] += parts[0][0].elapsed * overlap
            shown = {(part.project, part.tasks): part.project for part, _ in parts}
            at_once = {frozenset((part.project,)): part.elapsed for part, _ in parts}
        elif is_excluded(session) or session.unclaimed:
            totals[status(session, everything)] += length * overlap
            continue
        else:
            totals['excluded'] += sum(part.elapsed for part, _ in parts if part.project == EXCLUDED) * overlap
            parts = [(part, time) for part, time in parts if part.project != EXCLUDED]
            for part, _ in parts:
                if (state := part_status(part)) != 'assigned':
                    totals[state] += part.elapsed * overlap
            shown = {(part.project, part.tasks): (_path(ledger, part)[:selected + 1] or (part.project or NONE,))[-1] for part, _ in parts}
            at_once = _together(session, shown)
        for tasks, time in at_once.items():
            totals['elapsed'] += time * overlap
            for day, elapsed in calendar_slices(left, right, query.zone, unit):
                together[day[:CALENDAR.get(unit)]][tasks] += time * overlap * (elapsed / (right - left))
        labels = {name: _raw_label(ledger, session, name) for name in query.groups if name in _RAW}
        for part, time in parts:
            actual, billed = part.elapsed * overlap, time * overlap
            totals['actual'] += actual
            totals['rounded'] += billed
            for day, elapsed in calendar_slices(left, right, query.zone, unit):
                columns[day[:CALENDAR.get(unit)]][shown[part.project, part.tasks]] += billed * (elapsed / (right - left))
            below = _path(ledger, part)[depth:]
            labels |= {'task': part.project if uncounted else below[0] if below else None, 'subtask': below[-1] if len(below) > 1 else None}
            if len(below) > 1:
                paths[below[-1]] = '/'.join(names[task] for task in below[1:])
            for day, elapsed in calendar_slices(left, right, query.zone, calendar):
                key = tuple(day[:CALENDAR[name]] if name in CALENDAR else (None if uncounted else part.project) if name == 'project'
                            else labels[name] for name in query.groups)
                share = elapsed / (right - left)
                row = rows.setdefault(key, _Row())
                row.actual += actual * share
                row.rounded += billed * share
                row.sessions.append(session.id)

    def label(name: str, value: str | None) -> str | None:
        return paths.get(value) if name == 'subtask' else names.get(value) if name in ('project', 'task') else value

    result = []
    for key, row in rows.items():
        group = {name: label(name, value) for name, value in zip(query.groups, key)}
        ids = {f'{name}_id': value for name, value in zip(query.groups, key) if name in ('project', 'task', 'subtask')}
        count = len(set(row.sessions))
        result.append({'group': group, **ids, 'actual_seconds': _seconds(row.actual),
                       'rounded_seconds': _seconds(row.rounded), 'session_count': count})
    result.sort(key=lambda row: [(value is None, value or '') for value in row['group'].values()])
    return {
        'summary': {
            'version': 4,
            'period': {'start': query.start.isoformat() if query.start is not None else None,
                       'end_exclusive': query.end.isoformat() if query.end is not None else None,
                       'timezone': query.zone.key},
            'policy': dict(ledger.policy), 'group_by': list(query.groups), 'rows': result,
            'totals': {f'{key}_seconds': _seconds(value) for key, value in totals.items()},
        },
        'project_seconds': {key: _seconds(value) for key, value in by_project.items()},
        'task_seconds': {key: _seconds(value) for key, value in by_task.items()},
        'review_count': review_count,
        'review_counts': review_counts,
        'chart': {'unit': unit, 'columns': [
            {'date': name, 'tasks': {task: _seconds(value) for task, value in values.items()},
             'elapsed': [{'tasks': sorted(tasks), 'seconds': _seconds(value)} for tasks, value in together[name].items()]}
            for name, values in columns.items()]},
        'sessions': sessions,
    }


def _in_project(session: Session) -> bool:
    return any(part.project not in (None, EXCLUDED) for part in session.parts)


def _without_prompt(entry: Entry) -> Entry:
    if not entry.event['type'].startswith('agent.'):
        return entry
    return entry._replace(attributes=tuple(pair for pair in entry.attributes if pair[0] != 'data.text'))


def visible(ledger: Ledger) -> list[Entry]:
    """List all entries, leaving out agent prompts unless their session belongs to a project."""
    shown = {item.index for session in ledger.sessions if _in_project(session) for item in session.items}
    return [entry if index in shown else _without_prompt(entry) for index, entry in enumerate(ledger.entries)]


def _matched(rule: Reason, attributes: Iterable[tuple[str, str]]) -> str | None:
    """Return the value which a rule matched, or only the matching part of free text."""
    if rule.value is not None:
        return rule.value
    regex = re.compile(rule.regex, re.IGNORECASE)
    return next((match[0] for field, value in attributes if field == rule.field and (match := regex.search(value))), None)


def _task_rules(ledger: Ledger, session: Session) -> list[dict]:
    """Explain which rules detected the tasks of a session, those matching most entries first.

    An entry on none of the tasks of its project is explained by the rules of the project itself.
    Prompts can also have the task of their `conversation`, which is not a rule.
    """
    overridden = {tuple(entry['ref']) for entry in ledger.records['entries']}
    nodes = {item.index: item.owners.tasks or (frozenset() if ledger.entries[item.index].ref in overridden else
                                               item.owners.projects - {EXCLUDED}) for item in session.items}
    detected = frozenset().union(*nodes.values())
    rules = Patterns(task for task in ledger.records['tasks'] if task['id'] in detected)
    entries: dict[tuple[str, str, str], set[int]] = defaultdict(set)
    values: dict[tuple[str, str, str], Counter[tuple[str, str]]] = defaultdict(Counter)
    for index, tasks in sorted(nodes.items()):
        entry = ledger.entries[index]
        found = rules.reasons(entry.event['source'], entry.attributes + entry.hidden) if tasks else {}
        shown = (entry if _in_project(session) else _without_prompt(entry)).attributes + entry.hidden
        if entry.event['type'].startswith('agent.'):
            for task in tasks - found.keys():
                entries[task, 'conversation', ''].add(index)
        for task in tasks & found.keys():
            matches = {(rule.key, rule.regex, 'data.title_matches' if rule.field == TITLE else rule.field,
                        _matched(rule, shown)) for rule in found[task]}
            for key, regex, field, value in matches:
                entries[task, key, regex].add(index)
                if value:
                    values[task, key, regex][field, value] += 1
    return [{'task_id': task, 'key': key, 'regex': regex, 'count': len(found),
             'start': stamp(ledger.entries[min(found)].start), 'distinct': len(values[task, key, regex]),
             'values': [list(pair) for pair, _ in values[task, key, regex].most_common(3)]}
            for (task, key, regex), found in sorted(entries.items(), key=lambda item: (-len(item[1]), item[0]))]


def detail(ledger: Ledger, session: Session, *, titles: bool = False) -> dict:
    """Describe the entries of one session, and what was being worked on when.

    With `titles`, include the full titles of windows which count for a project.
    """
    overridden = {tuple(entry['ref']) for entry in ledger.records['entries']}
    found = {item.index: item.owners for item in session.items}
    rows = []
    for index, owners in sorted(found.items()):
        entry = ledger.entries[index]
        if not _in_project(session):
            entry = _without_prompt(entry)
        rows.append({'ref': list(entry.ref), 'start': stamp(entry.start), 'end': stamp(entry.end),
                     'projects': sorted(owners.projects), 'tasks': sorted(owners.tasks),
                     'overridden': entry.ref in overridden, 'type': entry.event['type'],
                     'strength': strength(entry, owners, entry.ref in overridden),
                     'attributes': [list(pair) for pair in entry.attributes]})
        if titles and owners.projects - {EXCLUDED} and (title := dict(entry.hidden).get(TITLE)):
            rows[-1]['title'] = title
    spans = [{'start': stamp(span.start), 'end': stamp(span.end), 'projects': sorted(span.projects),
              'tasks': sorted(span.key or ())} for span in _joined(session.spans)]
    return {'id': session.id, 'entries': rows, 'spans': spans, 'joins': _session_joins(session),
            'task_rules': _task_rules(ledger, session)}


def _joined(spans: Iterable) -> list:
    spans = list(spans)
    result = spans[:1]
    for previous, span in pairwise(spans):
        if (previous.end, previous.key, previous.projects) == (span.start, span.key, span.projects):
            result[-1] = result[-1]._replace(end=span.end)
        else:
            result.append(span)
    return result
