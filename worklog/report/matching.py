"""Attribute observations to user-defined projects and tasks."""

import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from datetime import datetime
from fnmatch import translate
from pathlib import PurePosixPath
from typing import NamedTuple

from ..model import TRUNKS, Event
from .patterns import EXCLUDED, TITLE, Lookup, Titles, claiming
from .projects import SELECTORS, data_values, git_projects, resolve_project, scalar_values, selector_path, selector_value
from .tree import Tree

Attribute = tuple[str, str]
_PATHS = {key: selector_path(key) for key in SELECTORS if key != 'project'}
DIRECTORIES = ('data.cwd', 'data.directory')
_HOME = re.compile(r'/(?:(?:home|Users)/[^/]+|root)(?=/|$)')
_ZED = re.compile(r'(.+) — (.+)')
_KONSOLE = re.compile(r'(.+) : (\S+) — Konsole')
# Says whose account pays for Claude, not what it works on.
_ACCOUNT = re.compile(r'''\s*CLAUDE_CONFIG_DIR=(?:"[^"]*"|'[^']*'|\\.|[^\s"'\\])*\s+(?=\S)''')
# The address of an issue or pull request on GitLab, or on GitHub and Forgejo.
_ITEM = re.compile(r'[^/]+/(?:(.+?)/-|([^/]+/[^/]+))/(merge_requests|pulls?|issues|work_items)/([1-9]\d{0,8})(?:/.*)?')
SECOND = 10**6
_REWRITE = re.compile(r'(?:(?:fixup|squash|amend)! )+')


def microseconds(value: str) -> int:
    stamp = datetime.fromisoformat(value)
    return int(stamp.timestamp()) * SECOND + stamp.microsecond


class Entry(NamedTuple):
    event: Event
    start: int
    end: int
    attributes: tuple[Attribute, ...]
    # Attributes to match but never show, such as full window titles.
    hidden: tuple[Attribute, ...] = ()

    @property
    def ref(self) -> tuple[str, str]:
        return self.event['source'], self.event['id']


class Owners(NamedTuple):
    """The projects and tasks an entry belongs to; several projects are ambiguous."""
    projects: frozenset[str] = frozenset()
    tasks: frozenset[str] = frozenset()


def home_relative(path: str) -> str:
    return f'~{path[match.end():]}' if (match := _HOME.match(path)) else path


def _from_title(app: str, title: str) -> dict[str, object]:
    """Find what an editor or terminal shows in its title."""
    if app.startswith('dev.zed.Zed') and (match := _ZED.fullmatch(title)):
        directory, file = match.groups()
        return {'file': file} if directory == file else {'directory': directory, 'file': file}
    if app == 'org.kde.konsole' and (match := _KONSOLE.fullmatch(title)):
        return dict(zip(('directory', 'program'), match.groups()))
    return {}


def _from_page(page: str) -> dict[str, object]:
    """Link to a page, and find which issue or pull request it is about."""
    data: dict[str, object] = {'url': f'https://{page}'}
    if match := _ITEM.fullmatch(page):
        nested, repository, kind, number = match.groups()
        data |= {'repository': nested or repository, 'item_number': int(number),
                 'item_kind': 'issue' if kind in ('issues', 'work_items') else 'pull_request'}
    return data


def _expand(event: Event) -> tuple[Event, tuple[Attribute, ...]]:
    """Derive more attributes, and separate those to hide."""
    data = event.get('data', {})
    title = data.get('title')
    if event['source'] == 'activitywatch' and isinstance(title, str):
        rest = {key: value for key, value in data.items() if key != 'title'}
        return {**event, 'data': rest | _from_title(str(data.get('app', '')), title)}, ((TITLE, title),)
    if event['source'] == 'firefox' and isinstance(data.get('page'), str):
        return {**event, 'data': _from_page(data['page']) | data}, ()
    if event['source'] == 'fish' and 'program' in data:
        command = ' '.join(str(data[key]) for key in ('program', 'args') if key in data)
        if match := _ACCOUNT.match(command):
            command = command[match.end():]
            rest = {key: value for key, value in data.items() if key not in ('program', 'args')}
            event = {**event, 'data': rest | dict(zip(('program', 'args'), command.split(None, 1)))}
        return event, (('data.command', command),)
    if 'current_dir' in data:
        return {**event, 'data': {key: value for key, value in data.items() if key != 'current_dir'} | {'cwd': data['current_dir']}}, ()
    return event, ()


def _attributes(event: Event, project: str | None) -> Iterator[Attribute]:
    if project is not None:
        yield 'project', project
    for key, path in _PATHS.items():
        for value in scalar_values(selector_value(event, path, project)):
            yield key, value
    for key, value in data_values(event.get('data', {})):
        yield key, home_relative(value) if key in DIRECTORIES else value


