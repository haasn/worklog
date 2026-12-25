"""Turn requested edits into changed records and config tables."""

import json
from collections.abc import Iterable, Iterator
from datetime import datetime
from hashlib import sha256
from itertools import groupby
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from ..config import data_path, seconds
from . import matching, overview, sessions, settings, store
from .overview import Ledger, stamp
from .matching import SECOND
from .patterns import EXCLUDED

# What to change, and a record of the store, or a table with its new `value` and the `expected` current one.
Change = tuple[str, dict]


def _identity(kind: str, *parts: str) -> str:
    return uuid5(NAMESPACE_URL, '\0'.join((f'worklog:reporting:{kind}', *parts))).hex


def save(changes: list[Change]) -> tuple[list[dict], list[Change]]:
    """Apply changes, and return what was saved along with the changes to undo them. If one fails, undo the others."""
    changes = [(kind, data if kind in _TABLES else store.validate_record(kind, data)) for kind, data in changes]
    saved: list[dict] = []
    undo: list[Change] = []
    try:
        for kind, group in groupby(changes, key=lambda change: change[0] if change[0] in _TABLES else 'records'):
            steps = _save_records(list(group)) if kind == 'records' else [_save_tables(kind, [data for _, data in group])]
            for rows, inverse in steps:
                saved += rows
                undo = inverse + undo
    except Exception:
        if undo:
            save(undo)
        raise
    return saved, undo


def _save_tables(kind: str, changes: list[dict]) -> tuple[list[dict], list[Change]]:
    save_tables, key = _TABLES[kind]
    save_tables([(tuple(data[key]) if isinstance(data[key], list) else data[key], data['value'], data['expected']) for data in changes])
    return changes, [(kind, {key: data[key], 'value': data['expected'], 'expected': data['value']}) for data in reversed(changes)]


def _save_records(changes: list[Change]) -> Iterator[tuple[list[dict], list[Change]]]:
    root = data_path()
    previous = store.load_records(root, include_deleted=True)
    stored = {(kind, record['id']): record for kind, records in previous.items() for record in records}
    for kind, record in changes:
        before = stored.get((kind, record.get('id')))
        # A record which was edited before may only exist as a tombstone.
        new_id = record.pop('id') if before is None and 'id' in record else None
        if before is not None and before.get('deleted') and 'revision' not in record:
            record = {**record, 'revision': before['revision'], 'deleted': False}
        after = store.save_record(root, kind, record, new_id=new_id)
        restored = before if before is not None else {'id': after['id'], 'deleted': True}
        yield [after], [(kind, restored | {'revision': after['revision']})]


# How to save each kind of table, and what tells which one it is.
_TABLES = {'config': (settings.save_tables, 'table'), 'tasks': (settings.save_tasks, 'id')}


def _is_table_change(kind: str, data: object) -> bool:
    if not isinstance(data, dict) or data.keys() != {_TABLES[kind][1], 'value', 'expected'}:
        return False
    name = data.get('id') if kind == 'tasks' else data.get('table')
    parts = [name] if kind == 'tasks' else name
    return (isinstance(parts, list) and bool(parts) and all(isinstance(part, str) for part in parts)
            and all(data[key] is None or isinstance(data[key], dict) for key in ('value', 'expected')))


def _table_changes(kind: str, body: dict) -> list[dict]:
    changes = body.get('changes')
    if (body.keys() != {'changes'} or not isinstance(changes, list) or not changes
            or not all(_is_table_change(kind, data) for data in changes)):
        raise ValueError('expected tables with their new and expected values')
    return changes


def edit_config(ledger: Ledger, body: dict) -> list[Change]:
    return [('config', data) for data in _table_changes('config', body)]


def undo_edit(ledger: Ledger, body: dict) -> list[Change]:
    changes = body.get('changes')
    if (not isinstance(changes, list) or not all(
            isinstance(item, (list, tuple)) and len(item) == 2 and isinstance(item[0], str) and isinstance(item[1], dict)
            and (item[0] not in _TABLES or _is_table_change(*item)) for item in changes)):
        raise ValueError('expected changes to undo')
    return [(kind, data) for kind, data in changes]


