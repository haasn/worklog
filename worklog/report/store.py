"""Versioned records alongside the resolved activity journal."""

import fcntl
import json
import os
import re
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from ..files import check_writable, replace_file, sync_dir
from .patterns import validate_patterns

_FIELDS = {
    'tasks': {'name', 'color', 'archived', 'over', 'patterns', 'parent'},
    'sessions': {'start', 'end', 'cover_start', 'cover_end', 'task_id', 'tasks', 'ignored', 'excluded', 'merged_from'},
    'entries': {'ref', 'project_id'},
}
_METADATA = {'v', 'id', 'revision', 'deleted'}
_ID = re.compile(r'[0-9a-f]{32}')
_TIMESTAMP = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}'
                        r'(?::[0-9]{2}(?:\.[0-9]{1,6})?)?(?:Z|\+00:00)')


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _id(value: object) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _timestamp(value: object) -> str:
    if not isinstance(value, str) or not _TIMESTAMP.fullmatch(value):
        raise ValueError('expected an ISO UTC timestamp')
    return datetime.fromisoformat(value).isoformat(timespec='microseconds').removesuffix('+00:00') + 'Z'


def _validate_display(record: dict) -> None:
    color = record.setdefault('color', None)
    if color is not None and (not isinstance(color, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', color)):
        raise ValueError('color must be a #RRGGBB color or null')
    if type(record.setdefault('archived', False)) is not bool:
        raise ValueError('archived must be boolean')


def _validate_ids(record: dict, key: str) -> None:
    ids = record.setdefault(key, [])
    if not isinstance(ids, list) or not all(map(_text, ids)):
        raise ValueError(f'{key} must be a list of project IDs')
    record[key] = list(dict.fromkeys(ids))


def _validate_task(record: dict) -> None:
    if not _text(record.get('name')):
        raise ValueError('expected a task name')
    _validate_display(record)
    record['patterns'] = validate_patterns(record.get('patterns', {}))
    _validate_ids(record, 'over')
    if record.setdefault('parent', None) is not None and not _text(record['parent']):
        raise ValueError('expected the ID of a project or task for the parent')


def _validate_session(record: dict) -> None:
    for key in ('start', 'end'):
        record[key] = _timestamp(record.get(key))
        if f'cover_{key}' in record:
            record[f'cover_{key}'] = _timestamp(record[f'cover_{key}'])
    if (not record['start'] < record['end']
            or record.get('cover_start', record['start']) > record.get('cover_end', record['end'])):
        raise ValueError('session end must follow its start')
    if record.get('task_id') is not None and not _text(record['task_id']):
        raise ValueError('expected the ID of a task or project, or null, for the session')
    # Overrides the task of the session for some of its projects.
    tasks = record.get('tasks', {})
    if not isinstance(tasks, dict) or not all(
            _text(project) and (task is None or _text(task)) for project, task in tasks.items()):
        raise ValueError('expected the ID of a task or project, or null, for each project')
    # Projects which nothing in the session counts for, whatever matches them. With "none", it is not work at all.
    if 'ignored' in record:
        _validate_ids(record, 'ignored')
    if type(record.setdefault('excluded', False)) is not bool:
        raise ValueError('excluded must be boolean')
    if 'merged_from' in record:
        sources = record['merged_from']
        if not isinstance(sources, list) or len(sources) < 2:
            raise ValueError('expected at least two merge sources')
        sources = [_merge_source(source) for source in sources]
        if (sources[0]['start'] != record['start'] or sources[-1]['end'] != record['end']
                or any(left['end'] > right['start'] for left, right in zip(sources, sources[1:]))):
            raise ValueError('merge sources must be ordered within the session')
        record['merged_from'] = sources


def _merge_source(source: object) -> dict:
    if not isinstance(source, dict):
        raise ValueError('expected a session merge source')
    if source.keys() == {'start', 'end'}:
        result = {key: _timestamp(value) for key, value in source.items()}
        if result['start'] <= result['end']:
            return result
    elif ('excluded' in source and source.keys() <= _FIELDS['sessions'] | {'id'}
          and ('id' not in source or _id(source['id']))):
        result = dict(source)
        _validate_session(result)
        return result
    raise ValueError('invalid session merge source')


def _validate_entry(record: dict) -> None:
    ref = record.get('ref')
    if not isinstance(ref, list) or len(ref) != 2 or not all(map(_text, ref)):
        raise ValueError('expected a [source, id] reference')
    if 'project_id' not in record or record['project_id'] is not None and not _text(record['project_id']):
        raise ValueError('expected a project ID or null for the entry')


def validate_record(kind: str, record: dict) -> dict:
    """Validate and normalize a record without reading or writing storage."""
    if not isinstance(kind, str) or kind not in _FIELDS:
        raise ValueError('expected tasks, sessions or entries')
    if not isinstance(record, dict) or record.keys() - (_FIELDS[kind] | _METADATA):
        raise ValueError(f'invalid fields for {kind} record')
    result = {'v': 1, **record}
    if type(result['v']) is not int or result['v'] != 1:
        raise ValueError('expected a version 1 reporting record')
    if 'id' in result and not _id(result['id']):
        raise ValueError('invalid reporting record ID')
    if 'revision' in result and not _text(result['revision']):
        raise ValueError('invalid reporting record revision')
    if 'deleted' in result and type(result['deleted']) is not bool:
        raise ValueError('deleted must be boolean')
    if {'id', 'revision', 'deleted'} <= result.keys() <= _METADATA:
        return result  # A delete or restore can keep the currently stored fields.
    validators = {'tasks': _validate_task, 'sessions': _validate_session, 'entries': _validate_entry}
    validators[kind](result)
    return result


def _record_paths(directory: Path) -> list[Path]:
    paths = sorted(directory.glob('*.json'))
    for path in paths:
        # Sync programs may preserve a competing revision as a renamed JSON file.
        if not _id(path.stem):
            raise ValueError(f'conflicting reporting file: {path}')
    return paths


def _upgrade_task(record: dict) -> dict:
    """Read a task from before it had a single parent. The first of its projects becomes that, unless it was a subtask."""
    if 'projects' not in record:
        return record
    result = {key: value for key, value in record.items() if key != 'projects'}
    # Subtasks were linked to the projects of their parent, and now get those from it.
    if result.get('parent') is None and isinstance(projects := record['projects'], list) and projects:
        result |= {'parent': projects[0], 'over': projects[1:]}
    return result


def _read_record(path: Path, kind: str) -> dict:
    try:
        record = json.loads(path.read_bytes())
        if (not isinstance(record, dict) or not {'v', 'id', 'revision'} <= record.keys()
                or record['id'] != path.stem or not (_FIELDS[kind] & record.keys())):
            raise ValueError('missing record fields or ID does not match filename')
        return validate_record(kind, _upgrade_task(record) if kind == 'tasks' else record)
    except ValueError as exc:
        raise ValueError(f'{path}: {exc}') from exc


def load_records(root: Path, *, include_deleted: bool = False) -> dict[str, list[dict]]:
    records = {}
    reporting = root / 'reporting'
    for kind in _FIELDS:
        found = (_read_record(path, kind) for path in _record_paths(reporting / kind))
        records[kind] = [record for record in found if include_deleted or not record.get('deleted')]
    return records


def save_record(root: Path, kind: str, record: dict, *, new_id: str | None = None) -> dict:
    record = validate_record(kind, record)
    editing = 'id' in record
    if new_id is not None and (editing or not _id(new_id)):
        raise ValueError('expected a new record ID on creation')
    if editing != ('revision' in record):
        raise ValueError('editing requires a record ID and its current revision')
    if not editing and record.get('deleted'):
        raise ValueError('cannot delete a new record')
    reporting = root / 'reporting'
    directory = reporting / kind
    check_writable(directory)
    if not editing:
        reporting.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.mkdir(mode=0o700, exist_ok=True)
    try:
        lock = os.open(directory, os.O_DIRECTORY | os.O_RDONLY)
    except FileNotFoundError:
        raise ValueError('reporting record no longer exists') from None
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _record_paths(directory)
        if editing:
            path = directory / f'{record["id"]}.json'
            try:
                previous = _read_record(path, kind)
            except FileNotFoundError:
                raise ValueError('reporting record no longer exists') from None
            if previous['revision'] != record['revision']:
                raise ValueError('reporting record has changed; reload before saving')
            if record.keys() <= _METADATA:
                record = previous | record
        else:
            while True:
                record['id'] = new_id or uuid4().hex
                path = directory / f'{record["id"]}.json'
                if not path.exists():
                    break
                if new_id is not None:
                    raise ValueError('new reporting record ID is already in use')
        record['revision'] = uuid4().hex
        replace_file(path, json.dumps(record, allow_nan=False).encode() + b'\n')
        sync_dir(reporting)
        sync_dir(reporting.parent)
    finally:
        os.close(lock)
    return record