def entries(events: Iterable[Event], known: set[str] | None = None) -> list[Entry]:
    """Resolve attributes independently of any projects, tasks or policy.

    Pass the Git projects of the whole journal when resolving only a part of it.
    """
    if known is None:
        events = list(events)
        known = git_projects(events)
    result = []
    for original in events:
        event, hidden = _expand(original)
        start = microseconds(event['ts'])
        project = resolve_project(event, known)
        result.append(Entry(event, start, start + round(event.get('duration', 0) * SECOND),
                            tuple(_attributes(event, project)), hidden))
    return sorted(result, key=lambda entry: (entry.start, entry.ref))


class Matcher:
    """Find which filters match any attribute of an entry.

    Values are exact, except that a directory includes everything below it and
    `*` matches anything.
    """

    def __init__(self, records: Iterable[dict]):
        self._exact: dict[Attribute, set[str]] = defaultdict(set)
        self._patterns: dict[str, list[tuple[re.Pattern[str], str]]] = defaultdict(list)
        self._cache: dict[Attribute, frozenset[str]] = {}
        for record in records:
            for item in record['match']:
                field, value = item['field'], item['value']
                if '*' in value:
                    pattern = translate(re.sub(r'([\[?])', r'[\1]', value))
                    self._patterns[field].append((re.compile(pattern), record['id']))
                else:
                    if field in DIRECTORIES:
                        value = home_relative(value.rstrip('/') or '/')
                    self._exact[field, value].add(record['id'])

    def _lookup(self, attribute: Attribute) -> frozenset[str]:
        field, value = attribute
        found = set(self._exact.get(attribute, ()))
        if field in DIRECTORIES:
            for parent in PurePosixPath(value).parents:
                found |= self._exact.get((field, str(parent)), set())
        found.update(owner for pattern, owner in self._patterns.get(field, ()) if pattern.match(value))
        return frozenset(found)

    def __call__(self, attributes: Iterable[Attribute]) -> set[str]:
        found: set[str] = set()
        for attribute in attributes:
            if (owners := self._cache.get(attribute)) is None:
                owners = self._cache[attribute] = self._lookup(attribute)
            found |= owners
        return found


def _value(entry: Entry, field: str) -> str | None:
    return next((value for key, value in entry.attributes if key == field), None)


# Git's temporary message while squashing, which says nothing about the commit.
_SQUASHING = '# This is a combination of '


# How far a prompt can be from a commit it is about.
_NEARBY = 30 * 60 * SECOND


def _surrounding(items: list[Entry], field: str) -> list[Entry]:
    """Add a trailer to agent prompts if the closest commits of the project before and after them agree on it."""
    commits: dict[str, list[tuple[int, tuple[str, ...]]]] = defaultdict(list)
    for entry in items:
        project, branch, subject = (_value(entry, key) for key in ('project', 'branch', 'data.subject'))
        if project and entry.event['source'] == 'git' and (
                branch not in TRUNKS | {None} or subject and not subject.startswith(_SQUASHING)):
            commits[project].append((entry.start, tuple(value for key, value in entry.attributes if key == field)))
    result = []
    for entry in items:
        if entry.event['type'].startswith('agent.') and (known := commits.get(_value(entry, 'project') or '')):
            number = bisect_right(known, entry.start, key=lambda commit: commit[0])
            near = {values for start, values in known[max(number - 1, 0):number + 1]
                    if abs(start - entry.start) <= _NEARBY}
            if len(near) == 1:
                entry = entry._replace(attributes=entry.attributes + tuple((field, value) for value in near.pop()))
        result.append(entry)
    return result


def name_branches(items: list[Entry]) -> list[Entry]:
    """Add the branch to commits without one, from the closest commit of the project with the same subject.

    Most were made with a detached HEAD, such as by an agent, or are only known by their author date.
    """
    def subject(entry: Entry) -> tuple[str | None, str] | None:
        found = _value(entry, 'data.subject') if entry.event['source'] == 'git' else None
        return (_value(entry, 'project'), _REWRITE.sub('', found)) if found and not found.startswith(_SQUASHING) else None
    known: dict[tuple, list[tuple[int, str]]] = defaultdict(list)
    for entry in items:
        branch = entry.event.get('branch') if entry.event['type'] != 'git.authored' else None
        if branch and branch not in TRUNKS and (key := subject(entry)):
            known[key].append((entry.start, branch))
    result = []
    for entry in items:
        # Several branches can contain an authored commit, so where it was made says more than the recorded one.
        if ('branch' not in entry.event or entry.event['type'] == 'git.authored') and (commits := known.get(subject(entry) or ())):
            _, branch = min(commits, key=lambda commit: abs(commit[0] - entry.start))
            entry = entry._replace(event=entry.event | {'branch': branch}, attributes=(
                *((field, value) for field, value in entry.attributes if field != 'branch'), ('branch', branch)))
        result.append(entry)
    return result