def edit_tasks(ledger: Ledger, body: dict) -> list[Change]:
    """Create, replace or delete tasks. Deleting one moves its subtasks to its parent, unless it was at the top."""
    changes = _table_changes('tasks', body)
    for data in changes:
        parent = (data['value'] or {}).get('parent')
        if parent is not None and (parent not in ledger.tree or data['id'] in ledger.tree.path(parent)):
            raise ValueError('choose another task which this is part of')
    rows = {row['id']: row for row in ledger.records['tasks']}
    edited = {data['id'] for data in changes}
    deleted = {data['id'] for data in changes if data['value'] is None}
    for task, row in rows.items():
        if task in edited:
            continue
        config = _with_over(row, [other for other in row['over'] if other not in deleted])
        if row['parent'] in deleted & rows.keys() and (above := rows[row['parent']]['parent']) is not None:
            config = config | {'parent': above}
        if config != row['config']:
            changes = [*changes, {'id': task, 'value': config, 'expected': row['config']}]
    return [('tasks', data) for data in changes]


def _with_over(row: dict, over: list[str]) -> dict:
    if over == row['over']:
        return row['config']
    config = {key: value for key, value in row['config'].items() if key != 'over'}
    return config | ({'over': over} if over else {})


def prefer_project(ledger: Ledger, body: dict) -> list[Change]:
    """Remember which project wins whenever both match."""
    projects = {row['id']: row for row in ledger.tree.projects}
    if (body.keys() != {'project_id', 'over'} or not isinstance(body['over'], list)
            or not all(isinstance(project, str) for project in (body['project_id'], *body['over']))):
        raise ValueError('expected a project and the projects it takes precedence over')
    winner, losers = projects.get(body['project_id']), [projects.get(loser) for loser in body['over']]
    if winner is None or None in losers or winner in losers:
        raise ValueError('project no longer exists')
    changed = [(winner, list(dict.fromkeys([*winner['over'], *(row['id'] for row in losers)])))]
    changed += [(row, [other for other in row['over'] if other != winner['id']])
                for row in losers if winner['id'] in row['over']]
    return [('tasks', {'id': row['id'], 'value': _with_over(row, over), 'expected': row['config']}) for row, over in changed]


def edit_entries(ledger: Ledger, body: dict) -> list[Change]:
    """Set the project of entries, or go back to matching their attributes."""
    refs = body.get('refs')
    if (body.keys() - {'refs', 'project_id'} or not isinstance(refs, list) or not refs
            or not all(isinstance(ref, list) and len(ref) == 2 and all(isinstance(part, str) for part in ref)
                       for ref in refs)):
        raise ValueError('expected entry references')
    existing = {tuple(row['ref']): row for row in ledger.records['entries']}
    if 'project_id' not in body:
        return [('entries', {'id': row['id'], 'revision': row['revision'], 'deleted': True})
                for ref in refs if (row := existing.get(tuple(ref))) is not None]
    if body['project_id'] is not None and not any(row['id'] == body['project_id'] for row in ledger.tree.projects):
        raise ValueError('project no longer exists')
    known = {entry.ref for entry in ledger.entries}
    changes = []
    for ref in refs:
        if tuple(ref) not in known:
            raise ValueError('entry no longer exists')
        record = existing.get(tuple(ref), {'id': _identity('entry', *ref), 'ref': ref})
        changes.append(('entries', dict(record, project_id=body['project_id'])))
    return changes


def find_session(ledger: Ledger, identity: object) -> sessions.Session:
    for session in ledger.sessions:
        if session.id == identity:
            return session
    raise ValueError('this session has changed; try again')


def session_revision(ledger: Ledger, session: sessions.Session, detail: dict) -> str:
    # Automatic IDs can stay the same as the session grows or rules change.
    parts = [(part.project, sorted(part.tasks), part.elapsed) for part in session.parts]
    state = session.start, session.end, session.excluded, parts, session.record, ledger.policy, detail
    return sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()


def _time(ledger: Ledger, value: object) -> int:
    """Read an ISO timestamp, in the report timezone unless it has an offset."""
    if not isinstance(value, str):
        raise ValueError('expected a time')
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=ZoneInfo(ledger.policy['timezone']))
    return matching.microseconds(moment.isoformat())


def _inside(record: dict, edge: str) -> str:
    """Return a time next to an edge. A session does not grow if it says to cover only that, but still covers all of itself."""
    return stamp(matching.microseconds(record[edge]) + (1 if edge == 'start' else -1))


def _edit(session: sessions.Session, *, start: str | None = None, end: str | None = None, **fields: object) -> dict:
    """Describe the current state of a session as a record covering it."""
    actual_start, actual_end = stamp(session.start), stamp(session.end)
    # Keeping its ID lets several edits follow each other, without a new report between them.
    record = session.saved or {'id': session.id, 'excluded': False, 'start': actual_start, 'end': actual_end,
                               'cover_start': actual_start, 'cover_end': actual_end}
    for edge, actual, moved, widest in (('start', actual_start, start, min), ('end', actual_end, end, max)):
        cover = f'cover_{edge}'
        # Moving an edge outwards does not cover more for good, so that moving it back restores what is there.
        if cover in record and (actual != record[edge] or moved and record[cover] == _inside(record, edge)):
            record = {**record, cover: widest(record[cover], actual)}
    return _resize(record | fields, start or actual_start, end or actual_end)


def _resize(record: dict, start: str, end: str) -> dict:
    result = dict(record, start=start, end=end)
    if 'merged_from' not in record or (start, end) == (record['start'], record['end']):
        return result
    sources = [source for source in record['merged_from'] if (
        source['start'] < end and start < source['end']
        or source['start'] == source['end'] and start <= source['start'] and (
            source['end'] < end or source['end'] == end == record['end']))]
    result.pop('merged_from')
    if not sources:
        return result
    sources[0] = _resize_source(sources[0], start, end if len(sources) == 1 else sources[0]['end'], record)
    if len(sources) == 1:
        # The enclosing merge was cut away, but the surviving source can still contain joins.
        if 'merged_from' in sources[0]:
            result['merged_from'] = sources[0]['merged_from']
    else:
        sources[-1] = _resize_source(sources[-1], sources[-1]['start'], end, record)
        result['merged_from'] = sources
    return result


def _resize_source(source: dict, start: str, end: str, enclosing: dict) -> dict:
    if (start, end) == (source['start'], source['end']):
        return source
    # A range changed by a later edit can no longer be recovered by automatic detection.
    result = _new(source)
    result.setdefault('excluded', False)
    for key, boundary in (('start', start), ('end', end)):
        if boundary != source[key]:
            cover = f'cover_{key}'
            result.pop(cover, None)
            if cover in enclosing and enclosing[cover] != boundary:
                result[cover] = enclosing[cover]
    return _resize(result, start, end)


def _snapshot(session: sessions.Session) -> dict:
    if session.record is None:
        return {'start': stamp(session.start), 'end': stamp(session.end)}
    return {key: value for key, value in _edit(session).items() if key not in ('v', 'revision', 'deleted')}


def _origins(ledger: Ledger, session: sessions.Session, projects: Iterable[str]) -> list[str]:
    return sessions.origins(session, {None if project == sessions.NONE else project for project in projects},
                            {node: ledger.tree.path(node) for node in ledger.tree})


def _label(ledger: Ledger, session: sessions.Session, task: str | None, projects: list[str] | None) -> dict:
    """Choose the task of a session, or only of some projects in it. A project means none of its tasks."""
    owners = {part.project or sessions.NONE for part in session.parts}
    if projects is not None and (not projects or not owners.issuperset(projects)):
        raise ValueError('this session has changed; try again')
    record = _edit(session, excluded=False)
    if projects is not None and len(owners) > 1:
        return record | {'tasks': {**record.get('tasks', {}), **dict.fromkeys(_origins(ledger, session, projects), task)}}
    record.pop('tasks', None)
    return record | {'task_id': task}