def inherit(items: list[Entry], trailers: Iterable[str]) -> list[Entry]:
    """Add trailers to work on a commit from before it had them.

    They come from commits of the same project with the same subject, or else
    from the branch, if they are typical of its commits. Agent prompts get those
    of the commits around them.
    """
    for name in trailers:
        field = f'data.{name}'
        works = []
        subjects: dict[tuple, tuple[str, ...]] = {}
        branches: dict[tuple, set[str]] = defaultdict(set)
        for entry in items:
            project, branch, subject = (_value(entry, key) for key in ('project', 'branch', 'data.subject'))
            subject = subject and _REWRITE.sub('', subject)
            if subject and subject.startswith(_SQUASHING):
                subject = None
            own = tuple(value for key, value in entry.attributes if key == field)
            works.append((project, branch, subject, own))
            if subject and own:
                subjects[project, subject] = own
            if subject and branch and branch not in TRUNKS:
                branches[project, branch].add(subject)
        typical = {}
        for (project, branch), found in branches.items():
            counts = Counter(subjects.get((project, subject)) for subject in found)
            untagged = counts.pop(None, 0)
            ranked = counts.most_common(2)
            if ranked and ranked[0][1] * 2 >= untagged and (len(ranked) < 2 or ranked[0][1] > ranked[1][1]):
                typical[project, branch] = ranked[0][0]
        items = [entry if own else entry._replace(attributes=entry.attributes + tuple(
                     (field, value) for value in subjects.get((project, subject)) or typical.get((project, branch), ())))
                 for entry, (project, branch, subject, own) in zip(items, works)]
        items = _surrounding(items, field)
    return items


def link_visits(items: list[Entry]) -> list[Entry]:
    """Add the branch and title of pull requests to visits of their pages, as recorded by the forges."""
    def key(host: str, data: dict) -> tuple:
        return host, str(data.get('repository')).casefold(), data.get('item_kind'), data['item_number']
    known: dict[tuple, dict[str, str]] = defaultdict(dict)
    for entry in items:
        data = entry.event.get('data', {})
        host, forge, _ = entry.event['id'].partition(':event:')
        if forge and 'item_number' in data:
            known[key(host, data)].update({field: value for field, value in entry.attributes
                                           if field in ('branch', 'data.item_title')})
    result = []
    for entry in items:
        data = entry.event.get('data', {})
        if entry.event['source'] == 'firefox' and 'item_number' in data:
            found = known.get(key(data['page'].partition('/')[0], data), {})
            event = entry.event | ({'branch': found['branch']} if 'branch' in found else {})
            if 'data.item_title' in found:
                event['data'] = data | {'item_title': found['data.item_title']}
            entry = entry._replace(event=event, attributes=entry.attributes + tuple(found.items()))
        result.append(entry)
    return result


def locate(items: list[Entry]) -> list[Entry]:
    """Add the Git worktree of the directory to agent prompts and the windows of editors, if its reflog is known.

    The reflog also has the branch at the time. It overrides a recorded one only in a linked worktree.
    """
    logs: dict[tuple[str, str], dict[str | None, list[tuple[int, str | None]]]] = defaultdict(lambda: defaultdict(list))
    for entry in items:
        event = entry.event
        if event['source'] == 'git' and event['type'] != 'git.authored' and 'project' in event:
            logs[event['machine'], event['project']][event.get('data', {}).get('worktree')].append((entry.start, event.get('branch')))
    owners: dict[tuple[str, str], set[str]] = defaultdict(set)
    for (machine, project), names in logs.items():
        for name in names.keys() - {None}:
            owners[machine, name].add(project)
    result = []
    for entry in items:
        event, data = entry.event, entry.event.get('data', {})
        directory = data.get('cwd') if event['type'].startswith('agent.') else data.get('directory') if 'file' in data else None
        if isinstance(directory, str) and 'worktree' not in data:
            machine, project = event['machine'], _value(entry, 'project')
            parts = PurePosixPath(directory).parts[::-1]
            if (machine, project) in logs:
                name = next((part for part in parts if part in logs[machine, project]), None)
            else:  # A worktree outside of its repository, or a title with only its name.
                name = next((part for part in parts if len(owners.get((machine, part), ())) == 1), None)
                if name:
                    project, = owners[machine, name]
                    entry = entry._replace(attributes=(('project', project), *(
                        (field, value) for field, value in entry.attributes if field != 'project')))
            if name:
                event = event | {'data': data | {'worktree': name}}
                entry = entry._replace(event=event, attributes=entry.attributes + (('data.worktree', name),))
            below = parts[:parts.index(project)] if project in parts else ()
            if name is None and any(part.startswith('.') for part in below[1:]):
                result.append(entry)  # Likely a deleted worktree, such as .work/topic. Its reflog is gone.
                continue
            log = logs.get((machine, project), {}).get(name, [])
            number = bisect_right(log, entry.start, key=lambda change: change[0])
            # An agent can still record the previous branch after entering a worktree.
            if ('branch' not in event or name) and number and (branch := log[number - 1][1]):
                entry = entry._replace(event=event | {'branch': branch}, attributes=(
                    *((field, value) for field, value in entry.attributes if field != 'branch'), ('branch', branch)))
        result.append(entry)
    return result