def _ignore(ledger: Ledger, session: sessions.Session, projects: list[str]) -> dict:
    """Stop counting a session for some projects, along with the tasks chosen for them.

    Outside any project, NONE says that it is not work, whatever matches it later.
    """
    owners = {part.project or sessions.NONE for part in session.parts} - {EXCLUDED}
    if not projects or not owners.issuperset(projects):
        raise ValueError('this session has changed; try again')
    left = owners.difference(projects)
    record = _edit(session)
    ignored = _origins(ledger, session, projects)
    tasks = {key: task for key, task in record.pop('tasks', {}).items() if key not in ignored}
    task = record.get('task_id')
    if not (ledger.tree.root(task) in left if task in ledger.tree else left):
        record.pop('task_id', None)
    return record | {'ignored': sorted({*record.get('ignored', ()), *ignored})} | ({'tasks': tasks} if tasks else {})


def _count_again(record: dict, path: tuple[str, ...]) -> dict:
    """Choosing a task says that the session was work on it, and on everything above it, after all."""
    result = {key: value for key, value in record.items() if key != 'ignored'}
    ignored = [other for other in record.get('ignored', ()) if other not in (*path, sessions.NONE)]
    return result | ({'ignored': ignored} if ignored else {})


def _apart(ledger: Ledger, record: dict, first: sessions.Session, last: sessions.Session | None = None) -> dict:
    """Do not let a session grow into others which are already separate from it. It can replace several."""
    grace = seconds('report.inactivity_grace', ledger.policy['inactivity_grace']) * SECOND
    last = last or first
    left, right = ledger.sessions.index(first), ledger.sessions.index(last)
    before, after = ledger.sessions[max(left - 1, 0):left], ledger.sessions[right + 1:right + 2]
    fixed = ['start'] if any(first.start - other.end <= grace for other in before) else []
    fixed += ['end'] if any(other.start - last.end <= grace for other in after) else []
    result = dict(record)
    for edge in fixed:
        # Unless the edge also covers what was trimmed.
        if record.get(f'cover_{edge}') == record[edge]:
            result[f'cover_{edge}'] = _inside(record, edge)
    return result


def _new(record: dict) -> dict:
    return {key: value for key, value in record.items() if key not in ('id', 'revision')}


def _remove(record: dict) -> Change:
    return 'sessions', {'id': record['id'], 'revision': record['revision'], 'deleted': True}


def _make_room(ledger: Ledger, start: int, end: int, *keep: str) -> list[Change]:
    """Trim other edited sessions out of a range."""
    changes = []
    for session in ledger.sessions:
        record = session.record
        if record is None or session.id in keep or session.start >= end or session.end <= start:
            continue
        if start <= session.start and session.end <= end:
            changes.append(_remove(record))
            continue
        if session.start < start:
            changes.append(('sessions', _edit(session, end=stamp(start), cover_end=stamp(start))))
        if session.end > end:
            rest = _edit(session, start=stamp(end), cover_start=stamp(end))
            changes.append(('sessions', _new(rest) if session.start < start else rest))
    return changes


def edit_session(ledger: Ledger, body: dict) -> list[Change]:
    operation = body.get('op')
    if not all(isinstance(body.get(key, ''), str) for key in ('op', 'project_id')):
        raise ValueError('invalid session edit')
    saved: list[Change] = []
    if operation == 'label' and 'task' in body:
        # Changing the task first could change which sessions there are.
        if not isinstance(body['task'], dict) or body['task'].get('value') is None or 'task_id' in body:
            raise ValueError('expected a task to save')
        saved += edit_tasks(ledger, {'changes': [body['task']]})
        body = {key: value for key, value in body.items() if key != 'task'} | {'task_id': body['task']['id']}
    expected = {'label': {'ids', 'task_id'}, 'ignore': {'ids', 'project_id'},
                'exclude': {'ids', 'excluded'}, 'move': {'id', 'start', 'end'},
                'split': {'id', 'at'}, 'merge': {'ids'}, 'reset': {'ids'}, 'add': {'start', 'end', 'task_id'}}
    if operation == 'label' and 'project_id' in body:
        expected['label'].add('project_id')
    if operation in ('label', 'ignore') and 'undecided' in body:
        # Instead of one project, whatever still needs a task in each session.
        if body['undecided'] is not True:
            raise ValueError('invalid session edit')
        expected[operation] = expected[operation] - {'project_id'} | {'undecided'}
    if operation not in expected or body.keys() != expected[operation] | {'op'}:
        raise ValueError('invalid session edit')
    if body.get('task_id') is not None and not saved and body['task_id'] not in ledger.tree:
        raise ValueError('task no longer exists')
    if operation == 'add':
        start, end = _time(ledger, body['start']), _time(ledger, body['end'])
        if start >= end:
            raise ValueError('the end must be after the start')
        record = {'start': stamp(start), 'end': stamp(end), 'task_id': body['task_id']}
        return [*_make_room(ledger, start, end), ('sessions', record)]
    if 'ids' in body:
        if not isinstance(body['ids'], list) or not body['ids']:
            raise ValueError('choose a session')
        selected = [find_session(ledger, identity) for identity in body['ids']]
        if len({session.id for session in selected}) != len(selected):
            raise ValueError('choose each session only once')
        if operation == 'reset':
            return [_remove(session.record) for session in selected if session.record is not None]
        if operation == 'merge':
            return _merge(ledger, selected)
        if any(session.start == session.end for session in selected):
            raise ValueError('this session has no duration; add time instead')
        def scope(session: sessions.Session) -> list[str] | None:
            if 'undecided' in body:
                return overview.undecided(ledger, session)
            return [body['project_id']] if 'project_id' in body else None
        if operation == 'ignore':
            return [('sessions', _apart(ledger, _ignore(ledger, session, scope(session) or []), session)) for session in selected]
        if operation == 'label':
            task = saved[0][1]['value'].get('parent') if saved else body['task_id']
            path = *ledger.tree.path(task), body['task_id']
            return saved + [('sessions', _apart(ledger, _count_again(_label(ledger, session, body['task_id'], scope(session)), path), session))
                            for session in selected]
        return [('sessions', _apart(ledger, _edit(session, excluded=body['excluded']), session)) for session in selected]
    session = find_session(ledger, body['id'])
    if operation == 'move':
        start, end = _time(ledger, body['start']), _time(ledger, body['end'])
        if start >= end:
            raise ValueError('the end must be after the start')
        record = _edit(session, start=stamp(start), end=stamp(end))
        # Whatever is between the activity it covers and its new time would no longer be reported.
        if (record.keys() & {'cover_start', 'cover_end'} and not (
                record.get('cover_start', stamp(session.start)) < stamp(end) and stamp(start) < record.get('cover_end', stamp(session.end)))):
            raise ValueError('choose times which overlap the original session, or add another one instead')
        if session.excluded:
            # What is trimmed from it was work after all.
            record |= {cover: _inside(record, edge) for edge in ('start', 'end')
                       if (cover := f'cover_{edge}') in record and record[edge] != stamp(getattr(session, edge))}
        return [*_make_room(ledger, start, end, session.id), ('sessions', _apart(ledger, record, session))]
    at = stamp(_time(ledger, body['at']))
    edited = _edit(session)
    if pieces := _partition(edited, at):
        return _restore_sources(ledger, edited, pieces)
    if not edited['start'] < at < edited['end']:
        raise ValueError('split between the start and end of the session')
    # Without an edit of one side, it can be part of the other again.
    return [('sessions', _apart(ledger, _edit(session, end=at, cover_end=at), session) | {'cover_end': at}),
            ('sessions', _new(_apart(ledger, _edit(session, start=at, cover_start=at), session) | {'cover_start': at}))]