def reveal(items: Iterable[Entry], titles: Titles) -> list[Entry]:
    """Add the parts of window titles which may be shown."""
    result = []
    for entry in items:
        title = next((value for field, value in entry.hidden if field == TITLE), None)
        if title is not None:
            known = {value for field, value in entry.attributes if field == 'data.title_matches'}
            parts = titles(str(entry.event.get('data', {}).get('app', '')), title)
            entry = entry._replace(attributes=entry.attributes + tuple(
                ('data.title_matches', part) for part in parts if part not in known))
        result.append(entry)
    return result


def is_routine(event: Event) -> bool:
    """Whether an agent command is one such as /exit or /resume. With arguments, it can be a prompt."""
    return event['type'] == 'agent.command' and len(str(event.get('data', {}).get('text', '')).split()) < 2


def prefer(projects: frozenset[str], over: dict[str, set[str]]) -> frozenset[str]:
    preferred = {project for project in projects
                 if not any(project in over[other] for other in projects if other != project)}
    return frozenset(preferred or projects)  # Contradictory preferences need another decision.


def index(items: Iterable[Entry]) -> Lookup:
    return Lookup((entry.event['source'], entry.attributes + entry.hidden) for entry in items)


def classify(items: list[Entry], records: dict[str, list[dict]], found: Lookup | None = None) -> list[Owners]:
    """Decide who owns each entry. Pass the index of the same entries to only search for new patterns."""
    tree = Tree(records['tasks'])
    projects = {project['id']: set(project['over']) for project in tree.projects}
    overrides = {tuple(entry['ref']): entry['project_id'] for entry in records['entries']
                 if entry['project_id'] is None or entry['project_id'] in tree}
    if found is None:
        found = index(items)
    rows = [(kind, record) for kind, found_records in (
        ('projects', tree.projects), ('exclude', records['exclude']), ('tasks', tree.tasks)) for record in found_records]
    rows += [('claims', {'id': ('claims', record['id']), 'patterns': claiming(record['patterns'])}) for record in tree.tasks]
    matches = found.find(record for _, record in rows)
    # Which records match each entry. Many entries have the same matches, so only decide once for those.
    groups: dict[int, list[tuple[int, bool]]] = defaultdict(list)
    for position, (_, record) in enumerate(rows):
        for numbers, match in zip(matches[record['id']], ((position, True), (position, False))):
            for number in numbers:
                groups[number].append(match)

    def decide(group: Iterable[tuple[int, bool]], *override: str | None) -> Owners:
        ids: dict[tuple[str, bool], set[str]] = defaultdict(set)
        for position, strong in group:
            kind, record = rows[position]
            ids[kind, strong].add(record['id'])
        if override:
            owners = frozenset(tree.path(override[0])[:1])
        elif ids['exclude', True] or ids['exclude', False] and not (ids['projects', True] or ids['claims', True]):
            return Owners(frozenset((EXCLUDED,)))
        else:
            known = ids['projects', True] or ids['projects', False] or {
                tree.root(task) for _, task in ids['claims', True] or ids['claims', False]}
            owners = prefer(frozenset(known), projects)
        inside = [{task for task in ids['tasks', strong] if tree.root(task) in owners} for strong in (True, False)]
        if override and tree.is_task(override[0]):
            # A project when it was chosen, which has become part of another one.
            found_below = {task for task in inside[0] or inside[1] if override[0] in tree.path(task)}
            return Owners(owners, tree.best(found_below | set(override)))
        # A project chosen by hand stays, and so does one with more than a mention of a task elsewhere.
        claimed = set() if override else {task for task in ids['tasks', True] if tree.over(task) & owners}
        if claimed := claimed - inside[0]:
            return Owners(frozenset(map(tree.root, claimed)), tree.best(claimed))
        return Owners(owners, tree.best(inside[0] or inside[1]))

    result = [Owners()] * len(items)
    known: dict[tuple, Owners] = {}
    for number, group in groups.items():
        key = tuple(group)
        if (owner := known.get(key)) is None:
            owner = known[key] = decide(key)
        result[number] = owner
    if overrides:
        for number, entry in enumerate(items):
            if entry.ref in overrides:
                result[number] = decide(groups.get(number, ()), overrides[entry.ref])
    return result