def _portion(record: dict, sources: list[dict], cut: str) -> dict:
    if len(sources) == 1:
        return sources[0]
    result = _new(dict(record, start=sources[0]['start'], end=sources[-1]['end'], merged_from=sources))
    edge = sources[0] if cut == 'start' else sources[-1]
    cover = f'cover_{cut}'
    result.pop(cover, None)
    boundary = edge.get(cover, edge[cut])
    # Keep previously trimmed activity covered, without allowing growth across this join.
    if (cut == 'start' and boundary < edge[cut]) or (cut == 'end' and boundary > edge[cut]):
        result[cover] = boundary
    return result


def _partition(record: dict, at: str) -> tuple[dict, dict] | None:
    """Split at an original join, retaining intact groups on either side."""
    sources = record.get('merged_from', [])
    for number, source in enumerate(sources):
        if number and sources[number - 1]['end'] == at:
            return _portion(record, sources[:number], 'end'), _portion(record, sources[number:], 'start')
        if source['start'] <= at <= source['end'] and (pieces := _partition(source, at)):
            left, right = pieces
            return (_portion(record, [*sources[:number], left], 'end'),
                    _portion(record, [right, *sources[number + 1:]], 'start'))
    return None


def _restore_sources(ledger: Ledger, record: dict, pieces: tuple[dict, dict]) -> list[Change]:
    active = {other['id'] for other in ledger.records['sessions']} - {record['id']}
    restored = []
    reused = False
    for piece in pieces:
        if 'excluded' not in piece:
            continue  # Let the journal detect this source again.
        identity = piece.get('id')
        if identity in active:
            piece = _new(piece)
        elif identity == record['id']:
            piece = dict(piece, revision=record['revision'])
            reused = True
        if identity is not None:
            active.add(identity)
        restored.append(('sessions', piece))
    return restored if reused else [_remove(record), *restored]


def _merge(ledger: Ledger, selected: list[sessions.Session]) -> list[Change]:
    if len(selected) < 2:
        raise ValueError('choose at least two sessions to merge')
    wanted = {session.id for session in selected}
    positions = [number for number, session in enumerate(ledger.sessions) if session.id in wanted]
    if positions[-1] - positions[0] + 1 != len(positions):
        raise ValueError('choose consecutive sessions to merge')
    selected = ledger.sessions[positions[0]:positions[-1] + 1]
    first, last = selected[0], selected[-1]
    if first.start == last.end:
        raise ValueError('these sessions have no duration')
    record = dict(_edit(first), end=stamp(last.end), excluded=all(session.excluded for session in selected),
                  merged_from=[_snapshot(session) for session in selected])
    last_edited = _edit(last)
    record.pop('cover_end', None)
    if 'cover_end' in last_edited:
        record['cover_end'] = last_edited['cover_end']
    tasks = {task for session in selected for part in session.parts if len(part.tasks) == 1 for task in part.tasks}
    record.pop('task_id', None)
    record.pop('tasks', None)
    # Ignoring a project must not hide the work on it in another session.
    ignored = {project for session in selected for project in (session.record or {}).get('ignored', ())}
    record.pop('ignored', None)
    projects = {part.project for session in selected for part in session.parts}
    if ignored := ignored - projects - ({sessions.NONE} if projects != {None} else set()):
        record['ignored'] = sorted(ignored)
    # Keep what was chosen for a project, unless the sessions disagree.
    chosen: dict[str, set[str | None]] = {}
    for session in selected:
        for part in session.parts:
            if part.chosen:
                for project in _origins(ledger, session, [part.project or sessions.NONE]):
                    chosen.setdefault(project, set()).add(next(iter(part.tasks), part.project))
    if len(tasks) == 1:
        record['task_id'], = tasks
        chosen.pop(ledger.tree.root(record['task_id']), None)
    if kept := {project: next(iter(found)) for project, found in chosen.items() if len(found) == 1}:
        record['tasks'] = kept
    return [*(_remove(session.record) for session in selected[1:] if session.record is not None),
            ('sessions', _apart(ledger, record, first, last))]