# How far the prompts of a conversation can tell what it is about.
_TOPIC = 8 * 60 * 60 * SECOND


def _conversation(event: Event) -> str:
    """Return the conversation of an agent entry. Its ID starts with the machine and the conversation."""
    return ':'.join((event['source'], *event['id'].split(':')[:2]))


def _labelled(items: list[Entry], records: dict[str, list[dict]], tree: Tree) -> dict[int, dict[str, str]]:
    """Return the tasks by project which were chosen by hand for the session around each entry, if it was edited."""
    result: dict[int, dict[str, str]] = {}
    for session in records.get('sessions', ()):
        chosen = {tree.root(task): task} if tree.is_task(task := session.get('task_id')) else {}
        chosen |= {project: task for project, task in session.get('tasks', {}).items() if tree.is_task(task)}
        start, end = (microseconds(session[key]) for key in ('start', 'end'))
        # An edge set by hand ends before an entry at the same time.
        until = bisect_right if session.get('cover_end') == session['end'] else bisect_left
        for number in range(bisect_left(items, start, key=lambda item: item.start), until(items, end, key=lambda item: item.start)):
            result[number] = chosen
    return result


def converse(items: list[Entry], owners: list[Owners], records: dict[str, list[dict]], found: Lookup | None = None) -> list[Owners]:
    """Let agent prompts without a task have the one of the closest prompt about the same project in their conversation.

    It also wins over a task which only the text of a prompt matches. Prompts from outside any project, such as the home
    directory, first get the project of the closest prompt, unless it is excluded. A task chosen by hand for a session also
    counts as the one of its prompts without a task, but not in other edited sessions, where it was not chosen.
    """
    tree = Tree(records['tasks'])
    talks: dict[str, list[int]] = defaultdict(list)
    for number, entry in enumerate(items):
        if entry.event['type'].startswith('agent.'):
            talks[_conversation(entry.event)].append(number)
    if found is None:
        found = index(items)
    strong = {task: matches.strong for task, matches in found.find(tree.tasks).items()}
    chosen = {tuple(entry['ref']) for entry in records['entries']}
    labelled = _labelled(items, records, tree)
    result = list(owners)

    def closest(number: int, others: Iterable[int]) -> int | None:
        start = items[number].start
        near = [other for other in others if abs(items[other].start - start) <= _TOPIC]
        return min(near, key=lambda other: abs(items[other].start - start), default=None)

    for numbers in talks.values():
        inside = [number for number in numbers if owners[number].projects - {EXCLUDED} and not is_routine(items[number].event)]
        for number in numbers:
            if owners[number] == Owners() and _value(items[number], 'project') is None and items[number].ref not in chosen:
                other = closest(number, inside)
                if other is not None:
                    result[number] = owners[other]
        # The projects whose prompts can have the same task, which can belong to another one.
        known: dict[int, tuple[frozenset[str], Owners]] = {}
        learned = set()
        for number in numbers:
            if not is_routine(items[number].event):
                own = owners[number]
                if any(number in strong[task] for task in own.tasks):
                    known[number] = own.projects.union(*map(tree.over, own.tasks)), own
                elif len(own.projects) == 1 and (task := labelled.get(number, {}).get(*own.projects)):
                    known[number] = own.projects | {tree.root(task)}, Owners(frozenset((tree.root(task),)), frozenset((task,)))
                    learned.add(number)
        for number in numbers:
            own = result[number]
            if own.projects and not any(number in strong[task] for task in own.tasks):
                fixed = items[number].ref in chosen
                other = closest(number, (other for other, (scope, owner) in known.items()
                                         if not own.projects.isdisjoint(owner.projects if fixed else scope)
                                         and not (number in labelled and other in learned)))
                if other is not None:
                    _, owner = known[other]
                    result[number] = owner if own.projects.isdisjoint(owner.projects) else own._replace(tasks=owner.tasks)
    return result
